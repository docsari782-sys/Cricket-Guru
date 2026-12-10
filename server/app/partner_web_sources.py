"""Authorized public sports source discovery (read-only, no access-control bypass).

Only public structured event data with explicit teams and timezone-aware kickoff
is returned. This module does not write fixtures or change the match catalogue.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Header

from .security import require_owner_access

router = APIRouter()
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_PAGES_PER_PROVIDER = 10
TIMEOUT = httpx.Timeout(15.0, connect=5.0)

# Public pages only. These are discovery candidates, not guarantees of API access
# or permission to redistribute a provider's proprietary data.
PROVIDERS = {
    "icc": {
        "host": "www.icc-cricket.com", "sport": "Cricket",
        "env": "CRICKET_GURU_ICC_PAGES",
        "default_pages": ("https://www.icc-cricket.com/tournaments/fixtures",),
        "tier": "official",
    },
    "fifa": {
        "host": "www.fifa.com", "sport": "Football",
        "env": "CRICKET_GURU_FIFA_PAGES",
        "default_pages": ("https://www.fifa.com/en/tournaments",),
        "tier": "official",
    },
    "espncricinfo": {
        "host": "www.espncricinfo.com", "sport": "Cricket",
        "env": "CRICKET_GURU_ESPNCRICINFO_PAGES",
        "default_pages": ("https://www.espncricinfo.com/cricket-fixtures",),
        "tier": "secondary",
    },
    "cricbuzz": {
        "host": "www.cricbuzz.com", "sport": "Cricket",
        "env": "CRICKET_GURU_CRICBUZZ_PAGES",
        "default_pages": (
            "https://www.cricbuzz.com/cricket-match/live-scores",
            "https://www.cricbuzz.com/cricket-schedule/upcoming-series/international",
            "https://www.cricbuzz.com/cricket-match/live-scores/upcoming-matches",
        ),
        "tier": "secondary",
    },
    "sofascore": {
        "host": "www.sofascore.com", "sport": "Cricket",
        "env": "CRICKET_GURU_SOFASCORE_PAGES",
        "default_pages": ("https://www.sofascore.com/cricket",),
        "tier": "secondary",
    },
    "sofascore_football": {
        "host": "www.sofascore.com", "sport": "Football",
        "env": "CRICKET_GURU_SOFASCORE_FOOTBALL_PAGES",
        "default_pages": ("https://www.sofascore.com/football",),
        "tier": "secondary",
    },
}

NEWS_SOURCES = [
    {"name": "Reuters Sports", "url": "https://www.reuters.com/sports/", "tier": "major_news"},
    {"name": "ESPN", "url": "https://www.espn.com/", "tier": "major_news"},
    {"name": "ESPNcricinfo", "url": "https://www.espncricinfo.com/", "tier": "cricket_news"},
    {"name": "Cricbuzz", "url": "https://www.cricbuzz.com/", "tier": "cricket_news"},
]


def _configured_pages(provider: str) -> list[str]:
    if provider not in PROVIDERS:
        raise ValueError("unsupported_partner_provider")
    details = PROVIDERS[provider]
    feed_url = os.getenv(f"CRICKET_GURU_{provider.upper()}_FEED_URL", "").strip()
    defaults = feed_url or "\n".join(details["default_pages"])
    raw = os.getenv(details["env"], defaults) if not feed_url else feed_url
    pages = [item.strip() for item in raw.splitlines() if item.strip()]
    if len(pages) > MAX_PAGES_PER_PROVIDER:
        raise ValueError("partner_page_limit_exceeded")
    host = details["host"]
    for page in pages:
        parsed = urlsplit(page)
        if parsed.scheme != "https" or parsed.hostname != host or parsed.username or parsed.password:
            raise ValueError("partner_url_not_allowed")
    return pages


def _walk_jsonld(value):
    if isinstance(value, list):
        for item in value:
            yield from _walk_jsonld(item)
    elif isinstance(value, dict):
        yield value
        for child in value.values():
            if isinstance(child, (dict, list)):
                yield from _walk_jsonld(child)


def _name(value):
    if isinstance(value, str):
        return value.strip()[:160]
    if isinstance(value, dict):
        for key in ("name", "title", "shortName", "displayName"):
            name = value.get(key)
            if isinstance(name, str) and name.strip():
                return name.strip()[:160]
    return ""


def _first(item: dict, *keys):
    for key in keys:
        value = item.get(key)
        if value not in (None, ""):
            return value
    return None


def _parse_structured_events(html: str, provider: str) -> list[dict]:
    """Extract only event-shaped objects with explicit teams and absolute kickoff."""
    if provider not in PROVIDERS:
        return []
    events, documents = [], []
    stripped = html.strip()
    if stripped.startswith(("{", "[")):
        try:
            documents.append(json.loads(stripped))
        except (json.JSONDecodeError, TypeError):
            pass
    script_pattern = (
        r'<script\b(?=[^>]*(?:type=["\']application/(?:ld\+json|json)["\']'
        r'|id=["\'](?:__NEXT_DATA__|__NUXT_DATA__)["\']))[^>]*>(.*?)</script>'
    )
    for match in re.finditer(script_pattern, html, flags=re.IGNORECASE | re.DOTALL):
        try:
            documents.append(json.loads(match.group(1).strip()))
        except (json.JSONDecodeError, TypeError):
            continue

    seen = set()
    for payload in documents:
        for item in _walk_jsonld(payload):
            kind = item.get("@type", item.get("type", ""))
            kinds = {kind.lower()} if isinstance(kind, str) else {
                str(entry).lower() for entry in kind
            } if isinstance(kind, list) else set()
            event_id = _first(item, "@id", "url", "eventId", "matchId", "id", "slug")
            if isinstance(event_id, (int, float)):
                event_id = str(event_id)
            if not isinstance(event_id, str) or not event_id.strip():
                continue
            name = _name(_first(item, "name", "title", "matchTitle", "eventName"))
            home = _name(_first(item, "homeTeam", "home_team", "homeTeamName", "home"))
            away = _name(_first(item, "awayTeam", "away_team", "awayTeamName", "away"))
            start_value = _first(
                item, "startDate", "startTime", "scheduled_at", "scheduledAt",
                "startDateTime", "matchStartTime", "startTimestamp", "start_time_timestamp",
            )
            explicit_event = any(entry.endswith("sportsevent") or entry.endswith("event") for entry in kinds)
            if not (explicit_event or (home and away and start_value is not None)):
                continue
            if not home or not away:
                continue
            if not name:
                name = f"{home} vs {away}"
            try:
                if isinstance(start_value, (int, float)) and not isinstance(start_value, bool):
                    epoch = float(start_value)
                    if epoch > 100_000_000_000:
                        epoch /= 1000.0
                    parsed_start = datetime.fromtimestamp(epoch, tz=timezone.utc)
                elif isinstance(start_value, str):
                    parsed_start = datetime.fromisoformat(start_value.strip().replace("Z", "+00:00"))
                    if parsed_start.tzinfo is None or parsed_start.utcoffset() is None:
                        continue
                else:
                    continue
                scheduled_at = parsed_start.astimezone(timezone.utc).isoformat(
                    timespec="seconds"
                ).replace("+00:00", "Z")
            except (TypeError, ValueError, OverflowError):
                continue
            identity = (provider, event_id.strip())
            if identity in seen:
                continue
            seen.add(identity)
            competition = _name(_first(item, "superEvent", "competition", "seriesName", "tournament"))
            events.append({
                "provider_event_id": event_id.strip()[:300],
                "title": name[:240],
                "sport": PROVIDERS[provider]["sport"],
                "home_team": home,
                "away_team": away,
                "scheduled_at": scheduled_at,
                "competition": competition,
                "provider": provider,
                "source_tier": PROVIDERS[provider]["tier"],
            })
    return events


def _configured_proxy() -> str | None:
    value = os.getenv("CRICKET_GURU_PARTNER_HTTP_PROXY", "").strip()
    if not value:
        return None
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.fragment:
        raise ValueError("partner_proxy_configuration_invalid")
    return value


def preview_authorized_partner_sources() -> dict:
    """Fetch public structured sports events; strictly read-only."""
    results = {}
    proxy = _configured_proxy()
    with httpx.Client(timeout=TIMEOUT, follow_redirects=False, proxy=proxy) as client:
        for provider, details in PROVIDERS.items():
            pages = _configured_pages(provider)
            status = {"sport": details["sport"], "tier": details["tier"],
                      "configured_pages": len(pages), "pages_checked": 0,
                      "parsed_events": 0, "errors": []}
            events = []
            for page in pages:
                try:
                    response = client.get(page, headers={
                        "Accept": "text/html,application/xhtml+xml,application/json",
                        "User-Agent": "CricketGuru-AuthorizedSportsDiscovery/1.0",
                    })
                    response.raise_for_status()
                    if len(response.content) > MAX_RESPONSE_BYTES:
                        raise ValueError("response_too_large")
                    content_type = response.headers.get("content-type", "").lower()
                    if "text/html" not in content_type and "application/json" not in content_type:
                        raise ValueError("unexpected_content_type")
                    status["pages_checked"] += 1
                    events.extend(_parse_structured_events(response.text, provider))
                except httpx.HTTPStatusError as exc:
                    status["errors"].append(f"http_status_{exc.response.status_code}")
                except httpx.TimeoutException:
                    status["errors"].append("provider_timeout")
                except httpx.HTTPError:
                    status["errors"].append("provider_http_error")
                except ValueError as exc:
                    status["errors"].append(str(exc)[:80])
            unique = {}
            for event in events:
                unique.setdefault(event["provider_event_id"], event)
            status["parsed_events"] = len(unique)
            results[provider] = {"status": status, "events": list(unique.values())}
    return {
        "ok": any(item["status"]["parsed_events"] for item in results.values()),
        "read_only": True,
        "database_writes": 0,
        "viewer_source_labels": False,
        "provenance_retained_internally": True,
        "transport": {"proxy_configured": bool(proxy)},
        "providers": results,
        "news_sources": NEWS_SOURCES,
        "coverage": {
            "sports": ["Cricket", "Football"],
            "official_sources": ["ICC", "FIFA"],
            "secondary_sources": ["ESPNcricinfo", "Cricbuzz", "Sofascore"],
            "news_sources": ["Reuters Sports", "ESPN", "ESPNcricinfo", "Cricbuzz"],
        },
        "policy": (
            "Only public, explicitly allowlisted HTTPS pages are read. No login, paywall, "
            "bot challenge, rate limit, or other access control is bypassed. Events without "
            "explicit teams and timezone-aware kickoff are excluded. This preview does not "
            "write fixtures, scores, results, or news into the public catalogue."
        ),
    }


@router.get("/v1/admin/sports/partner-sources/preview")
def get_authorized_partner_source_preview(
    authorization: str | None = Header(default=None),
):
    require_owner_access(authorization)
    return preview_authorized_partner_sources()

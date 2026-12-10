"""CricketWorld-only fixture discovery and safe, idempotent match ingestion."""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Header

from .cricketworld_source import extract_cricketworld_events
from .todaymatchprediction_source import extract_todaymatchprediction_candidates
from .security import require_owner_access

router = APIRouter()
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_EVENTS = 250
SYNC_INTERVAL_SECONDS = 3600
REQUEST_TIMEOUT = httpx.Timeout(15.0, connect=5.0)
EVENT_ID_RE = re.compile(r"^[A-Za-z0-9._:/#?=&%-]{1,160}$")
SPORTS = {"cricket": "Cricket"}
CRICKETWORLD_PAGES = (
    "https://www.cricketworld.com/cricket/upcoming",
    "https://www.cricketworld.com/cricket/live",
)
TODAYMATCHPREDICTION_PAGES = (
    "https://www.todaymatchprediction.com/todays-cricket-predictions.html",
    "https://www.todaymatchprediction.com/tomorrow-cricket-predictions.html",
)


def _main():
    from . import main
    return main


def _config() -> dict:
    enabled = os.getenv("CRICKET_GURU_FIXTURE_SYNC_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
    return {
        "enabled": enabled,
        "configured": True,
        "provider": "cricketworld",
        "adapter": "cricketworld_html+todaymatchprediction_secondary",
        "token_configured": False,
        "interval_seconds": SYNC_INTERVAL_SECONDS,
        "source_pages": list(CRICKETWORLD_PAGES + TODAYMATCHPREDICTION_PAGES),
    }


def _db():
    return _main().connect()


def ensure_schema() -> None:
    with _db() as db:
        db.execute("""
          CREATE TABLE IF NOT EXISTS external_fixture_mappings (
            provider TEXT NOT NULL,
            external_event_id TEXT NOT NULL,
            match_id TEXT NOT NULL UNIQUE,
            first_seen_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            PRIMARY KEY(provider, external_event_id)
          )
        """)
        db.execute("""
          CREATE TABLE IF NOT EXISTS fixture_provider_sync_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider TEXT NOT NULL,
            status TEXT NOT NULL,
            fetched INTEGER NOT NULL DEFAULT 0,
            inserted INTEGER NOT NULL DEFAULT 0,
            duplicates INTEGER NOT NULL DEFAULT 0,
            rejected INTEGER NOT NULL DEFAULT 0,
            error_code TEXT NOT NULL DEFAULT '',
            started_at TEXT NOT NULL,
            completed_at TEXT NOT NULL
          )
        """)


def _utc_timestamp(value: object) -> str:
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError("scheduled_at_timezone_required")
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("scheduled_at_timezone_required")
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _normalise_event(item: object) -> dict:
    if not isinstance(item, dict):
        raise ValueError("event_not_object")
    external_id = item.get("id")
    if not isinstance(external_id, str) or not EVENT_ID_RE.fullmatch(external_id):
        raise ValueError("invalid_provider_event_id")
    sport_raw = item.get("sport")
    if not isinstance(sport_raw, str) or sport_raw.strip().lower() not in SPORTS:
        raise ValueError("unsupported_sport")
    home, away = item.get("home_team"), item.get("away_team")
    if not isinstance(home, str) or not home.strip() or len(home.strip()) > 100:
        raise ValueError("invalid_home_team")
    if not isinstance(away, str) or not away.strip() or len(away.strip()) > 100:
        raise ValueError("invalid_away_team")
    title = item.get("title") or f"{home.strip()} vs {away.strip()}"
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > 240:
        raise ValueError("invalid_title")
    status = str(item.get("status") or "").strip().lower()
    if status not in {"upcoming", "live"}:
        raise ValueError("untrusted_or_unsupported_event_status")
    competition = item.get("competition") or ""
    if not isinstance(competition, str) or len(competition) > 160:
        raise ValueError("invalid_competition")
    scheduled_at = _utc_timestamp(item.get("scheduled_at"))
    scheduled_instant = datetime.fromisoformat(scheduled_at.replace("Z", "+00:00"))
    if status == "upcoming" and scheduled_instant <= datetime.now(timezone.utc):
        raise ValueError("past_event_marked_upcoming")
    return {
        "external_id": external_id,
        "sport": "Cricket",
        "title": title.strip(),
        "status": status,
        "scheduled_at": scheduled_at,
        "competition": competition.strip(),
        "home_team": home.strip(),
        "away_team": away.strip(),
    }


def _local_match_id(provider: str, external_id: str) -> str:
    digest = hashlib.sha256(f"{provider}:{external_id}".encode("utf-8")).hexdigest()[:32]
    return "fixture-" + digest


def _team_identity(value: str) -> str:
    value = re.sub(r"\(\s*w\s*\)", "", value, flags=re.IGNORECASE)
    value = re.sub(r"\bwomen\b", "", value, flags=re.IGNORECASE)
    key = re.sub(r"[^a-z0-9]", "", value.lower())
    aliases = {
        "uae": "unitedarabemirates",
        "nz": "newzealand",
        "ban": "bangladesh",
        "sa": "southafrica",
        "ind": "india",
        "pak": "pakistan",
        "wi": "westindies",
        "eng": "england",
        "aus": "australia",
    }
    return aliases.get(key, key)


def _candidate_matches_event(candidate: dict, event: dict) -> bool:
    """Require exact teams, day/month and clock time before cross-source confirmation."""
    date_match = re.search(r"(\d{1,2})-(\d{1,2})$", str(candidate.get("date_label", "")))
    time_label = str(candidate.get("time_label", ""))
    if not date_match or not re.fullmatch(r"\d{1,2}:\d{2}", time_label):
        return False
    try:
        scheduled = datetime.fromisoformat(str(event["scheduled_at"]).replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError):
        return False
    day, month = (int(date_match.group(1)), int(date_match.group(2)))
    if (scheduled.day, scheduled.month, scheduled.strftime("%H:%M")) != (day, month, time_label):
        return False
    candidate_teams = {
        _team_identity(str(candidate.get("home_team", ""))),
        _team_identity(str(candidate.get("away_team", ""))),
    }
    event_teams = {
        _team_identity(str(event.get("home_team", ""))),
        _team_identity(str(event.get("away_team", ""))),
    }
    return bool(candidate_teams) and candidate_teams == event_teams


def preview_fixture_sources(limit: int = 30) -> dict:
    """Fetch both authorized cricket sources without writing any application data."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
        raise ValueError("limit_must_be_between_1_and_50")

    cricketworld_events: list[dict] = []
    secondary_candidates: list[dict] = []
    source_status = {
        "cricketworld": {"pages_checked": 0, "parsed_events": 0, "errors": []},
        "todaymatchprediction": {
            "pages_checked": 0, "parsed_candidates": 0, "errors": [],
            "timezone_confirmed": False,
        },
    }

    def fetch_html(client: httpx.Client, page_url: str, allowed_host: str) -> str:
        parsed = urlsplit(page_url)
        if parsed.scheme != "https" or parsed.hostname != allowed_host:
            raise ValueError("source_url_not_allowed")
        response = client.get(page_url, headers={
            "Accept": "text/html,application/xhtml+xml",
            "User-Agent": "CricketGuru-MatchDiscovery-ReadOnly/1.0",
        })
        response.raise_for_status()
        if len(response.content) > MAX_RESPONSE_BYTES:
            raise ValueError("source_response_too_large")
        if "text/html" not in response.headers.get("content-type", "").lower():
            raise ValueError("source_unexpected_content_type")
        return response.text

    with httpx.Client(timeout=REQUEST_TIMEOUT, follow_redirects=False) as client:
        for page_url in CRICKETWORLD_PAGES:
            try:
                html = fetch_html(client, page_url, "www.cricketworld.com")
                source_status["cricketworld"]["pages_checked"] += 1
                cricketworld_events.extend(extract_cricketworld_events(html, page_url))
            except (httpx.HTTPError, ValueError) as exc:
                if isinstance(exc, httpx.HTTPStatusError):
                    code = f"http_status_{exc.response.status_code}"
                elif isinstance(exc, httpx.TimeoutException):
                    code = "provider_timeout"
                elif isinstance(exc, httpx.HTTPError):
                    code = "provider_http_error"
                else:
                    code = str(exc).split(":", 1)[0][:80] or type(exc).__name__
                source_status["cricketworld"]["errors"].append(code)

        for page_url in TODAYMATCHPREDICTION_PAGES:
            try:
                html = fetch_html(client, page_url, "www.todaymatchprediction.com")
                source_status["todaymatchprediction"]["pages_checked"] += 1
                secondary_candidates.extend(
                    extract_todaymatchprediction_candidates(html, page_url)
                )
            except (httpx.HTTPError, ValueError) as exc:
                if isinstance(exc, httpx.HTTPStatusError):
                    code = f"http_status_{exc.response.status_code}"
                elif isinstance(exc, httpx.TimeoutException):
                    code = "provider_timeout"
                elif isinstance(exc, httpx.HTTPError):
                    code = "provider_http_error"
                else:
                    code = str(exc).split(":", 1)[0][:80] or type(exc).__name__
                source_status["todaymatchprediction"]["errors"].append(code)

    unique_events: dict[str, dict] = {}
    for event in cricketworld_events:
        unique_events.setdefault(event["id"], dict(event))
    unique_candidates: dict[str, dict] = {}
    for candidate in secondary_candidates:
        unique_candidates.setdefault(candidate["id"], dict(candidate))
    events = list(unique_events.values())
    candidates = list(unique_candidates.values())

    for event in events:
        event["secondary_source_confirmed"] = False
        event["secondary_source_event_id"] = None
    for candidate in candidates:
        candidate["corroborated_by_cricketworld"] = False
        candidate["cricketworld_event_id"] = None
        for event in events:
            if _candidate_matches_event(candidate, event):
                candidate["corroborated_by_cricketworld"] = True
                candidate["cricketworld_event_id"] = event["id"]
                event["secondary_source_confirmed"] = True
                event["secondary_source_event_id"] = candidate["id"]
                break

    source_status["cricketworld"]["parsed_events"] = len(events)
    source_status["todaymatchprediction"]["parsed_candidates"] = len(candidates)
    corroborated = sum(1 for item in candidates if item["corroborated_by_cricketworld"])
    return {
        "ok": bool(events or candidates),
        "read_only": True,
        "database_writes": 0,
        "sources": source_status,
        "cross_source": {
            "secondary_candidates": len(candidates),
            "corroborated_candidates": corroborated,
            "unmatched_candidates": len(candidates) - corroborated,
        },
        "fixtures": [{
            key: event.get(key) for key in (
                "id", "title", "sport", "status", "scheduled_at", "home_team",
                "away_team", "venue", "source_url", "secondary_source_confirmed",
                "secondary_source_event_id",
            )
        } for event in events[:limit]],
        "secondary_candidates": [{
            key: candidate.get(key) for key in (
                "id", "home_team", "away_team", "competition", "date_label",
                "time_label", "source_url", "corroborated_by_cricketworld",
                "cricketworld_event_id", "timezone_confirmed", "ingestion_eligible",
            )
        } for candidate in candidates[:limit]],
        "policy": (
            "Only CricketWorld events have timezone-explicit scheduled_at values. "
            "TodayMatchPrediction is secondary evidence; unmatched candidates are not "
            "converted to timestamps or written to the match catalogue."
        ),
    }


@router.get("/v1/admin/sports/fixture-provider/preview")
def get_fixture_provider_preview(
    limit: int = 30,
    authorization: str | None = Header(default=None),
):
    require_owner_access(authorization)
    return preview_fixture_sources(limit=limit)


def fixture_provider_status() -> dict:
    config = _config()
    ensure_schema()
    with _db() as db:
        last = db.execute(
            "SELECT status,fetched,inserted,duplicates,rejected,error_code,started_at,completed_at "
            "FROM fixture_provider_sync_runs WHERE provider=? ORDER BY id DESC LIMIT 1",
            (config["provider"],),
        ).fetchone()
        totals = db.execute(
            "SELECT COUNT(*) AS imported FROM external_fixture_mappings WHERE provider=?",
            (config["provider"],),
        ).fetchone()
    return {
        "enabled": config["enabled"],
        "configured": True,
        "provider": config["provider"],
        "token_configured": False,
        "adapter": config["adapter"],
        "interval_seconds": config["interval_seconds"],
        "source_pages": config["source_pages"],
        "imported_fixture_count": int(totals["imported"]),
        "last_run": dict(last) if last else None,
        "runtime_ready": bool(config["enabled"]),
        "note": "CricketWorld is the canonical timezone-explicit fixture source. TodayMatchPrediction is read-only secondary discovery/corroboration; its time zone is not explicit, so unmatched candidates are not import eligible. Automatic sync remains disabled by default; Admin-created matches are never overwritten.",
    }


def _record_run(provider: str, status: str, counts: dict, error_code: str, started: str) -> None:
    ensure_schema()
    now = datetime.now(timezone.utc).isoformat()
    with _db() as db:
        db.execute(
            "INSERT INTO fixture_provider_sync_runs(provider,status,fetched,inserted,duplicates,rejected,error_code,started_at,completed_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (provider, status, counts.get("fetched", 0), counts.get("inserted", 0),
             counts.get("duplicates", 0), counts.get("rejected", 0), error_code[:80], started, now),
        )


async def _fetch_events(client: httpx.AsyncClient) -> list[dict]:
    events, seen = [], set()
    for page_url in CRICKETWORLD_PAGES:
        parsed = urlsplit(page_url)
        if parsed.scheme != "https" or parsed.hostname != "www.cricketworld.com":
            raise ValueError("cricketworld_source_url_not_allowed")
        response = await client.get(page_url, headers={
            "Accept": "text/html,application/xhtml+xml",
            "User-Agent": "CricketGuru-MatchDiscovery/1.0",
        })
        response.raise_for_status()
        if len(response.content) > MAX_RESPONSE_BYTES:
            raise ValueError("cricketworld_response_too_large")
        if "text/html" not in response.headers.get("content-type", "").lower():
            raise ValueError("cricketworld_unexpected_content_type")
        extracted = extract_cricketworld_events(response.text, page_url)
        for event in extracted:
            if event["id"] not in seen:
                seen.add(event["id"])
                events.append(event)
    return events


async def sync_fixtures(force: bool = False) -> dict:
    config = _config()
    if not config["enabled"]:
        return {"ok": True, "skipped": True, "reason": "fixture_sync_disabled"}
    ensure_schema()
    now = datetime.now(timezone.utc)
    started = now.isoformat()
    with _db() as db:
        previous = db.execute(
            "SELECT completed_at FROM fixture_provider_sync_runs WHERE provider=? ORDER BY id DESC LIMIT 1",
            (config["provider"],),
        ).fetchone()
    if previous and not force:
        try:
            last = datetime.fromisoformat(previous["completed_at"].replace("Z", "+00:00"))
            if (now - last).total_seconds() < SYNC_INTERVAL_SECONDS:
                return {"ok": True, "skipped": True, "reason": "sync_interval"}
        except (TypeError, ValueError):
            pass

    counts = {"fetched": 0, "inserted": 0, "duplicates": 0, "rejected": 0}
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT, follow_redirects=False) as client:
            events = await _fetch_events(client)
        if len(events) > MAX_EVENTS:
            raise ValueError("cricketworld_event_limit_exceeded")
        counts["fetched"] = len(events)
        # No structured events means the page format is not yet supported.
        # Never fall back to guessing from visible text or an LLM.
        if not events:
            raise ValueError("cricketworld_no_supported_structured_events")
        for raw in events:
            try:
                event = _normalise_event(raw)
            except (ValueError, TypeError):
                counts["rejected"] += 1
                continue
            match_id = _local_match_id(config["provider"], event["external_id"])
            stamp = datetime.now(timezone.utc).isoformat()
            with _db() as db:
                existing = db.execute(
                    "SELECT match_id FROM external_fixture_mappings WHERE provider=? AND external_event_id=?",
                    (config["provider"], event["external_id"]),
                ).fetchone()
                if existing:
                    db.execute(
                        "UPDATE matches SET title=?,sport=?,status=?,scheduled_at=?,updated_at=? WHERE id=?",
                        (event["title"], event["sport"], event["status"], event["scheduled_at"],
                         stamp, existing["match_id"]),
                    )
                    db.execute(
                        "UPDATE external_fixture_mappings SET last_seen_at=? WHERE provider=? AND external_event_id=?",
                        (stamp, config["provider"], event["external_id"]),
                    )
                    counts["duplicates"] += 1
                    continue
                collision = db.execute("SELECT id FROM matches WHERE id=?", (match_id,)).fetchone()
                if collision:
                    counts["rejected"] += 1
                    continue
                db.execute(
                    "INSERT INTO matches(id,title,sport,status,scheduled_at,finished_at,stream_url,updated_at) "
                    "VALUES(?,?,?,?,?,NULL,'',?)",
                    (match_id, event["title"], event["sport"], event["status"], event["scheduled_at"], stamp),
                )
                db.execute(
                    "INSERT INTO external_fixture_mappings(provider,external_event_id,match_id,first_seen_at,last_seen_at) "
                    "VALUES(?,?,?,?,?)",
                    (config["provider"], event["external_id"], match_id, stamp, stamp),
                )
                counts["inserted"] += 1
        _main()._clear_match_catalogue_cache()
        _record_run(config["provider"], "ok", counts, "", started)
        _main().record_event(
            "INFO", "fixture_provider_sync_completed",
            f"provider=cricketworld;fetched={counts['fetched']};inserted={counts['inserted']};"
            f"duplicates={counts['duplicates']};rejected={counts['rejected']}",
        )
        return {"ok": True, **counts, "provider": config["provider"]}
    except (httpx.HTTPError, ValueError) as exc:
        if isinstance(exc, httpx.HTTPStatusError):
            error_code = f"http_status_{exc.response.status_code}"
        elif isinstance(exc, httpx.TimeoutException):
            error_code = "provider_timeout"
        elif isinstance(exc, httpx.HTTPError):
            error_code = "provider_http_error"
        else:
            error_code = str(exc).split(":", 1)[0][:80] or type(exc).__name__
        _record_run(config["provider"], "error", counts, error_code, started)
        _main().record_event("WARNING", "fixture_provider_sync_failed",
                             f"provider=cricketworld;error={error_code}")
        return {"ok": False, **counts, "provider": config["provider"], "error_code": error_code}


@router.get("/v1/admin/sports/fixture-provider/status")
def get_fixture_provider_status(authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    return fixture_provider_status()

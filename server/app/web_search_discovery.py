"""Optional broad web-search discovery for exact upcoming/live match candidates.

Search results are only submitted to the Owner review queue. They are never
registered as playable sources or made viewer-eligible automatically. Providers
are attempted in Serper, Tavily, then Brave order.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlsplit
import uuid

import httpx

from .streams import validate_public_url

SERPER_SEARCH_URL = "https://google.serper.dev/search"
BRAVE_SEARCH_URL = "https://api.search.brave.com/res/v1/web/search"
TAVILY_SEARCH_URL = "https://api.tavily.com/search"
TAVILY_SPORTS_DOMAINS = [
    "espncricinfo.com", "cricbuzz.com", "espn.com", "goal.com",
    "skysports.com", "prothomalo.com",
]
MAX_MATCHES_PER_SCAN = 12
MAX_RESULTS_PER_MATCH = 20
QUERIES_PER_MATCH = 8
SCAN_INTERVAL_SECONDS = 900
MATCH_RESCAN_INTERVAL_SECONDS = 3600
MAX_DAILY_QUERIES = 240
REQUEST_TIMEOUT = httpx.Timeout(8.0, connect=4.0)
MAX_RESPONSE_BYTES = 512 * 1024


def _main():
    from . import main
    return main


def _status(configured: bool, **values) -> dict:
    main = _main()
    serper_configured = bool(os.getenv("CRICKET_GURU_SERPER_API_KEY", "").strip())
    brave_configured = bool(os.getenv("CRICKET_GURU_BRAVE_SEARCH_API_KEY", "").strip())
    tavily_configured = bool(os.getenv("CRICKET_GURU_TAVILY_API_KEY", "").strip())
    result = {
        "configured": configured,
        "provider": "Serper primary / Tavily backup / Brave final fallback",
        "providers": {"serper_configured": serper_configured, "brave_configured": brave_configured,
                      "tavily_configured": tavily_configured},
        "scan_interval_seconds": SCAN_INTERVAL_SECONDS,
        **values,
    }
    main.set_setting("web_search_discovery_status", json.dumps(result, separators=(",", ":")))
    return result


def _daily_usage() -> dict:
    main = _main()
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    try:
        saved = json.loads(main.get_setting("web_search_daily_usage", "{}") or "{}")
        if not isinstance(saved, dict) or saved.get("day") != day:
            saved = {"day": day, "queries": 0}
    except Exception:
        saved = {"day": day, "queries": 0}
    return {"day": day, "queries": max(0, int(saved.get("queries", 0) or 0))}



def _parse_scan_timestamp(value: str) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None

def web_search_discovery_status() -> dict:
    main = _main()
    serper_configured = bool(os.getenv("CRICKET_GURU_SERPER_API_KEY", "").strip())
    brave_configured = bool(os.getenv("CRICKET_GURU_BRAVE_SEARCH_API_KEY", "").strip())
    tavily_configured = bool(os.getenv("CRICKET_GURU_TAVILY_API_KEY", "").strip())
    configured = serper_configured or brave_configured or tavily_configured
    try:
        saved = json.loads(main.get_setting("web_search_discovery_status", "{}") or "{}")
        if not isinstance(saved, dict):
            saved = {}
    except Exception:
        saved = {}
    return {
        "configured": configured,
        "provider": "Serper primary / Tavily backup / Brave final fallback",
        "providers": {"serper_configured": serper_configured, "brave_configured": brave_configured,
                     "tavily_configured": tavily_configured},
        "scan_interval_seconds": SCAN_INTERVAL_SECONDS,
        "match_rescan_interval_seconds": MATCH_RESCAN_INTERVAL_SECONDS,
        "daily_query_count": _daily_usage()["queries"],
        "daily_query_limit": MAX_DAILY_QUERIES,
        "last_attempt_at": saved.get("last_attempt_at"),
        "last_success_at": saved.get("last_success_at"),
        "matches_checked": int(saved.get("matches_checked", 0) or 0),
        "results_seen": int(saved.get("results_seen", 0) or 0),
        "submitted": int(saved.get("submitted", 0) or 0),
        "duplicates": int(saved.get("duplicates", 0) or 0),
        "rejected": int(saved.get("rejected", 0) or 0),
        "last_error_code": str(saved.get("last_error_code", ""))[:80],
        "last_status": str(saved.get("last_status", "not_configured" if not configured else "never_run")),
    }


def _candidate_kind(url: str) -> str:
    return "media_manifest" if urlsplit(url).path.lower().endswith((".m3u8", ".m3u", ".mpd")) else "source_page"


def _candidate_url(value: object) -> str | None:
    """Retain direct media manifests and public HTTPS source pages for Owner review."""
    if not isinstance(value, str) or len(value) > 2048:
        return None
    url = value.strip()
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username
            or parsed.password or parsed.fragment or not parsed.path):
        return None
    sensitive = {"token", "key", "api_key", "apikey", "auth", "password", "signature", "sig"}
    if any(key.lower() in sensitive for key, _ in parse_qsl(parsed.query, keep_blank_values=True)):
        return None
    if parsed.path.lower().endswith((".js", ".css", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".woff", ".woff2")):
        return None
    try:
        validate_public_url(url)
    except Exception:
        return None
    return url


def _team_terms(title: str) -> tuple[set[str], set[str]]:
    """Extract conservative team-name tokens from a conventional 'A vs B' title."""
    parts = re.split(r"\s+(?:vs?\.?|versus)\s+", str(title or ""), maxsplit=1, flags=re.IGNORECASE)
    if len(parts) != 2:
        return set(), set()
    ignored = {"the", "fc", "sc", "club", "team", "women", "men", "u19", "u20", "u21", "u23"}
    def terms(value: str) -> set[str]:
        return {token for token in re.findall(r"[a-z0-9]+", value.lower())
                if len(token) > 1 and token not in ignored}
    return terms(parts[0]), terms(parts[1])


def _match_identity_assessment(match_title: str, result_title: str, description: str) -> dict:
    """Conservatively compare both expected teams and detect an explicit rival fixture."""
    left, right = _team_terms(match_title)
    text = f"{result_title} {description}".lower()
    haystack = set(re.findall(r"[a-z0-9]+", text))
    left_hit = bool(left and left.issubset(haystack))
    right_hit = bool(right and right.issubset(haystack))

    # A result that explicitly names another "A vs B" pairing is a strong
    # mismatch signal, even if one expected team happens to appear in text.
    pair_parts = re.split(r"\s+(?:vs?\.?|versus)\s+", str(result_title or ""), maxsplit=1, flags=re.IGNORECASE)
    conflicting_pair = False
    if len(pair_parts) == 2 and left and right:
        result_left, result_right = _team_terms(" vs ".join(pair_parts))
        actual = (result_left, result_right)
        expected_order = left.issubset(result_left) and right.issubset(result_right)
        reversed_order = right.issubset(result_left) and left.issubset(result_right)
        conflicting_pair = bool(
            all(actual) and not (expected_order or reversed_order)
        )

    if conflicting_pair:
        confidence, reason = "low", "conflicting_opponent_pair"
        left_hit = right_hit = False
    elif left_hit and right_hit:
        confidence, reason = "high", "both_team_names_found"
    elif left_hit or right_hit:
        confidence, reason = "medium", "one_team_name_found"
    else:
        confidence, reason = "low", "team_names_not_confirmed"
    return {
        "confidence": confidence,
        "reason": reason,
        "left_team_confirmed": left_hit,
        "right_team_confirmed": right_hit,
        "conflicting_team_pair_detected": conflicting_pair,
        "matched_team_count": int(left_hit) + int(right_hit),
    }


async def _search_match(
    client: httpx.AsyncClient, serper_api_key: str, query: str,
    brave_api_key: str = "", tavily_api_key: str = "",
) -> list[dict]:
    """Search Serper first, Tavily second, and Brave only as the final fallback."""
    providers = []
    if serper_api_key:
        providers.append(("Serper", SERPER_SEARCH_URL, serper_api_key))
    if tavily_api_key:
        providers.append(("Tavily", TAVILY_SEARCH_URL, tavily_api_key))
    if brave_api_key:
        providers.append(("Brave", BRAVE_SEARCH_URL, brave_api_key))
    if not providers:
        raise RuntimeError("provider_api_key_missing")
    errors = []
    for provider, endpoint, api_key in providers:
        try:
            if provider == "Serper":
                response = await client.post(
                    endpoint,
                    json={"q": query[:600], "gl": "bd", "num": MAX_RESULTS_PER_MATCH},
                    headers={"Accept": "application/json", "Content-Type": "application/json",
                             "X-API-KEY": api_key},
                )
            elif provider == "Brave":
                response = await client.post(
                    endpoint,
                    json={"q": query[:600], "country": "BD", "search_lang": "en",
                          "count": MAX_RESULTS_PER_MATCH, "text_decorations": False},
                    headers={"Accept": "application/json", "Content-Type": "application/json",
                             "X-Subscription-Token": api_key},
                )
            else:
                response = await client.post(
                    endpoint,
                    json={"query": query[:600], "topic": "news", "search_depth": "basic",
                          "max_results": MAX_RESULTS_PER_MATCH,
                          "include_domains": TAVILY_SPORTS_DOMAINS,
                          "include_domains_mode": "prefer", "include_answer": False,
                          "include_raw_content": False},
                    headers={"Accept": "application/json", "Content-Type": "application/json",
                             "Authorization": f"Bearer {api_key}"},
                )
        except httpx.TimeoutException:
            errors.append(f"{provider.lower()}_timeout")
            continue
        except httpx.HTTPError:
            errors.append(f"{provider.lower()}_connection_error")
            continue
        if response.status_code < 200 or response.status_code >= 300:
            errors.append(f"{provider.lower()}_http_{response.status_code}")
            continue
        if len(response.content) > MAX_RESPONSE_BYTES:
            errors.append(f"{provider.lower()}_response_too_large")
            continue
        try:
            payload = response.json()
        except ValueError:
            errors.append(f"{provider.lower()}_invalid_json")
            continue
        if provider == "Serper":
            raw_results = payload.get("organic", []) if isinstance(payload, dict) else []
            normalized = [
                {"title": item.get("title", ""), "url": item.get("link", ""),
                 "description": item.get("snippet", ""), "provider": provider}
                for item in raw_results if isinstance(item, dict)
            ] if isinstance(raw_results, list) else []
        elif provider == "Brave":
            web = payload.get("web", {}) if isinstance(payload, dict) else {}
            raw_results = web.get("results", []) if isinstance(web, dict) else []
            normalized = [
                {"title": item.get("title", ""), "url": item.get("url", ""),
                 "description": item.get("description", ""), "provider": provider}
                for item in raw_results if isinstance(item, dict)
            ] if isinstance(raw_results, list) else []
        else:
            raw_results = payload.get("results", []) if isinstance(payload, dict) else []
            normalized = [
                {"title": item.get("title", ""), "url": item.get("url", ""),
                 "description": item.get("content", ""), "provider": provider}
                for item in raw_results if isinstance(item, dict)
            ] if isinstance(raw_results, list) else []
        if normalized:
            return normalized
        errors.append(f"{provider.lower()}_empty_results")
    raise RuntimeError(",".join(errors[:4]) or "provider_request_failed")


def _match_queries(match: dict) -> list[str]:
    """Use multiple search intents to avoid relying on one query formulation."""
    title = str(match.get("title") or "").strip()
    sport = str(match.get("sport") or "").strip()
    if not title:
        return []
    # Search distinct discovery intents so one match is not dependent on
    # a single phrase or source-page format. Search results remain candidates.
    return [
        f'"{title}" {sport} live stream',
        f'"{title}" {sport} watch live online',
        f'"{title}" {sport} live broadcast channel',
        f'"{title}" {sport} streaming coverage',
        f'"{title}" {sport} m3u8 OR m3u OR mpd',
        f'"{title}" {sport} live TV channel stream',
        f'"{title}" {sport} official broadcaster live coverage',
        f'"{title}" {sport} official live stream broadcaster',
    ][:QUERIES_PER_MATCH]


async def discover_web_candidates() -> dict:
    """Search the web every 15 minutes and add safe candidates to Pending review."""
    main = _main()
    api_key = os.getenv("CRICKET_GURU_SERPER_API_KEY", "").strip()
    brave_api_key = os.getenv("CRICKET_GURU_BRAVE_SEARCH_API_KEY", "").strip()
    tavily_api_key = os.getenv("CRICKET_GURU_TAVILY_API_KEY", "").strip()
    if not api_key and not brave_api_key and not tavily_api_key:
        return {
            "configured": False,
            "skipped": True,
            "reason": "api_key_missing",
            "submitted": 0,
            "matches_checked": 0,
        }

    now = datetime.now(timezone.utc)
    last_raw = main.get_setting("last_web_search_discovery_scan_at", "")
    if last_raw:
        try:
            last = datetime.fromisoformat(last_raw.replace("Z", "+00:00"))
            if last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            remaining = SCAN_INTERVAL_SECONDS - int((now - last).total_seconds())
            if remaining > 0:
                return {"skipped": True, "reason": "scan_interval", "retry_after_seconds": remaining}
        except Exception:
            pass

    started_at = now.isoformat()
    main.set_setting("last_web_search_discovery_scan_at", started_at)
    main.set_setting("web_search_discovery_status", json.dumps({
        "configured": True,
        "provider": "Serper primary / Tavily backup / Brave final fallback",
        "providers": {"serper_configured": bool(api_key), "brave_configured": bool(brave_api_key),
                      "tavily_configured": bool(tavily_api_key)},
        "last_attempt_at": started_at,
        "last_status": "running",
    }, separators=(",", ":")))

    from .discovery import ensure_schema, db_connect
    ensure_schema()
    upcoming_cutoff = (now + timedelta(hours=48)).isoformat()
    with db_connect() as db:
        candidate_rows = db.execute(
            "SELECT id,title,sport,status,scheduled_at FROM matches "
            "WHERE status='live' OR (status='upcoming' AND scheduled_at IS NOT NULL AND scheduled_at<=?) "
            "ORDER BY id ASC LIMIT 5000",
            (upcoming_cutoff,),
        ).fetchall()
    matches = []
    for candidate in candidate_rows:
        last_match_scan = main.get_setting(
            "web_search_match_last_scan:" + str(candidate["id"]), ""
        )
        parsed_last = _parse_scan_timestamp(last_match_scan)
        if parsed_last is not None:
            age = (now - parsed_last).total_seconds()
            if age < MATCH_RESCAN_INTERVAL_SECONDS:
                continue
        matches.append((parsed_last or datetime.min.replace(tzinfo=timezone.utc), dict(candidate)))
    eligible_matches_available = len(matches)
    # Oldest/never-scanned matches are served first; live matches win ties.
    # This prevents the first scheduled fixtures from monopolizing the search budget.
    matches.sort(key=lambda item: (
        item[0],
        0 if item[1].get("status") == "live" else 1,
        str(item[1].get("scheduled_at") or ""),
        str(item[1].get("id") or ""),
    ))
    matches = [item[1] for item in matches[:MAX_MATCHES_PER_SCAN]]

    usage = _daily_usage()
    if usage["queries"] >= MAX_DAILY_QUERIES:
        return {
            "skipped": True,
            "reason": "daily_query_budget_reached",
            "daily_query_count": usage["queries"],
            "daily_query_limit": MAX_DAILY_QUERIES,
            "submitted": 0,
            "matches_checked": 0,
        }

    totals = {"matches_checked": 0, "results_seen": 0, "submitted": 0, "duplicates": 0, "rejected": 0,
              "candidate_pool_size": len(candidate_rows),
              "eligible_matches_available": eligible_matches_available,
              "selection_strategy": "oldest_scan_first_live_tiebreak"}
    error_code = ""
    try:
        limits = httpx.Limits(max_connections=2, max_keepalive_connections=1)
        async with httpx.AsyncClient(
            timeout=REQUEST_TIMEOUT,
            limits=limits,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            for match in matches:
                if usage["queries"] >= MAX_DAILY_QUERIES:
                    error_code = "daily_query_budget_reached"
                    break
                totals["matches_checked"] += 1
                query_errors = 0
                for query in _match_queries(match):
                    if usage["queries"] >= MAX_DAILY_QUERIES:
                        error_code = "daily_query_budget_reached"
                        break
                    usage["queries"] += 1
                    main.set_setting("web_search_daily_usage", json.dumps(usage, separators=(",", ":")))
                    try:
                        results = await _search_match(client, api_key, query, brave_api_key, tavily_api_key)
                    except RuntimeError as exc:
                        error_code = str(exc)[:80]
                        query_errors += 1
                        if error_code in {"provider_rate_limited", "provider_auth_failed"}:
                            break
                        continue
                    except Exception:
                        error_code = "provider_request_failed"
                        query_errors += 1
                        continue
                    totals["results_seen"] += len(results)
                    for item in results[:MAX_RESULTS_PER_MATCH]:
                        if not isinstance(item, dict):
                            totals["rejected"] += 1
                            continue
                        url = _candidate_url(item.get("url"))
                        label = str(item.get("title") or "").strip()[:160]
                        if not url or not label:
                            totals["rejected"] += 1
                            continue
                        host = (urlsplit(url).hostname or "").lower()
                        discovery_id = uuid.uuid4().hex
                        result_title = str(item.get("title") or "").strip()[:200]
                        description = str(item.get("description") or "").strip()[:500]
                        identity = _match_identity_assessment(
                            str(match.get("title") or ""), result_title, description
                        )
                        evidence = json.dumps({
                            "provider": str(item.get("provider") or "unknown") + " Search API", "channel": host[:200],
                            "event": str(match.get("title") or "")[:200],
                            "observed_at": started_at, "content_type": "web_search_result",
                            "candidate_kind": _candidate_kind(url),
                            "result_title": result_title, "result_description": description,
                            "match_identity": identity, "rights_status": "unknown",
                            "requires_owner_review": True,
                            "authorization_evidence": "not_provided_by_search_result",
                        }, ensure_ascii=False, separators=(",", ":"))
                        with db_connect() as db:
                            existing = db.execute(
                                "SELECT discovery_id FROM discovered_stream_sources WHERE match_id=? AND url=?",
                                (match["id"], url),
                            ).fetchone()
                            if existing:
                                totals["duplicates"] += 1
                                continue
                            db.execute(
                                "INSERT INTO discovered_stream_sources("
                                "discovery_id,match_id,label,url,source_country,quality,discovery_method,"
                                "evidence_json,status,submitted_at) VALUES(?,?,?,?,?,?,?,?, 'pending',?)",
                                (discovery_id, match["id"], label, url, "", "",
                                 str(item.get("provider") or "web").lower() + "_web_search", evidence, started_at),
                            )
                        totals["submitted"] += 1
                main.set_setting("web_search_match_last_scan:" + str(match["id"]), started_at)
                if query_errors == len(_match_queries(match)):
                    totals["rejected"] += 1
    except Exception:
        error_code = error_code or "provider_request_failed"

    status = "partial" if error_code and totals["submitted"] else "error" if error_code else "success"
    return _status(
        True,
        last_attempt_at=started_at,
        last_success_at=now.isoformat() if status in {"success", "partial"} else None,
        last_status=status,
        last_error_code=error_code,
        daily_query_count=usage["queries"],
        daily_query_limit=MAX_DAILY_QUERIES,
        **totals,
    )

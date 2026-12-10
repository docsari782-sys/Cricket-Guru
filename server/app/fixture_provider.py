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


def _main():
    from . import main
    return main


def _config() -> dict:
    enabled = os.getenv("CRICKET_GURU_FIXTURE_SYNC_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
    return {
        "enabled": enabled,
        "configured": True,
        "provider": "cricketworld",
        "adapter": "cricketworld_jsonld",
        "token_configured": False,
        "interval_seconds": SYNC_INTERVAL_SECONDS,
        "source_pages": list(CRICKETWORLD_PAGES),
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
    return {
        "external_id": external_id,
        "sport": "Cricket",
        "title": title.strip(),
        "status": status,
        "scheduled_at": _utc_timestamp(item.get("scheduled_at")),
        "competition": competition.strip(),
        "home_team": home.strip(),
        "away_team": away.strip(),
    }


def _local_match_id(provider: str, external_id: str) -> str:
    digest = hashlib.sha256(f"{provider}:{external_id}".encode("utf-8")).hexdigest()[:32]
    return "fixture-" + digest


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
        "note": "CricketWorld source only; explicit event metadata required; Admin-created matches are never overwritten.",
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

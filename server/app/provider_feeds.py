"""Configured public-feed adapter for live sports source discovery.

Only Owner-configured feed URLs are fetched. Feed entries must carry an exact
existing live match_id; title-only guesses are intentionally rejected.
"""
from __future__ import annotations

import json
import os
import re
from urllib.parse import urlsplit

import httpx

from .discovery import DiscoveredSourceInput, submit_discovered_source
from .streams import validate_public_url

MAX_FEED_BYTES = 2 * 1024 * 1024
MAX_FEEDS_PER_CYCLE = 10
MAX_ENTRIES_PER_FEED = 200
DEFAULT_SCAN_INTERVAL_MINUTES = 5
MIN_SCAN_INTERVAL_MINUTES = 1
MAX_SCAN_INTERVAL_MINUTES = 1440
MAX_RETRY_ATTEMPTS = 3
FETCH_TIMEOUT = httpx.Timeout(8.0, connect=4.0)
M3U_ATTR = re.compile(r'([A-Za-z0-9_-]+)="([^"]*)"')


from datetime import datetime, timedelta, timezone
import uuid

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field
from .security import require_owner_access

router = APIRouter()


def _db_connect():
    from . import main
    return main.connect()


def ensure_feed_schema() -> None:
    with _db_connect() as db:
        db.execute("""
          CREATE TABLE IF NOT EXISTS discovery_feeds (
            feed_id TEXT PRIMARY KEY,
            url TEXT NOT NULL UNIQUE,
            feed_type TEXT NOT NULL CHECK(feed_type IN ('auto','m3u','json')),
            provider TEXT NOT NULL,
            country TEXT NOT NULL DEFAULT '',
            enabled INTEGER NOT NULL DEFAULT 1,
            scan_interval_minutes INTEGER NOT NULL DEFAULT 5,
            retry_attempts INTEGER NOT NULL DEFAULT 1,
            consecutive_failures INTEGER NOT NULL DEFAULT 0,
            last_status TEXT NOT NULL DEFAULT 'unknown',
            last_checked_at TEXT,
            last_error_code TEXT NOT NULL DEFAULT '',
            auto_paused_at TEXT,
            auto_pause_enabled INTEGER NOT NULL DEFAULT 1,
            failure_threshold INTEGER NOT NULL DEFAULT 3,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
          )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS idx_discovery_feeds_enabled ON discovery_feeds(enabled,updated_at DESC)")
        columns = {row["name"] for row in db.execute("PRAGMA table_info(discovery_feeds)").fetchall()}
        if "scan_interval_minutes" not in columns:
            db.execute("ALTER TABLE discovery_feeds ADD COLUMN scan_interval_minutes INTEGER NOT NULL DEFAULT 5")
        if "retry_attempts" not in columns:
            db.execute("ALTER TABLE discovery_feeds ADD COLUMN retry_attempts INTEGER NOT NULL DEFAULT 1")
        feed_migrations = {
            "consecutive_failures": "INTEGER NOT NULL DEFAULT 0",
            "last_status": "TEXT NOT NULL DEFAULT 'unknown'",
            "last_checked_at": "TEXT",
            "last_error_code": "TEXT NOT NULL DEFAULT ''",
            "auto_paused_at": "TEXT",
            "auto_pause_enabled": "INTEGER NOT NULL DEFAULT 1",
            "failure_threshold": "INTEGER NOT NULL DEFAULT 3",
        }
        for column, definition in feed_migrations.items():
            if column not in columns:
                db.execute(f"ALTER TABLE discovery_feeds ADD COLUMN {column} {definition}")
        db.execute("""
          CREATE TABLE IF NOT EXISTS discovery_feed_runs (
            run_id TEXT PRIMARY KEY,
            feed_id TEXT,
            provider TEXT NOT NULL,
            country TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL,
            entries_seen INTEGER NOT NULL DEFAULT 0,
            submitted INTEGER NOT NULL DEFAULT 0,
            duplicates INTEGER NOT NULL DEFAULT 0,
            rejected INTEGER NOT NULL DEFAULT 0,
            error_code TEXT NOT NULL DEFAULT '',
            started_at TEXT NOT NULL,
            completed_at TEXT NOT NULL
          )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS idx_discovery_feed_runs_time ON discovery_feed_runs(completed_at DESC)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_discovery_feed_runs_feed ON discovery_feed_runs(feed_id,completed_at DESC)")


def _validate_feed_url(value: str) -> str:
    url = value.strip()
    validate_public_url(url)
    parsed = urlsplit(url)
    sensitive = {"token", "key", "api_key", "apikey", "auth", "password", "signature", "sig"}
    from urllib.parse import parse_qsl
    if any(key.lower() in sensitive for key, _ in parse_qsl(parsed.query, keep_blank_values=True)):
        raise HTTPException(422, "Feed URL must not contain API credentials or secret query parameters")
    return url


class DiscoveryFeedInput(BaseModel):
    url: str = Field(min_length=8, max_length=2048)
    feed_type: str = Field(default="auto", pattern=r"^(auto|m3u|json)$")
    provider: str = Field(min_length=1, max_length=100)
    country: str = Field(default="", max_length=100)
    enabled: bool = True
    scan_interval_minutes: int = Field(default=5, ge=1, le=1440)
    retry_attempts: int = Field(default=1, ge=0, le=3)
    auto_pause_enabled: bool = True
    failure_threshold: int = Field(default=3, ge=1, le=10)


class DiscoveryFeedPatch(BaseModel):
    url: str | None = Field(default=None, min_length=8, max_length=2048)
    feed_type: str | None = Field(default=None, pattern=r"^(auto|m3u|json)$")
    provider: str | None = Field(default=None, min_length=1, max_length=100)
    country: str | None = Field(default=None, max_length=100)
    enabled: bool | None = None
    scan_interval_minutes: int | None = Field(default=None, ge=1, le=1440)
    retry_attempts: int | None = Field(default=None, ge=0, le=3)
    auto_pause_enabled: bool | None = None
    failure_threshold: int | None = Field(default=None, ge=1, le=10)


def _feed_dict(row) -> dict:
    return {
        "feed_id": row["feed_id"], "url": row["url"],
        "feed_type": row["feed_type"], "provider": row["provider"],
        "country": row["country"], "enabled": bool(row["enabled"]),
        "scan_interval_minutes": row["scan_interval_minutes"], "retry_attempts": row["retry_attempts"],
        "consecutive_failures": row["consecutive_failures"],
        "last_status": row["last_status"], "last_checked_at": row["last_checked_at"],
        "last_error_code": row["last_error_code"], "auto_paused_at": row["auto_paused_at"],
        "auto_pause_enabled": bool(row["auto_pause_enabled"]),
        "failure_threshold": row["failure_threshold"],
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


@router.get("/v1/discovery/feeds/admin")
def list_discovery_feeds(authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    ensure_feed_schema()
    with _db_connect() as db:
        rows = db.execute("SELECT * FROM discovery_feeds ORDER BY created_at DESC LIMIT 10").fetchall()
    return {"feeds": [_feed_dict(row) for row in rows], "max_feeds": MAX_FEEDS_PER_CYCLE}


@router.post("/v1/discovery/feeds/admin")
def create_discovery_feed(payload: DiscoveryFeedInput, authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    ensure_feed_schema()
    url = _validate_feed_url(payload.url)
    stamp = datetime.now(timezone.utc).isoformat()
    feed_id = uuid.uuid4().hex
    with _db_connect() as db:
        count = db.execute("SELECT COUNT(*) AS n FROM discovery_feeds").fetchone()["n"]
        if count >= MAX_FEEDS_PER_CYCLE:
            raise HTTPException(409, f"Maximum {MAX_FEEDS_PER_CYCLE} discovery feeds allowed")
        try:
            db.execute("""
              INSERT INTO discovery_feeds(feed_id,url,feed_type,provider,country,enabled,scan_interval_minutes,retry_attempts,auto_pause_enabled,failure_threshold,created_at,updated_at)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            """, (feed_id, url, payload.feed_type, payload.provider.strip(),
                  payload.country.strip(), int(payload.enabled), payload.scan_interval_minutes,
                  payload.retry_attempts, int(payload.auto_pause_enabled), payload.failure_threshold, stamp, stamp))
        except Exception as exc:
            if "UNIQUE" in str(exc).upper():
                raise HTTPException(409, "This feed URL is already registered")
            raise
        row = db.execute("SELECT * FROM discovery_feeds WHERE feed_id=?", (feed_id,)).fetchone()
    return {"ok": True, "feed": _feed_dict(row)}


@router.patch("/v1/discovery/feeds/admin/{feed_id}")
def update_discovery_feed(feed_id: str, payload: DiscoveryFeedPatch,
                          authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    ensure_feed_schema()
    changes = {key: value for key, value in payload.model_dump(exclude_unset=True).items() if value is not None}
    if not changes:
        raise HTTPException(422, "No feed changes supplied")
    if "url" in changes and changes["url"] is not None:
        changes["url"] = _validate_feed_url(changes["url"])
    if "enabled" in changes and changes["enabled"] is not None:
        changes["enabled"] = int(changes["enabled"])
    if "provider" in changes and changes["provider"] is not None:
        changes["provider"] = changes["provider"].strip()
    if "country" in changes and changes["country"] is not None:
        changes["country"] = changes["country"].strip()
    if "auto_pause_enabled" in changes:
        changes["auto_pause_enabled"] = int(changes["auto_pause_enabled"])
    if changes.get("enabled") == 1:
        # An explicit Owner re-enable clears the auto-pause state and starts a fresh health window.
        changes["consecutive_failures"] = 0
        changes["auto_paused_at"] = None
        changes["last_error_code"] = ""
    stamp = datetime.now(timezone.utc).isoformat()
    with _db_connect() as db:
        existing = db.execute("SELECT feed_id FROM discovery_feeds WHERE feed_id=?", (feed_id,)).fetchone()
        if existing is None:
            raise HTTPException(404, "Discovery feed not found")
        assignments = [f"{key}=? " for key in changes]
        values = list(changes.values())
        assignments.append("updated_at=?")
        values.extend([stamp, feed_id])
        try:
            db.execute(f"UPDATE discovery_feeds SET {','.join(assignments)} WHERE feed_id=?", values)
        except Exception as exc:
            if "UNIQUE" in str(exc).upper():
                raise HTTPException(409, "This feed URL is already registered")
            raise
        row = db.execute("SELECT * FROM discovery_feeds WHERE feed_id=?", (feed_id,)).fetchone()
    return {"ok": True, "feed": _feed_dict(row)}


@router.delete("/v1/discovery/feeds/admin/{feed_id}")
def delete_discovery_feed(feed_id: str, authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    ensure_feed_schema()
    with _db_connect() as db:
        cursor = db.execute("DELETE FROM discovery_feeds WHERE feed_id=?", (feed_id,))
    if cursor.rowcount == 0:
        raise HTTPException(404, "Discovery feed not found")
    return {"ok": True, "deleted": True}



_manual_scans_in_progress: set[str] = set()


def _record_feed_run(feed: dict, *, status: str, entries_seen: int = 0,
                     submitted: int = 0, duplicates: int = 0,
                     rejected: int = 0, error_code: str = "",
                     started_at: str) -> None:
    completed_at = datetime.now(timezone.utc).isoformat()
    with _db_connect() as db:
        feed_id = feed.get("feed_id")
        if feed_id:
            current = db.execute(
                "SELECT consecutive_failures,auto_pause_enabled,failure_threshold,enabled "
                "FROM discovery_feeds WHERE feed_id=?", (feed_id,)
            ).fetchone()
            if current:
                failures = int(current["consecutive_failures"] or 0)
                if status in {"success", "partial"}:
                    failures = 0
                elif status == "error":
                    failures += 1
                # A blocked run is a server configuration issue, not evidence that the feed is broken.
                should_pause = (
                    status == "error" and bool(current["auto_pause_enabled"])
                    and failures >= int(current["failure_threshold"])
                    and bool(current["enabled"])
                )
                db.execute("""
                  UPDATE discovery_feeds
                  SET consecutive_failures=?,last_status=?,last_checked_at=?,
                      last_error_code=?,auto_paused_at=CASE WHEN ? THEN ? ELSE auto_paused_at END,
                      enabled=CASE WHEN ? THEN 0 ELSE enabled END,
                      updated_at=?
                  WHERE feed_id=?
                """, (
                    failures, status, completed_at, error_code[:80],
                    int(should_pause), completed_at, int(should_pause), completed_at, feed_id,
                ))
        db.execute("""
          INSERT INTO discovery_feed_runs
            (run_id,feed_id,provider,country,status,entries_seen,submitted,
             duplicates,rejected,error_code,started_at,completed_at)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            uuid.uuid4().hex, feed.get("feed_id"), str(feed.get("provider", "feed"))[:100],
            str(feed.get("country", ""))[:100], status, entries_seen, submitted,
            duplicates, rejected, error_code[:80], started_at, completed_at,
        ))
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=12)).isoformat()
        db.execute("DELETE FROM discovery_feed_runs WHERE completed_at < ?", (cutoff,))


@router.post("/v1/discovery/feeds/admin/{feed_id}/scan")
async def scan_discovery_feed_now(feed_id: str, authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    ensure_feed_schema()
    with _db_connect() as db:
        row = db.execute("SELECT * FROM discovery_feeds WHERE feed_id=?", (feed_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Discovery feed not found")
    if not row["enabled"]:
        raise HTTPException(409, "Paused feeds cannot be scanned")
    if feed_id in _manual_scans_in_progress:
        raise HTTPException(409, "This feed is already being scanned")
    _manual_scans_in_progress.add(feed_id)
    try:
        result = await discover_from_configured_feeds(selected_feed={
            "feed_id": row["feed_id"], "url": row["url"], "type": row["feed_type"],
            "provider": row["provider"], "country": row["country"],
            "scan_interval_minutes": row["scan_interval_minutes"],
            "retry_attempts": row["retry_attempts"],
        })
        return {"ok": True, **result}
    finally:
        _manual_scans_in_progress.discard(feed_id)


@router.get("/v1/discovery/feeds/admin/history")
def list_discovery_feed_history(
    feed_id: str | None = None,
    limit: int = 50,
    authorization: str | None = Header(default=None),
):
    require_owner_access(authorization)
    ensure_feed_schema()
    limit = min(max(limit, 1), 100)
    cutoff = (datetime.now(timezone.utc) - __import__("datetime").timedelta(hours=12)).isoformat()
    with _db_connect() as db:
        if feed_id:
            rows = db.execute("""
              SELECT run_id,feed_id,provider,country,status,entries_seen,submitted,
                     duplicates,rejected,error_code,started_at,completed_at
              FROM discovery_feed_runs
              WHERE feed_id=? AND completed_at>=?
              ORDER BY completed_at DESC LIMIT ?
            """, (feed_id, cutoff, limit)).fetchall()
        else:
            rows = db.execute("""
              SELECT run_id,feed_id,provider,country,status,entries_seen,submitted,
                     duplicates,rejected,error_code,started_at,completed_at
              FROM discovery_feed_runs WHERE completed_at>=?
              ORDER BY completed_at DESC LIMIT ?
            """, (cutoff, limit)).fetchall()
    return {"runs": [dict(row) for row in rows], "retention_hours": 12}


def _configured_feeds() -> list[dict]:
    ensure_feed_schema()
    with _db_connect() as db:
        rows = db.execute("SELECT * FROM discovery_feeds WHERE enabled=1 ORDER BY created_at LIMIT ?",
                          (MAX_FEEDS_PER_CYCLE,)).fetchall()
    feeds = [{
        "feed_id": row["feed_id"], "url": row["url"], "type": row["feed_type"],
        "provider": row["provider"], "country": row["country"],
        "scan_interval_minutes": row["scan_interval_minutes"], "retry_attempts": row["retry_attempts"],
        "consecutive_failures": row["consecutive_failures"],
        "last_status": row["last_status"], "last_checked_at": row["last_checked_at"],
        "last_error_code": row["last_error_code"], "auto_paused_at": row["auto_paused_at"],
        "auto_pause_enabled": bool(row["auto_pause_enabled"]),
        "failure_threshold": row["failure_threshold"],
    } for row in rows]
    # Environment configuration remains supported for deployments migrating
    # from the initial adapter, but database-managed Owner feeds take priority.
    raw = os.getenv("CRICKET_GURU_DISCOVERY_FEEDS_JSON", "").strip()
    if raw and not feeds:
        try:
            value = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError("CRICKET_GURU_DISCOVERY_FEEDS_JSON must be valid JSON") from exc
        if not isinstance(value, list):
            raise ValueError("Discovery feeds config must be a JSON array")
        for item in value[:MAX_FEEDS_PER_CYCLE]:
            if not isinstance(item, dict):
                continue
            feed_url = str(item.get("url", "")).strip()
            feed_type = str(item.get("type", "auto")).lower().strip()
            if feed_type not in {"auto", "m3u", "json"} or not feed_url:
                continue
            validate_public_url(feed_url)
            parsed = urlsplit(feed_url)
            feeds.append({
                "feed_id": None, "url": feed_url, "type": feed_type,
                "provider": str(item.get("provider", parsed.hostname or "feed"))[:100],
                "country": str(item.get("country", ""))[:100],
            })
    return feeds


def _feeds_due_for_scan(feeds: list[dict], *, now: datetime | None = None) -> list[dict]:
    """Select feeds whose configured interval has elapsed since their last completed run."""
    if not feeds:
        return []
    ensure_feed_schema()
    now = now or datetime.now(timezone.utc)
    due = []
    with _db_connect() as db:
        for feed in feeds:
            feed_id = feed.get("feed_id")
            if not feed_id:
                due.append(feed)
                continue
            row = db.execute(
                "SELECT completed_at FROM discovery_feed_runs WHERE feed_id=? ORDER BY completed_at DESC LIMIT 1",
                (feed_id,),
            ).fetchone()
            if row is None:
                due.append(feed)
                continue
            try:
                last = datetime.fromisoformat(row["completed_at"])
                if last.tzinfo is None:
                    last = last.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                due.append(feed)
                continue
            interval = max(MIN_SCAN_INTERVAL_MINUTES, min(
                MAX_SCAN_INTERVAL_MINUTES, int(feed.get("scan_interval_minutes", DEFAULT_SCAN_INTERVAL_MINUTES))))
            if now - last >= timedelta(minutes=interval):
                due.append(feed)
    return due


async def _fetch_feed_entries(client: httpx.AsyncClient, feed: dict) -> tuple[list[dict], str]:
    attempts = max(0, min(MAX_RETRY_ATTEMPTS, int(feed.get("retry_attempts", 1))))
    last_error: Exception | None = None
    for attempt in range(attempts + 1):
        try:
            async with client.stream("GET", feed["url"]) as response:
                response.raise_for_status()
                chunks = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_FEED_BYTES:
                        raise ValueError("feed_exceeds_2MiB")
                    chunks.append(chunk)
                body = b"".join(chunks).decode("utf-8-sig")
            feed_type = feed["type"]
            if feed_type == "auto":
                feed_type = "m3u" if body.lstrip().startswith("#EXTM3U") else "json"
            entries = (_parse_m3u(body, feed["provider"], feed["country"])
                       if feed_type == "m3u"
                       else _parse_json(body, feed["provider"], feed["country"]))
            return entries, feed_type
        except Exception as exc:
            last_error = exc
            if attempt < attempts:
                import asyncio
                await asyncio.sleep(min(2 ** attempt, 8))
    assert last_error is not None
    raise last_error


def _parse_m3u(text: str, provider: str, country: str) -> list[dict]:
    lines = [line.strip() for line in text.splitlines()]
    found: list[dict] = []
    label = ""
    metadata: dict[str, str] = {}
    for line in lines:
        if line.startswith("#EXTINF:"):
            comma = line.rfind(",")
            metadata = dict(M3U_ATTR.findall(line))
            label = line[comma + 1:].strip() if comma >= 0 else metadata.get("tvg-name", "")
        elif line and not line.startswith("#"):
            match_id = metadata.get("match_id") or metadata.get("match-id")
            if match_id:
                found.append({
                    "match_id": match_id.strip(),
                    "label": (label or metadata.get("tvg-name") or "Live sports source")[:160],
                    "url": line,
                    "country": metadata.get("tvg-country", country),
                    "quality": metadata.get("quality", ""),
                    "provider": provider,
                })
            label, metadata = "", {}
            if len(found) >= MAX_ENTRIES_PER_FEED:
                break
    return found


def _parse_json(text: str, provider: str, country: str) -> list[dict]:
    value = json.loads(text)
    if isinstance(value, dict):
        value = value.get("sources", value.get("items", []))
    if not isinstance(value, list):
        raise ValueError("JSON feed must be an array or contain sources/items array")
    found = []
    for item in value[:MAX_ENTRIES_PER_FEED]:
        if not isinstance(item, dict):
            continue
        match_id = str(item.get("match_id", "")).strip()
        url = str(item.get("url", item.get("stream_url", ""))).strip()
        if not match_id or not url:
            continue
        found.append({
            "match_id": match_id,
            "label": str(item.get("label", item.get("name", "Live sports source")))[:160],
            "url": url,
            "country": str(item.get("country", country))[:100],
            "quality": str(item.get("quality", ""))[:24],
            "provider": provider,
        })
    return found


async def discover_from_configured_feeds(selected_feed: dict | None = None) -> dict:
    """Fetch configured public M3U/JSON feeds and persist bounded scan diagnostics."""
    feeds = [selected_feed] if selected_feed is not None else _feeds_due_for_scan(_configured_feeds())
    if not feeds:
        return {"configured": False, "feeds_checked": 0, "submitted": 0, "rejected": 0}

    agent_token = os.getenv("CRICKET_GURU_DISCOVERY_TOKEN", "").strip()
    if not agent_token:
        for feed in feeds:
            stamp = datetime.now(timezone.utc).isoformat()
            _record_feed_run(feed, status="blocked", error_code="discovery_agent_token_missing",
                             started_at=stamp)
        return {"configured": True, "feeds_checked": len(feeds), "submitted": 0,
                "rejected": 0, "error": "discovery_agent_token_missing"}

    submitted = rejected = checked = duplicates = 0
    errors: list[str] = []
    headers = {"Accept": "application/json, application/x-mpegURL, audio/x-mpegurl, text/plain"}
    async with httpx.AsyncClient(timeout=FETCH_TIMEOUT, follow_redirects=False,
                                 trust_env=False, headers=headers) as client:
        for feed in feeds:
            checked += 1
            started_at = datetime.now(timezone.utc).isoformat()
            entries_seen = feed_submitted = feed_rejected = feed_duplicates = 0
            error_code = ""
            status = "success"
            try:
                entries, feed_type = await _fetch_feed_entries(client, feed)
                entries_seen = len(entries)
                for entry in entries:
                    try:
                        validate_public_url(entry["url"])
                        result = submit_discovered_source(
                            DiscoveredSourceInput(
                                match_id=entry["match_id"],
                                label=entry["label"] or "Live sports source",
                                url=entry["url"],
                                source_country=entry["country"],
                                quality=entry["quality"],
                                discovery_method=f"{feed_type}_feed",
                                evidence={"provider": entry["provider"], "channel": entry["label"]},
                            ),
                            authorization=f"Bearer {agent_token}",
                        )
                        if result.get("duplicate"):
                            duplicates += 1
                            feed_duplicates += 1
                        else:
                            submitted += 1
                            feed_submitted += 1
                    except Exception as exc:
                        rejected += 1
                        feed_rejected += 1
                        if not error_code:
                            error_code = type(exc).__name__[:80]
                if feed_rejected:
                    status = "partial" if feed_submitted or feed_duplicates else "error"
                    if not error_code:
                        error_code = "entries_rejected"
            except Exception as exc:
                rejected += 1
                feed_rejected += 1
                status = "error"
                error_code = type(exc).__name__[:80]
                errors.append(f"{feed['provider']}:{error_code}")
            _record_feed_run(
                feed, status=status, entries_seen=entries_seen,
                submitted=feed_submitted, duplicates=feed_duplicates,
                rejected=feed_rejected, error_code=error_code,
                started_at=started_at,
            )
    return {
        "configured": True,
        "feeds_checked": checked,
        "submitted": submitted,
        "duplicates": duplicates,
        "rejected": rejected,
        "feed_errors": errors[:10],
    }

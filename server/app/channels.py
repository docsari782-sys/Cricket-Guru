"""Server-backed country and category channel directory."""
from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import os
import socket
from pathlib import Path
import sqlite3
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from .database import connect_sqlite
from .media_probe import probe_http_media
from .sports_source_registry import classify_stream_source_url

DB_PATH = os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3")
CHANNEL_PROBE_BATCH_SIZE = max(1, min(200, int(os.getenv("CRICKET_GURU_CHANNEL_PROBE_BATCH_SIZE", "40"))))
ADMIN_TOKEN = os.getenv("CRICKET_GURU_ADMIN_TOKEN", "")
from .security import require_owner_access

router = APIRouter()


def db_connect(path: str | Path | None = None):
    return connect_sqlite(path or DB_PATH, timeout=20)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def require_admin(authorization: str | None):
    require_owner_access(authorization)


def validate_public_url(value: str):
    parsed = urlsplit(value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise HTTPException(422, "Channel URL must be HTTP(S)")
    if parsed.username or parsed.password:
        raise HTTPException(422, "Embedded URL credentials are not allowed")
    host = parsed.hostname.lower()
    if host in {"localhost"} or host.endswith(".localhost") or host.endswith(".local"):
        raise HTTPException(422, "Local network hosts are not allowed")
    try:
        addresses = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            addresses = {ipaddress.ip_address(item[4][0]) for item in socket.getaddrinfo(host, None)}
        except OSError:
            raise HTTPException(422, "Channel host could not be resolved")
    if not addresses or any(not item.is_global for item in addresses):
        raise HTTPException(422, "Private or reserved network addresses are not allowed")


def validate_stream_url(value: str):
    try:
        classify_stream_source_url(value)
        if urlsplit(value.strip()).scheme.lower() in {"http", "https"}:
            validate_public_url(value)
    except ValueError as exc:
        raise HTTPException(422, f"Invalid channel stream URL: {exc}") from exc


class ChannelInput(BaseModel):
    channel_id: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9._-]+$")
    name: str = Field(min_length=1, max_length=160)
    country: str = Field(min_length=2, max_length=100)
    category: str = Field(default="Other", min_length=1, max_length=80)
    logo_url: str = Field(default="", max_length=2048)
    stream_url: str = Field(min_length=8, max_length=2048)
    backup_urls: list[str] = Field(default_factory=list, max_length=9)
    http_headers: dict[str, str] = Field(default_factory=dict, max_length=4)
    source_headers: dict[str, dict[str, str]] = Field(default_factory=dict, max_length=10)
    stream_type: str = Field(default="auto", pattern=r"^(auto|hls|dash|mp4)$")
    enabled: bool = True
    secret_headers: dict[str, str] = Field(default_factory=dict, max_length=8)


class ChannelPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    country: str | None = Field(default=None, min_length=2, max_length=100)
    category: str | None = Field(default=None, min_length=1, max_length=80)
    logo_url: str | None = Field(default=None, max_length=2048)
    stream_url: str | None = Field(default=None, min_length=8, max_length=2048)
    backup_urls: list[str] | None = Field(default=None, max_length=9)
    http_headers: dict[str, str] | None = Field(default=None, max_length=4)
    source_headers: dict[str, dict[str, str]] | None = Field(default=None, max_length=10)
    stream_type: str | None = Field(default=None, pattern=r"^(auto|hls|dash|mp4)$")
    enabled: bool | None = None
    secret_headers: dict[str, str] | None = None


class ChannelImport(BaseModel):
    channels: list[ChannelInput] = Field(min_length=1, max_length=500)


class ChannelBulkAction(BaseModel):
    channel_ids: list[str] = Field(min_length=1, max_length=500)
    action: str = Field(pattern=r"^(enable|disable|delete)$")


ALLOWED_CHANNEL_HEADERS = {"user-agent", "referer", "origin", "accept"}
ALLOWED_SECRET_HEADERS = {"authorization", "cookie", "x-api-key", "x-auth-token", "x-access-token", "x-client-id"}


def _stream_secret_cipher():
    key = os.getenv("CRICKET_GURU_STREAM_SECRET_KEY", "").strip()
    return Fernet(key.encode("ascii")) if key else None


def validate_secret_headers(headers: dict[str, str]) -> dict[str, str]:
    clean = {}
    canonical = {name: "-".join(part.capitalize() for part in name.split("-")) for name in ALLOWED_SECRET_HEADERS}
    for name, value in headers.items():
        key = str(name).strip().lower()
        if key not in ALLOWED_SECRET_HEADERS:
            raise HTTPException(422, f"Unsupported credential header: {name}")
        if not isinstance(value, str) or len(value) > 4096 or "\r" in value or "\n" in value:
            raise HTTPException(422, f"Invalid credential value for {name}")
        if value.strip():
            clean[canonical[key]] = value.strip()
    return clean


def encrypt_secret_headers(headers: dict[str, str]) -> str:
    clean = validate_secret_headers(headers)
    if not clean:
        return ""
    cipher = _stream_secret_cipher()
    if cipher is None:
        raise HTTPException(503, "Secure stream credentials are not configured on the server")
    return cipher.encrypt(json.dumps(clean, separators=(",", ":")).encode()).decode("ascii")


def decrypt_secret_headers(encrypted: str | None) -> dict[str, str]:
    if not encrypted:
        return {}
    cipher = _stream_secret_cipher()
    if cipher is None:
        return {}
    try:
        decoded = json.loads(cipher.decrypt(encrypted.encode("ascii")).decode("utf-8"))
        return validate_secret_headers(decoded if isinstance(decoded, dict) else {})
    except (InvalidToken, ValueError, TypeError, UnicodeError):
        return {}


def validate_channel_headers(headers: dict[str, str]) -> dict[str, str]:
    clean: dict[str, str] = {}
    canonical_names = {"user-agent": "User-Agent", "referer": "Referer", "origin": "Origin", "accept": "Accept"}
    for name, value in headers.items():
        key = name.strip().lower()
        if key not in ALLOWED_CHANNEL_HEADERS:
            raise HTTPException(422, f"Unsupported channel request header: {name}")
        if not isinstance(value, str) or len(value) > 512 or "\r" in value or "\n" in value:
            raise HTTPException(422, f"Invalid value for channel request header: {name}")
        if value.strip():
            clean[canonical_names[key]] = value.strip()
    return clean


def validate_source_headers(source_headers: dict[str, dict[str, str]], urls: list[str]) -> dict[str, dict[str, str]]:
    allowed = set(urls)
    clean: dict[str, dict[str, str]] = {}
    for url, headers in source_headers.items():
        if url not in allowed:
            raise HTTPException(422, "Source header URL must match a channel primary or backup URL")
        clean[url] = validate_channel_headers(headers)
    return clean


def ensure_schema(path: str | Path | None = None):
    with db_connect(path) as db:
        db.execute("""
          CREATE TABLE IF NOT EXISTS channels (
            channel_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            country TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'Other',
            logo_url TEXT NOT NULL DEFAULT '',
            stream_url TEXT NOT NULL,
            backup_urls TEXT NOT NULL DEFAULT '[]',
            http_headers TEXT NOT NULL DEFAULT '{}',
            source_headers TEXT NOT NULL DEFAULT '{}',
            secret_headers_encrypted TEXT NOT NULL DEFAULT '',
            stream_type TEXT NOT NULL DEFAULT 'auto',
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
          )
        """)
        columns = {row["name"] for row in db.execute("PRAGMA table_info(channels)").fetchall()}
        if "backup_urls" not in columns:
            db.execute("ALTER TABLE channels ADD COLUMN backup_urls TEXT NOT NULL DEFAULT '[]'")
        if "http_headers" not in columns:
            db.execute("ALTER TABLE channels ADD COLUMN http_headers TEXT NOT NULL DEFAULT '{}'")
        if "source_headers" not in columns:
            db.execute("ALTER TABLE channels ADD COLUMN source_headers TEXT NOT NULL DEFAULT '{}'")
        if "secret_headers_encrypted" not in columns:
            db.execute("ALTER TABLE channels ADD COLUMN secret_headers_encrypted TEXT NOT NULL DEFAULT ''")
        db.execute("CREATE INDEX IF NOT EXISTS idx_channels_directory ON channels(enabled,country,category,name)")
        db.execute("""
          CREATE TABLE IF NOT EXISTS channel_stream_health (
            channel_id TEXT NOT NULL,
            stream_url TEXT NOT NULL,
            health TEXT NOT NULL DEFAULT 'pending',
            consecutive_failures INTEGER NOT NULL DEFAULT 0,
            checked_at TEXT,
            last_error TEXT,
            PRIMARY KEY(channel_id,stream_url)
          )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS idx_channel_health_status ON channel_stream_health(health,checked_at)")
        db.execute("""
          CREATE TABLE IF NOT EXISTS channel_source_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            channel_id TEXT NOT NULL,
            stream_url TEXT NOT NULL,
            event TEXT NOT NULL,
            health TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
          )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS idx_channel_source_events ON channel_source_events(channel_id,id DESC)")



def channel_dict(row):
    item = dict(row)
    item["enabled"] = bool(item["enabled"])
    try:
        item["backup_urls"] = json.loads(item.get("backup_urls") or "[]")
    except (TypeError, ValueError):
        item["backup_urls"] = []
    try:
        item["http_headers"] = json.loads(item.get("http_headers") or "{}")
    except (TypeError, ValueError):
        item["http_headers"] = {}
    try:
        item["source_headers"] = json.loads(item.get("source_headers") or "{}")
    except (TypeError, ValueError):
        item["source_headers"] = {}
    item["_secret_headers"] = decrypt_secret_headers(item.pop("secret_headers_encrypted", ""))
    return item

def _ordered_channel_sources(item: dict, health: dict[str, str]) -> list[dict]:
    urls = list(dict.fromkeys([item["stream_url"], *item["backup_urls"]]))
    primary = item["stream_url"]
    available = [url for url in urls if health.get(url, "pending") != "unhealthy"]
    # Prefer verified healthy feeds over pending/degraded feeds. Keep the
    # original primary/backup order as a stable tie-breaker.
    rank = {"healthy": 0, "pending": 1, "degraded": 2}
    available.sort(key=lambda url: (rank.get(health.get(url, "pending"), 1), urls.index(url)))
    return [{
        "url": url,
        "source_type": "primary" if url == primary else "backup",
        "health": health.get(url, "pending"),
        "headers": {**item["http_headers"], **item["source_headers"].get(url, {}), **item.get("_secret_headers", {})},
    } for url in available]


def viewer_channel_dict(row, health):
    item = channel_dict(row)
    sources = _ordered_channel_sources(item, health)
    if health and not sources:
        return None
    if sources:
        item["stream_url"] = sources[0]["url"]
        item["backup_urls"] = [source["url"] for source in sources[1:]]
    item.pop("_secret_headers", None)
    item["source_health"] = [{key: value for key, value in source.items() if key != "headers"} for source in sources]
    item["health_status"] = sources[0]["health"] if sources else "pending"
    return item


@router.get("/v1/channels")
def list_channels(
    country: str | None = Query(default=None, max_length=100),
    category: str | None = Query(default=None, max_length=80),
    search: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=500, ge=1, le=1000),
):
    ensure_schema()
    clauses = ["enabled=1"]
    args: list[object] = []
    if country:
        clauses.append("country=?")
        args.append(country)
    if category:
        clauses.append("category=?")
        args.append(category)
    if search:
        clauses.append("(name LIKE ? OR country LIKE ? OR category LIKE ?)")
        term = f"%{search}%"
        args.extend([term, term, term])
    with db_connect() as db:
        rows = db.execute(
            f"SELECT * FROM channels WHERE {' AND '.join(clauses)} ORDER BY country,category,name LIMIT ?",
            (*args, limit),
        ).fetchall()
        health_rows = db.execute(
            "SELECT channel_id,stream_url,health FROM channel_stream_health"
        ).fetchall()
    health_by_channel: dict[str, dict[str, str]] = {}
    for entry in health_rows:
        health_by_channel.setdefault(entry["channel_id"], {})[entry["stream_url"]] = entry["health"]
    return {"channels": [
        item for row in rows
        if (item := viewer_channel_dict(row, health_by_channel.get(row["channel_id"], {}))) is not None
    ]}


@router.get("/v1/channels/{channel_id}/sources")
def viewer_channel_sources(channel_id: str):
    """Return this channel's currently usable primary/backups in health order."""
    ensure_schema()
    with db_connect() as db:
        row = db.execute(
            "SELECT * FROM channels WHERE channel_id=? AND enabled=1",
            (channel_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Channel not found or disabled")
        item = channel_dict(row)
        health_rows = db.execute(
            "SELECT stream_url,health,checked_at FROM channel_stream_health WHERE channel_id=?",
            (channel_id,),
        ).fetchall()
    health = {entry["stream_url"]: entry["health"] for entry in health_rows}
    sources = _ordered_channel_sources(item, health)
    if health_rows and not sources:
        return {"channel_id": channel_id, "sources": [], "health_status": "unhealthy"}
    return {
        "channel_id": channel_id,
        "sources": sources,
        "health_status": sources[0]["health"] if sources else "pending",
    }


@router.get("/v1/channels/admin")
def list_channels_admin(authorization: str | None = Header(default=None)):
    require_admin(authorization)
    ensure_schema()
    with db_connect() as db:
        rows = db.execute("SELECT * FROM channels ORDER BY country,category,name LIMIT 1000").fetchall()
    items = [channel_dict(row) for row in rows]
    for item in items:
        item.pop("_secret_headers", None)
    return {"channels": items}


@router.post("/v1/channels/bulk")
def bulk_manage_channels(payload: ChannelBulkAction, authorization: str | None = Header(default=None)):
    """Enable, disable or delete up to 500 channels in one owner action."""
    require_admin(authorization)
    ensure_schema()
    channel_ids = list(dict.fromkeys(payload.channel_ids))
    placeholders = ",".join("?" for _ in channel_ids)
    with db_connect() as db:
        if payload.action == "delete":
            cursor = db.execute(f"DELETE FROM channels WHERE channel_id IN ({placeholders})", tuple(channel_ids))
            db.execute(f"DELETE FROM channel_stream_health WHERE channel_id IN ({placeholders})", tuple(channel_ids))
            db.execute(f"DELETE FROM channel_source_events WHERE channel_id IN ({placeholders})", tuple(channel_ids))
        else:
            enabled = 1 if payload.action == "enable" else 0
            cursor = db.execute(
                f"UPDATE channels SET enabled=?,updated_at=? WHERE channel_id IN ({placeholders})",
                (enabled, now(), *channel_ids),
            )
    return {"ok": True, "action": payload.action, "requested": len(channel_ids), "affected": cursor.rowcount}


@router.post("/v1/channels")
def upsert_channel(payload: ChannelInput, authorization: str | None = Header(default=None)):
    require_admin(authorization)
    ensure_schema()
    validate_stream_url(payload.stream_url)
    headers = validate_channel_headers(payload.http_headers)
    source_headers = validate_source_headers(payload.source_headers, [payload.stream_url, *payload.backup_urls])
    encrypted_secrets = encrypt_secret_headers(payload.secret_headers)
    for backup_url in payload.backup_urls:
        validate_stream_url(backup_url)
    if payload.logo_url:
        validate_public_url(payload.logo_url)
    stamp = now()
    with db_connect() as db:
        db.execute("""
          INSERT INTO channels(channel_id,name,country,category,logo_url,stream_url,backup_urls,http_headers,source_headers,secret_headers_encrypted,stream_type,enabled,created_at,updated_at)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
          ON CONFLICT(channel_id) DO UPDATE SET
            name=excluded.name,country=excluded.country,category=excluded.category,
            logo_url=excluded.logo_url,stream_url=excluded.stream_url,
            backup_urls=excluded.backup_urls,http_headers=excluded.http_headers,source_headers=excluded.source_headers,
            secret_headers_encrypted=CASE WHEN excluded.secret_headers_encrypted!='' THEN excluded.secret_headers_encrypted ELSE channels.secret_headers_encrypted END,
            stream_type=excluded.stream_type,enabled=excluded.enabled,updated_at=excluded.updated_at
        """, (payload.channel_id,payload.name,payload.country,payload.category,payload.logo_url,
              payload.stream_url,json.dumps(payload.backup_urls),json.dumps(headers),json.dumps(source_headers),encrypted_secrets,payload.stream_type,int(payload.enabled),stamp,stamp))
    return {"ok": True, "channel_id": payload.channel_id}


@router.patch("/v1/channels/{channel_id}")
def patch_channel(channel_id: str, payload: ChannelPatch, authorization: str | None = Header(default=None)):
    require_admin(authorization)
    ensure_schema()
    values = payload.model_dump(exclude_unset=True)
    if "stream_url" in values:
        validate_stream_url(values["stream_url"])
    if "http_headers" in values:
        if values["http_headers"] is None:
            raise HTTPException(422, "http_headers must be an object")
        values["http_headers"] = json.dumps(validate_channel_headers(values["http_headers"]))
    if "backup_urls" in values:
        if len(values["backup_urls"]) > 9:
            raise HTTPException(422, "At most nine backup URLs are allowed")
        for backup_url in values["backup_urls"]:
            validate_public_url(backup_url)
        values["backup_urls"] = json.dumps(values["backup_urls"])
    if "secret_headers" in values:
        if values["secret_headers"] is None:
            raise HTTPException(422, "secret_headers must be an object")
        values["secret_headers_encrypted"] = encrypt_secret_headers(values.pop("secret_headers"))
    if "source_headers" in values:
        if values["source_headers"] is None:
            raise HTTPException(422, "source_headers must be an object")
        with db_connect() as db:
            row = db.execute("SELECT stream_url,backup_urls FROM channels WHERE channel_id=?", (channel_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Channel not found")
        current_primary = values.get("stream_url", row["stream_url"])
        current_backups = values.get("backup_urls")
        if isinstance(current_backups, str):
            current_backups = json.loads(current_backups)
        if current_backups is None:
            current_backups = json.loads(row["backup_urls"] or "[]")
        values["source_headers"] = json.dumps(validate_source_headers(values["source_headers"], [current_primary, *current_backups]))
    if values.get("logo_url"): 
        validate_public_url(values["logo_url"])
    if not values:
        raise HTTPException(400, "No channel changes supplied")
    if "enabled" in values:
        values["enabled"] = int(values["enabled"])
    values["updated_at"] = now()
    with db_connect() as db:
        cursor = db.execute(
            f"UPDATE channels SET {','.join(f'{key}=?' for key in values)} WHERE channel_id=?",
            (*values.values(), channel_id),
        )
        if cursor.rowcount == 0:
            raise HTTPException(404, "Channel not found")
    return {"ok": True, "channel_id": channel_id}


@router.delete("/v1/channels/{channel_id}")
def delete_channel(channel_id: str, authorization: str | None = Header(default=None)):
    require_admin(authorization)
    ensure_schema()
    with db_connect() as db:
        cursor = db.execute("DELETE FROM channels WHERE channel_id=?", (channel_id,))
        if cursor.rowcount == 0:
            raise HTTPException(404, "Channel not found")
        db.execute("DELETE FROM channel_stream_health WHERE channel_id=?", (channel_id,))
        db.execute("DELETE FROM channel_source_events WHERE channel_id=?", (channel_id,))
    return {"ok": True, "channel_id": channel_id}


@router.post("/v1/channels/import")
def import_channels(payload: ChannelImport, authorization: str | None = Header(default=None)):
    require_admin(authorization)
    ensure_schema()
    stamp = now()
    accepted = []
    for item in payload.channels:
        validate_stream_url(item.stream_url)
        headers = validate_channel_headers(item.http_headers)
        source_headers = validate_source_headers(item.source_headers, [item.stream_url, *item.backup_urls])
        for backup_url in item.backup_urls:
            validate_public_url(backup_url)
        if item.logo_url:
            validate_public_url(item.logo_url)
        encrypted_secrets = encrypt_secret_headers(item.secret_headers)
        accepted.append((item.channel_id,item.name,item.country,item.category,item.logo_url,
                         item.stream_url,json.dumps(item.backup_urls),json.dumps(headers),json.dumps(source_headers),encrypted_secrets,item.stream_type,int(item.enabled),stamp,stamp))
    with db_connect() as db:
        db.executemany("""
          INSERT INTO channels(channel_id,name,country,category,logo_url,stream_url,backup_urls,http_headers,source_headers,secret_headers_encrypted,stream_type,enabled,created_at,updated_at)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
          ON CONFLICT(channel_id) DO UPDATE SET
            name=excluded.name,country=excluded.country,category=excluded.category,
            logo_url=excluded.logo_url,stream_url=excluded.stream_url,
            backup_urls=excluded.backup_urls,http_headers=excluded.http_headers,source_headers=excluded.source_headers,
            secret_headers_encrypted=CASE WHEN excluded.secret_headers_encrypted!='' THEN excluded.secret_headers_encrypted ELSE channels.secret_headers_encrypted END,
            stream_type=excluded.stream_type,
            enabled=excluded.enabled,updated_at=excluded.updated_at
        """, accepted)
    return {"ok": True, "imported": len(accepted)}


async def _probe_channel_url(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str] | None = None,
) -> tuple[bool, str]:
    return await probe_http_media(client, url, headers)


async def check_channel_sources() -> dict[str, int]:
    """Probe enabled channel primary/backups with bounded concurrency."""
    ensure_schema()
    with db_connect() as db:
        rows = db.execute(
            "SELECT channel_id,stream_url,backup_urls,http_headers,source_headers,secret_headers_encrypted FROM channels WHERE enabled=1 "
            "ORDER BY updated_at DESC LIMIT 1000"
        ).fetchall()
    semaphore = asyncio.Semaphore(8)
    timeout = httpx.Timeout(8.0, connect=4.0)
    limits = httpx.Limits(max_connections=8, max_keepalive_connections=4)
    results: list[tuple[str, str, bool, str]] = []
    candidates: list[tuple[str, str, str | None, dict[str, str]]] = []
    with db_connect() as db:
        checked = {
            (entry["channel_id"], entry["stream_url"]): entry["checked_at"]
            for entry in db.execute(
                "SELECT channel_id,stream_url,checked_at FROM channel_stream_health"
            ).fetchall()
        }
    for row in rows:
        try:
            backups = json.loads(row["backup_urls"] or "[]")
        except (TypeError, ValueError):
            backups = []
        try:
            headers = validate_channel_headers(json.loads(row["http_headers"] or "{}"))
        except (TypeError, ValueError, HTTPException):
            headers = {}
        try:
            source_headers = json.loads(row["source_headers"] or "{}")
        except (TypeError, ValueError):
            source_headers = {}
        secret_headers = decrypt_secret_headers(row["secret_headers_encrypted"])
        urls = [row["stream_url"], *[item for item in backups if isinstance(item, str)]]
        for url in dict.fromkeys(urls):
            if url and not url.startswith("/v1/xtream/live/") and urlsplit(url).scheme.lower() in {"http", "https"}:
                per_url = validate_channel_headers(source_headers.get(url, {})) if isinstance(source_headers.get(url, {}), dict) else {}
                candidates.append((row["channel_id"], url, checked.get((row["channel_id"], url)), {**headers, **per_url, **secret_headers}))
    candidates.sort(key=lambda item: item[2] or "")
    candidates = candidates[:CHANNEL_PROBE_BATCH_SIZE]

    async with httpx.AsyncClient(
        timeout=timeout, limits=limits, follow_redirects=False
    ) as client:
        async def run_one(channel_id: str, url: str, headers: dict[str, str]):
            async with semaphore:
                ok, error = await _probe_channel_url(client, url, headers)
                results.append((channel_id, url, ok, error))

        await asyncio.gather(*(run_one(channel_id, url, headers) for channel_id, url, _, headers in candidates))

    checked_at = now()
    healthy = unhealthy = degraded = 0
    with db_connect() as db:
        for channel_id, url, ok, error in results:
            old = db.execute(
                "SELECT health,consecutive_failures FROM channel_stream_health "
                "WHERE channel_id=? AND stream_url=?",
                (channel_id, url),
            ).fetchone()
            failures = 0 if ok else (old["consecutive_failures"] if old else 0) + 1
            state = "healthy" if ok else ("unhealthy" if failures >= 2 else "degraded")
            previous_state = old["health"] if old else "pending"
            if state != previous_state:
                event_name = "recovered" if state == "healthy" and previous_state in {"degraded", "unhealthy"} else "status_changed"
                db.execute(
                    "INSERT INTO channel_source_events(channel_id,stream_url,event,health,reason,created_at) VALUES(?,?,?,?,?,?)",
                    (channel_id, url, event_name, state, error, checked_at),
                )
            db.execute("""
              INSERT INTO channel_stream_health(
                channel_id,stream_url,health,consecutive_failures,checked_at,last_error
              ) VALUES(?,?,?,?,?,?)
              ON CONFLICT(channel_id,stream_url) DO UPDATE SET
                health=excluded.health,
                consecutive_failures=excluded.consecutive_failures,
                checked_at=excluded.checked_at,last_error=excluded.last_error
            """, (channel_id, url, state, failures, checked_at, error))
            if state == "healthy":
                healthy += 1
            elif state == "degraded":
                degraded += 1
            else:
                unhealthy += 1
        db.execute("""
          DELETE FROM channel_source_events
          WHERE id NOT IN (SELECT id FROM channel_source_events ORDER BY id DESC LIMIT 5000)
        """)

    if results:
        record = f"checked={len(results)};healthy={healthy};degraded={degraded};unhealthy={unhealthy}"
        # Avoid flooding the event log; one summary per monitoring cycle.
        with db_connect() as db:
            db.execute(
                "INSERT INTO events(level,event,details,created_at) VALUES(?,?,?,?)",
                ("INFO" if unhealthy == 0 else "WARNING",
                 "channel_stream_health_cycle", record, checked_at),
            )
    return {"checked": len(results), "healthy": healthy,
            "degraded": degraded, "unhealthy": unhealthy}


@router.get("/v1/channels/health/admin")
def channel_health_admin(authorization: str | None = Header(default=None)):
    require_admin(authorization)
    ensure_schema()
    with db_connect() as db:
        rows = db.execute("""
          SELECT c.channel_id,c.name,c.country,c.enabled,
                 COUNT(h.stream_url) AS source_count,
                 SUM(CASE WHEN h.health='healthy' THEN 1 ELSE 0 END) AS healthy_count,
                 SUM(CASE WHEN h.health='degraded' THEN 1 ELSE 0 END) AS degraded_count,
                 SUM(CASE WHEN h.health='unhealthy' THEN 1 ELSE 0 END) AS unhealthy_count,
                 MAX(h.checked_at) AS checked_at
          FROM channels c LEFT JOIN channel_stream_health h ON h.channel_id=c.channel_id
          GROUP BY c.channel_id ORDER BY c.country,c.name LIMIT 1000
        """).fetchall()
        source_rows = db.execute("""
          SELECT h.channel_id,h.stream_url,h.health,h.consecutive_failures,
                 h.checked_at,h.last_error,c.stream_url AS primary_url
          FROM channel_stream_health h
          JOIN channels c ON c.channel_id=h.channel_id
          ORDER BY c.country,c.name,h.stream_url
        """).fetchall()
        history_rows = db.execute("""
          SELECT channel_id,stream_url,event,health,reason,created_at
          FROM channel_source_events ORDER BY id DESC LIMIT 500
        """).fetchall()
    sources_by_channel: dict[str, list[dict]] = {}
    events_by_channel: dict[str, list[dict]] = {}
    for source in source_rows:
        item = dict(source)
        item["source_type"] = "primary" if item["stream_url"] == item["primary_url"] else "backup"
        sources_by_channel.setdefault(item["channel_id"], []).append(item)
    for event in history_rows:
        item = dict(event)
        events_by_channel.setdefault(item["channel_id"], []).append(item)
    return {
        "channels": [
            {
                **dict(row),
                "sources": sources_by_channel.get(row["channel_id"], []),
                "recent_events": events_by_channel.get(row["channel_id"], []),
            }
            for row in rows
        ],
    }


@router.post("/v1/channels/health/check")
async def check_channel_health_now(authorization: str | None = Header(default=None)):
    require_admin(authorization)
    return {"ok": True, **(await check_channel_sources())}

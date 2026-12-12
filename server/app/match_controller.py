"""Dedicated match-controller bot and durable match-status notification worker.

The existing trusted provider/status engine remains authoritative. This module
only consumes its transactional outbox and exposes read-only match commands.
It can run as a supervised task in the API process or as a separate process
when the database is shared by the deployment.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from .database import connect_sqlite

logger = logging.getLogger("cricket_guru.match_controller")
DB_PATH = Path(os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3"))
BOT_TOKEN_ENV = "CRICKET_GURU_MATCH_CONTROLLER_BOT_TOKEN"
OWNER_ID_ENV = "CRICKET_GURU_MATCH_CONTROLLER_OWNER_USER_ID"
ENABLED_ENV = "CRICKET_GURU_MATCH_CONTROLLER_ENABLED"
POLL_SECONDS = max(15, min(int(os.getenv("CRICKET_GURU_MATCH_CONTROLLER_POLL_SECONDS", "60")), 300))
LEASE_SECONDS = 60
WORKER_ID = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_schema(db) -> None:
    db.executescript("""
    CREATE TABLE IF NOT EXISTS match_controller_outbox (
      event_key TEXT PRIMARY KEY,
      match_id TEXT NOT NULL,
      match_title TEXT NOT NULL,
      previous_status TEXT NOT NULL,
      new_status TEXT NOT NULL,
      transition_at TEXT NOT NULL,
      attempts INTEGER NOT NULL DEFAULT 0,
      next_attempt_at TEXT NOT NULL,
      sent_at TEXT,
      last_error TEXT NOT NULL DEFAULT '',
      created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_match_controller_outbox_pending
      ON match_controller_outbox(sent_at,next_attempt_at);
    CREATE TABLE IF NOT EXISTS match_controller_bot_state (
      key TEXT PRIMARY KEY,
      value TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS match_controller_leases (
      lease_name TEXT PRIMARY KEY,
      owner_id TEXT NOT NULL,
      expires_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    );
    """)


def worker_enabled() -> bool:
    return os.getenv(ENABLED_ENV, "0").strip().lower() in {"1", "true", "yes", "on"}


def configured() -> bool:
    return (
        worker_enabled()
        and bool(os.getenv(BOT_TOKEN_ENV, "").strip())
        and os.getenv(OWNER_ID_ENV, "").strip().isdigit()
    )


def _read_only_status() -> str:
    with connect_sqlite(DB_PATH, timeout=10) as db:
        ensure_schema(db)
        rows = db.execute(
            "SELECT status,COUNT(*) AS amount FROM matches "
            "GROUP BY status ORDER BY status"
        ).fetchall()
        counts = {str(row["status"]): int(row["amount"]) for row in rows}
        latest = db.execute(
            "SELECT value FROM settings WHERE key='match_status_sync_status'"
        ).fetchone()
        source_ready = db.execute(
            "SELECT COUNT(*) AS amount FROM stream_sources s "
            "JOIN matches m ON m.id=s.match_id "
            "WHERE m.status='live' AND s.source_type='live' "
            "AND s.approved=1 AND s.enabled=1 AND s.health='healthy'"
        ).fetchone()["amount"]
    try:
        sync = json.loads(latest["value"]) if latest else {}
    except (TypeError, ValueError):
        sync = {}
    return (
        "Cricket Guru Match Controller\n"
        f"Live: {counts.get('live', 0)} | Upcoming: {counts.get('upcoming', 0)} | "
        f"Finished: {counts.get('finished', 0)}\n"
        f"Healthy approved live sources: {int(source_ready or 0)}\n"
        f"Last status check: {sync.get('last_attempt_at', 'not yet checked')}\n"
        f"Provider checked: {sync.get('checked', 0)} | Changed: {sync.get('changed', 0)} | "
        f"Rejected: {sync.get('rejected', 0)}"
    )


def _eligible_live_source_count(match_id: str) -> int:
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=180)).isoformat()
    with connect_sqlite(DB_PATH, timeout=10) as db:
        row = db.execute(
            "SELECT COUNT(*) AS amount FROM stream_sources "
            "WHERE match_id=? AND source_type='live' AND approved=1 AND enabled=1 "
            "AND health='healthy' AND checked_at IS NOT NULL AND checked_at>=?",
            (match_id, cutoff),
        ).fetchone()
    return int(row["amount"] or 0)


def _matches_report() -> str:
    with connect_sqlite(DB_PATH, timeout=10) as db:
        rows = db.execute(
            "SELECT id,title,status,scheduled_at FROM matches "
            "WHERE status IN ('upcoming','live') "
            "ORDER BY CASE status WHEN 'live' THEN 0 ELSE 1 END,scheduled_at LIMIT 20"
        ).fetchall()
    if not rows:
        return "No live or upcoming matches are currently registered."
    lines = ["Cricket Guru — Live & Upcoming Matches"]
    for row in rows:
        lines.append(
            f"{row['status'].upper()} | {row['id']} | {row['title']} | "
            f"{row['scheduled_at'] or 'TBA'}"
        )
    return "\n".join(lines)


async def _telegram_call(client: httpx.AsyncClient, method: str, payload: dict) -> dict:
    token = os.getenv(BOT_TOKEN_ENV, "").strip()
    response = await client.post(
        f"https://api.telegram.org/bot{token}/{method}", json=payload
    )
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or data.get("ok") is not True:
        raise RuntimeError("telegram_api_rejected")
    return data


async def _send(client: httpx.AsyncClient, chat_id: str, message: str) -> None:
    await _telegram_call(client, "sendMessage", {
        "chat_id": chat_id, "text": message[:3900], "disable_web_page_preview": True,
    })


def _command_response(text: str) -> str:
    command = text.strip().split()[0].split("@", 1)[0].lower() if text.strip() else ""
    if command in {"/start", "/help"}:
        return (
            "Cricket Guru Match Controller\n"
            "এই বট শুধু ম্যাচ অটোমেশন পর্যবেক্ষণ করে।\n"
            "/status — অটোমেশন ও ম্যাচের অবস্থা\n"
            "/matches — Live ও Upcoming ম্যাচ\n"
            "ম্যাচের Status পরিবর্তন হয় Trusted Provider API থেকে।"
        )
    if command == "/status":
        return _read_only_status()
    if command == "/matches":
        return _matches_report()
    return "এই বটে শুধু /status, /matches ও /help কমান্ড চালু আছে।"


async def _poll_updates(client: httpx.AsyncClient) -> dict[str, int]:
    token = os.getenv(BOT_TOKEN_ENV, "").strip()
    owner_id = os.getenv(OWNER_ID_ENV, "").strip()
    with connect_sqlite(DB_PATH, timeout=10) as db:
        ensure_schema(db)
        row = db.execute(
            "SELECT value FROM match_controller_bot_state WHERE key='last_update_id'"
        ).fetchone()
        offset = int(row["value"]) + 1 if row else 0
    response = await client.get(
        f"https://api.telegram.org/bot{token}/getUpdates",
        params={"offset": offset, "limit": 25, "timeout": 0, "allowed_updates": '["message"]'},
    )
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or data.get("ok") is not True:
        raise RuntimeError("telegram_poll_rejected")
    updates = data.get("result") if isinstance(data.get("result"), list) else []
    processed = 0
    for update in updates:
        if not isinstance(update, dict) or not isinstance(update.get("update_id"), int):
            continue
        update_id = int(update["update_id"])
        message = update.get("message") if isinstance(update.get("message"), dict) else {}
        sender = message.get("from") if isinstance(message.get("from"), dict) else {}
        chat = message.get("chat") if isinstance(message.get("chat"), dict) else {}
        text_value = message.get("text")
        if (str(sender.get("id", "")) == owner_id
                and str(chat.get("type", "")) == "private"
                and isinstance(text_value, str)):
            await _send(client, str(chat.get("id")), _command_response(text_value))
        with connect_sqlite(DB_PATH, timeout=10) as db:
            ensure_schema(db)
            db.execute(
                "INSERT INTO match_controller_bot_state(key,value) VALUES('last_update_id',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(update_id),),
            )
        processed += 1
    return {"received": len(updates), "processed": processed}


async def _dispatch_outbox(client: httpx.AsyncClient, limit: int = 10) -> dict[str, int]:
    token = os.getenv(BOT_TOKEN_ENV, "").strip()
    owner_id = os.getenv(OWNER_ID_ENV, "").strip()
    stamp = _now()
    with connect_sqlite(DB_PATH, timeout=10) as db:
        ensure_schema(db)
        rows = db.execute(
            "SELECT event_key,match_id,match_title,previous_status,new_status,"
            "transition_at,attempts FROM match_controller_outbox "
            "WHERE sent_at IS NULL AND next_attempt_at<=? "
            "ORDER BY created_at LIMIT ?", (stamp, min(max(limit, 1), 25))
        ).fetchall()
    sent = failed = 0
    for row in rows:
        title = str(row["match_title"])[:140]
        if row["new_status"] == "live":
            ready_sources = _eligible_live_source_count(str(row["match_id"]))
            source_note = (
                f"Player-ready approved sources: {ready_sources}"
                if ready_sources else
                "Player-ready sources: 0 (waiting for an approved, healthy source check)"
            )
            message = (
                "🏏 MATCH LIVE\n"
                f"{title}\nMatch ID: {row['match_id']}\n"
                f"{source_note}\n"
                "The Viewer Player reads eligible links automatically from the existing API."
            )
        else:
            message = (
                "🏁 MATCH FINISHED\n"
                f"{title}\nMatch ID: {row['match_id']}\n"
                f"Verified finish time: {row['transition_at']}"
            )
        try:
            await _send(client, owner_id, message)
            with connect_sqlite(DB_PATH, timeout=10) as db:
                ensure_schema(db)
                db.execute(
                    "UPDATE match_controller_outbox SET sent_at=?,last_error='' "
                    "WHERE event_key=? AND sent_at IS NULL", (_now(), row["event_key"])
                )
            sent += 1
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            attempts = int(row["attempts"] or 0) + 1
            delay = min(3600, 30 * (2 ** min(attempts - 1, 7)))
            next_at = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()
            with connect_sqlite(DB_PATH, timeout=10) as db:
                ensure_schema(db)
                db.execute(
                    "UPDATE match_controller_outbox SET attempts=?,next_attempt_at=?,last_error=? "
                    "WHERE event_key=? AND sent_at IS NULL",
                    (attempts, next_at, type(exc).__name__, row["event_key"]),
                )
            failed += 1
    return {"sent": sent, "failed": failed, "pending": max(0, len(rows) - sent - failed)}


def _acquire_lease() -> bool:
    stamp = datetime.now(timezone.utc)
    now_text = stamp.isoformat()
    expires = (stamp + timedelta(seconds=LEASE_SECONDS)).isoformat()
    with connect_sqlite(DB_PATH, timeout=10) as db:
        ensure_schema(db)
        cursor = db.execute(
            "INSERT INTO match_controller_leases(lease_name,owner_id,expires_at,updated_at) "
            "VALUES('match_controller',?,?,?) "
            "ON CONFLICT(lease_name) DO UPDATE SET owner_id=excluded.owner_id,"
            "expires_at=excluded.expires_at,updated_at=excluded.updated_at "
            "WHERE match_controller_leases.expires_at<=?",
            (WORKER_ID, expires, now_text, now_text),
        )
        row = db.execute(
            "SELECT owner_id FROM match_controller_leases WHERE lease_name='match_controller'"
        ).fetchone()
    return bool(row and row["owner_id"] == WORKER_ID)


def _release_lease() -> None:
    with connect_sqlite(DB_PATH, timeout=10) as db:
        ensure_schema(db)
        db.execute(
            "DELETE FROM match_controller_leases WHERE lease_name='match_controller' AND owner_id=?",
            (WORKER_ID,),
        )


async def run_once() -> dict[str, Any]:
    if not worker_enabled():
        return {"enabled": False, "reason": "worker_disabled"}
    if not _acquire_lease():
        return {"enabled": True, "lease": "held_elsewhere"}
    try:
        # The existing trusted Provider API and status engine remain authoritative.
        # The Admin setting match_status_automation_enabled still gates transitions.
        from .match_status import sync_match_statuses
        status = await sync_match_statuses()
        if not configured():
            return {"enabled": True, "status_sync": status, "bot_configured": False}
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(8.0, connect=3.0),
            follow_redirects=False, trust_env=False,
        ) as client:
            outbox = await _dispatch_outbox(client)
            updates = await _poll_updates(client)
        return {"enabled": True, "status_sync": status, "outbox": outbox,
                "updates": updates, "bot_configured": True}
    finally:
        _release_lease()


async def run_forever() -> None:
    """Portable controller loop; safe to supervise in-process or run as a worker."""
    logger.info("Match Controller worker starting; enabled=%s; bot_configured=%s",
                worker_enabled(), configured())
    while True:
        try:
            result = await run_once()
            if result.get("enabled") and (
                result.get("status_sync", {}).get("changed")
                or result.get("outbox", {}).get("failed")
                or result.get("updates", {}).get("processed")
            ):
                logger.info("Match Controller cycle: %s", result)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Match Controller cycle failed: %s", type(exc).__name__)
        await asyncio.sleep(POLL_SECONDS)


if __name__ == "__main__":
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    asyncio.run(run_forever())

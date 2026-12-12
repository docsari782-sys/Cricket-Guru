"""Trusted provider-driven match status transitions.

The status feed is opt-in and shares the encrypted trusted-provider endpoint.
Only exact-match, explicit upcoming->live or live->finished signals are applied.
"""
from __future__ import annotations

import os
import hashlib
from datetime import datetime, timezone
from typing import Any

import httpx

from .database import connect_sqlite
from .provider_config import load_provider_config


def _aware_iso(value: Any, field: str = "finished_at") -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field}_required")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field}_invalid") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field}_timezone_required")
    return parsed.astimezone(timezone.utc).isoformat()


def normalize_status_payload(payload: Any, expected_match_id: str, current_status: str) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("invalid_provider_response")
    if payload.get("match_id") != expected_match_id:
        raise ValueError("provider_match_id_mismatch")
    source = payload.get("source")
    if not isinstance(source, str) or not source.strip() or len(source.strip()) > 160:
        raise ValueError("provider_source_missing")
    status = str(payload.get("status", "")).strip().lower()
    if status not in {"upcoming", "live", "in_progress", "ongoing", "finished", "complete", "completed"}:
        raise ValueError("provider_status_unknown")
    if current_status == "upcoming" and status in {"live", "in_progress", "ongoing"}:
        started_at = _aware_iso(payload.get("started_at"), "started_at")
        return {"status": "live", "source": source.strip(),
                "started_at": started_at, "finished_at": None}
    if current_status == "live" and status in {"finished", "complete", "completed"}:
        return {"status": "finished", "source": source.strip(),
                "finished_at": _aware_iso(payload.get("finished_at"))}
    return {"status": None, "source": source.strip(), "started_at": None, "finished_at": None}


def apply_status_transition(match_id: str, expected_status: str, transition: dict,
                            db_path: str | None = None) -> bool:
    if expected_status not in {"upcoming", "live"} or transition.get("status") not in {"live", "finished"}:
        return False
    if expected_status == "upcoming" and transition["status"] != "live":
        return False
    if expected_status == "live" and transition["status"] != "finished":
        return False
    path = db_path or os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3")
    now = datetime.now(timezone.utc).isoformat()
    with connect_sqlite(path, timeout=20) as db:
        db.execute("""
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
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_match_controller_outbox_pending
            ON match_controller_outbox(sent_at,next_attempt_at)
        """)
        if transition["status"] == "finished":
            cursor = db.execute(
                """UPDATE matches SET status='finished',finished_at=?,updated_at=?,
                   status_verified=1,verification_source=?,verified_at=?
                   WHERE id=? AND status='live'""",
                (transition["finished_at"], now, transition["source"], now, match_id),
            )
        else:
            cursor = db.execute(
                """UPDATE matches SET status='live',started_at=?,updated_at=?
                   WHERE id=? AND status='upcoming'""",
                (transition["started_at"], now, match_id),
            )
        changed = cursor.rowcount == 1
        if changed:
            match = db.execute("SELECT title FROM matches WHERE id=?", (match_id,)).fetchone()
            title = str(match["title"]) if match else match_id
            event_key = hashlib.sha256(
                f"match-status:{match_id}:{expected_status}:{transition['status']}:{now}".encode("utf-8")
            ).hexdigest()
            provider_transition_at = (
                transition.get("started_at") if transition["status"] == "live"
                else transition.get("finished_at")
            ) or now
            db.execute(
                """INSERT OR IGNORE INTO match_controller_outbox
                   (event_key,match_id,match_title,previous_status,new_status,
                    transition_at,next_attempt_at,created_at)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (event_key, match_id, title, expected_status, transition["status"],
                 provider_transition_at, now, now),
            )
    if changed:
        try:
            from .notifications import publish_match_status_change
            publish_match_status_change(
                match_id, _match_title(path, match_id), expected_status,
                transition["status"], now,
            )
        except Exception:
            # A notification failure must not roll back an authoritative status change.
            pass
    return changed


def _match_title(path: str, match_id: str) -> str:
    with connect_sqlite(path, timeout=20) as db:
        row = db.execute("SELECT title FROM matches WHERE id=?", (match_id,)).fetchone()
    return str(row["title"]) if row else match_id


async def _sync_match_statuses() -> dict:
    """Poll exact upcoming/live matches when Owner enables it in Admin Panel."""
    path = os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3")
    with connect_sqlite(path, timeout=20) as db:
        row = db.execute(
            "SELECT value FROM settings WHERE key='match_status_automation_enabled'"
        ).fetchone()
    if not row or row["value"] != "1":
        return {"enabled": False, "checked": 0, "changed": 0, "rejected": 0}
    path = os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3")
    try:
        config = load_provider_config(path)
    except RuntimeError:
        return {"enabled": True, "checked": 0, "changed": 0, "rejected": 1,
                "error": "provider_secret_decryption_failed"}
    if not config["url"] or not config["enabled"] or not config["url"].lower().startswith("https://"):
        return {"enabled": True, "checked": 0, "changed": 0, "rejected": 0,
                "error": "trusted_provider_not_enabled"}
    with connect_sqlite(path, timeout=20) as db:
        matches = db.execute(
            "SELECT id,title,sport,status FROM matches WHERE status IN ('upcoming','live') "
            "ORDER BY scheduled_at LIMIT 100"
        ).fetchall()
    headers = {"Accept": "application/json"}
    if config["token"]:
        headers["Authorization"] = f"Bearer {config['token']}"
    changed = rejected = accepted = 0
    failures = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(8.0), follow_redirects=False, trust_env=False) as client:
        for match in matches:
            try:
                response = await client.get(
                    config["url"],
                    params={"operation": "match_status", "match_id": match["id"],
                            "title": match["title"], "sport": match["sport"]},
                    headers=headers,
                )
                response.raise_for_status()
                if len(response.content) > 64_000:
                    raise ValueError("provider_response_too_large")
                transition = normalize_status_payload(response.json(), match["id"], match["status"])
                accepted += 1
                if transition["status"] and apply_status_transition(
                    match["id"], match["status"], transition, path
                ):
                    changed += 1
            except (httpx.HTTPError, ValueError, TypeError) as exc:
                rejected += 1
                if isinstance(exc, httpx.TimeoutException):
                    failures.append("provider_timeout")
                elif isinstance(exc, httpx.HTTPStatusError):
                    failures.append(f"provider_http_{exc.response.status_code}")
                elif isinstance(exc, httpx.HTTPError):
                    failures.append("provider_network_error")
                else:
                    failures.append(str(exc)[:100])
    return {"enabled": True, "checked": len(matches), "accepted": accepted,
            "changed": changed, "rejected": rejected, "failures": failures[-10:]}



async def sync_match_statuses() -> dict:
    """Persist a compact health record for the Admin Panel."""
    from datetime import datetime, timezone
    import json

    result = await _sync_match_statuses()
    path = os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3")
    record = {
        **result,
        "last_attempt_at": datetime.now(timezone.utc).isoformat(),
    }
    with connect_sqlite(path, timeout=20) as db:
        db.execute(
            "INSERT INTO settings(key,value) VALUES('match_status_sync_status',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (json.dumps(record, ensure_ascii=False),),
        )
    return result

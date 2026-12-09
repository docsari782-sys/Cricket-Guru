"""Owner-confirmed, expiring AI action proposals.

AI may create a preview request. Only the authenticated Owner can approve it.
Every approval rechecks the target's current state and executes one allow-listed
operation with a verified result and audit receipt.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from .database import connect_sqlite
from .security import require_owner_access

router = APIRouter()
TTL_SECONDS = 15 * 60
MAX_PENDING = 50
ALLOWED_ACTIONS = {"create_match", "set_match_status", "set_channel_enabled"}


def _db() -> sqlite3.Connection:
    path = Path(os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3"))
    db = connect_sqlite(path, timeout=10, isolation_level=None)
    db.execute("""
      CREATE TABLE IF NOT EXISTS ai_owner_action_requests (
        action_id TEXT PRIMARY KEY,
        action_type TEXT NOT NULL,
        arguments_json TEXT NOT NULL,
        summary TEXT NOT NULL,
        confirmation TEXT NOT NULL,
        status TEXT NOT NULL,
        created_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        reviewed_at REAL,
        result_json TEXT,
        error TEXT NOT NULL DEFAULT ''
      )
    """)
    db.execute("CREATE INDEX IF NOT EXISTS idx_ai_owner_action_status ON ai_owner_action_requests(status,created_at)")
    db.execute("""
      CREATE TABLE IF NOT EXISTS ai_owner_action_audit (
        audit_id TEXT PRIMARY KEY,
        action_id TEXT NOT NULL,
        event TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL
      )
    """)
    return db


def _audit(db: sqlite3.Connection, action_id: str, event: str, detail: str = "") -> None:
    db.execute(
        "INSERT INTO ai_owner_action_audit(audit_id,action_id,event,detail,created_at) VALUES(?,?,?,?,?)",
        (uuid.uuid4().hex, action_id, event[:48], detail[:500], time.time()),
    )


def _validate_action(action_type: str, args: dict[str, Any]) -> tuple[dict[str, Any], str]:
    if action_type not in ALLOWED_ACTIONS:
        raise ValueError("Unsupported AI action")
    if not isinstance(args, dict):
        raise ValueError("Action arguments must be an object")
    if action_type == "create_match":
        allowed = {"title", "sport", "status", "scheduled_at", "finished_at"}
        if set(args) - allowed:
            raise ValueError("Unsupported match fields")
        title, sport, status = args.get("title"), args.get("sport"), args.get("status")
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 240:
            raise ValueError("Match title must contain 1-240 characters")
        if not isinstance(sport, str) or not sport.strip() or len(sport.strip()) > 80:
            raise ValueError("Sport must contain 1-80 characters")
        if status not in {"upcoming", "live", "finished"}:
            raise ValueError("Invalid match status")
        def normalise(field: str) -> str | None:
            value = args.get(field)
            if value in (None, ""):
                return None
            if not isinstance(value, str) or len(value) > 64:
                raise ValueError(field + " must be an ISO-8601 timestamp")
            from datetime import datetime, timezone
            try:
                parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError(field + " must be an ISO-8601 timestamp") from exc
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError(field + " must include a timezone offset")
            return parsed.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        scheduled = normalise("scheduled_at")
        finished = normalise("finished_at")
        if status == "upcoming" and not scheduled:
            raise ValueError("Upcoming matches require a timezone-aware scheduled_at")
        if status != "finished" and finished:
            raise ValueError("finished_at is only valid for finished matches")
        clean = {"title": title.strip(), "sport": sport.strip(), "status": status,
                 "scheduled_at": scheduled, "finished_at": finished}
        return clean, f"Create match: {clean['title']} • {clean['sport']} • {status} • {scheduled or 'no kickoff'}"
    if action_type == "set_match_status":
        if set(args) != {"match_id", "target_status"}:
            raise ValueError("match_id and target_status are required")
        match_id, target = args.get("match_id"), args.get("target_status")
        if not isinstance(match_id, str) or not match_id.strip() or len(match_id.strip()) > 128:
            raise ValueError("Exact match_id is required")
        if target not in {"live", "finished"}:
            raise ValueError("Only upcoming-to-live or live-to-finished is allowed")
        from . import main as app_main
        with app_main.connect() as db:
            row = db.execute("SELECT id,title,status FROM matches WHERE id=?", (match_id.strip(),)).fetchone()
        if row is None:
            raise ValueError("Exact match was not found")
        expected = "upcoming" if target == "live" else "live"
        if row["status"] != expected:
            raise ValueError(f"Match must currently be {expected} before it can become {target}")
        clean = {"match_id": match_id.strip(), "target_status": target, "expected_status": expected}
        return clean, f"Change match {match_id.strip()} ({row['title']}) from {expected} to {target}"
    if set(args) != {"channel_id", "enabled"}:
        raise ValueError("channel_id and enabled are required")
    channel_id, enabled = args.get("channel_id"), args.get("enabled")
    if not isinstance(channel_id, str) or not channel_id or len(channel_id) > 120 or not all(ch.isalnum() or ch in "._-" for ch in channel_id):
        raise ValueError("Invalid channel_id")
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean")
    from . import channels as channel_module
    channel_module.ensure_schema()
    with channel_module.db_connect() as db:
        row = db.execute("SELECT channel_id,name,enabled FROM channels WHERE channel_id=?", (channel_id,)).fetchone()
    if row is None:
        raise ValueError("Exact channel was not found")
    clean = {"channel_id": channel_id, "enabled": enabled, "expected_enabled": bool(row["enabled"])}
    return clean, f"{'Enable' if enabled else 'Disable'} channel {channel_id} ({row['name']})"


def create_action_request(action_type: str, arguments: dict[str, Any]) -> dict[str, Any]:
    clean, summary = _validate_action(action_type, arguments)
    action_id = "cga-" + uuid.uuid4().hex[:20]
    confirmation = "APPROVE " + action_id
    now = time.time()
    with _db() as db:
        pending = db.execute(
            "SELECT COUNT(*) FROM ai_owner_action_requests WHERE status='pending_owner_approval' AND expires_at>?",
            (now,),
        ).fetchone()[0]
        if pending >= MAX_PENDING:
            raise ValueError("Owner action queue is full")
        db.execute(
            "INSERT INTO ai_owner_action_requests(action_id,action_type,arguments_json,summary,confirmation,status,created_at,expires_at) VALUES(?,?,?,?,?,'pending_owner_approval',?,?)",
            (action_id, action_type, json.dumps(clean, ensure_ascii=False, sort_keys=True),
             summary, confirmation, now, now + TTL_SECONDS),
        )
        _audit(db, action_id, "proposed", summary)
    return {
        "action_id": action_id, "action_type": action_type, "summary": summary,
        "status": "pending_owner_approval", "requires_owner_confirmation": True,
        "confirmation_phrase": confirmation, "expires_at": now + TTL_SECONDS,
        "executed": False,
    }


def list_action_requests(authorization: str | None = None) -> dict[str, Any]:
    require_owner_access(authorization)
    now = time.time()
    with _db() as db:
        db.execute(
            "UPDATE ai_owner_action_requests SET status='expired' WHERE status='pending_owner_approval' AND expires_at<=?",
            (now,),
        )
        rows = db.execute(
            "SELECT action_id,action_type,summary,confirmation,status,created_at,expires_at,reviewed_at,result_json,error "
            "FROM ai_owner_action_requests ORDER BY created_at DESC LIMIT 50"
        ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["result"] = json.loads(item.pop("result_json")) if item.get("result_json") else None
        items.append(item)
    return {"actions": items}


class ActionReview(BaseModel):
    decision: Literal["approve", "reject"]
    confirmation: str = Field(min_length=1, max_length=80)


def _execute(action_type: str, args: dict[str, Any]) -> dict[str, Any]:
    # Revalidate target state at execution time; stale proposals never overwrite.
    if action_type == "create_match":
        clean, _ = _validate_action(action_type, args)
        from . import main as app_main
        match_id = "cg-ai-" + uuid.uuid4().hex[:20]
        payload = app_main.MatchInput(
            id=match_id, title=clean["title"], sport=clean["sport"], status=clean["status"],
            scheduled_at=clean["scheduled_at"], finished_at=clean["finished_at"], stream_url="",
        )
        created = app_main.create_match_record(payload)
        verified = app_main.viewer_match_detail(match_id).get("match", {})
        if verified.get("id") != match_id or verified.get("status") != clean["status"]:
            raise RuntimeError("Match creation could not be verified")
        return {"created": True, "verified": True, "match_id": created["id"],
                "title": clean["title"], "sport": clean["sport"], "status": clean["status"]}
    if action_type == "set_match_status":
        clean, _ = _validate_action(action_type, {
            "match_id": args["match_id"], "target_status": args["target_status"]
        })
        from . import main as app_main
        with app_main.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status FROM matches WHERE id=?", (clean["match_id"],)).fetchone()
            if row is None or row["status"] != args["expected_status"]:
                raise RuntimeError("Match status changed after the proposal; create a new request")
            stamp = app_main.utc_now()
            if clean["target_status"] == "live":
                db.execute("UPDATE matches SET status='live',updated_at=? WHERE id=? AND status='upcoming'",
                           (stamp, clean["match_id"]))
            else:
                db.execute("UPDATE matches SET status='finished',finished_at=?,updated_at=? WHERE id=? AND status='live'",
                           (stamp, stamp, clean["match_id"]))
            saved = db.execute("SELECT status,finished_at FROM matches WHERE id=?", (clean["match_id"],)).fetchone()
        if not saved or saved["status"] != clean["target_status"]:
            raise RuntimeError("Match status update could not be verified")
        app_main._clear_match_catalogue_cache()
        app_main.record_event("INFO", "ai_match_status_changed",
                              f"{clean['match_id']}:{args['expected_status']}->{clean['target_status']}")
        return {"updated": True, "verified": True, "match_id": clean["match_id"],
                "previous_status": args["expected_status"], "status": saved["status"],
                "finished_at": saved["finished_at"]}
    clean, _ = _validate_action(action_type, {
        "channel_id": args["channel_id"], "enabled": args["enabled"]
    })
    if clean["expected_enabled"] != args["expected_enabled"]:
        raise RuntimeError("Channel state changed after the proposal; create a new request")
    from . import channels as channel_module
    with channel_module.db_connect() as db:
        cursor = db.execute(
            "UPDATE channels SET enabled=?,updated_at=? WHERE channel_id=? AND enabled=?",
            (1 if clean["enabled"] else 0, channel_module.now(), clean["channel_id"],
             1 if args["expected_enabled"] else 0),
        )
        if cursor.rowcount != 1:
            raise RuntimeError("Channel changed or disappeared before approval")
        saved = db.execute("SELECT channel_id,name,enabled FROM channels WHERE channel_id=?",
                           (clean["channel_id"],)).fetchone()
    if not saved or bool(saved["enabled"]) != clean["enabled"]:
        raise RuntimeError("Channel update could not be verified")
    return {"updated": True, "verified": True, "channel_id": saved["channel_id"],
            "name": saved["name"], "enabled": bool(saved["enabled"])}


def review_action_request(action_id: str, body: ActionReview, authorization: str | None = None) -> dict[str, Any]:
    require_owner_access(authorization)
    if len(action_id) > 64:
        raise HTTPException(status_code=404, detail="Action not found")
    now = time.time()
    expired = False
    rejected = False
    with _db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM ai_owner_action_requests WHERE action_id=?", (action_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Action not found")
        if row["status"] != "pending_owner_approval":
            raise HTTPException(status_code=409, detail="Action is no longer pending approval")
        if float(row["expires_at"]) <= now:
            db.execute("UPDATE ai_owner_action_requests SET status='expired',reviewed_at=? WHERE action_id=?",
                       (now, action_id))
            _audit(db, action_id, "expired")
            expired = True
        elif body.confirmation != row["confirmation"]:
            raise HTTPException(status_code=403, detail="Confirmation phrase does not match")
        elif body.decision == "reject":
            db.execute("UPDATE ai_owner_action_requests SET status='rejected',reviewed_at=? WHERE action_id=?",
                       (now, action_id))
            _audit(db, action_id, "rejected")
            rejected = True
        else:
            db.execute("UPDATE ai_owner_action_requests SET status='processing',reviewed_at=? WHERE action_id=? AND status='pending_owner_approval'",
                       (now, action_id))
            _audit(db, action_id, "approved_for_execution")
            action_type, args = row["action_type"], json.loads(row["arguments_json"])
    if expired:
        raise HTTPException(status_code=409, detail="Action approval has expired")
    if rejected:
        return {"action_id": action_id, "status": "rejected", "executed": False}
    try:
        result = _execute(action_type, args)
    except Exception as exc:
        safe_error = str(getattr(exc, "detail", str(exc)))[:400]
        with _db() as db:
            db.execute("UPDATE ai_owner_action_requests SET status='failed',error=? WHERE action_id=? AND status='processing'",
                       (safe_error, action_id))
            _audit(db, action_id, "execution_failed", safe_error)
        raise HTTPException(status_code=409, detail="Approved action failed safely: " + safe_error)
    with _db() as db:
        db.execute("UPDATE ai_owner_action_requests SET status='executed',result_json=? WHERE action_id=? AND status='processing'",
                   (json.dumps(result, ensure_ascii=False), action_id))
        _audit(db, action_id, "executed", json.dumps(result, ensure_ascii=False)[:450])
    return {"action_id": action_id, "status": "executed", "executed": True, "verified": True, "result": result}


@router.get("/v1/ai/platform/actions")
def get_owner_action_requests(authorization: str | None = Header(default=None)):
    return list_action_requests(authorization)


@router.post("/v1/ai/platform/actions/{action_id}/review")
def review_owner_action_request(
    action_id: str, body: ActionReview, authorization: str | None = Header(default=None)
):
    return review_action_request(action_id, body, authorization)

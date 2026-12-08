"""Owner-approved, one-time execution of a small allowlisted action set."""
from __future__ import annotations

import os
import secrets
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from .database import connect_sqlite
from .security import require_owner_access

router = APIRouter()
ACTIONS = {"bot_start", "bot_stop", "maintenance_on", "maintenance_off", "stream_priority_set", "stream_source_approve", "stream_source_enable", "stream_source_disable", "match_status_set", "match_schedule_set", "match_create", "discovery_accept", "discovery_reject", "discovery_register"}
TTL_SECONDS = 300


def _db():
    path = Path(os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3"))
    db = connect_sqlite(path, timeout=10, isolation_level=None)
    db.execute("""
      CREATE TABLE IF NOT EXISTS ai_action_approvals (
        action_id TEXT PRIMARY KEY,
        action TEXT NOT NULL,
        reason TEXT NOT NULL,
        status TEXT NOT NULL,
        confirmation_hash TEXT NOT NULL,
        created_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        approved_at REAL,
        executed_at REAL,
        outcome TEXT NOT NULL DEFAULT '',
        match_id TEXT,
        source_id TEXT,
        target_priority INTEGER
      )
    """)
    columns = {row["name"] for row in db.execute("PRAGMA table_info(ai_action_approvals)")}
    for name, sql_type in (("match_id", "TEXT"), ("source_id", "TEXT"), ("target_priority", "INTEGER"), ("target_value", "TEXT"), ("discovery_id", "TEXT"), ("expected_state", "TEXT")):
        if name not in columns:
            db.execute(f"ALTER TABLE ai_action_approvals ADD COLUMN {name} {sql_type}")
    return db


def _validate_stream_candidate(match_id: str, source_id: str):
    from datetime import datetime, timezone
    with _db() as db:
        row = db.execute(
            "SELECT approved,enabled,health,checked_at FROM stream_sources WHERE match_id=? AND source_id=?",
            (match_id, source_id),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Source does not belong to this exact match")
    if not row["approved"] or not row["enabled"] or row["health"] != "healthy":
        raise HTTPException(status_code=409, detail="Source must be approved, enabled and healthy")
    try:
        checked = datetime.fromisoformat(row["checked_at"])
        if checked.tzinfo is None:
            checked = checked.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - checked.astimezone(timezone.utc)).total_seconds()
    except (TypeError, ValueError):
        age = 999999
    if age < 0 or age > 180:
        raise HTTPException(status_code=409, detail="Source health evidence is stale; recheck before proposing")


def _validate_source_state(match_id: str, source_id: str, *, approved=None, enabled=None,
                           require_healthy=False, require_fresh=False):
    from datetime import datetime, timezone
    with _db() as db:
        row = db.execute(
            "SELECT approved,enabled,health,checked_at FROM stream_sources WHERE match_id=? AND source_id=?",
            (match_id, source_id),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Source does not belong to this exact match")
    if approved is not None and bool(row["approved"]) != approved:
        raise HTTPException(status_code=409, detail="Source approval state changed; review it again")
    if enabled is not None and bool(row["enabled"]) != enabled:
        raise HTTPException(status_code=409, detail="Source enabled state changed; review it again")
    if require_healthy and row["health"] != "healthy":
        raise HTTPException(status_code=409, detail="Source must be healthy before this action")
    if require_fresh:
        try:
            checked = datetime.fromisoformat(row["checked_at"])
            if checked.tzinfo is None:
                checked = checked.replace(tzinfo=timezone.utc)
            age = (datetime.now(timezone.utc) - checked.astimezone(timezone.utc)).total_seconds()
        except (TypeError, ValueError):
            age = 999999
        if age < 0 or age > 180:
            raise HTTPException(status_code=409, detail="Source health evidence is stale; recheck before proposing")


class ActionProposal(BaseModel):
    action: Literal["bot_start", "bot_stop", "maintenance_on", "maintenance_off", "stream_priority_set", "stream_source_approve", "stream_source_enable", "stream_source_disable", "match_status_set", "match_schedule_set", "match_create", "discovery_accept", "discovery_reject", "discovery_register"]
    match_id: str | None = Field(default=None, min_length=1, max_length=160)
    source_id: str | None = Field(default=None, min_length=1, max_length=160)
    target_priority: int | None = Field(default=None, ge=0, le=100000)
    target_value: str | None = Field(default=None, max_length=4096)
    discovery_id: str | None = Field(default=None, min_length=32, max_length=32)
    reason: str = Field(min_length=5, max_length=500)


class ActionApproval(BaseModel):
    confirmation: str = Field(min_length=1, max_length=100)


class ActionCancellation(BaseModel):
    reason: str = Field(default="Owner cancelled", max_length=200)


def _prune(db):
    now = time.time()
    db.execute(
        "UPDATE ai_action_approvals SET status='expired' "
        "WHERE status='pending' AND expires_at<=?", (now,)
    )
    db.execute("DELETE FROM ai_action_approvals WHERE created_at<?", (now - 12*60*60,))


@router.post("/v1/ai/actions/propose")
def propose_action(body: ActionProposal, authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    source_actions = {"stream_priority_set", "stream_source_approve", "stream_source_enable", "stream_source_disable"}
    match_actions = {"match_status_set", "match_schedule_set"}
    discovery_actions = {"discovery_accept", "discovery_reject", "discovery_register"}
    expected_state = None
    if body.action in source_actions:
        if not body.match_id or not body.source_id or body.target_value is not None or body.discovery_id:
            raise HTTPException(status_code=422, detail="exact match_id and source_id are required for stream actions")
        if body.action == "stream_priority_set":
            if body.target_priority is None:
                raise HTTPException(status_code=422, detail="target_priority is required")
            _validate_stream_candidate(body.match_id, body.source_id)
        elif body.target_priority is not None:
            raise HTTPException(status_code=422, detail="target_priority is only valid for stream_priority_set")
        elif body.action == "stream_source_approve":
            _validate_source_state(body.match_id, body.source_id, approved=False, enabled=True, require_healthy=True, require_fresh=True)
        elif body.action == "stream_source_enable":
            _validate_source_state(body.match_id, body.source_id, approved=True, enabled=False, require_healthy=True, require_fresh=True)
        else:
            _validate_source_state(body.match_id, body.source_id)
    elif body.action in match_actions:
        if not body.match_id or body.source_id or body.target_priority is not None or body.discovery_id or not body.target_value:
            raise HTTPException(status_code=422, detail="exact match_id and target_value are required")
        with _db() as db:
            match = db.execute("SELECT status,scheduled_at FROM matches WHERE id=?", (body.match_id,)).fetchone()
        if match is None:
            raise HTTPException(status_code=404, detail="Exact match was not found")
        if body.action == "match_status_set":
            if body.target_value not in {"upcoming", "live", "finished"} or body.target_value == match["status"]:
                raise HTTPException(status_code=409, detail="Requested match status is invalid or unchanged")
            expected_state = str(match["status"])
        else:
            from datetime import datetime
            try:
                scheduled = datetime.fromisoformat(body.target_value.replace("Z", "+00:00"))
                if scheduled.tzinfo is None:
                    raise ValueError("timezone is required")
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="Schedule must be ISO-8601 with an explicit timezone") from exc
            expected_state = str(match["scheduled_at"] or "")
    elif body.action == "match_create":
        import json
        from datetime import datetime
        if not body.match_id or body.source_id or body.target_priority is not None or body.discovery_id or not body.target_value:
            raise HTTPException(status_code=422, detail="New match ID and match details are required")
        try:
            details = json.loads(body.target_value)
            if not isinstance(details, dict):
                raise ValueError("match details must be an object")
            title = str(details.get("title", "")).strip()
            sport = str(details.get("sport", "Cricket")).strip()
            scheduled_at = str(details.get("scheduled_at", "")).strip()
            status = str(details.get("status", "upcoming")).strip()
            if not title or len(title) > 240 or not sport or len(sport) > 80:
                raise ValueError("title and sport are required")
            if status != "upcoming":
                raise ValueError("AI may only create upcoming matches")
            parsed = datetime.fromisoformat(scheduled_at.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError("timezone is required")
            details = {"title": title, "sport": sport, "status": "upcoming",
                       "scheduled_at": parsed.isoformat(), "stream_url": ""}
        except (ValueError, TypeError, KeyError) as exc:
            raise HTTPException(status_code=422, detail="Match details must include title, sport and timezone-aware ISO-8601 scheduled_at") from exc
        with _db() as db:
            if db.execute("SELECT 1 FROM matches WHERE id=?", (body.match_id,)).fetchone():
                raise HTTPException(status_code=409, detail="A match with this ID already exists")
        expected_state = json.dumps(details, ensure_ascii=False, separators=(",", ":"))
    elif body.action in discovery_actions:
        if not body.discovery_id or body.match_id or body.source_id or body.target_priority is not None or body.target_value is not None:
            raise HTTPException(status_code=422, detail="A discovery ID is required for discovery actions")
        if any(ch not in "0123456789abcdef" for ch in body.discovery_id.lower()):
            raise HTTPException(status_code=422, detail="Discovery ID must be 32 hexadecimal characters")
        from .discovery import ensure_schema, db_connect
        ensure_schema()
        with db_connect() as db:
            candidate = db.execute("SELECT status FROM discovered_stream_sources WHERE discovery_id=?", (body.discovery_id.lower(),)).fetchone()
        if candidate is None:
            raise HTTPException(status_code=404, detail="Discovery candidate not found")
        required = "accepted" if body.action == "discovery_register" else "pending"
        if candidate["status"] != required:
            raise HTTPException(status_code=409, detail=f"Discovery candidate must be {required}")
        expected_state = required
    elif body.match_id or body.source_id or body.target_priority is not None or body.target_value is not None or body.discovery_id:
        raise HTTPException(status_code=422, detail="Parameters do not match the selected action")
    action_id = str(uuid.uuid4())
    code = secrets.token_urlsafe(18)
    now = time.time()
    with _db() as db:
        _prune(db)
        pending = db.execute(
            "SELECT COUNT(*) FROM ai_action_approvals WHERE status='pending'"
        ).fetchone()[0]
        if pending >= 20:
            raise HTTPException(status_code=429, detail="Too many pending approval requests")
        db.execute(
            "INSERT INTO ai_action_approvals "
            "(action_id,action,reason,status,confirmation_hash,created_at,expires_at,match_id,source_id,target_priority,target_value,discovery_id,expected_state) "
            "VALUES(?,?,?,'pending',?,?,?,?,?,?,?,?,?)",
            (action_id, body.action, body.reason.strip(),
             __import__('hashlib').sha256(code.encode()).hexdigest(),
             now, now + TTL_SECONDS, body.match_id, body.source_id, body.target_priority,
             body.target_value, body.discovery_id.lower() if body.discovery_id else None, expected_state),
        )
    return {
        "ok": True, "action_id": action_id, "action": body.action,
        "reason": body.reason.strip(), "status": "pending",
        "confirmation": code, "expires_in_seconds": TTL_SECONDS,
        "instruction": "Review the action and send this confirmation to the approve endpoint only if you explicitly authorize it.",
    }


@router.get("/v1/ai/actions")
def list_actions(authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    with _db() as db:
        _prune(db)
        rows = db.execute(
            "SELECT action_id,action,reason,status,created_at,expires_at,approved_at,executed_at,outcome,match_id,source_id,target_priority,target_value,discovery_id,expected_state "
            "FROM ai_action_approvals ORDER BY created_at DESC LIMIT 50"
        ).fetchall()
    return {"actions": [dict(row) for row in rows]}


@router.post("/v1/ai/actions/{action_id}/approve")
def approve_action(action_id: str, body: ActionApproval, authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    import hashlib
    now = time.time()
    notification = None
    with _db() as db:
        db.execute("BEGIN IMMEDIATE")
        _prune(db)
        row = db.execute(
            "SELECT * FROM ai_action_approvals WHERE action_id=?", (action_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Approval request not found")
        if row["status"] != "pending" or row["expires_at"] <= now:
            raise HTTPException(status_code=409, detail="Approval request is no longer pending")
        supplied = hashlib.sha256(body.confirmation.encode()).hexdigest()
        if not secrets.compare_digest(supplied, row["confirmation_hash"]):
            raise HTTPException(status_code=403, detail="Approval confirmation does not match")
        changed = db.execute(
            "UPDATE ai_action_approvals SET status='executing',approved_at=? "
            "WHERE action_id=? AND status='pending' AND expires_at>?",
            (now, action_id, now),
        ).rowcount
        if changed != 1:
            raise HTTPException(status_code=409, detail="Approval request was already handled")
        if row["action"] == "stream_priority_set":
            _validate_stream_candidate(row["match_id"], row["source_id"])
            changed_source = db.execute(
                "UPDATE stream_sources SET priority=?,updated_at=datetime('now') "
                "WHERE match_id=? AND source_id=? AND approved=1 AND enabled=1 AND health='healthy'",
                (row["target_priority"], row["match_id"], row["source_id"]),
            ).rowcount
            if changed_source != 1:
                raise HTTPException(status_code=409, detail="Source is no longer eligible; approval was not applied")
        elif row["action"] == "stream_source_approve":
            _validate_source_state(row["match_id"], row["source_id"], approved=False, enabled=True,
                                   require_healthy=True, require_fresh=True)
            changed_source = db.execute(
                "UPDATE stream_sources SET approved=1,updated_at=datetime('now') "
                "WHERE match_id=? AND source_id=? AND approved=0 AND enabled=1 AND health='healthy'",
                (row["match_id"], row["source_id"]),
            ).rowcount
            if changed_source != 1:
                raise HTTPException(status_code=409, detail="Source changed; approval was not applied")
        elif row["action"] == "stream_source_enable":
            _validate_source_state(row["match_id"], row["source_id"], approved=True, enabled=False,
                                   require_healthy=True, require_fresh=True)
            changed_source = db.execute(
                "UPDATE stream_sources SET enabled=1,updated_at=datetime('now') "
                "WHERE match_id=? AND source_id=? AND approved=1 AND enabled=0 AND health='healthy'",
                (row["match_id"], row["source_id"]),
            ).rowcount
            if changed_source != 1:
                raise HTTPException(status_code=409, detail="Source changed; enable was not applied")
        elif row["action"] == "stream_source_disable":
            _validate_source_state(row["match_id"], row["source_id"])
            changed_source = db.execute(
                "UPDATE stream_sources SET enabled=0,updated_at=datetime('now') "
                "WHERE match_id=? AND source_id=?",
                (row["match_id"], row["source_id"]),
            ).rowcount
            if changed_source != 1:
                raise HTTPException(status_code=409, detail="Source changed; disable was not applied")
        elif row["action"] == "match_status_set":
            from datetime import datetime, timezone
            stamp = datetime.now(timezone.utc).isoformat()
            finished_at = stamp if row["target_value"] == "finished" else None
            changed_match = db.execute(
                "UPDATE matches SET status=?,finished_at=?,status_verified=0,verification_source='',verified_at=NULL,updated_at=? "
                "WHERE id=? AND status=?",
                (row["target_value"], finished_at, stamp, row["match_id"], row["expected_state"]),
            ).rowcount
            if changed_match != 1:
                raise HTTPException(status_code=409, detail="Match status changed after proposal; no update applied")
            match_row = db.execute("SELECT title FROM matches WHERE id=?", (row["match_id"],)).fetchone()
            notification = ("status", row["match_id"], match_row["title"] if match_row else row["match_id"],
                            row["expected_state"], row["target_value"], stamp)
        elif row["action"] == "match_schedule_set":
            from datetime import datetime, timezone
            target = datetime.fromisoformat(row["target_value"].replace("Z", "+00:00")).isoformat()
            stamp = datetime.now(timezone.utc).isoformat()
            changed_match = db.execute(
                "UPDATE matches SET scheduled_at=?,updated_at=? WHERE id=? AND COALESCE(scheduled_at,'')=?",
                (target, stamp, row["match_id"], row["expected_state"]),
            ).rowcount
            if changed_match != 1:
                raise HTTPException(status_code=409, detail="Match schedule changed after proposal; no update applied")
            match_row = db.execute("SELECT title FROM matches WHERE id=?", (row["match_id"],)).fetchone()
            notification = ("schedule", row["match_id"], match_row["title"] if match_row else row["match_id"],
                            row["expected_state"], target)
        elif row["action"] == "match_create":
            import json
            from datetime import datetime, timezone
            details = json.loads(row["expected_state"] or "{}")
            if db.execute("SELECT 1 FROM matches WHERE id=?", (row["match_id"],)).fetchone():
                raise HTTPException(status_code=409, detail="Match ID already exists; no match was created")
            scheduled = datetime.fromisoformat(details["scheduled_at"].replace("Z", "+00:00"))
            if scheduled.tzinfo is None or details.get("status") != "upcoming":
                raise HTTPException(status_code=422, detail="Match proposal is invalid")
            stamp = datetime.now(timezone.utc).isoformat()
            db.execute(
                "INSERT INTO matches(id,title,sport,status,scheduled_at,finished_at,stream_url,updated_at) "
                "VALUES(?,?,?,'upcoming',?,NULL,'',?)",
                (row["match_id"], details["title"], details["sport"], scheduled.isoformat(), stamp),
            )
            notification = ("created", row["match_id"], details["title"], "upcoming", scheduled.isoformat())
        elif row["action"] in {"discovery_accept", "discovery_reject"}:
            from datetime import datetime, timezone
            new_status = "accepted" if row["action"] == "discovery_accept" else "rejected"
            changed_candidate = db.execute(
                "UPDATE discovered_stream_sources SET status=?,reviewed_at=?,review_note=? "
                "WHERE discovery_id=? AND status='pending'",
                (new_status, datetime.now(timezone.utc).isoformat(), row["reason"][:500], row["discovery_id"]),
            ).rowcount
            if changed_candidate != 1:
                raise HTTPException(status_code=409, detail="Discovery candidate changed; review was not applied")
        elif row["action"] == "discovery_register":
            from datetime import datetime, timezone
            candidate = db.execute(
                "SELECT discovery_id,match_id,label,url,status,registered_source_id "
                "FROM discovered_stream_sources WHERE discovery_id=?",
                (row["discovery_id"],),
            ).fetchone()
            if candidate is None or candidate["status"] != "accepted":
                raise HTTPException(status_code=409, detail="Only an accepted discovery candidate can be registered")
            if candidate["registered_source_id"]:
                raise HTTPException(status_code=409, detail="Discovery candidate is already registered")
            match = db.execute("SELECT status FROM matches WHERE id=?", (candidate["match_id"],)).fetchone()
            if match is None or match["status"] not in {"upcoming", "live"}:
                raise HTTPException(status_code=409, detail="Exact match is no longer upcoming or live")
            source_id = "disc_" + candidate["discovery_id"][:32]
            stamp = datetime.now(timezone.utc).isoformat()
            db.execute(
                "INSERT INTO stream_sources(match_id,source_id,label,url,priority,approved,enabled,health,consecutive_failures,updated_at,quality_urls) "
                "VALUES(?,?,?,?,100,0,1,'pending',0,?,'{}')",
                (candidate["match_id"], source_id, candidate["label"], candidate["url"], stamp),
            )
            changed_candidate = db.execute(
                "UPDATE discovered_stream_sources SET registered_source_id=?,registered_at=? "
                "WHERE discovery_id=? AND status='accepted' AND registered_source_id IS NULL",
                (source_id, stamp, row["discovery_id"]),
            ).rowcount
            if changed_candidate != 1:
                raise HTTPException(status_code=409, detail="Discovery registration raced; no source was registered")
        else:
            setting = {
                "bot_start": ("bot_enabled", "1"),
                "bot_stop": ("bot_enabled", "0"),
                "maintenance_on": ("maintenance_mode", "1"),
                "maintenance_off": ("maintenance_mode", "0"),
            }[row["action"]]
            db.execute(
                "INSERT INTO settings(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", setting
            )
        db.execute(
            "INSERT INTO events(level,event,details,created_at) VALUES(?,?,?,?)",
            ("WARNING", "owner_approved_ai_action",
             f"{action_id};action={row['action']};reason={row['reason'][:300]}",
             __import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat()),
        )
        db.execute(
            "UPDATE ai_action_approvals SET status='executed',executed_at=?,outcome='success' "
            "WHERE action_id=?", (time.time(), action_id)
        )
    if notification:
        if notification[0] == "created":
            try:
                from .main import _clear_match_catalogue_cache
                _clear_match_catalogue_cache()
            except Exception:
                pass
        try:
            if notification[0] == "status":
                from .notifications import publish_match_status_change
                publish_match_status_change(*notification[1:])
            elif notification[0] == "schedule":
                from .notifications import publish_match_schedule_change
                publish_match_schedule_change(*notification[1:])
        except Exception:
            pass
    return {"ok": True, "action_id": action_id, "action": row["action"], "status": "executed"}


@router.post("/v1/ai/actions/{action_id}/cancel")
def cancel_action(action_id: str, body: ActionCancellation, authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    with _db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT status FROM ai_action_approvals WHERE action_id=?", (action_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Approval request not found")
        if row["status"] != "pending":
            raise HTTPException(status_code=409, detail="Only pending requests can be cancelled")
        db.execute(
            "UPDATE ai_action_approvals SET status='cancelled',outcome=? WHERE action_id=? AND status='pending'",
            (body.reason.strip()[:200], action_id),
        )
    return {"ok": True, "action_id": action_id, "status": "cancelled"}

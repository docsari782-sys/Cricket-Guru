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

from .security import require_owner_access

router = APIRouter()
ACTIONS = {"bot_start", "bot_stop", "maintenance_on", "maintenance_off"}
TTL_SECONDS = 300


def _db():
    path = Path(os.getenv("CRICFY_DB_PATH", "data/cricfy_bot.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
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
        outcome TEXT NOT NULL DEFAULT ''
      )
    """)
    return db


class ActionProposal(BaseModel):
    action: Literal["bot_start", "bot_stop", "maintenance_on", "maintenance_off"]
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
            "(action_id,action,reason,status,confirmation_hash,created_at,expires_at) "
            "VALUES(?,?,?,'pending',?,?,?)",
            (action_id, body.action, body.reason.strip(),
             __import__('hashlib').sha256(code.encode()).hexdigest(),
             now, now + TTL_SECONDS),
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
            "SELECT action_id,action,reason,status,created_at,expires_at,approved_at,executed_at,outcome "
            "FROM ai_action_approvals ORDER BY created_at DESC LIMIT 50"
        ).fetchall()
    return {"actions": [dict(row) for row in rows]}


@router.post("/v1/ai/actions/{action_id}/approve")
def approve_action(action_id: str, body: ActionApproval, authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    import hashlib
    now = time.time()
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

"""Owner-controlled temporary AI Developer access sessions.

The AI credential is separate from Owner/Admin credentials, stored only as a
SHA-256 digest, checked against live database state on every privileged call,
and can be revoked immediately by the Owner.
"""
from __future__ import annotations

import hashlib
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
from .security import require_owner_access, emergency_lock_status

router = APIRouter()
MAX_TTL_SECONDS = 60 * 60
ALLOWED_SCOPES = {"diagnostics_read", "repository_review", "change_proposals"}


def _db() -> sqlite3.Connection:
    path = Path(os.getenv("CRICFY_DB_PATH", "data/cricfy_bot.sqlite3"))
    db = connect_sqlite(path, timeout=10, isolation_level=None)
    db.execute("""
        CREATE TABLE IF NOT EXISTS ai_developer_sessions (
          session_id TEXT PRIMARY KEY,
          token_hash TEXT NOT NULL UNIQUE,
          scopes_json TEXT NOT NULL,
          status TEXT NOT NULL,
          created_at REAL NOT NULL,
          expires_at REAL NOT NULL,
          revoked_at REAL,
          last_used_at REAL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS ai_developer_access_audit (
          audit_id TEXT PRIMARY KEY,
          session_id TEXT,
          event TEXT NOT NULL,
          detail TEXT NOT NULL DEFAULT '',
          created_at REAL NOT NULL
        )
    """)
    return db


def _audit(db: sqlite3.Connection, session_id: str | None, event: str, detail: str = "") -> None:
    db.execute(
        "INSERT INTO ai_developer_access_audit(audit_id,session_id,event,detail,created_at) VALUES(?,?,?,?,?)",
        (str(uuid.uuid4()), session_id, event[:40], detail[:240], time.time()),
    )
    db.execute("DELETE FROM ai_developer_access_audit WHERE created_at < ?", (time.time() - 90 * 86400,))


def _active_row(db: sqlite3.Connection, now: float | None = None):
    current = time.time() if now is None else now
    row = db.execute(
        "SELECT session_id,scopes_json,status,created_at,expires_at,revoked_at,last_used_at "
        "FROM ai_developer_sessions WHERE status='active' ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    if row and float(row["expires_at"]) <= current:
        db.execute(
            "UPDATE ai_developer_sessions SET status='expired' WHERE session_id=? AND status='active'",
            (row["session_id"],),
        )
        _audit(db, row["session_id"], "expired")
        return None
    return row


class GrantRequest(BaseModel):
    duration_minutes: int = Field(default=30, ge=1, le=60)
    scopes: list[Literal["diagnostics_read", "repository_review", "change_proposals"]] = Field(
        default_factory=lambda: ["diagnostics_read", "repository_review"], min_length=1, max_length=3
    )


class RevokeRequest(BaseModel):
    reason: str = Field(default="Owner revoked access", min_length=1, max_length=200)


def _public_session(row) -> dict | None:
    if not row:
        return None
    import json
    return {
        "session_id": row["session_id"],
        "scopes": json.loads(row["scopes_json"]),
        "status": row["status"],
        "created_at": row["created_at"],
        "expires_at": row["expires_at"],
        "revoked_at": row["revoked_at"],
        "last_used_at": row["last_used_at"],
    }


@router.get("/v1/ai/developer-access/status")
def developer_access_status(authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    with _db() as db:
        row = _active_row(db)
        audit = db.execute(
            "SELECT event,detail,created_at FROM ai_developer_access_audit ORDER BY created_at DESC LIMIT 20"
        ).fetchall()
    return {
        "enabled": bool(row),
        "session": _public_session(row),
        "recent_audit": [dict(item) for item in audit],
        "maximum_duration_minutes": 60,
        "available_scopes": sorted(ALLOWED_SCOPES),
        "credential_disclosed": False,
    }


@router.post("/v1/ai/developer-access/grant")
def grant_developer_access(body: GrantRequest, authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    if emergency_lock_status():
        raise HTTPException(status_code=423, detail="Emergency Lock blocks AI Developer access")
    scopes = sorted(set(body.scopes))
    if not scopes or not set(scopes).issubset(ALLOWED_SCOPES):
        raise HTTPException(status_code=422, detail="Requested AI Developer scope is not allowed")
    now = time.time()
    session_id = str(uuid.uuid4())
    credential = secrets.token_urlsafe(48)
    digest = hashlib.sha256(credential.encode("ascii")).hexdigest()
    expires_at = now + body.duration_minutes * 60
    import json
    with _db() as db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute(
            "SELECT session_id FROM ai_developer_sessions WHERE status='active'"
        ).fetchall()
        db.execute(
            "UPDATE ai_developer_sessions SET status='revoked',revoked_at=? WHERE status='active'",
            (now,),
        )
        for item in previous:
            _audit(db, item["session_id"], "replaced_by_owner_grant")
        db.execute(
            "INSERT INTO ai_developer_sessions(session_id,token_hash,scopes_json,status,created_at,expires_at) "
            "VALUES(?,?,?,'active',?,?)",
            (session_id, digest, json.dumps(scopes), now, expires_at),
        )
        _audit(db, session_id, "granted", "scopes=" + ",".join(scopes))
    # This is the only response in which the raw credential is ever returned.
    return {
        "ok": True,
        "enabled": True,
        "session_id": session_id,
        "credential": credential,
        "scopes": scopes,
        "expires_at": expires_at,
        "expires_in_seconds": body.duration_minutes * 60,
        "credential_disclosed_once": True,
        "warning": "Store this credential only in the configured AI runtime. It cannot be retrieved again.",
    }


@router.post("/v1/ai/developer-access/revoke")
def revoke_developer_access(
    body: RevokeRequest,
    authorization: str | None = Header(default=None),
):
    require_owner_access(authorization)
    now = time.time()
    with _db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = _active_row(db, now)
        if not row:
            return {"ok": True, "enabled": False, "revoked": False}
        db.execute(
            "UPDATE ai_developer_sessions SET status='revoked',revoked_at=? WHERE session_id=? AND status='active'",
            (now, row["session_id"]),
        )
        _audit(db, row["session_id"], "revoked", body.reason)
    return {"ok": True, "enabled": False, "revoked": True, "session_id": row["session_id"]}


def require_ai_developer_scope(
    authorization: str | None,
    required_scope: str,
) -> dict:
    """Validate dedicated AI credential against live session state; fail closed."""
    if emergency_lock_status():
        raise HTTPException(status_code=423, detail="Emergency Lock blocks AI Developer access")
    if required_scope not in ALLOWED_SCOPES:
        raise HTTPException(status_code=403, detail="Unknown AI Developer permission scope")
    supplied = authorization.removeprefix("Bearer ").strip() if authorization else ""
    if not supplied or len(supplied) > 256:
        raise HTTPException(status_code=401, detail="AI Developer session required")
    digest = hashlib.sha256(supplied.encode("utf-8")).hexdigest()
    import json
    with _db() as db:
        row = db.execute(
            "SELECT session_id,scopes_json,expires_at,status FROM ai_developer_sessions WHERE token_hash=?",
            (digest,),
        ).fetchone()
        if not row or row["status"] != "active":
            raise HTTPException(status_code=401, detail="AI Developer session is not active")
        if float(row["expires_at"]) <= time.time():
            db.execute(
                "UPDATE ai_developer_sessions SET status='expired' WHERE session_id=? AND status='active'",
                (row["session_id"],),
            )
            _audit(db, row["session_id"], "expired")
            raise HTTPException(status_code=401, detail="AI Developer session has expired")
        scopes = json.loads(row["scopes_json"])
        if required_scope not in scopes:
            _audit(db, row["session_id"], "scope_denied", required_scope)
            raise HTTPException(status_code=403, detail="AI Developer permission scope not granted")
        db.execute(
            "UPDATE ai_developer_sessions SET last_used_at=? WHERE session_id=?",
            (time.time(), row["session_id"]),
        )
        _audit(db, row["session_id"], "scope_used", required_scope)
    return {"session_id": row["session_id"], "scopes": scopes}

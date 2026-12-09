"""Owner-controlled temporary AI Developer access sessions.

The AI credential is separate from Owner/Admin credentials, stored only as a
SHA-256 digest, checked against live database state on every privileged call,
and can be revoked immediately by the Owner.
"""
from __future__ import annotations

import base64
import hashlib
import os
import secrets
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlsplit
from typing import Literal

import httpx

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from .database import connect_sqlite
from .security import require_owner_access, emergency_lock_status

router = APIRouter()
MAX_TTL_SECONDS = 60 * 60
BASE_SCOPES = {"diagnostics_read", "change_proposals", "matches_read", "matches_write", "channels_manage"}
ALLOWED_SCOPES = BASE_SCOPES | {"repository_review"}
GITHUB_API = "https://api.github.com"


def _db() -> sqlite3.Connection:
    path = Path(os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3"))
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
    # Omit scopes for the single Owner-facing Full Project Access grant.
    # Explicit scopes remain accepted only for backwards-compatible API clients.
    scopes: list[Literal["diagnostics_read", "change_proposals", "matches_read", "matches_write", "channels_manage", "repository_review"]] | None = Field(
        default=None, min_length=1, max_length=6
    )


class PermissionUpdateRequest(BaseModel):
    scopes: list[Literal["diagnostics_read", "change_proposals", "matches_read", "matches_write", "channels_manage", "repository_review"]] = Field(
        min_length=1, max_length=6
    )


class RevokeRequest(BaseModel):
    reason: str = Field(default="Owner revoked access", min_length=1, max_length=200)

class MatchCreationReviewRequest(BaseModel):
    decision: Literal["approve", "reject"]
    reason: str = Field(default="Owner reviewed match request", min_length=3, max_length=300)

class OwnerMatchCreationRequest(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    sport: str = Field(min_length=1, max_length=80)
    status: Literal["upcoming", "live", "finished"]
    scheduled_at: str | None = Field(default=None, max_length=64)
    finished_at: str | None = Field(default=None, max_length=64)


def _configured_public_repository() -> str | None:
    """Return a strictly validated owner/repo allowlist entry, or None."""
    value = os.getenv("CRICKET_GURU_AI_GITHUB_PUBLIC_REPOSITORY", "docsari782-sys/cricfy_tv").strip()
    if not value:
        return None
    parts = value.split("/")
    if len(parts) != 2 or any(
        not part or len(part) > 100 or not all(ch.isalnum() or ch in "-_." for ch in part)
        for part in parts
    ) or ".." in value:
        return None
    return value


def _grantable_scopes() -> set[str]:
    scopes = set(BASE_SCOPES)
    if _configured_public_repository():
        scopes.add("repository_review")
    return scopes


def _validate_repository_path(value: str, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or len(value) > 300 or chr(92) in value:
        raise ValueError("Invalid repository path")
    if not value and allow_empty:
        return ""
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in value.split("/")):
        raise ValueError("Invalid repository path")
    return str(path)


async def _github_public_request(path: str):
    repository = _configured_public_repository()
    if not repository:
        raise HTTPException(status_code=503, detail="Public GitHub repository integration is not configured")
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "CRICKET_GURU-TV-AI-Developer-ReadOnly",
    }
    url = GITHUB_API + "/repos/" + repository + path
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(8.0), follow_redirects=False, trust_env=False
        ) as client:
            async with client.stream("GET", url, headers=headers) as response:
                if response.status_code == 404:
                    raise HTTPException(status_code=404, detail="Repository path not found")
                if response.status_code in {403, 429}:
                    raise HTTPException(status_code=503, detail="GitHub API rate limit or access restriction")
                if response.status_code != 200:
                    raise HTTPException(status_code=502, detail="GitHub repository request failed")
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > 1_000_000:
                        raise HTTPException(status_code=413, detail="GitHub API response exceeds the 1 MB safety limit")
    except HTTPException:
        raise
    except httpx.HTTPError:
        raise HTTPException(status_code=503, detail="GitHub repository service is temporarily unavailable")
    try:
        import json
        return json.loads(raw)
    except (ValueError, TypeError):
        raise HTTPException(status_code=502, detail="GitHub returned an invalid JSON response")


async def _verify_public_repository() -> str:
    repository = _configured_public_repository()
    if not repository:
        raise HTTPException(status_code=503, detail="Public GitHub repository integration is not configured")
    metadata = await _github_public_request("")
    if not isinstance(metadata, dict):
        raise HTTPException(status_code=502, detail="Unexpected GitHub repository metadata")
    if metadata.get("full_name", "").lower() != repository.lower() or metadata.get("private") is not False:
        raise HTTPException(status_code=403, detail="Only the explicitly configured public repository is permitted")
    if metadata.get("archived") is True or metadata.get("disabled") is True:
        raise HTTPException(status_code=403, detail="Archived or disabled repositories cannot be reviewed")
    return repository


async def _list_public_repository_files(path: str) -> dict:
    normalized = _validate_repository_path(path, allow_empty=True)
    repository = await _verify_public_repository()
    suffix = "/contents" + ("/" + quote(normalized, safe="/") if normalized else "")
    entries = await _github_public_request(suffix)
    if isinstance(entries, dict):
        entries = [entries]
    if not isinstance(entries, list):
        raise HTTPException(status_code=502, detail="Unexpected GitHub contents response")
    safe_entries = []
    for item in entries[:100]:
        if not isinstance(item, dict) or item.get("type") not in {"file", "dir"}:
            continue
        safe_entries.append({
            "name": str(item.get("name", ""))[:255],
            "path": str(item.get("path", ""))[:300],
            "type": item["type"],
            "size": int(item.get("size") or 0),
            "sha": str(item.get("sha", ""))[:40],
        })
    return {"repository": repository, "path": normalized, "entries": safe_entries, "truncated": len(entries) > 100}


async def _read_public_repository_file(path: str) -> dict:
    normalized = _validate_repository_path(path)
    repository = await _verify_public_repository()
    item = await _github_public_request("/contents/" + quote(normalized, safe="/"))
    if not isinstance(item, dict) or item.get("type") != "file":
        raise HTTPException(status_code=400, detail="Only regular repository files can be read")
    size = int(item.get("size") or 0)
    if size > 65536:
        raise HTTPException(status_code=413, detail="Repository file exceeds the 64 KiB review limit")
    encoded = item.get("content")
    if not isinstance(encoded, str) or item.get("encoding") != "base64":
        raise HTTPException(status_code=415, detail="Repository file is not available as bounded base64 text")
    try:
        raw = base64.b64decode(encoded, validate=False)
        content = raw.decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=415, detail="Only UTF-8 text files can be reviewed")
    if len(raw) > 65536:
        raise HTTPException(status_code=413, detail="Repository file exceeds the 64 KiB review limit")
    return {
        "repository": repository,
        "path": normalized,
        "sha": str(item.get("sha", ""))[:40],
        "size": len(raw),
        "content": content,
        "read_only": True,
    }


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
    import json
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
        "available_scopes": sorted(_grantable_scopes()),
        "access_mode": (
            "off" if not row else
            "full_project_access" if set(json.loads(row["scopes_json"])) >= _grantable_scopes() else
            "legacy_limited"
        ),
        "full_access": bool(row and set(json.loads(row["scopes_json"])) >= _grantable_scopes()),
        "emergency_lock": emergency_lock_status(),
        "credential_disclosed": False,
    }


@router.post("/v1/ai/developer-access/grant")
def grant_developer_access(body: GrantRequest, authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    if emergency_lock_status():
        raise HTTPException(status_code=423, detail="Emergency Lock blocks AI Developer access")
    # One grant activates every currently implemented Cricket Guru project capability.
    # Do not require the Owner to toggle individual tools/scopes.
    scopes = sorted(_grantable_scopes() if body.scopes is None else set(body.scopes))
    if not scopes or not set(scopes).issubset(_grantable_scopes()):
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
        "access_mode": "full_project_access" if set(scopes) >= _grantable_scopes() else "legacy_limited",
        "full_access": set(scopes) >= _grantable_scopes(),
        "expires_at": expires_at,
        "expires_in_seconds": body.duration_minutes * 60,
        "credential_disclosed_once": True,
        "warning": "Store this credential only in the configured AI runtime. It cannot be retrieved again.",
    }



@router.post("/v1/ai/developer-access/permissions")
def update_developer_permissions(
    body: PermissionUpdateRequest,
    authorization: str | None = Header(default=None),
):
    require_owner_access(authorization)
    scopes = sorted(set(body.scopes))
    if not scopes or not set(scopes).issubset(ALLOWED_SCOPES):
        raise HTTPException(status_code=422, detail="Requested AI Developer scope is not allowed")
    now = time.time()
    import json
    with _db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = _active_row(db, now)
        if not row:
            raise HTTPException(status_code=409, detail="No active AI Developer session")
        previous = json.loads(row["scopes_json"])
        db.execute(
            "UPDATE ai_developer_sessions SET scopes_json=? WHERE session_id=? AND status='active'",
            (json.dumps(scopes), row["session_id"]),
        )
        _audit(
            db, row["session_id"], "permissions_updated",
            "from=" + ",".join(sorted(previous)) + ";to=" + ",".join(scopes),
        )
    return {
        "ok": True,
        "enabled": True,
        "session_id": row["session_id"],
        "scopes": scopes,
        "updated_at": now,
        "credential_disclosed": False,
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


def authenticate_ai_developer_session(authorization: str | None) -> dict:
    """Authenticate a live AI session without probing individual tool scopes."""
    if emergency_lock_status():
        raise HTTPException(status_code=423, detail="Emergency Lock blocks AI Developer access")
    if not isinstance(authorization, str) or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="AI Developer bearer credential required")
    supplied = authorization[7:].strip()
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
        db.execute(
            "UPDATE ai_developer_sessions SET last_used_at=? WHERE session_id=?",
            (time.time(), row["session_id"]),
        )
        _audit(db, row["session_id"], "session_authenticated")
    return {"session_id": row["session_id"], "scopes": scopes}


def require_ai_developer_scope(
    authorization: str | None,
    required_scope: str,
) -> dict:
    """Validate dedicated AI credential against live session state; fail closed."""
    if emergency_lock_status():
        raise HTTPException(status_code=423, detail="Emergency Lock blocks AI Developer access")
    if required_scope not in _grantable_scopes():
        raise HTTPException(status_code=403, detail="Unknown AI Developer permission scope")
    if not isinstance(authorization, str) or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="AI Developer bearer credential required")
    supplied = authorization[7:].strip()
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


# Streamable HTTP MCP runtime. The runtime deliberately exposes a small,
# auditable tool surface; it is not a general shell, SQL, or deployment bridge.
def _mcp_tool_catalog(scopes: list[str]) -> list[dict]:
    tools = []
    if "repository_review" in scopes and "repository_review" in _grantable_scopes():
        tools.extend([
            {
                "name": "list_repository_files",
                "description": "List file and directory names in the single Owner-configured public GitHub repository. Read-only; no private repositories or writes.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"path": {"type": "string", "maxLength": 300}},
                    "additionalProperties": False,
                },
            },
            {
                "name": "read_repository_file",
                "description": "Read one UTF-8 text file (maximum 64 KiB) from the single Owner-configured public GitHub repository. Read-only; never writes or executes code.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 300}},
                    "required": ["path"],
                    "additionalProperties": False,
                },
            },
            {
                "name": "submit_repository_finding",
                "description": "Submit a security or quality finding about a file in the configured public repository for Owner review. Findings are untrusted advisory reports; they never modify code or execute actions.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "minLength": 1, "maxLength": 300},
                        "title": {"type": "string", "minLength": 5, "maxLength": 140},
                        "severity": {"type": "string", "enum": ["info", "low", "medium", "high", "critical"]},
                        "category": {"type": "string", "enum": ["security", "bug", "reliability", "performance", "maintainability", "other"]},
                        "description": {"type": "string", "minLength": 20, "maxLength": 2500},
                        "recommendation": {"type": "string", "minLength": 10, "maxLength": 1500},
                        "line_start": {"type": "integer", "minimum": 1, "maximum": 1000000},
                        "line_end": {"type": "integer", "minimum": 1, "maximum": 1000000},
                        "file_sha": {"type": "string", "maxLength": 40}
                    },
                    "required": ["path", "title", "severity", "category", "description", "recommendation"],
                    "additionalProperties": False
                }
            },
        ])
    if "matches_read" in scopes:
        tools.extend([
            {
                "name": "inspect_match_catalogue",
                "description": "Read safe public match metadata. Read-only; never returns stream URLs.",
                "inputSchema": {"type": "object", "properties": {
                    "status": {"type": "string", "enum": ["upcoming", "live", "finished"]},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                    "offset": {"type": "integer", "minimum": 0, "maximum": 5000}
                }, "additionalProperties": False}
            },
            {
                "name": "inspect_match",
                "description": "Read safe public metadata for one exact match ID. Read-only; never returns stream URLs.",
                "inputSchema": {"type": "object", "properties": {
                    "match_id": {"type": "string", "minLength": 1, "maxLength": 128}
                }, "required": ["match_id"], "additionalProperties": False}
            },
            {
                "name": "inspect_match_monitoring",
                "description": "Read-only operational overview of upcoming/live/finished matches, live score freshness, trusted score/status provider health and worker heartbeat. Never returns stream URLs, tokens, credentials, or private viewer data.",
                "inputSchema": {"type": "object", "properties": {
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50}
                }, "additionalProperties": False}
            },
            {
                "name": "submit_match_creation_request",
                "description": "Submit validated match details to the Owner approval queue. This never creates or updates a match; only the authenticated Owner can approve in the Admin App.",
                "inputSchema": {"type": "object", "properties": {
                    "title": {"type": "string", "minLength": 1, "maxLength": 240},
                    "sport": {"type": "string", "minLength": 1, "maxLength": 80},
                    "status": {"type": "string", "enum": ["upcoming", "live", "finished"]},
                    "scheduled_at": {"type": ["string", "null"], "maxLength": 64},
                    "finished_at": {"type": ["string", "null"], "maxLength": 64}
                }, "required": ["title", "sport", "status"], "additionalProperties": False}
            },
            {
                "name": "prepare_match_draft",
                "description": "Validate and preview proposed match details. Read-only: it does not create, update, or store a match and does not generate an ID.",
                "inputSchema": {"type": "object", "properties": {
                    "title": {"type": "string", "minLength": 1, "maxLength": 240},
                    "sport": {"type": "string", "minLength": 1, "maxLength": 80},
                    "status": {"type": "string", "enum": ["upcoming", "live", "finished"]},
                    "scheduled_at": {"type": ["string", "null"], "maxLength": 64},
                    "finished_at": {"type": ["string", "null"], "maxLength": 64}
                }, "required": ["title", "sport", "status"], "additionalProperties": False}
            }
        ])
    if "matches_write" in scopes:
        tools.extend([
            {
                "name": "create_match",
                "description": "Prepare a new match action for explicit Owner approval. This tool never creates a match. Never invent teams, kickoff time, sport or status; upcoming requires timezone-aware scheduled_at.",
                "inputSchema": {"type": "object", "properties": {
                    "title": {"type": "string", "minLength": 1, "maxLength": 240},
                    "sport": {"type": "string", "minLength": 1, "maxLength": 80},
                    "status": {"type": "string", "enum": ["upcoming", "live", "finished"]},
                    "scheduled_at": {"type": ["string", "null"], "maxLength": 64},
                    "finished_at": {"type": ["string", "null"], "maxLength": 64}
                }, "required": ["title", "sport", "status"], "additionalProperties": False}
            },
            {
                "name": "set_match_status",
                "description": "Prepare a status change for explicit Owner approval. Only upcoming-to-live and live-to-finished transitions are allowed; match_id must be exact. This tool never changes a match.",
                "inputSchema": {"type": "object", "properties": {
                    "match_id": {"type": "string", "minLength": 1, "maxLength": 128},
                    "target_status": {"type": "string", "enum": ["live", "finished"]}
                }, "required": ["match_id", "target_status"], "additionalProperties": False}
            }
        ])
    if "channels_manage" in scopes:
        tools.extend([
            {
                "name": "list_channels_safe",
                "description": "List channel IDs, names, countries, categories and enabled state only. Never returns stream URLs, headers or credentials.",
                "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}
            },
            {
                "name": "set_channel_enabled",
                "description": "Prepare enable/disable of one exact channel for explicit Owner approval. This tool never changes a channel or alters its stream URL.",
                "inputSchema": {"type": "object", "properties": {
                    "channel_id": {"type": "string", "minLength": 1, "maxLength": 120, "pattern": "^[A-Za-z0-9._-]+$"},
                    "enabled": {"type": "boolean"}
                }, "required": ["channel_id", "enabled"], "additionalProperties": False}
            }
        ])
    if "diagnostics_read" in scopes:
        tools.append({
            "name": "get_app_diagnostics",
            "description": "Read sanitized Cricket Guru server and worker diagnostics. Never returns secrets, stream URLs, or private viewer data.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        })
    if "change_proposals" in scopes:
        tools.append({
            "name": "submit_change_proposal",
            "description": "Submit a change request for Owner review. This only stores a proposal; it never changes app data or executes code.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "minLength": 5, "maxLength": 120},
                    "description": {"type": "string", "minLength": 20, "maxLength": 3000},
                    "affected_area": {"type": "string", "enum": ["viewer_app", "admin_app", "backend", "streaming", "notifications", "security", "other"]},
                    "risk": {"type": "string", "enum": ["low", "medium", "high"]},
                },
                "required": ["title", "description", "affected_area", "risk"],
                "additionalProperties": False,
            },
        })
    return tools


def _create_repository_finding(arguments: dict, session_id: str) -> dict:
    import uuid
    path = _validate_repository_path(str(arguments.get("path", "")))
    title = str(arguments.get("title", "")).strip()
    severity = arguments.get("severity")
    category = arguments.get("category")
    description = str(arguments.get("description", "")).strip()
    recommendation = str(arguments.get("recommendation", "")).strip()
    line_start = arguments.get("line_start")
    line_end = arguments.get("line_end")
    file_sha = str(arguments.get("file_sha", "")).strip()
    if not 5 <= len(title) <= 140:
        raise ValueError("Finding title must be 5-140 characters")
    if severity not in {"info", "low", "medium", "high", "critical"}:
        raise ValueError("Unsupported finding severity")
    if category not in {"security", "bug", "reliability", "performance", "maintainability", "other"}:
        raise ValueError("Unsupported finding category")
    if not 20 <= len(description) <= 2500 or not 10 <= len(recommendation) <= 1500:
        raise ValueError("Finding description or recommendation length is invalid")
    if line_start is not None and (not isinstance(line_start, int) or isinstance(line_start, bool) or not 1 <= line_start <= 1000000):
        raise ValueError("Invalid starting line")
    if line_end is not None and (not isinstance(line_end, int) or isinstance(line_end, bool) or not 1 <= line_end <= 1000000):
        raise ValueError("Invalid ending line")
    if line_start is not None and line_end is not None and line_end < line_start:
        raise ValueError("Ending line cannot precede starting line")
    if file_sha and (len(file_sha) != 40 or any(ch not in "0123456789abcdefABCDEF" for ch in file_sha)):
        raise ValueError("Invalid file SHA")
    finding_id = str(uuid.uuid4())
    now = time.time()
    with _db() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS ai_repository_review_findings (
              finding_id TEXT PRIMARY KEY,
              session_id TEXT NOT NULL,
              repository TEXT NOT NULL,
              path TEXT NOT NULL,
              file_sha TEXT NOT NULL DEFAULT '',
              title TEXT NOT NULL,
              severity TEXT NOT NULL,
              category TEXT NOT NULL,
              description TEXT NOT NULL,
              recommendation TEXT NOT NULL,
              line_start INTEGER,
              line_end INTEGER,
              status TEXT NOT NULL,
              created_at REAL NOT NULL,
              reviewed_at REAL
            )
        """)
        pending = db.execute(
            "SELECT COUNT(*) FROM ai_repository_review_findings WHERE status='pending_owner_review'"
        ).fetchone()[0]
        if pending >= 100:
            raise ValueError("The Repository Review findings queue is full")
        db.execute(
            """INSERT INTO ai_repository_review_findings
            (finding_id,session_id,repository,path,file_sha,title,severity,category,
             description,recommendation,line_start,line_end,status,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (finding_id, session_id, _configured_public_repository() or "", path,
             file_sha, title, severity, category, description, recommendation,
             line_start, line_end, "pending_owner_review", now),
        )
        _audit(db, session_id, "repository_finding_created", "finding_id=" + finding_id)
    return {
        "finding_id": finding_id,
        "status": "pending_owner_review",
        "executed": False,
        "message": "Finding submitted for Owner review. No repository changes were made.",
    }


def _ensure_repository_findings_table(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS ai_repository_review_findings (
          finding_id TEXT PRIMARY KEY,
          session_id TEXT NOT NULL,
          repository TEXT NOT NULL,
          path TEXT NOT NULL,
          file_sha TEXT NOT NULL DEFAULT '',
          title TEXT NOT NULL,
          severity TEXT NOT NULL,
          category TEXT NOT NULL,
          description TEXT NOT NULL,
          recommendation TEXT NOT NULL,
          line_start INTEGER,
          line_end INTEGER,
          status TEXT NOT NULL,
          created_at REAL NOT NULL,
          reviewed_at REAL
        )
    """)


def _ensure_match_creation_table(db: sqlite3.Connection) -> None:
    db.execute("""
        CREATE TABLE IF NOT EXISTS ai_match_creation_requests (
          request_id TEXT PRIMARY KEY,
          session_id TEXT NOT NULL,
          title TEXT NOT NULL,
          sport TEXT NOT NULL,
          match_status TEXT NOT NULL,
          scheduled_at TEXT,
          finished_at TEXT,
          request_status TEXT NOT NULL,
          created_at REAL NOT NULL,
          expires_at REAL NOT NULL,
          reviewed_at REAL,
          match_id TEXT,
          review_reason TEXT NOT NULL DEFAULT ""
        )
    """)


def _create_match_creation_request(arguments: dict, session_id: str) -> dict:
    title = arguments.get("title")
    sport = arguments.get("sport")
    status = arguments.get("status")
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > 240:
        raise ValueError("title must contain 1 to 240 characters")
    if not isinstance(sport, str) or not sport.strip() or len(sport.strip()) > 80:
        raise ValueError("sport must contain 1 to 80 characters")
    if status not in {"upcoming", "live", "finished"}:
        raise ValueError("Invalid match status")
    def normalize_time(field_name):
        raw = arguments.get(field_name)
        if raw is None or raw == "":
            return None
        if not isinstance(raw, str) or len(raw) > 64:
            raise ValueError(field_name + " must be an ISO-8601 timestamp")
        try:
            parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(field_name + " must be an ISO-8601 timestamp") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(field_name + " must include a timezone offset")
        return parsed.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    scheduled_at = normalize_time("scheduled_at")
    finished_at = normalize_time("finished_at")
    if status == "upcoming" and scheduled_at is None:
        raise ValueError("Upcoming matches require scheduled_at with a timezone")
    if status != "finished" and finished_at is not None:
        raise ValueError("finished_at is only valid for finished matches")
    request_id = str(uuid.uuid4())
    now = time.time()
    with _db() as db:
        _ensure_match_creation_table(db)
        pending = db.execute(
            "SELECT COUNT(*) FROM ai_match_creation_requests WHERE request_status='pending_owner_review' AND expires_at > ?",
            (now,),
        ).fetchone()[0]
        if pending >= 50:
            raise ValueError("The Owner match-creation review queue is full")
        db.execute(
            """INSERT INTO ai_match_creation_requests
            (request_id,session_id,title,sport,match_status,scheduled_at,finished_at,request_status,created_at,expires_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (request_id, session_id, title.strip(), sport.strip(), status, scheduled_at, finished_at,
             "pending_owner_review", now, now + 30 * 60),
        )
        _audit(db, session_id, "match_creation_requested", "request_id=" + request_id)
    return {"request_id": request_id, "status": "pending_owner_review",
            "requires_owner_approval": True, "created": False,
            "message": "Match details are queued for Owner review. No match has been created."}


class RepositoryFindingReviewRequest(BaseModel):
    decision: Literal["acknowledged", "resolved", "dismissed"]
    reason: str = Field(min_length=3, max_length=500)


@router.get("/v1/ai/developer-access/findings")
def list_repository_review_findings(authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    with _db() as db:
        _ensure_repository_findings_table(db)
        rows = db.execute(
            """SELECT finding_id,repository,path,file_sha,title,severity,category,
            description,recommendation,line_start,line_end,status,created_at,reviewed_at
            FROM ai_repository_review_findings ORDER BY created_at DESC LIMIT 100"""
        ).fetchall()
    return {"findings": [dict(row) for row in rows]}


@router.post("/v1/ai/developer-access/findings/{finding_id}/review")
def review_repository_finding(
    finding_id: str,
    body: RepositoryFindingReviewRequest,
    authorization: str | None = Header(default=None),
):
    require_owner_access(authorization)
    if len(finding_id) > 64:
        raise HTTPException(status_code=404, detail="Finding not found")
    now = time.time()
    with _db() as db:
        _ensure_repository_findings_table(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT session_id,status FROM ai_repository_review_findings WHERE finding_id=?",
            (finding_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Finding not found")
        if row["status"] != "pending_owner_review":
            raise HTTPException(status_code=409, detail="Finding has already been reviewed")
        db.execute(
            "UPDATE ai_repository_review_findings SET status=?,reviewed_at=? WHERE finding_id=? AND status='pending_owner_review'",
            (body.decision, now, finding_id),
        )
        _audit(db, row["session_id"], "repository_finding_" + body.decision,
               "finding_id=" + finding_id + "; reason=" + body.reason)
    return {
        "ok": True,
        "finding_id": finding_id,
        "status": body.decision,
        "executed": False,
        "message": "Owner review recorded. No repository or application changes were made.",
    }


def _mcp_jsonrpc(request_id, result=None, error=None):
    payload = {"jsonrpc": "2.0", "id": request_id}
    if error is not None:
        payload["error"] = error
    else:
        payload["result"] = result
    return payload


def _mcp_diagnostics() -> dict:
    # Import lazily to avoid coupling the access module to app startup.
    from . import main as app_main
    worker = app_main.WORKER_STATE
    db_status = "unknown"
    try:
        with app_main.connect() as db:
            row = db.execute("PRAGMA quick_check").fetchone()
            db_status = str(row[0]) if row else "unknown"
    except Exception:
        db_status = "unavailable"
    return {
        "service": "Cricket Guru",
        "status": "ok" if db_status == "ok" else "degraded",
        "database_integrity": db_status,
        "worker": {
            "running": bool(worker.get("running")),
            "cycle_count": int(worker.get("cycle_count") or 0),
            "heartbeat_at": worker.get("heartbeat_at"),
            "current_phase": worker.get("current_phase"),
            "last_cycle_at": worker.get("last_cycle_at"),
        },
        "access": "temporary_owner_granted_session",
        "secrets_included": False,
        "private_viewer_data_included": False,
    }


def _save_change_proposal(arguments: dict, session_id: str) -> dict:
    import json
    import uuid
    title = str(arguments.get("title", "")).strip()
    description = str(arguments.get("description", "")).strip()
    area = arguments.get("affected_area")
    risk = arguments.get("risk")
    if not 5 <= len(title) <= 120 or not 20 <= len(description) <= 3000:
        raise ValueError("Title or description length is outside the permitted range")
    if area not in {"viewer_app", "admin_app", "backend", "streaming", "notifications", "security", "other"}:
        raise ValueError("Unsupported affected area")
    if risk not in {"low", "medium", "high"}:
        raise ValueError("Unsupported risk level")
    proposal_id = str(uuid.uuid4())
    now = time.time()
    with _db() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS ai_runtime_change_proposals (
              proposal_id TEXT PRIMARY KEY,
              session_id TEXT NOT NULL,
              title TEXT NOT NULL,
              description TEXT NOT NULL,
              affected_area TEXT NOT NULL,
              risk TEXT NOT NULL,
              status TEXT NOT NULL,
              created_at REAL NOT NULL
            )
        """)
        pending = db.execute(
            "SELECT COUNT(*) FROM ai_runtime_change_proposals WHERE status='pending_owner_review'"
        ).fetchone()[0]
        if pending >= 50:
            raise ValueError("The Owner review queue is full")
        db.execute(
            "INSERT INTO ai_runtime_change_proposals VALUES(?,?,?,?,?,?,?,?)",
            (proposal_id, session_id, title, description, area, risk, "pending_owner_review", now),
        )
        _audit(db, session_id, "change_proposal_created", "proposal_id=" + proposal_id)
    return {
        "proposal_id": proposal_id,
        "status": "pending_owner_review",
        "executed": False,
        "message": "Proposal saved for Owner review. No application changes were made.",
    }



class ProposalReviewRequest(BaseModel):
    decision: Literal["approve_for_implementation", "reject"] 
    reason: str = Field(min_length=5, max_length=500)


@router.post("/v1/ai/developer-access/proposals/{proposal_id}/review")
def review_ai_runtime_proposal(
    proposal_id: str,
    body: ProposalReviewRequest,
    authorization: str | None = Header(default=None),
):
    require_owner_access(authorization)
    if len(proposal_id) > 64:
        raise HTTPException(status_code=404, detail="Proposal not found")
    now = time.time()
    new_status = (
        "owner_approved_for_implementation"
        if body.decision == "approve_for_implementation"
        else "rejected_by_owner"
    )
    with _db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT proposal_id,session_id,status FROM ai_runtime_change_proposals WHERE proposal_id=?",
            (proposal_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Proposal not found")
        if row["status"] != "pending_owner_review":
            raise HTTPException(status_code=409, detail="Proposal has already been reviewed")
        db.execute(
            "UPDATE ai_runtime_change_proposals SET status=? WHERE proposal_id=? AND status='pending_owner_review'",
            (new_status, proposal_id),
        )
        _audit(
            db,
            row["session_id"],
            "proposal_" + body.decision,
            "proposal_id=" + proposal_id + "; reason=" + body.reason,
        )
    return {
        "ok": True,
        "proposal_id": proposal_id,
        "status": new_status,
        "executed": False,
        "message": "Owner review recorded. No code or application changes were executed.",
    }


@router.get("/v1/ai/developer-access/proposals")
def list_ai_runtime_proposals(authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    with _db() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS ai_runtime_change_proposals (
              proposal_id TEXT PRIMARY KEY,
              session_id TEXT NOT NULL,
              title TEXT NOT NULL,
              description TEXT NOT NULL,
              affected_area TEXT NOT NULL,
              risk TEXT NOT NULL,
              status TEXT NOT NULL,
              created_at REAL NOT NULL
            )
        """)
        rows = db.execute(
            "SELECT proposal_id,title,description,affected_area,risk,status,created_at "
            "FROM ai_runtime_change_proposals ORDER BY created_at DESC LIMIT 50"
        ).fetchall()
    return {"proposals": [dict(row) for row in rows]}


@router.post("/v1/ai/developer-access/match-requests")
def submit_owner_match_creation_request(
    body: OwnerMatchCreationRequest,
    authorization: str | None = Header(default=None),
):
    """Owner submits a validated AI draft to the review queue; this does not create a match."""
    require_owner_access(authorization)
    return _create_match_creation_request(body.model_dump(), "owner-admin-app")


@router.get("/v1/ai/developer-access/match-requests")
def list_match_creation_requests(authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    with _db() as db:
        _ensure_match_creation_table(db)
        rows = db.execute(
            """SELECT request_id,title,sport,match_status,scheduled_at,finished_at,
                      request_status,created_at,expires_at,reviewed_at,match_id,review_reason
               FROM ai_match_creation_requests ORDER BY created_at DESC LIMIT 50"""
        ).fetchall()
    return {"requests": [dict(row) for row in rows]}


@router.post("/v1/ai/developer-access/match-requests/{request_id}/review")
def review_match_creation_request(
    request_id: str, body: MatchCreationReviewRequest,
    authorization: str | None = Header(default=None),
):
    require_owner_access(authorization)
    if len(request_id) > 64:
        raise HTTPException(status_code=404, detail="Match request not found")
    now = time.time()
    with _db() as db:
        _ensure_match_creation_table(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM ai_match_creation_requests WHERE request_id=?", (request_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Match request not found")
        if row["request_status"] != "pending_owner_review":
            raise HTTPException(status_code=409, detail="Match request is no longer pending review")
        if float(row["expires_at"]) <= now:
            db.execute(
                "UPDATE ai_match_creation_requests SET request_status='expired',reviewed_at=? WHERE request_id=?",
                (now, request_id),
            )
            _audit(db, row["session_id"], "match_creation_expired", "request_id=" + request_id)
            return {"request_id": request_id, "status": "expired", "created": False}
        if body.decision == "reject":
            db.execute(
                "UPDATE ai_match_creation_requests SET request_status='rejected',reviewed_at=?,review_reason=? WHERE request_id=?",
                (now, body.reason, request_id),
            )
            _audit(db, row["session_id"], "match_creation_rejected", "request_id=" + request_id)
            return {"request_id": request_id, "status": "rejected", "created": False}
        match_id = "cg-ai-" + uuid.uuid4().hex[:20]
        db.execute(
            "UPDATE ai_match_creation_requests SET request_status='processing',reviewed_at=?,match_id=?,review_reason=? WHERE request_id=? AND request_status='pending_owner_review'",
            (now, match_id, body.reason, request_id),
        )
        draft = dict(row)
    try:
        from . import main as app_main
        payload = app_main.MatchInput(
            id=match_id, title=draft["title"], sport=draft["sport"],
            status=draft["match_status"], scheduled_at=draft["scheduled_at"],
            finished_at=draft["finished_at"], stream_url="",
        )
        created = app_main.create_match_record(payload)
    except Exception as exc:
        with _db() as db:
            db.execute(
                "UPDATE ai_match_creation_requests SET request_status='failed',review_reason=? WHERE request_id=? AND request_status='processing'",
                (str(getattr(exc, "detail", "Match creation failed"))[:300], request_id),
            )
            _audit(db, draft["session_id"], "match_creation_failed", "request_id=" + request_id)
        raise
    with _db() as db:
        db.execute(
            "UPDATE ai_match_creation_requests SET request_status='executed',match_id=?,review_reason=? WHERE request_id=? AND request_status='processing'",
            (match_id, body.reason, request_id),
        )
        _audit(db, draft["session_id"], "match_creation_approved", "request_id=" + request_id + "; match_id=" + match_id)
    return {"request_id": request_id, "status": "executed", "created": True, "match_id": created["id"]}


def _oauth_base_url_status() -> dict:
    """Check URL syntax only; this does not prove DNS, TLS, or reachability."""
    configured = os.getenv("CRICKET_GURU_PUBLIC_BASE_URL", "").strip()
    if not configured:
        return {"configured": False, "valid_https": False}
    valid = False
    try:
        # Reject whitespace/control characters and URL delimiters that can make
        # a copied issuer ambiguous even when urlsplit accepts the string.
        if any(ch.isspace() or ord(ch) < 32 for ch in configured) or chr(92) in configured:
            raise ValueError("non-canonical URL")
        parsed = urlsplit(configured)
        host = parsed.hostname
        valid = (
            parsed.scheme.lower() == "https"
            and bool(host)
            and parsed.netloc != ""
            and parsed.username is None
            and parsed.password is None
            and "?" not in configured
            and "#" not in configured
            and not host.endswith(".")
        )
        # Accessing .port validates malformed and out-of-range port values.
        _ = parsed.port
        if valid:
            # Require a syntactically valid DNS hostname or IP literal.
            import ipaddress
            try:
                ipaddress.ip_address(host)
            except ValueError:
                ascii_host = host.encode("idna").decode("ascii")
                labels = ascii_host.split(".")
                valid = bool(labels) and all(
                    label and len(label) <= 63
                    and label[0].isalnum() and label[-1].isalnum()
                    and all(ch.isalnum() or ch == "-" for ch in label)
                    for label in labels
                ) and len(ascii_host) <= 253
        # A base path is allowed, but dot segments are not canonical.
        if valid:
            from urllib.parse import unquote
            decoded_segments = unquote(parsed.path).split("/")
            valid = all(segment not in {".", ".."} for segment in decoded_segments)
    except (UnicodeError, ValueError):
        valid = False
    return {"configured": True, "valid_https": bool(valid)}


@router.get("/v1/ai/developer-access/oauth-readiness")
def ai_developer_oauth_readiness(authorization: str | None = Header(default=None)):
    """Owner-only factual readiness report; this does not enable OAuth."""
    require_owner_access(authorization)
    base = _oauth_base_url_status()
    blockers = [
        "OAuth 2.1 authorization, token, and metadata endpoints are not implemented",
        "OAuth client registration and exact redirect URI policy are not configured",
        "OAuth authorization-code and PKCE S256 exchange tests are not implemented",
        "Production HTTPS deployment and external reachability have not been verified",
    ]
    if not base["configured"]:
        blockers.append("CRICKET_GURU_PUBLIC_BASE_URL is not configured")
    elif not base["valid_https"]:
        blockers.append("CRICKET_GURU_PUBLIC_BASE_URL must be a valid HTTPS URL without credentials, query, or fragment")
    return {
        "oauth_implemented": False,
        "oauth_enabled": False,
        "oauth_ready": False,
        "public_base_url": base,
        "blockers": blockers,
        "message": "Readiness only. No OAuth endpoint is enabled and no connection URL is being advertised.",
    }


@router.post("/v1/ai/developer-access/mcp")
async def ai_developer_mcp_runtime(request: Request):
    """MCP Streamable HTTP endpoint for ChatGPT's remote MCP connector."""
    import json
    from fastapi import Request
    from fastapi.responses import JSONResponse, Response

    if not isinstance(request, Request):
        raise HTTPException(status_code=400, detail="Invalid MCP request")
    authorization = request.headers.get("authorization")
    # Authenticate the session once. Tool-specific permissions are checked only
    # when a tool is called, avoiding false scope_denied audit events.
    session = authenticate_ai_developer_session(authorization)

    try:
        raw_body = await request.body()
        if len(raw_body) > 65536:
            raise HTTPException(status_code=413, detail="MCP request exceeds the 64 KiB limit")
        payload = json.loads(raw_body)
    except HTTPException:
        raise
    except Exception:
        return JSONResponse(_mcp_jsonrpc(None, error={"code": -32700, "message": "Parse error"}), status_code=400)
    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0" or not isinstance(payload.get("method"), str):
        return JSONResponse(_mcp_jsonrpc(payload.get("id") if isinstance(payload, dict) else None,
                                        error={"code": -32600, "message": "Invalid Request"}), status_code=400)
    method = payload["method"]
    request_id = payload.get("id")
    if method.startswith("notifications/"):
        if method != "notifications/initialized":
            return Response(status_code=202)
        return Response(status_code=202)
    if request_id is None:
        return Response(status_code=202)

    if method == "initialize":
        result = {
            "protocolVersion": "2025-03-26",
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "cricket_guru-ai-developer-runtime", "version": "1.0.0"},
            "instructions": "Owner-controlled temporary access only. Tool calls are scope checked. Proposals never execute automatically.",
        }
        return JSONResponse(_mcp_jsonrpc(request_id, result=result))
    if method == "ping":
        return JSONResponse(_mcp_jsonrpc(request_id, result={}))
    if method == "tools/list":
        # Re-check the granted scopes for each request; do not cache permissions.
        scopes = session["scopes"]
        return JSONResponse(_mcp_jsonrpc(request_id, result={"tools": _mcp_tool_catalog(scopes)}))
    if method == "tools/call":
        params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
        name = params.get("name")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        try:
            if name == "list_repository_files":
                require_ai_developer_scope(authorization, "repository_review")
                output = await _list_public_repository_files(arguments.get("path", ""))
            elif name == "read_repository_file":
                require_ai_developer_scope(authorization, "repository_review")
                output = await _read_public_repository_file(arguments.get("path", ""))
            elif name == "submit_repository_finding":
                live = require_ai_developer_scope(authorization, "repository_review")
                output = _create_repository_finding(arguments, live["session_id"])
            elif name == "inspect_match_catalogue":
                require_ai_developer_scope(authorization, "matches_read")
                from . import main as app_main
                status = arguments.get("status")
                if status is not None and status not in {"upcoming", "live", "finished"}:
                    raise ValueError("Invalid match status")
                limit = arguments.get("limit", 100)
                offset = arguments.get("offset", 0)
                if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
                    raise ValueError("limit must be an integer from 1 to 200")
                if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= 5000:
                    raise ValueError("offset must be an integer from 0 to 5000")
                result = app_main.viewer_matches(limit=limit, status=status, offset=offset)
                output = {"matches": [{key: item.get(key) for key in ("id", "title", "sport", "status", "scheduled_at", "finished_at", "updated_at")} for item in result.get("matches", [])], "pagination": result.get("pagination", {}), "read_only": True, "stream_urls_included": False}
            elif name == "inspect_match":
                require_ai_developer_scope(authorization, "matches_read")
                from . import main as app_main
                match_id = arguments.get("match_id")
                if not isinstance(match_id, str) or not match_id.strip() or len(match_id.strip()) > 128:
                    raise ValueError("match_id must contain 1 to 128 characters")
                output = app_main.viewer_match_detail(match_id.strip())
                output["read_only"] = True
                output["stream_urls_included"] = False
            elif name == "inspect_match_monitoring":
                require_ai_developer_scope(authorization, "matches_read")
                from . import main as app_main
                limit = arguments.get("limit", 30)
                if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
                    raise ValueError("limit must be an integer from 1 to 50")
                now = datetime.now(timezone.utc)
                with app_main.connect() as db:
                    counts = {
                        row["status"]: int(row["total"])
                        for row in db.execute(
                            "SELECT status,COUNT(*) AS total FROM matches GROUP BY status"
                        ).fetchall()
                    }
                    rows = db.execute(
                        """SELECT m.id,m.title,m.sport,m.status,m.scheduled_at,m.finished_at,
                                  m.updated_at,d.updated_at AS score_updated_at,d.provider_source
                           FROM matches m LEFT JOIN match_details d ON d.match_id=m.id
                           WHERE m.status IN ('upcoming','live')
                           ORDER BY CASE m.status WHEN 'live' THEN 0 ELSE 1 END,
                                    m.scheduled_at ASC LIMIT ?""",
                        (limit,),
                    ).fetchall()
                    settings_rows = db.execute(
                        "SELECT key,value FROM settings WHERE key IN "
                        "('live_score_provider_sync_status','match_status_sync_status',"
                        "'live_score_provider_quality_status')"
                    ).fetchall()
                settings = {row["key"]: row["value"] for row in settings_rows}
                def safe_json(key):
                    try:
                        value = json.loads(settings.get(key, "{}"))
                        return value if isinstance(value, dict) else {}
                    except (TypeError, ValueError):
                        return {}
                matches = []
                for row in rows:
                    score_age = None
                    if row["score_updated_at"]:
                        try:
                            updated = datetime.fromisoformat(str(row["score_updated_at"]).replace("Z", "+00:00"))
                            if updated.tzinfo is None:
                                updated = updated.replace(tzinfo=timezone.utc)
                            score_age = max(0, int((now - updated.astimezone(timezone.utc)).total_seconds()))
                        except (TypeError, ValueError):
                            score_age = None
                    matches.append({
                        "id": row["id"], "title": row["title"], "sport": row["sport"],
                        "status": row["status"], "scheduled_at": row["scheduled_at"],
                        "finished_at": row["finished_at"], "updated_at": row["updated_at"],
                        "score_updated_at": row["score_updated_at"],
                        "score_age_seconds": score_age,
                        "score_freshness": (
                            "missing" if score_age is None else
                            "fresh" if score_age <= 180 else
                            "stale"
                        ),
                        "provider_source": row["provider_source"],
                    })
                worker = app_main.WORKER_STATE
                output = {
                    "counts": {
                        "upcoming": counts.get("upcoming", 0),
                        "live": counts.get("live", 0),
                        "finished": counts.get("finished", 0),
                    },
                    "matches": matches,
                    "live_score_provider": safe_json("live_score_provider_sync_status"),
                    "match_status_provider": safe_json("match_status_sync_status"),
                    "score_quality": safe_json("live_score_provider_quality_status"),
                    "worker": {
                        "running": bool(worker.get("running")),
                        "heartbeat_at": worker.get("heartbeat_at"),
                        "last_cycle_at": worker.get("last_cycle_at"),
                        "cycle_count": int(worker.get("cycle_count", 0)),
                        "current_phase": worker.get("current_phase"),
                        "phase_errors": dict(worker.get("phase_errors", {})),
                    },
                    "read_only": True,
                    "stream_urls_included": False,
                    "generated_at": now.isoformat(),
                }
            elif name == "submit_match_creation_request":
                live = require_ai_developer_scope(authorization, "matches_read")
                output = _create_match_creation_request(arguments, live["session_id"])
            elif name == "prepare_match_draft":
                require_ai_developer_scope(authorization, "matches_read")
                title = arguments.get("title")
                sport = arguments.get("sport")
                status = arguments.get("status")
                if not isinstance(title, str) or not title.strip() or len(title.strip()) > 240:
                    raise ValueError("title must contain 1 to 240 characters")
                if not isinstance(sport, str) or not sport.strip() or len(sport.strip()) > 80:
                    raise ValueError("sport must contain 1 to 80 characters")
                if status not in {"upcoming", "live", "finished"}:
                    raise ValueError("Invalid match status")
                def normalize_match_time(field_name):
                    raw = arguments.get(field_name)
                    if raw is None or raw == "":
                        return None
                    if not isinstance(raw, str) or len(raw) > 64:
                        raise ValueError(field_name + " must be an ISO-8601 timestamp")
                    try:
                        parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
                    except ValueError as exc:
                        raise ValueError(field_name + " must be an ISO-8601 timestamp") from exc
                    if parsed.tzinfo is None or parsed.utcoffset() is None:
                        raise ValueError(field_name + " must include a timezone offset")
                    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
                scheduled_at = normalize_match_time("scheduled_at")
                finished_at = normalize_match_time("finished_at")
                if status == "upcoming" and scheduled_at is None:
                    raise ValueError("Upcoming matches require scheduled_at with a timezone")
                if status != "finished" and finished_at is not None:
                    raise ValueError("finished_at is only valid for finished matches")
                output = {
                    "draft": {"title": title.strip(), "sport": sport.strip(), "status": status,
                              "scheduled_at": scheduled_at, "finished_at": finished_at},
                    "validation": "passed", "requires_owner_confirmation": True,
                    "write_executed": False, "match_id_generated": False, "stored": False,
                    "message": "Draft preview only. No match was created, updated, or stored."
                }
            elif name == "create_match":
                require_ai_developer_scope(authorization, "matches_write")
                from .ai_action_approvals import create_action_request
                proposal = create_action_request("create_match", arguments)
                output = {"action_proposal": proposal, "created": False,
                          "requires_owner_confirmation": True,
                          "message": "Match creation is queued for explicit Owner approval. No match has been created."}
            elif name == "set_match_status":
                require_ai_developer_scope(authorization, "matches_write")
                from .ai_action_approvals import create_action_request
                proposal = create_action_request("set_match_status", arguments)
                output = {"action_proposal": proposal, "updated": False,
                          "requires_owner_confirmation": True,
                          "message": "Match status change is queued for explicit Owner approval. No match was changed."}
            elif name == "list_channels_safe":
                require_ai_developer_scope(authorization, "channels_manage")
                from . import channels as channel_module
                channel_module.ensure_schema()
                with channel_module.db_connect() as channel_db:
                    rows = channel_db.execute(
                        "SELECT channel_id,name,country,category,enabled FROM channels ORDER BY country,category,name LIMIT 500"
                    ).fetchall()
                output = {"channels": [{**dict(row), "enabled": bool(row["enabled"])} for row in rows],
                          "stream_urls_included": False, "credentials_included": False}
            elif name == "set_channel_enabled":
                require_ai_developer_scope(authorization, "channels_manage")
                from .ai_action_approvals import create_action_request
                proposal = create_action_request("set_channel_enabled", arguments)
                output = {"action_proposal": proposal, "updated": False,
                          "requires_owner_confirmation": True,
                          "message": "Channel change is queued for explicit Owner approval. No channel was changed."}
            elif name == "get_app_diagnostics":
                require_ai_developer_scope(authorization, "diagnostics_read")
                output = _mcp_diagnostics()
            elif name == "submit_change_proposal":
                live = require_ai_developer_scope(authorization, "change_proposals")
                output = _save_change_proposal(arguments, live["session_id"])
            else:
                return JSONResponse(_mcp_jsonrpc(request_id, error={"code": -32602, "message": "Unknown tool"}))
        except HTTPException as exc:
            # MCP tools/call reports tool-level authorization failures in the
            # standard result envelope; JSON-RPC errors are reserved for
            # protocol/method failures.
            return JSONResponse(_mcp_jsonrpc(request_id, result={
                "content": [{"type": "text", "text": str(exc.detail)[:300]}],
                "isError": True,
            }))
        except (ValueError, TypeError) as exc:
            return JSONResponse(_mcp_jsonrpc(request_id, result={
                "content": [{"type": "text", "text": str(exc)[:300]}],
                "isError": True,
            }))
        return JSONResponse(_mcp_jsonrpc(request_id, result={
            "content": [{"type": "text", "text": json.dumps(output, ensure_ascii=False)}],
            "structuredContent": output,
            "isError": False,
        }))
    return JSONResponse(_mcp_jsonrpc(request_id, error={"code": -32601, "message": "Method not found"}))



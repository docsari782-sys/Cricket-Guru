"""Central owner-only security controls for CRICKET_GURU TV."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import sqlite3
from contextvars import ContextVar
from pathlib import Path

from fastapi import HTTPException

# Set by the HTTP middleware for the lifetime of each request.
_NO_HTTP_REQUEST = object()
firebase_id_token_context: ContextVar[object] = ContextVar("cricket_guru_firebase_id_token", default=_NO_HTTP_REQUEST)

from .database import connect_sqlite


def _db_path() -> Path:
    return Path(os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3"))


def _connect() -> sqlite3.Connection:
    path = _db_path()
    db = connect_sqlite(path, timeout=10)
    db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    return db


OWNER_FAILURE_LIMIT = max(3, min(int(os.getenv("CRICKET_GURU_OWNER_FAILURE_LIMIT", "8")), 30))
OWNER_FAILURE_WINDOW_SECONDS = max(60, min(int(os.getenv("CRICKET_GURU_OWNER_FAILURE_WINDOW_SECONDS", "900")), 3600))
OWNER_LOCKOUT_SECONDS = max(60, min(int(os.getenv("CRICKET_GURU_OWNER_LOCKOUT_SECONDS", "900")), 3600))

def _client_key(client_ip: str) -> str:
    # Store only a one-way digest; never persist raw client IP addresses.
    return hashlib.sha256(client_ip.encode("utf-8", errors="ignore")).hexdigest()

def _ensure_rate_limit_table(db: sqlite3.Connection) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS owner_auth_failures (client_key TEXT PRIMARY KEY, window_started REAL NOT NULL, attempts INTEGER NOT NULL, blocked_until REAL NOT NULL DEFAULT 0)")

def owner_rate_limit_status(client_ip: str, now: float | None = None) -> dict:
    current = time.time() if now is None else now
    with _connect() as db:
        _ensure_rate_limit_table(db)
        row = db.execute("SELECT window_started,attempts,blocked_until FROM owner_auth_failures WHERE client_key=?", (_client_key(client_ip),)).fetchone()
    if not row:
        return {"blocked": False, "retry_after": 0, "attempts": 0}
    window_started, attempts, blocked_until = row
    if blocked_until > current:
        return {"blocked": True, "retry_after": max(1, int(blocked_until-current)), "attempts": attempts}
    if current-window_started >= OWNER_FAILURE_WINDOW_SECONDS:
        return {"blocked": False, "retry_after": 0, "attempts": 0}
    return {"blocked": False, "retry_after": 0, "attempts": attempts}

def record_owner_auth_failure(client_ip: str, now: float | None = None) -> dict:
    current = time.time() if now is None else now
    key = _client_key(client_ip)
    with _connect() as db:
        _ensure_rate_limit_table(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT window_started,attempts,blocked_until FROM owner_auth_failures WHERE client_key=?", (key,)).fetchone()
        if (not row or current-row[0] >= OWNER_FAILURE_WINDOW_SECONDS or (row[2] and row[2] <= current)):
            started, attempts, blocked_until = current, 0, 0.0
        else:
            started, attempts, blocked_until = row
        attempts += 1
        if attempts >= OWNER_FAILURE_LIMIT:
            blocked_until = current + OWNER_LOCKOUT_SECONDS
        db.execute("INSERT INTO owner_auth_failures(client_key,window_started,attempts,blocked_until) VALUES(?,?,?,?) ON CONFLICT(client_key) DO UPDATE SET window_started=excluded.window_started,attempts=excluded.attempts,blocked_until=excluded.blocked_until", (key, started, attempts, blocked_until))
    return {"blocked": blocked_until > current, "retry_after": max(1, int(blocked_until-current)) if blocked_until > current else 0, "attempts": attempts}

def clear_owner_auth_failures(client_ip: str) -> None:
    with _connect() as db:
        _ensure_rate_limit_table(db)
        db.execute("DELETE FROM owner_auth_failures WHERE client_key=?", (_client_key(client_ip),))

def owner_token() -> str:
    # CRICKET_GURU_OWNER_TOKEN is preferred; the legacy admin token remains a
    # migration fallback so existing deployments do not lock themselves out.
    return os.getenv("CRICKET_GURU_OWNER_TOKEN", "").strip() or os.getenv("CRICKET_GURU_ADMIN_TOKEN", "").strip()


def verify_firebase_id_token(token: str | None) -> dict:
    """Verify a Firebase ID token and restrict it to the configured owner UID."""
    if not token or len(token) > 8192:
        raise HTTPException(status_code=401, detail="Firebase authentication required")
    expected_uid = os.getenv("CRICKET_GURU_OWNER_FIREBASE_UID", "").strip()
    if not expected_uid:
        raise HTTPException(status_code=503, detail="Owner Firebase UID is not configured")

    try:
        import firebase_admin
        from firebase_admin import auth
        try:
            firebase_admin.get_app()
        except ValueError:
            # Prefer an explicitly supplied Cricket Guru service-account secret.
            # Raw JSON and base64-encoded JSON are supported; never write the
            # credential to disk or log its contents.
            service_account_json = os.getenv("CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
            service_account_b64 = os.getenv("CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_JSON_BASE64", "").strip()
            if service_account_json and service_account_b64:
                raise ValueError("Configure only one Firebase service-account secret format")
            credential_data = None
            if service_account_b64:
                try:
                    credential_data = json.loads(base64.b64decode(service_account_b64, validate=True))
                except Exception as exc:
                    raise ValueError("Firebase service-account base64 JSON is invalid") from exc
            elif service_account_json:
                try:
                    credential_data = json.loads(service_account_json)
                except json.JSONDecodeError as exc:
                    raise ValueError("Firebase service-account JSON is invalid") from exc
            if credential_data is not None:
                if not isinstance(credential_data, dict) or credential_data.get("type") != "service_account":
                    raise ValueError("Firebase credential must be a service-account JSON object")
                from firebase_admin import credentials
                firebase_admin.initialize_app(credentials.Certificate(credential_data))
            else:
                # Retain Application Default Credentials for managed runtimes
                # that provide them without an explicit secret.
                firebase_admin.initialize_app()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Firebase Admin verifier is unavailable") from exc

    try:
        decoded = auth.verify_id_token(token, check_revoked=True)
    except Exception as exc:
        # Invalid, expired, revoked, or disabled-user tokens are authentication failures.
        name = type(exc).__name__
        if name in {"InvalidIdTokenError", "ExpiredIdTokenError", "RevokedIdTokenError", "UserDisabledError", "UserNotFoundError", "InvalidArgumentError"}:
            raise HTTPException(status_code=401, detail="Firebase ID token is invalid or expired") from exc
        raise HTTPException(status_code=503, detail="Firebase token verification is temporarily unavailable") from exc

    if not isinstance(decoded, dict) or not decoded.get("uid"):
        raise HTTPException(status_code=401, detail="Firebase ID token is invalid")
    if not hmac.compare_digest(str(decoded["uid"]), expected_uid):
        raise HTTPException(status_code=403, detail="This Firebase account is not the configured owner")
    return decoded


def verify_owner(authorization: str | None) -> None:
    firebase_context = firebase_id_token_context.get()
    # HTTP middleware always sets this context (including None for a missing header).
    # Internal server-to-server calls have no HTTP context and retain their separate auth path.
    if firebase_context is not _NO_HTTP_REQUEST:
        # Every HTTP Owner request must prove both factors: the configured
        # Owner bearer token and a valid Firebase ID token for the Owner UID.
        # Do not silently downgrade to bearer-only auth when the Firebase
        # header is missing; internal calls have no HTTP request context.
        verify_firebase_id_token(firebase_context if isinstance(firebase_context, str) else None)
    expected = owner_token()
    supplied = authorization.removeprefix("Bearer ").strip() if authorization else ""
    if not expected:
        raise HTTPException(status_code=503, detail="Owner credential is not configured")
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Owner authentication required")


def emergency_lock_status() -> bool:
    with _connect() as db:
        row = db.execute("SELECT value FROM settings WHERE key='emergency_lock'").fetchone()
    return bool(row and row[0] == "1")


def set_emergency_lock(locked: bool) -> None:
    with _connect() as db:
        db.execute(
            "INSERT INTO settings(key,value) VALUES('emergency_lock',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            ("1" if locked else "0",),
        )


def require_owner_access(authorization: str | None) -> None:
    verify_owner(authorization)
    if emergency_lock_status():
        raise HTTPException(
            status_code=423,
            detail="CRICKET_GURU TV Emergency Lock is active; privileged operations are blocked",
        )

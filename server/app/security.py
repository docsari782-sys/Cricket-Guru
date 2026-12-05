"""Central owner-only security controls for CRICFY TV."""
from __future__ import annotations

import hmac
import os
import sqlite3
from pathlib import Path

from fastapi import HTTPException


def _db_path() -> Path:
    return Path(os.getenv("CRICFY_DB_PATH", "data/cricfy_bot.sqlite3"))


def _connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    return db


def owner_token() -> str:
    # CRICFY_OWNER_TOKEN is preferred; the legacy admin token remains a
    # migration fallback so existing deployments do not lock themselves out.
    return os.getenv("CRICFY_OWNER_TOKEN", "").strip() or os.getenv("CRICFY_ADMIN_TOKEN", "").strip()


def verify_owner(authorization: str | None) -> None:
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
            detail="CRICFY TV Emergency Lock is active; privileged operations are blocked",
        )

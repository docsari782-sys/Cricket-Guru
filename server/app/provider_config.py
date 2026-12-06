"""Encrypted server-side configuration for the trusted live-score provider."""
from __future__ import annotations

import os
from cryptography.fernet import Fernet, InvalidToken
from .database import connect_sqlite


def _fernet() -> Fernet:
    key = os.getenv("CRICKET_GURU_CONFIG_ENCRYPTION_KEY", "").strip()
    if not key:
        raise RuntimeError("CRICKET_GURU_CONFIG_ENCRYPTION_KEY is not configured")
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise RuntimeError("CRICKET_GURU_CONFIG_ENCRYPTION_KEY must be a valid Fernet key") from exc


def encrypt_provider_token(token: str) -> str:
    return _fernet().encrypt(token.encode("utf-8")).decode("ascii")


def decrypt_provider_token(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeEncodeError, ValueError) as exc:
        raise RuntimeError("Stored provider credential cannot be decrypted") from exc


def load_provider_config(db_path: str) -> dict:
    with connect_sqlite(db_path, timeout=20) as db:
        rows = db.execute(
            "SELECT key,value FROM settings WHERE key IN "
            "('live_score_provider_url','live_score_provider_enabled','live_score_provider_token_enc')"
        ).fetchall()
    settings = {row["key"]: row["value"] for row in rows}
    url = settings.get("live_score_provider_url", "").strip()
    enabled = settings.get("live_score_provider_enabled", "0") == "1"
    encrypted = settings.get("live_score_provider_token_enc", "")
    token = decrypt_provider_token(encrypted) if encrypted else ""
    return {"url": url, "enabled": enabled, "token": token, "token_configured": bool(encrypted)}

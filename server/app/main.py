"""Cricket Guru server-side automation service.

The service is intentionally conservative: a finished match is never deleted
unless an administrator/source has recorded a recent, explicit verification.
"""
from __future__ import annotations

import asyncio
import httpx
import hashlib
import hmac
import json
import logging
import re
import os
import sqlite3
import stat as stat_module
import shutil
import time
import tempfile
import unicodedata
from contextlib import asynccontextmanager, closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from cryptography.fernet import Fernet
from botocore.config import Config as BotoConfig

from .database import connect_sqlite, enable_wal
from .verifier import verify_with_provider
from .live_scores import sync_live_scores, normalize_live_score_payload
from .fixture_provider import sync_fixtures, router as fixture_provider_router
from .partner_web_sources import router as partner_web_sources_router
from .provider_config import encrypt_provider_token, load_provider_config
from .ai_gateway import router as ai_router
from .sports_branding import router as sports_branding_router, ensure_branding_schema
from .ai_conversations import router as ai_conversations_router
from .ai_developer_access import router as ai_developer_access_router
from .ai_platform import router as ai_platform_router
from .ai_action_approvals import router as ai_action_approvals_router
from .approvals import router as approvals_router
from .security import (firebase_id_token_context, verify_owner, verify_admin_login, issue_admin_session, require_owner_access, emergency_lock_status, set_emergency_lock, owner_rate_limit_status, record_owner_auth_failure, clear_owner_auth_failures)
from .streams import (
    router as streams_router,
    check_live_sources,
    run_scheduled_match_live_transitions,
    check_stream_reliability_alerts,
    queue_daily_telegram_recovery_report,
    dispatch_pending_telegram_daily_reports,
    dispatch_pending_telegram_notifications,
)
from .channels import router as channels_router, check_channel_sources, ensure_schema as ensure_channel_schema
from .xtream import router as xtream_router
from .discovery import router as discovery_router
from .provider_feeds import router as provider_feeds_router
from .sportapi_provider import router as sportapi_provider_router
from .sportmonks_cricket_provider import router as sportmonks_cricket_router
from .notifications import router as notifications_router
from .telegram import (
    router as telegram_router,
    telegram_status,
    poll_telegram_commands,
    create_admin_confirmation,
    invalidate_admin_confirmations,
    consume_admin_confirmation,
    record_admin_audit,
    recent_admin_audit,
    send_telegram_message,
)

APP_STARTED = time.time()
DB_PATH = Path(os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3"))
ADMIN_TOKEN = os.getenv("CRICKET_GURU_ADMIN_TOKEN", "")
WORKER_INTERVAL = max(15, int(os.getenv("CRICKET_GURU_WORKER_INTERVAL_SECONDS", "60")))
WORKER_PHASE_SLOW_SECONDS = max(30, min(int(os.getenv("CRICKET_GURU_WORKER_PHASE_SLOW_SECONDS", "600")), 3600))
VERIFY_MAX_AGE_SECONDS = 6 * 60 * 60
MAX_OFFSITE_BACKUP_BYTES = 512 * 1024 * 1024
VERIFIER_CHECK_INTERVAL_SECONDS = max(60, int(os.getenv("CRICKET_GURU_VERIFIER_CHECK_INTERVAL_SECONDS", "300")))
logger = logging.getLogger("cricket_guru.bot")
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
# Telegram Bot tokens appear in Telegram API request paths; suppress httpx INFO URLs.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

WORKER_STATE = {
    "running": False,
    "cycle_count": 0,
    "cycle_started_at": None,
    "last_cycle_at": None,
    "last_cycle_duration_ms": None,
    "cycle_phase_duration_ms": 0,
    "cycle_timing_active": False,
    "last_cycle_phase_duration_ms": None,
    "last_cycle_unaccounted_ms": None,
    "last_cycle_timing_anomaly": False,
    "last_error": None,
    "heartbeat_at": None,
    "started_at": None,
    "restart_count": 0,
    "current_phase": None,
    "last_phase": None,
    "last_phase_duration_ms": None,
    "phase_durations_ms": {},
    "phase_errors": {},
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def worker_cycle_timing_diagnostic(cycle_duration_ms: int, phase_duration_ms: int) -> dict:
    """Flag unusually large time not accounted for by sequential worker phases."""
    cycle_ms = max(0, int(cycle_duration_ms))
    phases_ms = max(0, int(phase_duration_ms))
    unaccounted_ms = max(0, cycle_ms - phases_ms)
    threshold_ms = max(30000, int(cycle_ms * 0.25))
    return {
        "cycle_duration_ms": cycle_ms,
        "phase_duration_ms": phases_ms,
        "unaccounted_ms": unaccounted_ms,
        "threshold_ms": threshold_ms,
        "anomaly": unaccounted_ms > threshold_ms,
    }


def connect() -> sqlite3.Connection:
    return connect_sqlite(DB_PATH, timeout=20)



def backup_directory() -> Path:
    configured = os.getenv("CRICKET_GURU_BACKUP_DIR", "").strip()
    return Path(configured) if configured else DB_PATH.parent / "backups"


def _sqlite_integrity(path: Path) -> str:
    with closing(sqlite3.connect(path, timeout=30)) as db:
        rows = db.execute("PRAGMA integrity_check").fetchall()
    return "ok" if rows and all(row[0] == "ok" for row in rows) else "; ".join(str(row[0]) for row in rows[:5])


def offsite_backup_configuration() -> tuple[dict | None, str]:
    """Return validated S3-compatible backup settings without exposing secrets."""
    names = {
        "bucket": os.getenv("CRICKET_GURU_OFFSITE_BUCKET", "").strip(),
        "region": os.getenv("CRICKET_GURU_OFFSITE_REGION", "").strip() or "auto",
        "access_key": os.getenv("CRICKET_GURU_OFFSITE_ACCESS_KEY", "").strip(),
        "secret_key": os.getenv("CRICKET_GURU_OFFSITE_SECRET_KEY", "").strip(),
        "encryption_key": os.getenv("CRICKET_GURU_OFFSITE_ENCRYPTION_KEY", "").strip(),
        "endpoint": os.getenv("CRICKET_GURU_OFFSITE_ENDPOINT", "").strip(),
    }
    configured = any(names.values())
    if not configured:
        return None, "Off-site backup is not configured."
    required = ("bucket", "access_key", "secret_key", "encryption_key")
    missing = [key for key in required if not names[key]]
    if missing:
        return None, "Off-site backup configuration is incomplete: " + ", ".join(missing)
    try:
        Fernet(names["encryption_key"].encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        return None, "Off-site encryption key is invalid; generate a Fernet key and store it securely."
    return names, "Off-site encrypted backup configuration is present."


def _offsite_s3_client(settings: dict):
    import boto3
    return boto3.client(
        "s3",
        endpoint_url=settings["endpoint"] or None,
        region_name=settings["region"],
        aws_access_key_id=settings["access_key"],
        aws_secret_access_key=settings["secret_key"],
        config=BotoConfig(
            connect_timeout=4,
            read_timeout=12,
            retries={"max_attempts": 1, "mode": "standard"},
            s3={"addressing_style": "path"} if settings["endpoint"] else {},
        ),
    )


def upload_encrypted_offsite_backup(path: Path) -> dict:
    settings, detail = offsite_backup_configuration()
    if settings is None:
        return {"status": "not_configured", "detail": detail}
    from cryptography.fernet import Fernet
    metadata = path.stat(follow_symlinks=False)
    if not stat_module.S_ISREG(metadata.st_mode):
        raise ValueError("Off-site backup source must be a regular file")
    if metadata.st_size <= 0 or metadata.st_size > MAX_OFFSITE_BACKUP_BYTES:
        raise ValueError("Off-site backup size is outside the permitted limit")
    with path.open("rb") as source:
        plaintext = source.read(MAX_OFFSITE_BACKUP_BYTES + 1)
    if len(plaintext) != metadata.st_size or len(plaintext) > MAX_OFFSITE_BACKUP_BYTES:
        raise OSError("Local backup changed while preparing off-site upload")
    encrypted = Fernet(settings["encryption_key"].encode("ascii")).encrypt(plaintext)
    if len(encrypted) > MAX_OFFSITE_BACKUP_BYTES:
        raise ValueError("Encrypted off-site backup exceeds the permitted storage limit")
    ciphertext_sha256 = hashlib.sha256(encrypted).hexdigest()
    plaintext_sha256 = hashlib.sha256(plaintext).hexdigest()
    object_key = "cricket_guru-encrypted-backups/" + path.name + ".fernet"
    client = _offsite_s3_client(settings)
    client.put_object(
        Bucket=settings["bucket"],
        Key=object_key,
        Body=encrypted,
        ContentType="application/octet-stream",
        Metadata={
            "encryption": "fernet",
            "backup_id": path.name,
            "ciphertext_sha256": ciphertext_sha256,
            "plaintext_sha256": plaintext_sha256,
        },
    )
    uploaded = client.head_object(Bucket=settings["bucket"], Key=object_key)
    uploaded_metadata = uploaded.get("Metadata", {})
    if (int(uploaded.get("ContentLength", -1)) != len(encrypted)
            or uploaded_metadata.get("ciphertext_sha256") != ciphertext_sha256
            or uploaded_metadata.get("plaintext_sha256") != plaintext_sha256
            or uploaded_metadata.get("encryption") != "fernet"):
        raise OSError("Uploaded off-site backup failed remote verification")
    return {
        "status": "uploaded",
        "object_key": object_key,
        "encrypted_size_bytes": len(encrypted),
        "ciphertext_sha256": ciphertext_sha256,
        "verified": True,
    }


def offsite_bucket_retention_report() -> dict:
    settings, detail = offsite_backup_configuration()
    try:
        required_days = max(1, min(int(os.getenv("CRICKET_GURU_OFFSITE_RETENTION_DAYS", "90")), 3650))
    except (TypeError, ValueError):
        required_days = 90
    if settings is None:
        return {
            "configured": False,
            "versioning_enabled": False,
            "lifecycle_retention_days": None,
            "required_retention_days": required_days,
            "detail": detail,
        }
    client = _offsite_s3_client(settings)
    report = {
        "configured": True,
        "versioning_enabled": False,
        "lifecycle_retention_days": None,
        "required_retention_days": required_days,
        "detail": "",
    }
    try:
        versioning = client.get_bucket_versioning(Bucket=settings["bucket"])
        report["versioning_enabled"] = versioning.get("Status") == "Enabled"
        lifecycle = client.get_bucket_lifecycle_configuration(Bucket=settings["bucket"])
        rules = lifecycle.get("Rules", [])
        matching_days = []
        for rule in rules:
            if rule.get("Status") != "Enabled":
                continue
            rule_filter = rule.get("Filter", {})
            prefix = rule_filter.get("Prefix", rule.get("Prefix", ""))
            if prefix != "cricket_guru-encrypted-backups/":
                continue
            expiration = rule.get("Expiration", {})
            days = expiration.get("Days")
            if isinstance(days, int) and days > 0:
                matching_days.append(days)
        report["lifecycle_retention_days"] = min(matching_days) if matching_days else None
        version_ok = report["versioning_enabled"]
        retention_ok = (report["lifecycle_retention_days"] is not None
                        and report["lifecycle_retention_days"] >= required_days)
        report["ready"] = version_ok and retention_ok
        report["detail"] = (
            "Bucket versioning is enabled and an active lifecycle rule retains encrypted backups for at least "
            + str(required_days) + " days."
            if report["ready"] else
            "Bucket policy needs attention: enable versioning and configure an active lifecycle expiration rule "
            "for cricket_guru-encrypted-backups/ with at least " + str(required_days) + " days retention."
        )
    except Exception as exc:
        report["ready"] = False
        report["detail"] = "Bucket versioning or lifecycle policy could not be verified: " + type(exc).__name__
        logger.warning("Off-site bucket policy check failed: %s", type(exc).__name__)
    return report


def offsite_backup_readiness() -> tuple[bool, str]:
    settings, detail = offsite_backup_configuration()
    if settings is None:
        return False, detail
    directory = backup_directory()
    backups = sorted(directory.glob("cricket_guru-*.sqlite3"),
                     key=lambda item: item.stat().st_mtime, reverse=True) if directory.exists() else []
    if not backups:
        return False, "Off-site backup is configured, but no local backup exists to verify."
    key = "cricket_guru-encrypted-backups/" + backups[0].name + ".fernet"
    try:
        remote = _offsite_s3_client(settings).head_object(Bucket=settings["bucket"], Key=key)
        local_sha256 = hashlib.sha256(backups[0].read_bytes()).hexdigest()
        remote_metadata = remote.get("Metadata", {})
        if (remote_metadata.get("plaintext_sha256") != local_sha256
                or remote_metadata.get("encryption") != "fernet"
                or int(remote.get("ContentLength", 0)) <= 0):
            return False, "Latest remote backup metadata or plaintext checksum does not match the local snapshot."
        return True, "Latest encrypted off-site object metadata and local plaintext checksum match."
    except Exception as exc:
        logger.warning("Off-site backup readiness check failed: %s", type(exc).__name__)
        return False, "Latest encrypted off-site backup could not be verified; check bucket access and upload status."


def list_encrypted_offsite_backups(limit: int = 50) -> dict:
    settings, detail = offsite_backup_configuration()
    if settings is None:
        raise RuntimeError(detail)
    response = _offsite_s3_client(settings).list_objects_v2(
        Bucket=settings["bucket"],
        Prefix="cricket_guru-encrypted-backups/",
        MaxKeys=max(1, min(int(limit), 100)),
    )
    items = []
    for item in response.get("Contents", []):
        key = str(item.get("Key", ""))
        match = re.fullmatch(r"cricket_guru-encrypted-backups/(cricket_guru-[A-Za-z0-9T._-]+\.sqlite3)\.fernet", key)
        if not match:
            continue
        items.append({
            "backup_id": match.group(1),
            "encrypted_size_bytes": int(item.get("Size", 0)),
            "modified_at": item["LastModified"].astimezone(timezone.utc).isoformat()
                if item.get("LastModified") else None,
        })
    items.sort(key=lambda item: item.get("modified_at") or "", reverse=True)
    return {"backups": items[:max(1, min(int(limit), 100))], "count": len(items)}


def verify_encrypted_offsite_backup(backup_id: str) -> dict:
    """Download and validate a remote backup without importing or modifying the live database."""
    if not backup_id or not re.fullmatch(r"cricket_guru-[A-Za-z0-9T._-]+\.sqlite3", backup_id):
        raise ValueError("Invalid off-site backup identifier")
    settings, detail = offsite_backup_configuration()
    if settings is None:
        raise RuntimeError(detail)
    object_key = "cricket_guru-encrypted-backups/" + backup_id + ".fernet"
    client = _offsite_s3_client(settings)
    head = client.head_object(Bucket=settings["bucket"], Key=object_key)
    encrypted_size = int(head.get("ContentLength", 0))
    if encrypted_size <= 0 or encrypted_size > MAX_OFFSITE_BACKUP_BYTES:
        raise ValueError("Off-site backup size is outside the permitted limit")
    response = client.get_object(Bucket=settings["bucket"], Key=object_key)
    encrypted = response["Body"].read(MAX_OFFSITE_BACKUP_BYTES + 1)
    if len(encrypted) != encrypted_size or len(encrypted) > MAX_OFFSITE_BACKUP_BYTES:
        raise sqlite3.DatabaseError("Off-site backup download size verification failed")
    metadata = head.get("Metadata", {})
    ciphertext_sha = hashlib.sha256(encrypted).hexdigest()
    if (metadata.get("encryption") != "fernet"
            or metadata.get("backup_id") != backup_id
            or metadata.get("ciphertext_sha256") != ciphertext_sha):
        raise sqlite3.DatabaseError("Off-site backup identity or ciphertext checksum verification failed")
    try:
        plaintext = Fernet(settings["encryption_key"].encode("ascii")).decrypt(encrypted)
    except Exception as exc:
        raise sqlite3.DatabaseError("Off-site backup authentication or decryption failed") from exc
    plaintext_sha = hashlib.sha256(plaintext).hexdigest()
    if metadata.get("plaintext_sha256") != plaintext_sha:
        raise sqlite3.DatabaseError("Decrypted off-site backup checksum verification failed")
    with tempfile.TemporaryDirectory(prefix="cricket_guru-backup-drill-") as temp_dir:
        probe = Path(temp_dir) / "recovery-check.sqlite3"
        probe.write_bytes(plaintext)
        os.chmod(probe, 0o600)
        integrity = _sqlite_integrity(probe)
        if integrity != "ok":
            raise sqlite3.DatabaseError("Decrypted off-site backup failed SQLite integrity check")
    record_event("INFO", "offsite_backup_recovery_drill_passed",
                 f"backup={backup_id};bytes={len(plaintext)};sha256={plaintext_sha}")
    return {
        "status": "verified",
        "backup_id": backup_id,
        "encrypted_size_bytes": encrypted_size,
        "database_size_bytes": len(plaintext),
        "ciphertext_sha256": ciphertext_sha,
        "plaintext_sha256": plaintext_sha,
        "sqlite_integrity": "ok",
        "live_database_changed": False,
        "verified_at": utc_now(),
    }


def queue_backup_failure_alert(backup_id: str, error_type: str, stage: str) -> str | None:
    """Queue a deduplicated Owner notice through the existing persistent Telegram outbox."""
    try:
        from .streams import db_connect as stream_db_connect, ensure_feedback_schema
        safe_id = str(backup_id)[:120]
        safe_stage = str(stage)[:60]
        safe_error = str(error_type)[:80]
        alert_id = hashlib.sha256(
            f"offsite-backup-failed:{safe_id}:{safe_stage}:{safe_error}".encode("utf-8")
        ).hexdigest()
        stamp = utc_now()
        payload = {
            "severity": "error",
            "title": "Cricket Guru Backup Failure",
            "match_id": "DATABASE_BACKUP",
            "source_id": safe_stage,
            "details": {
                "message": (
                    f"Encrypted backup operation failed during {safe_stage}. "
                    f"Backup: {safe_id or 'unknown'}. Error type: {safe_error}. "
                    "Check server logs and Admin Panel backup readiness before relying on recovery."
                )
            },
            "recommendations": ["Inspect backup status and verify a fresh recovery snapshot."],
        }
        with connect() as db:
            cursor_alert = db.execute(
                """INSERT OR IGNORE INTO database_backup_alerts
                   (alert_id,backup_id,stage,error_type,status,created_at,updated_at)
                   VALUES(?,?,?,?,'open',?,?)""",
                (alert_id, safe_id, safe_stage, safe_error, stamp, stamp),
            )
            if cursor_alert.rowcount:
                db.execute(
                    """INSERT INTO database_backup_alert_history
                       (alert_id,action,actor,created_at) VALUES(?,'created','system',?)""",
                    (alert_id, stamp),
                )
        with stream_db_connect() as db:
            ensure_feedback_schema(db)
            cursor = db.execute(
                """INSERT OR IGNORE INTO telegram_notification_outbox
                   (alert_id,payload_json,attempts,next_attempt_at,created_at)
                   VALUES(?,?,0,?,?)""",
                (alert_id, json.dumps(payload, ensure_ascii=False), stamp, stamp),
            )
        if cursor.rowcount:
            record_event("ERROR", "offsite_backup_failure_alert_queued",
                         f"stage={safe_stage};alert_id={alert_id}")
        return alert_id
    except Exception as exc:
        logger.warning("Backup failure alert could not be queued: %s", type(exc).__name__)
        return None


def restore_encrypted_offsite_backup(backup_id: str) -> dict:
    if not backup_id or not re.fullmatch(r"cricket_guru-[A-Za-z0-9T._-]+\.sqlite3", backup_id):
        raise ValueError("Invalid off-site backup identifier")
    settings, detail = offsite_backup_configuration()
    if settings is None:
        raise RuntimeError(detail)
    object_key = "cricket_guru-encrypted-backups/" + backup_id + ".fernet"
    client = _offsite_s3_client(settings)
    metadata = client.head_object(Bucket=settings["bucket"], Key=object_key)
    encrypted_size = int(metadata.get("ContentLength", 0))
    if encrypted_size <= 0 or encrypted_size > MAX_OFFSITE_BACKUP_BYTES:
        raise ValueError("Off-site backup size is outside the permitted limit")
    response = client.get_object(Bucket=settings["bucket"], Key=object_key)
    encrypted = response["Body"].read(MAX_OFFSITE_BACKUP_BYTES + 1)
    if len(encrypted) != encrypted_size or len(encrypted) > MAX_OFFSITE_BACKUP_BYTES:
        raise sqlite3.DatabaseError("Off-site backup download size verification failed")
    remote_metadata = metadata.get("Metadata", {})
    if (remote_metadata.get("encryption") != "fernet"
            or remote_metadata.get("backup_id") != backup_id
            or remote_metadata.get("ciphertext_sha256") != hashlib.sha256(encrypted).hexdigest()):
        raise sqlite3.DatabaseError("Off-site backup checksum or metadata verification failed")
    try:
        plaintext = Fernet(settings["encryption_key"].encode("ascii")).decrypt(encrypted)
    except Exception as exc:
        raise sqlite3.DatabaseError("Off-site backup authentication or decryption failed") from exc
    if remote_metadata.get("plaintext_sha256") != hashlib.sha256(plaintext).hexdigest():
        raise sqlite3.DatabaseError("Decrypted off-site backup checksum verification failed")
    directory = backup_directory()
    directory.mkdir(parents=True, exist_ok=True)
    staged = directory / (backup_id + ".download.tmp")
    imported = directory / backup_id
    if imported.exists():
        imported = directory / (Path(backup_id).stem + "-remote-" +
                                datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + ".sqlite3")
    try:
        with open(staged, "xb") as handle:
            handle.write(plaintext)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(staged, 0o600)
        if _sqlite_integrity(staged) != "ok":
            raise sqlite3.DatabaseError("Decrypted off-site backup failed SQLite integrity check")
        os.replace(staged, imported)
        result = restore_database_backup(imported.name)
        result["source"] = "encrypted_offsite"
        result["downloaded_backup_id"] = imported.name
        return result
    finally:
        staged.unlink(missing_ok=True)


def local_database_backup_files(directory: Path) -> list[Path]:
    """Return only regular, non-symlink snapshots inside the backup directory."""
    candidates: list[tuple[float, Path]] = []
    try:
        entries = directory.glob("cricket_guru-*.sqlite3")
        for item in entries:
            try:
                metadata = item.stat(follow_symlinks=False)
                if not stat_module.S_ISREG(metadata.st_mode):
                    continue
                candidates.append((metadata.st_mtime, item))
            except OSError:
                # A concurrently removed or inaccessible entry is not a usable backup.
                continue
    except OSError:
        return []
    candidates.sort(key=lambda entry: entry[0], reverse=True)
    return [item for _, item in candidates]


def create_database_backup(retain: int = 14) -> dict:
    """Create and verify a consistent SQLite snapshot using SQLite's backup API."""
    if not DB_PATH.exists():
        raise FileNotFoundError("Database file does not exist")
    directory = backup_directory()
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    destination = directory / f"cricket_guru-{stamp}.sqlite3"
    temporary = destination.with_suffix(".sqlite3.tmp")
    try:
        with closing(connect()) as source, closing(sqlite3.connect(temporary, timeout=30)) as target:
            source.backup(target)
        integrity = _sqlite_integrity(temporary)
        if integrity != "ok":
            raise sqlite3.DatabaseError("Backup integrity check failed")
        os.replace(temporary, destination)
    finally:
        if temporary.exists():
            temporary.unlink()
    backups = local_database_backup_files(directory)
    for stale in backups[max(1, min(retain, 60)):]:
        stale.unlink(missing_ok=True)
    offsite = {"status": "not_configured", "detail": "Off-site backup is not configured."}
    try:
        offsite = upload_encrypted_offsite_backup(destination)
    except Exception as exc:
        logger.exception("Encrypted off-site backup upload failed")
        offsite = {"status": "upload_failed", "detail": "Local backup succeeded, but encrypted off-site upload failed: " + type(exc).__name__}
        record_event("ERROR", "offsite_backup_upload_failed",
                     f"id={destination.name};error_type={type(exc).__name__}")
        queue_backup_failure_alert(destination.name, type(exc).__name__, "upload")
    return {
        "backup_id": destination.name,
        "size_bytes": destination.stat().st_size,
        "integrity": "ok",
        "created_at": utc_now(),
        "retained": min(len(backups), max(1, min(retain, 60))),
        "offsite": offsite,
    }


def list_database_backups(limit: int = 20) -> dict:
    directory = backup_directory()
    directory.mkdir(parents=True, exist_ok=True)
    files = local_database_backup_files(directory)
    items = []
    for item in files[:max(1, min(limit, 50))]:
        try:
            metadata = item.stat(follow_symlinks=False)
        except OSError:
            continue
        items.append({
            "backup_id": item.name,
            "size_bytes": metadata.st_size,
            "modified_at": datetime.fromtimestamp(metadata.st_mtime, timezone.utc).isoformat(),
        })
    return {"backups": items, "count": len(files)}


def inspect_database_backup_snapshot(backup_id: str) -> dict:
    """Validate backup identity, storage boundary, SQLite integrity, and core schema."""
    if (not backup_id or Path(backup_id).name != backup_id
            or not backup_id.startswith("cricket_guru-") or not backup_id.endswith(".sqlite3")):
        raise ValueError("Invalid backup identifier")
    directory = backup_directory().resolve()
    source_path = directory / backup_id
    if source_path.is_symlink():
        raise ValueError("Symbolic-link backups are not eligible for restore")
    if not source_path.exists():
        raise FileNotFoundError("Backup not found")
    resolved = source_path.resolve(strict=True)
    if resolved.parent != directory or not resolved.is_file():
        raise ValueError("Backup file is outside the configured backup directory")
    integrity = _sqlite_integrity(resolved)
    with closing(sqlite3.connect(f"file:{resolved}?mode=ro", uri=True, timeout=15)) as probe:
        tables = {row[0] for row in probe.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()}
    required = {"matches", "settings"}
    missing = sorted(required - tables)
    return {
        "backup_id": backup_id,
        "integrity": integrity,
        "schema_valid": not missing,
        "missing_tables": missing,
        "table_count": len(tables),
    }


def restore_database_backup(backup_id: str) -> dict:
    """Restore only a verified backup; preserve a pre-restore safety snapshot first."""
    snapshot = inspect_database_backup_snapshot(backup_id)
    if snapshot["integrity"] != "ok":
        raise sqlite3.DatabaseError("Selected backup failed integrity check")
    if not snapshot["schema_valid"]:
        raise sqlite3.DatabaseError(
            "Selected backup is missing required core tables: "
            + ", ".join(snapshot["missing_tables"])
        )
    source_path = backup_directory().resolve() / backup_id
    safety = create_database_backup()
    safety_path = backup_directory() / safety["backup_id"]
    try:
        with closing(sqlite3.connect(source_path, timeout=30)) as source, closing(connect()) as target:
            source.backup(target)
        if _sqlite_integrity(DB_PATH) != "ok":
            raise sqlite3.DatabaseError("Restored database failed integrity check")
    except Exception as restore_error:
        # A failed restore must not leave the live database in an unknown state.
        try:
            if not safety_path.is_file() or _sqlite_integrity(safety_path) != "ok":
                raise sqlite3.DatabaseError("Pre-restore safety backup is unavailable or invalid")
            with closing(sqlite3.connect(safety_path, timeout=30)) as safety_source, closing(connect()) as recovery_target:
                safety_source.backup(recovery_target)
            if _sqlite_integrity(DB_PATH) != "ok":
                raise sqlite3.DatabaseError("Automatic recovery from pre-restore backup failed")
        except Exception as recovery_error:
            logger.critical(
                "Database restore failed and automatic recovery also failed; "
                "pre-restore backup id=%s; recovery error type=%s",
                safety["backup_id"], type(recovery_error).__name__,
            )
            raise sqlite3.DatabaseError(
                "Restore and automatic recovery failed; preserve the pre-restore backup for manual recovery"
            ) from restore_error
        raise sqlite3.DatabaseError(
            "Restore failed; the database was automatically returned to its pre-restore state"
        ) from restore_error
    return {"ok": True, "restored_backup_id": backup_id, "pre_restore_backup_id": safety["backup_id"]}


def maybe_create_daily_database_backup() -> dict | None:
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if get_setting("last_automatic_backup_day", "") == day:
        return None
    result = create_database_backup()
    set_setting("last_automatic_backup_day", day)
    record_event("INFO", "database_backup_created",
                 f"id={result['backup_id']};size_bytes={result['size_bytes']}")
    return result


def initialize_database() -> None:
    with connect() as db:
        enable_wal(db)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS matches (
          id TEXT PRIMARY KEY,
          title TEXT NOT NULL,
          sport TEXT NOT NULL DEFAULT '',
          status TEXT NOT NULL CHECK(status IN ('upcoming','live','finished')),
          scheduled_at TEXT,
          started_at TEXT,
          finished_at TEXT,
          stream_url TEXT NOT NULL DEFAULT '',
          status_verified INTEGER NOT NULL DEFAULT 0,
          verification_source TEXT NOT NULL DEFAULT '',
          verified_at TEXT,
          updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS match_details (
          match_id TEXT PRIMARY KEY,
          venue TEXT NOT NULL DEFAULT '',
          summary TEXT NOT NULL DEFAULT '',
          teams_json TEXT NOT NULL DEFAULT '[]',
          statistics_json TEXT NOT NULL DEFAULT '[]',
          updated_at TEXT NOT NULL,
          provider_source TEXT NOT NULL DEFAULT '',
          FOREIGN KEY(match_id) REFERENCES matches(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS settings (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        );
        INSERT OR IGNORE INTO settings(key,value) VALUES ('bot_enabled','1');
        INSERT OR IGNORE INTO settings(key,value) VALUES ('maintenance_mode','0');
        """)
        columns = {row["name"] for row in db.execute("PRAGMA table_info(matches)").fetchall()}
        if "started_at" not in columns:
            db.execute("ALTER TABLE matches ADD COLUMN started_at TEXT")
        if "team1_name" not in columns:
            db.execute("ALTER TABLE matches ADD COLUMN team1_name TEXT NOT NULL DEFAULT ''")
        if "team2_name" not in columns:
            db.execute("ALTER TABLE matches ADD COLUMN team2_name TEXT NOT NULL DEFAULT ''")
        if "verification_checked_at" not in columns:
            db.execute("ALTER TABLE matches ADD COLUMN verification_checked_at TEXT")
        if "verification_error" not in columns:
            db.execute("ALTER TABLE matches ADD COLUMN verification_error TEXT")
        db.executescript("""
        CREATE TABLE IF NOT EXISTS stream_sources (
          match_id TEXT NOT NULL,
          source_id TEXT NOT NULL,
          label TEXT NOT NULL,
          url TEXT NOT NULL,
          priority INTEGER NOT NULL DEFAULT 100,
          approved INTEGER NOT NULL DEFAULT 0,
          enabled INTEGER NOT NULL DEFAULT 1,
          health TEXT NOT NULL DEFAULT 'pending',
          consecutive_failures INTEGER NOT NULL DEFAULT 0,
          checked_at TEXT,
          last_error TEXT,
          updated_at TEXT NOT NULL,
          PRIMARY KEY(match_id,source_id),
          FOREIGN KEY(match_id) REFERENCES matches(id) ON DELETE CASCADE
        );
        """)
        detail_columns = {row["name"] for row in db.execute("PRAGMA table_info(match_details)").fetchall()}
        if "provider_source" not in detail_columns:
            db.execute("ALTER TABLE match_details ADD COLUMN provider_source TEXT NOT NULL DEFAULT ''")
        stream_columns = {row["name"] for row in db.execute("PRAGMA table_info(stream_sources)").fetchall()}
        if "quality_urls" not in stream_columns:
            db.execute("ALTER TABLE stream_sources ADD COLUMN quality_urls TEXT NOT NULL DEFAULT '{}'")
        if "source_type" not in stream_columns:
            db.execute("ALTER TABLE stream_sources ADD COLUMN source_type TEXT NOT NULL DEFAULT 'live'")
        db.executescript("""
        CREATE TABLE IF NOT EXISTS pre_match_readiness_alerts (
          match_id TEXT NOT NULL,
          scheduled_at TEXT NOT NULL,
          ready_sources INTEGER NOT NULL DEFAULT 0,
          missing_sources INTEGER NOT NULL DEFAULT 5,
          alert_queued INTEGER NOT NULL DEFAULT 0,
          attempts INTEGER NOT NULL DEFAULT 0,
          next_attempt_at TEXT NOT NULL,
          sent_at TEXT,
          last_error TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL,
          PRIMARY KEY(match_id,scheduled_at)
        );
        CREATE INDEX IF NOT EXISTS idx_matches_status_schedule
          ON matches(status,scheduled_at);
        CREATE INDEX IF NOT EXISTS idx_matches_status_updated
          ON matches(status,updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_stream_sources_match_priority
          ON stream_sources(match_id,priority,source_id);
        CREATE TABLE IF NOT EXISTS viewer_analytics (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          event_name TEXT NOT NULL CHECK(event_name IN ('app_open','match_open','player_open')),
          match_id TEXT,
          created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_viewer_analytics_created
          ON viewer_analytics(created_at);
        CREATE INDEX IF NOT EXISTS idx_viewer_analytics_match
          ON viewer_analytics(match_id,created_at);
        CREATE TABLE IF NOT EXISTS viewer_sessions (
          session_hash TEXT PRIMARY KEY,
          match_id TEXT,
          last_seen_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_viewer_sessions_last_seen
          ON viewer_sessions(last_seen_at);
        CREATE INDEX IF NOT EXISTS idx_viewer_sessions_match_seen
          ON viewer_sessions(match_id,last_seen_at);
        CREATE TABLE IF NOT EXISTS app_health_events (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          event_type TEXT NOT NULL CHECK(event_type IN ('app_start','flutter_fatal','platform_fatal')),
          error_code TEXT NOT NULL DEFAULT '',
          app_version TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_app_health_events_created
          ON app_health_events(created_at);
        CREATE INDEX IF NOT EXISTS idx_app_health_events_type
          ON app_health_events(event_type,created_at);
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          level TEXT NOT NULL,
          event TEXT NOT NULL,
          details TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_events_created
          ON events(created_at DESC);
        CREATE TABLE IF NOT EXISTS database_backup_alerts (
          alert_id TEXT PRIMARY KEY,
          backup_id TEXT NOT NULL DEFAULT '',
          stage TEXT NOT NULL,
          error_type TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'open'
            CHECK(status IN ('open','acknowledged','resolved')),
          created_at TEXT NOT NULL,
          acknowledged_at TEXT,
          resolved_at TEXT,
          updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_database_backup_alerts_status
          ON database_backup_alerts(status,updated_at DESC);
        CREATE TABLE IF NOT EXISTS database_backup_alert_history (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          alert_id TEXT NOT NULL,
          action TEXT NOT NULL CHECK(action IN ('created','acknowledged','resolved')),
          actor TEXT NOT NULL DEFAULT 'admin_api',
          created_at TEXT NOT NULL,
          FOREIGN KEY(alert_id) REFERENCES database_backup_alerts(alert_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_database_backup_alert_history
          ON database_backup_alert_history(alert_id,id DESC);

        """)
        # Replace the legacy due-queue index once with a partial index that
        # matches pending rows and preserves earliest-kickoff ordering.
        pending_index = db.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name='idx_pre_match_alerts_pending'"
        ).fetchone()
        if pending_index and "WHERE alert_queued=1 AND sent_at IS NULL" not in (pending_index["sql"] or ""):
            db.execute("DROP INDEX idx_pre_match_alerts_pending")
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_pre_match_alerts_pending
            ON pre_match_readiness_alerts(scheduled_at,next_attempt_at)
            WHERE alert_queued=1 AND sent_at IS NULL
        """)

    ensure_branding_schema(DB_PATH)

    # Retention cleanup queries channel_source_events, so initialize the channel
    # tables against the same database before the worker supervisor starts.
    ensure_channel_schema(DB_PATH)


def purge_expired_viewer_telemetry(now: datetime | None = None, retention_days: int = 90) -> dict:
    """Bound long-term public telemetry storage without affecting match operations."""
    current = now or datetime.now(timezone.utc)
    retention_days = max(30, min(int(retention_days), 365))
    cutoff = (current - timedelta(days=retention_days)).isoformat()
    with connect() as db:
        analytics = db.execute(
            "DELETE FROM viewer_analytics WHERE id IN "
            "(SELECT id FROM viewer_analytics WHERE created_at < ? ORDER BY created_at,id LIMIT 10000)",
            (cutoff,),
        ).rowcount
        health = db.execute(
            "DELETE FROM app_health_events WHERE id IN "
            "(SELECT id FROM app_health_events WHERE created_at < ? ORDER BY id LIMIT 10000)",
            (cutoff,),
        ).rowcount
    return {"viewer_analytics_deleted": max(0, analytics), "app_health_events_deleted": max(0, health),
            "retention_days": retention_days}


def record_event(level: str, event: str, details: str = "") -> None:
    with connect() as db:
        db.execute(
            "INSERT INTO events(level,event,details,created_at) VALUES(?,?,?,?)",
            (level, event, details[:2000], utc_now()),
        )


def get_setting(key: str, default: str = "") -> str:
    with connect() as db:
        row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    with connect() as db:
        db.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )


def require_admin(authorization: str | None = Header(default=None)) -> None:
    require_owner_access(authorization)


class SafeInputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @model_validator(mode="before")
    @classmethod
    def reject_control_characters(cls, values):
        if isinstance(values, dict):
            for value in values.values():
                if isinstance(value, str) and any(
                    (ord(char) < 32 and char not in "\n\t") or ord(char) == 127
                    for char in value
                ):
                    raise ValueError("Control characters are not allowed")
        return values


class MatchInput(SafeInputModel):
    id: str = Field(min_length=1, max_length=180)
    title: str = Field(min_length=1, max_length=240)
    team1_name: str = Field(default="", max_length=120)
    team2_name: str = Field(default="", max_length=120)
    sport: str = Field(default="", max_length=80)
    status: Literal["upcoming", "live", "finished"]
    scheduled_at: str | None = Field(default=None, max_length=64)
    started_at: str | None = Field(default=None, max_length=64)
    finished_at: str | None = Field(default=None, max_length=64)
    stream_url: str = Field(default="", max_length=2048)

    @model_validator(mode="after")
    def require_timezone_aware_match_times(self):
        for field_name in ("scheduled_at", "started_at", "finished_at"):
            value = getattr(self, field_name)
            if value is None:
                continue
            try:
                parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError(f"{field_name}_invalid") from exc
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError(f"{field_name}_timezone_required")
        return self


class AnnouncementInput(SafeInputModel):
    text: str = Field(min_length=1, max_length=240)
    enabled: bool = True
    link_url: str = Field(default="", max_length=2048)


class AppHealthEventInput(SafeInputModel):
    event_type: Literal["app_start", "flutter_fatal", "platform_fatal"]
    error_code: str = Field(default="", max_length=80, pattern=r"^[a-zA-Z0-9_.-]*$")
    app_version: str = Field(default="", max_length=40, pattern=r"^[a-zA-Z0-9+._-]*$")


class ViewerAnalyticsEventInput(SafeInputModel):
    event_name: Literal["app_open", "match_open", "player_open"]
    match_id: str | None = Field(default=None, min_length=1, max_length=180)


class ViewerSessionInput(SafeInputModel):
    session_id: str = Field(min_length=32, max_length=64, pattern=r"^[a-f0-9]{32,64}$")
    match_id: str | None = Field(default=None, min_length=1, max_length=180)


class AppConfigInput(SafeInputModel):
    app_name: str = Field(default="Cricket Guru", min_length=1, max_length=40)
    home_message: str = Field(default="", max_length=160)
    maintenance_enabled: bool = False
    maintenance_message: str = Field(default="", max_length=160)
    contact_email: str = Field(default="", max_length=254)
    telegram_url: str = Field(default="", max_length=2048)
    update_url: str = Field(default="", max_length=2048)


class CopyrightInput(SafeInputModel):
    text: str = Field(default="", max_length=20000)


class MatchStatusAutomationInput(SafeInputModel):
    enabled: bool = False


class LiveScoreProviderConfigInput(SafeInputModel):
    endpoint_url: str = Field(min_length=1, max_length=2048)
    access_token: str = Field(default="", max_length=512)
    enabled: bool = False

class LiveScoreProviderTestInput(SafeInputModel):
    endpoint_url: str = Field(min_length=1, max_length=2048)
    access_token: str = Field(default="", max_length=512)


class TeamScoreInput(SafeInputModel):
    team_name: str = Field(min_length=1, max_length=100)
    score: str = Field(default="", max_length=40)
    overs: str = Field(default="", max_length=20)
    wickets: int | None = Field(default=None, ge=0, le=10)


class MatchStatisticInput(SafeInputModel):
    label: str = Field(min_length=1, max_length=60)
    value: str = Field(min_length=1, max_length=100)


class MatchDataInput(SafeInputModel):
    venue: str = Field(default="", max_length=160)
    summary: str = Field(default="", max_length=300)
    teams: list[TeamScoreInput] = Field(default_factory=list, max_length=2)
    statistics: list[MatchStatisticInput] = Field(default_factory=list, max_length=12)


class VerificationInput(SafeInputModel):
    verified: bool
    source: str = Field(min_length=2, max_length=160)
    note: str = Field(default="", max_length=1000)


class BotControlInput(SafeInputModel):
    action: Literal["start", "stop", "maintenance_on", "maintenance_off"]


async def verify_pending_matches() -> None:
    """Ask the configured trusted provider about finished matches; fail closed."""
    now = datetime.now(timezone.utc)
    retry_before = (now.timestamp() - VERIFIER_CHECK_INTERVAL_SECONDS)
    with connect() as db:
        rows = db.execute(
            """
            SELECT id,title,sport,finished_at FROM matches
            WHERE status='finished'
              AND (status_verified=0 OR verified_at IS NULL OR verified_at <= ?)
              AND (verification_checked_at IS NULL OR verification_checked_at <= ?)
            ORDER BY finished_at ASC LIMIT 20
            """,
            (datetime.fromtimestamp(now.timestamp() - VERIFY_MAX_AGE_SECONDS, timezone.utc).isoformat(),
             datetime.fromtimestamp(retry_before, timezone.utc).isoformat()),
        ).fetchall()

    for row in rows:
        result = await verify_with_provider(
            row["id"], row["title"], row["sport"], row["finished_at"]
        )
        checked_at = utc_now()
        if result.get("verified") is True:
            with connect() as db:
                db.execute(
                    """
                    UPDATE matches
                    SET status_verified=1,verification_source=?,verified_at=?,
                        verification_checked_at=?,verification_error=NULL,updated_at=?
                    WHERE id=? AND status='finished'
                    """,
                    (result["source"], checked_at, checked_at, checked_at, row["id"]),
                )
            record_event("INFO", "provider_verified_finished_match",
                         f'{row["id"]};source={result["source"]}')
        else:
            reason = str(result.get("reason", "verification_not_confirmed"))[:500]
            with connect() as db:
                db.execute(
                    "UPDATE matches SET verification_checked_at=?,verification_error=?,updated_at=? WHERE id=?",
                    (checked_at, reason, checked_at, row["id"]),
                )
            if reason != "verifier_not_configured":
                record_event("WARNING", "match_verification_not_confirmed",
                             f'{row["id"]};reason={reason}')


def monitor_pre_match_readiness(now: datetime | None = None) -> dict:
    """Snapshot exact-match source readiness shortly before scheduled kickoff."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    window_end = now + timedelta(minutes=2)
    window_start = now - timedelta(seconds=60)
    with connect() as db:
        matches = db.execute(
            "SELECT id,title,scheduled_at FROM matches WHERE status='upcoming' AND scheduled_at IS NOT NULL"
        ).fetchall()
        examined = queued = 0
        for match in matches:
            try:
                kickoff = datetime.fromisoformat(str(match["scheduled_at"]).replace("Z", "+00:00"))
                if kickoff.tzinfo is None:
                    kickoff = kickoff.replace(tzinfo=timezone.utc)
                kickoff = kickoff.astimezone(timezone.utc)
            except (TypeError, ValueError):
                continue
            if kickoff < window_start or kickoff > window_end:
                continue
            examined += 1
            stamp = now.isoformat()
            fresh_after = (now - timedelta(seconds=180)).isoformat()
            ready = db.execute("""
                SELECT COUNT(*) AS n FROM stream_sources
                WHERE match_id=? AND approved=1 AND enabled=1 AND health='healthy'
                  AND checked_at IS NOT NULL AND checked_at>=?
            """, (match["id"], fresh_after)).fetchone()["n"]
            missing = max(0, 5 - int(ready or 0))
            db.execute("""
                INSERT INTO pre_match_readiness_alerts
                  (match_id,scheduled_at,ready_sources,missing_sources,alert_queued,
                   attempts,next_attempt_at,created_at)
                VALUES(?,?,?,?,0,0,?,?)
                ON CONFLICT(match_id,scheduled_at) DO UPDATE SET
                  ready_sources=excluded.ready_sources,missing_sources=excluded.missing_sources
            """, (match["id"], kickoff.isoformat(), int(ready or 0), missing, stamp, stamp))
            if missing:
                cursor = db.execute("""
                    UPDATE pre_match_readiness_alerts SET alert_queued=1
                    WHERE match_id=? AND scheduled_at=? AND alert_queued=0
                """, (match["id"], kickoff.isoformat()))
                if cursor.rowcount:
                    queued += 1
                    db.execute(
                        "INSERT INTO events(level,event,details,created_at) VALUES(?,?,?,?)",
                        ("WARNING", "pre_match_source_readiness_below_target",
                         f"match_id={match['id']};ready={int(ready or 0)}/5;missing={missing}", stamp),
                    )
        return {"matches_examined": examined, "alerts_queued": queued}


def dispatch_pre_match_readiness_alerts(limit: int = 5) -> dict:
    """Deliver readiness warnings with bounded retries; never include stream URLs."""
    status = telegram_status()
    if not status.get("configured") or not status.get("enabled"):
        return {"sent": 0, "failed": 0, "waiting": 0, "delivery": "not_configured_or_disabled"}
    stamp = utc_now()
    with connect() as db:
        rows = db.execute("""
            SELECT match_id,scheduled_at,ready_sources,missing_sources,attempts
            FROM pre_match_readiness_alerts
            WHERE alert_queued=1 AND sent_at IS NULL AND next_attempt_at<=?
            ORDER BY scheduled_at LIMIT ?
        """, (stamp, min(max(limit, 1), 20))).fetchall()
    sent = failed = 0
    for row in rows:
        message = (
            "Cricket Guru — Pre-match source readiness warning\\n"
            f"Match ID: {row['match_id']}\\n"
            f"Kickoff (UTC): {row['scheduled_at']}\\n"
            f"Ready approved sources: {row['ready_sources']}/5\\n"
            f"Missing: {row['missing_sources']}\\n"
            "Pending/unapproved candidates are excluded. Owner review and approval are required."
        )
        result = send_telegram_message(message)
        if result.get("sent"):
            with connect() as db:
                db.execute("""
                    UPDATE pre_match_readiness_alerts SET sent_at=?,last_error=''
                    WHERE match_id=? AND scheduled_at=? AND sent_at IS NULL
                """, (utc_now(), row["match_id"], row["scheduled_at"]))
            sent += 1
        else:
            attempts = int(row["attempts"] or 0) + 1
            delay = min(3600, 60 * (2 ** min(attempts - 1, 6)))
            next_at = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()
            with connect() as db:
                db.execute("""
                    UPDATE pre_match_readiness_alerts
                    SET attempts=?,next_attempt_at=?,last_error=?
                    WHERE match_id=? AND scheduled_at=? AND sent_at IS NULL
                """, (attempts, next_at, str(result.get("reason", "telegram_send_failed"))[:120],
                      row["match_id"], row["scheduled_at"]))
            failed += 1
    return {"sent": sent, "failed": failed, "waiting": max(0, len(rows) - sent)}


async def automation_cycle() -> None:
    """Apply the 12-hour live-sports data retention policy."""
    from .streams import purge_expired_operational_data

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=12)
    deleted_matches: list[str] = []
    awaiting_timestamp = 0

    # Delete only records explicitly marked finished and carrying a valid
    # finish timestamp. Live/upcoming matches and undated records are retained.
    with connect() as db:
        rows = db.execute(
            "SELECT id,finished_at FROM matches WHERE status='finished'"
        ).fetchall()
        for row in rows:
            try:
                finished_at = datetime.fromisoformat(row["finished_at"]) if row["finished_at"] else None
                if finished_at is not None and finished_at.tzinfo is None:
                    finished_at = finished_at.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                finished_at = None
            if finished_at is None:
                awaiting_timestamp += 1
                continue
            if finished_at <= cutoff:
                deleted_matches.append(str(row["id"]))

        if deleted_matches:
            # Child rows are explicitly removed because SQLite foreign-key
            # enforcement is not enabled on every existing connection.
            from .streams import ensure_feedback_schema
            ensure_feedback_schema(db)
            for match_id in deleted_matches:
                db.execute("DELETE FROM stream_sources WHERE match_id=?", (match_id,))
                for table in (
                    "playback_feedback", "playback_runtime_events",
                    "stream_simulation_runs", "stream_health_events",
                    "stream_priority_proposals", "telegram_recovery_outbox",
                ):
                    db.execute(f"DELETE FROM {table} WHERE match_id=?", (match_id,))
                db.execute(
                    "DELETE FROM telegram_notification_outbox WHERE alert_id IN "
                    "(SELECT alert_id FROM stream_reliability_alerts WHERE match_id=?)",
                    (match_id,),
                )
                db.execute("DELETE FROM stream_reliability_alerts WHERE match_id=?", (match_id,))
                db.execute("DELETE FROM matches WHERE id=?", (match_id,))
            db.execute(
                "INSERT INTO events(level,event,details,created_at) VALUES(?,?,?,?)",
                ("INFO", "finished_matches_expired_12h", str(len(deleted_matches)), utc_now()),
            )

        # Server event history is operational telemetry, not permanent data.
        db.execute("DELETE FROM events WHERE created_at < ?", (cutoff.isoformat(),))
        db.commit()

    # Discovery candidates are temporary operational data (12-hour retention).
    try:
        from .discovery import ensure_schema as ensure_discovery_schema, db_connect as discovery_db_connect
        ensure_discovery_schema()
        with discovery_db_connect() as discovery_db:
            discovery_db.execute(
                "DELETE FROM discovered_stream_sources WHERE submitted_at < ?",
                (cutoff.isoformat(),),
            )
    except sqlite3.Error:
        logger.exception("Discovery candidate retention cleanup failed")
        raise

    telemetry_day = now.strftime("%Y-%m-%d")
    if get_setting("last_viewer_telemetry_retention_day", "") != telemetry_day:
        telemetry_cleanup = purge_expired_viewer_telemetry(now)
        set_setting("last_viewer_telemetry_retention_day", telemetry_day)
        if telemetry_cleanup["viewer_analytics_deleted"] or telemetry_cleanup["app_health_events_deleted"]:
            record_event("INFO", "viewer_telemetry_retention_cleanup",
                         f"analytics={telemetry_cleanup['viewer_analytics_deleted']};health={telemetry_cleanup['app_health_events_deleted']}")

    cleanup = purge_expired_operational_data(now)
    if deleted_matches or any(cleanup["deleted"].values()):
        record_event(
            "INFO", "12_hour_retention_cleanup",
            f"matches={len(deleted_matches)};tables={sum(cleanup['deleted'].values())}",
        )
    if awaiting_timestamp:
        record_event(
            "WARNING", "finished_match_missing_finish_timestamp",
            str(awaiting_timestamp),
        )

def _telegram_owner_authorization() -> str | None:
    """Use the server-held Owner credential for internal reuse of Owner-protected services."""
    token = (os.getenv("CRICKET_GURU_OWNER_TOKEN") or os.getenv("CRICKET_GURU_ADMIN_TOKEN") or "").strip()
    return f"Bearer {token}" if token else None


def _telegram_match_tokens(value: str) -> set[str]:
    """Normalize English/Bengali match titles without guessing team identity."""
    aliases = {
        "বাংলাদেশ": "bangladesh", "বাংলাদেশের": "bangladesh", "বাংলাদেশী": "bangladesh",
        "ban": "bangladesh", "bd": "bangladesh",
        "ভারত": "india", "ভারতের": "india", "ইন্ডিয়া": "india", "ইন্ডিয়া": "india",
        "ইন্ডিয়ার": "india", "ইন্ডিয়ার": "india", "bharat": "india", "ind": "india",
        "vs": "", "v": "", "versus": "", "বনাম": "", "against": "", "আর": "",
    }
    text = re.sub(r"https?://\S+", " ", str(value).casefold())
    # Bengali vowel signs are Unicode combining marks, which Python's \w
    # does not retain. Keep letters, numbers and marks as one token.
    text = "".join(
        char if char.isalnum() or unicodedata.category(char).startswith("M") else " "
        for char in text
    )
    result = set()
    for token in text.split():
        token = aliases.get(token, token)
        if token:
            result.add(token)
    return result


def _telegram_match_link_schema() -> None:
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS telegram_match_link_sessions (
              user_id TEXT PRIMARY KEY,
              match_id TEXT,
              candidate_ids_json TEXT NOT NULL DEFAULT '[]',
              urls_json TEXT NOT NULL DEFAULT '[]',
              updated_at REAL NOT NULL
            )
        """)
        db.execute(
            "DELETE FROM telegram_match_link_sessions WHERE updated_at<?",
            (time.time() - 900,),
        )


def _telegram_provider_source(url: str, match_id: str, index: int, source_type: str) -> dict:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    provider = host or "Unknown Provider"
    source_id = "tg_" + hashlib.sha256(url.encode("utf-8")).hexdigest()[:20]
    return {
        "match_id": match_id,
        "source_id": source_id,
        "label": provider[:150],
        "url": url,
        "priority": 100 + index,
        "source_type": source_type,
    }


def _telegram_match_candidates(title: str) -> list[dict]:
    # Require an explicit matchup separator so a two-word team name (e.g.
    # "South Africa") can never accidentally select a match on its own.
    if not re.search(r"\b(?:vs|v|versus|against)\b|বনাম|[-–—]", title, flags=re.IGNORECASE):
        return []
    query_tokens = _telegram_match_tokens(title)
    if len(query_tokens) < 2:
        return []
    with connect() as db:
        rows = db.execute(
            "SELECT id,title,sport,status,scheduled_at FROM matches "
            "WHERE status IN ('upcoming','live') ORDER BY scheduled_at LIMIT 500"
        ).fetchall()
    candidates = []
    for row in rows:
        title_tokens = _telegram_match_tokens(row["title"])
        if query_tokens.issubset(title_tokens):
            candidates.append(dict(row))
    return candidates


def _telegram_start_match_link_capture(user_id: str, match: dict) -> str:
    _telegram_match_link_schema()
    invalidate_admin_confirmations(user_id, "match_sources_batch")
    with connect() as db:
        db.execute("""
            INSERT INTO telegram_match_link_sessions
              (user_id,match_id,candidate_ids_json,urls_json,updated_at)
            VALUES(?,?, '[]', '[]', ?)
            ON CONFLICT(user_id) DO UPDATE SET
              match_id=excluded.match_id,candidate_ids_json='[]',
              urls_json='[]',updated_at=excluded.updated_at
        """, (user_id, match["id"], time.time()))
    return (
        f"ম্যাচ নির্বাচন হয়েছে: {match['title']} [{match['id']}].\n"
        "এখন এই ম্যাচের এক বা একাধিক HTTP(S) লাইভ লিংক পাঠাও। "
        "প্রতিটি লিংক একই ম্যাচে জমা হবে; সবশেষে পাওয়া Confirmation Code-টাই ব্যবহার করবে।"
    )


def _telegram_capture_match_links(user_id: str, raw_text: str) -> str:
    _telegram_match_link_schema()
    urls = [
        item.rstrip(".,;!?)]}>'\"")
        for item in re.findall(r"https?://[^\s<>]+", raw_text, flags=re.IGNORECASE)
    ]
    if not urls:
        return ""
    try:
        from .streams import validate_public_url
        valid = []
        rejected = 0
        for url in urls[:8]:
            try:
                validate_public_url(url)
                if url not in valid:
                    valid.append(url)
            except Exception:
                rejected += 1
    except Exception:
        return "লিংক নিরাপত্তা যাচাই এখন সম্ভব হয়নি; কোনো লিংক যোগ করা হয়নি।"
    if not valid:
        return "কোনো নিরাপদ HTTP(S) লিংক পাওয়া যায়নি; কোনো পরিবর্তন হয়নি।"
    with connect() as db:
        session = db.execute(
            "SELECT match_id,urls_json FROM telegram_match_link_sessions WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if not session or not session["match_id"]:
            return "আগে শুধু ম্যাচের নাম পাঠাও, তারপর সেই ম্যাচের লিংক পাঠাও।"
        match = db.execute(
            "SELECT id,title,status FROM matches WHERE id=? AND status IN ('upcoming','live')",
            (session["match_id"],),
        ).fetchone()
        if not match:
            db.execute("DELETE FROM telegram_match_link_sessions WHERE user_id=?", (user_id,))
            return "নির্বাচিত ম্যাচটি আর Upcoming/Live নেই। /matches দেখে আবার ম্যাচ নির্বাচন করো।"
        try:
            collected = json.loads(session["urls_json"] or "[]")
        except (TypeError, ValueError):
            collected = []
        collected = [item for item in collected if isinstance(item, str)]
        added = [url for url in valid if url not in collected]
        if not added:
            return f"এই লিংকগুলো আগে থেকেই জমা আছে। মোট {len(collected)}টি লিংক আছে।"
        if len(collected) + len(added) > 8 or sum(len(x) for x in collected + added) > 3500:
            return "একটি ম্যাচে এক ব্যাচে সর্বোচ্চ ৮টি লিংক/মোট ৩৫০০ URL অক্ষর রাখা যাবে। অতিরিক্ত লিংক আলাদা ব্যাচে পাঠাও।"
        collected.extend(added)
        db.execute(
            "UPDATE telegram_match_link_sessions SET urls_json=?,updated_at=? WHERE user_id=?",
            (json.dumps(collected, ensure_ascii=False), time.time(), user_id),
        )
    source_type = "live"
    sources = [
        _telegram_provider_source(url, match["id"], index, source_type)
        for index, url in enumerate(collected)
    ]
    payload = json.dumps({"match_id": match["id"], "sources": sources}, ensure_ascii=False, separators=(",", ":"))
    if len(payload) > 5800:
        return "লিংক ব্যাচটি Confirmation-এর জন্য বেশি বড়। ছোট URL বা কম লিংক দিয়ে আবার পাঠাও।"
    invalidate_admin_confirmations(user_id, "match_sources_batch")
    code = create_admin_confirmation(user_id, "match_sources_batch", payload)
    record_admin_audit(
        user_id, "match_sources_batch", "requested",
        f"match_id={match['id']};source_count={len(sources)};new_links={len(added)}",
    )
    host_list = ", ".join(dict.fromkeys(urlparse(x).hostname or "Unknown Provider" for x in collected))
    return (
        f"লিংক জমা হয়েছে: {len(added)}টি নতুন, মোট {len(collected)}টি।\n"
        f"ম্যাচ: {match['title']} [{match['id']}]\n"
        f"Provider/domain: {host_list[:500]}\n"
        f"{rejected}টি অনিরাপদ/অবৈধ লিংক বাদ গেছে।\n"
        f"আরও লিংক পাঠাতে পারো। সব লিংক পাঠানো শেষ হলে সর্বশেষ কোড দিয়ে /confirm {code} পাঠাও। "
        "নতুন লিংক পাঠালে আগের কোড বাতিল হয়ে নতুন কোড হবে।"
    )


def _match_controller_status() -> str:
    from .match_controller import _read_only_status
    return _read_only_status()


async def handle_telegram_admin_command(raw_text: str, telegram_user_id: str = "") -> str:
    """Allowlisted operational commands; every state-changing action requires confirmation."""
    parts = raw_text.strip().split()
    command = parts[0].split("@", 1)[0].lower() if parts else ""
    if command and not command.startswith("/"):
        if re.search(r"https?://", raw_text, flags=re.IGNORECASE):
            return _telegram_capture_match_links(telegram_user_id, raw_text)
        if raw_text.strip().lower() in {"cancel", "বাতিল", "বন্ধ"}:
            _telegram_match_link_schema()
            with connect() as db:
                db.execute("DELETE FROM telegram_match_link_sessions WHERE user_id=?", (telegram_user_id,))
            invalidate_admin_confirmations(telegram_user_id, "match_sources_batch")
            return "চলমান ম্যাচ-লিংক সেশন বাতিল করা হয়েছে।"
        # A new title replaces any unfinished previous match selection/batch.
        _telegram_match_link_schema()
        with connect() as db:
            db.execute("DELETE FROM telegram_match_link_sessions WHERE user_id=?", (telegram_user_id,))
        invalidate_admin_confirmations(telegram_user_id, "match_sources_batch")
        candidates = _telegram_match_candidates(raw_text.strip())
        if len(candidates) == 1:
            return _telegram_start_match_link_capture(telegram_user_id, candidates[0])
        if len(candidates) > 1:
            _telegram_match_link_schema()
            ids = [item["id"] for item in candidates[:12]]
            with connect() as db:
                db.execute("""
                    INSERT INTO telegram_match_link_sessions
                      (user_id,match_id,candidate_ids_json,urls_json,updated_at)
                    VALUES(?,NULL,?,'[]',?)
                    ON CONFLICT(user_id) DO UPDATE SET
                      match_id=NULL,candidate_ids_json=excluded.candidate_ids_json,
                      urls_json='[]',updated_at=excluded.updated_at
                """, (telegram_user_id, json.dumps(ids), time.time()))
            choices = "\n".join(
                f"- {item['title']} [{item['id']}] — {item['status']}"
                for item in candidates[:12]
            )
            return "একাধিক ম্যাচ পাওয়া গেছে; ভুল ম্যাচে লিংক যাবে না। সঠিকটি বেছে /match_use MATCH_ID পাঠাও:\n" + choices
        return "এই নামে কোনো একক Upcoming/Live ম্যাচ মেলেনি। /matches দেখে ম্যাচের নাম ঠিক করে পাঠাও।"
    if command == "/start" and len(parts) == 1:
        return "Cricket Guru Bot চালু আছে। /help পাঠাও।"
    if command in {"/start", "/help"}:
        return (
            "Cricket Guru Admin Bot\n"
            "/status — Automation worker status\n"
            "/matches — Live and upcoming match summary\n"
            "Send match title, then one or more stream URLs — auto-detect provider and collect sources\n"
            "/match_use MATCH_ID — Select one exact match when titles are ambiguous\n"
            "/match_delete MATCH_ID — Request deletion of a wrong match and its match data\n"
            "/match_auto_live MATCH_ID|on/off — Enable or disable scheduled Auto Live\n"
            "/alerts — Open source reliability alerts\n"
            "/channels — Country channel health summary\n"
            "/channel CHANNEL_ID — View one channel's status\n"
            "/channel_enable ID or /channel_disable ID — Request channel control\n"
            "/channel_check — Run country channel health checks\n"
            "/check — Run live source and reliability checks now\n"
            "/bot_start or /bot_stop — Request automation control\n"
            "/maintenance_on or /maintenance_off — Request maintenance change\n"
            "/ack ALERT_ID — Request alert acknowledgement\n"
            "/confirm CODE — Confirm a pending admin action\n"
            "/daily_report [YYYY-MM-DD] — Request a daily report\n"
            "/daily_report_status — Check report delivery status\n"
            "/match_ai_analysis MATCH_ID — AI analysis for one exact match\n"
            "/ai_action INSTRUCTION — Ask AI to prepare an Owner-approved operation\n"
            "/ai_action_approve ACTION_ID|CODE — Approve an AI-proposed operation\n"
            "/ai_action_cancel ACTION_ID — Cancel an AI-proposed operation\n"
            "/match_priority_propose MATCH_ID|SOURCE_ID|PRIORITY — Request priority change\n"
            "/match_priority_approve ACTION_ID|CODE — Approve pending priority change\n"
            "/match_priority_cancel ACTION_ID — Cancel pending priority change\n"
            "/approvals — List pending Owner approval requests\n"
            "/backup_status MATCH_ID — Exact-match healthy primary/backup pool status\n"
            "/backup_check MATCH_ID — Recheck live sources now, then show backup status\n"
            "/discovery_status — Discovery providers and review-queue status\n"
            "/discovery_pending [LIMIT] — List pending discovered stream candidates\n"
            "/discovery_accept ID [NOTE] — Request approval of a discovery candidate\n"
            "/discovery_reject ID [NOTE] — Reject a discovery candidate\n"
            "/discovery_register ID — Register an accepted candidate as unapproved source\n"
            "/discovery_activate ID — Activate an accepted, exact-match, freshly probed source after confirmation\n"
            "/server_health — Database, stream, alert and worker diagnostics\n"
            "/audit — Recent Telegram admin actions"
        )
    if command == "/daily_report_status":
        from .streams import daily_telegram_report_status
        status = daily_telegram_report_status(5)
        lines = [
            "Cricket Guru Daily Report Delivery",
            f"Telegram: {'READY' if status['telegram_configured'] and status['telegram_enabled'] else 'NOT READY'}",
            f"Reports sent: {status['sent_reports']} | Pending: {status['pending_reports']}",
            f"Needs attention: {status['reports_needing_attention']}",
            f"Delivery health: {status['delivery_health']}",
        ]
        for item in status["reports"][:5]:
            lines.append(f"{item['report_date']} — {item['status']} — attempts {item['attempts']}")
        return "\n".join(lines)[:3900]
    if command == "/daily_report":
        if len(parts) > 2:
            return "Usage: /daily_report [YYYY-MM-DD]"
        report_date = parts[1] if len(parts) == 2 else None
        from .streams import request_daily_telegram_recovery_report
        try:
            result = request_daily_telegram_recovery_report(report_date, resend=False)
        except HTTPException as exc:
            return str(exc.detail)
        if not result.get("queued"):
            return f"Daily report {result.get('report_date')} is already queued or sent. Use the authenticated Admin API with resend=true to explicitly resend."
        delivery = result.get("delivery", {})
        return (f"Daily report {result['report_date']} queued. "
                f"Sent now: {delivery.get('telegram_daily_reports_sent', 0)}; "
                f"delivery failures: {delivery.get('telegram_daily_report_failures', 0)}. "
                "Use /daily_report_status to check delivery.")
    if command == "/status":
        last = WORKER_STATE["last_cycle_at"] or "Not yet completed"
        return (
            "Cricket Guru Server Status\n"
            f"Worker process: {'RUNNING' if WORKER_STATE['running'] else 'STOPPED'}\n"
            f"Automation: {'ENABLED' if get_setting('bot_enabled', '1') == '1' else 'STOPPED'}\n"
            f"Maintenance: {'ON' if get_setting('maintenance_mode', '0') == '1' else 'OFF'}\n"
            f"Completed cycles: {WORKER_STATE['cycle_count']}\n"
            f"Last cycle: {last}\n"
            f"Telegram alerts: {'CONFIGURED' if telegram_status()['configured'] and telegram_status()['enabled'] else 'NOT READY'}"
            + "\n\n" + _match_controller_status()
        )
    if command == "/server_health":
        try:
            with connect() as db:
                db.execute("SELECT 1").fetchone()
                match_counts = {
                    row["status"]: row["n"] for row in db.execute(
                        "SELECT status,COUNT(*) AS n FROM matches GROUP BY status"
                    ).fetchall()
                }
                stream_counts = db.execute(
                    "SELECT COUNT(*) AS total,"
                    "SUM(CASE WHEN approved=1 AND enabled=1 AND health='healthy' THEN 1 ELSE 0 END) AS eligible,"
                    "SUM(CASE WHEN health='unhealthy' THEN 1 ELSE 0 END) AS unhealthy "
                    "FROM stream_sources"
                ).fetchone()
            from .streams import db_connect as stream_db_connect, ensure_feedback_schema
            with stream_db_connect() as stream_db:
                ensure_feedback_schema(stream_db)
                alert_count = stream_db.execute(
                    "SELECT COUNT(*) AS n FROM stream_reliability_alerts WHERE status='open'"
                ).fetchone()["n"]
            from .approvals import _db as approvals_db
            with approvals_db() as approval_db:
                pending_actions = approval_db.execute(
                    "SELECT COUNT(*) AS n FROM ai_action_approvals WHERE status='pending' AND expires_at>?",
                    (time.time(),),
                ).fetchone()["n"]
            db_state = "OK"
        except sqlite3.Error:
            return "Server Health: DEGRADED\nDatabase query failed; inspect server logs."
        channel_state = "Unavailable"
        try:
            from .channels import db_connect as channel_db_connect, ensure_schema as ensure_channel_schema
            ensure_channel_schema()
            with channel_db_connect() as db:
                channel_count = db.execute(
                    "SELECT COUNT(*) AS n FROM channels WHERE enabled=1"
                ).fetchone()["n"]
            channel_state = f"{channel_count} enabled"
        except sqlite3.Error:
            channel_state = "Database error"
        worker_state = "RUNNING" if WORKER_STATE["running"] else "STOPPED"
        last_error = WORKER_STATE["last_error"]
        return (
            "Cricket Guru Server Health\n"
            f"Database: {db_state}\n"
            f"Worker: {worker_state} | cycles: {WORKER_STATE['cycle_count']}\n"
            f"Last cycle: {WORKER_STATE['last_cycle_at'] or 'Never'}\n"
            f"Last worker error: {(str(last_error)[:180] if last_error else 'None reported')}\n"
            f"Matches: live {match_counts.get('live', 0)}, upcoming {match_counts.get('upcoming', 0)}, finished {match_counts.get('finished', 0)}\n"
            f"Match streams: {stream_counts['total'] or 0} total, {stream_counts['eligible'] or 0} eligible, {stream_counts['unhealthy'] or 0} unhealthy\n"
            f"Open reliability alerts: {alert_count} | Pending Owner approvals: {pending_actions}\n"
            f"Channels: {channel_state}\n"
            f"Telegram: {'READY' if telegram_status()['configured'] and telegram_status()['enabled'] else 'NOT READY'}"
        )[:3800]
    if command == "/match_use":
        if len(parts) != 2:
            return "Usage: /match_use MATCH_ID"
        _telegram_match_link_schema()
        with connect() as db:
            session = db.execute(
                "SELECT candidate_ids_json FROM telegram_match_link_sessions WHERE user_id=?",
                (telegram_user_id,),
            ).fetchone()
            if not session:
                return "কোনো দ্ব্যর্থক ম্যাচ নির্বাচন অপেক্ষমাণ নেই। আগে ম্যাচের নাম পাঠাও।"
            try:
                allowed_ids = json.loads(session["candidate_ids_json"] or "[]")
            except (TypeError, ValueError):
                allowed_ids = []
            if parts[1] not in allowed_ids:
                return "এই Match ID বর্তমান নির্বাচনের তালিকায় নেই; ভুল ম্যাচ এড়াতে নির্বাচন করা হয়নি।"
            match = db.execute(
                "SELECT id,title,status FROM matches WHERE id=? AND status IN ('upcoming','live')",
                (parts[1],),
            ).fetchone()
            if not match:
                return "ম্যাচটি আর Upcoming/Live নেই; /matches দেখে আবার নির্বাচন করো।"
        return _telegram_start_match_link_capture(telegram_user_id, dict(match))
    if command == "/match_delete":
        if len(parts) != 2 or len(parts[1]) > 120:
            return "Usage: /match_delete MATCH_ID"
        match_id = parts[1].strip()
        with connect() as db:
            row = db.execute(
                "SELECT id,title,sport,status FROM matches WHERE id=?", (match_id,)
            ).fetchone()
            source_count = db.execute(
                "SELECT COUNT(*) AS n FROM stream_sources WHERE match_id=?", (match_id,)
            ).fetchone()["n"] if row else 0
        if not row:
            return "এই Match ID পাওয়া যায়নি; কিছুই ডিলিট করা হয়নি।"
        payload = json.dumps({"match_id": match_id}, separators=(",", ":"))
        code = create_admin_confirmation(telegram_user_id, "match_delete", payload)
        record_admin_audit(telegram_user_id, "match_delete", "requested",
                           f"match_id={match_id};source_count={source_count}")
        return (
            f"⚠️ ম্যাচ ডিলিটের Confirmation প্রয়োজন।\n{row['title']} [{match_id}] — "
            f"{row['status']} | {source_count}টি stream source।\n"
            "Confirm করলে ম্যাচ ও এর সঙ্গে যুক্ত source, feedback, alert এবং match-specific data মুছে যাবে।\n"
            f"নিশ্চিত হলে ৯০ সেকেন্ডের মধ্যে /confirm {code} পাঠাও।"
        )
    if command == "/matches":
        with connect() as db:
            live = db.execute(
                "SELECT id,title,sport FROM matches WHERE status='live' ORDER BY updated_at DESC LIMIT 10"
            ).fetchall()
            upcoming = db.execute(
                "SELECT id,title,sport,scheduled_at FROM matches WHERE status='upcoming' ORDER BY scheduled_at LIMIT 5"
            ).fetchall()
            live_count = db.execute("SELECT COUNT(*) AS n FROM matches WHERE status='live'").fetchone()["n"]
            upcoming_count = db.execute("SELECT COUNT(*) AS n FROM matches WHERE status='upcoming'").fetchone()["n"]
        lines = [f"Matches — Live: {live_count}; Upcoming: {upcoming_count}"]
        for row in live:
            lines.append(f"🔴 {row['title']} [{row['sport'] or 'Sport'}] — {row['id']}")
        if upcoming:
            lines.append("Upcoming:")
            for row in upcoming:
                lines.append(f"🕒 {row['title']} [{row['id']}] — {row['scheduled_at'] or 'Time TBA'}")
        if not live and not upcoming:
            lines.append("No live or upcoming matches are currently registered.")
        return "\n".join(lines)[:3800]
    if command == "/backup_status":
        if len(parts) != 2 or len(parts[1]) > 120:
            return "Usage: /backup_status MATCH_ID"
        match_id = parts[1].strip()
        try:
            from .discovery import ensure_schema as ensure_discovery_schema
            ensure_discovery_schema()
            from .streams import db_connect as stream_db_connect
            with stream_db_connect() as db:
                match = db.execute(
                    "SELECT id,title,status FROM matches WHERE id=?", (match_id,)
                ).fetchone()
                if match is None:
                    return "Exact Match ID not found."
                rows = db.execute("""
                    SELECT source_id,label,priority,approved,enabled,health,
                           consecutive_failures,checked_at,source_type
                    FROM stream_sources
                    WHERE match_id=?
                    ORDER BY priority ASC,source_id ASC LIMIT 30
                """, (match_id,)).fetchall()
                candidates = db.execute("""
                    SELECT status,COUNT(*) AS amount
                    FROM discovered_stream_sources WHERE match_id=?
                    GROUP BY status
                """, (match_id,)).fetchall()
            now_utc = datetime.now(timezone.utc)
            eligible = []
            lines = [
                f"Backup Pool — {match['title']} [{match_id}]",
                f"Match status: {match['status']}",
            ]
            for row in rows:
                fresh = False
                age_label = "never checked"
                try:
                    checked = datetime.fromisoformat(str(row["checked_at"]).replace("Z", "+00:00"))
                    if checked.tzinfo is None:
                        checked = checked.replace(tzinfo=timezone.utc)
                    age = int((now_utc - checked.astimezone(timezone.utc)).total_seconds())
                    fresh = 0 <= age <= 180
                    age_label = f"{age}s ago" if age >= 0 else "clock skew"
                except (TypeError, ValueError, OverflowError):
                    pass
                viewer_ready = (
                    match["status"] == "live" and row["source_type"] == "live"
                    and bool(row["approved"]) and bool(row["enabled"])
                    and row["health"] == "healthy" and fresh
                )
                if viewer_ready:
                    eligible.append(row["source_id"])
                state = "PLAYER READY" if viewer_ready else (
                    "needs approval" if not row["approved"] else
                    "disabled" if not row["enabled"] else
                    "not healthy" if row["health"] != "healthy" else
                    "probe stale"
                )
                lines.append(
                    f"{row['source_id']} | {row['label']} | {state} | "
                    f"{row['health']} | checked {age_label}"
                )
            lines.extend([
                f"Registered sources: {len(rows)}",
                f"Viewer-eligible healthy sources: {len(eligible)}",
                "Eligible pool: " + (", ".join(eligible) if eligible else "none"),
                f"Backup capacity: {max(0, len(eligible) - 1)}",
                "Player may reorder eligible sources using measured playback feedback.",
            ])
            review_counts = {str(row["status"]): int(row["amount"] or 0) for row in candidates}
            lines.append(
                "Discovery queue — Pending: {}; Accepted: {}; Rejected: {}".format(
                    review_counts.get("pending", 0), review_counts.get("accepted", 0),
                    review_counts.get("rejected", 0),
                )
            )
            lines.append(
                "Only approved, enabled, healthy, fresh exact-match live sources are sent to the Player."
            )
            if not rows:
                lines.append("No registered stream sources for this match yet.")
            return "\n".join(lines)[:3800]
        except Exception as exc:
            logger.exception("Backup pool status lookup failed")
            return f"Backup pool status unavailable ({type(exc).__name__})."

    if command == "/backup_check":
        if len(parts) != 2 or len(parts[1]) > 120:
            return "Usage: /backup_check MATCH_ID"
        match_id = parts[1].strip()
        with connect() as db:
            match = db.execute(
                "SELECT status FROM matches WHERE id=?", (match_id,)
            ).fetchone()
        if match is None:
            return "Exact Match ID not found."
        if match["status"] != "live":
            return "Immediate backup probing is available only for a Live match. Upcoming preview sources are checked by the scheduled worker."
        try:
            from .streams import recheck_approved_stream_source
            authorization = _telegram_owner_authorization()
            if not authorization:
                return "Owner authorization is not configured; no source was probed."
            with connect() as db:
                sources = db.execute("""
                    SELECT source_id FROM stream_sources
                    WHERE match_id=? AND approved=1 AND enabled=1
                    ORDER BY priority,source_id LIMIT 10
                """, (match_id,)).fetchall()
            if not sources:
                return "No approved and enabled sources exist for this exact match. Pending candidates are never probed into the Player pool."
            checked = 0
            failed = 0
            for source in sources:
                try:
                    result = await recheck_approved_stream_source(
                        match_id, source["source_id"], authorization=authorization
                    )
                    checked += int(bool(result.get("checked_at")))
                    failed += int(not bool(result.get("checked_at")))
                except Exception:
                    failed += 1
            await asyncio.to_thread(check_stream_reliability_alerts)
            summary = await handle_telegram_admin_command(
                f"/backup_status {match_id}", telegram_user_id
            )
            return (
                f"Immediate exact-match source recheck: {checked} checked; {failed} failed.\n"
                + summary
            )[:3800]
        except Exception as exc:
            logger.exception("Manual backup pool probe failed")
            return f"Backup recheck failed ({type(exc).__name__})."

    if command == "/discovery_status":
        try:
            from .web_search_discovery import web_search_discovery_status
            from .provider_feeds import _configured_feeds
            from .discovery import ensure_schema as ensure_discovery_schema
            ensure_discovery_schema()
            web = web_search_discovery_status()
            feeds = _configured_feeds()
            with connect() as db:
                counts = {
                    str(row["status"]): int(row["amount"] or 0)
                    for row in db.execute(
                        "SELECT status,COUNT(*) AS amount FROM discovered_stream_sources GROUP BY status"
                    ).fetchall()
                }
            lines = [
                "Cricket Guru Source Discovery",
                f"Web search: {'READY' if web.get('configured') else 'NOT CONFIGURED — API key required'}",
                f"Configured owner feeds: {len(feeds)}",
                f"Pending review: {counts.get('pending', 0)}",
                f"Accepted: {counts.get('accepted', 0)} | Rejected: {counts.get('rejected', 0)}",
                f"Last web search: {web.get('last_status', 'unknown')}",
                f"Last successful scan: {web.get('last_success_at') or 'not yet'}",
                f"Daily web queries: {web.get('daily_query_count', 0)}/{web.get('daily_query_limit', 0)}",
                "Discovered links remain outside the Player until Owner approval, registration, health verification and source approval.",
            ]
            return "\n".join(lines)[:3800]
        except Exception as exc:
            logger.exception("Discovery status lookup failed")
            return f"Discovery status unavailable ({type(exc).__name__})."

    if command == "/channels":
        try:
            from .channels import db_connect as channel_db_connect, ensure_schema as ensure_channel_schema
            ensure_channel_schema()
            with channel_db_connect() as db:
                totals = db.execute("""
                    SELECT COUNT(*) AS total,
                      SUM(CASE WHEN enabled=1 THEN 1 ELSE 0 END) AS enabled,
                      SUM(CASE WHEN enabled=0 THEN 1 ELSE 0 END) AS disabled
                    FROM channels
                """).fetchone()
                health = db.execute("""
                    SELECT health,COUNT(DISTINCT channel_id) AS channels
                    FROM channel_stream_health GROUP BY health
                """).fetchall()
            counts = {row["health"]: row["channels"] for row in health}
            return (
                "Cricket Guru Channel Health\n"
                f"Total channels: {totals['total'] or 0}\n"
                f"Enabled: {totals['enabled'] or 0} | Disabled: {totals['disabled'] or 0}\n"
                f"Healthy: {counts.get('healthy', 0)}\n"
                f"Degraded: {counts.get('degraded', 0)}\n"
                f"Unhealthy: {counts.get('unhealthy', 0)}\n"
                f"Pending/unreported: {max(0, (totals['enabled'] or 0) - sum(counts.values()))}"
            )
        except sqlite3.Error:
            return "Channel health data is temporarily unavailable."
    if command == "/channel":
        if len(parts) != 2 or len(parts[1]) > 120:
            return "Usage: /channel CHANNEL_ID"
        try:
            from .channels import db_connect as channel_db_connect, ensure_schema as ensure_channel_schema
            ensure_channel_schema()
            with channel_db_connect() as db:
                row = db.execute("""
                    SELECT channel_id,name,country,category,enabled
                    FROM channels WHERE channel_id=?
                """, (parts[1],)).fetchone()
                if row is None:
                    return "Channel not found."
                health = db.execute("""
                    SELECT health,COUNT(*) AS sources
                    FROM channel_stream_health WHERE channel_id=? GROUP BY health
                """, (parts[1],)).fetchall()
            counts = {item["health"]: item["sources"] for item in health}
            return (
                f"Channel: {row['name']}\n"
                f"ID: {row['channel_id']}\n"
                f"Country: {row['country']} | Category: {row['category']}\n"
                f"Status: {'ENABLED' if row['enabled'] else 'DISABLED'}\n"
                f"Sources — Healthy: {counts.get('healthy', 0)}, "
                f"Degraded: {counts.get('degraded', 0)}, "
                f"Unhealthy: {counts.get('unhealthy', 0)}, "
                f"Pending: {counts.get('pending', 0)}"
            )
        except sqlite3.Error:
            return "Channel status is temporarily unavailable."
    if command in {"/channel_enable", "/channel_disable"}:
        if len(parts) != 2 or len(parts[1]) > 120:
            return f"Usage: {command} CHANNEL_ID"
        channel_id = parts[1]
        try:
            from .channels import db_connect as channel_db_connect, ensure_schema as ensure_channel_schema
            ensure_channel_schema()
            with channel_db_connect() as db:
                row = db.execute(
                    "SELECT name,enabled FROM channels WHERE channel_id=?", (channel_id,)
                ).fetchone()
            if row is None:
                return "Channel not found; no change was requested."
        except sqlite3.Error:
            return "Channel directory is temporarily unavailable."
        enabled = command == "/channel_enable"
        action = "channel_enable" if enabled else "channel_disable"
        if bool(row["enabled"]) == enabled:
            return f"Channel {row['name']} is already {'enabled' if enabled else 'disabled'}."
        code = create_admin_confirmation(telegram_user_id, action, channel_id)
        record_admin_audit(telegram_user_id, action, "requested", f"channel_id={channel_id};confirmation issued")
        return (
            f"CONFIRMATION REQUIRED\n"
            f"{'Enable' if enabled else 'Disable'} channel: {row['name']} ({channel_id})\n"
            f"Send /confirm {code} within 90 seconds."
        )


    if command == "/match_add":
        if len(parts) < 2:
            return "Usage: /match_add ID|TITLE|SPORT|STATUS|SCHEDULED_AT (STATUS upcoming/live/finished)"
        fields = raw_text.strip().split(None, 1)[1].split("|", 4)
        if len(fields) != 5:
            return "Provide ID|TITLE|SPORT|STATUS|SCHEDULED_AT."
        match_id, title, sport, status, scheduled_at = [v.strip() for v in fields]
        try:
            model = MatchInput(id=match_id,title=title,sport=sport,status=status,
                               scheduled_at=scheduled_at or None)
        except Exception:
            return "Invalid match data. Status must be upcoming, live or finished."
        with connect() as db:
            exists=db.execute("SELECT 1 FROM matches WHERE id=?",(match_id,)).fetchone()
        if exists:
            return "Match ID already exists. Use /match_edit."
        payload=json.dumps({"id":model.id,"title":model.title,"sport":model.sport,
                            "status":model.status,"scheduled_at":model.scheduled_at},separators=(",",":"))
        code=create_admin_confirmation(telegram_user_id,"match_add",payload)
        record_admin_audit(telegram_user_id,"match_add","requested",f"match_id={match_id};status={status}")
        return f"CONFIRMATION REQUIRED\\nAdd match {title} ({match_id}) as {status}.\\nSend /confirm {code} within 90 seconds."
    if command == "/match_edit":
        if len(parts)<2:
            return "Usage: /match_edit ID|FIELD|VALUE (title,sport,status,scheduled_at)"
        fields=raw_text.strip().split(None,1)[1].split("|",2)
        if len(fields)!=3:
            return "Use /match_edit ID|FIELD|VALUE."
        match_id,field,value=[v.strip() for v in fields]
        if field not in {"title","sport","status","scheduled_at"}:
            return "Unsupported match field."
        if field=="status" and value not in {"upcoming","live","finished"}:
            return "Status must be upcoming, live or finished."
        if field=="title" and (not value or len(value)>240):
            return "Match title must contain 1–240 characters."
        if field=="sport" and len(value)>80:
            return "Sport name is too long."
        with connect() as db:
            row=db.execute("SELECT id FROM matches WHERE id=?",(match_id,)).fetchone()
        if not row:
            return "Match not found."
        payload=json.dumps({"id":match_id,"field":field,"value":value},separators=(",",":"))
        code=create_admin_confirmation(telegram_user_id,"match_edit",payload)
        record_admin_audit(telegram_user_id,"match_edit","requested",f"match_id={match_id};field={field}")
        return f"CONFIRMATION REQUIRED\\nEdit match {match_id}: {field}.\\nSend /confirm {code} within 90 seconds."
    if command == "/match_auto_live":
        if len(parts) < 2:
            return "Usage: /match_auto_live MATCH_ID|on/off"
        fields = raw_text.strip().split(None, 1)[1].split("|", 1)
        if len(fields) != 2 or fields[1].strip().lower() not in {"on", "off"}:
            return "Use /match_auto_live MATCH_ID|on or /match_auto_live MATCH_ID|off."
        match_id, setting = fields[0].strip(), fields[1].strip().lower()
        with connect() as db:
            match = db.execute("SELECT status,scheduled_at FROM matches WHERE id=?", (match_id,)).fetchone()
        if match is None:
            return "Exact Match ID not found."
        if setting == "on" and (match["status"] != "upcoming" or not match["scheduled_at"]):
            return "Auto Live can only be enabled for a scheduled Upcoming match."
        code = create_admin_confirmation(
            telegram_user_id, "match_auto_live",
            json.dumps({"match_id": match_id, "enabled": setting == "on"}, separators=(",", ":")),
        )
        record_admin_audit(telegram_user_id, "match_auto_live", "requested",
                           f"match_id={match_id};enabled={setting == 'on'}")
        return (f"CONFIRMATION REQUIRED\\nAuto Live {'চালু' if setting == 'on' else 'বন্ধ'} করবেন? "
                f"ম্যাচ {match_id}.\\nSend /confirm {code} within 90 seconds.")

    if command == "/match_source_add":
        if len(parts)<2:
            return "Usage: /match_source_add MATCH_ID|SOURCE_ID|LABEL|URL|PRIORITY[|live|preview]"
        fields=raw_text.strip().split(None,1)[1].split("|")
        if len(fields) not in {5,6}:
            return "Provide MATCH_ID|SOURCE_ID|LABEL|URL|PRIORITY and optional source type live or preview."
        match_id,source_id,label,url,priority_text=[v.strip() for v in fields[:5]]
        source_type = fields[5].strip().lower() if len(fields) == 6 else "live"
        if source_type not in {"live", "preview"}:
            return "Source type must be live or preview."
        try:
            from .streams import validate_public_url
            priority=int(priority_text)
            if not 1<=priority<=10000 or not source_id or len(source_id)>120 or not label or len(label)>160:
                raise ValueError("invalid source fields")
            validate_public_url(url)
        except Exception:
            return "Invalid source details or unsafe URL. Use a public HTTP(S) URL and priority 1–10000."
        with connect() as db:
            match=db.execute("SELECT id FROM matches WHERE id=?",(match_id,)).fetchone()
            existing=db.execute("SELECT 1 FROM stream_sources WHERE match_id=? AND source_id=?",(match_id,source_id)).fetchone() if match else None
        if not match:
            return "Exact match ID not found. No source was attached."
        if existing:
            return "Source ID already exists for this match."
        payload=json.dumps({"match_id":match_id,"source_id":source_id,"label":label,"url":url,"priority":priority,"source_type":source_type},separators=(",",":"))
        if len(payload)>5800:
            return "Source details too large for confirmation."
        code=create_admin_confirmation(telegram_user_id,"match_source_add",payload)
        record_admin_audit(telegram_user_id,"match_source_add","requested",f"match_id={match_id};source_id={source_id};telegram_confirmation_only")
        return f"CONFIRMATION REQUIRED\\nAttach and activate {source_type.upper()} source {source_id} for exact match {match_id}. Your Telegram confirmation is the only approval required.\\nSend /confirm {code} within 90 seconds."


    if command == "/discovery_pending":
        if len(parts) > 2:
            return "Usage: /discovery_pending [LIMIT 1-20]"
        try:
            limit = int(parts[1]) if len(parts) == 2 else 10
            if not 1 <= limit <= 20:
                raise ValueError("limit out of range")
            from .discovery import list_discovered_sources
            authorization = _telegram_owner_authorization()
            if not authorization:
                return "Owner authorization is not configured on the server."
            result = list_discovered_sources(status="pending", limit=limit, authorization=authorization)
            candidates = result.get("sources", [])
            if not candidates:
                return "No pending discovery candidates."
            lines = [f"Pending Stream Discovery ({len(candidates)})"]
            for item in candidates:
                host = str(item.get("source_host") or "unknown-host")[:100]
                label = str(item.get("label") or "Candidate")[:100]
                evidence = item.get("evidence") if isinstance(item.get("evidence"), dict) else {}
                identity = evidence.get("match_identity") if isinstance(evidence.get("match_identity"), dict) else {}
                technical = evidence.get("technical_probe") if isinstance(evidence.get("technical_probe"), dict) else {}
                rights_status = str(evidence.get("rights_status") or "unknown")[:40]
                lines.append(
                    f"ID: {item.get('discovery_id')}\\n"
                    f"Match: {item.get('match_title') or item.get('match_id')} [{item.get('match_id')}]\\n"
                    f"Source: {label} ({host})\\n"
                    f"Identity: {identity.get('confidence', 'unknown')} | "
                    f"Technical: {technical.get('status', 'not checked')} | Rights: {rights_status}\\n"
                    f"Quality: {item.get('quality') or 'unknown'} | Method: {item.get('discovery_method') or 'unknown'}"
                )
            lines.append("Use /discovery_accept ID [NOTE] or /discovery_reject ID [NOTE].")
            return "\\n\\n".join(lines)[:3800]
        except (ValueError, HTTPException) as exc:
            detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
            return f"Discovery list unavailable: {detail}"

    if command in {"/discovery_accept", "/discovery_reject"}:
        if len(parts) < 2 or len(parts[1]) != 32 or any(ch not in "0123456789abcdef" for ch in parts[1].lower()):
            return f"Usage: {command} DISCOVERY_ID [NOTE]"
        discovery_id = parts[1].lower()
        note = " ".join(parts[2:])[:500]
        decision = "accept" if command == "/discovery_accept" else "reject"
        action = "discovery_review"
        payload = json.dumps(
            {"discovery_id": discovery_id, "decision": decision, "note": note},
            separators=(",", ":"),
        )
        code = create_admin_confirmation(telegram_user_id, action, payload)
        record_admin_audit(
            telegram_user_id, action, "requested",
            f"discovery_id={discovery_id};decision={decision}",
        )
        rights_note = (
            "Accept only if you have verified permission/authorization to use this broadcast source. "
            "If rights are uncertain, reject it. Acceptance records your rights decision but does not publish the stream."
            if decision == "accept" else
            "The candidate will be rejected and will not be published."
        )
        return (
            f"CONFIRMATION REQUIRED\\n"
            f"{decision.title()} discovery candidate {discovery_id}?\\n"
            f"{rights_note}\\n"
            f"Send /confirm {code} within 90 seconds."
        )

    if command == "/discovery_register":
        if len(parts) != 2 or len(parts[1]) != 32 or any(ch not in "0123456789abcdef" for ch in parts[1].lower()):
            return "Usage: /discovery_register DISCOVERY_ID"
        discovery_id = parts[1].lower()
        code = create_admin_confirmation(
            telegram_user_id, "discovery_register",
            json.dumps({"discovery_id": discovery_id}, separators=(",", ":")),
        )
        record_admin_audit(
            telegram_user_id, "discovery_register", "requested",
            f"discovery_id={discovery_id}",
        )
        return (
            f"CONFIRMATION REQUIRED\\n"
            f"Register accepted candidate {discovery_id} as a pending, UNAPPROVED stream source?\\n"
            f"It will not become viewer-eligible.\\n"
            f"Send /confirm {code} within 90 seconds."
        )

    if command == "/discovery_activate":
        if len(parts) != 2 or len(parts[1]) != 32 or any(ch not in "0123456789abcdef" for ch in parts[1].lower()):
            return "Usage: /discovery_activate DISCOVERY_ID"
        discovery_id = parts[1].lower()
        code = create_admin_confirmation(
            telegram_user_id, "discovery_activate",
            json.dumps({"discovery_id": discovery_id}, separators=(",", ":")),
        )
        record_admin_audit(
            telegram_user_id, "discovery_activate", "requested",
            f"discovery_id={discovery_id};owner_rights_decision_required",
        )
        return (
            "CONFIRMATION REQUIRED\n"
            f"Activate accepted candidate {discovery_id} for its exact match?\n"
            "Your prior Accept is the Owner rights decision. Activation requires high-confidence exact match identity and a recent healthy technical probe. "
            "The source is approved/enabled but remains outside the Player until the independent server health probe passes.\n"
            f"Send /confirm {code} within 90 seconds."
        )

    if command == "/approvals":
        authorization = _telegram_owner_authorization()
        if not authorization:
            return "Server Owner token is not configured; approvals are unavailable."
        try:
            from .approvals import list_actions
            result = list_actions(authorization)
        except HTTPException as exc:
            return f"Approval list unavailable: {exc.detail}"
        pending = [item for item in result.get("actions", []) if item.get("status") == "pending"]
        if not pending:
            return "No pending Owner approval requests."
        lines = [f"Pending Owner Approvals: {len(pending)}"]
        for item in pending[:12]:
            expires = max(0, int(float(item.get("expires_at", 0)) - time.time()))
            lines.append(
                f"- {item.get('action_id')} | {item.get('action')} | "
                f"match={item.get('match_id') or '-'} | source={item.get('source_id') or '-'} | "
                f"priority={item.get('target_priority') if item.get('target_priority') is not None else '-'} | "
                f"target={item.get('target_value') or '-'} | discovery={item.get('discovery_id') or '-'} | "
                f"expires in {expires}s"
            )
        lines.append("Use the matching approval command only after reviewing the action.")
        return "\n".join(lines)[:3800]

    if command == "/ai_action":
        instruction = raw_text.strip().split(None, 1)[1].strip() if len(parts) > 1 else ""
        if len(instruction) < 5 or len(instruction) > 2000:
            return "Usage: /ai_action Describe one operation (5-2000 characters)."
        authorization = _telegram_owner_authorization()
        if not authorization:
            return "Server Owner token is not configured; AI operations are unavailable."
        try:
            from .ai_gateway import AIActionIntentRequest, propose_operation
            result = await propose_operation(AIActionIntentRequest(message=instruction), authorization)
        except HTTPException as exc:
            return f"AI operation proposal rejected: {exc.detail}"
        except Exception:
            return "AI operation proposal failed safely; no action was executed."
        if result.get("status") == "unsupported":
            return f"UNSUPPORTED OPERATION\n{result.get('message', '')}\nNo action was executed."
        record_admin_audit(telegram_user_id, "ai_action_proposal", "requested",
                           f"action_id={result['action_id']};action={result['action']}")
        return (
            "OWNER APPROVAL REQUIRED\n"
            f"Action: {result['action']}\n"
            f"Match: {result.get('match_id') or '-'}\n"
            f"Source: {result.get('source_id') or '-'}\n"
            f"Priority: {result.get('target_priority') if result.get('target_priority') is not None else '-'}\n"
            f"Target: {result.get('target_value') or '-'}\n"
            f"Discovery: {result.get('discovery_id') or '-'}\n"
            f"Reason: {result['reason']}\n"
            f"Action ID: {result['action_id']}\n"
            f"Confirmation: {result['confirmation']}\n"
            f"Expires in {result['expires_in_seconds']} seconds.\n"
            "Review carefully, then use /ai_action_approve ACTION_ID|CODE."
        )

    if command == "/ai_action_approve":
        if len(parts) != 2 or "|" not in parts[1]:
            return "Usage: /ai_action_approve ACTION_ID|CODE"
        action_id, confirmation = [value.strip() for value in parts[1].split("|", 1)]
        authorization = _telegram_owner_authorization()
        if not authorization:
            return "Server Owner token is not configured; approval was not applied."
        try:
            from .approvals import ActionApproval, approve_action
            result = approve_action(action_id, ActionApproval(confirmation=confirmation), authorization)
        except HTTPException as exc:
            return f"AI action approval rejected: {exc.detail}"
        record_admin_audit(telegram_user_id, "ai_action", "completed",
                           f"action_id={action_id};action={result['action']}")
        return f"CONFIRMED\nAI-proposed action {result['action']} executed."

    if command == "/ai_action_cancel":
        if len(parts) != 2:
            return "Usage: /ai_action_cancel ACTION_ID"
        authorization = _telegram_owner_authorization()
        if not authorization:
            return "Server Owner token is not configured; cancellation was not applied."
        try:
            from .approvals import ActionCancellation, cancel_action
            result = cancel_action(parts[1], ActionCancellation(reason="Cancelled by Telegram Owner"), authorization)
        except HTTPException as exc:
            return f"AI action cancellation rejected: {exc.detail}"
        record_admin_audit(telegram_user_id, "ai_action", "cancelled", f"action_id={parts[1]}")
        return f"AI action {result['action_id']} cancelled."

    if command == "/match_ai_analysis":
        if len(parts) != 2 or len(parts[1]) > 160:
            return "Usage: /match_ai_analysis EXACT_MATCH_ID"
        authorization = _telegram_owner_authorization()
        if not authorization:
            return "Server Owner token is not configured; AI analysis is unavailable."
        try:
            from .ai_gateway import analyze_match_streams, StreamAnalysisRequest
            result = await analyze_match_streams(StreamAnalysisRequest(match_id=parts[1]), authorization)
        except HTTPException as exc:
            return f"AI analysis unavailable: {exc.detail}"
        except Exception:
            return "AI analysis failed safely; check server logs and configuration."
        lines = [
            f"Cricket Guru AI Stream Analysis — {parts[1]}",
            f"Eligible sources: {result.get('viewer_eligible_count', 0)} / {result.get('candidate_count', 0)}",
            "Recommendations (exact match only):",
        ]
        for item in result.get("recommendations", [])[:8]:
            lines.append(
                f"- {item.get('source_id')} | {item.get('health')} | "
                f"approved={bool(item.get('approved'))} enabled={bool(item.get('enabled'))} "
                f"priority={item.get('priority')}"
            )
        lines.extend(["", str(result.get("analysis", "No AI analysis text."))[:2200],
                      "Read-only analysis: no source or priority was changed."])
        return "\n".join(lines)[:3900]

    if command == "/match_priority_propose":
        if len(parts) < 2:
            return "Usage: /match_priority_propose MATCH_ID|SOURCE_ID|PRIORITY"
        fields = raw_text.strip().split(None, 1)[1].split("|", 2)
        if len(fields) != 3:
            return "Provide exact MATCH_ID|SOURCE_ID|PRIORITY."
        match_id, source_id, priority_text = [value.strip() for value in fields]
        try:
            priority = int(priority_text)
            if not 0 <= priority <= 100000:
                raise ValueError()
        except ValueError:
            return "Priority must be an integer from 0 to 100000."
        authorization = _telegram_owner_authorization()
        if not authorization:
            return "Server Owner token is not configured; no proposal was created."
        try:
            from .approvals import propose_action, ActionProposal
            proposal = propose_action(ActionProposal(
                action="stream_priority_set", match_id=match_id, source_id=source_id,
                target_priority=priority,
                reason=f"Telegram Owner request by user {telegram_user_id}: exact-match source priority change",
            ), authorization)
        except HTTPException as exc:
            return f"Priority proposal rejected: {exc.detail}"
        record_admin_audit(telegram_user_id, "stream_priority_set", "requested",
                           f"match_id={match_id};source_id={source_id};target_priority={priority}")
        return (
            "OWNER APPROVAL REQUIRED\n"
            f"Match: {match_id}\nSource: {source_id}\nNew priority: {priority}\n"
            f"Action ID: {proposal['action_id']}\nConfirmation: {proposal['confirmation']}\n"
            f"Expires in {proposal['expires_in_seconds']} seconds.\n"
            "Approve only with /match_priority_approve ACTION_ID|CODE"
        )

    if command == "/match_priority_approve":
        if len(parts) < 2:
            return "Usage: /match_priority_approve ACTION_ID|CODE"
        fields = raw_text.strip().split(None, 1)[1].split("|", 1)
        if len(fields) != 2:
            return "Provide ACTION_ID|CODE."
        action_id, confirmation = [value.strip() for value in fields]
        authorization = _telegram_owner_authorization()
        if not authorization:
            return "Server Owner token is not configured; approval was not applied."
        try:
            from .approvals import approve_action, ActionApproval
            result = approve_action(action_id, ActionApproval(confirmation=confirmation), authorization)
        except HTTPException as exc:
            return f"Priority approval rejected: {exc.detail}"
        record_admin_audit(telegram_user_id, "stream_priority_set", "completed",
                           f"action_id={action_id};approved via Telegram")
        return f"CONFIRMED\nStream priority change executed for action {result['action_id']}."

    if command == "/match_priority_cancel":
        if len(parts) != 2:
            return "Usage: /match_priority_cancel ACTION_ID"
        authorization = _telegram_owner_authorization()
        if not authorization:
            return "Server Owner token is not configured; cancellation was not applied."
        try:
            from .approvals import cancel_action, ActionCancellation
            result = cancel_action(parts[1], ActionCancellation(reason="Cancelled by Telegram Owner"),
                                   authorization)
        except HTTPException as exc:
            return f"Cancellation rejected: {exc.detail}"
        record_admin_audit(telegram_user_id, "stream_priority_set", "cancelled",
                           f"action_id={parts[1]}")
        return f"Priority proposal {result['action_id']} cancelled."

    if command == "/match_recovery":
        if len(parts) not in {2,3}:
            return "Usage: /match_recovery MATCH_ID [HOURS 1-12]"
        match_id=parts[1].strip()
        try:
            hours=int(parts[2]) if len(parts)==3 else 12
            if not 1<=hours<=12: raise ValueError()
        except ValueError:
            return "Hours must be an integer from 1 to 12."
        from .streams import db_connect as stream_db_connect, ensure_feedback_schema
        cutoff=(datetime.now(timezone.utc)-timedelta(hours=hours)).isoformat()
        with stream_db_connect() as db:
            ensure_feedback_schema(db)
            match=db.execute("SELECT id,title,status FROM matches WHERE id=?",(match_id,)).fetchone()
            if not match:
                return "Exact match ID not found."
            source_count=db.execute("SELECT COUNT(*) AS n FROM stream_sources WHERE match_id=?",(match_id,)).fetchone()["n"]
            health=db.execute("SELECT health,COUNT(*) AS n FROM stream_sources WHERE match_id=? GROUP BY health",(match_id,)).fetchall()
            runtime=db.execute("""SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN event='buffering_start' THEN 1 ELSE 0 END) AS buffering,
                SUM(CASE WHEN event='source_switch_start' THEN 1 ELSE 0 END) AS switch_started,
                SUM(CASE WHEN event='source_switch_success' THEN 1 ELSE 0 END) AS switch_success,
                SUM(CASE WHEN event='source_switch_failure' THEN 1 ELSE 0 END) AS switch_failed,
                SUM(CASE WHEN event='quality_fallback' THEN 1 ELSE 0 END) AS quality_fallbacks,
                SUM(CASE WHEN event='retry_exhausted' THEN 1 ELSE 0 END) AS exhausted,
                SUM(CASE WHEN event='network_recovered' THEN 1 ELSE 0 END) AS recovered
                FROM playback_runtime_events WHERE match_id=? AND created_at>=?""",(match_id,cutoff)).fetchone()
            feedback=db.execute("""SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN event='started' THEN 1 ELSE 0 END) AS started,
                SUM(CASE WHEN event='stalled' THEN 1 ELSE 0 END) AS stalled,
                SUM(CASE WHEN event='failed' THEN 1 ELSE 0 END) AS failed,
                SUM(CASE WHEN event='recovered' THEN 1 ELSE 0 END) AS recovered
                FROM playback_feedback WHERE match_id=? AND created_at>=?""",(match_id,cutoff)).fetchone()
            alerts=db.execute("SELECT severity,status,COUNT(*) AS n FROM stream_reliability_alerts WHERE match_id=? AND created_at>=? GROUP BY severity,status",(match_id,cutoff)).fetchall()
        n=lambda row,key:int(row[key] or 0)
        started=n(runtime,"switch_started");success=n(runtime,"switch_success")
        rate=(success*100.0/started) if started else None
        lines=[f"Recovery report: {match['title']} ({match_id})",f"Status: {match['status']} | Window: {hours}h",
               f"Registered sources: {source_count}"]
        lines.extend([f"Health {row['health']}: {row['n']}" for row in health])
        lines += [f"Player events: {n(runtime,'total')} | Buffering: {n(runtime,'buffering')}",
                  f"Source switches: {success}/{started} successful"+(f" ({rate:.0f}%)" if rate is not None else " (no samples)"),
                  f"Switch setup failures: {n(runtime,'switch_failed')} | Quality fallbacks: {n(runtime,'quality_fallbacks')}",
                  f"Retry exhausted: {n(runtime,'exhausted')} | Network recovered events: {n(runtime,'recovered')}",
                  f"Viewer feedback: started {n(feedback,'started')}, stalled {n(feedback,'stalled')}, failed {n(feedback,'failed')}, recovered {n(feedback,'recovered')}"]
        lines.extend([f"Alerts {row['severity']} / {row['status']}: {row['n']}" for row in alerts])
        lines.append("Note: telemetry is best-effort; switch time is setup time, not measured visual interruption.")
        return chr(10).join(lines)[:3900]
    if command == "/match_history":
        if len(parts) not in {2,3}:
            return "Usage: /match_history MATCH_ID [LIMIT 1-30]"
        match_id=parts[1].strip()
        try:
            limit=int(parts[2]) if len(parts)==3 else 15
            if not 1<=limit<=30: raise ValueError()
        except ValueError:
            return "Limit must be an integer from 1 to 30."
        from .streams import db_connect as stream_db_connect, ensure_feedback_schema
        with stream_db_connect() as db:
            ensure_feedback_schema(db)
            match=db.execute("SELECT title FROM matches WHERE id=?",(match_id,)).fetchone()
            if not match:
                return "Exact match ID not found."
            rows=[]
            for row in db.execute("SELECT previous_health,current_health,reason,checked_at AS at FROM stream_health_events WHERE match_id=? ORDER BY id DESC LIMIT ?",(match_id,limit)).fetchall():
                rows.append((row["at"],f"HEALTH {row['previous_health']} -> {row['current_health']} | {row['reason'] or 'no detail'}"))
            for row in db.execute("SELECT source_id,event,detail_code,duration_ms,created_at AS at FROM playback_runtime_events WHERE match_id=? ORDER BY id DESC LIMIT ?",(match_id,limit)).fetchall():
                detail=f"source={row['source_id']} {row['event']}"+(f" ({row['detail_code']})" if row["detail_code"] else "")+(f" {row['duration_ms']}ms" if row["duration_ms"] is not None else "")
                rows.append((row["at"],detail))
            for row in db.execute("SELECT source_id,severity,status,title,updated_at AS at FROM stream_reliability_alerts WHERE match_id=? ORDER BY updated_at DESC LIMIT ?",(match_id,limit)).fetchall():
                rows.append((row["at"],f"ALERT {row['severity']} {row['status']} source={row['source_id']} | {row['title']}"))
        rows.sort(key=lambda item:item[0] or "",reverse=True)
        lines=[f"Recent source history: {match['title']} ({match_id})"]
        lines.extend([f"{at} | {detail}" for at,detail in rows[:limit]])
        if not rows: lines.append("No health transitions, Player runtime events or reliability alerts recorded.")
        return chr(10).join(lines)[:3900]
    if command == "/match_alerts":
        if len(parts)!=2:
            return "Usage: /match_alerts MATCH_ID"
        match_id=parts[1].strip()
        from .streams import db_connect as stream_db_connect, ensure_feedback_schema
        with stream_db_connect() as db:
            ensure_feedback_schema(db)
            match=db.execute("SELECT title FROM matches WHERE id=?",(match_id,)).fetchone()
            if not match:
                return "Exact match ID not found."
            rows=db.execute("""SELECT alert_id,source_id,severity,status,title,details_json,recommendations_json,created_at,updated_at
                FROM stream_reliability_alerts WHERE match_id=? ORDER BY
                CASE status WHEN 'open' THEN 0 WHEN 'acknowledged' THEN 1 ELSE 2 END,
                CASE severity WHEN 'critical' THEN 0 ELSE 1 END,updated_at DESC LIMIT 20""",(match_id,)).fetchall()
        lines=[f"Reliability alerts: {match['title']} ({match_id})"]
        for row in rows:
            lines.append(f"{row['severity'].upper()} / {row['status']} | source {row['source_id']} | {row['title']}")
            try:
                detail=json.loads(row["details_json"] or "{}")
                if detail.get("reason"): lines.append(f"  Reason: {str(detail['reason'])[:180]}")
                recs=json.loads(row["recommendations_json"] or "[]")
                if recs:
                    lines.append("  Same-match backups: "+", ".join(str(x.get("source_id",x.get("label","backup"))) for x in recs[:4]))
            except Exception:
                pass
        if not rows: lines.append("No reliability alerts recorded for this match.")
        return chr(10).join(lines)[:3900]
    if command == "/match_sources":
        if len(parts)!=2:
            return "Usage: /match_sources MATCH_ID"
        match_id=parts[1].strip()
        with connect() as db:
            match=db.execute("SELECT id,title FROM matches WHERE id=?",(match_id,)).fetchone()
            rows=db.execute("SELECT source_id,label,priority,approved,enabled,health,consecutive_failures,checked_at FROM stream_sources WHERE match_id=? ORDER BY priority,source_id LIMIT 30",(match_id,)).fetchall() if match else []
        if not match:
            return "Exact match ID not found."
        if not rows:
            return f"No sources registered for {match_id}."
        lines=[f"Sources for {match['title']} ({match_id}):"]
        for row in rows:
            lines.append(f"{row['source_id']} | {row['label']} | priority {row['priority']} | {'approved' if row['approved'] else 'unapproved'} | {'enabled' if row['enabled'] else 'disabled'} | {row['health']} | failures {row['consecutive_failures']}")
        return "\\n".join(lines)
    if command == "/match_source_control":
        if len(parts)<2:
            return "Usage: /match_source_control MATCH_ID|SOURCE_ID|FIELD|VALUE (FIELD: approved,enabled,priority)"
        fields=raw_text.strip().split(None,1)[1].split("|",3)
        if len(fields)!=4:
            return "Provide MATCH_ID|SOURCE_ID|FIELD|VALUE."
        match_id,source_id,field,value=[v.strip() for v in fields]
        if field not in {"approved","enabled","priority"}:
            return "Only approved, enabled and priority can be changed."
        if field in {"approved","enabled"} and value not in {"0","1"}:
            return "For approved/enabled use 1 or 0."
        if field=="priority":
            try:
                priority=int(value)
                if not 1<=priority<=10000: raise ValueError()
                value=str(priority)
            except ValueError:
                return "Priority must be an integer from 1 to 10000."
        with connect() as db:
            match=db.execute("SELECT id FROM matches WHERE id=?",(match_id,)).fetchone()
            source=db.execute("SELECT source_id,approved,enabled,priority,health,checked_at FROM stream_sources WHERE match_id=? AND source_id=?",(match_id,source_id)).fetchone() if match else None
        if not match:
            return "Exact match ID not found."
        if not source:
            return "Source not found under this exact match."
        if field=="approved" and value=="1":
            if not source["enabled"] or source["health"]!="healthy":
                return "Cannot approve: source must be enabled and probe-healthy first."
            try:
                checked_at=datetime.fromisoformat(source["checked_at"])
                if checked_at.tzinfo is None:
                    checked_at=checked_at.replace(tzinfo=timezone.utc)
                age=(datetime.now(timezone.utc)-checked_at.astimezone(timezone.utc)).total_seconds()
            except (TypeError,ValueError):
                age=999999
            if age<0 or age>180:
                return "Cannot approve: health check is missing or older than 180 seconds. Run /match_check first."
        payload=json.dumps({"match_id":match_id,"source_id":source_id,"field":field,"value":int(value)},separators=(",",":"))
        code=create_admin_confirmation(telegram_user_id,"match_source_control",payload)
        record_admin_audit(telegram_user_id,"match_source_control","requested",f"match_id={match_id};source_id={source_id};field={field};value={value}")
        return f"CONFIRMATION REQUIRED\\nChange {source_id} for exact match {match_id}: {field}={value}.\\nSend /confirm {code} within 90 seconds."
    if command == "/channel_add":
        from .channels import db_connect as channels_db_connect, ensure_schema as ensure_channel_schema
        ensure_channel_schema()
        if len(parts) < 2:
            return "Usage: /channel_add ID|NAME|COUNTRY|CATEGORY|PRIMARY_URL|BACKUP_URL1,BACKUP_URL2"
        fields = raw_text.strip().split(None, 1)[1].split("|")
        if len(fields) != 6:
            return "Provide six fields: ID|NAME|COUNTRY|CATEGORY|PRIMARY_URL|BACKUP_URLS"
        channel_id, name, country, category, stream_url, backup_text = [item.strip() for item in fields]
        backup_urls = [item.strip() for item in backup_text.split(",") if item.strip()]
        if len(backup_urls) > 9:
            return "At most nine backup URLs are allowed."
        try:
            from .channels import ChannelInput, validate_public_url
            ChannelInput(channel_id=channel_id, name=name, country=country, category=category,
                         stream_url=stream_url, backup_urls=backup_urls)
            validate_public_url(stream_url)
            for backup_url in backup_urls:
                validate_public_url(backup_url)
        except Exception as exc:
            detail = getattr(exc, "detail", None) or "Invalid channel fields or URL."
            return f"Channel validation failed: {str(detail)[:300]}"
        with channels_db_connect() as db:
            existing = db.execute("SELECT 1 FROM channels WHERE channel_id=?", (channel_id,)).fetchone()
        if existing:
            return "Channel ID already exists. Use /channel_edit to update it."
        payload = json.dumps({"channel_id":channel_id,"name":name,"country":country,
                              "category":category,"stream_url":stream_url,"backup_urls":backup_urls},
                             separators=(",", ":"))
        if len(payload) > 5800:
            return "Channel details are too large for a secure confirmation request."
        code = create_admin_confirmation(telegram_user_id, "channel_add", payload)
        record_admin_audit(telegram_user_id, "channel_add", "requested",
                           f"channel_id={channel_id};backup_count={len(backup_urls)}")
        return f"CONFIRMATION REQUIRED\\nAdd channel {name} ({channel_id}) with {len(backup_urls)} backup source(s).\\nSend /confirm {code} within 90 seconds."
    if command == "/channel_edit":
        from .channels import db_connect as channels_db_connect, ensure_schema as ensure_channel_schema
        ensure_channel_schema()
        if len(parts) < 2:
            return "Usage: /channel_edit ID|FIELD|VALUE"
        fields = raw_text.strip().split(None, 1)[1].split("|", 2)
        if len(fields) != 3:
            return "Use /channel_edit ID|FIELD|VALUE."
        channel_id, field, raw_value = [item.strip() for item in fields]
        allowed_fields = {"name","country","category","logo_url","stream_url","backup_urls","stream_type"}
        if not channel_id or len(channel_id) > 120 or field not in allowed_fields:
            return "Invalid channel ID or unsupported editable field."
        value = [item.strip() for item in raw_value.split(",") if item.strip()] if field == "backup_urls" else raw_value
        if field == "backup_urls" and len(value) > 9:
            return "At most nine backup URLs are allowed."
        try:
            from .channels import ChannelPatch, validate_public_url
            ChannelPatch(**{field:value})
            if field in {"stream_url","logo_url"} and value:
                validate_public_url(value)
            if field == "backup_urls":
                for backup_url in value:
                    validate_public_url(backup_url)
        except Exception as exc:
            detail = getattr(exc, "detail", None) or "Invalid field value."
            return f"Channel validation failed: {str(detail)[:300]}"
        with channels_db_connect() as db:
            exists = db.execute("SELECT 1 FROM channels WHERE channel_id=?", (channel_id,)).fetchone()
        if not exists:
            return "Channel not found."
        payload = json.dumps({"channel_id":channel_id,"field":field,"value":value},separators=(",", ":"))
        if len(payload) > 5800:
            return "Channel details are too large for a secure confirmation request."
        code = create_admin_confirmation(telegram_user_id, "channel_edit", payload)
        record_admin_audit(telegram_user_id, "channel_edit", "requested", f"channel_id={channel_id};field={field}")
        safe_value = f"{len(value)} backup URL(s)" if field == "backup_urls" else "new value"
        return f"CONFIRMATION REQUIRED\\nEdit channel {channel_id}: {field} ({safe_value}).\\nSend /confirm {code} within 90 seconds."
    if command == "/channel_check":
        result = await run_worker_phase_resilient('channel_health', check_channel_sources(), {})
        return (
            "Country Channel Health Check completed.\n"
            f"Channels scanned: {result.get('channels_checked', 0)}\n"
            f"Sources checked: {result.get('checked', 0)}\n"
            f"Healthy: {result.get('healthy', 0)} | Unhealthy: {result.get('unhealthy', 0)}"
        )
    if command == "/alerts":
        try:
            from .streams import db_connect, ensure_feedback_schema
            with db_connect() as db:
                ensure_feedback_schema(db)
                rows = db.execute("""
                    SELECT severity,title,match_id,source_id,updated_at
                    FROM stream_reliability_alerts WHERE status IN ('open','acknowledged')
                    ORDER BY CASE severity WHEN 'critical' THEN 0 ELSE 1 END,updated_at DESC LIMIT 8
                """).fetchall()
        except sqlite3.Error:
            return "Reliability alert data is temporarily unavailable."
        if not rows:
            return "Cricket Guru: No open source reliability alerts."
        return "\n".join(
            [f"Open reliability alerts: {len(rows)}"] + [
                f"{'🚨' if row['severity'] == 'critical' else '⚠️'} {row['severity'].upper()}: "
                f"{row['title']} | Match {row['match_id']} | Source {row['source_id']}"
                for row in rows
            ]
        )[:3800]
    if command == "/check":
        await check_live_sources()
        await check_channel_sources()
        result = check_stream_reliability_alerts()
        return (
            "Cricket Guru manual check completed.\n"
            f"Live match sources checked: {result.get('checked_sources', 0)}\n"
            "Country channel checks: completed\n"
            f"Alerts updated: {result.get('alerts_created_or_updated', 0)}\n"
            f"Alerts resolved: {result.get('alerts_resolved', 0)}"
        )
    action_map = {
        "/bot_start": ("bot_start", "Enable Automation Bot"),
        "/bot_stop": ("bot_stop", "Stop Automation Bot"),
        "/maintenance_on": ("maintenance_on", "Enable Maintenance Mode"),
        "/maintenance_off": ("maintenance_off", "Disable Maintenance Mode"),
    }
    if command in action_map:
        action, label = action_map[command]
        code = create_admin_confirmation(telegram_user_id, action)
        record_admin_audit(telegram_user_id, action, "requested", "confirmation issued")
        return (
            f"CONFIRMATION REQUIRED\n{label}\n"
            f"Send /confirm {code} within 90 seconds.\n"
            "This code is valid only for your Telegram User ID."
        )
    if command == "/ack":
        if len(parts) != 2 or len(parts[1]) > 180:
            return "Usage: /ack ALERT_ID"
        alert_id = parts[1].strip()
        code = create_admin_confirmation(telegram_user_id, "ack_alert", alert_id)
        record_admin_audit(telegram_user_id, "ack_alert", "requested", f"alert_id={alert_id}")
        return f"Confirm acknowledgement of alert {alert_id}: send /confirm {code} within 90 seconds."
    if command == "/confirm":
        if len(parts) != 2 or len(parts[1]) != 6:
            return "Usage: /confirm 6_CHARACTER_CODE"
        pending = consume_admin_confirmation(telegram_user_id, parts[1])
        if pending is None:
            record_admin_audit(telegram_user_id, "confirm", "rejected", "invalid, expired or wrong-user code")
            return "Confirmation failed: code invalid, expired, already used or belongs to another user."
        action = pending["action"]
        if action == "bot_start":
            set_setting("bot_enabled", "1")
            result = "Automation Bot ENABLED."
        elif action == "bot_stop":
            set_setting("bot_enabled", "0")
            result = "Automation Bot STOPPED. Telegram command polling remains available."
        elif action == "maintenance_on":
            set_setting("maintenance_mode", "1")
            result = "Maintenance Mode ENABLED. Automated monitoring cycles are paused."
        elif action == "maintenance_off":
            set_setting("maintenance_mode", "0")
            result = "Maintenance Mode DISABLED."
        elif action in {"channel_enable", "channel_disable"}:
            from .channels import db_connect as channel_db_connect, ensure_schema as ensure_channel_schema, now as channel_now
            ensure_channel_schema()
            enabled = 1 if action == "channel_enable" else 0
            with channel_db_connect() as db:
                cursor = db.execute(
                    "UPDATE channels SET enabled=?,updated_at=? WHERE channel_id=?",
                    (enabled, channel_now(), pending["payload"]),
                )
                if cursor.rowcount:
                    result = f"Channel {pending['payload']} {'enabled' if enabled else 'disabled'}."
                else:
                    result = f"Channel {pending['payload']} no longer exists; no change applied."
        elif action == "match_source_control":
            try:
                change=json.loads(pending["payload"])
                field=change["field"]
                if field not in {"approved","enabled","priority"}:
                    raise ValueError("unsupported source field")
                with connect() as db:
                    source=db.execute("SELECT approved,enabled,health,checked_at FROM stream_sources WHERE match_id=? AND source_id=?",
                                      (change["match_id"],change["source_id"])).fetchone()
                    if not source:
                        raise ValueError("exact match source missing")
                    if field=="approved" and change["value"]==1:
                        if not source["enabled"] or source["health"]!="healthy":
                            raise ValueError("source must be enabled and healthy before approval")
                        try:
                            checked_at=datetime.fromisoformat(source["checked_at"])
                            if checked_at.tzinfo is None:
                                checked_at=checked_at.replace(tzinfo=timezone.utc)
                            age=(datetime.now(timezone.utc)-checked_at.astimezone(timezone.utc)).total_seconds()
                        except (TypeError,ValueError):
                            age=999999
                        if age<0 or age>180:
                            raise ValueError("source health evidence is stale")
                    db.execute(f"UPDATE stream_sources SET {field}=?,updated_at=? WHERE match_id=? AND source_id=?",
                               (change["value"],utc_now(),change["match_id"],change["source_id"]))
                result=f"Source {change['source_id']} for match {change['match_id']} updated: {field}={change['value']}."
            except Exception:
                record_admin_audit(telegram_user_id,action,"rejected","source control rejected; exact match/health validation failed")
                return "Source control rejected; no change was applied. Verify exact match and source health."
        elif action == "match_add":
            try:
                model=MatchInput(**json.loads(pending["payload"]))
                finished_at=utc_now() if model.status=="finished" else None
                with connect() as db:
                    transition_at=utc_now()
                    started_at=model.started_at or (transition_at if model.status=="live" else None)
                    db.execute("INSERT INTO matches(id,title,sport,status,scheduled_at,started_at,finished_at,stream_url,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                               (model.id,model.title,model.sport,model.status,model.scheduled_at,started_at,finished_at,"",transition_at))
                result=f"Match {model.id} added as {model.status}."
            except Exception:
                record_admin_audit(telegram_user_id,action,"rejected","match validation or insert failed")
                return "Match creation rejected; no record was added."
        elif action == "match_edit":
            try:
                change=json.loads(pending["payload"])
                field=change["field"]
                allowed={"title","sport","status","scheduled_at"}
                if field not in allowed:
                    raise ValueError("unsupported field")
                value=change["value"]
                previous_status = None
                match_title = change["id"]
                transition_at = utc_now()
                with connect() as db:
                    row=db.execute("SELECT status,title,scheduled_at FROM matches WHERE id=?",(change["id"],)).fetchone()
                    if not row:
                        raise ValueError("match missing")
                    previous_status = row["status"]
                    previous_schedule = row["scheduled_at"]
                    match_title = row["title"]
                    if field=="status":
                        finished_at=transition_at if value=="finished" else None
                        started_at=transition_at if value=="live" and previous_status!="live" else None
                        db.execute("UPDATE matches SET status=?,started_at=CASE WHEN ? IN ('live','finished') THEN COALESCE(started_at,?) ELSE NULL END,finished_at=?,status_verified=0,verification_source='',verified_at=NULL,updated_at=? WHERE id=?",
                                   (value,value,started_at,finished_at,transition_at,change["id"]))
                    else:
                        db.execute(f"UPDATE matches SET {field}=?,updated_at=? WHERE id=?",(value,transition_at,change["id"]))
                if field == "status" and previous_status != value:
                    try:
                        from .notifications import publish_match_status_change
                        publish_match_status_change(change["id"], match_title, previous_status, value, transition_at)
                    except Exception:
                        record_event("WARNING", "match_status_notification_failed", change["id"])
                if field == "scheduled_at" and previous_schedule != value:
                    try:
                        from .notifications import publish_match_schedule_change
                        publish_match_schedule_change(change["id"], match_title, previous_schedule or "", value or "")
                    except Exception:
                        record_event("WARNING", "match_schedule_notification_failed", change["id"])
                result=f"Match {change['id']} updated: {field}."
            except Exception:
                record_admin_audit(telegram_user_id,action,"rejected","match edit rejected")
                return "Match edit rejected; no change was applied."
        elif action == "match_auto_live":
            try:
                change = json.loads(pending["payload"])
                match_id = str(change.get("match_id", ""))
                enabled = bool(change.get("enabled"))
                with connect() as db:
                    match = db.execute(
                        "SELECT status,scheduled_at FROM matches WHERE id=?", (match_id,)
                    ).fetchone()
                    if match is None:
                        raise ValueError("match missing")
                    if enabled and (match["status"] != "upcoming" or not match["scheduled_at"]):
                        raise ValueError("match is not scheduled upcoming")
                    from .streams import ensure_match_auto_live_schema
                    ensure_match_auto_live_schema(db)
                    db.execute("""
                        INSERT INTO match_auto_live(match_id,enabled,updated_at,last_error)
                        VALUES(?,?,?,'')
                        ON CONFLICT(match_id) DO UPDATE SET enabled=excluded.enabled,
                          updated_at=excluded.updated_at,last_error=''
                    """, (match_id, int(enabled), utc_now()))
                result = f"Scheduled Auto Live {'enabled' if enabled else 'disabled'} for exact match {match_id}."
            except Exception:
                record_admin_audit(telegram_user_id, action, "rejected", "Auto Live setting rejected")
                return "Auto Live setting rejected; no change was applied."
        elif action == "match_sources_batch":
            try:
                change = json.loads(pending["payload"])
                match_id = str(change.get("match_id", ""))
                sources = change.get("sources")
                if not match_id or not isinstance(sources, list) or not 1 <= len(sources) <= 8:
                    raise ValueError("invalid batch")
                from .streams import validate_public_url, ensure_feedback_schema
                prepared = []
                for item in sources:
                    if not isinstance(item, dict):
                        raise ValueError("invalid source")
                    url = str(item.get("url", ""))
                    source_id = str(item.get("source_id", ""))
                    label = str(item.get("label", "Unknown Provider"))
                    source_type = str(item.get("source_type", ""))
                    priority = int(item.get("priority", 100))
                    if (not source_id.startswith("tg_") or len(source_id) > 120
                            or not label or len(label) > 160
                            or source_type not in {"live", "preview"}
                            or not 1 <= priority <= 10000):
                        raise ValueError("invalid source metadata")
                    validate_public_url(url)
                    prepared.append((source_id, label, url, priority, source_type))
                added = 0
                duplicates = 0
                with connect() as db:
                    ensure_feedback_schema(db)
                    match = db.execute(
                        "SELECT id,title,status FROM matches WHERE id=? AND status IN ('upcoming','live')",
                        (match_id,),
                    ).fetchone()
                    if not match:
                        raise ValueError("match missing or inactive")
                    for source_id, label, url, priority, source_type in prepared:
                        exists = db.execute(
                            "SELECT 1 FROM stream_sources WHERE match_id=? AND (source_id=? OR url=?)",
                            (match_id, source_id, url),
                        ).fetchone()
                        if exists:
                            duplicates += 1
                            continue
                        db.execute("""INSERT INTO stream_sources
                                      (match_id,source_id,label,url,priority,approved,enabled,health,source_type,added_by,updated_at)
                                      VALUES(?,?,?,?,?,1,1,'pending',?,'telegram',?)""",
                                   (match_id, source_id, label, url, priority, source_type, utc_now()))
                        added += 1
                    db.execute(
                        "DELETE FROM telegram_match_link_sessions WHERE user_id=? AND match_id=?",
                        (telegram_user_id, match_id),
                    )
                result = (
                    f"{added}টি নতুন source {match['title']} [{match_id}]-এ যুক্ত ও Telegram confirmation দিয়ে "
                    f"approved/enabled করা হয়েছে; {duplicates}টি duplicate বাদ। "
                    "সব source-এর health এখন pending; Player-এ ব্যবহারের আগে server health probe প্রয়োজন।"
                )
            except Exception:
                record_admin_audit(telegram_user_id, action, "rejected",
                                   "batch source validation, match state or database insert failed")
                return "লিংক ব্যাচ যোগ করা যায়নি; নিরাপত্তা যাচাই/ম্যাচের অবস্থা/duplicate পরীক্ষা ব্যর্থ হয়েছে। কোনো আংশিক ব্যাচ যোগ করা হয়নি।"
        elif action == "match_delete":
            try:
                change = json.loads(pending["payload"])
                match_id = str(change.get("match_id", ""))
                with connect() as db:
                    match = db.execute(
                        "SELECT id,title,status FROM matches WHERE id=?", (match_id,)
                    ).fetchone()
                    if not match:
                        raise ValueError("match missing")
                    # Remove every match-scoped child record before deleting the
                    # parent. This includes sources, feedback, alerts and telemetry.
                    tables = db.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                    ).fetchall()
                    for table_row in tables:
                        table_name = str(table_row["name"])
                        if table_name == "matches":
                            continue
                        columns = {
                            col["name"] for col in db.execute(
                                f'PRAGMA table_info("{table_name.replace(chr(34), chr(34)*2)}")'
                            ).fetchall()
                        }
                        if "match_id" in columns:
                            safe_name = table_name.replace('"', '""')
                            db.execute(f'DELETE FROM "{safe_name}" WHERE match_id=?', (match_id,))
                    deleted = db.execute("DELETE FROM matches WHERE id=?", (match_id,)).rowcount
                    if deleted != 1:
                        raise ValueError("match delete did not affect one row")
                result = (
                    f"ম্যাচ {match['title']} [{match_id}] এবং এর সঙ্গে যুক্ত stream source, "
                    "feedback, alert ও match-specific records মুছে ফেলা হয়েছে।"
                )
            except Exception:
                record_admin_audit(telegram_user_id, action, "rejected",
                                   "match deletion failed or match no longer exists")
                return "ম্যাচ ডিলিট করা যায়নি; কোনো সফল ডিলিট নিশ্চিত করা যাচ্ছে না।"
        elif action == "match_source_add":
            try:
                from .streams import validate_public_url
                change=json.loads(pending["payload"])
                validate_public_url(change["url"])
                with connect() as db:
                    match=db.execute("SELECT id FROM matches WHERE id=?",(change["match_id"],)).fetchone()
                    if not match:
                        raise ValueError("exact match missing")
                    source_type = change.get("source_type", "live")
                    if source_type not in {"live", "preview"}:
                        raise ValueError("invalid source type")
                    duplicate=db.execute(
                        "SELECT 1 FROM stream_sources WHERE match_id=? AND source_id=?",
                        (change["match_id"],change["source_id"]),
                    ).fetchone()
                    if duplicate:
                        raise ValueError("source ID already exists for exact match")
                    db.execute("""INSERT INTO stream_sources
                                  (match_id,source_id,label,url,priority,approved,enabled,health,source_type,updated_at)
                                  VALUES(?,?,?,?,?,1,1,'pending',?,?)""",
                               (change["match_id"],change["source_id"],change["label"],change["url"],
                                change["priority"],source_type,utc_now()))
                result=(f"{source_type.upper()} source {change['source_id']} attached to match {change['match_id']}, "
                        "approved and enabled by your Telegram confirmation. Initial health probe is pending; "
                        "the source becomes playback-healthy after the server verifies it.")
            except Exception:
                record_admin_audit(telegram_user_id,action,"rejected","source validation or exact-match insert failed")
                return "Source attachment rejected; no source was added."
        elif action in {"channel_add", "channel_edit"}:
            from .channels import ChannelInput, ChannelPatch, db_connect as channel_db_connect, ensure_schema as ensure_channel_schema, now as channel_now, validate_public_url
            ensure_channel_schema()
            try:
                change = json.loads(pending["payload"])
                stamp = channel_now()
                if action == "channel_add":
                    model = ChannelInput(**change)
                    validate_public_url(model.stream_url)
                    for backup_url in model.backup_urls:
                        validate_public_url(backup_url)
                    with channel_db_connect() as db:
                        db.execute("""
                            INSERT INTO channels(channel_id,name,country,category,logo_url,stream_url,backup_urls,http_headers,source_headers,stream_type,enabled,created_at,updated_at)
                            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """, (model.channel_id,model.name,model.country,model.category,model.logo_url,model.stream_url,json.dumps(model.backup_urls),"{}","{}",model.stream_type,int(model.enabled),stamp,stamp))
                    result = f"Channel {model.channel_id} added with {len(model.backup_urls)} backup source(s)."
                else:
                    channel_id, field, value = change["channel_id"], change["field"], change["value"]
                    allowed = {"name","country","category","logo_url","stream_url","backup_urls","stream_type"}
                    if field not in allowed:
                        raise ValueError("Unsupported channel field")
                    model = ChannelPatch(**{field:value})
                    values = model.model_dump(exclude_unset=True)
                    if field in {"stream_url","logo_url"} and value:
                        validate_public_url(value)
                    if field == "backup_urls":
                        if len(value) > 9:
                            raise ValueError("At most nine backup URLs are allowed")
                        for backup_url in value:
                            validate_public_url(backup_url)
                        values["backup_urls"] = json.dumps(value)
                    if field in {"stream_url","backup_urls"}:
                        values["source_headers"] = "{}"
                    values["updated_at"] = stamp
                    with channel_db_connect() as db:
                        cursor = db.execute(f"UPDATE channels SET {','.join(f'{key}=?' for key in values)} WHERE channel_id=?",(*values.values(),channel_id))
                        if cursor.rowcount == 0:
                            raise ValueError("Channel no longer exists")
                    result = f"Channel {channel_id} updated: {field}."
            except Exception as exc:
                record_admin_audit(telegram_user_id, action, "rejected", type(exc).__name__)
                return "Channel change rejected; no update was applied. Check channel data and try again."
        elif action == "discovery_review":
            try:
                from .discovery import DiscoveryReviewInput, review_discovered_source
                change = json.loads(pending["payload"])
                discovery_id = str(change.get("discovery_id", ""))
                decision = str(change.get("decision", ""))
                if len(discovery_id) != 32 or any(ch not in "0123456789abcdef" for ch in discovery_id.lower()):
                    raise ValueError("invalid discovery ID")
                if decision not in {"accept", "reject"}:
                    raise ValueError("invalid discovery decision")
                authorization = _telegram_owner_authorization()
                if not authorization:
                    raise ValueError("Owner authorization is not configured")
                reviewed = review_discovered_source(
                    discovery_id,
                    DiscoveryReviewInput(decision=decision, note=str(change.get("note", ""))[:500]),
                    authorization=authorization,
                )
                result = (
                    f"Discovery candidate {discovery_id} {reviewed['status']}. "
                    "It remains outside the viewer stream registry; registration and stream approval are separate steps."
                )
            except Exception as exc:
                record_admin_audit(telegram_user_id, action, "rejected", type(exc).__name__)
                return "Discovery review rejected; no change was applied. Check candidate ID and current review status."
        elif action == "discovery_register":
            try:
                from .discovery import register_accepted_discovery_source
                change = json.loads(pending["payload"])
                discovery_id = str(change.get("discovery_id", ""))
                if len(discovery_id) != 32 or any(ch not in "0123456789abcdef" for ch in discovery_id.lower()):
                    raise ValueError("invalid discovery ID")
                authorization = _telegram_owner_authorization()
                if not authorization:
                    raise ValueError("Owner authorization is not configured")
                registered = register_accepted_discovery_source(
                    discovery_id, authorization=authorization,
                )
                result = (
                    f"Candidate registered for match {registered['match_id']} as source "
                    f"{registered['source_id']}. approved={registered['approved']}; "
                    f"health={registered['health']}; viewer_eligible={registered['viewer_eligible']}."
                )
            except Exception as exc:
                record_admin_audit(telegram_user_id, action, "rejected", type(exc).__name__)
                return "Discovery registration rejected; no source was registered. Candidate must be Owner-accepted and match must still be upcoming/live."
        elif action == "discovery_activate":
            try:
                from .discovery import activate_accepted_discovery_source
                change = json.loads(pending["payload"])
                discovery_id = str(change.get("discovery_id", ""))
                authorization = _telegram_owner_authorization()
                if not authorization:
                    raise ValueError("Owner authorization is not configured")
                activated = activate_accepted_discovery_source(
                    discovery_id, authorization=authorization,
                )
                result = (
                    f"Candidate activated for exact match {activated['match_id']} as "
                    f"{activated['source_id']}. Owner accepted: yes; approved: yes; "
                    f"health: pending server probe; Viewer eligible: no until probe passes."
                )
            except HTTPException as exc:
                record_admin_audit(telegram_user_id, action, "rejected", "activation validation failed")
                return f"Candidate activation rejected: {str(exc.detail)[:300]}"
            except Exception as exc:
                record_admin_audit(telegram_user_id, action, "rejected", type(exc).__name__)
                return "Candidate activation failed; no playback source was enabled."
        elif action == "ack_alert":
            from .streams import db_connect, ensure_feedback_schema
            with db_connect() as db:
                ensure_feedback_schema(db)
                cursor = db.execute("""
                    UPDATE stream_reliability_alerts
                    SET status='acknowledged',acknowledged_at=?,updated_at=?
                    WHERE alert_id=? AND status='open'
                """, (utc_now(), utc_now(), pending["payload"]))
                if cursor.rowcount:
                    result = f"Alert {pending['payload']} acknowledged."
                else:
                    row = db.execute(
                        "SELECT status FROM stream_reliability_alerts WHERE alert_id=?",
                        (pending["payload"],),
                    ).fetchone()
                    result = ("Alert is already acknowledged." if row and row["status"] == "acknowledged"
                              else "Alert not found or no longer open.")
        else:
            record_admin_audit(telegram_user_id, action, "rejected", "unknown action")
            return "Unknown pending action; no change was applied."
        record_admin_audit(telegram_user_id, action, "completed", result)
        return f"CONFIRMED\n{result}"
    if command == "/audit":
        rows = recent_admin_audit(8)
        if not rows:
            return "No Telegram admin actions recorded yet."
        lines = ["Recent Telegram Admin Audit"]
        for row in rows:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(row["created_at"]))
            lines.append(f"{stamp} | User {row['user_id']} | {row['action']} | {row['result']} | {row['details']}")
        return "\n".join(lines)[:3800]
    return "Unknown command. Send /help to see available commands."


_telegram_notification_dispatch_lock = asyncio.Lock()


def queue_worker_phase_recovery_alert(name: str, previous_error: str, phase_started_at: str) -> str | None:
    """Queue a deduplicated recovery notice in the shared persistent Telegram outbox."""
    from .streams import db_connect as stream_db_connect, ensure_feedback_schema

    phase = str(name)[:100]
    safe_error = str(previous_error)[:80]
    alert_id = hashlib.sha256(
        f"worker-phase-recovered:{phase}:{phase_started_at}".encode("utf-8")
    ).hexdigest()
    stamp = utc_now()
    payload = {
        "severity": "info",
        "title": "Worker Phase Recovered",
        "match_id": "BACKGROUND_WORKER",
        "source_id": phase,
        "details": {
            "message": (
                f"Worker phase {phase} has recovered and completed successfully. "
                f"Previous error: {safe_error}. No manual retry is currently required."
            )
        },
        "recommendations": [],
    }
    with stream_db_connect() as db:
        ensure_feedback_schema(db)
        cursor = db.execute(
            """INSERT OR IGNORE INTO telegram_notification_outbox
               (alert_id,payload_json,attempts,next_attempt_at,created_at)
               VALUES(?,?,0,?,?)""",
            (alert_id, json.dumps(payload, ensure_ascii=False), stamp, stamp),
        )
    if cursor.rowcount:
        record_event("INFO", "worker_phase_recovery_alert_queued",
                     f"phase={phase};alert_id={alert_id}")
    return alert_id


def queue_worker_phase_failure_alert(name: str, error_type: str, phase_started_at: str) -> str | None:
    """Queue a deduplicated phase failure notice in the shared persistent Telegram outbox."""
    from .streams import db_connect as stream_db_connect, ensure_feedback_schema

    phase = str(name)[:100]
    safe_error = str(error_type)[:80]
    alert_id = hashlib.sha256(
        f"worker-phase-failed:{phase}:{phase_started_at}".encode("utf-8")
    ).hexdigest()
    stamp = utc_now()
    payload = {
        "severity": "error",
        "title": "Worker Phase Failed",
        "match_id": "BACKGROUND_WORKER",
        "source_id": phase,
        "details": {
            "message": (
                f"Worker phase {phase} failed with {safe_error}. "
                "The worker will continue independent phases; inspect Admin Panel Worker Activity."
            )
        },
        "recommendations": [],
    }
    with stream_db_connect() as db:
        ensure_feedback_schema(db)
        cursor = db.execute(
            """INSERT OR IGNORE INTO telegram_notification_outbox
               (alert_id,payload_json,attempts,next_attempt_at,created_at)
               VALUES(?,?,0,?,?)""",
            (alert_id, json.dumps(payload, ensure_ascii=False), stamp, stamp),
        )
    return alert_id


def queue_worker_phase_slow_alert(name: str, elapsed_seconds: int, phase_started_at: str) -> str | None:
    """Reuse the shared persistent Telegram outbox with a stable per-phase-run key."""
    from .streams import db_connect as stream_db_connect, ensure_feedback_schema

    phase = str(name)[:100]
    alert_id = hashlib.sha256(
        f"worker-phase-slow:{phase}:{phase_started_at}".encode("utf-8")
    ).hexdigest()
    stamp = utc_now()
    payload = {
        "severity": "warning",
        "title": "Worker Phase Slow Warning",
        "match_id": "BACKGROUND_WORKER",
        "source_id": phase,
        "details": {
            "message": (
                f"Phase {phase} has been running for {max(0, int(elapsed_seconds))} seconds. "
                f"Warning threshold: {WORKER_PHASE_SLOW_SECONDS} seconds. "
                "The operation has not been cancelled; inspect Admin Panel Worker Activity."
            )
        },
        "recommendations": [],
    }
    with stream_db_connect() as db:
        ensure_feedback_schema(db)
        cursor = db.execute(
            """INSERT OR IGNORE INTO telegram_notification_outbox
               (alert_id,payload_json,attempts,next_attempt_at,created_at)
               VALUES(?,?,0,?,?)""",
            (alert_id, json.dumps(payload, ensure_ascii=False), stamp, stamp),
        )
    if cursor.rowcount:
        record_event("WARNING", "worker_phase_slow_alert_queued",
                     f"phase={phase};alert_id={alert_id}")
    return alert_id


async def dispatch_worker_phase_alert_outbox() -> dict:
    """Serialize delivery through the existing retrying Telegram notification outbox."""
    async with _telegram_notification_dispatch_lock:
        return await asyncio.to_thread(dispatch_pending_telegram_notifications, limit=5)


async def deliver_worker_phase_slow_alert(alert_id: str) -> None:
    """Retry a queued Owner alert using the existing outbox backoff until sent or expired."""
    from .streams import db_connect as stream_db_connect, ensure_feedback_schema

    while True:
        try:
            await dispatch_worker_phase_alert_outbox()
            with stream_db_connect() as db:
                ensure_feedback_schema(db)
                row = db.execute(
                    """SELECT sent_at,created_at,next_attempt_at
                       FROM telegram_notification_outbox WHERE alert_id=?""",
                    (alert_id,),
                ).fetchone()
            if row is None or row["sent_at"]:
                return
            created = datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if (datetime.now(timezone.utc) - created.astimezone(timezone.utc)).total_seconds() >= 12 * 3600:
                return
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Worker slow-phase alert delivery failed: %s", type(exc).__name__)
            record_event(
                "WARNING", "worker_phase_slow_alert_delivery_failed",
                f"alert_id={alert_id};reason={type(exc).__name__}",
            )
            await asyncio.sleep(60)


def schedule_worker_phase_slow_alert(name: str, elapsed_seconds: int, phase_started_at: str) -> None:
    """Queue once, then retry asynchronously without blocking the monitored phase."""
    try:
        alert_id = queue_worker_phase_slow_alert(name, elapsed_seconds, phase_started_at)
        if not alert_id:
            return
        tasks = WORKER_STATE.setdefault("notification_tasks", {})
        existing = tasks.get(alert_id)
        if existing and not existing.done():
            return
        task = asyncio.create_task(deliver_worker_phase_slow_alert(alert_id))
    except Exception as exc:
        logger.warning("Worker slow-phase alert could not be queued: %s", type(exc).__name__)
        record_event(
            "WARNING", "worker_phase_slow_alert_queue_failed",
            f"phase={str(name)[:100]};reason={type(exc).__name__}",
        )
        return
    tasks[alert_id] = task

    def forget_completed(completed, key=alert_id):
        if tasks.get(key) is completed:
            tasks.pop(key, None)

    task.add_done_callback(forget_completed)


def mark_worker_phase_slow(name: str, elapsed_seconds: int) -> bool:
    """Mark a long-running phase degraded without cancelling potentially non-cancellable work."""
    if elapsed_seconds < WORKER_PHASE_SLOW_SECONDS:
        return False
    phase_errors = WORKER_STATE.setdefault("phase_errors", {})
    if name not in phase_errors:
        phase_errors[name] = "SlowPhaseWarning"
    record_event(
        "WARNING",
        "worker_phase_slow",
        f"phase={name};elapsed_seconds={max(0, int(elapsed_seconds))};"
        f"threshold_seconds={WORKER_PHASE_SLOW_SECONDS}",
    )
    return True


async def run_worker_phase(name: str, operation):
    """Run one bounded worker phase while keeping its heartbeat fresh."""
    started = time.monotonic()
    phase_started_at = utc_now()
    WORKER_STATE["current_phase"] = name
    WORKER_STATE["heartbeat_at"] = utc_now()
    task = asyncio.ensure_future(operation)
    slow_warning_recorded = False
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=15)
            if done:
                result = task.result()
                previous_error = WORKER_STATE.get("phase_errors", {}).pop(name, None)
                if previous_error is not None:
                    record_event(
                        "INFO",
                        "worker_phase_recovered",
                        f"phase={name};previous_error={previous_error}",
                    )
                    try:
                        queue_worker_phase_recovery_alert(name, previous_error, phase_started_at)
                    except Exception as exc:
                        logger.warning("Worker recovery alert could not be queued: %s", type(exc).__name__)
                        record_event(
                            "WARNING", "worker_phase_recovery_alert_queue_failed",
                            f"phase={str(name)[:100]};reason={type(exc).__name__}",
                        )
                return result
            WORKER_STATE["heartbeat_at"] = utc_now()
            elapsed_seconds = int(time.monotonic() - started)
            if not slow_warning_recorded and elapsed_seconds >= WORKER_PHASE_SLOW_SECONDS:
                if mark_worker_phase_slow(name, elapsed_seconds):
                    schedule_worker_phase_slow_alert(name, elapsed_seconds, phase_started_at)
                slow_warning_recorded = True
    except Exception as exc:
        WORKER_STATE.setdefault("phase_errors", {})[name] = type(exc).__name__
        try:
            queue_worker_phase_failure_alert(name, type(exc).__name__, phase_started_at)
        except Exception as alert_exc:
            logger.warning("Worker failure alert could not be queued: %s", type(alert_exc).__name__)
            record_event(
                "WARNING", "worker_phase_failure_alert_queue_failed",
                f"phase={str(name)[:100]};reason={type(alert_exc).__name__}",
            )
        raise
    finally:
        if not task.done():
            task.cancel()
        duration = int((time.monotonic() - started) * 1000)
        durations = WORKER_STATE.setdefault("phase_durations_ms", {})
        durations[name] = duration
        if len(durations) > 20:
            for old_name in list(durations)[:-20]:
                durations.pop(old_name, None)
        WORKER_STATE["last_phase"] = name
        WORKER_STATE["last_phase_duration_ms"] = duration
        record_event("INFO", "worker_phase_duration",
                     f"phase={name};duration_ms={duration}")
        if WORKER_STATE.get("cycle_timing_active") is True:
            WORKER_STATE["cycle_phase_duration_ms"] = (
                int(WORKER_STATE.get("cycle_phase_duration_ms", 0)) + duration
            )
        WORKER_STATE["current_phase"] = None
        WORKER_STATE["heartbeat_at"] = utc_now()


def dispatch_kickoff_reminders(now: datetime | None = None) -> dict:
    """Dispatch 30m/5m viewer reminders from the server worker, independent of app state."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    with connect() as db:
        rows = db.execute(
            "SELECT id,title,scheduled_at FROM matches "
            "WHERE status='upcoming' AND scheduled_at IS NOT NULL "
            "ORDER BY scheduled_at LIMIT 500"
        ).fetchall()
    published = failed = examined = 0
    from .notifications import publish_kickoff_reminder
    window = max(30, min(WORKER_INTERVAL * 2, 600))
    for row in rows:
        examined += 1
        for minutes in (30, 5):
            try:
                result = publish_kickoff_reminder(
                    row["id"], row["title"], row["scheduled_at"], minutes,
                    now=current, window_seconds=window,
                )
                if result.get("published"):
                    published += 1
            except Exception:
                failed += 1
                record_event("WARNING", "kickoff_reminder_failed", f"{row['id']};offset={minutes}")
    return {"matches_examined": examined, "reminders_published": published, "failed": failed}

 
def restore_worker_phase_errors() -> dict[str, str]:
    """Restore unresolved phase errors from the persistent event log (12h retention)."""
    restored: dict[str, str] = {}
    latest: set[str] = set()
    restored_durations: dict[str, int] = {}
    latest_durations: set[str] = set()
    with connect() as db:
        rows = db.execute(
            "SELECT event,details FROM events "
            "WHERE event IN ('worker_phase_failed','worker_phase_slow','worker_phase_recovered') "
            "ORDER BY id DESC LIMIT 2000"
        ).fetchall()
        duration_rows = db.execute(
            "SELECT details FROM events WHERE event='worker_phase_duration' "
            "ORDER BY id DESC LIMIT 2000"
        ).fetchall()
    for row in duration_rows:
        fields = {}
        for part in str(row["details"] or "").split(";"):
            if "=" in part:
                key, value = part.split("=", 1)
                fields[key.strip()] = value.strip()
        phase = fields.get("phase", "")
        raw_duration = fields.get("duration_ms", "")
        if not phase or phase in latest_durations:
            continue
        latest_durations.add(phase)
        if raw_duration.isdigit():
            restored_durations[phase] = min(int(raw_duration), 86400000)
        if len(restored_durations) >= 20:
            break
    WORKER_STATE["phase_durations_ms"] = restored_durations
    if restored_durations:
        last_phase = next(iter(restored_durations))
        WORKER_STATE["last_phase"] = last_phase
        WORKER_STATE["last_phase_duration_ms"] = restored_durations[last_phase]
    for row in rows:
        fields = {}
        for part in str(row["details"] or "").split(";"):
            if "=" in part:
                key, value = part.split("=", 1)
                fields[key.strip()] = value.strip()
        phase = fields.get("phase", "")
        if not phase or phase in latest:
            continue
        latest.add(phase)
        if row["event"] == "worker_phase_failed":
            error_type = fields.get("error", "UnknownError")
            if error_type.replace("_", "").isalnum():
                restored[phase] = error_type[:80]
        elif row["event"] == "worker_phase_slow":
            restored[phase] = "SlowPhaseWarning"
    WORKER_STATE["phase_errors"] = restored
    if restored:
        WORKER_STATE["last_error"] = "phase_error"
    return restored


async def run_worker_phase_resilient(name: str, operation, fallback=None):
    """Run an independent worker phase without preventing later phases from running."""
    try:
        return await run_worker_phase(name, operation)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.exception("Worker phase %s failed; continuing remaining phases", name)
        record_event(
            "ERROR",
            "worker_phase_failed",
            f"phase={name};error={type(exc).__name__}",
        )
        return fallback


async def run_database_backup_phase():
    """Run the daily backup while preserving its legacy event and shared phase diagnostics."""
    try:
        return await asyncio.to_thread(maybe_create_daily_database_backup)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("Automatic daily database backup failed")
        record_event("ERROR", "database_backup_failed", "Automatic daily backup failed")
        queue_backup_failure_alert("daily", "BackupCreationFailed", "local_snapshot")
        raise


async def worker_loop() -> None:
    logger.info("CRICKET_GURU automation worker started")
    WORKER_STATE["running"] = True
    WORKER_STATE["started_at"] = utc_now()
    WORKER_STATE["heartbeat_at"] = utc_now()
    record_event("INFO", "worker_started", "Background automation worker is running")
    try:
        while True:
            WORKER_STATE["heartbeat_at"] = utc_now()
            try:
                # Retention cleanup must continue even if automation is stopped
                # or maintenance mode is enabled.
                await run_worker_phase_resilient('retention_cleanup', automation_cycle())
                # Poll Telegram before slower sports-provider phases so Owner commands
                # receive prompt replies even when automation providers are slow.
                telegram_poll = await run_worker_phase_resilient(
                    'telegram_poll', poll_telegram_commands(handle_telegram_admin_command), {}
                )
                WORKER_STATE["telegram_commands_processed"] = telegram_poll.get("commands_processed", 0)
                logger.info(
                    "Telegram poll: polled=%s enabled=%s processed=%s error=%s",
                    telegram_poll.get("polled"),
                    telegram_poll.get("commands_enabled"),
                    telegram_poll.get("commands_processed", 0),
                    telegram_poll.get("error", "none"),
                )
                # Resume persistent Telegram outbox delivery after restarts, even
                # when sports automation is stopped or maintenance mode is active.
                await run_worker_phase_resilient(
                    'telegram_notification_delivery', dispatch_worker_phase_alert_outbox()
                )
                if get_setting("bot_enabled", "1") == "1" and get_setting("maintenance_mode", "0") != "1":
                    started = time.monotonic()
                    WORKER_STATE["cycle_started_at"] = utc_now()
                    WORKER_STATE["cycle_phase_duration_ms"] = 0
                    WORKER_STATE["cycle_timing_active"] = True
                    # Check exact-match Live sources and Auto Live before slower provider scans.
                    await run_worker_phase_resilient('live_source_health', check_live_sources())
                    auto_live_result = await run_worker_phase_resilient(
                        'scheduled_auto_live', asyncio.to_thread(run_scheduled_match_live_transitions), {}
                    )
                    if auto_live_result.get("transitioned") or auto_live_result.get("waiting_for_source") or auto_live_result.get("expired"):
                        record_event(
                            "INFO", "scheduled_match_auto_live_cycle",
                            "examined={};transitioned={};waiting={};expired={}".format(
                                auto_live_result.get("examined", 0),
                                auto_live_result.get("transitioned", 0),
                                auto_live_result.get("waiting_for_source", 0),
                                auto_live_result.get("expired", 0),
                            ),
                        )
                    # Import fixtures from the Owner-configured trusted data provider.
                    fixture_result = await run_worker_phase_resilient(
                        'fixture_provider_sync', sync_fixtures(), {}
                    )
                    if fixture_result.get('inserted') or fixture_result.get('rejected'):
                        record_event('INFO', 'fixture_provider_sync_cycle',
                            'fetched={};inserted={};duplicates={};rejected={}'.format(
                                fixture_result.get('fetched', 0), fixture_result.get('inserted', 0),
                                fixture_result.get('duplicates', 0), fixture_result.get('rejected', 0)))
                    # Fetch only Owner-configured public M3U/JSON sports feeds.
                    # Candidates enter the pending queue; none become player-eligible.
                    from .provider_feeds import discover_from_configured_feeds
                    discovery_result = await run_worker_phase_resilient(
                        'configured_feed_discovery', discover_from_configured_feeds(), {}
                    )
                    if discovery_result.get("submitted") or discovery_result.get("rejected"):
                        record_event(
                            "INFO", "configured_source_discovery_cycle",
                            "feeds={};submitted={};rejected={}".format(
                                discovery_result.get("feeds_checked", 0),
                                discovery_result.get("submitted", 0),
                                discovery_result.get("rejected", 0),
                            ),
                        )
                    # Broad web search is an optional provider adapter. Results remain
                    # Pending and are never registered or published automatically.
                    from .web_search_discovery import discover_web_candidates
                    web_discovery_result = await run_worker_phase_resilient(
                        'web_search_discovery', discover_web_candidates(), {}
                    )
                    if web_discovery_result.get("submitted") or web_discovery_result.get("rejected"):
                        record_event(
                            "INFO", "web_search_discovery_cycle",
                            "matches={};results={};submitted={};rejected={}".format(
                                web_discovery_result.get("matches_checked", 0),
                                web_discovery_result.get("results_seen", 0),
                                web_discovery_result.get("submitted", 0),
                                web_discovery_result.get("rejected", 0),
                            ),
                        )
                    # Automatically test pending stream candidates for a valid manifest
                    # and referenced media. This is technical triage only: it never approves
                    # rights, registers sources, or makes candidates Viewer-eligible.
                    from .source_orchestrator import probe_pending_sources
                    probe_result = await run_worker_phase_resilient(
                        'discovered_source_technical_triage', probe_pending_sources(), {}
                    )
                    if probe_result.get("checked") or probe_result.get("failed"):
                        record_event(
                            "INFO", "discovered_source_technical_triage_cycle",
                            "checked={};healthy={};unhealthy={};failed={}".format(
                                probe_result.get("checked", 0),
                                probe_result.get("healthy", 0),
                                probe_result.get("unhealthy", 0),
                                probe_result.get("failed", 0),
                            ),
                        )
                    # Run the existing trusted finished-match verifier. Its own
                    # verification_checked_at gate enforces the configured retry interval.
                    await run_worker_phase_resilient(
                        'finished_match_verification', verify_pending_matches()
                    )
                    # Poll the server-configured trusted score provider. It is
                    # disabled until HTTPS endpoint/credentials are configured.
                    controller_owns_status = os.getenv(
                        "CRICKET_GURU_MATCH_CONTROLLER_ENABLED", "0"
                    ).strip().lower() in {"1", "true", "yes", "on"}
                    score_result = await run_worker_phase_resilient(
                        'live_score_sync',
                        sync_live_scores(include_status=not controller_owns_status), {}
                    )
                    if score_result.get('updated') or score_result.get('rejected'):
                        record_event(
                            'INFO', 'live_score_sync_cycle',
                            'checked={};updated={};rejected={}'.format(
                                score_result.get('matches_checked', 0),
                                score_result.get('updated', 0),
                                score_result.get('rejected', 0),
                            ),
                        )
                    readiness = await run_worker_phase_resilient('pre_match_readiness', asyncio.to_thread(monitor_pre_match_readiness), {})
                    if readiness.get('matches_examined'):
                        record_event(
                            'INFO', 'pre_match_readiness_cycle',
                            f"matches={readiness['matches_examined']};alerts={readiness['alerts_queued']}",
                        )
                    await run_worker_phase_resilient('stream_reliability_alerts', asyncio.to_thread(check_stream_reliability_alerts), {})
                    await run_worker_phase_resilient('channel_health', check_channel_sources())
                    WORKER_STATE["cycle_count"] += 1
                    WORKER_STATE["last_cycle_at"] = utc_now()
                    WORKER_STATE["last_cycle_duration_ms"] = int((time.monotonic() - started) * 1000)
                    timing = worker_cycle_timing_diagnostic(
                        WORKER_STATE["last_cycle_duration_ms"],
                        WORKER_STATE.get("cycle_phase_duration_ms", 0),
                    )
                    WORKER_STATE["last_cycle_phase_duration_ms"] = timing["phase_duration_ms"]
                    WORKER_STATE["last_cycle_unaccounted_ms"] = timing["unaccounted_ms"]
                    WORKER_STATE["last_cycle_timing_anomaly"] = timing["anomaly"]
                    WORKER_STATE["cycle_timing_active"] = False
                    WORKER_STATE["last_error"] = "phase_error" if WORKER_STATE.get("phase_errors") else None
                    record_event("INFO", "worker_cycle_completed",
                                 f"cycle={WORKER_STATE['cycle_count']};duration_ms={timing['cycle_duration_ms']};"
                                 f"phase_duration_ms={timing['phase_duration_ms']};"
                                 f"unaccounted_ms={timing['unaccounted_ms']}")
                    if timing["anomaly"]:
                        record_event(
                            "WARNING", "worker_cycle_timing_anomaly",
                            f"cycle={WORKER_STATE['cycle_count']};unaccounted_ms={timing['unaccounted_ms']};"
                            f"threshold_ms={timing['threshold_ms']}",
                        )
                else:
                    WORKER_STATE["cycle_started_at"] = None
                kickoff_result = await run_worker_phase_resilient(
                    'kickoff_reminders', asyncio.to_thread(dispatch_kickoff_reminders), {}
                )
                if kickoff_result.get("reminders_published") or kickoff_result.get("failed"):
                    record_event(
                        "INFO", "kickoff_reminder_cycle",
                        f"examined={kickoff_result.get('matches_examined', 0)};"
                        f"published={kickoff_result.get('reminders_published', 0)};"
                        f"failed={kickoff_result.get('failed', 0)}",
                    )
                await run_worker_phase_resilient(
                    'database_backup', run_database_backup_phase()
                )
                # Daily reporting is independent of the Automation Bot toggle, but still
                # requires this server worker process to be running.
                readiness_delivery = await run_worker_phase_resilient('pre_match_alert_delivery', asyncio.to_thread(dispatch_pre_match_readiness_alerts), {})
                if readiness_delivery.get('sent') or readiness_delivery.get('failed'):
                    record_event('INFO', 'pre_match_readiness_telegram_delivery',
                                 f"sent={readiness_delivery.get('sent', 0)};failed={readiness_delivery.get('failed', 0)}")
                daily_report_queue = await run_worker_phase_resilient('daily_report_queue', asyncio.to_thread(queue_daily_telegram_recovery_report), {})
                daily_report_delivery = await run_worker_phase_resilient('daily_report_delivery', asyncio.to_thread(dispatch_pending_telegram_daily_reports), {})
                if daily_report_queue.get("queued") or daily_report_delivery.get("telegram_daily_reports_sent"):
                    record_event("INFO", "telegram_daily_recovery_report",
                                 f"queued={daily_report_queue.get('queued')};sent={daily_report_delivery.get('telegram_daily_reports_sent', 0)}")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                WORKER_STATE["last_error"] = type(exc).__name__
                logger.exception("Automation cycle failed")
                record_event("ERROR", "automation_cycle_failed", "See server log for details")
            await asyncio.sleep(WORKER_INTERVAL)
    finally:
        WORKER_STATE["running"] = False
        WORKER_STATE["cycle_started_at"] = None
        record_event("WARNING", "worker_stopped", "Background automation worker stopped")


async def worker_supervisor() -> None:
    """Restart a crashed worker task with bounded exponential backoff."""
    delay_seconds = 5
    while True:
        task = asyncio.create_task(worker_loop())
        try:
            await task
        except asyncio.CancelledError:
            if not task.done():
                task.cancel()
            raise
        except Exception:
            logger.exception("Automation worker task terminated unexpectedly")
        WORKER_STATE["restart_count"] += 1
        WORKER_STATE["last_error"] = WORKER_STATE["last_error"] or "worker_task_terminated"
        record_event(
            "ERROR", "worker_supervisor_restart",
            f"restart={WORKER_STATE['restart_count']};backoff_seconds={delay_seconds}",
        )
        await asyncio.sleep(delay_seconds)
        delay_seconds = min(delay_seconds * 2, 60)


def worker_health_snapshot(now: datetime | None = None) -> dict:
    """Return process-local worker health without exposing exception messages."""
    now = now or datetime.now(timezone.utc)
    heartbeat_age = None
    heartbeat = WORKER_STATE.get("heartbeat_at")
    if heartbeat:
        try:
            parsed = datetime.fromisoformat(str(heartbeat).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            heartbeat_age = max(0, int((now - parsed.astimezone(timezone.utc)).total_seconds()))
        except (TypeError, ValueError):
            heartbeat_age = None
    stale_after = max(90, WORKER_INTERVAL * 3)
    if not WORKER_STATE["running"]:
        health = "stopped"
    elif heartbeat_age is None or heartbeat_age > stale_after:
        health = "stale"
    elif WORKER_STATE.get("last_error") or WORKER_STATE.get("phase_errors"):
        health = "degraded"
    else:
        health = "healthy"
    return {
        "health": health,
        "running": bool(WORKER_STATE["running"]),
        "heartbeat_at": heartbeat,
        "heartbeat_age_seconds": heartbeat_age,
        "stale_after_seconds": stale_after,
        "restart_count": int(WORKER_STATE.get("restart_count", 0)),
        "started_at": WORKER_STATE.get("started_at"),
        "current_phase": WORKER_STATE.get("current_phase"),
        "last_phase": WORKER_STATE.get("last_phase"),
        "last_phase_duration_ms": WORKER_STATE.get("last_phase_duration_ms"),
        "last_cycle_phase_duration_ms": WORKER_STATE.get("last_cycle_phase_duration_ms"),
        "last_cycle_unaccounted_ms": WORKER_STATE.get("last_cycle_unaccounted_ms"),
        "last_cycle_timing_anomaly": bool(WORKER_STATE.get("last_cycle_timing_anomaly")),
        "phase_durations_ms": dict(WORKER_STATE.get("phase_durations_ms", {})),
        "phase_errors": dict(WORKER_STATE.get("phase_errors", {})),
    }


@asynccontextmanager
async def lifespan(app: FastAPI):
    initialize_database()
    restore_worker_phase_errors()
    supervisor_task = asyncio.create_task(worker_supervisor())
    # Match Controller shares the existing Admin Telegram bot credentials and chat.
    # The existing Admin worker remains the sole Telegram getUpdates poller.
    from .match_controller import run_forever as run_match_controller
    match_controller_task = asyncio.create_task(run_match_controller())
    app.state.worker_supervisor_task = supervisor_task
    app.state.match_controller_task = match_controller_task
    record_event("INFO", "server_started", "Automation service initialized")
    try:
        yield
    finally:
        for task in (supervisor_task, match_controller_task):
            task.cancel()
        for task in (supervisor_task, match_controller_task):
            try:
                await task
            except asyncio.CancelledError:
                pass
        record_event("INFO", "server_stopped", "Automation service stopped")


app = FastAPI(title="Cricket Guru Automation API", version="0.2.0", lifespan=lifespan)
app.include_router(streams_router)
app.include_router(channels_router)
app.include_router(xtream_router)
app.include_router(discovery_router)
app.include_router(provider_feeds_router)
app.include_router(sportapi_provider_router)
app.include_router(sportmonks_cricket_router)
app.include_router(fixture_provider_router)
app.include_router(partner_web_sources_router)
app.include_router(telegram_router)
app.include_router(ai_router)
app.include_router(sports_branding_router)
app.include_router(ai_conversations_router)
app.include_router(ai_developer_access_router)
app.include_router(ai_platform_router)
app.include_router(ai_action_approvals_router)
app.include_router(approvals_router)
app.include_router(notifications_router)

PUBLIC_INGESTION_LIMIT = max(10, min(int(os.getenv("CRICKET_GURU_PUBLIC_INGESTION_LIMIT_PER_MINUTE", "60")), 600))
PUBLIC_INGESTION_WINDOW_SECONDS = 60
PUBLIC_INGESTION_PATHS = {
    "/v1/analytics/events",
    "/v1/analytics/sessions/heartbeat",
    "/v1/analytics/sessions/end",
    "/v1/app-health/events",
}
MAX_API_BODY_BYTES = 64 * 1024
API_METRICS_MAX_ROUTES = 50
API_METRICS: dict[str, dict[str, float | int]] = {}
API_IN_FLIGHT: dict[str, int] = {}
API_EXPENSIVE_LIMITS = {
    "/v1/matches/{match_id}/streams/check-now": max(1, min(int(os.getenv("CRICKET_GURU_API_STREAM_CHECK_CONCURRENCY", "2")), 8)),
    "/v1/matches/{match_id}/verify-now": max(1, min(int(os.getenv("CRICKET_GURU_API_VERIFY_CONCURRENCY", "3")), 12)),
}
_PUBLIC_INGESTION_WINDOWS: dict[tuple[str, str], list[float]] = {}


def _public_ingestion_rate_limited(client_ip: str, path: str, now: float | None = None) -> tuple[bool, int]:
    current = time.time() if now is None else now
    key = (hashlib.sha256(client_ip.encode("utf-8", errors="ignore")).hexdigest(), path)
    cutoff = current - PUBLIC_INGESTION_WINDOW_SECONDS
    attempts = [stamp for stamp in _PUBLIC_INGESTION_WINDOWS.get(key, []) if stamp > cutoff]
    if len(_PUBLIC_INGESTION_WINDOWS) > 10000:
        for old_key in list(_PUBLIC_INGESTION_WINDOWS)[:5000]:
            _PUBLIC_INGESTION_WINDOWS.pop(old_key, None)
    if len(attempts) >= PUBLIC_INGESTION_LIMIT:
        _PUBLIC_INGESTION_WINDOWS[key] = attempts
        return True, max(1, int(attempts[0] + PUBLIC_INGESTION_WINDOW_SECONDS - current))
    attempts.append(current)
    _PUBLIC_INGESTION_WINDOWS[key] = attempts
    return False, 0


def _api_metric_route(path: str) -> str:
    if path.startswith("/v1/matches/") and path.endswith("/streams/check-now"):
        return "/v1/matches/{match_id}/streams/check-now"
    if path.startswith("/v1/matches/") and path.endswith("/verify-now"):
        return "/v1/matches/{match_id}/verify-now"
    return path if len(path) <= 160 else path[:160]


def _try_acquire_api_slot(route: str) -> bool:
    limit = API_EXPENSIVE_LIMITS.get(route)
    if limit is None:
        return True
    active = API_IN_FLIGHT.get(route, 0)
    if active >= limit:
        return False
    API_IN_FLIGHT[route] = active + 1
    return True


def _release_api_slot(route: str) -> None:
    if route not in API_EXPENSIVE_LIMITS:
        return
    remaining = API_IN_FLIGHT.get(route, 1) - 1
    if remaining > 0:
        API_IN_FLIGHT[route] = remaining
    else:
        API_IN_FLIGHT.pop(route, None)


def _record_api_metric(route: str, status_code: int, duration_ms: float) -> None:
    if route not in API_METRICS and len(API_METRICS) >= API_METRICS_MAX_ROUTES:
        API_METRICS.pop(next(iter(API_METRICS)))
    metric = API_METRICS.setdefault(route, {
        "requests": 0, "errors": 0, "total_duration_ms": 0.0,
        "max_duration_ms": 0.0,
    })
    metric["requests"] = int(metric["requests"]) + 1
    metric["errors"] = int(metric["errors"]) + (1 if status_code >= 500 else 0)
    metric["total_duration_ms"] = float(metric["total_duration_ms"]) + duration_ms
    metric["max_duration_ms"] = max(float(metric["max_duration_ms"]), duration_ms)


@app.middleware("http")
async def security_headers_and_owner_rate_limit(request: Request, call_next):
    firebase_context = firebase_id_token_context.set(request.headers.get("x-firebase-id-token"))
    started = time.perf_counter()
    path = request.url.path
    route = _api_metric_route(path)
    client_ip = request.client.host if request.client else "unknown"
    content_length = request.headers.get("content-length", "")
    expensive_limit = API_EXPENSIVE_LIMITS.get(route)
    slot_acquired = _try_acquire_api_slot(route)
    if not slot_acquired:
        response = JSONResponse(
            status_code=429,
            content={"detail": "This operation is busy. Retry shortly."},
            headers={"Retry-After": "5"},
        )
    else:
        try:
            if path.startswith("/v1/") and content_length.isdigit() and int(content_length) > MAX_API_BODY_BYTES:
                response = JSONResponse(status_code=413, content={"detail": "API request body exceeds the 64 KiB limit."})
            elif path in PUBLIC_INGESTION_PATHS:
                limited, retry_after = _public_ingestion_rate_limited(client_ip, path)
                if limited:
                    response = JSONResponse(
                        status_code=429,
                        content={"detail": "Public telemetry submission limit reached."},
                        headers={"Retry-After": str(retry_after)},
                    )
                else:
                    response = await call_next(request)
            elif path.startswith("/v1/"):
                status = await asyncio.to_thread(owner_rate_limit_status, client_ip)
                if status["blocked"]:
                    response = JSONResponse(
                        status_code=429,
                        content={"detail": "Too many failed Owner authentication attempts. Try again later."},
                        headers={"Retry-After": str(status["retry_after"])},
                    )
                else:
                    response = await call_next(request)
                    if response.status_code == 401:
                        failure = await asyncio.to_thread(record_owner_auth_failure, client_ip)
                        if failure["blocked"]:
                            response = JSONResponse(
                                status_code=429,
                                content={"detail": "Too many failed Owner authentication attempts. Try again later."},
                                headers={"Retry-After": str(failure["retry_after"])},
                            )
                    elif response.status_code in (200, 201, 202, 204, 423):
                        try:
                            verify_owner(request.headers.get("authorization"))
                            await asyncio.to_thread(clear_owner_auth_failures, client_ip)
                        except HTTPException:
                            pass
            else:
                response = await call_next(request)
        finally:
            if expensive_limit is not None and slot_acquired:
                _release_api_slot(route)

    if path == "/v1/matches" and response.status_code == 200:
        response.headers["Cache-Control"] = "public, max-age=3"


    duration_ms = (time.perf_counter() - started) * 1000
    _record_api_metric(route, response.status_code, duration_ms)
    response.headers["X-Response-Time-Ms"] = f"{duration_ms:.2f}"
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if path.startswith("/v1/admin/") or path.startswith("/v1/security/"):
        response.headers["Cache-Control"] = "no-store"
    firebase_id_token_context.reset(firebase_context)
    return response


@app.get("/v1/admin/api-performance", dependencies=[Depends(require_admin)])
def admin_api_performance():
    """Owner-only in-memory endpoint latency and concurrency snapshot."""
    routes = []
    for route, metric in API_METRICS.items():
        requests = int(metric["requests"])
        total = float(metric["total_duration_ms"])
        routes.append({
            "route": route,
            "requests": requests,
            "server_errors": int(metric["errors"]),
            "average_duration_ms": round(total / max(1, requests), 2),
            "max_duration_ms": round(float(metric["max_duration_ms"]), 2),
            "in_flight": API_IN_FLIGHT.get(route, 0),
        })
    routes.sort(key=lambda item: (item["average_duration_ms"], item["requests"]), reverse=True)
    return {
        "checked_at": utc_now(),
        "tracked_routes": len(routes),
        "in_flight": sum(API_IN_FLIGHT.values()),
        "routes": routes[:API_METRICS_MAX_ROUTES],
        "scope": "process_local_since_restart",
        "note": "Metrics are bounded, in-memory diagnostics; they reset on restart and are not distributed or percentile latency measurements.",
    }


@app.get("/v1/admin/web-search-discovery", dependencies=[Depends(require_admin)])
def admin_web_search_discovery_status():
    from .web_search_discovery import web_search_discovery_status
    return web_search_discovery_status()


class AdminPasswordLoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=1024)


@app.post("/v1/admin/auth/login")
def admin_password_login(payload: AdminPasswordLoginRequest):
    if not verify_admin_login(payload.username, payload.password):
        raise HTTPException(status_code=401, detail="Username or password is incorrect")
    session = issue_admin_session(payload.username.strip())
    return {"access_token": session, "token_type": "Bearer", "expires_in": 28800}


@app.get("/v1/security/status")
def security_status(authorization: str | None = Header(default=None)):
    # Owner can inspect and recover security state even during Emergency Lock.
    verify_owner(authorization)
    return {"owner_only": True, "emergency_lock": emergency_lock_status()}


@app.post("/v1/security/emergency-lock")
def activate_emergency_lock(authorization: str | None = Header(default=None)):
    verify_owner(authorization)
    set_emergency_lock(True)
    record_event("CRITICAL", "emergency_lock_activated", "Owner activated global privileged-operation lock")
    return {"ok": True, "emergency_lock": True}


@app.post("/v1/security/emergency-unlock")
def deactivate_emergency_lock(authorization: str | None = Header(default=None)):
    # Unlock is deliberately owner-authenticated and remains available while locked.
    verify_owner(authorization)
    set_emergency_lock(False)
    record_event("WARNING", "emergency_lock_deactivated", "Owner deactivated global privileged-operation lock")
    return {"ok": True, "emergency_lock": False}


@app.get("/v1/admin/database/backup-health", dependencies=[Depends(require_admin)])
def admin_database_backup_health():
    now = datetime.now(timezone.utc)
    today = now.date()
    last_day = get_setting("last_automatic_backup_day", "")
    backup_dir = backup_directory()
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        local_files = sorted(
            backup_dir.glob("cricket_guru-*.sqlite3"),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
        latest_local = local_files[0] if local_files else None
        latest_local_data = ({
            "backup_id": latest_local.name,
            "size_bytes": latest_local.stat().st_size,
            "modified_at": datetime.fromtimestamp(
                latest_local.stat().st_mtime, timezone.utc
            ).isoformat(),
        } if latest_local else None)
    except OSError:
        local_files = []
        latest_local_data = None

    try:
        last_backup_date = date.fromisoformat(last_day) if last_day else None
    except ValueError:
        last_backup_date = None
    backup_completed_today = last_backup_date == today
    next_backup_date = today + timedelta(days=1) if backup_completed_today else today
    events = []
    with connect() as db:
        rows = db.execute(
            """
            SELECT level,event,details,created_at
            FROM events
            WHERE event IN (
                'database_backup_created',
                'database_backup_failed',
                'offsite_backup_upload_failed',
                'offsite_backup_recovery_drill_passed',
                'offsite_database_backup_restored'
            )
            ORDER BY id DESC LIMIT 20
            """
        ).fetchall()
        events = [dict(row) for row in rows]
    last_success = next(
        (item for item in events if item["event"] == "database_backup_created"),
        None,
    )
    last_failure = next(
        (item for item in events if item["event"] in {
            "database_backup_failed", "offsite_backup_upload_failed"
        }),
        None,
    )
    return {
        "checked_at": now.isoformat(),
        "schedule": "daily_utc",
        "schedule_timezone": "UTC",
        "backup_completed_today": backup_completed_today,
        "last_automatic_backup_day": last_day or None,
        "next_backup_due_at": datetime.combine(
            next_backup_date, datetime.min.time(), tzinfo=timezone.utc
        ).isoformat(),
        "next_run_note": (
            "Daily backup already completed; next due date is tomorrow UTC."
            if backup_completed_today else
            "Daily backup is due today UTC and runs on the next active worker cycle."
        ),
        "worker_interval_seconds": WORKER_INTERVAL,
        "local_backup_count": len(local_files),
        "latest_local_backup": latest_local_data,
        "last_successful_backup": last_success,
        "last_backup_failure": last_failure,
        "recent_backup_events": events,
    }


@app.get("/v1/admin/database/backup-alerts", dependencies=[Depends(require_admin)])
def admin_database_backup_alerts(status: str = "all", limit: int = 50):
    if status not in {"open", "acknowledged", "resolved", "all"}:
        raise HTTPException(status_code=400, detail="Unsupported backup alert status")
    bounded_limit = max(1, min(int(limit), 200))
    with connect() as db:
        if status == "all":
            rows = db.execute(
                """SELECT alert_id,backup_id,stage,error_type,status,created_at,
                          acknowledged_at,resolved_at,updated_at
                   FROM database_backup_alerts ORDER BY
                   CASE status WHEN 'open' THEN 0 WHEN 'acknowledged' THEN 1 ELSE 2 END,
                   updated_at DESC LIMIT ?""", (bounded_limit,)
            ).fetchall()
        else:
            rows = db.execute(
                """SELECT alert_id,backup_id,stage,error_type,status,created_at,
                          acknowledged_at,resolved_at,updated_at
                   FROM database_backup_alerts WHERE status=?
                   ORDER BY updated_at DESC LIMIT ?""", (status, bounded_limit)
            ).fetchall()
    return {"alerts": [dict(row) for row in rows], "count": len(rows), "status": status}


@app.get("/v1/admin/database/backup-alerts/{alert_id}/history",
         dependencies=[Depends(require_admin)])
def admin_database_backup_alert_history(alert_id: str):
    if not re.fullmatch(r"[a-f0-9]{64}", alert_id or ""):
        raise HTTPException(status_code=400, detail="Invalid backup alert ID")
    with connect() as db:
        exists = db.execute(
            "SELECT 1 FROM database_backup_alerts WHERE alert_id=?", (alert_id,)
        ).fetchone()
        if exists is None:
            raise HTTPException(status_code=404, detail="Backup alert not found")
        rows = db.execute(
            """SELECT action,actor,created_at FROM database_backup_alert_history
               WHERE alert_id=? ORDER BY id ASC""", (alert_id,)
        ).fetchall()
    return {"alert_id": alert_id, "history": [dict(row) for row in rows]}


@app.post("/v1/admin/database/backup-alerts/{alert_id}/acknowledge",
          dependencies=[Depends(require_admin)])
def admin_acknowledge_database_backup_alert(alert_id: str):
    if not re.fullmatch(r"[a-f0-9]{64}", alert_id or ""):
        raise HTTPException(status_code=400, detail="Invalid backup alert ID")
    stamp = utc_now()
    with connect() as db:
        cursor = db.execute(
            """UPDATE database_backup_alerts
               SET status='acknowledged',acknowledged_at=COALESCE(acknowledged_at,?),
                   updated_at=?
               WHERE alert_id=? AND status='open'""",
            (stamp, stamp, alert_id),
        )
        if cursor.rowcount:
            db.execute(
                """INSERT INTO database_backup_alert_history
                   (alert_id,action,actor,created_at)
                   VALUES(?,'acknowledged','admin_api',?)""", (alert_id, stamp)
            )
        row = db.execute(
            "SELECT status FROM database_backup_alerts WHERE alert_id=?", (alert_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Backup alert not found")
    if cursor.rowcount:
        record_event("INFO", "database_backup_alert_acknowledged", f"alert_id={alert_id}")
    return {"alert_id": alert_id, "status": row["status"], "changed": bool(cursor.rowcount)}


@app.post("/v1/admin/database/backup-alerts/{alert_id}/resolve",
          dependencies=[Depends(require_admin)])
def admin_resolve_database_backup_alert(alert_id: str):
    if not re.fullmatch(r"[a-f0-9]{64}", alert_id or ""):
        raise HTTPException(status_code=400, detail="Invalid backup alert ID")
    stamp = utc_now()
    with connect() as db:
        cursor = db.execute(
            """UPDATE database_backup_alerts
               SET status='resolved',resolved_at=?,updated_at=?
               WHERE alert_id=? AND status IN ('open','acknowledged')""",
            (stamp, stamp, alert_id),
        )
        if cursor.rowcount:
            db.execute(
                """INSERT INTO database_backup_alert_history
                   (alert_id,action,actor,created_at)
                   VALUES(?,'resolved','admin_api',?)""", (alert_id, stamp)
            )
        row = db.execute(
            "SELECT status FROM database_backup_alerts WHERE alert_id=?", (alert_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Backup alert not found")
    if cursor.rowcount:
        record_event("INFO", "database_backup_alert_resolved", f"alert_id={alert_id}")
    return {"alert_id": alert_id, "status": row["status"], "changed": bool(cursor.rowcount)}


@app.get("/v1/admin/database/backups", dependencies=[Depends(require_admin)])
def admin_database_backups(limit: int = 20):
    return list_database_backups(limit)


@app.post("/v1/admin/database/backups", dependencies=[Depends(require_admin)])
def admin_create_database_backup():
    try:
        result = create_database_backup()
    except (OSError, sqlite3.Error) as exc:
        logger.exception("Manual database backup failed")
        queue_backup_failure_alert("manual", type(exc).__name__, "local_snapshot")
        raise HTTPException(status_code=500, detail="Database backup failed") from exc
    record_event("INFO", "database_backup_created", f"id={result['backup_id']};manual=true")
    return result


@app.get("/v1/admin/database/offsite-backups", dependencies=[Depends(require_admin)])
def admin_list_offsite_database_backups(limit: int = 50):
    try:
        return list_encrypted_offsite_backups(limit)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Off-site backup listing failed")
        raise HTTPException(status_code=502, detail="Off-site backup listing failed") from exc


@app.post("/v1/admin/database/verify-offsite", dependencies=[Depends(require_admin)])
def admin_verify_offsite_database_backup(payload: dict):
    backup_id = payload.get("backup_id", "") if isinstance(payload, dict) else ""
    try:
        return verify_encrypted_offsite_backup(str(backup_id))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid off-site backup identifier or size") from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Off-site backup not found") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Off-site backup recovery drill failed")
        queue_backup_failure_alert(str(backup_id), type(exc).__name__, "recovery_drill")
        raise HTTPException(status_code=502, detail="Off-site backup recovery verification failed") from exc


@app.post("/v1/admin/database/restore-offsite", dependencies=[Depends(require_admin)])
def admin_restore_offsite_database_backup(payload: dict):
    backup_id = payload.get("backup_id", "") if isinstance(payload, dict) else ""
    try:
        result = restore_encrypted_offsite_backup(str(backup_id))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid off-site backup identifier or size") from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Off-site backup not found") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Off-site database restore failed")
        raise HTTPException(status_code=500, detail="Off-site database restore failed") from exc
    record_event("WARNING", "offsite_database_backup_restored",
                 f"backup={result['restored_backup_id']};safety={result['pre_restore_backup_id']}")
    return result


@app.post("/v1/admin/database/verify-local",
          dependencies=[Depends(require_admin)])
def admin_verify_local_database_backup(payload: dict):
    backup_id = payload.get("backup_id", "") if isinstance(payload, dict) else ""
    try:
        snapshot = inspect_database_backup_snapshot(str(backup_id))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Backup not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid backup file") from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(status_code=422, detail="Backup inspection failed") from exc
    passed = snapshot["integrity"] == "ok" and snapshot["schema_valid"]
    record_event("INFO" if passed else "WARNING", "local_backup_verified",
                 f"backup={snapshot['backup_id']};passed={passed}")
    return {
        "backup_id": snapshot["backup_id"],
        "status": "verified" if passed else "failed",
        "integrity": snapshot["integrity"],
        "schema_valid": snapshot["schema_valid"],
        "missing_tables": snapshot["missing_tables"],
        "table_count": snapshot["table_count"],
        "live_database_changed": False,
        "checked_at": utc_now(),
    }


@app.post("/v1/admin/database/restore-preflight",
          dependencies=[Depends(require_admin)])
def admin_database_restore_preflight(payload: dict):
    backup_id = payload.get("backup_id", "") if isinstance(payload, dict) else ""
    if (not backup_id or Path(str(backup_id)).name != str(backup_id)
            or not str(backup_id).startswith("cricket_guru-")
            or not str(backup_id).endswith(".sqlite3")):
        raise HTTPException(status_code=422, detail="Invalid backup identifier")
    checks: list[dict] = []

    def add(name: str, passed: bool, detail: str) -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    try:
        snapshot = inspect_database_backup_snapshot(str(backup_id))
        source_integrity = snapshot["integrity"]
        add("selected_backup_integrity", source_integrity == "ok",
            "Selected snapshot passed SQLite integrity check." if source_integrity == "ok"
            else "Selected snapshot failed SQLite integrity check.")
        missing = snapshot["missing_tables"]
        add("minimum_schema", snapshot["schema_valid"],
            "Required core tables are present." if snapshot["schema_valid"]
            else "Missing required core tables: " + ", ".join(missing))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Backup not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid backup file") from exc
    except (OSError, sqlite3.Error) as exc:
        add("selected_backup_integrity", False,
            "Snapshot inspection failed: " + type(exc).__name__)
        add("minimum_schema", False, "Snapshot schema could not be inspected.")

    try:
        live_integrity = _sqlite_integrity(DB_PATH)
        add("live_database_integrity", live_integrity == "ok",
            "Current database passed integrity check." if live_integrity == "ok"
            else "Current database integrity check failed.")
    except (OSError, sqlite3.Error):
        add("live_database_integrity", False, "Current database could not be checked.")

    try:
        directory = backup_directory()
        directory.mkdir(parents=True, exist_ok=True)
        usage = shutil.disk_usage(directory)
        required_free = max(source_path.stat().st_size * 2, 16 * 1024 * 1024)
        add("backup_storage_capacity", usage.free >= required_free,
            f"Free bytes: {usage.free}; estimated minimum: {required_free}.")
        with tempfile.NamedTemporaryFile(prefix=".restore-preflight-", dir=directory):
            pass
        add("backup_storage_writable", True, "Backup directory is writable.")
    except OSError as exc:
        add("backup_storage_writable", False,
            "Backup storage check failed: " + type(exc).__name__)

    passed = all(item["passed"] for item in checks)
    record_event("INFO" if passed else "WARNING", "database_restore_preflight",
                 f"backup={backup_id};passed={passed};checks={len(checks)}")
    return {
        "backup_id": backup_id,
        "passed": passed,
        "checks": checks,
        "live_database_changed": False,
        "checked_at": utc_now(),
    }


@app.post("/v1/admin/database/restore", dependencies=[Depends(require_admin)])
def admin_restore_database_backup(payload: dict):
    backup_id = payload.get("backup_id", "") if isinstance(payload, dict) else ""
    try:
        result = restore_database_backup(str(backup_id))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid backup identifier") from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Backup not found") from exc
    except (OSError, sqlite3.Error) as exc:
        logger.exception("Database restore failed")
        raise HTTPException(status_code=500, detail="Database restore failed") from exc
    record_event("WARNING", "database_backup_restored",
                 f"backup={result['restored_backup_id']};safety={result['pre_restore_backup_id']}")
    return result


def production_readiness_report() -> dict:
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str, severity: str = "critical") -> None:
        checks.append({"name": name, "status": "ready" if ok else "needs_attention",
                       "severity": severity, "detail": detail})

    owner_secret = os.getenv("CRICKET_GURU_OWNER_TOKEN", "").strip() or os.getenv("CRICKET_GURU_ADMIN_TOKEN", "").strip()
    add("owner_credential", len(owner_secret) >= 32,
        "Owner credential is configured with at least 32 characters." if len(owner_secret) >= 32
        else "Set CRICKET_GURU_OWNER_TOKEN to a random secret of at least 32 characters.")

    encryption_key = os.getenv("CRICKET_GURU_CONFIG_ENCRYPTION_KEY", "").strip()
    encryption_key_ready = False
    try:
        Fernet(encryption_key.encode("ascii"))
        encryption_key_ready = True
    except (ValueError, UnicodeEncodeError):
        pass
    add("provider_encryption_key", encryption_key_ready,
        "Server-side provider encryption key is a valid Fernet key." if encryption_key_ready
        else "Set CRICKET_GURU_CONFIG_ENCRYPTION_KEY to a valid Fernet key; encrypted provider credentials cannot be used without it.")

    db_ok = DB_PATH.is_file()
    db_detail = "Database file exists."
    if db_ok:
        try:
            integrity = _sqlite_integrity(DB_PATH)
            db_ok = integrity == "ok"
            db_detail = "SQLite integrity check passed." if db_ok else "SQLite integrity check failed."
        except (OSError, sqlite3.Error):
            db_ok = False
            db_detail = "Database could not be checked."
    add("database_integrity", db_ok, db_detail)

    backup_dir = backup_directory()
    backup_writable = False
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        probe = backup_dir / ".cricket_guru-write-check"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        backup_writable = True
    except OSError:
        backup_writable = False
    add("backup_storage", backup_writable,
        "Backup directory is writable: " + str(backup_dir) if backup_writable
        else "Backup directory is not writable; configure persistent CRICKET_GURU_BACKUP_DIR.")

    redis_url = os.getenv("CRICKET_GURU_REDIS_URL", "").strip()
    if redis_url:
        redis_ready = False
        redis_client = None
        try:
            from redis import Redis
            redis_client = Redis.from_url(
                redis_url,
                socket_connect_timeout=3,
                socket_timeout=3,
                health_check_interval=30,
            )
            redis_ready = bool(redis_client.ping())
        except Exception:
            redis_ready = False
        finally:
            if redis_client is not None:
                try:
                    redis_client.close()
                except Exception:
                    pass
        add(
            "redis_coordination",
            redis_ready,
            "Configured Redis coordination service responded to PING."
            if redis_ready else
            "Configured Redis coordination service did not respond; multi-instance health checks cannot safely run.",
        )
    else:
        add(
            "redis_coordination",
            True,
            "Redis is not configured; process-local locking supports single-process mode only. Configure CRICKET_GURU_REDIS_URL before multi-instance deployment.",
            "info",
        )

    backups = sorted(backup_dir.glob("cricket_guru-*.sqlite3"), key=lambda item: item.stat().st_mtime, reverse=True) if backup_dir.exists() else []
    latest_age_hours = None
    if backups:
        latest_age_hours = max(0, int((time.time() - backups[0].stat().st_mtime) / 3600))
    backup_recent = latest_age_hours is not None and latest_age_hours <= 26
    add("recent_backup", backup_recent,
        f"Latest backup is {latest_age_hours} hours old." if latest_age_hours is not None
        else "No database backup found; create the first backup.", "warning")

    latest_backup_integrity = False
    latest_backup_detail = "No database backup found to validate."
    if backups:
        try:
            latest_backup_integrity = _sqlite_integrity(backups[0]) == "ok"
            latest_backup_detail = (
                "Latest backup passed SQLite integrity_check."
                if latest_backup_integrity else
                "Latest backup failed SQLite integrity_check; create and investigate a fresh backup."
            )
        except (OSError, sqlite3.Error):
            latest_backup_detail = "Latest backup could not be opened for integrity validation."
    add("latest_backup_integrity", latest_backup_integrity, latest_backup_detail, "critical")

    backup_separated = False
    backup_separation_detail = "Database and backup storage could not be compared."
    try:
        if DB_PATH.exists() and backup_dir.exists():
            same_filesystem = DB_PATH.stat().st_dev == backup_dir.stat().st_dev
            backup_separated = not same_filesystem
            backup_separation_detail = (
                "Backup directory is on a different filesystem from the live database."
                if backup_separated else
                "Backup directory is on the same filesystem as the live database; disk loss could destroy both."
            )
    except OSError:
        backup_separation_detail = "Filesystem separation could not be verified."
    add("backup_filesystem_separation", backup_separated, backup_separation_detail, "warning")

    offsite_ready, offsite_detail = offsite_backup_readiness()
    add("encrypted_offsite_backup", offsite_ready, offsite_detail, "warning")

    bucket_policy = offsite_bucket_retention_report()
    add("offsite_bucket_versioning", bucket_policy.get("versioning_enabled", False),
        "Object versioning is enabled." if bucket_policy.get("versioning_enabled")
        else "Object versioning is disabled or could not be verified.", "warning")
    retention_days = bucket_policy.get("lifecycle_retention_days")
    retention_ok = isinstance(retention_days, int) and retention_days >= bucket_policy["required_retention_days"]
    add("offsite_bucket_retention", retention_ok, bucket_policy["detail"], "warning")

    worker = worker_health_snapshot()
    add("automation_worker", worker["health"] == "healthy",
        "Worker heartbeat is healthy." if worker["health"] == "healthy"
        else "Worker health is " + worker["health"] + ".", "critical")

    telegram = telegram_status()
    telegram_ready = bool(telegram.get("configured", False)) if isinstance(telegram, dict) else False
    add("telegram_configuration", telegram_ready,
        "Telegram integration is configured." if telegram_ready
        else "Telegram configuration is missing; set the required bot token and owner chat settings.",
        "warning")

    failures = sum(1 for item in checks if item["status"] != "ready")
    return {
        "overall": "ready" if failures == 0 else "needs_attention",
        "checked_at": utc_now(),
        "ready_checks": len(checks) - failures,
        "total_checks": len(checks),
        "checks": checks,
        "notes": [
            "This is an application-level preflight, not a live external-provider connectivity test.",
            "Configure hosting process restart policy, HTTPS, persistent storage, and off-host encrypted backups separately.",
        ],
    }


@app.get("/v1/admin/production-readiness", dependencies=[Depends(require_admin)])
def admin_production_readiness():
    return production_readiness_report()


@app.get("/health")
def health():
    worker = worker_health_snapshot()
    return {
        "service": "cricket_guru-tv-automation",
        "status": "ok" if worker["health"] in {"healthy", "degraded"} else "degraded",
        "worker_health": worker["health"],
        # A cycle counter lets external smoke checks distinguish a live process
        # from a worker that has only emitted its startup heartbeat.
        "worker_cycle_count": int(WORKER_STATE.get("cycle_count", 0)),
        "bot_enabled": get_setting("bot_enabled", "1") == "1",
        "maintenance_mode": get_setting("maintenance_mode", "0") == "1",
        "uptime_seconds": int(time.time() - APP_STARTED),
        "checked_at": utc_now(),
    }


@app.get("/v1/bot/status", dependencies=[Depends(require_admin)])
def bot_status():
    with connect() as db:
        match_count = db.execute("SELECT COUNT(*) AS n FROM matches").fetchone()["n"]
        pending = db.execute(
            "SELECT COUNT(*) AS n FROM matches WHERE status='finished' AND status_verified=0"
        ).fetchone()["n"]
        recent_events = db.execute(
            "SELECT level,event,details,created_at FROM events ORDER BY id DESC LIMIT 20"
        ).fetchall()
    last_cycle_at = WORKER_STATE["last_cycle_at"]
    seconds_since_last_cycle = None
    if last_cycle_at:
        try:
            seconds_since_last_cycle = max(
                0, int((datetime.now(timezone.utc) -
                        datetime.fromisoformat(last_cycle_at)).total_seconds())
            )
        except ValueError:
            pass
    return {
        "enabled": get_setting("bot_enabled", "1") == "1",
        "maintenance_mode": get_setting("maintenance_mode", "0") == "1",
        "worker_running": WORKER_STATE["running"],
        "worker_health": worker_health_snapshot(),
        "worker_interval_seconds": WORKER_INTERVAL,
        "cycle_count": WORKER_STATE["cycle_count"],
        "cycle_started_at": WORKER_STATE["cycle_started_at"],
        "last_cycle_at": last_cycle_at,
        "last_cycle_duration_ms": WORKER_STATE["last_cycle_duration_ms"],
        "worker_phase": WORKER_STATE.get("current_phase"),
        "last_worker_phase": WORKER_STATE.get("last_phase"),
        "last_worker_phase_duration_ms": WORKER_STATE.get("last_phase_duration_ms"),
        "worker_phase_durations_ms": dict(WORKER_STATE.get("phase_durations_ms", {})),
        "seconds_since_last_cycle": seconds_since_last_cycle,
        "last_error": WORKER_STATE["last_error"],
        "telegram": telegram_status(),
        "telegram_commands_processed": WORKER_STATE.get("telegram_commands_processed", 0),
        "matches": match_count,
        "finished_waiting_for_verification": pending,
        "recent_events": [dict(row) for row in recent_events],
    }


@app.post("/v1/bot/control", dependencies=[Depends(require_admin)])
def bot_control(payload: BotControlInput):
    if payload.action == "start":
        set_setting("bot_enabled", "1")
    elif payload.action == "stop":
        set_setting("bot_enabled", "0")
    elif payload.action == "maintenance_on":
        set_setting("maintenance_mode", "1")
    else:
        set_setting("maintenance_mode", "0")
    record_event("INFO", "bot_control", payload.action)
    return {"ok": True, "action": payload.action}


@app.get("/v1/announcement")
def public_announcement():
    with connect() as db:
        rows = db.execute(
            "SELECT key,value FROM settings WHERE key IN "
            "('announcement_text','announcement_enabled','announcement_link')"
        ).fetchall()
    settings = {row["key"]: row["value"] for row in rows}
    return {
        "text": settings.get("announcement_text", ""),
        "enabled": settings.get("announcement_enabled", "0") == "1",
        "link_url": settings.get("announcement_link", ""),
    }


@app.put("/v1/announcement", dependencies=[Depends(require_admin)])
def update_announcement(payload: AnnouncementInput):
    link = payload.link_url.strip()
    if link:
        parsed = urlparse(link)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise HTTPException(status_code=422, detail="Announcement link must be HTTP or HTTPS")
    with connect() as db:
        db.executemany(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            [
                ("announcement_text", payload.text.strip()),
                ("announcement_enabled", "1" if payload.enabled else "0"),
                ("announcement_link", link),
            ],
        )
    record_event("INFO", "announcement_updated",
                 "enabled={};link={}".format(payload.enabled, bool(link)))
    return {"ok": True, "text": payload.text.strip(),
            "enabled": payload.enabled, "link_url": link}


@app.get("/v1/app-config")
def public_app_config():
    """Public, read-only dynamic app configuration; never returns secrets."""
    keys = ("app_name", "home_message", "maintenance_enabled", "maintenance_message", "copyright_text", "contact_email", "telegram_url", "update_url")
    with connect() as db:
        rows = db.execute(
            "SELECT key,value FROM settings WHERE key IN (?,?,?,?,?,?,?,?)", keys
        ).fetchall()
    settings = {row["key"]: row["value"] for row in rows}
    stored_app_name = settings.get("app_name", "Cricket Guru")
    return {
        "app_name": (
            "Cricket Guru" if stored_app_name.strip().casefold() in {"", "cricket_guru tv"}
            else stored_app_name
        ),
        "home_message": settings.get("home_message", ""),
        "maintenance_enabled": settings.get("maintenance_enabled", "0") == "1",
        "maintenance_message": settings.get("maintenance_message", ""),
        "copyright_text": settings.get("copyright_text", ""),
        "contact_email": settings.get("contact_email", "").strip() or os.getenv("CRICKET_GURU_CONTACT_EMAIL", "").strip(),
        "telegram_url": settings.get("telegram_url", ""),
        "update_url": settings.get("update_url", ""),
    }


@app.get("/v1/copyright")
def public_copyright():
    with connect() as db:
        row = db.execute("SELECT value FROM settings WHERE key='copyright_text'").fetchone()
    return {"text": row["value"] if row else ""}


@app.put("/v1/copyright", dependencies=[Depends(require_admin)])
def update_copyright(payload: CopyrightInput):
    text = payload.text
    with connect() as db:
        db.execute(
            "INSERT INTO settings(key,value) VALUES('copyright_text',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (text,),
        )
    record_event("INFO", "copyright_text_updated", f"characters={len(text)}")
    return {"ok": True, "text": text}


@app.put("/v1/app-config", dependencies=[Depends(require_admin)])
def update_app_config(payload: AppConfigInput):
    app_name = payload.app_name.strip()
    home_message = payload.home_message.strip()
    maintenance_message = payload.maintenance_message.strip()
    if not app_name:
        raise HTTPException(status_code=422, detail="App name cannot be blank")
    if payload.maintenance_enabled and not maintenance_message:
        raise HTTPException(status_code=422, detail="Maintenance message is required when maintenance notice is enabled")
    for field_name, value in (("telegram_url", payload.telegram_url), ("update_url", payload.update_url)):
        if value.strip():
            parsed = urlparse(value.strip())
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise HTTPException(status_code=422, detail=f"{field_name} must be a valid HTTP or HTTPS URL")
    if payload.contact_email.strip() and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", payload.contact_email.strip()):
        raise HTTPException(status_code=422, detail="Contact email is invalid")
    values = [
        ("app_name", app_name),
        ("home_message", home_message),
        ("maintenance_enabled", "1" if payload.maintenance_enabled else "0"),
        ("maintenance_message", maintenance_message),
        ("contact_email", payload.contact_email.strip()),
        ("telegram_url", payload.telegram_url.strip()),
        ("update_url", payload.update_url.strip()),
    ]
    with connect() as db:
        db.executemany(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            values,
        )
    record_event("INFO", "app_config_updated",
                 f"maintenance_enabled={payload.maintenance_enabled};home_message={bool(home_message)}")
    return {"ok": True, **public_app_config()}


_MATCH_CATALOGUE_CACHE: dict[tuple[str | None, int, int], tuple[float, dict]] = {}
_MATCH_CATALOGUE_CACHE_TTL_SECONDS = 2.0
_MATCH_CATALOGUE_CACHE_MAX_ENTRIES = 64


def _clear_match_catalogue_cache() -> None:
    _MATCH_CATALOGUE_CACHE.clear()


def _validate_score_provider_url(value: str) -> str:
    parsed = urlparse(value.strip())
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or
            parsed.password or parsed.query or parsed.fragment):
        raise HTTPException(status_code=422, detail="Provider endpoint must be a fixed HTTPS URL without credentials, query, or fragment")
    hostname = parsed.hostname.lower()
    if hostname in {"localhost", "localhost.localdomain"} or hostname.endswith(".localhost"):
        raise HTTPException(status_code=422, detail="Local provider endpoints are not allowed")
    try:
        import ipaddress
        address = ipaddress.ip_address(hostname)
        if not address.is_global:
            raise HTTPException(status_code=422, detail="Provider endpoint must use a public IP address")
    except ValueError:
        pass
    return value.strip().rstrip("/")


@app.get("/v1/admin/match-status-automation", dependencies=[Depends(require_admin)])
def get_match_status_automation():
    with connect() as db:
        rows = db.execute(
            "SELECT key,value FROM settings WHERE key IN "
            "('match_status_automation_enabled','match_status_sync_status')"
        ).fetchall()
    settings = {row["key"]: row["value"] for row in rows}
    try:
        sync_status = json.loads(settings.get("match_status_sync_status", "{}"))
    except (TypeError, ValueError):
        sync_status = {}
    return {
        "enabled": settings.get("match_status_automation_enabled", "0") == "1",
        "provider_enabled": load_provider_config(str(DB_PATH))["enabled"],
        "last_sync": sync_status,
    }


@app.put("/v1/admin/match-status-automation", dependencies=[Depends(require_admin)])
def update_match_status_automation(payload: MatchStatusAutomationInput):
    provider = load_provider_config(str(DB_PATH))
    if payload.enabled and (not provider["enabled"] or not provider["url"]):
        raise HTTPException(status_code=409,
            detail="Enable and configure the trusted HTTPS provider in Live Score Provider Configuration first.")
    with connect() as db:
        db.execute(
            "INSERT INTO settings(key,value) VALUES('match_status_automation_enabled',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            ("1" if payload.enabled else "0",),
        )
    record_event("INFO", "match_status_automation_updated",
                 f"enabled={payload.enabled}")
    return get_match_status_automation()


@app.get("/v1/admin/live-score-provider", dependencies=[Depends(require_admin)])
def get_live_score_provider_config():
    try:
        config = load_provider_config(str(DB_PATH))
        encryption_ready = bool(os.getenv("CRICKET_GURU_CONFIG_ENCRYPTION_KEY", "").strip())
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    with connect() as db:
        rows = db.execute(
            "SELECT key,value FROM settings WHERE key IN "
            "('live_score_provider_sync_status','live_score_provider_quality_status')"
        ).fetchall()
    settings = {row["key"]: row["value"] for row in rows}
    try:
        sync_status = json.loads(settings.get("live_score_provider_sync_status", "{}"))
    except (TypeError, ValueError):
        sync_status = {}
    try:
        quality_status = json.loads(settings.get("live_score_provider_quality_status", "{}"))
    except (TypeError, ValueError):
        quality_status = {}
    return {
        "endpoint_url": config["url"],
        "enabled": config["enabled"],
        "token_configured": config["token_configured"],
        "encryption_ready": encryption_ready,
        "sync_status": sync_status,
        "quality_status": quality_status,
    }


@app.put("/v1/admin/live-score-provider", dependencies=[Depends(require_admin)])
def update_live_score_provider_config(payload: LiveScoreProviderConfigInput):
    endpoint = _validate_score_provider_url(payload.endpoint_url)
    values = [
        ("live_score_provider_url", endpoint),
        ("live_score_provider_enabled", "1" if payload.enabled else "0"),
    ]
    if payload.access_token.strip():
        try:
            encrypted = encrypt_provider_token(payload.access_token.strip())
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc))
        values.append(("live_score_provider_token_enc", encrypted))
    elif payload.enabled:
        try:
            existing = load_provider_config(str(DB_PATH))
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc))
        if not existing["token_configured"]:
            raise HTTPException(status_code=422, detail="Enter a provider access token before enabling")
    with connect() as db:
        db.executemany(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            values,
        )
    record_event("INFO", "live_score_provider_config_updated",
                 f"enabled={payload.enabled};token_updated={bool(payload.access_token.strip())}")
    return get_live_score_provider_config()


@app.post("/v1/admin/live-score-provider/test", dependencies=[Depends(require_admin)])
async def test_live_score_provider_connection(payload: LiveScoreProviderTestInput):
    """Probe one current live match without saving settings or writing score data."""
    endpoint = _validate_score_provider_url(payload.endpoint_url)
    token = payload.access_token.strip()
    if not token:
        try:
            saved = load_provider_config(str(DB_PATH))
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc))
        if saved["url"] == endpoint:
            token = saved["token"]

    with connect() as db:
        match = db.execute(
            "SELECT id,title,sport FROM matches WHERE status='live' "
            "ORDER BY updated_at DESC LIMIT 1"
        ).fetchone()
    if match is None:
        raise HTTPException(
            status_code=409,
            detail="No current live match is available for a full provider contract test.",
        )

    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(8.0), follow_redirects=False, trust_env=False
        ) as client:
            response = await client.get(
                endpoint,
                params={"match_id": match["id"], "title": match["title"], "sport": match["sport"]},
                headers=headers,
            )
            elapsed_ms = int((time.monotonic() - started) * 1000)
            if response.status_code in {401, 403}:
                return {"success": False, "code": "provider_auth_failed",
                        "message": "Provider rejected the access token.", "http_status": response.status_code,
                        "latency_ms": elapsed_ms}
            if response.status_code < 200 or response.status_code >= 300:
                return {"success": False, "code": "provider_http_error",
                        "message": "Provider returned an unsuccessful HTTP status.",
                        "http_status": response.status_code, "latency_ms": elapsed_ms}
            if len(response.content) > 256_000:
                return {"success": False, "code": "provider_response_too_large",
                        "message": "Provider response exceeded the 256 KB safety limit.",
                        "latency_ms": elapsed_ms}
            try:
                normalized = normalize_live_score_payload(response.json(), match["id"])
            except (ValueError, TypeError):
                return {"success": False, "code": "provider_contract_invalid",
                        "message": "Provider responded, but the live-score response did not match the required contract.",
                        "latency_ms": elapsed_ms}
            return {
                "success": True,
                "code": "provider_connection_ok",
                "message": "HTTPS connection, authentication and live-score response contract verified.",
                "http_status": response.status_code,
                "latency_ms": elapsed_ms,
                "tested_match": match["title"],
                "provider_source": normalized["source"],
            }
    except httpx.TimeoutException:
        return {"success": False, "code": "provider_timeout",
                "message": "Provider did not respond within 8 seconds."}
    except httpx.HTTPError:
        return {"success": False, "code": "provider_network_error",
                "message": "Could not establish a secure connection to the provider."}


@app.get("/v1/matches")
def viewer_matches(limit: int = 100, status: str | None = None, offset: int = 0):
    """Public paginated catalogue; short-lived cache contains no stream URLs."""
    limit = min(max(limit, 1), 200)
    offset = min(max(offset, 0), 5000)
    allowed_statuses = {"upcoming", "live", "finished"}
    if status is not None and status not in allowed_statuses:
        raise HTTPException(status_code=422, detail="Invalid match status")
    key = (status, limit, offset)
    now = time.monotonic()
    cached = _MATCH_CATALOGUE_CACHE.get(key)
    if cached and now - cached[0] < _MATCH_CATALOGUE_CACHE_TTL_SECONDS:
        return dict(cached[1])
    with connect() as db:
        if status is None:
            rows = db.execute(
                """SELECT m.id,m.title,m.team1_name,m.team2_name,m.sport,m.status,m.scheduled_at,m.started_at,m.finished_at,m.updated_at,
                          COALESCE(b.team1_logo_url,'') AS team1_logo_url,
                          COALESCE(b.team2_logo_url,'') AS team2_logo_url,
                          COALESCE(b.team1_flag_url,'') AS team1_flag_url,
                          COALESCE(b.team2_flag_url,'') AS team2_flag_url,
                          COALESCE(b.team1_license,'') AS team1_logo_license,
                          COALESCE(b.team1_attribution,'') AS team1_logo_attribution,
                          COALESCE(b.team1_source_page,'') AS team1_logo_source_page,
                          COALESCE(b.team2_license,'') AS team2_logo_license,
                          COALESCE(b.team2_attribution,'') AS team2_logo_attribution,
                          COALESCE(b.team2_source_page,'') AS team2_logo_source_page,
                          COALESCE(b.tournament_logo_url,'') AS tournament_logo_url,
                          COALESCE(b.tournament_name,'') AS tournament_name
                   FROM matches m LEFT JOIN match_branding b
                     ON b.match_id=m.id AND b.status='approved'
                   ORDER BY CASE m.status WHEN 'live' THEN 0 WHEN 'upcoming' THEN 1 ELSE 2 END,
                            CASE WHEN m.scheduled_at IS NULL THEN 1 ELSE 0 END,
                            m.scheduled_at ASC, m.updated_at DESC
                   LIMIT ? OFFSET ?""", (limit + 1, offset)
            ).fetchall()
        else:
            rows = db.execute(
                """SELECT m.id,m.title,m.team1_name,m.team2_name,m.sport,m.status,m.scheduled_at,m.finished_at,m.updated_at,
                          COALESCE(b.team1_logo_url,'') AS team1_logo_url,
                          COALESCE(b.team2_logo_url,'') AS team2_logo_url,
                          COALESCE(b.team1_flag_url,'') AS team1_flag_url,
                          COALESCE(b.team2_flag_url,'') AS team2_flag_url,
                          COALESCE(b.team1_license,'') AS team1_logo_license,
                          COALESCE(b.team1_attribution,'') AS team1_logo_attribution,
                          COALESCE(b.team1_source_page,'') AS team1_logo_source_page,
                          COALESCE(b.team2_license,'') AS team2_logo_license,
                          COALESCE(b.team2_attribution,'') AS team2_logo_attribution,
                          COALESCE(b.team2_source_page,'') AS team2_logo_source_page,
                          COALESCE(b.tournament_logo_url,'') AS tournament_logo_url
                   FROM matches m LEFT JOIN match_branding b
                     ON b.match_id=m.id AND b.status='approved'
                   WHERE m.status=?
                   ORDER BY CASE WHEN m.scheduled_at IS NULL THEN 1 ELSE 0 END,
                            m.scheduled_at ASC, m.updated_at DESC
                   LIMIT ? OFFSET ?""", (status, limit + 1, offset)
            ).fetchall()
    has_more = len(rows) > limit and offset < 5000
    page_rows = rows[:limit]
    payload = {
        "matches": [dict(row) for row in page_rows],
        "pagination": {
            "limit": limit, "offset": offset, "total": None,
            "has_more": has_more,
        },
    }
    if len(_MATCH_CATALOGUE_CACHE) >= _MATCH_CATALOGUE_CACHE_MAX_ENTRIES:
        oldest_key = min(_MATCH_CATALOGUE_CACHE, key=lambda item: _MATCH_CATALOGUE_CACHE[item][0])
        _MATCH_CATALOGUE_CACHE.pop(oldest_key, None)
    _MATCH_CATALOGUE_CACHE[key] = (now, payload)
    return dict(payload)


@app.get("/v1/matches/{match_id}/details")
def viewer_match_detail(match_id: str):
    """Public safe metadata for one exact match; never expose stream URLs."""
    normalized_id = match_id.strip()
    if not normalized_id or len(normalized_id) > 128:
        raise HTTPException(status_code=422, detail="Invalid match ID")
    with connect() as db:
        row = db.execute(
            """SELECT m.id,m.title,m.sport,m.status,m.scheduled_at,m.started_at,m.finished_at,m.updated_at,
                      d.venue,d.summary,d.teams_json,d.statistics_json,d.updated_at AS details_updated_at
               FROM matches m LEFT JOIN match_details d ON d.match_id=m.id WHERE m.id=?""",
            (normalized_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Match not found")
    result = dict(row)
    result["teams"] = json.loads(result.pop("teams_json") or "[]")
    result["statistics"] = json.loads(result.pop("statistics_json") or "[]")
    result["details_updated_at"] = result.pop("details_updated_at")
    return {"match": result}


@app.put("/v1/matches/{match_id}/data", dependencies=[Depends(require_admin)])
def update_match_data(match_id: str, payload: MatchDataInput):
    normalized_id = match_id.strip()
    with connect() as db:
        exists = db.execute("SELECT id FROM matches WHERE id=?", (normalized_id,)).fetchone()
        if exists is None:
            raise HTTPException(status_code=404, detail="Match not found")
        db.execute(
            """INSERT INTO match_details(match_id,venue,summary,teams_json,statistics_json,updated_at,provider_source)
               VALUES(?,?,?,?,?,?, '')
               ON CONFLICT(match_id) DO UPDATE SET venue=excluded.venue,
                 summary=excluded.summary,teams_json=excluded.teams_json,
                 statistics_json=excluded.statistics_json,updated_at=excluded.updated_at,
                 provider_source=''""",
            (normalized_id, payload.venue, payload.summary,
             json.dumps([item.model_dump() for item in payload.teams], ensure_ascii=False),
             json.dumps([item.model_dump() for item in payload.statistics], ensure_ascii=False),
             utc_now()),
        )
        db.execute("UPDATE matches SET updated_at=? WHERE id=?", (utc_now(), normalized_id))
    _clear_match_catalogue_cache()
    record_event("INFO", "match_data_updated", normalized_id)
    return {"ok": True, "match_id": normalized_id}


@app.get("/v1/matches/updates")
def viewer_match_updates(since: str, limit: int = 200, offset: int = 0):
    """Return bounded public match changes since an ISO-8601 timestamp."""
    try:
        parsed_since = datetime.fromisoformat(since.replace("Z", "+00:00"))
        if parsed_since.tzinfo is None:
            raise ValueError("timezone required")
        since_value = parsed_since.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="since must be a timezone-aware ISO-8601 timestamp")
    limit = min(max(limit, 1), 200)
    offset = min(max(offset, 0), 5000)
    with connect() as db:
        rows = db.execute(
            """SELECT id,title,sport,status,scheduled_at,started_at,finished_at,updated_at
               FROM matches WHERE updated_at > ?
               ORDER BY updated_at ASC,id ASC LIMIT ? OFFSET ?""",
            (since_value, limit + 1, offset),
        ).fetchall()
    has_more = len(rows) > limit and offset < 5000
    return {
        "matches": [dict(row) for row in rows[:limit]],
        "has_more": has_more,
        "limit": limit,
        "offset": offset,
        "since": since_value,
    }


def create_match_record(payload: MatchInput):
    """Create a new match without the UPSERT behavior used by the legacy Admin route."""
    finished_at = payload.finished_at
    if payload.status == "finished" and not finished_at:
        finished_at = utc_now()
    transition_at = utc_now()
    with connect() as db:
        columns = {row["name"] for row in db.execute("PRAGMA table_info(matches)").fetchall()}
        if "started_at" not in columns:
            db.execute("ALTER TABLE matches ADD COLUMN started_at TEXT")
        existing = db.execute("SELECT id FROM matches WHERE id=?", (payload.id,)).fetchone()
        if existing:
            raise HTTPException(status_code=409, detail="Match ID already exists; create cannot overwrite an existing match")
        try:
            started_at = payload.started_at or (transition_at if payload.status == "live" else None)
            db.execute(
                """INSERT INTO matches(id,title,sport,status,scheduled_at,started_at,finished_at,stream_url,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (payload.id, payload.title, payload.sport, payload.status,
                 payload.scheduled_at, started_at, finished_at, payload.stream_url, transition_at),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail="Match ID already exists") from exc
    _clear_match_catalogue_cache()
    record_event("INFO", "match_created", f"{payload.id}:{payload.status}")
    return {"ok": True, "id": payload.id}


@app.put("/v1/matches", dependencies=[Depends(require_admin)])
def upsert_match(payload: MatchInput):
    finished_at = payload.finished_at
    if payload.status == "finished" and not finished_at:
        finished_at = utc_now()
    transition_at = utc_now()
    previous_status = None
    previous_schedule = None
    with connect() as db:
        previous = db.execute("SELECT status,scheduled_at,started_at FROM matches WHERE id=?", (payload.id,)).fetchone()
        previous_status = previous["status"] if previous else None
        previous_schedule = previous["scheduled_at"] if previous else None
        if payload.status == "live":
            started_at = payload.started_at or (
                previous["started_at"] if previous and previous_status == "live" else transition_at
            )
        elif payload.status == "finished":
            started_at = payload.started_at or (previous["started_at"] if previous else None)
        else:
            started_at = None
        db.execute("""
          INSERT INTO matches(id,title,team1_name,team2_name,sport,status,scheduled_at,started_at,finished_at,stream_url,updated_at)
          VALUES(?,?,?,?,?,?,?,?,?,?,?)
          ON CONFLICT(id) DO UPDATE SET
            title=excluded.title, team1_name=excluded.team1_name, team2_name=excluded.team2_name,
            sport=excluded.sport, status=excluded.status,
            scheduled_at=excluded.scheduled_at,
            started_at=CASE
              WHEN excluded.status='live' THEN COALESCE(excluded.started_at,matches.started_at)
              WHEN excluded.status='finished' THEN COALESCE(excluded.started_at,matches.started_at)
              ELSE NULL END,
            finished_at=excluded.finished_at,
            stream_url=excluded.stream_url, updated_at=excluded.updated_at
        """, (payload.id, payload.title, payload.team1_name, payload.team2_name,
              payload.sport, payload.status, payload.scheduled_at, started_at, finished_at,
              payload.stream_url, transition_at))
    if previous_status and previous_status != payload.status:
        try:
            from .notifications import publish_match_status_change
            publish_match_status_change(
                payload.id, payload.title, previous_status, payload.status, transition_at
            )
        except Exception:
            record_event("WARNING", "match_status_notification_failed", payload.id)
    if previous_status and previous_schedule != payload.scheduled_at:
        try:
            from .notifications import publish_match_schedule_change
            publish_match_schedule_change(
                payload.id, payload.title, previous_schedule or "", payload.scheduled_at or ""
            )
        except Exception:
            record_event("WARNING", "match_schedule_notification_failed", payload.id)
    _clear_match_catalogue_cache()
    record_event("INFO", "match_upserted", f"{payload.id}:{payload.status}")
    return {"ok": True, "id": payload.id}


@app.post("/v1/matches/{match_id}/verification", dependencies=[Depends(require_admin)])
def verify_match(match_id: str, payload: VerificationInput):
    with connect() as db:
        row = db.execute("SELECT id,status FROM matches WHERE id=?", (match_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Match not found")
        if row["status"] != "finished":
            raise HTTPException(status_code=409, detail="Only finished matches can be verified")
        db.execute(
            "UPDATE matches SET status_verified=?,verification_source=?,verified_at=?,updated_at=? WHERE id=?",
            (1 if payload.verified else 0, payload.source if payload.verified else "",
             utc_now() if payload.verified else None, utc_now(), match_id),
        )
    record_event("INFO", "match_verification_updated",
                 f"{match_id}:verified={payload.verified};source={payload.source};note={payload.note}")
    return {"ok": True, "id": match_id, "verified": payload.verified}


@app.post("/v1/matches/{match_id}/verify-now", dependencies=[Depends(require_admin)])
async def verify_match_now(match_id: str):
    with connect() as db:
        row = db.execute(
            "SELECT id,title,sport,finished_at,status FROM matches WHERE id=?", (match_id,)
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Match not found")
    if row["status"] != "finished":
        raise HTTPException(status_code=409, detail="Only finished matches can be verified")
    result = await verify_with_provider(row["id"], row["title"], row["sport"], row["finished_at"])
    checked_at = utc_now()
    if result.get("verified") is True:
        with connect() as db:
            db.execute(
                "UPDATE matches SET status_verified=1,verification_source=?,verified_at=?,"
                "verification_checked_at=?,verification_error=NULL,updated_at=? WHERE id=?",
                (result["source"], checked_at, checked_at, checked_at, match_id),
            )
        record_event("INFO", "manual_provider_verification_confirmed",
                     f'{match_id};source={result["source"]}')
        return {"ok": True, "id": match_id, "verified": True, "source": result["source"]}
    reason = str(result.get("reason", "verification_not_confirmed"))[:500]
    with connect() as db:
        db.execute(
            "UPDATE matches SET verification_checked_at=?,verification_error=?,updated_at=? WHERE id=?",
            (checked_at, reason, checked_at, match_id),
        )
    record_event("WARNING", "manual_provider_verification_not_confirmed",
                 f"{match_id};reason={reason}")
    return {"ok": True, "id": match_id, "verified": False, "reason": reason}


@app.post("/v1/analytics/events")
def record_viewer_analytics(payload: ViewerAnalyticsEventInput):
    """Accept only coarse usage events; never collect device IDs or stream URLs."""
    if payload.event_name == "app_open" and payload.match_id is not None:
        raise HTTPException(status_code=422, detail="app_open cannot include a match id")
    if payload.event_name != "app_open" and not payload.match_id:
        raise HTTPException(status_code=422, detail="match_id is required for this event")
    with connect() as db:
        if payload.match_id is not None:
            exists = db.execute("SELECT 1 FROM matches WHERE id=?", (payload.match_id,)).fetchone()
            if not exists:
                raise HTTPException(status_code=404, detail="Match not found")
        db.execute(
            "INSERT INTO viewer_analytics(event_name,match_id,created_at) VALUES(?,?,?)",
            (payload.event_name, payload.match_id, utc_now()),
        )
    return {"ok": True}


def _active_viewer_counts(match_id: str | None = None) -> dict:
    now = datetime.now(timezone.utc)
    cutoff = (now - timedelta(seconds=90)).isoformat()
    stale_cutoff = (now - timedelta(days=1)).isoformat()
    with connect() as db:
        db.execute("DELETE FROM viewer_sessions WHERE last_seen_at < ?", (stale_cutoff,))
        total = db.execute(
            "SELECT COUNT(*) AS count FROM viewer_sessions WHERE last_seen_at>=?",
            (cutoff,),
        ).fetchone()["count"]
        match_count = None
        if match_id is not None:
            match_count = db.execute(
                "SELECT COUNT(*) AS count FROM viewer_sessions WHERE last_seen_at>=? AND match_id=?",
                (cutoff, match_id),
            ).fetchone()["count"]
    return {
        "active_viewers": int(total),
        "active_match_viewers": int(match_count) if match_count is not None else None,
        "active_window_seconds": 90,
        "as_of": now.isoformat(),
    }


@app.post("/v1/analytics/sessions/heartbeat")
def viewer_session_heartbeat(payload: ViewerSessionInput):
    """Track an anonymous active playback session; only a one-way hash is stored."""
    if payload.match_id is not None:
        with connect() as db:
            exists = db.execute("SELECT 1 FROM matches WHERE id=?", (payload.match_id,)).fetchone()
            if not exists:
                raise HTTPException(status_code=404, detail="Match not found")
    session_hash = hashlib.sha256(payload.session_id.encode("ascii")).hexdigest()
    seen_at = utc_now()
    with connect() as db:
        db.execute(
            "INSERT INTO viewer_sessions(session_hash,match_id,last_seen_at) VALUES(?,?,?) "
            "ON CONFLICT(session_hash) DO UPDATE SET match_id=excluded.match_id,last_seen_at=excluded.last_seen_at",
            (session_hash, payload.match_id, seen_at),
        )
    return {"ok": True, "active_window_seconds": 90}


@app.post("/v1/analytics/sessions/end")
def viewer_session_end(payload: ViewerSessionInput):
    session_hash = hashlib.sha256(payload.session_id.encode("ascii")).hexdigest()
    with connect() as db:
        db.execute("DELETE FROM viewer_sessions WHERE session_hash=?", (session_hash,))
    return {"ok": True}


@app.get("/v1/analytics/active")
def active_viewer_count(match_id: str | None = None):
    if match_id is not None and (not match_id.strip() or len(match_id) > 180):
        raise HTTPException(status_code=422, detail="Invalid match_id")
    return _active_viewer_counts(match_id)


@app.post("/v1/app-health/events")
def record_app_health_event(payload: AppHealthEventInput):
    """Store coarse stability signals only; never accept stack traces or user data."""
    if payload.event_type == "app_start" and payload.error_code:
        raise HTTPException(status_code=422, detail="app_start cannot include an error code")
    with connect() as db:
        db.execute(
            "INSERT INTO app_health_events(event_type,error_code,app_version,created_at) "
            "VALUES(?,?,?,?)",
            (payload.event_type, payload.error_code, payload.app_version, utc_now()),
        )
    return {"ok": True}


@app.get("/v1/app-health/summary", dependencies=[Depends(require_admin)])
def app_health_summary(hours: int = 24):
    if hours < 1 or hours > 720:
        raise HTTPException(status_code=422, detail="hours must be between 1 and 720")
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    with connect() as db:
        total = db.execute(
            "SELECT COUNT(*) AS count FROM app_health_events WHERE created_at>=?", (cutoff,)
        ).fetchone()["count"]
        by_type = db.execute(
            "SELECT event_type,COUNT(*) AS count FROM app_health_events "
            "WHERE created_at>=? GROUP BY event_type ORDER BY count DESC", (cutoff,)
        ).fetchall()
        by_version = db.execute(
            "SELECT app_version,COUNT(*) AS count FROM app_health_events "
            "WHERE created_at>=? GROUP BY app_version ORDER BY count DESC LIMIT 10", (cutoff,)
        ).fetchall()
        recent_errors = db.execute(
            "SELECT event_type,error_code,app_version,created_at FROM app_health_events "
            "WHERE created_at>=? AND event_type!='app_start' "
            "ORDER BY created_at DESC LIMIT 20", (cutoff,)
        ).fetchall()
    return {
        "hours": hours,
        "total_events": total,
        "by_type": [dict(row) for row in by_type],
        "by_version": [dict(row) for row in by_version],
        "recent_errors": [dict(row) for row in recent_errors],
        "privacy": "Only event category, allowlisted error code, app version and server timestamp are stored; no stack trace, account, device ID, IP, stream URL or credentials.",
    }


@app.get("/v1/analytics/summary", dependencies=[Depends(require_admin)])
def viewer_analytics_summary(hours: int = 24):
    if hours < 1 or hours > 720:
        raise HTTPException(status_code=422, detail="hours must be between 1 and 720")
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    with connect() as db:
        total = db.execute(
            "SELECT COUNT(*) AS count FROM viewer_analytics WHERE created_at>=?", (cutoff,)
        ).fetchone()["count"]
        by_event = db.execute(
            "SELECT event_name,COUNT(*) AS count FROM viewer_analytics "
            "WHERE created_at>=? GROUP BY event_name ORDER BY count DESC", (cutoff,)
        ).fetchall()
        top_matches = db.execute(
            "SELECT a.match_id,m.title,COUNT(*) AS count FROM viewer_analytics a "
            "LEFT JOIN matches m ON m.id=a.match_id "
            "WHERE a.created_at>=? AND a.match_id IS NOT NULL "
            "GROUP BY a.match_id,m.title ORDER BY count DESC LIMIT 10", (cutoff,)
        ).fetchall()
        hourly = db.execute(
            "SELECT substr(created_at,1,13) || ':00Z' AS hour,COUNT(*) AS count "
            "FROM viewer_analytics WHERE created_at>=? "
            "GROUP BY hour ORDER BY hour", (cutoff,)
        ).fetchall()
    active = _active_viewer_counts()
    with connect() as db:
        active_by_match = db.execute(
            "SELECT s.match_id,m.title,COUNT(*) AS count "
            "FROM viewer_sessions s LEFT JOIN matches m ON m.id=s.match_id "
            "WHERE s.last_seen_at>=? AND s.match_id IS NOT NULL "
            "GROUP BY s.match_id,m.title ORDER BY count DESC LIMIT 10",
            ((datetime.now(timezone.utc) - timedelta(seconds=90)).isoformat(),),
        ).fetchall()
    return {
        "hours": hours,
        "total_events": total,
        "active_viewers": active["active_viewers"],
        "active_by_match": [dict(row) for row in active_by_match],
        "by_event": [dict(row) for row in by_event],
        "top_matches": [dict(row) for row in top_matches],
        "hourly": [dict(row) for row in hourly],
        "privacy": "Aggregated event counts plus one-way hashes of random playback session tokens; no account, device, IP address or stream URL is stored.",
    }


@app.get("/v1/events", dependencies=[Depends(require_admin)])
def events(limit: int = 50):
    limit = min(max(limit, 1), 200)
    with connect() as db:
        rows = db.execute(
            "SELECT level,event,details,created_at FROM events ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return {"events": [dict(row) for row in rows]}

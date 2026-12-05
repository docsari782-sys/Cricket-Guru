"""Owner-managed broadcast inbox and optional Firebase Cloud Messaging delivery."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from .security import require_owner_access

router = APIRouter()


class PushNotificationInput(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=500)


def _connect() -> sqlite3.Connection:
    path = Path(os.getenv("CRICFY_DB_PATH", "data/cricfy_bot.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=20)
    db.row_factory = sqlite3.Row
    db.execute("""
        CREATE TABLE IF NOT EXISTS viewer_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    return db


def firebase_configured() -> bool:
    return bool(
        os.getenv("CRICFY_FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
        or os.getenv("CRICFY_FIREBASE_SERVICE_ACCOUNT_PATH", "").strip()
    )


def _firebase_messaging():
    import firebase_admin
    from firebase_admin import credentials, messaging

    try:
        app = firebase_admin.get_app()
    except ValueError:
        raw = os.getenv("CRICFY_FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
        path = os.getenv("CRICFY_FIREBASE_SERVICE_ACCOUNT_PATH", "").strip()
        if raw:
            try:
                service_account = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise RuntimeError("Firebase service-account JSON is invalid") from exc
            credential = credentials.Certificate(service_account)
        elif path:
            service_path = Path(path)
            if not service_path.is_file():
                raise RuntimeError("Firebase service-account file was not found")
            credential = credentials.Certificate(str(service_path))
        else:
            raise RuntimeError("Firebase Admin credentials are not configured")
        project_id = os.getenv("CRICFY_FIREBASE_PROJECT_ID", "").strip()
        options = {"projectId": project_id} if project_id else None
        app = firebase_admin.initialize_app(credential, options)
    return messaging, app


def send_topic_notification(title: str, body: str) -> str:
    messaging, app = _firebase_messaging()
    message = messaging.Message(
        notification=messaging.Notification(title=title, body=body),
        topic="cricfy_tv_all",
    )
    return messaging.send(message, app=app)


@router.get("/v1/notifications")
def list_notifications(limit: int = 50):
    """Public broadcast inbox; contains no owner-only or per-user data."""
    limit = min(max(int(limit), 1), 100)
    with _connect() as db:
        rows = db.execute(
            "SELECT id,title,body,created_at FROM viewer_notifications "
            "ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return {"notifications": [dict(row) for row in rows]}


@router.get("/v1/notifications/status")
def notification_status(authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    with _connect() as db:
        total = db.execute("SELECT COUNT(*) AS n FROM viewer_notifications").fetchone()["n"]
    return {
        "provider": "firebase_cloud_messaging",
        "configured": firebase_configured(),
        "topic": "cricfy_tv_all",
        "credentials_stored_on_server": firebase_configured(),
        "delivery_mode": "firebase_and_inbox" if firebase_configured() else "inbox_only",
        "inbox_count": int(total),
    }


@router.post("/v1/notifications/send")
def send_notification(
    payload: PushNotificationInput,
    authorization: str | None = Header(default=None),
):
    require_owner_access(authorization)
    title, body = payload.title.strip(), payload.body.strip()
    if not title or not body:
        raise HTTPException(status_code=422, detail="Title and message cannot be blank")
    created_at = datetime.now(timezone.utc).isoformat()
    with _connect() as db:
        cursor = db.execute(
            "INSERT INTO viewer_notifications(title,body,created_at) VALUES(?,?,?)",
            (title, body, created_at),
        )
        notification_id = int(cursor.lastrowid)

    delivery = "inbox_only"
    message_id = None
    delivery_error = None
    if firebase_configured():
        try:
            message_id = send_topic_notification(title, body)
            delivery = "sent_to_fcm"
        except Exception as exc:
            delivery = "fcm_failed"
            delivery_error = type(exc).__name__
    return {
        "ok": True,
        "notification_id": notification_id,
        "stored": True,
        "push_delivery": delivery,
        "message_id": message_id,
        "delivery_error": delivery_error,
        "topic": "cricfy_tv_all",
    }

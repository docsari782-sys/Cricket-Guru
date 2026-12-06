"""Owner-managed broadcast inbox and optional Firebase Cloud Messaging delivery."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from .database import connect_sqlite
from .security import require_owner_access

router = APIRouter()


class PushNotificationInput(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=500)


def _connect() -> sqlite3.Connection:
    path = Path(os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3"))
    db = connect_sqlite(path, timeout=20)
    db.execute("""
        CREATE TABLE IF NOT EXISTS viewer_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS viewer_notification_events (
            event_key TEXT PRIMARY KEY,
            notification_id INTEGER,
            created_at TEXT NOT NULL,
            push_delivery TEXT NOT NULL DEFAULT 'pending',
            FOREIGN KEY(notification_id) REFERENCES viewer_notifications(id) ON DELETE SET NULL
        )
    """)
    return db


def firebase_configured() -> bool:
    return bool(
        os.getenv("CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
        or os.getenv("CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_PATH", "").strip()
    )


def _firebase_messaging():
    import firebase_admin
    from firebase_admin import credentials, messaging

    try:
        app = firebase_admin.get_app()
    except ValueError:
        raw = os.getenv("CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
        path = os.getenv("CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_PATH", "").strip()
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
        project_id = os.getenv("CRICKET_GURU_FIREBASE_PROJECT_ID", "").strip()
        options = {"projectId": project_id} if project_id else None
        app = firebase_admin.initialize_app(credential, options)
    return messaging, app


def send_topic_notification(title: str, body: str, topic: str = "cricket_guru_general") -> str:
    messaging, app = _firebase_messaging()
    message = messaging.Message(
        notification=messaging.Notification(title=title, body=body),
        topic=topic,
    )
    return messaging.send(message, app=app)


def publish_match_status_change(
    match_id: str, match_title: str, previous_status: str, new_status: str,
    transition_at: str,
) -> dict:
    """Publish only the supported Upcoming→Live and Live→Finished transitions."""
    messages = {
        ("upcoming", "live"): (
            f"MATCH LIVE: {str(match_title)[:90]}",
            "The match has started. Open Cricket Guru to follow the live match.",
        ),
        ("live", "finished"): (
            f"MATCH FINISHED: {str(match_title)[:90]}",
            "The match is finished. Open Cricket Guru to view the match details.",
        ),
    }
    message = messages.get((previous_status, new_status))
    if message is None:
        return {"published": False, "reason": "transition_not_notifiable"}
    title, body = message
    event_key = hashlib.sha256(
        f"status:{match_id[:120]}:{previous_status}:{new_status}:{transition_at}".encode("utf-8")
    ).hexdigest()
    created_at = datetime.now(timezone.utc).isoformat()
    with _connect() as db:
        cursor = db.execute(
            "INSERT OR IGNORE INTO viewer_notification_events(event_key,created_at) VALUES(?,?)",
            (event_key, created_at),
        )
        if cursor.rowcount == 0:
            return {"published": False, "reason": "duplicate"}
        notification = db.execute(
            "INSERT INTO viewer_notifications(title,body,created_at) VALUES(?,?,?)",
            (title, body, created_at),
        )
        notification_id = int(notification.lastrowid)
        db.execute(
            "UPDATE viewer_notification_events SET notification_id=? WHERE event_key=?",
            (notification_id, event_key),
        )
    delivery = "inbox_only"
    if firebase_configured():
        try:
            send_topic_notification(title, body, "cricket_guru_match_status")
            delivery = "sent_to_fcm"
        except Exception:
            delivery = "fcm_failed"
    with _connect() as db:
        db.execute(
            "UPDATE viewer_notification_events SET push_delivery=? WHERE event_key=?",
            (delivery, event_key),
        )
    return {"published": True, "notification_id": notification_id, "push_delivery": delivery}



def _publish_event(event_key: str, title: str, body: str, topic: str) -> dict:
    """Persist a deduplicated viewer event before attempting optional FCM delivery."""
    created_at = datetime.now(timezone.utc).isoformat()
    with _connect() as db:
        cursor = db.execute(
            "INSERT OR IGNORE INTO viewer_notification_events(event_key,created_at) VALUES(?,?)",
            (event_key, created_at),
        )
        if cursor.rowcount == 0:
            return {"published": False, "reason": "duplicate"}
        notification = db.execute(
            "INSERT INTO viewer_notifications(title,body,created_at) VALUES(?,?,?)",
            (title[:120], body[:500], created_at),
        )
        notification_id = int(notification.lastrowid)
        db.execute(
            "UPDATE viewer_notification_events SET notification_id=? WHERE event_key=?",
            (notification_id, event_key),
        )
    delivery = "inbox_only"
    if firebase_configured():
        try:
            send_topic_notification(title[:120], body[:500], topic)
            delivery = "sent_to_fcm"
        except Exception:
            delivery = "fcm_failed"
    with _connect() as db:
        db.execute(
            "UPDATE viewer_notification_events SET push_delivery=? WHERE event_key=?",
            (delivery, event_key),
        )
    return {"published": True, "notification_id": notification_id, "push_delivery": delivery}


def publish_match_schedule_change(
    match_id: str, match_title: str, previous_schedule: str, new_schedule: str,
) -> dict:
    """Notify viewers only when an existing match's actual kickoff time changes."""
    if previous_schedule == new_schedule or not new_schedule:
        return {"published": False, "reason": "schedule_not_changed_or_new_time_missing"}
    previous_value = str(previous_schedule or "TBA")[:64]
    new_value = str(new_schedule)[:64]
    event_key = hashlib.sha256(
        f"schedule:{match_id[:120]}:{previous_value}:{new_value}".encode("utf-8")
    ).hexdigest()
    title = f"Schedule Changed: {str(match_title)[:90]}"
    body = (
        f"Previous kickoff: {previous_value}. New kickoff: {new_value}. "
        "Open Cricket Guru for the latest schedule."
    )
    return _publish_event(event_key, title, body, "cricket_guru_schedule_changes")


def publish_kickoff_reminder(
    match_id: str, match_title: str, scheduled_at: str, minutes_before: int,
    *, now: datetime | None = None, window_seconds: int = 90,
) -> dict:
    """Publish one reminder in a bounded due window; event key prevents repeat sends."""
    try:
        kickoff = datetime.fromisoformat(str(scheduled_at).replace("Z", "+00:00"))
        if kickoff.tzinfo is None:
            return {"published": False, "reason": "schedule_timezone_missing"}
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            return {"published": False, "reason": "current_timezone_missing"}
        seconds_until = (kickoff.astimezone(timezone.utc) - current.astimezone(timezone.utc)).total_seconds()
    except (TypeError, ValueError, OverflowError):
        return {"published": False, "reason": "invalid_schedule"}
    minutes_before = int(minutes_before)
    if minutes_before not in {30, 5}:
        return {"published": False, "reason": "unsupported_reminder_offset"}
    window = max(15, min(int(window_seconds), 600))
    target_seconds = minutes_before * 60
    if not (target_seconds - window < seconds_until <= target_seconds):
        return {"published": False, "reason": "not_due"}
    event_key = hashlib.sha256(
        f"kickoff:{match_id[:120]}:{kickoff.astimezone(timezone.utc).isoformat()}:{minutes_before}".encode("utf-8")
    ).hexdigest()
    title = f"Kickoff in {minutes_before} minutes: {str(match_title)[:80]}"
    body = f"{str(match_title)[:180]} is scheduled to start in {minutes_before} minutes. Open Cricket Guru for match details."
    return _publish_event(event_key, title, body, "cricket_guru_kickoff_reminders")


def publish_score_update(match_id: str, match_title: str, teams: list[dict]) -> dict:
    """Publish a deduplicated score-change alert to inbox and, when configured, FCM."""
    safe_teams = [
        {
            "team_name": str(team.get("team_name", ""))[:80],
            "score": str(team.get("score", ""))[:40],
            "overs": str(team.get("overs", ""))[:20],
        }
        for team in teams[:2] if isinstance(team, dict)
    ]
    if not safe_teams:
        return {"published": False, "reason": "no_score_data"}
    score_fingerprint = json.dumps(safe_teams, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    event_key = hashlib.sha256(
        f"{match_id[:120]}:{score_fingerprint}".encode("utf-8")
    ).hexdigest()
    title = f"Score Update: {str(match_title)[:90]}"
    body = " • ".join(
        f"{team['team_name']}: {team['score']}"
        + (f" ({team['overs']} ov)" if team["overs"] else "")
        for team in safe_teams
    )[:500]
    created_at = datetime.now(timezone.utc).isoformat()
    with _connect() as db:
        cursor = db.execute(
            "INSERT OR IGNORE INTO viewer_notification_events(event_key,created_at) VALUES(?,?)",
            (event_key, created_at),
        )
        if cursor.rowcount == 0:
            return {"published": False, "reason": "duplicate"}
        notification = db.execute(
            "INSERT INTO viewer_notifications(title,body,created_at) VALUES(?,?,?)",
            (title, body, created_at),
        )
        notification_id = int(notification.lastrowid)
        db.execute(
            "UPDATE viewer_notification_events SET notification_id=? WHERE event_key=?",
            (notification_id, event_key),
        )

    delivery = "inbox_only"
    if firebase_configured():
        try:
            send_topic_notification(title, body, "cricket_guru_score_updates")
            delivery = "sent_to_fcm"
        except Exception:
            delivery = "fcm_failed"
    with _connect() as db:
        db.execute(
            "UPDATE viewer_notification_events SET push_delivery=? WHERE event_key=?",
            (delivery, event_key),
        )
    return {
        "published": True,
        "notification_id": notification_id,
        "push_delivery": delivery,
    }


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
        "topics": ["cricket_guru_general", "cricket_guru_score_updates", "cricket_guru_match_status", "cricket_guru_schedule_changes", "cricket_guru_kickoff_reminders"],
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
            message_id = send_topic_notification(title, body, "cricket_guru_general")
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
        "topic": "cricket_guru_all",
    }

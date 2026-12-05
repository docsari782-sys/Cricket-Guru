"""Owner-triggered Firebase Cloud Messaging notifications."""
from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from .security import require_owner_access

router = APIRouter()


class PushNotificationInput(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=500)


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


@router.get("/v1/notifications/status")
def notification_status(authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    return {
        "provider": "firebase_cloud_messaging",
        "configured": firebase_configured(),
        "topic": "cricfy_tv_all",
        "credentials_stored_on_server": True,
    }


@router.post("/v1/notifications/send")
def send_notification(
    payload: PushNotificationInput,
    authorization: str | None = Header(default=None),
):
    require_owner_access(authorization)
    if not firebase_configured():
        raise HTTPException(
            status_code=503,
            detail="Firebase Admin credentials are not configured on the server",
        )
    try:
        message_id = send_topic_notification(payload.title.strip(), payload.body.strip())
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Firebase notification delivery failed: {type(exc).__name__}",
        ) from exc
    return {"ok": True, "provider": "firebase_cloud_messaging", "message_id": message_id,
            "topic": "cricfy_tv_all"}

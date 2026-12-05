"""Server-side Telegram notifications for CRICFY TV.

Secrets are read only from environment variables and are never returned by APIs.
"""
from __future__ import annotations

import html
import os
from typing import Any

import httpx
from fastapi import APIRouter, Header, HTTPException

router = APIRouter()


def telegram_configured() -> bool:
    return bool(
        os.getenv("CRICFY_TELEGRAM_BOT_TOKEN", "").strip()
        and os.getenv("CRICFY_TELEGRAM_CHAT_ID", "").strip()
    )


def telegram_status() -> dict[str, Any]:
    return {
        "configured": telegram_configured(),
        "enabled": os.getenv("CRICFY_TELEGRAM_ENABLED", "1").strip().lower()
            in {"1", "true", "yes", "on"},
        "token_present": bool(os.getenv("CRICFY_TELEGRAM_BOT_TOKEN", "").strip()),
        "chat_id_present": bool(os.getenv("CRICFY_TELEGRAM_CHAT_ID", "").strip()),
    }


def send_telegram_message(text: str) -> dict[str, Any]:
    token = os.getenv("CRICFY_TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("CRICFY_TELEGRAM_CHAT_ID", "").strip()
    enabled = os.getenv("CRICFY_TELEGRAM_ENABLED", "1").strip().lower() in {
        "1", "true", "yes", "on",
    }
    if not enabled:
        return {"sent": False, "reason": "telegram_disabled"}
    if not token or not chat_id:
        return {"sent": False, "reason": "telegram_not_configured"}

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text[:3900],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        with httpx.Client(timeout=httpx.Timeout(8.0, connect=3.0), follow_redirects=False) as client:
            response = client.post(url, json=payload)
        if response.status_code != 200:
            return {"sent": False, "reason": f"telegram_http_{response.status_code}"}
        data = response.json()
        if not isinstance(data, dict) or data.get("ok") is not True:
            return {"sent": False, "reason": "telegram_api_rejected"}
        result = data.get("result")
        message_id = result.get("message_id") if isinstance(result, dict) else None
        return {"sent": True, "message_id": message_id}
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        return {"sent": False, "reason": "telegram_network_or_response_error"}


def build_reliability_alert_message(alert: dict[str, Any]) -> str:
    severity = html.escape(str(alert.get("severity", "warning")).upper())
    title = html.escape(str(alert.get("title", "Source reliability alert")))
    match_id = html.escape(str(alert.get("match_id", "")))
    source_id = html.escape(str(alert.get("source_id", "")))
    details = alert.get("details") if isinstance(alert.get("details"), dict) else {}
    message = html.escape(str(details.get("message", ""))[:1200])
    recommendations = alert.get("recommendations")
    lines = []
    if isinstance(recommendations, list):
        for item in recommendations[:3]:
            if isinstance(item, dict):
                label = html.escape(str(item.get("label") or item.get("source_id") or "Backup"))
                lines.append(f"• {label} — same-match healthy backup")
    backup_text = "\n".join(lines) if lines else "No currently verified same-match backup."
    return (
        f"🚨 <b>CRICFY TV — {severity}</b>\n"
        f"<b>{title}</b>\n"
        f"Match: <code>{match_id}</code>\n"
        f"Source: <code>{source_id}</code>\n"
        f"{message}\n\n"
        f"<b>Recommendations</b>\n{backup_text}"
    )


def require_admin(authorization: str | None) -> None:
    expected = os.getenv("CRICFY_ADMIN_TOKEN", "").strip()
    supplied = authorization or ""
    if not expected or not supplied.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Admin authentication required")
    import hmac
    if not hmac.compare_digest(supplied[7:].strip(), expected):
        raise HTTPException(status_code=401, detail="Invalid admin token")


@router.get("/v1/telegram/status")
def get_telegram_status(authorization: str | None = Header(default=None)):
    require_admin(authorization)
    return telegram_status()


@router.post("/v1/telegram/test")
def send_telegram_test(authorization: str | None = Header(default=None)):
    require_admin(authorization)
    if not telegram_configured():
        raise HTTPException(status_code=409, detail="Telegram bot token and chat ID are not configured")
    result = send_telegram_message(
        "✅ <b>CRICFY TV Telegram connection test</b>\n"
        "Server-side alert notifications are configured."
    )
    if not result.get("sent"):
        raise HTTPException(status_code=502, detail=result.get("reason", "Telegram send failed"))
    return {"ok": True, "sent": True, "message_id": result.get("message_id")}

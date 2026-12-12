"""Server-side Telegram notifications for Cricket Guru.

Secrets are read only from environment variables and are never returned by APIs.
"""
from __future__ import annotations

import html
import os
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx
from fastapi import APIRouter, Header, HTTPException
from .database import connect_sqlite
from .security import require_owner_access, emergency_lock_status

router = APIRouter()


def _record_telegram_event(level: str, event: str, details: str = "") -> None:
    """Write redacted Telegram diagnostics without importing main.py (avoids a cycle)."""
    try:
        path = Path(os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3"))
        with connect_sqlite(path, timeout=10) as db:
            db.execute(
                "INSERT INTO events(level,event,details,created_at) VALUES(?,?,?,datetime('now'))",
                (level, event, details[:1000]),
            )
    except Exception:
        pass


def telegram_configured() -> bool:
    return bool(
        os.getenv("CRICKET_GURU_TELEGRAM_BOT_TOKEN", "").strip()
        and os.getenv("CRICKET_GURU_TELEGRAM_CHAT_ID", "").strip()
    )


def telegram_status() -> dict[str, Any]:
    return {
        "configured": telegram_configured(),
        "enabled": os.getenv("CRICKET_GURU_TELEGRAM_ENABLED", "1").strip().lower()
            in {"1", "true", "yes", "on"},
        "token_present": bool(os.getenv("CRICKET_GURU_TELEGRAM_BOT_TOKEN", "").strip()),
        "chat_id_present": bool(os.getenv("CRICKET_GURU_TELEGRAM_CHAT_ID", "").strip()),
        "commands_enabled": telegram_configured()
            and os.getenv("CRICKET_GURU_TELEGRAM_ENABLED", "1").strip().lower() in {"1", "true", "yes", "on"}
            and bool(_allowed_user_ids()),
        "allowed_users_count": len(_allowed_user_ids()),
    }


def _allowed_user_ids() -> set[str]:
    # Cricket Guru has one Telegram Owner, not a shared administrator allowlist.
    owner_id = os.getenv("CRICKET_GURU_TELEGRAM_OWNER_USER_ID", "").strip()
    return {owner_id} if owner_id.isdigit() else set()


def _telegram_db():
    path = Path(os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3"))
    db = connect_sqlite(path, timeout=10)
    db.execute("""
        CREATE TABLE IF NOT EXISTS telegram_processed_updates (
          update_id INTEGER PRIMARY KEY,
          processed_at TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS telegram_command_rate_limits (
          user_id TEXT NOT NULL,
          command TEXT NOT NULL,
          last_run REAL NOT NULL,
          PRIMARY KEY(user_id,command)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS telegram_admin_actions (
          action_id INTEGER PRIMARY KEY AUTOINCREMENT,
          confirmation_code TEXT NOT NULL UNIQUE,
          user_id TEXT NOT NULL,
          action TEXT NOT NULL,
          payload TEXT NOT NULL DEFAULT '',
          created_at REAL NOT NULL,
          expires_at REAL NOT NULL,
          consumed_at REAL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS telegram_admin_audit (
          audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
          user_id TEXT NOT NULL,
          action TEXT NOT NULL,
          result TEXT NOT NULL,
          details TEXT NOT NULL DEFAULT '',
          created_at REAL NOT NULL
        )
    """)
    return db


def create_admin_confirmation(user_id: str, action: str, payload: str = "") -> str:
    """Create a one-time, user-bound confirmation code valid for 90 seconds."""
    code = secrets.token_hex(3).upper()
    current = time.time()
    with _telegram_db() as db:
        db.execute("""
            DELETE FROM telegram_admin_actions
            WHERE consumed_at IS NOT NULL OR expires_at<?
        """, (current,))
        db.execute("""
            INSERT INTO telegram_admin_actions
              (confirmation_code,user_id,action,payload,created_at,expires_at)
            VALUES(?,?,?,?,?,?)
        """, (code, user_id, action, payload[:6000], current, current + 90))
    return code


def invalidate_admin_confirmations(user_id: str, action: str) -> None:
    """Invalidate older, unused codes when a Telegram batch is extended."""
    with _telegram_db() as db:
        db.execute(
            """UPDATE telegram_admin_actions SET consumed_at=?
               WHERE user_id=? AND action=? AND consumed_at IS NULL""",
            (time.time(), user_id, action),
        )


def consume_admin_confirmation(user_id: str, code: str) -> dict[str, Any] | None:
    current = time.time()
    with _telegram_db() as db:
        row = db.execute("""
            SELECT action,payload FROM telegram_admin_actions
            WHERE confirmation_code=? AND user_id=? AND consumed_at IS NULL
              AND expires_at>=?
        """, (code.upper(), user_id, current)).fetchone()
        if row is None:
            return None
        changed = db.execute("""
            UPDATE telegram_admin_actions SET consumed_at=?
            WHERE confirmation_code=? AND user_id=? AND consumed_at IS NULL
        """, (current, code.upper(), user_id)).rowcount
        if changed != 1:
            return None
        return {"action": row["action"], "payload": row["payload"]}


def record_admin_audit(user_id: str, action: str, result: str, details: str = "") -> None:
    with _telegram_db() as db:
        db.execute("""
            INSERT INTO telegram_admin_audit(user_id,action,result,details,created_at)
            VALUES(?,?,?,?,?)
        """, (user_id, action[:80], result[:40], details[:300], time.time()))
        db.execute("""
            DELETE FROM telegram_admin_audit
            WHERE audit_id NOT IN (
              SELECT audit_id FROM telegram_admin_audit
              ORDER BY audit_id DESC LIMIT 2000
            )
        """)


def recent_admin_audit(limit: int = 8) -> list[dict[str, Any]]:
    with _telegram_db() as db:
        rows = db.execute("""
            SELECT user_id,action,result,details,created_at
            FROM telegram_admin_audit ORDER BY audit_id DESC LIMIT ?
        """, (min(max(limit, 1), 20),)).fetchall()
    return [dict(row) for row in rows]


async def poll_telegram_commands(
    handler: Callable[[str, str], Awaitable[str]],
    limit: int = 20,
) -> dict[str, Any]:
    """Poll only the configured destination chat and explicitly allowed Telegram user IDs."""
    token = os.getenv("CRICKET_GURU_TELEGRAM_BOT_TOKEN", "").strip()
    configured_chat = os.getenv("CRICKET_GURU_TELEGRAM_CHAT_ID", "").strip()
    enabled = os.getenv("CRICKET_GURU_TELEGRAM_ENABLED", "1").strip().lower() in {
        "1", "true", "yes", "on",
    }
    allowed_users = _allowed_user_ids()
    if not enabled or not token or not configured_chat or not allowed_users:
        missing = []
        if not enabled: missing.append("disabled")
        if not token: missing.append("token_missing")
        if not configured_chat: missing.append("chat_id_missing")
        if not allowed_users: missing.append("owner_id_missing_or_invalid")
        _record_telegram_event("WARNING", "telegram_poll_not_configured", ",".join(missing))
        return {"polled": False, "commands_enabled": False, "commands_processed": 0}
    try:
        with _telegram_db() as db:
            row = db.execute(
                "SELECT COALESCE(MAX(update_id),0) AS last_id FROM telegram_processed_updates"
            ).fetchone()
            offset = int(row["last_id"]) + 1
        async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=3.0),
                                     follow_redirects=False) as client:
            updates_params = {
                "offset": offset, "limit": min(max(limit, 1), 50),
                "timeout": 0, "allowed_updates": '["message"]',
            }
            response = await client.get(
                f"https://api.telegram.org/bot{token}/getUpdates",
                params=updates_params,
            )
            # This service uses long polling (getUpdates), not webhooks. If an old
            # webhook is still registered, Telegram rejects polling with HTTP 409.
            # Remove only the webhook configuration (keep queued updates), then retry once.
            if response.status_code == 409:
                cleanup = await client.post(
                    f"https://api.telegram.org/bot{token}/deleteWebhook",
                    json={"drop_pending_updates": False},
                )
                cleanup_data = cleanup.json() if cleanup.status_code == 200 else {}
                if isinstance(cleanup_data, dict) and cleanup_data.get("ok") is True:
                    _record_telegram_event("WARNING", "telegram_webhook_removed",
                                 "Removed stale webhook so Telegram polling can run")
                    response = await client.get(
                        f"https://api.telegram.org/bot{token}/getUpdates",
                        params=updates_params,
                    )
                else:
                    _record_telegram_event("ERROR", "telegram_webhook_conflict",
                                 "Telegram polling is blocked by a webhook; automatic cleanup failed")
                    return {"polled": True, "commands_enabled": True, "commands_processed": 0,
                            "error": "telegram_webhook_conflict"}
            if response.status_code != 200:
                _record_telegram_event("ERROR", "telegram_poll_http_error",
                             f"Telegram getUpdates returned HTTP {response.status_code}")
                return {"polled": True, "commands_enabled": True, "commands_processed": 0,
                        "error": f"telegram_http_{response.status_code}"}
            data = response.json()
            if not isinstance(data, dict) or data.get("ok") is not True:
                error_code = data.get("error_code") if isinstance(data, dict) else None
                _record_telegram_event("ERROR", "telegram_poll_api_rejected",
                             f"Telegram getUpdates rejected the request; code={error_code}")
                return {"polled": True, "commands_enabled": True, "commands_processed": 0,
                        "error": "telegram_api_rejected"}
            updates = data.get("result") if isinstance(data.get("result"), list) else []
            processed = 0
            authorized_messages = 0
            rejected_messages = 0
            for update in updates[:min(max(limit, 1), 50)]:
                if not isinstance(update, dict) or not isinstance(update.get("update_id"), int):
                    continue
                update_id = update["update_id"]
                message = update.get("message")
                if isinstance(message, dict):
                    chat = message.get("chat") if isinstance(message.get("chat"), dict) else {}
                    sender = message.get("from") if isinstance(message.get("from"), dict) else {}
                    chat_id = str(chat.get("id", ""))
                    user_id = str(sender.get("id", ""))
                    command_text = message.get("text")
                    if chat_id == configured_chat and user_id in allowed_users and isinstance(command_text, str):
                        authorized_messages += 1
                        command = command_text.strip().split()[0].split("@", 1)[0].lower() if command_text.strip() else ""
                        is_command = command.startswith("/")
                        # Match titles and successive source-link messages are a single
                        # conversational workflow; do not rate-limit them by URL hostname.
                        if not is_command:
                            permitted = True
                            remaining = 0
                        else:
                            cooldown = 120 if command == "/check" else 3
                            current_time = time.time()
                            with _telegram_db() as db:
                                previous = db.execute(
                                    "SELECT last_run FROM telegram_command_rate_limits WHERE user_id=? AND command=?",
                                    (user_id, command),
                                ).fetchone()
                                last_run = float(previous["last_run"]) if previous else 0.0
                                if current_time - last_run >= cooldown:
                                    db.execute("""
                                        INSERT INTO telegram_command_rate_limits(user_id,command,last_run)
                                        VALUES(?,?,?)
                                        ON CONFLICT(user_id,command) DO UPDATE SET last_run=excluded.last_run
                                    """, (user_id, command, current_time))
                                    permitted = True
                                else:
                                    permitted = False
                                    remaining = max(1, int(cooldown - (current_time - last_run)))
                        if emergency_lock_status() and command not in {"/status", "/help", "/start"}:
                            response_text = "⛔ Cricket Guru Emergency Lock is active. Privileged Telegram commands are blocked; use the authenticated Owner security endpoint to unlock."
                        else:
                            response_text = (await handler(command_text[:4000], user_id) if permitted
                                             else f"Command rate limit: wait {remaining}s before using {command}.")
                        if response_text:
                            sent = await client.post(
                                f"https://api.telegram.org/bot{token}/sendMessage",
                                json={"chat_id": configured_chat, "text": response_text[:3900],
                                      "disable_web_page_preview": True},
                            )
                            if sent.status_code != 200:
                                _record_telegram_event("ERROR", "telegram_send_http_error", f"HTTP {sent.status_code}")
                                break
                            sent_data = sent.json()
                            if not isinstance(sent_data, dict) or sent_data.get("ok") is not True:
                                send_code = sent_data.get("error_code") if isinstance(sent_data, dict) else None
                                _record_telegram_event("ERROR", "telegram_send_api_rejected", f"error_code={send_code}")
                                break
                        processed += 1
                    elif isinstance(message, dict):
                        rejected_messages += 1
                with _telegram_db() as db:
                    db.execute(
                        "INSERT OR IGNORE INTO telegram_processed_updates(update_id,processed_at) VALUES(?,datetime('now'))",
                        (update_id,),
                    )
                    db.execute("""
                        DELETE FROM telegram_processed_updates
                        WHERE update_id NOT IN (
                          SELECT update_id FROM telegram_processed_updates
                          ORDER BY update_id DESC LIMIT 5000
                        )
                    """)
            _record_telegram_event(
                "INFO", "telegram_poll_cycle",
                f"updates={len(updates)};authorized={authorized_messages};rejected={rejected_messages};replies_processed={processed}",
            )
            return {"polled": True, "commands_enabled": True, "commands_processed": processed}
    except Exception as exc:
        _record_telegram_event("ERROR", "telegram_poll_exception", type(exc).__name__)
        return {"polled": True, "commands_enabled": True, "commands_processed": 0,
                "error": "telegram_poll_failed"}


def send_telegram_message(text: str) -> dict[str, Any]:
    token = os.getenv("CRICKET_GURU_TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("CRICKET_GURU_TELEGRAM_CHAT_ID", "").strip()
    enabled = os.getenv("CRICKET_GURU_TELEGRAM_ENABLED", "1").strip().lower() in {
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
        f"🚨 <b>Cricket Guru — {severity}</b>\n"
        f"<b>{title}</b>\n"
        f"Match: <code>{match_id}</code>\n"
        f"Source: <code>{source_id}</code>\n"
        f"{message}\n\n"
        f"<b>Recommendations</b>\n{backup_text}"
    )


def build_daily_recovery_report_message(report: dict[str, Any]) -> str:
    """Format a compact UTC daily report; never include stream URLs or credentials."""
    report_date = html.escape(str(report.get("report_date", "unknown"))[:20])
    player = report.get("player") if isinstance(report.get("player"), dict) else {}
    feedback = report.get("playback_feedback") if isinstance(report.get("playback_feedback"), dict) else {}
    alerts = report.get("alerts") if isinstance(report.get("alerts"), dict) else {}
    sources = report.get("top_sources") if isinstance(report.get("top_sources"), list) else []
    lines = [
        f"📊 <b>Cricket Guru — DAILY RECOVERY REPORT</b>",
        f"<b>UTC date:</b> {report_date}",
        "",
        "<b>Player recovery</b>",
        f"Buffering starts: {int(player.get('buffering_starts', 0) or 0)}",
        f"Backup switches: {int(player.get('switch_success', 0) or 0)}/{int(player.get('switch_started', 0) or 0)} successful",
        f"Switch setup failures: {int(player.get('switch_failed', 0) or 0)}",
        f"Quality fallbacks: {int(player.get('quality_fallbacks', 0) or 0)}",
        f"Retries scheduled/exhausted: {int(player.get('retries_scheduled', 0) or 0)}/{int(player.get('retry_exhausted', 0) or 0)}",
        f"Network recovered events: {int(player.get('network_recovered', 0) or 0)}",
        "",
        "<b>Playback feedback</b>",
        f"Started: {int(feedback.get('started', 0) or 0)} | Stalled: {int(feedback.get('stalled', 0) or 0)}",
        f"Failed: {int(feedback.get('failed', 0) or 0)} | Recovered: {int(feedback.get('recovered', 0) or 0)}",
        "",
        "<b>Source & alert status</b>",
        f"Probe recoveries: {int(report.get('probe_recoveries', 0) or 0)}",
        f"Open alerts: {int(alerts.get('open', 0) or 0)} | Critical: {int(alerts.get('critical_open', 0) or 0)}",
        f"Resolved alerts: {int(alerts.get('resolved', 0) or 0)}",
    ]
    if sources:
        lines.extend(["", "<b>Most affected match/source pairs</b>"])
        for item in sources[:5]:
            match_id = html.escape(str(item.get("match_id", ""))[:100])
            source_id = html.escape(str(item.get("source_id", ""))[:100])
            label = html.escape(str(item.get("label", ""))[:100])
            lines.append(
                f"• {label} [{match_id}/{source_id}] — "
                f"buffering {int(item.get('buffering', 0) or 0)}, "
                f"switch failures {int(item.get('switch_failed', 0) or 0)}"
            )
    else:
        lines.extend(["", "No Player runtime events were reported for this UTC day."])
    lines.extend([
        "",
        "<i>Telemetry is best-effort and may undercount offline sessions. "
        "Switch success measures setup completion, not first-frame or seamless playback.</i>",
    ])
    return "\n".join(lines)[:3900]


def require_admin(authorization: str | None) -> None:
    require_owner_access(authorization)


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
        "✅ <b>Cricket Guru Telegram connection test</b>\n"
        "Server-side alert notifications are configured."
    )
    if not result.get("sent"):
        raise HTTPException(status_code=502, detail=result.get("reason", "Telegram send failed"))
    return {"ok": True, "sent": True, "message_id": result.get("message_id")}


def build_recovery_notification_message(event: dict[str, Any]) -> str:
    """Format a source recovery notice without exposing URLs or request headers."""
    event_type = str(event.get("event_type", "source_recovered"))
    match_id = html.escape(str(event.get("match_id", "")))
    match_title = html.escape(str(event.get("match_title", "Live match"))[:160])
    source_id = html.escape(str(event.get("source_id", "")))
    source_label = html.escape(str(event.get("source_label", "Stream source"))[:160])
    title = html.escape(str(event.get("title", "Stream source recovery"))[:180])
    details = html.escape(str(event.get("details", ""))[:700])
    if event_type == "probe_recovered":
        heading = "✅ <b>Cricket Guru — SOURCE RECOVERED</b>"
        state = "Server media probe changed this source from degraded/unhealthy to healthy."
    else:
        heading = "🔁 <b>Cricket Guru — BACKUP SWITCH SUCCESS</b>"
        state = "Player reported that playback setup succeeded after switching to this source."
    return (
        f"{heading}\n"
        f"<b>{title}</b>\n"
        f"Match: <code>{match_title}</code> (<code>{match_id}</code>)\n"
        f"Source: <code>{source_label}</code> (<code>{source_id}</code>)\n"
        f"{html.escape(state)}\n"
        f"{details}\n\n"
        "<i>Notice: switch success means player setup completed; it is not a measured first-frame or interruption guarantee.</i>"
    )

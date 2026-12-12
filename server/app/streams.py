"""Per-match stream registry and conservative source health intelligence."""
from __future__ import annotations

import asyncio
import hmac
import hashlib
import ipaddress
import json
import os
import socket
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from .database import connect_sqlite
from .media_probe import probe_http_media
from .sports_source_registry import classify_stream_source_url
from .telegram import (build_daily_recovery_report_message, build_recovery_notification_message, build_reliability_alert_message, send_telegram_message, telegram_status)
from .source_intelligence import (
    annotate_failover_candidate,
    assess_playback_failure_pattern,
    build_admin_review_proposals,
    build_priority_proposal,
    decide_after_probe_recheck,
    failover_recommendation_key,
    historical_domain_metrics,
    match_quality_metrics,
    predict_source_recovery,
    playback_duration_metrics,
    playback_runtime_metrics,
    source_intelligence,
    simulate_failover_decision,
    summarize_ai_decision_trends,
    should_record_automated_probe_decision,
    probe_schedule_interval_seconds,
    advance_recovery_verification,
)

DB_PATH = os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3")
ADMIN_TOKEN = os.getenv("CRICKET_GURU_ADMIN_TOKEN", "")
from .security import require_owner_access

router = APIRouter()


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def db_connect():
    return connect_sqlite(DB_PATH, timeout=20)


def ensure_feedback_schema(db):
    stream_columns = {row["name"] for row in db.execute("PRAGMA table_info(stream_sources)")}
    if stream_columns and "source_type" not in stream_columns:
        db.execute("ALTER TABLE stream_sources ADD COLUMN source_type TEXT NOT NULL DEFAULT 'live'")
    if stream_columns and "added_by" not in stream_columns:
        db.execute("ALTER TABLE stream_sources ADD COLUMN added_by TEXT NOT NULL DEFAULT 'unknown'")
    db.execute("""
        CREATE TABLE IF NOT EXISTS playback_feedback (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          match_id TEXT NOT NULL,
          source_id TEXT NOT NULL,
          event TEXT NOT NULL,
          error_code TEXT NOT NULL DEFAULT '',
          duration_ms INTEGER,
          created_at TEXT NOT NULL
        )
    """)
    columns = {row["name"] for row in db.execute("PRAGMA table_info(playback_feedback)")}
    if "source_host" not in columns:
        # Do not attribute old rows: the URL may have changed since their event.
        db.execute("ALTER TABLE playback_feedback ADD COLUMN source_host TEXT")
    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_playback_feedback_host
        ON playback_feedback(source_host,created_at)
    """)
    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_playback_feedback_source
        ON playback_feedback(match_id, source_id, created_at)
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS playback_runtime_events (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          match_id TEXT NOT NULL,
          source_id TEXT NOT NULL,
          event TEXT NOT NULL,
          detail_code TEXT NOT NULL DEFAULT '',
          duration_ms INTEGER,
          created_at TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_playback_runtime_match
        ON playback_runtime_events(match_id, id DESC)
    """)
    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_playback_runtime_match_time
        ON playback_runtime_events(match_id, created_at)
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS stream_simulation_runs (
          simulation_id TEXT PRIMARY KEY,
          match_id TEXT NOT NULL,
          scenario TEXT NOT NULL,
          result_json TEXT NOT NULL,
          created_at TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_stream_simulation_runs_match
        ON stream_simulation_runs(match_id,created_at)
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS stream_health_events (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          match_id TEXT NOT NULL,
          source_id TEXT NOT NULL,
          previous_health TEXT NOT NULL,
          current_health TEXT NOT NULL,
          reason TEXT NOT NULL DEFAULT '',
          checked_at TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_stream_health_events_source
        ON stream_health_events(match_id, source_id, id DESC)
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS stream_ai_decisions (
          decision_id TEXT PRIMARY KEY,
          match_id TEXT NOT NULL,
          source_id TEXT NOT NULL,
          decision_json TEXT NOT NULL,
          created_at TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_stream_ai_decisions_match_source
        ON stream_ai_decisions(match_id, source_id, created_at DESC)
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS stream_probe_schedules (
          match_id TEXT NOT NULL,
          source_id TEXT NOT NULL,
          next_probe_at TEXT NOT NULL,
          last_probe_at TEXT,
          interval_seconds INTEGER NOT NULL DEFAULT 900,
          last_decision TEXT NOT NULL DEFAULT 'pending',
          updated_at TEXT NOT NULL,
          PRIMARY KEY(match_id,source_id)
        )
    """)
    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_stream_probe_schedules_due
        ON stream_probe_schedules(next_probe_at,match_id,source_id)
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS stream_recovery_verifications (
          match_id TEXT NOT NULL,
          source_id TEXT NOT NULL,
          status TEXT NOT NULL,
          successful_probes INTEGER NOT NULL DEFAULT 0,
          required_successes INTEGER NOT NULL DEFAULT 2,
          first_success_at TEXT,
          last_checked_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          PRIMARY KEY(match_id,source_id)
        )
    """)
    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_stream_recovery_verifications_status
        ON stream_recovery_verifications(status,updated_at DESC)
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS stream_priority_proposals (
          proposal_id TEXT PRIMARY KEY,
          match_id TEXT NOT NULL,
          status TEXT NOT NULL,
          proposal_json TEXT NOT NULL,
          created_at TEXT NOT NULL,
          expires_at TEXT NOT NULL,
          decided_at TEXT,
          decision_note TEXT NOT NULL DEFAULT ''
        )
    """)
    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_stream_priority_proposals_match
        ON stream_priority_proposals(match_id, created_at DESC)
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS stream_reliability_alerts (
          alert_id TEXT PRIMARY KEY,
          dedupe_key TEXT NOT NULL UNIQUE,
          match_id TEXT NOT NULL,
          source_id TEXT NOT NULL,
          alert_type TEXT NOT NULL,
          severity TEXT NOT NULL,
          title TEXT NOT NULL,
          details_json TEXT NOT NULL DEFAULT '{}',
          recommendations_json TEXT NOT NULL DEFAULT '[]',
          status TEXT NOT NULL DEFAULT 'open',
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          acknowledged_at TEXT,
          resolved_at TEXT
        )
    """)
    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_stream_reliability_alerts_status
        ON stream_reliability_alerts(status, updated_at DESC)
    """)
    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_stream_reliability_alerts_match_updated
        ON stream_reliability_alerts(match_id, updated_at DESC)
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS telegram_notification_outbox (
          outbox_id INTEGER PRIMARY KEY AUTOINCREMENT,
          alert_id TEXT NOT NULL UNIQUE,
          payload_json TEXT NOT NULL,
          attempts INTEGER NOT NULL DEFAULT 0,
          next_attempt_at TEXT NOT NULL,
          sent_at TEXT,
          last_error TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_telegram_outbox_pending
        ON telegram_notification_outbox(sent_at, next_attempt_at)
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS telegram_recovery_outbox (
          outbox_id INTEGER PRIMARY KEY AUTOINCREMENT,
          event_key TEXT NOT NULL UNIQUE,
          match_id TEXT NOT NULL,
          source_id TEXT NOT NULL,
          event_type TEXT NOT NULL,
          payload_json TEXT NOT NULL,
          attempts INTEGER NOT NULL DEFAULT 0,
          next_attempt_at TEXT NOT NULL,
          sent_at TEXT,
          last_error TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_telegram_recovery_pending
        ON telegram_recovery_outbox(sent_at,next_attempt_at)
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS telegram_daily_reports (
          report_date TEXT PRIMARY KEY,
          payload_json TEXT NOT NULL,
          attempts INTEGER NOT NULL DEFAULT 0,
          next_attempt_at TEXT NOT NULL,
          sent_at TEXT,
          last_error TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_telegram_daily_reports_pending
        ON telegram_daily_reports(sent_at,next_attempt_at)
    """)



def queue_recovery_notification(db, event_key: str, match_id: str, source_id: str,
                                event_type: str, payload: dict, stamp: str) -> bool:
    """Queue a deduplicated, URL-free recovery notice for the Telegram worker."""
    if event_type not in {"probe_recovered", "player_backup_switch"}:
        return False
    cursor = db.execute("""
        INSERT OR IGNORE INTO telegram_recovery_outbox
          (event_key,match_id,source_id,event_type,payload_json,attempts,
           next_attempt_at,created_at)
        VALUES(?,?,?,?,?,0,?,?)
    """, (event_key, match_id, source_id, event_type,
          json.dumps(payload, ensure_ascii=False), stamp, stamp))
    return cursor.rowcount == 1

def admin(authorization):
    require_owner_access(authorization)


class StreamSourceInput(BaseModel):
    source_id: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9._-]+$")
    label: str = Field(min_length=1, max_length=160)
    url: str = Field(min_length=8, max_length=2048)
    priority: int = Field(default=100, ge=1, le=10000)
    approved: bool = False
    quality_urls: dict[str, str] = Field(default_factory=dict)
    source_type: str = Field(default="live", pattern=r"^(live|preview)$")


class MatchAutoLiveInput(BaseModel):
    enabled: bool


class StreamPlaylistImportInput(BaseModel):
    content: str | None = Field(default=None, max_length=2_000_000)
    playlist_url: str | None = Field(default=None, max_length=2048)
    priority_start: int = Field(default=100, ge=1, le=10000)


class StreamSourceControl(BaseModel):
    enabled: bool | None = None
    approved: bool | None = None
    priority: int | None = Field(default=None, ge=1, le=10000)


class StreamFailureSimulationInput(BaseModel):
    scenario: str = Field(pattern=r"^(network_timeout|http_5xx|buffering_timeout|decoder_error)$")


class PlaybackFeedbackInput(BaseModel):
    event: str = Field(pattern=r"^(started|stalled|failed|recovered)$")
    error_code: str = Field(default="", max_length=80)
    duration_ms: int | None = Field(default=None, ge=0, le=600000)

class PlaybackRuntimeEventInput(BaseModel):
    event: str = Field(pattern=r"^(buffering_start|buffering_end|source_switch_start|source_switch_success|source_switch_failure|quality_fallback|retry_scheduled|retry_exhausted|network_recovered)$")
    detail_code: str = Field(default="", max_length=80)
    duration_ms: int | None = Field(default=None, ge=0, le=600000)


class DailyReportRequestInput(BaseModel):
    report_date: str | None = Field(default=None, max_length=10)
    resend: bool = False


def validate_public_url(url: str):
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("A valid HTTP(S) URL without embedded credentials is required")
        host = parsed.hostname.rstrip(".").lower()
        if host == "localhost" or host.endswith((".localhost", ".local")):
            raise ValueError("Local hosts are blocked")
        try:
            addresses = {ipaddress.ip_address(host)}
        except ValueError:
            addresses = {
                ipaddress.ip_address(item[4][0])
                for item in socket.getaddrinfo(
                    host, parsed.port or (443 if parsed.scheme == "https" else 80),
                    type=socket.SOCK_STREAM,
                )
            }
        if not addresses or any(not address.is_global for address in addresses):
            raise ValueError("Private or reserved network addresses are blocked")
    except (ValueError, OSError, socket.gaierror) as exc:
        raise HTTPException(422, detail=f"Unsafe or invalid source URL: {exc}") from exc


def validate_stream_url(url: str):
    try:
        classify_stream_source_url(url)
        if urlsplit(url.strip()).scheme.lower() in {"http", "https"}:
            validate_public_url(url)
    except ValueError as exc:
        raise HTTPException(422, detail=f"Unsafe or invalid stream URL: {exc}") from exc


def feedback_metrics(db, match_id: str, source_id: str):
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat()
    rows = db.execute("""
        SELECT event, COUNT(*) AS amount,
               AVG(duration_ms) AS average_duration_ms,
               SUM(duration_ms) AS total_duration_ms
        FROM playback_feedback
        WHERE match_id=? AND source_id=? AND created_at>=?
        GROUP BY event
    """, (match_id, source_id, cutoff)).fetchall()
    counts = {row["event"]: int(row["amount"]) for row in rows}
    duration_summary = playback_duration_metrics(rows)
    started = counts.get("started", 0)
    stalled = counts.get("stalled", 0)
    failed = counts.get("failed", 0)
    recovered = counts.get("recovered", 0)
    # Viewer reports are anonymous and can be noisy. This score is advisory only.
    denominator = started + stalled + failed + recovered
    score = None
    if denominator:
        score = round(max(0, min(100, 100 * (started + recovered) / denominator)), 1)
    return {
        "feedback_window_minutes": 15,
        "feedback_started": started,
        "feedback_stalled": stalled,
        "feedback_failed": failed,
        "feedback_recovered": recovered,
        "feedback_sample_count": denominator,
        "feedback_score": score,
        **duration_summary,
    }


def historical_domain_index(db):
    """Build a bounded 12-hour domain history from feedback URL snapshots."""
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=12)).isoformat()
    rows = db.execute("""
        SELECT source_host,match_id,event,COUNT(*) AS amount
        FROM playback_feedback
        WHERE source_host IS NOT NULL AND source_host!='' AND created_at>=?
        GROUP BY source_host,match_id,event
        LIMIT 5000
    """, (cutoff,)).fetchall()
    index = {}
    for row in rows:
        index.setdefault(str(row["source_host"]).lower(), []).append({
            "match_id": row["match_id"],
            "event": row["event"],
            "amount": int(row["amount"] or 0),
        })
    return index


def enrich_source(db, match_id: str, row, history_index=None):
    item = dict(row)
    item.update(feedback_metrics(db, match_id, item["source_id"]))
    parsed_host = urlsplit(str(item.get("url") or "")).hostname
    history = historical_domain_metrics(
        history_index or {}, parsed_host.lower() if parsed_host else None, match_id,
    )
    item.update(history)
    probe_health = item.get("health", "pending")
    sample_count = item["feedback_sample_count"]
    failures = item["feedback_failed"] + item["feedback_stalled"]
    if probe_health == "unhealthy":
        label = "probe_unhealthy"
    elif probe_health == "degraded":
        label = "probe_degraded"
    elif sample_count >= 5 and failures >= 4 and failures / sample_count >= 0.6:
        label = "viewer_reports_weak"
    elif probe_health == "healthy":
        label = "healthy"
    else:
        label = "pending"
    item["reliability_label"] = label
    item.update(source_intelligence(
        str(probe_health), sample_count,
        item["feedback_failed"], item["feedback_stalled"],
        item["feedback_recovered"],
        historical_domain_score=history["historical_domain_score"],
        historical_domain_sample_count=history["historical_domain_sample_count"],
        historical_domain_match_count=history["historical_domain_match_count"],
        consecutive_probe_failures=item.get("consecutive_failures", 0),
    ))
    # This score is advisory only: it never mutates stored priority,
    # approval, enabled state, or server probe health.
    return item


def purge_expired_operational_data(reference_time: datetime | None = None) -> dict:
    """Keep match-linked operational history for at most 12 hours.

    Persistent channel definitions and current channel health are deliberately
    preserved; only channel transition history is time-limited.
    """
    current = reference_time or datetime.now(timezone.utc)
    cutoff = (current - timedelta(hours=12)).isoformat()
    deleted: dict[str, int] = {}
    with db_connect() as db:
        ensure_feedback_schema(db)
        time_columns = {
            "playback_feedback": "created_at",
            "playback_runtime_events": "created_at",
            "stream_simulation_runs": "created_at",
            "stream_health_events": "checked_at",
            "stream_priority_proposals": "created_at",
            "telegram_notification_outbox": "created_at",
            "telegram_recovery_outbox": "created_at",
            "telegram_daily_reports": "created_at",
        }
        for table, column in time_columns.items():
            cursor = db.execute(
                f"DELETE FROM {table} WHERE {column} < ?", (cutoff,)
            )
            deleted[table] = max(0, cursor.rowcount)
        # Resolved alerts are history; unresolved alerts remain actionable.
        cursor = db.execute(
            "DELETE FROM stream_reliability_alerts "
            "WHERE status='resolved' AND COALESCE(resolved_at,updated_at,created_at) < ?",
            (cutoff,),
        )
        deleted["stream_reliability_alerts"] = max(0, cursor.rowcount)
        db.commit()

    # Keep only current channel source state; discard old transition history.
    try:
        from .channels import ensure_schema as ensure_channel_schema
        ensure_channel_schema()
        with db_connect() as db:
            cursor = db.execute(
                "DELETE FROM channel_source_events WHERE created_at < ?", (cutoff,)
            )
            deleted["channel_source_events"] = max(0, cursor.rowcount)
            db.commit()
    except sqlite3.Error:
        # A channel-history cleanup failure must be visible to the worker and
        # retried on the next cycle, rather than silently ignored.
        raise
    return {"cutoff": cutoff, "deleted": deleted}


def check_stream_reliability_alerts() -> dict:
    """Create or resolve advisory alerts from live source health and Player evidence."""
    stamp = now()
    freshness_cutoff = (datetime.now(timezone.utc) - timedelta(seconds=180)).isoformat()
    feedback_cutoff = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat()
    with db_connect() as db:
        ensure_feedback_schema(db)
        sources = db.execute("""
            SELECT s.match_id,s.source_id,s.label,s.health,s.consecutive_failures,
                   s.checked_at,s.last_error
            FROM stream_sources s
            JOIN matches m ON m.id=s.match_id
            WHERE m.status='live' AND s.enabled=1
            ORDER BY s.match_id,s.priority LIMIT 500
        """).fetchall()
        created_or_updated = 0
        resolved = 0
        for source in sources:
            match_id = str(source["match_id"])
            source_id = str(source["source_id"])
            health = str(source["health"] or "pending")
            feedback = db.execute("""
                SELECT COUNT(*) AS samples,
                  SUM(CASE WHEN event IN ('failed','stalled') THEN 1 ELSE 0 END) AS failures
                FROM playback_feedback
                WHERE match_id=? AND source_id=? AND created_at>=?
            """, (match_id, source_id, feedback_cutoff)).fetchone()
            runtime = db.execute("""
                SELECT
                  SUM(CASE WHEN event='buffering_start' THEN 1 ELSE 0 END) AS buffering,
                  SUM(CASE WHEN event='source_switch_start' THEN 1 ELSE 0 END) AS switch_started,
                  SUM(CASE WHEN event='source_switch_failure' THEN 1 ELSE 0 END) AS switch_failed,
                  SUM(CASE WHEN event='retry_exhausted' THEN 1 ELSE 0 END) AS retry_exhausted
                FROM playback_runtime_events
                WHERE match_id=? AND source_id=? AND created_at>=?
            """, (match_id, source_id, feedback_cutoff)).fetchone()
            samples = int(feedback["samples"] or 0)
            failures = int(feedback["failures"] or 0)
            buffering = int(runtime["buffering"] or 0)
            switch_started = int(runtime["switch_started"] or 0)
            switch_failed = int(runtime["switch_failed"] or 0)
            retry_exhausted = int(runtime["retry_exhausted"] or 0)
            active = {}

            if health == "unhealthy":
                active["probe_unhealthy"] = (
                    "critical", "Source probe reports unhealthy",
                    f"Server probe marked this source unhealthy after {int(source['consecutive_failures'] or 0)} consecutive failures. Last error: {source['last_error'] or 'not provided'}",
                )
            elif health == "degraded":
                active["probe_degraded"] = (
                    "warning", "Source probe reports degraded",
                    f"Server probe recorded {int(source['consecutive_failures'] or 0)} consecutive failure(s). Last error: {source['last_error'] or 'not provided'}",
                )

            if samples >= 5 and failures >= 4 and failures / samples >= 0.6:
                active["viewer_failure_rate"] = (
                    "warning", "Repeated viewer playback failures",
                    f"{failures} failed/stalled reports from {samples} feedback events in the last 15 minutes. Viewer reports are advisory, not probe truth.",
                )
            if retry_exhausted >= 2:
                active["retry_exhaustion"] = (
                    "critical", "Player repeatedly exhausted retries",
                    f"Player reported {retry_exhausted} exhausted retry event(s) in the last 15 minutes.",
                )
            if switch_started >= 4 and switch_failed / max(1, switch_started) >= 0.5:
                active["switch_failure_rate"] = (
                    "warning", "Repeated backup switch setup failures",
                    f"{switch_failed} failed switch setup event(s) across {switch_started} attempts in the last 15 minutes.",
                )
            if buffering >= 5:
                active["repeated_buffering"] = (
                    "warning", "Repeated playback buffering",
                    f"Player reported {buffering} buffering start event(s) in the last 15 minutes.",
                )

            backups = db.execute("""
                SELECT source_id,label,health,checked_at,priority
                FROM stream_sources
                WHERE match_id=? AND source_id!=? AND approved=1 AND enabled=1
                  AND health='healthy' AND checked_at IS NOT NULL AND checked_at>=?
                ORDER BY priority ASC LIMIT 5
            """, (match_id, source_id, freshness_cutoff)).fetchall()
            recommendations = [{
                "source_id": row["source_id"],
                "label": row["label"],
                "health": row["health"],
                "checked_at": row["checked_at"],
                "priority": row["priority"],
                "reason": "Same-match source is approved, enabled, healthy, and recently probed",
            } for row in backups]

            for alert_type, (severity, title, details) in active.items():
                dedupe_key = f"{match_id}:{source_id}:{alert_type}"
                previous = db.execute(
                    "SELECT status FROM stream_reliability_alerts WHERE dedupe_key=?",
                    (dedupe_key,),
                ).fetchone()
                should_notify = previous is None or previous["status"] == "resolved"
                alert_id = uuid.uuid4().hex
                db.execute("""
                    INSERT INTO stream_reliability_alerts
                      (alert_id,dedupe_key,match_id,source_id,alert_type,severity,title,
                       details_json,recommendations_json,status,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,'open',?,?)
                    ON CONFLICT(dedupe_key) DO UPDATE SET
                      severity=excluded.severity,title=excluded.title,
                      details_json=excluded.details_json,
                      recommendations_json=excluded.recommendations_json,
                      status=CASE WHEN stream_reliability_alerts.status='resolved'
                                  THEN 'open' ELSE stream_reliability_alerts.status END,
                      acknowledged_at=CASE WHEN stream_reliability_alerts.status='resolved'
                                            THEN NULL ELSE stream_reliability_alerts.acknowledged_at END,
                      resolved_at=NULL,updated_at=excluded.updated_at
                """, (
                    alert_id, dedupe_key, match_id, source_id, alert_type,
                    severity, title, json.dumps({"message": details, "feedback_samples": samples,
                    "feedback_failures": failures, "buffering_events": buffering,
                    "switch_attempts": switch_started, "switch_failures": switch_failed,
                    "retry_exhausted": retry_exhausted}, ensure_ascii=False),
                    json.dumps(recommendations, ensure_ascii=False), stamp, stamp,
                ))
                if should_notify:
                    alert_payload = {
                        "severity": severity,
                        "title": title,
                        "match_id": match_id,
                        "source_id": source_id,
                        "alert_type": alert_type,
                        "details": {"message": details},
                        "recommendations": recommendations,
                    }
                    db.execute("""
                        INSERT OR IGNORE INTO telegram_notification_outbox
                          (alert_id,payload_json,attempts,next_attempt_at,created_at)
                        VALUES(?,?,0,?,?)
                    """, (alert_id, json.dumps(alert_payload, ensure_ascii=False), stamp, stamp))
                created_or_updated += 1

            existing = db.execute("""
                SELECT alert_id,alert_type FROM stream_reliability_alerts
                WHERE match_id=? AND source_id=? AND status IN ('open','acknowledged')
            """, (match_id, source_id)).fetchall()
            for old in existing:
                if old["alert_type"] not in active:
                    db.execute("""
                        UPDATE stream_reliability_alerts
                        SET status='resolved',resolved_at=?,updated_at=?
                        WHERE alert_id=? AND status IN ('open','acknowledged')
                    """, (stamp, stamp, old["alert_id"]))
                    resolved += 1

        # If a match is no longer live or a source has been disabled/deleted,
        # close its outstanding alert rather than leaving a stale warning open.
        db.execute("""
            UPDATE stream_reliability_alerts
            SET status='resolved',resolved_at=?,updated_at=?
            WHERE status IN ('open','acknowledged')
              AND NOT EXISTS (
                SELECT 1 FROM stream_sources s JOIN matches m ON m.id=s.match_id
                WHERE s.match_id=stream_reliability_alerts.match_id
                  AND s.source_id=stream_reliability_alerts.source_id
                  AND s.enabled=1 AND m.status='live'
              )
        """, (stamp, stamp))
    telegram_result = dispatch_pending_telegram_notifications()
    return {"checked_sources": len(sources), "alerts_created_or_updated": created_or_updated,
            "alerts_resolved": resolved, **telegram_result, "checked_at": stamp}


def queue_daily_telegram_recovery_report(report_date: str | None = None) -> dict:
    """Queue one report for the trailing 12-hour window; never query older history."""
    current = datetime.now(timezone.utc)
    try:
        report_hour = int(os.getenv("CRICKET_GURU_TELEGRAM_DAILY_REPORT_UTC_HOUR", "9"))
    except ValueError:
        report_hour = 9
    report_hour = min(max(report_hour, 0), 23)
    if current.hour < report_hour and report_date is None:
        return {"queued": False, "reason": "waiting_for_daily_report_hour"}
    report_date = report_date or current.date().isoformat()
    if report_date != current.date().isoformat():
        return {"queued": False, "reason": "only_current_utc_day_is_available"}
    end = current
    start = current - timedelta(hours=12)
    start, end = start.isoformat(), end.isoformat()
    with db_connect() as db:
        ensure_feedback_schema(db)
        runtime = db.execute("""
            SELECT
              SUM(CASE WHEN event='buffering_start' THEN 1 ELSE 0 END) AS buffering_starts,
              SUM(CASE WHEN event='source_switch_start' THEN 1 ELSE 0 END) AS switch_started,
              SUM(CASE WHEN event='source_switch_success' THEN 1 ELSE 0 END) AS switch_success,
              SUM(CASE WHEN event='source_switch_failure' THEN 1 ELSE 0 END) AS switch_failed,
              SUM(CASE WHEN event='quality_fallback' THEN 1 ELSE 0 END) AS quality_fallbacks,
              SUM(CASE WHEN event='retry_scheduled' THEN 1 ELSE 0 END) AS retries_scheduled,
              SUM(CASE WHEN event='retry_exhausted' THEN 1 ELSE 0 END) AS retry_exhausted,
              SUM(CASE WHEN event='network_recovered' THEN 1 ELSE 0 END) AS network_recovered
            FROM playback_runtime_events WHERE created_at>=? AND created_at<?
        """, (start, end)).fetchone()
        feedback = db.execute("""
            SELECT
              SUM(CASE WHEN event='started' THEN 1 ELSE 0 END) AS started,
              SUM(CASE WHEN event='stalled' THEN 1 ELSE 0 END) AS stalled,
              SUM(CASE WHEN event='failed' THEN 1 ELSE 0 END) AS failed,
              SUM(CASE WHEN event='recovered' THEN 1 ELSE 0 END) AS recovered
            FROM playback_feedback WHERE created_at>=? AND created_at<?
        """, (start, end)).fetchone()
        alerts = db.execute("""
            SELECT
              SUM(CASE WHEN status IN ('open','acknowledged')
                        AND created_at>=? AND created_at<? THEN 1 ELSE 0 END) AS open_count,
              SUM(CASE WHEN status IN ('open','acknowledged') AND severity='critical'
                        AND created_at>=? AND created_at<? THEN 1 ELSE 0 END) AS critical_open,
              (SELECT COUNT(*) FROM stream_reliability_alerts
               WHERE status='resolved' AND resolved_at>=? AND resolved_at<?) AS resolved_count
            FROM stream_reliability_alerts
        """, (start, end, start, end, start, end)).fetchone()
        probe_recoveries = db.execute("""
            SELECT COUNT(*) AS n FROM stream_health_events
            WHERE previous_health IN ('degraded','unhealthy')
              AND current_health='healthy' AND checked_at>=? AND checked_at<?
        """, (start, end)).fetchone()["n"]
        top_sources = db.execute("""
            SELECT r.match_id,r.source_id,COALESCE(s.label,r.source_id) AS label,
              SUM(CASE WHEN r.event='buffering_start' THEN 1 ELSE 0 END) AS buffering,
              SUM(CASE WHEN r.event='source_switch_failure' THEN 1 ELSE 0 END) AS switch_failed
            FROM playback_runtime_events r
            LEFT JOIN stream_sources s ON s.match_id=r.match_id AND s.source_id=r.source_id
            WHERE r.created_at>=? AND r.created_at<?
            GROUP BY r.match_id,r.source_id
            HAVING buffering>0 OR switch_failed>0
            ORDER BY switch_failed DESC,buffering DESC LIMIT 5
        """, (start, end)).fetchall()
        number = lambda row, key: int(row[key] or 0)
        payload = {
            "report_date": report_date,
            "window_hours": 12,
            "player": {key: number(runtime, key) for key in (
                "buffering_starts","switch_started","switch_success","switch_failed",
                "quality_fallbacks","retries_scheduled","retry_exhausted","network_recovered")},
            "playback_feedback": {key: number(feedback, key) for key in
                ("started","stalled","failed","recovered")},
            "alerts": {"open": number(alerts, "open_count"),
                       "critical_open": number(alerts, "critical_open"),
                       "resolved": number(alerts, "resolved_count")},
            "probe_recoveries": int(probe_recoveries or 0),
            "top_sources": [dict(row) for row in top_sources],
        }
        cursor = db.execute("""
            INSERT OR IGNORE INTO telegram_daily_reports
              (report_date,payload_json,next_attempt_at,created_at)
            VALUES(?,?,?,?)
        """, (report_date, json.dumps(payload, separators=(",", ":")), now(), now()))
        return {"queued": cursor.rowcount == 1, "report_date": report_date}


def daily_telegram_report_status(limit: int = 20) -> dict:
    """Return safe delivery state and surface repeated failures to admins."""
    with db_connect() as db:
        ensure_feedback_schema(db)
        rows = db.execute("""
            SELECT report_date,attempts,next_attempt_at,sent_at,last_error,created_at
            FROM telegram_daily_reports ORDER BY report_date DESC LIMIT ?
        """, (min(max(limit, 1), 100),)).fetchall()
        totals = db.execute("""
            SELECT COUNT(*) AS total,
              SUM(CASE WHEN sent_at IS NOT NULL THEN 1 ELSE 0 END) AS sent,
              SUM(CASE WHEN sent_at IS NULL AND attempts<3 THEN 1 ELSE 0 END) AS pending,
              SUM(CASE WHEN sent_at IS NULL AND attempts>=3 THEN 1 ELSE 0 END) AS failed_attention
            FROM telegram_daily_reports
        """).fetchone()
    reports = []
    for row in rows:
        attempts = int(row["attempts"] or 0)
        sent = bool(row["sent_at"])
        reports.append({
            "report_date": row["report_date"], "status": "sent" if sent else
                ("needs_attention" if attempts >= 3 else "pending"),
            "attempts": attempts, "next_attempt_at": row["next_attempt_at"],
            "sent_at": row["sent_at"], "last_error": row["last_error"],
            "created_at": row["created_at"],
        })
    attention = int(totals["failed_attention"] or 0)
    telegram = telegram_status()
    return {
        "telegram_configured": bool(telegram["configured"]),
        "telegram_enabled": bool(telegram["enabled"]),
        "total_reports": int(totals["total"] or 0),
        "sent_reports": int(totals["sent"] or 0),
        "pending_reports": int(totals["pending"] or 0),
        "reports_needing_attention": attention,
        "delivery_health": "needs_attention" if attention else (
            "not_configured" if not telegram["configured"] else
            ("disabled" if not telegram["enabled"] else "ok")),
        "reports": reports,
        "note": "A report with three or more failed delivery attempts needs admin review. Error text is provider status only; secrets and URLs are never returned.",
    }


def request_daily_telegram_recovery_report(report_date: str | None = None, resend: bool = False) -> dict:
    """Queue a report for the current trailing 12-hour window only."""
    today = datetime.now(timezone.utc).date()
    if report_date is None:
        report_date = today.isoformat()
    try:
        parsed = datetime.strptime(report_date, "%Y-%m-%d").date()
        if parsed.isoformat() != report_date:
            raise ValueError("non-canonical date")
    except (TypeError, ValueError):
        raise HTTPException(422, "report_date must use YYYY-MM-DD")
    if parsed != today:
        raise HTTPException(422, "Only the current UTC day is available under the 12-hour retention policy")
    queued = queue_daily_telegram_recovery_report(report_date)
    if not queued.get("queued") and resend:
        with db_connect() as db:
            ensure_feedback_schema(db)
            cursor = db.execute("""
                UPDATE telegram_daily_reports
                SET sent_at=NULL,attempts=0,next_attempt_at=?,last_error=''
                WHERE report_date=?
            """, (now(), report_date))
        queued = {"queued": cursor.rowcount == 1, "report_date": report_date,
                  "resent": cursor.rowcount == 1}
    if not queued.get("queued"):
        return {"ok": True, "queued": False, "report_date": report_date,
                "reason": "already_queued_or_sent", **daily_telegram_report_status(5)}
    delivery = dispatch_pending_telegram_daily_reports(limit=1)
    status = daily_telegram_report_status(5)
    return {"ok": True, "queued": True, "report_date": report_date,
            "delivery": delivery, "status": status}


@router.get("/v1/telegram/daily-reports")
def telegram_daily_reports_status(
    limit: int = 20,
    authorization: str | None = Header(default=None),
):
    admin(authorization)
    if limit < 1 or limit > 100:
        raise HTTPException(422, "limit must be between 1 and 100")
    return daily_telegram_report_status(limit)


@router.post("/v1/telegram/daily-reports/request")
def telegram_daily_report_request(
    payload: DailyReportRequestInput,
    authorization: str | None = Header(default=None),
):
    admin(authorization)
    return request_daily_telegram_recovery_report(payload.report_date, payload.resend)


@router.get("/v1/telegram/notification-outbox")
def telegram_notification_outbox_status(
    limit: int = 50,
    authorization: str | None = Header(default=None),
):
    """Owner-only status for queued worker failure/slow/recovery alerts; never exposes raw payloads."""
    admin(authorization)
    if limit < 1 or limit > 100:
        raise HTTPException(422, "limit must be between 1 and 100")
    with db_connect() as db:
        ensure_feedback_schema(db)
        rows = db.execute("""
            SELECT alert_id,payload_json,attempts,next_attempt_at,sent_at,last_error,created_at
            FROM telegram_notification_outbox
            ORDER BY outbox_id DESC LIMIT 500
        """).fetchall()
    alerts = []
    for row in rows:
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except (TypeError, ValueError):
            continue
        if payload.get("title") not in {"Worker Phase Failed", "Worker Phase Slow Warning", "Worker Phase Recovered"}:
            continue
        attempts = int(row["attempts"] or 0)
        sent = bool(row["sent_at"])
        alerts.append({
            "alert_id": row["alert_id"],
            "title": str(payload.get("title", "Worker Alert"))[:100],
            "phase": str(payload.get("source_id", ""))[:100],
            "message": str((payload.get("details") or {}).get("message", ""))[:500],
            "status": "sent" if sent else ("needs_attention" if attempts >= 3 else "pending"),
            "attempts": attempts,
            "next_attempt_at": row["next_attempt_at"],
            "sent_at": row["sent_at"],
            "last_error": str(row["last_error"] or "")[:120],
            "created_at": row["created_at"],
        })
        if len(alerts) >= limit:
            break
    total = len(alerts)
    sent_count = sum(1 for item in alerts if item["status"] == "sent")
    attention = sum(1 for item in alerts if item["status"] == "needs_attention")
    pending = total - sent_count - attention
    telegram = telegram_status()
    return {
        "telegram_configured": bool(telegram.get("configured")),
        "telegram_enabled": bool(telegram.get("enabled")),
        "total_alerts": total,
        "sent_alerts": sent_count,
        "pending_alerts": pending,
        "alerts_needing_attention": attention,
        "delivery_health": "needs_attention" if attention else (
            "not_configured" if not telegram.get("configured") else
            ("disabled" if not telegram.get("enabled") else "ok")),
        "alerts": alerts,
        "retention_hours": 12,
        "note": "Worker failure, slow-phase, and recovery alerts use the existing shared Telegram outbox retry and 12-hour retention.",
    }


def dispatch_pending_telegram_daily_reports(limit: int = 1) -> dict:
    """Send queued daily reports with bounded exponential retry."""
    status = telegram_status()
    if not status["configured"] or not status["enabled"]:
        return {"telegram_daily_reports_sent": 0, "telegram_daily_report_failures": 0,
                "telegram_daily_reports_waiting": 0}
    with db_connect() as db:
        ensure_feedback_schema(db)
        rows = db.execute("""
            SELECT report_date,payload_json,attempts FROM telegram_daily_reports
            WHERE sent_at IS NULL AND next_attempt_at<=?
            ORDER BY report_date LIMIT ?
        """, (now(), min(max(limit, 1), 5))).fetchall()
    sent = failed = 0
    for row in rows:
        try:
            payload = json.loads(row["payload_json"])
            result = send_telegram_message(build_daily_recovery_report_message(payload))
        except (ValueError, TypeError):
            result = {"sent": False, "reason": "invalid_daily_report_payload"}
        if result.get("sent"):
            with db_connect() as db:
                db.execute("""
                    UPDATE telegram_daily_reports SET sent_at=?,last_error=''
                    WHERE report_date=? AND sent_at IS NULL
                """, (now(), row["report_date"]))
            sent += 1
            continue
        attempts = int(row["attempts"] or 0) + 1
        delay = min(3600, 60 * (2 ** min(attempts - 1, 6)))
        next_attempt = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()
        reason = str(result.get("reason", "telegram_send_failed"))[:120]
        with db_connect() as db:
            db.execute("""
                UPDATE telegram_daily_reports
                SET attempts=?,next_attempt_at=?,last_error=?
                WHERE report_date=? AND sent_at IS NULL
            """, (attempts, next_attempt, reason, row["report_date"]))
        failed += 1
    return {"telegram_daily_reports_sent": sent, "telegram_daily_report_failures": failed,
            "telegram_daily_reports_waiting": len(rows) - sent}


def dispatch_pending_telegram_notifications(limit: int = 5) -> dict:
    """Deliver queued alert messages with bounded exponential retry."""
    stamp = now()
    status = telegram_status()
    if not status["configured"] or not status["enabled"]:
        return {"telegram_notifications_pending": 0, "telegram_notifications_sent": 0,
                "telegram_send_failures": 0, "telegram_delivery": "not_configured_or_disabled"}
    with db_connect() as db:
        ensure_feedback_schema(db)
        pending = db.execute("""
            SELECT outbox_id,alert_id,payload_json,attempts
            FROM telegram_notification_outbox
            WHERE sent_at IS NULL AND next_attempt_at<=?
            ORDER BY outbox_id LIMIT ?
        """, (stamp, min(max(limit, 1), 100))).fetchall()
    sent = 0
    failed = 0
    for row in pending:
        try:
            payload = json.loads(row["payload_json"])
            result = send_telegram_message(build_reliability_alert_message(payload))
        except (ValueError, TypeError):
            result = {"sent": False, "reason": "invalid_queued_payload"}
        if result.get("sent"):
            with db_connect() as db:
                db.execute("""
                    UPDATE telegram_notification_outbox
                    SET sent_at=?,last_error=''
                    WHERE outbox_id=? AND sent_at IS NULL
                """, (now(), row["outbox_id"]))
            sent += 1
            continue
        reason = str(result.get("reason", "telegram_send_failed"))[:120]
        attempts = int(row["attempts"] or 0) + 1
        delay = min(3600, 60 * (2 ** min(attempts - 1, 6)))
        next_attempt = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()
        with db_connect() as db:
            db.execute("""
                UPDATE telegram_notification_outbox
                SET attempts=?,next_attempt_at=?,last_error=?
                WHERE outbox_id=? AND sent_at IS NULL
            """, (attempts, next_attempt, reason, row["outbox_id"]))
        failed += 1
    recovery = dispatch_pending_telegram_recovery_notifications(limit=limit)
    return {
        "telegram_notifications_pending": len(pending) - sent,
        "telegram_notifications_sent": sent,
        "telegram_send_failures": failed,
        **recovery,
    }


def dispatch_pending_telegram_recovery_notifications(limit: int = 5) -> dict:
    """Deliver recovery notices with the same bounded retry policy as alerts."""
    stamp = now()
    status = telegram_status()
    if not status["configured"] or not status["enabled"]:
        return {"telegram_recovery_pending": 0, "telegram_recovery_sent": 0,
                "telegram_recovery_failures": 0}
    with db_connect() as db:
        ensure_feedback_schema(db)
        pending = db.execute("""
            SELECT outbox_id,payload_json,attempts FROM telegram_recovery_outbox
            WHERE sent_at IS NULL AND next_attempt_at<=?
            ORDER BY outbox_id LIMIT ?
        """, (stamp, min(max(limit, 1), 100))).fetchall()
    sent = failed = 0
    for row in pending:
        try:
            payload = json.loads(row["payload_json"])
            result = send_telegram_message(build_recovery_notification_message(payload))
        except (ValueError, TypeError):
            result = {"sent": False, "reason": "invalid_recovery_payload"}
        if result.get("sent"):
            with db_connect() as db:
                db.execute("""
                    UPDATE telegram_recovery_outbox SET sent_at=?,last_error=''
                    WHERE outbox_id=? AND sent_at IS NULL
                """, (now(), row["outbox_id"]))
            sent += 1
            continue
        attempts = int(row["attempts"] or 0) + 1
        delay = min(3600, 60 * (2 ** min(attempts - 1, 6)))
        next_attempt = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()
        reason = str(result.get("reason", "telegram_send_failed"))[:120]
        with db_connect() as db:
            db.execute("""
                UPDATE telegram_recovery_outbox
                SET attempts=?,next_attempt_at=?,last_error=?
                WHERE outbox_id=? AND sent_at IS NULL
            """, (attempts, next_attempt, reason, row["outbox_id"]))
        failed += 1
    return {
        "telegram_recovery_pending": len(pending) - sent,
        "telegram_recovery_sent": sent,
        "telegram_recovery_failures": failed,
    }


@router.post("/v1/streams/reliability-alerts/check")
def check_reliability_alerts_now(authorization: str | None = Header(default=None)):
    admin(authorization)
    return check_stream_reliability_alerts()


@router.get("/v1/streams/reliability-alerts")
def list_reliability_alerts(
    status: str = "open",
    limit: int = 100,
    authorization: str | None = Header(default=None),
):
    admin(authorization)
    if status not in {"open", "acknowledged", "resolved", "all"}:
        raise HTTPException(422, detail="status must be open, acknowledged, resolved, or all")
    limit = min(max(limit, 1), 200)
    with db_connect() as db:
        ensure_feedback_schema(db)
        if status == "all":
            rows = db.execute("""
                SELECT * FROM stream_reliability_alerts
                ORDER BY updated_at DESC LIMIT ?
            """, (limit,)).fetchall()
        else:
            rows = db.execute("""
                SELECT * FROM stream_reliability_alerts WHERE status=?
                ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END,
                         updated_at DESC LIMIT ?
            """, (status, limit)).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["details"] = json.loads(item.pop("details_json") or "{}")
        item["recommendations"] = json.loads(item.pop("recommendations_json") or "[]")
        result.append(item)
    return {"alerts": result, "count": len(result), "status_filter": status}


@router.post("/v1/streams/reliability-alerts/{alert_id}/acknowledge")
def acknowledge_reliability_alert(
    alert_id: str,
    authorization: str | None = Header(default=None),
):
    admin(authorization)
    stamp = now()
    with db_connect() as db:
        ensure_feedback_schema(db)
        cursor = db.execute("""
            UPDATE stream_reliability_alerts
            SET status='acknowledged',acknowledged_at=?,updated_at=?
            WHERE alert_id=? AND status='open'
        """, (stamp, stamp, alert_id))
        if cursor.rowcount == 0:
            row = db.execute(
                "SELECT status FROM stream_reliability_alerts WHERE alert_id=?",
                (alert_id,),
            ).fetchone()
            if row is None:
                raise HTTPException(404, detail="Alert not found")
            if row["status"] != "acknowledged":
                raise HTTPException(409, detail=f"Alert is already {row['status']}")
    return {"ok": True, "alert_id": alert_id, "status": "acknowledged"}


@router.post("/v1/matches/{match_id}/streams")
def add_stream(match_id: str, payload: StreamSourceInput,
               authorization: str | None = Header(default=None)):
    admin(authorization)
    validate_stream_url(payload.url)
    allowed_qualities = {"240p", "360p", "480p", "720p", "1080p"}
    if len(payload.quality_urls) > 5 or any(
        key not in allowed_qualities or not isinstance(value, str) or len(value) > 2048
        for key, value in payload.quality_urls.items()
    ):
        raise HTTPException(422, detail="Quality URLs must use 240p, 360p, 480p, 720p or 1080p labels")
    for quality_url in payload.quality_urls.values():
        validate_public_url(quality_url)
    with db_connect() as db:
        ensure_feedback_schema(db)
        if not db.execute("SELECT 1 FROM matches WHERE id=?", (match_id,)).fetchone():
            raise HTTPException(404, "Match not found; create the match first")
        db.execute("""
            INSERT INTO stream_sources
              (match_id,source_id,label,url,priority,approved,enabled,health,quality_urls,source_type,added_by,updated_at)
            VALUES(?,?,?,?,?,?,1,'pending',?,?,'admin',?)
            ON CONFLICT(match_id,source_id) DO UPDATE SET
              label=excluded.label,url=excluded.url,priority=excluded.priority,
              approved=excluded.approved,enabled=1,health='pending',
              quality_urls=excluded.quality_urls,source_type=excluded.source_type,
              consecutive_failures=0,last_error=NULL,checked_at=NULL,
              updated_at=excluded.updated_at
        """, (match_id, payload.source_id, payload.label, payload.url,
              payload.priority, int(payload.approved), json.dumps(payload.quality_urls),
              payload.source_type, now()))
    return {"ok": True, "match_id": match_id, "source_id": payload.source_id,
            "source_type": payload.source_type, "health": "pending"}


def ensure_match_auto_live_schema(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS match_auto_live (
          match_id TEXT PRIMARY KEY,
          enabled INTEGER NOT NULL DEFAULT 0,
          updated_at TEXT NOT NULL,
          last_triggered_at TEXT,
          last_error TEXT NOT NULL DEFAULT ''
        )
    """)


@router.get("/v1/matches/{match_id}/auto-live")
def get_match_auto_live(match_id: str, authorization: str | None = Header(default=None)):
    admin(authorization)
    with db_connect() as db:
        ensure_match_auto_live_schema(db)
        match = db.execute("SELECT id,status,scheduled_at FROM matches WHERE id=?", (match_id,)).fetchone()
        if match is None:
            raise HTTPException(status_code=404, detail="Match not found")
        row = db.execute("SELECT enabled,updated_at,last_triggered_at,last_error FROM match_auto_live WHERE match_id=?", (match_id,)).fetchone()
    return {
        "match_id": match_id, "status": match["status"], "scheduled_at": match["scheduled_at"],
        "enabled": bool(row["enabled"]) if row else False,
        "last_triggered_at": row["last_triggered_at"] if row else None,
        "last_error": row["last_error"] if row else "",
    }


@router.post("/v1/matches/{match_id}/auto-live")
def set_match_auto_live(match_id: str, payload: MatchAutoLiveInput,
                        authorization: str | None = Header(default=None)):
    admin(authorization)
    stamp = now()
    with db_connect() as db:
        ensure_match_auto_live_schema(db)
        match = db.execute("SELECT id,status,scheduled_at FROM matches WHERE id=?", (match_id,)).fetchone()
        if match is None:
            raise HTTPException(status_code=404, detail="Match not found")
        if payload.enabled and (match["status"] != "upcoming" or not match["scheduled_at"]):
            raise HTTPException(status_code=409, detail="Auto Live can only be enabled for a scheduled Upcoming match")
        db.execute("""
            INSERT INTO match_auto_live(match_id,enabled,updated_at,last_error)
            VALUES(?,?,?,'')
            ON CONFLICT(match_id) DO UPDATE SET enabled=excluded.enabled,
              updated_at=excluded.updated_at,last_error=''
        """, (match_id, int(payload.enabled), stamp))
    return {"ok": True, "match_id": match_id, "enabled": payload.enabled}


def run_scheduled_match_live_transitions(current: datetime | None = None) -> dict:
    """Optional exact-match Auto Live near kickoff, only after a fresh healthy source probe."""
    instant = current or datetime.now(timezone.utc)
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("current must be timezone-aware")
    instant = instant.astimezone(timezone.utc)
    stamp = instant.isoformat()
    cutoff = (instant - timedelta(seconds=180)).isoformat()
    due_from = instant - timedelta(seconds=60)
    due_to = instant + timedelta(seconds=60)
    transitioned = waiting = failed = examined = expired = 0
    with db_connect() as db:
        ensure_match_auto_live_schema(db)
        rows = db.execute("""
            SELECT m.id,m.title,m.scheduled_at
            FROM match_auto_live a JOIN matches m ON m.id=a.match_id
            WHERE a.enabled=1 AND m.status='upcoming'
              AND m.scheduled_at IS NOT NULL
            ORDER BY m.scheduled_at LIMIT 500
        """).fetchall()
        for match in rows:
            try:
                kickoff = datetime.fromisoformat(str(match["scheduled_at"]).replace("Z", "+00:00"))
                if kickoff.tzinfo is None or kickoff.utcoffset() is None:
                    raise ValueError("schedule timezone missing")
                kickoff = kickoff.astimezone(timezone.utc)
            except (TypeError, ValueError):
                db.execute(
                    "UPDATE match_auto_live SET last_error=?,updated_at=? WHERE match_id=?",
                    ("Invalid timezone-aware kickoff; Auto Live was not triggered.", stamp, match["id"]),
                )
                failed += 1
                continue
            if kickoff < due_from:
                db.execute(
                    "UPDATE match_auto_live SET enabled=0,last_error=?,updated_at=? WHERE match_id=?",
                    ("Auto Live window expired without a verified source; manual action is required.", stamp, match["id"]),
                )
                expired += 1
                continue
            if kickoff > due_to:
                continue
            examined += 1
            ready = db.execute("""
                SELECT source_id FROM stream_sources
                WHERE match_id=? AND source_type='live' AND approved=1 AND enabled=1
                  AND health='healthy' AND checked_at IS NOT NULL AND checked_at>=?
                ORDER BY priority ASC,checked_at DESC LIMIT 1
            """, (match["id"], cutoff)).fetchone()
            if ready is None:
                db.execute(
                    "UPDATE match_auto_live SET last_error=?,updated_at=? WHERE match_id=?",
                    ("Waiting for a freshly checked, approved and healthy Live source.", stamp, match["id"]),
                )
                waiting += 1
                continue
            cursor = db.execute("""
                UPDATE matches SET status='live',started_at=COALESCE(started_at,?),updated_at=?
                WHERE id=? AND status='upcoming'
            """, (stamp, stamp, match["id"]))
            if cursor.rowcount == 1:
                db.execute("""
                    UPDATE match_auto_live SET enabled=0,last_triggered_at=?,
                      last_error='',updated_at=? WHERE match_id=?
                """, (stamp, stamp, match["id"]))
                transitioned += 1
            else:
                failed += 1
    return {"examined": examined, "transitioned": transitioned,
            "waiting_for_source": waiting, "expired": expired, "failed": failed}


@router.post("/v1/matches/{match_id}/streams/import-playlist")
def import_match_stream_playlist(
    match_id: str,
    payload: StreamPlaylistImportInput,
    authorization: str | None = Header(default=None),
):
    """Import owner-pasted M3U text into the exact match as pending, unapproved sources."""
    admin(authorization)
    from .sports_source_registry import extract_playlist_entries, fetch_public_m3u_playlist
    if bool(payload.content and payload.content.strip()) == bool(payload.playlist_url and payload.playlist_url.strip()):
        raise HTTPException(status_code=422, detail="Provide exactly one M3U playlist URL or pasted playlist content")
    try:
        if payload.playlist_url:
            validate_public_url(payload.playlist_url)
            playlist_text = fetch_public_m3u_playlist(payload.playlist_url)
        else:
            playlist_text = payload.content or ""
        entries = extract_playlist_entries(playlist_text, max_entries=200)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not entries:
        raise HTTPException(status_code=422, detail="No supported network stream entries were found in the M3U playlist")
    prepared = []
    for entry in entries:
        url = str(entry["url"])
        validate_stream_url(url)
        source_id = "m3u_" + hashlib.sha256((match_id + "\\n" + url).encode("utf-8")).hexdigest()[:24]
        prepared.append((source_id, str(entry["name"])[:160] or "M3U source", url))
    added = duplicates = 0
    with db_connect() as db:
        ensure_feedback_schema(db)
        match = db.execute(
            "SELECT status FROM matches WHERE id=?", (match_id,)
        ).fetchone()
        if match is None:
            raise HTTPException(status_code=404, detail="Match not found")
        if match["status"] not in {"upcoming", "live"}:
            raise HTTPException(status_code=409, detail="Sources can only be imported for Upcoming or Live matches")
        for index, (source_id, label, url) in enumerate(prepared):
            exists = db.execute(
                "SELECT 1 FROM stream_sources WHERE match_id=? AND (source_id=? OR url=?)",
                (match_id, source_id, url),
            ).fetchone()
            if exists:
                duplicates += 1
                continue
            db.execute(
                """INSERT INTO stream_sources
                   (match_id,source_id,label,url,priority,approved,enabled,health,
                    quality_urls,source_type,added_by,updated_at)
                   VALUES(?,?,?,?,?,0,1,'pending','{}','live','m3u_playlist',?)""",
                (match_id, source_id, label, url,
                 min(10000, payload.priority_start + index), now()),
            )
            added += 1
    return {
        "ok": True, "match_id": match_id, "parsed": len(prepared),
        "added": added, "duplicates": duplicates,
        "approval_required": True, "activation_performed": False,
        "message": "M3U entries were imported as pending, unapproved sources. They are not Viewer-eligible.",
    }


@router.get("/v1/matches/{match_id}/preview-streams")
def viewer_preview_streams(match_id: str):
    """Return approved, healthy preview feeds from 10m before to 10m after kickoff."""
    now_dt = datetime.now(timezone.utc)
    cutoff = (now_dt - timedelta(seconds=180)).isoformat()
    with db_connect() as db:
        match = db.execute(
            "SELECT status,scheduled_at FROM matches WHERE id=?", (match_id,)
        ).fetchone()
        if not match:
            raise HTTPException(404, "Match not found")
        if match["status"] != "upcoming" or not match["scheduled_at"]:
            return {"match_id": match_id, "preview_available": False, "sources": []}
        try:
            kickoff = datetime.fromisoformat(str(match["scheduled_at"]).replace("Z", "+00:00"))
            if kickoff.tzinfo is None or kickoff.utcoffset() is None:
                return {"match_id": match_id, "preview_available": False, "sources": []}
            kickoff = kickoff.astimezone(timezone.utc)
        except (TypeError, ValueError):
            return {"match_id": match_id, "preview_available": False, "sources": []}
        preview_window_start = now_dt - timedelta(minutes=10)
        preview_window_end = now_dt + timedelta(minutes=10)
        if not (preview_window_start <= kickoff <= preview_window_end):
            return {"match_id": match_id, "preview_available": False, "sources": []}
        rows = db.execute("""
            SELECT source_id,label,url,priority,health,checked_at,quality_urls
            FROM stream_sources
            WHERE match_id=? AND source_type='preview' AND approved=1 AND enabled=1
              AND health='healthy' AND checked_at IS NOT NULL AND checked_at>=?
            ORDER BY priority ASC,checked_at DESC LIMIT 10
        """, (match_id, cutoff)).fetchall()
    sources = []
    for row in rows:
        item = dict(row)
        try:
            item["quality_urls"] = json.loads(item.pop("quality_urls") or "{}")
        except (TypeError, ValueError):
            item["quality_urls"] = {}
        sources.append(item)
    return {"match_id": match_id, "preview_available": bool(sources), "sources": sources}


@router.get("/v1/matches/{match_id}/streams")
def viewer_streams(match_id: str):
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=180)).isoformat()
    with db_connect() as db:
        match = db.execute("SELECT status FROM matches WHERE id=?", (match_id,)).fetchone()
        if not match:
            raise HTTPException(404, "Match not found")
        if match["status"] != "live":
            return {"match_id": match_id, "sources": []}
        ensure_feedback_schema(db)
        feedback_cutoff = (datetime.now(timezone.utc) - timedelta(hours=12)).isoformat()
        rows = db.execute("""
            SELECT s.source_id,s.label,s.url,s.priority,s.health,s.checked_at,
                   s.quality_urls,s.consecutive_failures,
                   COALESCE(SUM(CASE WHEN f.event='started' THEN 1 ELSE 0 END),0) AS started,
                   COALESCE(SUM(CASE WHEN f.event='stalled' THEN 1 ELSE 0 END),0) AS stalled,
                   COALESCE(SUM(CASE WHEN f.event='failed' THEN 1 ELSE 0 END),0) AS failed,
                   COALESCE(SUM(CASE WHEN f.event='recovered' THEN 1 ELSE 0 END),0) AS recovered
            FROM stream_sources s
            LEFT JOIN playback_feedback f
              ON f.match_id=s.match_id AND f.source_id=s.source_id
             AND f.created_at>=?
            WHERE s.match_id=? AND s.source_type='live'
              AND s.approved=1 AND s.enabled=1 AND s.health='healthy'
              AND s.checked_at IS NOT NULL AND s.checked_at>=?
            GROUP BY s.source_id,s.label,s.url,s.priority,s.health,s.checked_at,
                     s.quality_urls,s.consecutive_failures
            ORDER BY s.priority ASC,s.checked_at DESC LIMIT 10
        """, (feedback_cutoff, match_id, cutoff)).fetchall()
    sources = []
    for row in rows:
        item = dict(row)
        started = int(item.pop("started", 0) or 0)
        stalled = int(item.pop("stalled", 0) or 0)
        failed = int(item.pop("failed", 0) or 0)
        recovered = int(item.pop("recovered", 0) or 0)
        prediction = predict_source_recovery(
            started, stalled, failed, recovered,
            item["health"], item.get("consecutive_failures", 0),
        )
        item.update(prediction)
        # A separate quality score rewards actual successful starts and
        # penalizes Player-reported stalls/failures. It is advisory and
        # match-scoped; no stored priority or source approval is changed.
        item.update(source_intelligence(
            item["health"],
            started + stalled + failed + recovered,
            failed,
            stalled,
            recovered,
            consecutive_probe_failures=item.get("consecutive_failures", 0),
        ))
        item["source_quality_score"] = item["reliability_score"]
        item["source_quality_samples"] = item["reliability_evidence_sample_count"]
        try:
            item["quality_urls"] = json.loads(item.pop("quality_urls") or "{}")
        except (TypeError, ValueError):
            item["quality_urls"] = {}
        if prediction["recovery_prediction_decision"] != "exclude_until_probe_recovers":
            sources.append(item)
    # Only meaningful Player evidence may outrank the provider's stored
    # priority. A source with fewer than five feedback samples keeps its
    # configured slot; qualified sources sort by measured playback quality.
    sources.sort(key=lambda item: (
        0 if int(item.get("reliability_evidence_sample_count") or 0) >= 5 else 1,
        -int(item.get("reliability_score") or 0),
        0 if item.get("recovery_prediction_score") is not None else 1,
        -(item.get("recovery_prediction_score") or 0),
        int(item.get("priority") or 0),
    ))
    # Preserve the existing ordered "sources" contract for older Viewer builds,
    # while making the exact-match primary/backup sequence explicit for newer
    # clients and the AI operations layer. This is a candidate order only:
    # playback success is confirmed by the Player, not by this API.
    failover_sequence = [item["source_id"] for item in sources]
    return {
        "match_id": match_id,
        "sources": sources,
        "ordering": "exact_match_playback_quality_then_recovery_prediction_then_admin_priority",
        "prediction_is_advisory": True,
        "primary_source_id": failover_sequence[0] if failover_sequence else None,
        "backup_source_ids": failover_sequence[1:],
        "failover_sequence": failover_sequence,
        "failover_candidates_ready": len(failover_sequence) >= 2,
        "failover_policy": "ordered_approved_enabled_healthy_fresh_exact_match_sources",
        "failover_note": "The Player must attempt sources in order and report source_switch_success; this API does not guarantee stream playback.",
    }


@router.patch("/v1/matches/{match_id}/streams/{source_id}")
def control_stream(match_id: str, source_id: str, payload: StreamSourceControl,
                   authorization: str | None = Header(default=None)):
    admin(authorization)
    fields, values = [], []
    for key in ("enabled", "approved", "priority"):
        value = getattr(payload, key)
        if value is not None:
            fields.append(f"{key}=?")
            values.append(int(value) if key in ("enabled", "approved") else value)
    if not fields:
        raise HTTPException(422, detail="At least one control field is required")
    with db_connect() as db:
        cursor = db.execute(
            f"UPDATE stream_sources SET {','.join(fields)},updated_at=? WHERE match_id=? AND source_id=?",
            [*values, now(), match_id, source_id],
        )
        if cursor.rowcount == 0:
            raise HTTPException(404, detail="Stream source not found")
        updated = db.execute(
            "SELECT enabled,approved,priority FROM stream_sources WHERE match_id=? AND source_id=?",
            (match_id, source_id),
        ).fetchone()
    return {"ok": True, "match_id": match_id, "source_id": source_id, **dict(updated)}


@router.delete("/v1/matches/{match_id}/streams/{source_id}")
def delete_stream(match_id: str, source_id: str, authorization: str | None = Header(default=None)):
    """Remove only the selected stream source from the exact match."""
    admin(authorization)
    with db_connect() as db:
        cursor = db.execute(
            "DELETE FROM stream_sources WHERE match_id=? AND source_id=?",
            (match_id, source_id),
        )
        if cursor.rowcount == 0:
            raise HTTPException(404, detail="Stream source not found")
    return {"ok": True, "match_id": match_id, "source_id": source_id, "deleted": True}


@router.post("/v1/matches/{match_id}/streams/{source_id}/playback-feedback")
def playback_feedback(match_id: str, source_id: str, payload: PlaybackFeedbackInput):
    """Store bounded anonymous diagnostics; feedback never directly disables a source."""
    stamp = now()
    with db_connect() as db:
        row = db.execute(
            "SELECT url FROM stream_sources WHERE match_id=? AND source_id=? AND enabled=1",
            (match_id, source_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, detail="Stream source not found")
        ensure_feedback_schema(db)
        parsed_host = urlsplit(str(row["url"])).hostname
        source_host = parsed_host.lower().rstrip(".") if parsed_host else None
        previous = db.execute("""
            SELECT created_at FROM playback_feedback
            WHERE match_id=? AND source_id=? AND event=?
            ORDER BY id DESC LIMIT 1
        """, (match_id, source_id, payload.event)).fetchone()
        if previous:
            try:
                elapsed = (datetime.fromisoformat(stamp) -
                           datetime.fromisoformat(previous["created_at"])).total_seconds()
            except ValueError:
                elapsed = 999
            if elapsed < 5:
                return {"ok": True, "accepted": False, "reason": "cooldown"}
        db.execute("""
            INSERT INTO playback_feedback
              (match_id,source_id,event,error_code,duration_ms,created_at,source_host)
            VALUES(?,?,?,?,?,?,?)
        """, (match_id, source_id, payload.event, payload.error_code,
              payload.duration_ms, stamp, source_host))
        db.execute("""
            DELETE FROM playback_feedback
            WHERE id NOT IN (SELECT id FROM playback_feedback ORDER BY id DESC LIMIT 5000)
        """)
    return {"ok": True, "accepted": True}


@router.post("/v1/matches/{match_id}/streams/{source_id}/runtime-event")
def playback_runtime_event(match_id: str, source_id: str, payload: PlaybackRuntimeEventInput):
    """Store bounded Player lifecycle diagnostics; never affects source health or ranking."""
    stamp = now()
    with db_connect() as db:
        exists = db.execute(
            "SELECT 1 FROM stream_sources WHERE match_id=? AND source_id=?",
            (match_id, source_id),
        ).fetchone()
        if not exists:
            raise HTTPException(404, detail="Stream source not found")
        ensure_feedback_schema(db)
        previous = db.execute("""
            SELECT created_at FROM playback_runtime_events
            WHERE match_id=? AND source_id=? AND event=?
            ORDER BY id DESC LIMIT 1
        """, (match_id, source_id, payload.event)).fetchone()
        if previous:
            try:
                elapsed = (datetime.fromisoformat(stamp) -
                           datetime.fromisoformat(previous["created_at"])).total_seconds()
            except ValueError:
                elapsed = 999
            if elapsed < 2:
                return {"ok": True, "accepted": False, "reason": "cooldown"}
        db.execute("""
            INSERT INTO playback_runtime_events
              (match_id,source_id,event,detail_code,duration_ms,created_at)
            VALUES(?,?,?,?,?,?)
        """, (match_id, source_id, payload.event, payload.detail_code,
              payload.duration_ms, stamp))
        db.execute("""
            DELETE FROM playback_runtime_events
            WHERE id NOT IN (SELECT id FROM playback_runtime_events ORDER BY id DESC LIMIT 5000)
        """)
        if payload.event == "source_switch_success":
            match = db.execute("SELECT title,status FROM matches WHERE id=?", (match_id,)).fetchone()
            source = db.execute("SELECT label FROM stream_sources WHERE match_id=? AND source_id=?",
                                (match_id, source_id)).fetchone()
            if match and match["status"] == "live" and source:
                bucket = int(datetime.now(timezone.utc).timestamp() // 600)
                queue_recovery_notification(
                    db, f"player_backup_switch:{match_id}:{source_id}:{bucket}",
                    match_id, source_id, "player_backup_switch",
                    {
                        "event_type": "player_backup_switch",
                        "match_id": match_id,
                        "match_title": match["title"],
                        "source_id": source_id,
                        "source_label": source["label"],
                        "title": "Player successfully switched to a backup source",
                        "details": "This notice is deduplicated per match/source in a 10-minute window.",
                    }, stamp,
                )
    return {"ok": True, "accepted": True}


@router.get("/v1/matches/{match_id}/streams/runtime-timeline")
def playback_runtime_timeline(
    match_id: str,
    limit: int = 100,
    authorization: str | None = Header(default=None),
):
    admin(authorization)
    if limit < 1 or limit > 500:
        raise HTTPException(422, detail="limit must be between 1 and 500")
    with db_connect() as db:
        exists = db.execute("SELECT 1 FROM matches WHERE id=?", (match_id,)).fetchone()
        if not exists:
            raise HTTPException(404, detail="Match not found")
        ensure_feedback_schema(db)
        rows = db.execute("""
            SELECT source_id,event,detail_code,duration_ms,created_at
            FROM playback_runtime_events
            WHERE match_id=? ORDER BY id DESC LIMIT ?
        """, (match_id, limit)).fetchall()
    return {"match_id": match_id, "events": [dict(row) for row in reversed(rows)]}


@router.get("/v1/matches/{match_id}/streams/admin")
def admin_streams(match_id: str, authorization: str | None = Header(default=None)):
    admin(authorization)
    with db_connect() as db:
        ensure_feedback_schema(db)
        rows = db.execute("""
            SELECT source_id,label,url,priority,approved,enabled,health,added_by,consecutive_failures,
                   checked_at,last_error,quality_urls,source_type
            FROM stream_sources WHERE match_id=? ORDER BY
              CASE source_type WHEN 'preview' THEN 0 ELSE 1 END, priority
        """, (match_id,)).fetchall()
        history_index = historical_domain_index(db)
        sources = [enrich_source(db, match_id, row, history_index) for row in rows]
        for source in sources:
            try:
                source["quality_urls"] = json.loads(source.pop("quality_urls") or "{}")
            except (TypeError, ValueError):
                source["quality_urls"] = {}
            history = db.execute("""
                SELECT previous_health,current_health,reason,checked_at
                FROM stream_health_events
                WHERE match_id=? AND source_id=?
                ORDER BY id DESC LIMIT 10
            """, (match_id, source["source_id"])).fetchall()
            source["health_history"] = [dict(item) for item in history]
    return {"match_id": match_id, "sources": sources}


@router.get("/v1/matches/{match_id}/streams/recommendations")
def match_stream_recommendations(
    match_id: str,
    authorization: str | None = Header(default=None),
):
    """Return advisory failover order for one match; never changes stored priorities."""
    admin(authorization)
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=180)).isoformat()
    with db_connect() as db:
        ensure_feedback_schema(db)
        exists = db.execute("SELECT 1 FROM matches WHERE id=?", (match_id,)).fetchone()
        if not exists:
            raise HTTPException(404, detail="Match not found")
        rows = db.execute("""
            SELECT source_id,label,url,priority,approved,enabled,health,
                   consecutive_failures,checked_at,last_error
            FROM stream_sources
            WHERE match_id=? AND enabled=1
            ORDER BY priority ASC
            LIMIT 50
        """, (match_id,)).fetchall()
        history_index = historical_domain_index(db)
        candidates = [enrich_source(db, match_id, row, history_index) for row in rows]
        feedback_cutoff = (datetime.now(timezone.utc) - timedelta(hours=12)).isoformat()
        for item in candidates:
            metrics = db.execute("""
                SELECT
                  SUM(CASE WHEN event='started' THEN 1 ELSE 0 END) AS started,
                  SUM(CASE WHEN event='stalled' THEN 1 ELSE 0 END) AS stalled,
                  SUM(CASE WHEN event='failed' THEN 1 ELSE 0 END) AS failed,
                  SUM(CASE WHEN event='recovered' THEN 1 ELSE 0 END) AS recovered
                FROM playback_feedback
                WHERE match_id=? AND source_id=? AND created_at>=?
            """, (match_id, item["source_id"], feedback_cutoff)).fetchone()
            item.update(predict_source_recovery(
                (metrics["started"] or 0), (metrics["stalled"] or 0),
                (metrics["failed"] or 0), (metrics["recovered"] or 0),
                item.get("health"), item.get("consecutive_failures", 0),
            ))

    candidates = [annotate_failover_candidate(item, cutoff) for item in candidates]
    candidates.sort(key=lambda item: (
        0 if item.get("viewer_eligible") else 1,
        0 if item.get("recovery_prediction_score") is not None else 1,
        -(item.get("recovery_prediction_score") or 0),
        failover_recommendation_key(item),
    ))
    return {
        "match_id": match_id,
        "candidate_count": len(candidates),
        "viewer_eligible_count": sum(1 for item in candidates if item["viewer_eligible"]),
        "recommendations": candidates,
        "ordering_is_advisory": True,
        "stored_priorities_changed": False,
    }



@router.get("/v1/matches/{match_id}/streams/quality-comparison")
def match_stream_quality_comparison(
    match_id: str,
    hours: int = 12,
    authorization: str | None = Header(default=None),
):
    """Compare sources only within the requested exact match; evidence is advisory."""
    admin(authorization)
    if hours < 1 or hours > 12:
        raise HTTPException(422, detail="hours must be between 1 and 12")
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    freshness_cutoff = (datetime.now(timezone.utc) - timedelta(seconds=180)).isoformat()
    with db_connect() as db:
        ensure_feedback_schema(db)
        if not db.execute("SELECT 1 FROM matches WHERE id=?", (match_id,)).fetchone():
            raise HTTPException(404, detail="Match not found")
        rows = db.execute("""
            SELECT s.source_id,s.label,s.priority,s.approved,s.enabled,s.health,
                   s.consecutive_failures,s.checked_at,s.last_error,
                   COALESCE(SUM(CASE WHEN f.event='started' THEN 1 ELSE 0 END),0) AS started,
                   COALESCE(SUM(CASE WHEN f.event='stalled' THEN 1 ELSE 0 END),0) AS stalled,
                   COALESCE(SUM(CASE WHEN f.event='failed' THEN 1 ELSE 0 END),0) AS failed,
                   COALESCE(SUM(CASE WHEN f.event='recovered' THEN 1 ELSE 0 END),0) AS recovered,
                   AVG(CASE WHEN f.event='recovered' THEN f.duration_ms END) AS average_recovery_ms,
                   AVG(CASE WHEN f.event IN ('failed','stalled') THEN f.duration_ms END) AS average_failure_ms
            FROM stream_sources s
            LEFT JOIN playback_feedback f
              ON f.match_id=s.match_id AND f.source_id=s.source_id AND f.created_at>=?
            WHERE s.match_id=?
            GROUP BY s.source_id,s.label,s.priority,s.approved,s.enabled,s.health,
                     s.consecutive_failures,s.checked_at,s.last_error
            ORDER BY s.priority ASC
            LIMIT 50
        """, (cutoff, match_id)).fetchall()

    comparisons = []
    for row in rows:
        item = dict(row)
        with db_connect() as db:
            runtime_rows = db.execute("""
                SELECT event,COUNT(*) AS amount,
                       COUNT(duration_ms) AS duration_samples,
                       AVG(duration_ms) AS average_duration_ms,
                       MAX(duration_ms) AS max_duration_ms
                FROM playback_runtime_events
                WHERE match_id=? AND source_id=? AND created_at>=?
                  AND event IN ('buffering_start','source_switch_start',
                                'source_switch_success','source_switch_failure',
                                'quality_fallback')
                GROUP BY event
            """, (match_id, item["source_id"], cutoff)).fetchall()
        runtime = playback_runtime_metrics(runtime_rows)
        metrics = match_quality_metrics(
            item["started"], item["stalled"], item["failed"], item["recovered"],
            item["health"], bool(item["approved"]), bool(item["enabled"]),
            item["checked_at"], freshness_cutoff,
            runtime["player_switch_attempts"],
            runtime["player_switch_successes"],
            runtime["player_switch_failures"],
        )
        comparisons.append({
            "source_id": item["source_id"],
            "label": item["label"],
            "priority": item["priority"],
            "approved": bool(item["approved"]),
            "enabled": bool(item["enabled"]),
            "health": item["health"],
            "consecutive_failures": item["consecutive_failures"],
            "checked_at": item["checked_at"],
            "last_error": item["last_error"],
            "average_recovery_duration_ms": (
                round(float(item["average_recovery_ms"]))
                if item["average_recovery_ms"] is not None else None
            ),
            "average_failure_duration_ms": (
                round(float(item["average_failure_ms"]))
                if item["average_failure_ms"] is not None else None
            ),
            **runtime,
            **metrics,
        })
    comparisons.sort(key=lambda item: (
        0 if item["viewer_eligible"] else 1,
        0 if item["rankable"] else 1,
        -(item["quality_score"] if item["quality_score"] is not None else -1),
        int(item["priority"] or 0),
        str(item["source_id"]),
    ))
    return {
        "match_id": match_id,
        "window_hours": hours,
        "comparison_scope": "exact_match_only",
        "source_count": len(comparisons),
        "ranked_source_count": sum(1 for item in comparisons if item["rankable"]),
        "sources": comparisons,
        "quality_score_is_advisory": True,
        "stored_priorities_changed": False,
        "note": "Viewer feedback is anonymous and confidence-gated. Only approved, enabled, healthy sources with a fresh server probe can be ranked; no cross-match source identity is inferred.",
    }


@router.get("/v1/matches/{match_id}/streams/recovery-report")
def match_recovery_quality_report(
    match_id: str,
    hours: int = 12,
    authorization: str | None = Header(default=None),
):
    """Build a match-only recovery report from source quality and Player events."""
    admin(authorization)
    if hours < 1 or hours > 12:
        raise HTTPException(422, detail="hours must be between 1 and 12")
    # Reuse the established exact-match quality comparison as the source baseline.
    quality = match_stream_quality_comparison(
        match_id=match_id, hours=hours, authorization=authorization,
    )
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    with db_connect() as db:
        ensure_feedback_schema(db)
        totals = db.execute("""
            SELECT COUNT(*) AS total,
              SUM(CASE WHEN event='buffering_start' THEN 1 ELSE 0 END) AS buffering,
              SUM(CASE WHEN event='source_switch_start' THEN 1 ELSE 0 END) AS switch_started,
              SUM(CASE WHEN event='source_switch_success' THEN 1 ELSE 0 END) AS switch_success,
              SUM(CASE WHEN event='source_switch_failure' THEN 1 ELSE 0 END) AS switch_failed,
              SUM(CASE WHEN event='quality_fallback' THEN 1 ELSE 0 END) AS quality_fallbacks,
              SUM(CASE WHEN event='retry_scheduled' THEN 1 ELSE 0 END) AS retries,
              SUM(CASE WHEN event='retry_exhausted' THEN 1 ELSE 0 END) AS exhausted,
              SUM(CASE WHEN event='network_recovered' THEN 1 ELSE 0 END) AS network_recovered,
              AVG(CASE WHEN event='source_switch_success' THEN duration_ms END) AS avg_switch_ms,
              SUM(CASE WHEN event='buffering_end' THEN 1 ELSE 0 END) AS buffering_recoveries,
              COUNT(CASE WHEN event='buffering_end' AND duration_ms IS NOT NULL THEN 1 END) AS buffering_duration_samples,
              AVG(CASE WHEN event='buffering_end' THEN duration_ms END) AS avg_buffering_ms,
              MAX(CASE WHEN event='buffering_end' THEN duration_ms END) AS max_buffering_ms
            FROM playback_runtime_events
            WHERE match_id=? AND created_at>=?
        """, (match_id, cutoff)).fetchone()
        source_rows = db.execute("""
            SELECT source_id,
              COUNT(*) AS runtime_events,
              SUM(CASE WHEN event='buffering_start' THEN 1 ELSE 0 END) AS buffering,
              SUM(CASE WHEN event='source_switch_start' THEN 1 ELSE 0 END) AS switch_started,
              SUM(CASE WHEN event='source_switch_success' THEN 1 ELSE 0 END) AS switch_success,
              SUM(CASE WHEN event='source_switch_failure' THEN 1 ELSE 0 END) AS switch_failed,
              SUM(CASE WHEN event='quality_fallback' THEN 1 ELSE 0 END) AS quality_fallbacks,
              SUM(CASE WHEN event='retry_scheduled' THEN 1 ELSE 0 END) AS retries,
              SUM(CASE WHEN event='retry_exhausted' THEN 1 ELSE 0 END) AS exhausted,
              SUM(CASE WHEN event='network_recovered' THEN 1 ELSE 0 END) AS network_recovered,
              AVG(CASE WHEN event='source_switch_success' THEN duration_ms END) AS avg_switch_ms,
              SUM(CASE WHEN event='buffering_end' THEN 1 ELSE 0 END) AS buffering_recoveries,
              COUNT(CASE WHEN event='buffering_end' AND duration_ms IS NOT NULL THEN 1 END) AS buffering_duration_samples,
              AVG(CASE WHEN event='buffering_end' THEN duration_ms END) AS avg_buffering_ms,
              MAX(CASE WHEN event='buffering_end' THEN duration_ms END) AS max_buffering_ms,
              MAX(created_at) AS last_event_at
            FROM playback_runtime_events
            WHERE match_id=? AND created_at>=?
            GROUP BY source_id
        """, (match_id, cutoff)).fetchall()
        hourly = db.execute("""
            SELECT substr(created_at,1,13) AS hour,
              SUM(CASE WHEN event='buffering_start' THEN 1 ELSE 0 END) AS buffering,
              SUM(CASE WHEN event='source_switch_start' THEN 1 ELSE 0 END) AS switch_started,
              SUM(CASE WHEN event='source_switch_success' THEN 1 ELSE 0 END) AS switch_success,
              SUM(CASE WHEN event='source_switch_failure' THEN 1 ELSE 0 END) AS switch_failed,
              SUM(CASE WHEN event='quality_fallback' THEN 1 ELSE 0 END) AS quality_fallbacks,
              SUM(CASE WHEN event='retry_scheduled' THEN 1 ELSE 0 END) AS retries,
              SUM(CASE WHEN event='buffering_end' THEN 1 ELSE 0 END) AS buffering_recoveries,
              COUNT(CASE WHEN event='buffering_end' AND duration_ms IS NOT NULL THEN 1 END) AS buffering_duration_samples,
              AVG(CASE WHEN event='buffering_end' THEN duration_ms END) AS avg_buffering_ms
            FROM playback_runtime_events
            WHERE match_id=? AND created_at>=?
            GROUP BY substr(created_at,1,13) ORDER BY hour LIMIT 168
        """, (match_id, cutoff)).fetchall()

    number = lambda key: int(totals[key] or 0)
    switch_started = number("switch_started")
    switch_success = number("switch_success")
    runtime_by_source = {row["source_id"]: dict(row) for row in source_rows}
    sources = []
    for source in quality["sources"]:
        runtime = runtime_by_source.get(source["source_id"], {})
        failure_assessment = assess_playback_failure_pattern(
            runtime.get("switch_started") or 0,
            runtime.get("switch_failed") or 0,
            source.get("health") or "unknown",
        )
        sources.append({
            **source,
            "playback_failure_assessment": failure_assessment,
            "runtime_events": int(runtime.get("runtime_events") or 0),
            "runtime_buffering": int(runtime.get("buffering") or 0),
            "runtime_switch_started": int(runtime.get("switch_started") or 0),
            "runtime_switch_success": int(runtime.get("switch_success") or 0),
            "runtime_switch_failed": int(runtime.get("switch_failed") or 0),
            "runtime_quality_fallbacks": int(runtime.get("quality_fallbacks") or 0),
            "runtime_retries": int(runtime.get("retries") or 0),
            "runtime_retry_exhausted": int(runtime.get("exhausted") or 0),
            "runtime_network_recovered": int(runtime.get("network_recovered") or 0),
            "average_switch_setup_ms": (
                round(float(runtime["avg_switch_ms"]))
                if runtime.get("avg_switch_ms") is not None else None
            ),
            "buffering_recoveries": int(runtime.get("buffering_recoveries") or 0),
            "buffering_duration_sample_count": int(runtime.get("buffering_duration_samples") or 0),
            "average_buffering_recovery_ms": (
                round(float(runtime["avg_buffering_ms"]))
                if runtime.get("avg_buffering_ms") is not None else None
            ),
            "max_buffering_recovery_ms": (
                int(runtime["max_buffering_ms"])
                if runtime.get("max_buffering_ms") is not None else None
            ),
            "last_runtime_event_at": runtime.get("last_event_at"),
        })
    return {
        "match_id": match_id,
        "window_hours": hours,
        "comparison_scope": "exact_match_only",
        "summary": {
            "runtime_events": number("total"),
            "buffering_starts": number("buffering"),
            "source_switch_started": switch_started,
            "source_switch_success": switch_success,
            "source_switch_failed": number("switch_failed"),
            "playback_failure_assessment": assess_playback_failure_pattern(
                switch_started, number("switch_failed"), "aggregate"
            ),
            "source_switch_success_rate_percent": (
                round(switch_success * 100 / switch_started, 1)
                if switch_started else None
            ),
            "quality_fallbacks": number("quality_fallbacks"),
            "retries_scheduled": number("retries"),
            "retry_exhausted": number("exhausted"),
            "network_recovered": number("network_recovered"),
            "average_switch_setup_ms": (
                round(float(totals["avg_switch_ms"]))
                if totals["avg_switch_ms"] is not None else None
            ),
            "buffering_recoveries": number("buffering_recoveries"),
            "buffering_duration_sample_count": number("buffering_duration_samples"),
            "average_buffering_recovery_ms": (
                round(float(totals["avg_buffering_ms"]))
                if totals["avg_buffering_ms"] is not None else None
            ),
            "max_buffering_recovery_ms": (
                int(totals["max_buffering_ms"])
                if totals["max_buffering_ms"] is not None else None
            ),
            "buffering_duration_evidence": (
                "developing" if number("buffering_duration_samples") >= 5 else "low"
            ),
            "ranked_source_count": quality["ranked_source_count"],
            "source_count": quality["source_count"],
        },
        "sources": sources,
        "hourly": [dict(row) for row in hourly],
        "quality_score_is_advisory": True,
        "stored_priorities_changed": False,
        "note": "Exact-match report only. Runtime telemetry is best-effort and may undercount offline sessions. Quality and switch metrics are diagnostic; no source state or priority is changed.",
    }


@router.get("/v1/matches/{match_id}/streams/admin-review-proposals")
def get_stream_admin_review_proposals(
    match_id: str,
    hours: int = 12,
    authorization: str | None = Header(default=None),
):
    """Return evidence-backed Admin review suggestions; this endpoint is read-only."""
    admin(authorization)
    if hours < 1 or hours > 12:
        raise HTTPException(422, detail="hours must be between 1 and 12")
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    freshness_cutoff = (datetime.now(timezone.utc) - timedelta(seconds=180)).isoformat()
    with db_connect() as db:
        ensure_feedback_schema(db)
        if not db.execute("SELECT 1 FROM matches WHERE id=?", (match_id,)).fetchone():
            raise HTTPException(404, detail="Match not found")
        rows = db.execute("""
            SELECT source_id,label,priority,approved,enabled,health,
                   consecutive_failures,checked_at,last_error
            FROM stream_sources WHERE match_id=?
            ORDER BY priority ASC LIMIT 50
        """, (match_id,)).fetchall()
        runtime_rows = db.execute("""
            SELECT source_id,
              SUM(CASE WHEN event='source_switch_start' THEN 1 ELSE 0 END) AS switch_attempts,
              SUM(CASE WHEN event='source_switch_failure' THEN 1 ELSE 0 END) AS switch_failures,
              SUM(CASE WHEN event='source_switch_success' THEN 1 ELSE 0 END) AS switch_successes,
              MAX(created_at) AS last_runtime_event_at
            FROM playback_runtime_events
            WHERE match_id=? AND created_at>=?
            GROUP BY source_id
        """, (match_id, cutoff)).fetchall()
        runtime_by_source = {row["source_id"]: dict(row) for row in runtime_rows}
        candidates = []
        for row in rows:
            item = dict(row)
            runtime = runtime_by_source.get(item["source_id"], {})
            item["player_switch_attempts"] = int(runtime.get("switch_attempts") or 0)
            item["player_switch_failures"] = int(runtime.get("switch_failures") or 0)
            item["player_switch_successes"] = int(runtime.get("switch_successes") or 0)
            item["last_runtime_event_at"] = runtime.get("last_runtime_event_at")
            item["probe_stale"] = not bool(
                item.get("checked_at") and item["checked_at"] >= freshness_cutoff
            )
            item["playback_failure_assessment"] = assess_playback_failure_pattern(
                item["player_switch_attempts"], item["player_switch_failures"],
                item.get("health") or "unknown",
            )
            candidates.append(item)
    proposals = build_admin_review_proposals(candidates)
    return {
        "match_id": match_id,
        "window_hours": hours,
        "proposal_count": len(proposals),
        "proposals": proposals,
        "evidence_scope": "exact_match_only",
        "review_only": True,
        "source_state_changed": False,
        "note": "Suggestions are based on available probe and Player telemetry. They do not prove stream rights or authorize source changes; Owner review is required.",
    }


@router.post("/v1/matches/{match_id}/streams/priority-proposals")
def create_stream_priority_proposal(
    match_id: str,
    authorization: str | None = Header(default=None),
):
    """Create a short-lived, review-only proposal; never change source priorities here."""
    admin(authorization)
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=180)).isoformat()
    with db_connect() as db:
        ensure_feedback_schema(db)
        exists = db.execute("SELECT 1 FROM matches WHERE id=?", (match_id,)).fetchone()
        if not exists:
            raise HTTPException(404, detail="Match not found")
        rows = db.execute("""
            SELECT source_id,label,url,priority,approved,enabled,health,
                   consecutive_failures,checked_at,last_error
            FROM stream_sources
            WHERE match_id=? AND enabled=1
            ORDER BY priority ASC
            LIMIT 50
        """, (match_id,)).fetchall()
        history_index = historical_domain_index(db)
        candidates = [enrich_source(db, match_id, row, history_index) for row in rows]
        candidates = [annotate_failover_candidate(item, cutoff) for item in candidates]
        proposal = build_priority_proposal(candidates, minimum_feedback_samples=5)
        if len(proposal) < 2:
            raise HTTPException(
                409,
                detail="At least two approved, enabled, healthy sources with fresh probes and five feedback samples each are required.",
            )
        proposal_id = uuid.uuid4().hex
        created_at = now()
        expires_at = (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat()
        db.execute("""
            INSERT INTO stream_priority_proposals
              (proposal_id,match_id,status,proposal_json,created_at,expires_at)
            VALUES(?,?, 'pending', ?, ?, ?)
        """, (proposal_id, match_id, json.dumps(proposal), created_at, expires_at))
    return {
        "proposal_id": proposal_id,
        "match_id": match_id,
        "status": "pending",
        "expires_at": expires_at,
        "minimum_feedback_samples": 5,
        "items": proposal,
        "priorities_changed": False,
        "approval_required": True,
    }


@router.get("/v1/matches/{match_id}/streams/priority-proposals")
def list_stream_priority_proposals(
    match_id: str,
    authorization: str | None = Header(default=None),
):
    admin(authorization)
    with db_connect() as db:
        ensure_feedback_schema(db)
        exists = db.execute("SELECT 1 FROM matches WHERE id=?", (match_id,)).fetchone()
        if not exists:
            raise HTTPException(404, detail="Match not found")
        rows = db.execute("""
            SELECT proposal_id,status,proposal_json,created_at,expires_at,decided_at,decision_note
            FROM stream_priority_proposals
            WHERE match_id=?
            ORDER BY created_at DESC LIMIT 10
        """, (match_id,)).fetchall()
    proposals = []
    for row in rows:
        item = dict(row)
        try:
            item["items"] = json.loads(item.pop("proposal_json") or "[]")
        except (TypeError, ValueError):
            item["items"] = []
            item.pop("proposal_json", None)
        proposals.append(item)
    return {"match_id": match_id, "proposals": proposals}


class PriorityProposalDecision(BaseModel):
    decision: str = Field(pattern=r"^(approve|reject)$")
    note: str = Field(default="", max_length=300)


@router.post("/v1/matches/{match_id}/streams/priority-proposals/{proposal_id}/decision")
def decide_stream_priority_proposal(
    match_id: str,
    proposal_id: str,
    payload: PriorityProposalDecision,
    authorization: str | None = Header(default=None),
):
    """Apply a proposal only after admin approval and a complete stale-snapshot check."""
    admin(authorization)
    with db_connect() as db:
        ensure_feedback_schema(db)
        # Serialize approval decisions so two admins cannot apply the same
        # pending proposal concurrently or race a source update during checks.
        db.execute("BEGIN IMMEDIATE")
        proposal_row = db.execute("""
            SELECT status,proposal_json,expires_at
            FROM stream_priority_proposals
            WHERE proposal_id=? AND match_id=?
        """, (proposal_id, match_id)).fetchone()
        if not proposal_row:
            raise HTTPException(404, detail="Priority proposal not found")
        if proposal_row["status"] != "pending":
            raise HTTPException(409, detail="Priority proposal is no longer pending")
        if datetime.fromisoformat(proposal_row["expires_at"]) <= datetime.now(timezone.utc):
            db.execute("""
                UPDATE stream_priority_proposals SET status='expired',decided_at=?
                WHERE proposal_id=? AND match_id=?
            """, (now(), proposal_id, match_id))
            return {
                "ok": False,
                "proposal_id": proposal_id,
                "status": "expired",
                "priorities_changed": False,
                "detail": "Priority proposal expired; generate a new proposal",
            }
        if payload.decision == "reject":
            db.execute("""
                UPDATE stream_priority_proposals
                SET status='rejected',decided_at=?,decision_note=?
                WHERE proposal_id=? AND match_id=? AND status='pending'
            """, (now(), payload.note, proposal_id, match_id))
            return {"ok": True, "proposal_id": proposal_id, "status": "rejected", "priorities_changed": False}

        try:
            items = json.loads(proposal_row["proposal_json"])
        except (TypeError, ValueError):
            raise HTTPException(500, detail="Stored priority proposal is invalid")
        cutoff = (datetime.now(timezone.utc) - timedelta(seconds=180)).isoformat()
        # Validate every source before writing any priority (all-or-nothing).
        for item in items:
            current = db.execute("""
                SELECT priority,approved,enabled,health,checked_at
                FROM stream_sources WHERE match_id=? AND source_id=?
            """, (match_id, item["source_id"])).fetchone()
            if not current:
                raise HTTPException(409, detail="A proposed source no longer exists; generate a new proposal")
            if (
                int(current["priority"]) != int(item["previous_priority"])
                or not current["approved"] or not current["enabled"]
                or current["health"] != "healthy"
                or not current["checked_at"] or current["checked_at"] < cutoff
                or current["checked_at"] != item["checked_at"]
            ):
                raise HTTPException(409, detail="Source state changed or health check is stale; generate a new proposal")
        stamp = now()
        for item in items:
            db.execute("""
                UPDATE stream_sources SET priority=?,updated_at=?
                WHERE match_id=? AND source_id=?
            """, (int(item["proposed_priority"]), stamp, match_id, item["source_id"]))
        db.execute("""
            UPDATE stream_priority_proposals
            SET status='approved',decided_at=?,decision_note=?
            WHERE proposal_id=? AND match_id=? AND status='pending'
        """, (stamp, payload.note, proposal_id, match_id))
    return {
        "ok": True,
        "proposal_id": proposal_id,
        "status": "approved",
        "priorities_changed": True,
        "updated_sources": len(items),
    }




@router.post("/v1/matches/{match_id}/streams/simulate-failure")
def simulate_match_stream_failure(
    match_id: str,
    payload: StreamFailureSimulationInput,
    authorization: str | None = Header(default=None),
):
    """Admin-only dry run. It never probes, disables, edits, or reports real streams."""
    admin(authorization)
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=180)).isoformat()
    with db_connect() as db:
        ensure_feedback_schema(db)
        if not db.execute("SELECT 1 FROM matches WHERE id=?", (match_id,)).fetchone():
            raise HTTPException(404, detail="Match not found")
        rows = db.execute("""
            SELECT source_id,label,priority,approved,enabled,health,checked_at
            FROM stream_sources
            WHERE match_id=? AND approved=1 AND enabled=1 AND health='healthy'
              AND checked_at IS NOT NULL AND checked_at>=?
            ORDER BY priority ASC LIMIT 10
        """, (match_id, cutoff)).fetchall()
        candidates = [dict(row) for row in rows]
        result = simulate_failover_decision(payload.scenario, candidates)
        simulation_id = uuid.uuid4().hex
        created_at = now()
        result.update({
            "simulation_id": simulation_id,
            "match_id": match_id,
            "eligible_source_count": len(candidates),
            "simulated_at": created_at,
            "scope": "exact_match_only",
        })
        db.execute("""
            INSERT INTO stream_simulation_runs
              (simulation_id,match_id,scenario,result_json,created_at)
            VALUES(?,?,?,?,?)
        """, (simulation_id, match_id, payload.scenario,
              json.dumps(result, separators=(",", ":")), created_at))
        db.execute("""
            DELETE FROM stream_simulation_runs
            WHERE simulation_id NOT IN (
              SELECT simulation_id FROM stream_simulation_runs
              ORDER BY created_at DESC LIMIT 500
            )
        """)
    return result

def group_probe_rows_by_match_url(rows):
    """Group exact duplicate URLs per match without merging source identities."""
    grouped = {}
    for row in rows:
        key = (row["match_id"], str(row["url"]))
        grouped.setdefault(key, []).append(row)
    return list(grouped.values())


async def _check_match_streams_now_unlocked(
    match_id: str,
    authorization: str | None = Header(default=None),
    source_id: str | None = None,
):
    """Run a bounded, authenticated health recheck for one exact match or source."""
    admin(authorization)
    with db_connect() as db:
        ensure_feedback_schema(db)
        if source_id is None:
            rows = db.execute("""
                SELECT source_id,url,health,consecutive_failures
                FROM stream_sources
                WHERE match_id=? AND enabled=1
                ORDER BY priority LIMIT 20
            """, (match_id,)).fetchall()
        else:
            rows = db.execute("""
                SELECT source_id,url,health,consecutive_failures
                FROM stream_sources
                WHERE match_id=? AND source_id=? AND enabled=1 AND approved=1
                LIMIT 1
            """, (match_id, source_id)).fetchall()
    rows = [
        row for row in rows
        if urlsplit(str(row["url"])).scheme.lower() in {"http", "https"}
    ]
    if not rows:
        with db_connect() as db:
            exists = db.execute("SELECT 1 FROM matches WHERE id=?", (match_id,)).fetchone()
        if not exists:
            raise HTTPException(404, detail="Match not found")
        return {"match_id": match_id, "checked": 0, "healthy": 0, "degraded": 0, "unhealthy": 0, "sources": []}

    grouped = {
        (match_id, str(group[0]["url"])): group
        for group in group_probe_rows_by_match_url(
            [dict(row, match_id=match_id) for row in rows]
        )
    }

    semaphore = asyncio.Semaphore(4)
    async def check(group):
        async with semaphore:
            # Probe an identical URL once, but update health independently for
            # every registered source ID that references it.
            ok, error = await probe_source(group[0]["url"], client)
            stamp = now()
            checked = []
            for row in group:
                old_health = str(row["health"] or "pending")
                failures = 0 if ok else int(row["consecutive_failures"] or 0) + 1
                health = "healthy" if ok else ("unhealthy" if failures >= 3 else "degraded")
                with db_connect() as db:
                    db.execute("""
                        UPDATE stream_sources
                        SET health=?,consecutive_failures=?,checked_at=?,last_error=?,updated_at=?
                        WHERE match_id=? AND source_id=? AND enabled=1
                    """, (health, failures, stamp, error or None, stamp, match_id, row["source_id"]))
                    if health != old_health:
                        db.execute("""
                            INSERT INTO stream_health_events
                            (match_id,source_id,previous_health,current_health,reason,checked_at)
                            VALUES(?,?,?,?,?,?)
                        """, (match_id, row["source_id"], old_health, health, error or ("probe_ok" if ok else "probe_failed"), stamp))
                    db.execute("""
                        DELETE FROM stream_health_events
                        WHERE id NOT IN (SELECT id FROM stream_health_events ORDER BY id DESC LIMIT 5000)
                    """)

                checked.append({"source_id": row["source_id"], "health": health,
                    "previous_health": old_health, "last_error": error or None,
                    "consecutive_failures": failures, "checked_at": stamp})
            return checked

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(8.0, connect=4.0),
        limits=httpx.Limits(max_connections=4, max_keepalive_connections=4),
        follow_redirects=False,
    ) as client:
        results = await asyncio.gather(*(check(group) for group in grouped.values()), return_exceptions=True)
    sources = []
    for result in results:
        if isinstance(result, BaseException):
            sources.append({"error": type(result).__name__})
        else:
            sources.extend(result)
    counts = {state: sum(1 for item in sources if item.get("health") == state)
              for state in ("healthy", "degraded", "unhealthy")}
    return {"match_id": match_id, "checked": len(sources), **counts, "sources": sources}


@router.post("/v1/matches/{match_id}/streams/{source_id}/recheck")
async def recheck_approved_stream_source(
    match_id: str,
    source_id: str,
    authorization: str | None = Header(default=None),
):
    """Owner-triggered, exact-source probe; never approves or enables a source."""
    admin(authorization)
    with db_connect() as db:
        ensure_feedback_schema(db)
        exists = db.execute(
            "SELECT approved,enabled,url,health FROM stream_sources WHERE match_id=? AND source_id=?",
            (match_id, source_id),
        ).fetchone()
        if exists is None:
            match_exists = db.execute("SELECT 1 FROM matches WHERE id=?", (match_id,)).fetchone()
            if not match_exists:
                raise HTTPException(404, detail="Match not found")
            raise HTTPException(404, detail="Source not found for this match")
        if not bool(exists["approved"]):
            raise HTTPException(409, detail="Source requires Owner approval before probing")
        if not bool(exists["enabled"]):
            raise HTTPException(409, detail="Disabled source cannot be rechecked")
        if urlsplit(str(exists["url"])).scheme.lower() not in {"http", "https"}:
            return {
                "ok": True,
                "match_id": match_id,
                "source_id": source_id,
                "health": exists["health"] or "pending",
                "probe": "client_only",
                "message": "This protocol is tested by the Viewer player; the backend does not open non-HTTP streams.",
            }
    result = await run_exclusive_source_health_check(
        lambda: _check_match_streams_now_unlocked(match_id, authorization, source_id)
    )
    checked = next((item for item in result.get("sources", []) if item.get("source_id") == source_id), None)
    if checked is None:
        raise HTTPException(503, detail="Source probe did not produce a result")
    error_text = str(checked.get("last_error") or "").lower()
    if any(token in error_text for token in ("timeout", "timed out")):
        error_category = "timeout"
    elif any(token in error_text for token in ("dns", "name resolution", "resolve host")):
        error_category = "dns_or_network"
    elif any(token in error_text for token in ("tls", "ssl", "certificate")):
        error_category = "tls_certificate"
    elif any(token in error_text for token in ("manifest", "m3u8", "mpd", "playlist")):
        error_category = "manifest_validation"
    elif any(token in error_text for token in ("http 4", "status 4", "403", "404")):
        error_category = "upstream_client_error"
    elif any(token in error_text for token in ("http 5", "status 5", "502", "503", "504")):
        error_category = "upstream_server_error"
    elif error_text:
        error_category = "other_probe_error"
    else:
        error_category = None
    decision = decide_after_probe_recheck(
        checked.get("health"),
        checked.get("previous_health"),
        checked.get("consecutive_failures"),
        error_category,
    )
    checked_at = checked.get("checked_at") or now()
    decision_id = uuid.uuid4().hex
    with db_connect() as db:
        ensure_feedback_schema(db)
        db.execute(
            "INSERT INTO stream_ai_decisions(decision_id,match_id,source_id,decision_json,created_at) VALUES(?,?,?,?,?)",
            (decision_id, match_id, source_id, json.dumps(decision, separators=(",", ":")), checked_at),
        )
        db.execute("""
            DELETE FROM stream_ai_decisions
            WHERE decision_id NOT IN (
              SELECT decision_id FROM stream_ai_decisions
              ORDER BY created_at DESC LIMIT 5000
            )
        """)
    return {
        "decision_id": decision_id,
        "match_id": match_id,
        "source_id": source_id,
        "action": "owner_requested_probe_recheck",
        "health": checked.get("health"),
        "previous_health": checked.get("previous_health"),
        "consecutive_failures": checked.get("consecutive_failures"),
        "checked_at": checked.get("checked_at"),
        "error_category": error_category,
        "decision": decision,
        "approval_changed": False,
        "enabled_state_changed": False,
        "priority_changed": False,
        "source_state_changed": False,
    }


@router.get("/v1/matches/{match_id}/streams/ai-decisions")
def get_stream_ai_decision_history(
    match_id: str,
    source_id: str | None = None,
    limit: int = 50,
    authorization: str | None = Header(default=None),
):
    """Return bounded, Owner-only decision history for one exact match."""
    admin(authorization)
    if limit < 1 or limit > 100:
        raise HTTPException(422, detail="limit must be between 1 and 100")
    with db_connect() as db:
        ensure_feedback_schema(db)
        if not db.execute("SELECT 1 FROM matches WHERE id=?", (match_id,)).fetchone():
            raise HTTPException(404, detail="Match not found")
        if source_id:
            rows = db.execute(
                """SELECT decision_id,source_id,decision_json,created_at
                   FROM stream_ai_decisions WHERE match_id=? AND source_id=?
                   ORDER BY created_at DESC LIMIT ?""",
                (match_id, source_id, limit),
            ).fetchall()
        else:
            rows = db.execute(
                """SELECT decision_id,source_id,decision_json,created_at
                   FROM stream_ai_decisions WHERE match_id=?
                   ORDER BY created_at DESC LIMIT ?""",
                (match_id, limit),
            ).fetchall()
    decisions = []
    for row in rows:
        try:
            decision = json.loads(row["decision_json"])
            if not isinstance(decision, dict):
                continue
        except (TypeError, ValueError):
            continue
        decisions.append({
            "decision_id": row["decision_id"],
            "source_id": row["source_id"],
            "created_at": row["created_at"],
            "decision": decision,
        })
    return {
        "match_id": match_id,
        "count": len(decisions),
        "decisions": decisions,
        "trend_summary": summarize_ai_decision_trends(decisions),
        "source_state_changed": False,
    }


@router.post("/v1/matches/{match_id}/streams/check-now")
async def check_match_streams_now(match_id: str, authorization: str | None = Header(default=None)):
    return await run_exclusive_source_health_check(
        lambda: _check_match_streams_now_unlocked(match_id, authorization)
    )


@router.get("/v1/streams/monitoring-schedule")
def stream_monitoring_schedule(
    limit: int = 100,
    authorization: str | None = Header(default=None),
):
    """Return bounded Owner-only adaptive source probe schedules without source URLs."""
    admin(authorization)
    if limit < 1 or limit > 200:
        raise HTTPException(422, detail="limit must be between 1 and 200")
    with db_connect() as db:
        ensure_feedback_schema(db)
        rows = db.execute("""
            SELECT p.match_id,m.title AS match_title,p.source_id,s.label,s.health,
                   s.consecutive_failures,p.interval_seconds,p.last_decision,
                   p.last_probe_at,p.next_probe_at
            FROM stream_probe_schedules p
            JOIN stream_sources s
              ON s.match_id=p.match_id AND s.source_id=p.source_id
            JOIN matches m ON m.id=p.match_id
            WHERE s.approved=1 AND s.enabled=1
            ORDER BY p.next_probe_at,p.match_id,p.source_id LIMIT ?
        """, (limit,)).fetchall()
        summary = db.execute("""
            SELECT COUNT(*) AS scheduled,
                   SUM(CASE WHEN p.next_probe_at<=? THEN 1 ELSE 0 END) AS due,
                   MIN(p.next_probe_at) AS next_probe_at
            FROM stream_probe_schedules p
            JOIN stream_sources s
              ON s.match_id=p.match_id AND s.source_id=p.source_id
            JOIN matches m ON m.id=p.match_id
            WHERE s.approved=1 AND s.enabled=1
              AND (
                (m.status='live' AND s.source_type='live') OR
                (m.status='upcoming' AND s.source_type='preview')
              )
        """, (now(),)).fetchone()
    return {
        "scheduled_sources": int(summary["scheduled"] or 0),
        "due_sources": int(summary["due"] or 0),
        "next_probe_at": summary["next_probe_at"],
        "items": [dict(row) for row in rows],
        "source_urls_exposed": False,
        "source_state_changed": False,
    }


@router.get("/v1/streams/recovery-verifications")
def stream_recovery_verifications(
    limit: int = 100,
    authorization: str | None = Header(default=None),
):
    """Owner-only read-only view of measured recovery verification outcomes."""
    admin(authorization)
    if limit < 1 or limit > 200:
        raise HTTPException(422, detail="limit must be between 1 and 200")
    with db_connect() as db:
        ensure_feedback_schema(db)
        rows = db.execute("""
            SELECT v.match_id,m.title AS match_title,v.source_id,s.label,
                   v.status,v.successful_probes,v.required_successes,
                   v.first_success_at,v.last_checked_at,v.updated_at
            FROM stream_recovery_verifications v
            JOIN stream_sources s
              ON s.match_id=v.match_id AND s.source_id=v.source_id
            JOIN matches m ON m.id=v.match_id
            WHERE s.approved=1 AND s.enabled=1
            ORDER BY v.updated_at DESC LIMIT ?
        """, (limit,)).fetchall()
        counts = db.execute("""
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN v.status='pending_verification' THEN 1 ELSE 0 END) AS pending,
                   SUM(CASE WHEN v.status='verified' THEN 1 ELSE 0 END) AS verified,
                   SUM(CASE WHEN v.status='verification_failed' THEN 1 ELSE 0 END) AS failed
            FROM stream_recovery_verifications v
            JOIN stream_sources s
              ON s.match_id=v.match_id AND s.source_id=v.source_id
            WHERE s.approved=1 AND s.enabled=1
        """).fetchone()
    return {
        "total": int(counts["total"] or 0),
        "pending": int(counts["pending"] or 0),
        "verified": int(counts["verified"] or 0),
        "failed": int(counts["failed"] or 0),
        "items": [dict(row) for row in rows],
        "evidence_basis": "consecutive_server_worker_probes",
        "source_urls_exposed": False,
        "source_state_changed": False,
        "approval_changed": False,
        "priority_changed": False,
    }


@router.get("/v1/streams/health-summary")
def stream_health_summary(authorization: str | None = Header(default=None)):
    """Authenticated cross-match overview for the admin dashboard."""
    admin(authorization)
    with db_connect() as db:
        ensure_feedback_schema(db)
        rows = db.execute("""
            SELECT s.match_id,s.source_id,s.label,s.url,s.priority,s.enabled,s.health,
                   s.consecutive_failures,s.checked_at,s.last_error
            FROM stream_sources s
            JOIN matches m ON m.id=s.match_id
            WHERE m.status='live' AND s.enabled=1
            ORDER BY s.match_id,s.priority
            LIMIT 500
        """).fetchall()
        history_index = historical_domain_index(db)
        sources = [enrich_source(db, row["match_id"], row, history_index) for row in rows]
    counts = {}
    for source in sources:
        label = source["reliability_label"]
        counts[label] = counts.get(label, 0) + 1
    return {"live_source_count": len(sources), "by_reliability": counts, "sources": sources}


@router.get("/v1/streams/recovery-performance")
def stream_recovery_performance(
    hours: int = 12,
    authorization: str | None = Header(default=None),
):
    """Aggregate Player recovery telemetry without changing source state."""
    admin(authorization)
    if hours < 1 or hours > 12:
        raise HTTPException(422, detail="hours must be between 1 and 12")
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    with db_connect() as db:
        ensure_feedback_schema(db)
        runtime_totals = db.execute("""
            SELECT COUNT(*) AS total,
              SUM(CASE WHEN event='buffering_start' THEN 1 ELSE 0 END) AS buffering,
              SUM(CASE WHEN event='source_switch_start' THEN 1 ELSE 0 END) AS switch_started,
              SUM(CASE WHEN event='source_switch_success' THEN 1 ELSE 0 END) AS switch_success,
              SUM(CASE WHEN event='source_switch_failure' THEN 1 ELSE 0 END) AS switch_failed,
              SUM(CASE WHEN event='quality_fallback' THEN 1 ELSE 0 END) AS quality_fallbacks,
              SUM(CASE WHEN event='retry_scheduled' THEN 1 ELSE 0 END) AS retries,
              SUM(CASE WHEN event='retry_exhausted' THEN 1 ELSE 0 END) AS exhausted,
              SUM(CASE WHEN event='network_recovered' THEN 1 ELSE 0 END) AS network_recovered,
              AVG(CASE WHEN event='source_switch_success' AND duration_ms IS NOT NULL
                       THEN duration_ms END) AS avg_switch_duration_ms
            FROM playback_runtime_events WHERE created_at>=?
        """, (cutoff,)).fetchone()
        feedback = db.execute("""
            SELECT COUNT(*) AS total,
              SUM(CASE WHEN event='started' THEN 1 ELSE 0 END) AS started,
              SUM(CASE WHEN event='stalled' THEN 1 ELSE 0 END) AS stalled,
              SUM(CASE WHEN event='failed' THEN 1 ELSE 0 END) AS failed,
              SUM(CASE WHEN event='recovered' THEN 1 ELSE 0 END) AS recovered
            FROM playback_feedback WHERE created_at>=?
        """, (cutoff,)).fetchone()
        by_source = db.execute("""
            SELECT r.match_id,r.source_id,COALESCE(s.label,r.source_id) AS label,
              COUNT(*) AS runtime_events,
              SUM(CASE WHEN r.event='buffering_start' THEN 1 ELSE 0 END) AS buffering,
              SUM(CASE WHEN r.event='source_switch_start' THEN 1 ELSE 0 END) AS switch_started,
              SUM(CASE WHEN r.event='source_switch_success' THEN 1 ELSE 0 END) AS switch_success,
              SUM(CASE WHEN r.event='source_switch_failure' THEN 1 ELSE 0 END) AS switch_failed,
              SUM(CASE WHEN r.event='quality_fallback' THEN 1 ELSE 0 END) AS quality_fallbacks,
              MAX(r.created_at) AS last_event_at
            FROM playback_runtime_events r
            LEFT JOIN stream_sources s
              ON s.match_id=r.match_id AND s.source_id=r.source_id
            WHERE r.created_at>=?
            GROUP BY r.match_id,r.source_id
            ORDER BY buffering DESC,switch_failed DESC,runtime_events DESC
            LIMIT 50
        """, (cutoff,)).fetchall()
        hourly = db.execute("""
            SELECT substr(created_at,1,13) AS hour,
              SUM(CASE WHEN event='buffering_start' THEN 1 ELSE 0 END) AS buffering,
              SUM(CASE WHEN event='source_switch_start' THEN 1 ELSE 0 END) AS switch_started,
              SUM(CASE WHEN event='source_switch_success' THEN 1 ELSE 0 END) AS switch_success,
              SUM(CASE WHEN event='source_switch_failure' THEN 1 ELSE 0 END) AS switch_failed,
              SUM(CASE WHEN event='quality_fallback' THEN 1 ELSE 0 END) AS quality_fallbacks,
              SUM(CASE WHEN event='retry_scheduled' THEN 1 ELSE 0 END) AS retries
            FROM playback_runtime_events WHERE created_at>=?
            GROUP BY substr(created_at,1,13) ORDER BY hour LIMIT 168
        """, (cutoff,)).fetchall()
    number = lambda key: int(runtime_totals[key] or 0)
    started = number("switch_started")
    successful = number("switch_success")
    return {
        "window_hours": hours,
        "player": {
            "runtime_events": number("total"),
            "buffering_starts": number("buffering"),
            "source_switch_started": started,
            "source_switch_success": successful,
            "source_switch_failed": number("switch_failed"),
            "source_switch_success_rate_percent": round(successful * 100 / started, 1) if started else None,
            "quality_fallbacks": number("quality_fallbacks"),
            "retries_scheduled": number("retries"),
            "retry_exhausted": number("exhausted"),
            "network_recovered": number("network_recovered"),
            "average_switch_duration_ms": round(runtime_totals["avg_switch_duration_ms"]) if runtime_totals["avg_switch_duration_ms"] is not None else None,
        },
        "playback_feedback": {key: int(feedback[key] or 0) for key in
            ("total", "started", "stalled", "failed", "recovered")},
        "sources": [dict(row) for row in by_source],
        "hourly": [dict(row) for row in hourly],
        "note": "Aggregated anonymous diagnostics; missing/offline client events may undercount. No source state or priority is changed.",
    }


@router.get("/v1/streams/failure-analytics")
def stream_failure_analytics(
    hours: int = 12,
    authorization: str | None = Header(default=None),
):
    """Authenticated, bounded playback-failure analytics for live stream sources."""
    admin(authorization)
    if hours < 1 or hours > 12:
        raise HTTPException(422, detail="hours must be between 1 and 12")
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    with db_connect() as db:
        ensure_feedback_schema(db)
        totals = db.execute("""
            SELECT
              COUNT(*) AS total_events,
              SUM(CASE WHEN event='failed' THEN 1 ELSE 0 END) AS failed,
              SUM(CASE WHEN event='stalled' THEN 1 ELSE 0 END) AS stalled,
              SUM(CASE WHEN event='recovered' THEN 1 ELSE 0 END) AS recovered,
              SUM(CASE WHEN event='started' THEN 1 ELSE 0 END) AS started
            FROM playback_feedback WHERE created_at>=?
        """, (cutoff,)).fetchone()
        by_error = db.execute("""
            SELECT error_code, COUNT(*) AS amount
            FROM playback_feedback
            WHERE created_at>=? AND event='failed'
            GROUP BY error_code ORDER BY amount DESC, error_code LIMIT 20
        """, (cutoff,)).fetchall()
        by_source = db.execute("""
            SELECT f.match_id,f.source_id,
                   COALESCE(s.label, f.source_id) AS label,
                   COUNT(*) AS events,
                   SUM(CASE WHEN f.event='failed' THEN 1 ELSE 0 END) AS failed,
                   SUM(CASE WHEN f.event='stalled' THEN 1 ELSE 0 END) AS stalled,
                   SUM(CASE WHEN f.event='recovered' THEN 1 ELSE 0 END) AS recovered,
                   MAX(f.created_at) AS last_event_at
            FROM playback_feedback f
            LEFT JOIN stream_sources s
              ON s.match_id=f.match_id AND s.source_id=f.source_id
            WHERE f.created_at>=?
            GROUP BY f.match_id,f.source_id
            ORDER BY failed DESC,stalled DESC,events DESC
            LIMIT 50
        """, (cutoff,)).fetchall()
        hourly = db.execute("""
            SELECT substr(created_at,1,13) AS hour,
                   SUM(CASE WHEN event='failed' THEN 1 ELSE 0 END) AS failed,
                   SUM(CASE WHEN event='stalled' THEN 1 ELSE 0 END) AS stalled,
                   SUM(CASE WHEN event='recovered' THEN 1 ELSE 0 END) AS recovered
            FROM playback_feedback
            WHERE created_at>=?
            GROUP BY substr(created_at,1,13)
            ORDER BY hour
            LIMIT 168
        """, (cutoff,)).fetchall()
    return {
        "window_hours": hours,
        "totals": {key: int(totals[key] or 0) for key in
                   ("total_events", "started", "stalled", "failed", "recovered")},
        "failed_by_error_code": [
            {"error_code": row["error_code"] or "unspecified", "count": int(row["amount"])}
            for row in by_error
        ],
        "sources": [
            {**dict(row),
             "events": int(row["events"] or 0),
             "failed": int(row["failed"] or 0),
             "stalled": int(row["stalled"] or 0),
             "recovered": int(row["recovered"] or 0)}
            for row in by_source
        ],
        "hourly": [
            {"hour": row["hour"], "failed": int(row["failed"] or 0),
             "stalled": int(row["stalled"] or 0),
             "recovered": int(row["recovered"] or 0)}
            for row in hourly
        ],
        "note": "Anonymous viewer feedback is diagnostic only and never changes source health or approval.",
    }


async def probe_source(url: str, client: httpx.AsyncClient | None = None):
    try:
        validate_public_url(url)
        if client is not None:
            return await probe_http_media(client, url)
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(8.0, connect=4.0),
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
            follow_redirects=False,
        ) as owned_client:
            return await probe_http_media(owned_client, url)
    except Exception as exc:
        return False, type(exc).__name__


async def _check_live_sources_unlocked():
    with db_connect() as db:
        ensure_feedback_schema(db)
        preview_now = datetime.now(timezone.utc)
        preview_cutoff = (preview_now + timedelta(minutes=10)).isoformat()
        preview_grace_start = (preview_now - timedelta(minutes=10)).isoformat()
        eligible_rows = db.execute("""
            SELECT s.match_id,s.source_id
            FROM stream_sources s JOIN matches m ON m.id=s.match_id
            WHERE s.enabled=1 AND s.approved=1 AND (
              (m.status='live' AND s.source_type='live') OR
              (m.status='upcoming' AND s.source_type IN ('preview','live')
               AND m.scheduled_at IS NOT NULL
               AND m.scheduled_at>=? AND m.scheduled_at<=?)
            )
        """, (preview_grace_start, preview_cutoff)).fetchall()
        # Remove schedules for deleted, disabled, unapproved or terminal-match sources.
        db.execute("""
            DELETE FROM stream_probe_schedules
            WHERE NOT EXISTS (
              SELECT 1 FROM stream_sources s
              JOIN matches m ON m.id=s.match_id
              WHERE s.match_id=stream_probe_schedules.match_id
                AND s.source_id=stream_probe_schedules.source_id
                AND s.approved=1 AND s.enabled=1
                AND (
                  (m.status='live' AND s.source_type='live') OR
                  (m.status='upcoming' AND s.source_type IN ('preview','live'))
                )
            )
        """)
        db.execute("""
            DELETE FROM stream_recovery_verifications
            WHERE NOT EXISTS (
              SELECT 1 FROM stream_sources s
              JOIN matches m ON m.id=s.match_id
              WHERE s.match_id=stream_recovery_verifications.match_id
                AND s.source_id=stream_recovery_verifications.source_id
                AND s.approved=1 AND s.enabled=1
                AND (
                  (m.status='live' AND s.source_type='live') OR
                  (m.status='upcoming' AND s.source_type IN ('preview','live'))
                )
            )
        """)
        schedule_seed_at = now()
        for eligible in eligible_rows:
            db.execute("""
                INSERT OR IGNORE INTO stream_probe_schedules
                (match_id,source_id,next_probe_at,last_probe_at,interval_seconds,last_decision,updated_at)
                VALUES(?,?,?,NULL,900,'pending',?)
            """, (eligible["match_id"], eligible["source_id"], schedule_seed_at, schedule_seed_at))
        rows = db.execute("""
            SELECT s.match_id,s.source_id,s.url,s.label,s.source_type,m.title AS match_title,
                   m.status AS match_status
            FROM stream_sources s
            JOIN matches m ON m.id=s.match_id
            JOIN stream_probe_schedules p
              ON p.match_id=s.match_id AND p.source_id=s.source_id
            WHERE s.enabled=1 AND s.approved=1 AND p.next_probe_at<=? AND (
              (m.status='live' AND s.source_type='live') OR
              (m.status='upcoming' AND s.source_type IN ('preview','live')
               AND m.scheduled_at IS NOT NULL
               AND m.scheduled_at>=? AND m.scheduled_at<=?)
            )
            ORDER BY p.next_probe_at,s.priority LIMIT 200
        """, (schedule_seed_at, preview_grace_start, preview_cutoff)).fetchall()
    rows = [
        row for row in rows
        if urlsplit(str(row["url"])).scheme.lower() in {"http", "https"}
    ]
    grouped = {
        (group[0]["match_id"], str(group[0]["url"])): group
        for group in group_probe_rows_by_match_url(rows)
    }
    semaphore = asyncio.Semaphore(8)

    async def check(group):
        async with semaphore:
            # One HTTP probe per exact URL within a match; retain separate
            # health counters, history and recovery notices per source ID.
            ok, error = await probe_source(group[0]["url"], client)
            stamp = now()
            for row in group:
                with db_connect() as db:
                    previous = db.execute(
                        "SELECT health,consecutive_failures FROM stream_sources WHERE match_id=? AND source_id=?",
                        (row["match_id"], row["source_id"]),
                    ).fetchone()
                    if previous is None:
                        continue
                    old_health = str(previous["health"] or "pending")
                    verification_row = db.execute("""
                        SELECT status,successful_probes,first_success_at
                        FROM stream_recovery_verifications
                        WHERE match_id=? AND source_id=?
                    """, (row["match_id"], row["source_id"])).fetchone()
                    failures = 0 if ok else int(previous["consecutive_failures"] or 0) + 1
                    health = "healthy" if ok else ("unhealthy" if failures >= 3 else "degraded")
                    verification = advance_recovery_verification(
                        verification_row["status"] if verification_row else None,
                        verification_row["successful_probes"] if verification_row else 0,
                        old_health, health, bool(ok),
                    )
                    if verification["status"] != "not_required":
                        first_success_at = (
                            stamp if verification["event"] == "recovery_detected"
                            else (verification_row["first_success_at"] if verification_row else stamp)
                        )
                        db.execute("""
                            INSERT INTO stream_recovery_verifications
                            (match_id,source_id,status,successful_probes,required_successes,
                             first_success_at,last_checked_at,updated_at)
                            VALUES(?,?,?,?,?,?,?,?)
                            ON CONFLICT(match_id,source_id) DO UPDATE SET
                              status=excluded.status,
                              successful_probes=excluded.successful_probes,
                              required_successes=excluded.required_successes,
                              first_success_at=excluded.first_success_at,
                              last_checked_at=excluded.last_checked_at,
                              updated_at=excluded.updated_at
                        """, (
                            row["match_id"], row["source_id"], verification["status"],
                            verification["successful_probes"], verification["required_successes"],
                            first_success_at, stamp, stamp,
                        ))
                    db.execute("""
                        UPDATE stream_sources
                        SET health=?,consecutive_failures=?,checked_at=?,last_error=?,updated_at=?
                        WHERE match_id=? AND source_id=?
                    """, (health, failures, stamp, error or None, stamp,
                          row["match_id"], row["source_id"]))
                    if health != old_health:
                        db.execute("""
                            INSERT INTO stream_health_events
                            (match_id,source_id,previous_health,current_health,reason,checked_at)
                            VALUES(?,?,?,?,?,?)
                        """, (row["match_id"], row["source_id"], old_health, health,
                              error or ("probe_recovered" if health == "healthy" else "probe_failed"), stamp))
                        if old_health in {"degraded", "unhealthy"} and health == "healthy":
                            queue_recovery_notification(
                                db,
                                f"probe_recovered:{row['match_id']}:{row['source_id']}:{stamp}",
                                row["match_id"], row["source_id"], "probe_recovered",
                                {
                                    "event_type": "probe_recovered",
                                    "match_id": row["match_id"],
                                    "match_title": row["match_title"],
                                    "source_id": row["source_id"],
                                    "source_label": row["label"],
                                    "title": "Previously unhealthy source is healthy again",
                                    "details": f"Previous state: {old_health}; current state: healthy. The server probe succeeded.",
                                }, stamp,
                            )
                    db.execute("""
                        DELETE FROM stream_health_events
                        WHERE id NOT IN (SELECT id FROM stream_health_events ORDER BY id DESC LIMIT 5000)
                    """)
                    # Persist measured automated-worker probe outcomes as advisory AI decisions.
                    # Material changes are immediate; unchanged results are sampled every 15 minutes.
                    error_text = str(error or "").lower()
                    if any(token in error_text for token in ("timeout", "timed out")):
                        error_category = "timeout"
                    elif any(token in error_text for token in ("dns", "resolve", "network")):
                        error_category = "dns_or_network"
                    elif any(token in error_text for token in ("tls", "ssl", "certificate")):
                        error_category = "tls_certificate"
                    elif any(token in error_text for token in ("manifest", "m3u8", "mpd", "playlist")):
                        error_category = "manifest_validation"
                    elif any(token in error_text for token in ("http 4", "status 4", "403", "404")):
                        error_category = "upstream_client_error"
                    elif any(token in error_text for token in ("http 5", "status 5", "502", "503", "504")):
                        error_category = "upstream_server_error"
                    elif error_text:
                        error_category = "other_probe_error"
                    else:
                        error_category = None
                    decision = decide_after_probe_recheck(
                        health, old_health, failures, error_category,
                        evidence_basis="automated_worker_probe",
                    )
                    last_decision_row = db.execute("""
                        SELECT decision_json,created_at FROM stream_ai_decisions
                        WHERE match_id=? AND source_id=?
                        ORDER BY created_at DESC LIMIT 1
                    """, (row["match_id"], row["source_id"])).fetchone()
                    previous_decision = None
                    if last_decision_row is not None:
                        try:
                            parsed_decision = json.loads(last_decision_row["decision_json"])
                            previous_decision = parsed_decision if isinstance(parsed_decision, dict) else None
                        except (TypeError, ValueError):
                            previous_decision = None
                    last_recorded_at = last_decision_row["created_at"] if last_decision_row else None
                    if should_record_automated_probe_decision(
                        previous_decision, decision, last_recorded_at, stamp
                    ):
                        db.execute("""
                            INSERT INTO stream_ai_decisions
                            (decision_id,match_id,source_id,decision_json,created_at)
                            VALUES(?,?,?,?,?)
                        """, (
                            uuid.uuid4().hex, row["match_id"], row["source_id"],
                            json.dumps(decision, ensure_ascii=False), stamp,
                        ))
                        db.execute("""
                            DELETE FROM stream_ai_decisions
                            WHERE decision_id NOT IN (
                                SELECT decision_id FROM stream_ai_decisions
                                ORDER BY created_at DESC LIMIT 5000
                            )
                        """)
                    interval_seconds = 60 if row["match_status"] == "upcoming" and row["source_type"] == "live" else probe_schedule_interval_seconds(decision, row["match_status"])
                    probe_stamp = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                    next_probe_at = (
                        probe_stamp + timedelta(seconds=interval_seconds)
                    ).isoformat()
                    db.execute("""
                        INSERT INTO stream_probe_schedules
                        (match_id,source_id,next_probe_at,last_probe_at,interval_seconds,last_decision,updated_at)
                        VALUES(?,?,?,?,?,?,?)
                        ON CONFLICT(match_id,source_id) DO UPDATE SET
                          next_probe_at=excluded.next_probe_at,
                          last_probe_at=excluded.last_probe_at,
                          interval_seconds=excluded.interval_seconds,
                          last_decision=excluded.last_decision,
                          updated_at=excluded.updated_at
                    """, (
                        row["match_id"], row["source_id"], next_probe_at,
                        stamp, interval_seconds, decision["decision"], stamp,
                    ))

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(8.0, connect=4.0),
        limits=httpx.Limits(max_connections=8, max_keepalive_connections=8),
        follow_redirects=False,
    ) as client:
        await asyncio.gather(*(check(group) for group in grouped.values()), return_exceptions=True)


# Local serialization is always retained. When CRICKET_GURU_REDIS_URL is configured,
# a renewable Redis lease additionally coordinates every server process sharing
# that Redis deployment. Redis failures fail closed rather than silently falling
# back to a process-local lock while multi-instance mode was explicitly enabled.
_source_health_check_lock = asyncio.Lock()
_SOURCE_HEALTH_REDIS_LOCK_KEY = "cricket_guru:locks:stream-health-probe"
_SOURCE_HEALTH_REDIS_LEASE_SECONDS = 90
_SOURCE_HEALTH_REDIS_RENEW_SECONDS = 25


async def _run_with_redis_source_health_lock(operation, redis_url: str):
    from redis.asyncio import Redis

    client = Redis.from_url(
        redis_url,
        decode_responses=True,
        socket_connect_timeout=3,
        socket_timeout=5,
        health_check_interval=30,
    )
    lock = client.lock(
        _SOURCE_HEALTH_REDIS_LOCK_KEY,
        timeout=_SOURCE_HEALTH_REDIS_LEASE_SECONDS,
        blocking_timeout=120,
    )
    acquired = False
    renewal_task = None
    operation_task = None

    async def renew_lease():
        while True:
            await asyncio.sleep(_SOURCE_HEALTH_REDIS_RENEW_SECONDS)
            extended = await lock.extend(
                _SOURCE_HEALTH_REDIS_LEASE_SECONDS,
                replace_ttl=True,
            )
            if not extended:
                raise RuntimeError("Distributed stream health lock lease was lost")

    try:
        acquired = await lock.acquire()
        if not acquired:
            raise RuntimeError("Could not acquire distributed stream health lock")
        operation_task = asyncio.create_task(operation())
        renewal_task = asyncio.create_task(renew_lease())
        done, _ = await asyncio.wait(
            {operation_task, renewal_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        if renewal_task in done:
            error = renewal_task.exception()
            if error is not None:
                operation_task.cancel()
                await asyncio.gather(operation_task, return_exceptions=True)
                raise RuntimeError("Distributed stream health lock renewal failed") from error
        return await operation_task
    finally:
        if renewal_task is not None:
            renewal_task.cancel()
            await asyncio.gather(renewal_task, return_exceptions=True)
        if operation_task is not None and not operation_task.done():
            operation_task.cancel()
            await asyncio.gather(operation_task, return_exceptions=True)
        if acquired:
            try:
                await lock.release()
            except Exception:
                # A lease may have expired or ownership may have changed. Redis
                # token checks prevent this process from releasing another owner.
                pass
        await client.aclose()


async def run_exclusive_source_health_check(operation):
    async with _source_health_check_lock:
        redis_url = os.getenv("CRICKET_GURU_REDIS_URL", "").strip()
        if redis_url:
            return await _run_with_redis_source_health_lock(operation, redis_url)
        return await operation()


async def check_live_sources():
    return await run_exclusive_source_health_check(_check_live_sources_unlocked)

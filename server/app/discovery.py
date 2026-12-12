"""Safe intake and Owner review queue for newly discovered live-match sources.

Discovery agents may submit candidate URLs, but submissions are never viewer
eligible and never modify the approved stream registry.
"""
from __future__ import annotations

import hmac
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from .security import require_owner_access
from .streams import validate_public_url

router = APIRouter()


def db_connect():
    # Use the exact same configured database connection as the main service.
    # Import lazily to avoid a module-import cycle (main registers this router).
    from . import main
    return main.connect()


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_schema() -> None:
    with db_connect() as db:
        db.execute("""
          CREATE TABLE IF NOT EXISTS discovered_stream_sources (
            discovery_id TEXT PRIMARY KEY,
            match_id TEXT NOT NULL,
            label TEXT NOT NULL,
            url TEXT NOT NULL,
            source_country TEXT NOT NULL DEFAULT '',
            quality TEXT NOT NULL DEFAULT '',
            discovery_method TEXT NOT NULL DEFAULT '',
            evidence_json TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'pending'
              CHECK(status IN ('pending','accepted','rejected')),
            submitted_at TEXT NOT NULL,
            reviewed_at TEXT,
            review_note TEXT NOT NULL DEFAULT '',
            UNIQUE(match_id,url)
          )
        """)
        db.execute("""
          CREATE INDEX IF NOT EXISTS idx_discovered_sources_review
          ON discovered_stream_sources(status,submitted_at DESC)
        """)
        columns = {row["name"] for row in db.execute("PRAGMA table_info(discovered_stream_sources)")}
        if "registered_source_id" not in columns:
            db.execute("ALTER TABLE discovered_stream_sources ADD COLUMN registered_source_id TEXT")
        if "registered_at" not in columns:
            db.execute("ALTER TABLE discovered_stream_sources ADD COLUMN registered_at TEXT")


class DiscoveredSourceInput(BaseModel):
    match_id: str = Field(min_length=1, max_length=180)
    label: str = Field(min_length=1, max_length=160)
    url: str = Field(min_length=8, max_length=2048)
    source_country: str = Field(default="", max_length=100)
    quality: str = Field(default="", max_length=24)
    discovery_method: str = Field(default="provider", max_length=80)
    evidence: dict = Field(default_factory=dict)


class DiscoveryReviewInput(BaseModel):
    decision: str = Field(pattern="^(accept|reject)$")
    note: str = Field(default="", max_length=500)


def _require_discovery_agent(authorization: str | None) -> None:
    expected = os.getenv("CRICKET_GURU_DISCOVERY_TOKEN", "").strip()
    supplied = (authorization or "").strip()
    if not expected or not supplied.startswith("Bearer "):
        raise HTTPException(503 if not expected else 401, "Discovery agent authentication unavailable")
    if not hmac.compare_digest(supplied[7:].strip(), expected):
        raise HTTPException(401, "Invalid discovery agent credential")


def _safe_evidence(value: dict) -> str:
    # Keep bounded, non-secret evidence only; never store request headers/tokens.
    allowed = {
        "provider", "channel", "event", "observed_at", "probe_status", "content_type",
        "result_title", "result_description", "rights_status", "requires_owner_review",
        "authorization_evidence", "candidate_kind",
    }
    clean = {}
    for key, item in value.items():
        if key in allowed and isinstance(item, (str, int, float, bool)):
            clean[key] = str(item)[:500]
        elif key == "match_identity" and isinstance(item, dict):
            clean[key] = {
                "confidence": str(item.get("confidence", "low"))[:16],
                "reason": str(item.get("reason", "unverified"))[:64],
                "left_team_confirmed": bool(item.get("left_team_confirmed", False)),
                "right_team_confirmed": bool(item.get("right_team_confirmed", False)),
                "conflicting_team_pair_detected": bool(item.get("conflicting_team_pair_detected", False)),
                "matched_team_count": max(0, min(2, int(item.get("matched_team_count", 0) or 0))),
            }
        elif key == "technical_probe" and isinstance(item, dict):
            clean[key] = {
                "status": str(item.get("status", "unknown"))[:16],
                "error_code": str(item.get("error_code", ""))[:80],
                "checked_at": str(item.get("checked_at", ""))[:64],
                "method": str(item.get("method", ""))[:64],
            }
    return json.dumps(clean, ensure_ascii=False, separators=(",", ":"))


@router.post("/v1/discovery/sources")
def submit_discovered_source(
    payload: DiscoveredSourceInput,
    authorization: str | None = Header(default=None),
):
    """Accept a candidate from a configured discovery agent; never auto-approve."""
    _require_discovery_agent(authorization)
    validate_public_url(payload.url)
    host = (urlsplit(payload.url).hostname or "").lower()
    if not host:
        raise HTTPException(422, "Source URL has no hostname")
    ensure_schema()
    stamp = now()
    discovery_id = uuid.uuid4().hex
    with db_connect() as db:
        match = db.execute(
            "SELECT id,status FROM matches WHERE id=?", (payload.match_id,)
        ).fetchone()
        if match is None or match["status"] not in {"upcoming", "live"}:
            raise HTTPException(409, "Candidate must belong to an existing upcoming or live match")
        existing = db.execute(
            "SELECT discovery_id,status FROM discovered_stream_sources WHERE match_id=? AND url=?",
            (payload.match_id, payload.url),
        ).fetchone()
        if existing:
            return {
                "ok": True,
                "discovery_id": existing["discovery_id"],
                "status": existing["status"],
                "duplicate": True,
                "viewer_eligible": False,
            }
        db.execute("""
          INSERT INTO discovered_stream_sources(
            discovery_id,match_id,label,url,source_country,quality,
            discovery_method,evidence_json,status,submitted_at
          ) VALUES(?,?,?,?,?,?,?,?, 'pending',?)
        """, (
            discovery_id, payload.match_id, payload.label.strip(), payload.url,
            payload.source_country.strip(), payload.quality.strip(),
            payload.discovery_method.strip(), _safe_evidence(payload.evidence), stamp,
        ))
    return {
        "ok": True,
        "discovery_id": discovery_id,
        "status": "pending",
        "viewer_eligible": False,
    }


@router.get("/v1/discovery/sources/admin")
def list_discovered_sources(
    status: str = "pending",
    limit: int = 100,
    authorization: str | None = Header(default=None),
):
    require_owner_access(authorization)
    if status not in {"pending", "accepted", "rejected", "all"}:
        raise HTTPException(422, "Invalid discovery status")
    if not 1 <= limit <= 500:
        raise HTTPException(422, "Limit must be 1–500")
    ensure_schema()
    with db_connect() as db:
        if status == "all":
            rows = db.execute(
                """SELECT d.*,m.title AS match_title,m.sport AS match_sport,m.status AS match_status,
                          m.scheduled_at AS match_scheduled_at
                   FROM discovered_stream_sources d
                   LEFT JOIN matches m ON m.id=d.match_id
                   ORDER BY d.submitted_at DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        else:
            rows = db.execute(
                """SELECT d.*,m.title AS match_title,m.sport AS match_sport,m.status AS match_status,
                          m.scheduled_at AS match_scheduled_at
                   FROM discovered_stream_sources d
                   LEFT JOIN matches m ON m.id=d.match_id
                   WHERE d.status=? ORDER BY d.submitted_at DESC LIMIT ?""",
                (status, limit),
            ).fetchall()
    return {"sources": [{
        "discovery_id": row["discovery_id"],
        "match_id": row["match_id"],
        "match_title": row["match_title"],
        "match_sport": row["match_sport"],
        "match_status": row["match_status"],
        "match_scheduled_at": row["match_scheduled_at"],
        "label": row["label"],
        "url": row["url"],
        "source_host": (urlsplit(row["url"]).hostname or ""),
        "source_country": row["source_country"],
        "quality": row["quality"],
        "discovery_method": row["discovery_method"],
        "evidence": json.loads(row["evidence_json"] or "{}"),
        "status": row["status"],
        "submitted_at": row["submitted_at"],
        "reviewed_at": row["reviewed_at"],
        "review_note": row["review_note"],
        "registered_source_id": row["registered_source_id"],
        "registered_at": row["registered_at"],
        "viewer_eligible": False,
    } for row in rows]}


@router.get("/v1/admin/sports/operations/status")
def sports_operations_status(
    authorization: str | None = Header(default=None),
):
    """Owner-only, database-grounded snapshot for the in-app AI operator."""
    require_owner_access(authorization)
    ensure_schema()
    with db_connect() as db:
        match_rows = db.execute(
            "SELECT status,COUNT(*) AS n FROM matches GROUP BY status"
        ).fetchall()
        review_rows = db.execute(
            "SELECT status,COUNT(*) AS n FROM discovered_stream_sources GROUP BY status"
        ).fetchall()
        pending_kind_rows = db.execute("""
            SELECT CASE
                     WHEN evidence_json LIKE '%"candidate_kind":"media_manifest"%' THEN 'media_manifest'
                     WHEN evidence_json LIKE '%"candidate_kind":"source_page"%' THEN 'source_page'
                     ELSE 'unclassified'
                   END AS candidate_kind,
                   COUNT(*) AS n
            FROM discovered_stream_sources
            WHERE status='pending'
            GROUP BY candidate_kind
        """).fetchall()
        source_rows = db.execute(
            """SELECT
                 COUNT(*) AS total,
                 SUM(CASE WHEN approved=1 AND enabled=1 THEN 1 ELSE 0 END) AS approved_enabled,
                 SUM(CASE WHEN approved=1 AND enabled=1 AND health='healthy' THEN 1 ELSE 0 END) AS healthy_approved,
                 SUM(CASE WHEN approved=1 AND enabled=1 AND health!='healthy' THEN 1 ELSE 0 END) AS degraded_approved
               FROM stream_sources"""
        ).fetchone()
        fresh_cutoff = datetime.fromtimestamp(
            datetime.now(timezone.utc).timestamp() - 180, timezone.utc
        ).isoformat()
        live_readiness_rows = db.execute(
            """SELECT m.id AS match_id,m.title,
                      COUNT(s.source_id) AS ready_sources
               FROM matches m
               LEFT JOIN stream_sources s
                 ON s.match_id=m.id AND s.source_type='live'
                AND s.approved=1 AND s.enabled=1 AND s.health='healthy'
                AND s.checked_at IS NOT NULL AND s.checked_at>=?
               WHERE m.status='live'
               GROUP BY m.id,m.title
               ORDER BY m.title LIMIT 100""",
            (fresh_cutoff,),
        ).fetchall()
    matches = {str(row["status"]): int(row["n"]) for row in match_rows}
    reviews = {str(row["status"]): int(row["n"]) for row in review_rows}
    from .fixture_provider import fixture_provider_status
    from .web_search_discovery import web_search_discovery_status
    fixture = fixture_provider_status()
    research = web_search_discovery_status()
    return {
        "ok": True,
        "as_of": now(),
        "matches": {
            "live": matches.get("live", 0),
            "upcoming": matches.get("upcoming", 0),
            "finished": matches.get("finished", 0),
            "other": sum(value for key, value in matches.items()
                         if key not in {"live", "upcoming", "finished"}),
            "by_status": matches,
        },
        "stream_sources": {
            "total": int(source_rows["total"] or 0),
            "approved_enabled": int(source_rows["approved_enabled"] or 0),
            "healthy_approved": int(source_rows["healthy_approved"] or 0),
            "degraded_approved": int(source_rows["degraded_approved"] or 0),
            "freshness_window_seconds": 180,
        },
        "live_match_stream_readiness": [
            {
                "match_id": row["match_id"],
                "title": row["title"],
                "ready_sources": int(row["ready_sources"] or 0),
                "backup_sources": max(0, int(row["ready_sources"] or 0) - 1),
                "failover_candidates_ready": int(row["ready_sources"] or 0) >= 2,
            }
            for row in live_readiness_rows
        ],
        "source_review": {
            "pending": reviews.get("pending", 0),
            "accepted": reviews.get("accepted", 0),
            "rejected": reviews.get("rejected", 0),
            "pending_by_kind": {
                str(row["candidate_kind"]): int(row["n"])
                for row in pending_kind_rows
            },
            "by_status": reviews,
        },
        "automation": {
            "fixture_ingestion_ready": bool(fixture.get("runtime_ready")),
            "fixture_provider_configured": bool(fixture.get("configured")),
            "web_source_research_ready": bool(research.get("configured")),
            "web_source_research_provider": research.get("provider"),
            "technical_candidate_triage": True,
            "automatic_rights_approval": False,
            "automatic_unapproved_source_activation": False,
        },
        "truth_policy": "Counts are read from the production database at request time. Candidate sources do not count as approved playback sources.",
    }


@router.post("/v1/discovery/sources/{discovery_id}/review")
def review_discovered_source(
    discovery_id: str,
    payload: DiscoveryReviewInput,
    authorization: str | None = Header(default=None),
):
    require_owner_access(authorization)
    ensure_schema()
    stamp = now()
    with db_connect() as db:
        row = db.execute(
            "SELECT discovery_id,match_id,status FROM discovered_stream_sources WHERE discovery_id=?",
            (discovery_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Discovered source not found")
        if row["status"] != "pending":
            raise HTTPException(409, "Discovery candidate has already been reviewed")
        db.execute("""
          UPDATE discovered_stream_sources
          SET status=?,reviewed_at=?,review_note=?
          WHERE discovery_id=? AND status='pending'
        """, (
            "accepted" if payload.decision == "accept" else "rejected",
            stamp, payload.note.strip(), discovery_id,
        ))
    # Acceptance means accepted into the review workflow only. A separate
    # stream-source registration and health/Owner approval is still required.
    return {
        "ok": True,
        "discovery_id": discovery_id,
        "status": "accepted" if payload.decision == "accept" else "rejected",
        "stream_registry_changed": False,
        "viewer_eligible": False,
    }


@router.post("/v1/discovery/sources/{discovery_id}/approve")
def approve_discovered_source(
    discovery_id: str,
    authorization: str | None = Header(default=None),
):
    """Owner approval records the rights decision; only a verified fresh source is activated."""
    require_owner_access(authorization)
    ensure_schema()
    if len(discovery_id) != 32 or any(ch not in "0123456789abcdef" for ch in discovery_id.lower()):
        raise HTTPException(422, "Invalid discovery ID")
    with db_connect() as db:
        row = db.execute(
            "SELECT status FROM discovered_stream_sources WHERE discovery_id=?",
            (discovery_id.lower(),),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Discovery candidate not found")
        if row["status"] == "pending":
            db.execute(
                "UPDATE discovered_stream_sources SET status='accepted',reviewed_at=?,review_note='Owner approved' WHERE discovery_id=? AND status='pending'",
                (now(), discovery_id.lower()),
            )
        elif row["status"] != "accepted":
            raise HTTPException(409, "Candidate is no longer awaiting approval")
    # Activation independently enforces exact-match confidence and a fresh healthy probe.
    return activate_accepted_discovery_source(discovery_id.lower(), authorization=authorization)


@router.delete("/v1/discovery/sources/{discovery_id}")
def delete_discovered_source(
    discovery_id: str,
    authorization: str | None = Header(default=None),
):
    """Delete only this discovery candidate and its own registered stream row, if any."""
    require_owner_access(authorization)
    ensure_schema()
    if len(discovery_id) != 32 or any(ch not in "0123456789abcdef" for ch in discovery_id.lower()):
        raise HTTPException(422, "Invalid discovery ID")
    with db_connect() as db:
        row = db.execute(
            "SELECT match_id,registered_source_id FROM discovered_stream_sources WHERE discovery_id=?",
            (discovery_id.lower(),),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Discovery candidate not found")
        if row["registered_source_id"]:
            db.execute(
                "DELETE FROM stream_sources WHERE match_id=? AND source_id=? AND added_by='ai_discovery'",
                (row["match_id"], row["registered_source_id"]),
            )
        db.execute(
            "DELETE FROM discovered_stream_sources WHERE discovery_id=?",
            (discovery_id.lower(),),
        )
    return {"ok": True, "discovery_id": discovery_id.lower(), "deleted": True}


@router.post("/v1/discovery/sources/{discovery_id}/register")
def register_accepted_discovery_source(
    discovery_id: str,
    authorization: str | None = Header(default=None),
):
    """Register an Owner-accepted candidate as a disabled-for-playback pending source."""
    require_owner_access(authorization)
    ensure_schema()
    from .streams import ensure_feedback_schema
    with db_connect() as db:
        ensure_feedback_schema(db)
        row = db.execute("""
          SELECT discovery_id,match_id,label,url,status,registered_source_id
          FROM discovered_stream_sources WHERE discovery_id=?
        """, (discovery_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Discovered source not found")
        if row["status"] != "accepted":
            raise HTTPException(409, "Only Owner-accepted candidates can be registered")
        if row["registered_source_id"]:
            return {
                "ok": True, "match_id": row["match_id"],
                "source_id": row["registered_source_id"],
                "already_registered": True, "approved": False,
                "health": "pending", "viewer_eligible": False,
            }
        match = db.execute("SELECT status FROM matches WHERE id=?", (row["match_id"],)).fetchone()
        if match is None or match["status"] not in {"upcoming", "live"}:
            raise HTTPException(409, "The exact match is no longer upcoming or live; source was not registered")
        source_id = "disc_" + row["discovery_id"][:32]
        stamp = now()
        db.execute("""
          INSERT INTO stream_sources
            (match_id,source_id,label,url,priority,approved,enabled,health,
             consecutive_failures,updated_at,quality_urls,added_by)
          VALUES(?,?,?,?,100,0,1,'pending',0,?,'{}','ai_discovery')
          ON CONFLICT(match_id,source_id) DO NOTHING
        """, (row["match_id"], source_id, row["label"], row["url"], stamp))
        db.execute("""
          UPDATE discovered_stream_sources
          SET registered_source_id=?,registered_at=?
          WHERE discovery_id=? AND status='accepted' AND registered_source_id IS NULL
        """, (source_id, stamp, discovery_id))
    return {
        "ok": True, "match_id": row["match_id"], "source_id": source_id,
        "already_registered": False, "approved": False,
        "health": "pending", "viewer_eligible": False,
    }


def activate_accepted_discovery_source(
    discovery_id: str,
    authorization: str | None = None,
) -> dict:
    """Activate only an explicitly Owner-accepted, exact-match, freshly probed candidate.

    Approval records the Owner's rights decision. The source remains health='pending'
    until the independent live-source worker probes it; it is never immediately
    Viewer-eligible.
    """
    require_owner_access(authorization)
    ensure_schema()
    if len(discovery_id) != 32 or any(ch not in "0123456789abcdef" for ch in discovery_id.lower()):
        raise HTTPException(422, "Invalid discovery ID")
    with db_connect() as db:
        from .streams import ensure_feedback_schema
        ensure_feedback_schema(db)
        row = db.execute("""
            SELECT d.discovery_id,d.match_id,d.label,d.url,d.status,d.evidence_json,
                   d.registered_source_id,m.status AS match_status
            FROM discovered_stream_sources d
            JOIN matches m ON m.id=d.match_id
            WHERE d.discovery_id=?
        """, (discovery_id.lower(),)).fetchone()
        if row is None:
            raise HTTPException(404, "Discovery candidate or exact match not found")
        if row["status"] != "accepted":
            raise HTTPException(409, "Owner must accept the candidate before activation")
        if row["match_status"] not in {"upcoming", "live"}:
            raise HTTPException(409, "Exact match is no longer upcoming or live")
        try:
            evidence = json.loads(row["evidence_json"] or "{}")
            if not isinstance(evidence, dict):
                evidence = {}
        except (TypeError, ValueError):
            evidence = {}
        identity = evidence.get("match_identity") if isinstance(evidence.get("match_identity"), dict) else {}
        technical = evidence.get("technical_probe") if isinstance(evidence.get("technical_probe"), dict) else {}
        try:
            matched_team_count = int(identity.get("matched_team_count", 0) or 0)
        except (TypeError, ValueError, OverflowError):
            matched_team_count = 0
        if (identity.get("confidence") != "high"
                or identity.get("conflicting_team_pair_detected") is True
                or matched_team_count < 2):
            raise HTTPException(409, "Exact match identity is not confirmed with high confidence")
        if technical.get("status") != "healthy":
            raise HTTPException(409, "Candidate has not passed the technical media probe")
        try:
            checked_at = datetime.fromisoformat(str(technical.get("checked_at", "")).replace("Z", "+00:00"))
            if checked_at.tzinfo is None:
                raise ValueError("timezone required")
            age = (datetime.now(timezone.utc) - checked_at.astimezone(timezone.utc)).total_seconds()
            if age < 0 or age > 900:
                raise ValueError("technical probe is stale")
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(409, "Technical probe is missing, stale or has no timezone")
        validate_public_url(row["url"])
        source_id = row["registered_source_id"] or ("disc_" + row["discovery_id"])
        stamp = now()
        db.execute("""
            INSERT INTO stream_sources
              (match_id,source_id,label,url,priority,approved,enabled,health,
               consecutive_failures,checked_at,last_error,quality_urls,source_type,updated_at,added_by)
            VALUES(?,?,?,?,100,1,1,'pending',0,NULL,NULL,'{}','live',?,'ai_discovery')
            ON CONFLICT(match_id,source_id) DO UPDATE SET
              label=excluded.label,url=excluded.url,approved=1,enabled=1,
              health='pending',consecutive_failures=0,checked_at=NULL,
              last_error=NULL,source_type='live',updated_at=excluded.updated_at
        """, (row["match_id"], source_id, row["label"], row["url"], stamp))
        db.execute("""
            UPDATE discovered_stream_sources
            SET registered_source_id=?,registered_at=COALESCE(registered_at,?)
            WHERE discovery_id=? AND status='accepted'
        """, (source_id, stamp, discovery_id.lower()))
    return {
        "ok": True,
        "match_id": row["match_id"],
        "source_id": source_id,
        "owner_accepted": True,
        "approved": True,
        "enabled": True,
        "health": "pending",
        "awaiting_server_probe": True,
        "viewer_eligible": False,
        "note": "Owner acceptance records the rights decision; the independent server probe must pass before the Player receives this source.",
    }


@router.get("/v1/matches/{match_id}/source-readiness")
def match_source_readiness(
    match_id: str,
    target: int = 5,
    authorization: str | None = Header(default=None),
):
    """Report exact-match preparation against the five-source readiness target.

    Only approved, enabled, healthy sources with a fresh probe count as ready.
    Pending discovery candidates are reported separately and never counted.
    """
    require_owner_access(authorization)
    if target < 1 or target > 10:
        raise HTTPException(422, "target must be between 1 and 10")
    ensure_schema()
    from . import main
    cutoff = datetime.now(timezone.utc).timestamp() - 180
    cutoff_iso = datetime.fromtimestamp(cutoff, timezone.utc).isoformat()
    with db_connect() as db:
        match = db.execute(
            "SELECT id,title,status,scheduled_at FROM matches WHERE id=?",
            (match_id,),
        ).fetchone()
        if match is None:
            raise HTTPException(404, "Match not found")
        ready_rows = db.execute("""
            SELECT source_id,label,priority,health,checked_at
            FROM stream_sources
            WHERE match_id=? AND approved=1 AND enabled=1
              AND health='healthy' AND checked_at IS NOT NULL AND checked_at>=?
            ORDER BY priority ASC,source_id ASC
            LIMIT 10
        """, (match_id, cutoff_iso)).fetchall()
        pending_count = db.execute("""
            SELECT COUNT(*) AS n FROM discovered_stream_sources
            WHERE match_id=? AND status='pending'
        """, (match_id,)).fetchone()["n"]
        accepted_count = db.execute("""
            SELECT COUNT(*) AS n FROM discovered_stream_sources
            WHERE match_id=? AND status='accepted'
        """, (match_id,)).fetchone()["n"]
    ready_count = len(ready_rows)
    return {
        "match_id": match["id"],
        "match_title": match["title"],
        "match_status": match["status"],
        "scheduled_at": match["scheduled_at"],
        "target_sources": target,
        "ready_sources": ready_count,
        "missing_sources": max(0, target - ready_count),
        "ready": ready_count >= target,
        "freshness_window_seconds": 180,
        "ready_source_ids": [row["source_id"] for row in ready_rows],
        "pending_review_candidates": int(pending_count or 0),
        "accepted_unregistered_candidates": int(accepted_count or 0),
        "pending_candidates_count_toward_target": False,
        "scope": "exact_match_only",
        "note": "Only explicitly approved, enabled, healthy sources with a probe no older than 180 seconds count. Pending candidates require Owner review and do not count toward playback readiness.",
    }

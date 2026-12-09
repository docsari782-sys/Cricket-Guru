"""Autonomous technical triage for discovered sports stream candidates.

This phase validates media reachability and manifest/segment structure only.
It never grants broadcast rights, approves a source, or makes it Viewer-eligible.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import httpx

from .discovery import db_connect, ensure_schema
from .media_probe import probe_http_media

MAX_CANDIDATES_PER_CYCLE = 12
PROBE_INTERVAL_SECONDS = 900
PROBE_TIMEOUT = httpx.Timeout(10.0, connect=4.0)


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _evidence_with_probe(raw: str, result: dict) -> str:
    try:
        value = json.loads(raw or "{}")
        if not isinstance(value, dict):
            value = {}
    except (TypeError, ValueError):
        value = {}
    # Store only bounded technical facts, never response bodies or headers.
    value["technical_probe"] = {
        "status": result["status"],
        "error_code": result.get("error_code", ""),
        "checked_at": result["checked_at"],
        "method": "bounded_manifest_and_media_probe",
    }
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


async def probe_pending_sources(force: bool = False) -> dict:
    """Probe a bounded batch of pending candidates; all remain pending for Owner review."""
    ensure_schema()
    from .source_page_extractor import extract_pending_source_pages
    page_extraction = await extract_pending_source_pages(force=force)
    now = datetime.now(timezone.utc)
    cutoff = (now.timestamp() - PROBE_INTERVAL_SECONDS)
    with db_connect() as db:
        rows = db.execute(
            """SELECT discovery_id,url,evidence_json FROM (
                   SELECT discovery_id,url,evidence_json,submitted_at,
                     ROW_NUMBER() OVER (
                       PARTITION BY match_id
                       ORDER BY
                         CASE
                           WHEN CASE WHEN json_valid(evidence_json)
                             THEN json_extract(evidence_json, '$.match_identity.confidence')
                             ELSE '' END = 'high' THEN 0
                           WHEN CASE WHEN json_valid(evidence_json)
                             THEN json_extract(evidence_json, '$.match_identity.confidence')
                             ELSE '' END = 'medium' THEN 1
                           ELSE 2
                         END,
                         CASE WHEN CASE WHEN json_valid(evidence_json)
                           THEN json_extract(evidence_json, '$.candidate_kind')
                           ELSE '' END = 'media_manifest' THEN 0 ELSE 1 END,
                         submitted_at ASC, discovery_id ASC
                     ) AS match_rank
                   FROM discovered_stream_sources
                   WHERE status='pending'
                     AND CASE WHEN json_valid(evidence_json)
                       THEN COALESCE(json_extract(evidence_json, '$.candidate_kind'), '')
                       ELSE '' END != 'source_page'
                     AND (
                       ? = 1
                       OR CASE WHEN json_valid(evidence_json)
                         THEN json_extract(evidence_json, '$.technical_probe.checked_at')
                         ELSE NULL END IS NULL
                       OR julianday(CASE WHEN json_valid(evidence_json)
                         THEN json_extract(evidence_json, '$.technical_probe.checked_at')
                         ELSE NULL END) IS NULL
                       OR julianday(CASE WHEN json_valid(evidence_json)
                         THEN json_extract(evidence_json, '$.technical_probe.checked_at')
                         ELSE NULL END) <= julianday(?)
                     )
               )
               ORDER BY match_rank ASC,submitted_at ASC,discovery_id ASC
               LIMIT 500""", (int(force), datetime.fromtimestamp(cutoff, timezone.utc).isoformat())
        ).fetchall()

    counts = {"checked": 0, "healthy": 0, "unhealthy": 0, "failed": 0, "skipped": 0}
    limits = httpx.Limits(max_connections=3, max_keepalive_connections=1)
    async with httpx.AsyncClient(
        timeout=PROBE_TIMEOUT, limits=limits, follow_redirects=False, trust_env=False
    ) as client:
        for row in rows:
            if counts["checked"] + counts["failed"] >= MAX_CANDIDATES_PER_CYCLE:
                break
            try:
                evidence = json.loads(row["evidence_json"] or "{}")
                # Keep public watch/source pages in the Owner queue, but never
                # treat an HTML page as a media manifest endpoint.
                if isinstance(evidence, dict) and evidence.get("candidate_kind") == "source_page":
                    counts["skipped"] += 1
                    continue
                previous = evidence.get("technical_probe", {}) if isinstance(evidence, dict) else {}
                checked_at = previous.get("checked_at") if isinstance(previous, dict) else None
                if not force and checked_at:
                    try:
                        parsed = datetime.fromisoformat(str(checked_at).replace("Z", "+00:00"))
                        if parsed.tzinfo is None:
                            parsed = parsed.replace(tzinfo=timezone.utc)
                        if parsed.timestamp() > cutoff:
                            counts["skipped"] += 1
                            continue
                    except ValueError:
                        pass
                ok, error = await probe_http_media(client, row["url"])
                result = {
                    "status": "healthy" if ok else "unhealthy",
                    "error_code": "" if ok else str(error)[:80],
                    "checked_at": _stamp(),
                }
                with db_connect() as db:
                    db.execute(
                        "UPDATE discovered_stream_sources SET evidence_json=? "
                        "WHERE discovery_id=? AND status='pending'",
                        (_evidence_with_probe(row["evidence_json"], result), row["discovery_id"]),
                    )
                counts["checked"] += 1
                counts["healthy" if ok else "unhealthy"] += 1
            except asyncio.CancelledError:
                raise
            except Exception:
                counts["failed"] += 1
    return {
        "ok": counts["failed"] == 0 and page_extraction["ok"],
        **counts,
        "source_page_extraction": page_extraction,
        "viewer_eligible": 0,
        "auto_approved": 0,
        "note": "Technical reachability is not proof of broadcast rights; candidates remain pending Owner review.",
    }


def source_probe_capability() -> dict:
    return {
        "available": True,
        "automatic": True,
        "candidate_limit_per_cycle": MAX_CANDIDATES_PER_CYCLE,
        "probe_interval_seconds": PROBE_INTERVAL_SECONDS,
        "scheduling_strategy": "round_robin_by_match",
        "match_fairness": True,
        "source_pages_excluded_before_batch_limit": True,
        "candidate_order": ["high_match_identity", "medium_match_identity", "other", "media_manifest_tiebreak"],
        "checks_manifest_and_referenced_media": True,
        "follows_redirects": False,
        "auto_approves": False,
        "viewer_activation": False,
    }

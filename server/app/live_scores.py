"""Trusted-provider live score polling.

Only a server-configured provider is contacted. Responses are accepted only
for the exact live match ID and a declared provider source; unverified payloads
never reach the public scorecard.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

import httpx

from .database import connect_sqlite
from .provider_config import load_provider_config

DB_PATH = os.getenv("CRICFY_DB_PATH", "data/cricfy_bot.sqlite3")
DEFAULT_INTERVAL_SECONDS = 60


def _text(value: Any, maximum: int, *, required: bool = False) -> str:
    if value is None:
        result = ""
    elif isinstance(value, (str, int, float)) and not isinstance(value, bool):
        result = str(value).strip()
    else:
        raise ValueError("invalid_text_field")
    if len(result) > maximum or (required and not result):
        raise ValueError("invalid_text_field")
    return result


def normalize_live_score_payload(payload: Any, expected_match_id: str) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("invalid_provider_response")
    if payload.get("match_id") != expected_match_id:
        raise ValueError("provider_match_id_mismatch")
    if str(payload.get("status", "")).strip().lower() not in {"live", "in_progress", "ongoing"}:
        raise ValueError("provider_match_not_live")
    source = _text(payload.get("source"), 160, required=True)
    if len(source) < 2:
        raise ValueError("provider_source_missing")

    raw_teams = payload.get("teams", [])
    if not isinstance(raw_teams, list) or len(raw_teams) > 2:
        raise ValueError("invalid_teams")
    teams = []
    for team in raw_teams:
        if not isinstance(team, dict):
            raise ValueError("invalid_team")
        item = {
            "team_name": _text(team.get("team_name"), 100, required=True),
            "score": _text(team.get("score"), 40),
            "overs": _text(team.get("overs"), 20),
            "wickets": team.get("wickets"),
        }
        if item["wickets"] is not None and (
            not isinstance(item["wickets"], int) or isinstance(item["wickets"], bool)
            or item["wickets"] < 0 or item["wickets"] > 10
        ):
            raise ValueError("invalid_wickets")
        teams.append(item)

    raw_stats = payload.get("statistics", [])
    if not isinstance(raw_stats, list) or len(raw_stats) > 12:
        raise ValueError("invalid_statistics")
    statistics = []
    for stat in raw_stats:
        if not isinstance(stat, dict):
            raise ValueError("invalid_statistic")
        statistics.append({
            "label": _text(stat.get("label"), 60, required=True),
            "value": _text(stat.get("value"), 100, required=True),
        })

    return {
        "source": source,
        "venue": _text(payload.get("venue"), 160),
        "summary": _text(payload.get("summary"), 300),
        "teams": teams,
        "statistics": statistics,
    }


def store_live_scorecard(match_id: str, data: dict, db_path: str | None = None) -> bool:
    path = db_path or os.getenv("CRICFY_DB_PATH", DB_PATH)
    with connect_sqlite(path, timeout=20) as db:
        match = db.execute(
            "SELECT status FROM matches WHERE id=?", (match_id,)
        ).fetchone()
        if match is None or match["status"] != "live":
            return False
        values = (
            data["venue"],
            data["summary"],
            json.dumps(data["teams"], ensure_ascii=False, separators=(",", ":")),
            json.dumps(data["statistics"], ensure_ascii=False, separators=(",", ":")),
        )
        existing = db.execute(
            "SELECT venue,summary,teams_json,statistics_json,provider_source FROM match_details WHERE match_id=?",
            (match_id,),
        ).fetchone()
        if existing is not None and tuple(existing) == (*values, data["source"]):
            return False
        from datetime import datetime, timezone
        updated = datetime.now(timezone.utc).isoformat()
        db.execute(
            """INSERT INTO match_details(match_id,venue,summary,teams_json,statistics_json,updated_at,provider_source)
               VALUES(?,?,?,?,?,?,?)
               ON CONFLICT(match_id) DO UPDATE SET venue=excluded.venue,
                 summary=excluded.summary,teams_json=excluded.teams_json,
                 statistics_json=excluded.statistics_json,updated_at=excluded.updated_at,
                 provider_source=excluded.provider_source""",
            (match_id, *values, updated, data["source"]),
        )
        db.execute("UPDATE matches SET updated_at=? WHERE id=?", (updated, match_id))
        return True


def _record_sync_status(
    db_path: str,
    *,
    health: str,
    checked: int = 0,
    accepted: int = 0,
    updated: int = 0,
    rejected: int = 0,
    failures: list[str] | None = None,
) -> dict:
    """Persist bounded, credential-free provider health and failure history."""
    now = datetime.now(timezone.utc).isoformat()
    with connect_sqlite(db_path, timeout=20) as db:
        row = db.execute(
            "SELECT value FROM settings WHERE key='live_score_provider_sync_status'"
        ).fetchone()
        try:
            previous = json.loads(row["value"]) if row else {}
        except (TypeError, ValueError):
            previous = {}
        history = list(previous.get("recent_failures", []))
        for reason in (failures or []):
            history.append({"at": now, "reason": str(reason)[:100]})
        status = {
            "health": health,
            "last_attempt_at": now,
            "last_success_at": previous.get("last_success_at"),
            "matches_checked": max(0, int(checked)),
            "accepted": max(0, int(accepted)),
            "updated": max(0, int(updated)),
            "rejected": max(0, int(rejected)),
            "recent_failures": history[-10:],
        }
        if accepted > 0 and rejected == 0:
            status["last_success_at"] = now
        db.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            ("live_score_provider_sync_status", json.dumps(status, separators=(",", ":"))),
        )
    return status


async def sync_live_scores() -> dict:
    """Poll at most 20 current live matches from the configured trusted provider."""
    path = os.getenv("CRICFY_DB_PATH", DB_PATH)
    try:
        saved = load_provider_config(str(path))
    except RuntimeError:
        _record_sync_status(str(path), health="error", failures=["provider_secret_decryption_failed"])
        return {"configured": True, "matches_checked": 0, "updated": 0, "rejected": 0,
                "error": "provider_secret_decryption_failed"}
    if saved["url"]:
        if not saved["enabled"]:
            _record_sync_status(str(path), health="disabled")
            return {"configured": True, "enabled": False, "matches_checked": 0, "updated": 0, "rejected": 0}
        url = saved["url"]
        token = saved["token"]
    else:
        url = os.getenv("CRICFY_LIVE_SCORE_PROVIDER_URL", "").strip()
        token = os.getenv("CRICFY_LIVE_SCORE_PROVIDER_TOKEN", "").strip()
    if not url:
        _record_sync_status(str(path), health="not_configured")
        return {"configured": False, "matches_checked": 0, "updated": 0, "rejected": 0}
    if not url.lower().startswith("https://"):
        _record_sync_status(str(path), health="error", failures=["provider_url_must_use_https"])
        return {"configured": True, "matches_checked": 0, "updated": 0, "rejected": 0,
                "error": "provider_url_must_use_https"}

    with connect_sqlite(path, timeout=20) as db:
        matches = db.execute(
            "SELECT id,title,sport FROM matches WHERE status='live' ORDER BY updated_at DESC LIMIT 20"
        ).fetchall()
    if not matches:
        _record_sync_status(str(path), health="idle")
        return {"configured": True, "matches_checked": 0, "updated": 0, "rejected": 0}

    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    updated = rejected = accepted = 0
    failures: list[str] = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(8.0), follow_redirects=False, trust_env=False) as client:
        for match in matches:
            try:
                response = await client.get(
                    url,
                    params={"match_id": match["id"], "title": match["title"], "sport": match["sport"]},
                    headers=headers,
                )
                response.raise_for_status()
                if len(response.content) > 256_000:
                    raise ValueError("provider_response_too_large")
                data = normalize_live_score_payload(response.json(), match["id"])
                accepted += 1
                if store_live_scorecard(match["id"], data, path):
                    updated += 1
            except (httpx.HTTPError, ValueError, TypeError) as exc:
                rejected += 1
                if isinstance(exc, httpx.HTTPStatusError):
                    failures.append(f"provider_http_{exc.response.status_code}")
                elif isinstance(exc, httpx.TimeoutException):
                    failures.append("provider_timeout")
                elif isinstance(exc, httpx.HTTPError):
                    failures.append("provider_network_error")
                else:
                    failures.append(str(exc)[:100] or "provider_invalid_response")
    health = "healthy" if accepted > 0 and rejected == 0 else (
        "degraded" if accepted > 0 else "error"
    )
    _record_sync_status(
        str(path), health=health, checked=len(matches), accepted=accepted,
        updated=updated, rejected=rejected, failures=failures,
    )
    return {
        "configured": True,
        "matches_checked": len(matches),
        "accepted": accepted,
        "updated": updated,
        "rejected": rejected,
        "health": health,
    }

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

DB_PATH = os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3")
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


def _normalized_team_name(value: Any) -> str:
    return " ".join(str(value or "").casefold().split())


def _score_runs(value: Any) -> int | None:
    import re
    match = re.match(r"^\s*(\d+)(?:\s*/\s*\d+)?", str(value or ""))
    return int(match.group(1)) if match else None


def _overs_balls(value: Any) -> int | None:
    import re
    match = re.match(r"^\s*(\d+)\.(\d+)\s*$", str(value or ""))
    if not match or int(match.group(2)) > 5:
        return None
    return int(match.group(1)) * 6 + int(match.group(2))


def compare_scorecard_consistency(previous: dict, incoming: dict) -> list[str]:
    """Return conservative anomaly flags; never infer or alter a score."""
    old_teams = previous.get("teams") if isinstance(previous, dict) else []
    new_teams = incoming.get("teams") if isinstance(incoming, dict) else []
    if not isinstance(old_teams, list) or not isinstance(new_teams, list):
        return []
    if not old_teams or not new_teams:
        return []
    old_names = {_normalized_team_name(team.get("team_name")) for team in old_teams}
    new_names = {_normalized_team_name(team.get("team_name")) for team in new_teams}
    flags: list[str] = []
    if old_names != new_names:
        flags.append("team_identity_changed")
        return flags
    old_by_name = {_normalized_team_name(team.get("team_name")): team for team in old_teams}
    for team in new_teams:
        name = _normalized_team_name(team.get("team_name"))
        old = old_by_name.get(name, {})
        old_runs, new_runs = _score_runs(old.get("score")), _score_runs(team.get("score"))
        if old_runs is not None and new_runs is not None and new_runs < old_runs:
            flags.append("score_regressed")
        old_overs, new_overs = _overs_balls(old.get("overs")), _overs_balls(team.get("overs"))
        if old_overs is not None and new_overs is not None and new_overs < old_overs:
            flags.append("overs_regressed")
        old_wickets, new_wickets = old.get("wickets"), team.get("wickets")
        if isinstance(old_wickets, int) and isinstance(new_wickets, int) and new_wickets < old_wickets:
            flags.append("wickets_regressed")
    return sorted(set(flags))


def _record_scorecard_quality_event(
    db_path: str, *, match_id: str, match_title: str, source: str, flags: list[str]
) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    with connect_sqlite(db_path, timeout=20) as db:
        row = db.execute(
            "SELECT value FROM settings WHERE key='live_score_provider_quality_status'"
        ).fetchone()
        try:
            previous = json.loads(row["value"]) if row else {}
        except (TypeError, ValueError):
            previous = {}
        events = list(previous.get("recent_mismatches", []))
        events.append({
            "at": now, "match_id": match_id[:120], "match_title": match_title[:160],
            "provider_source": source[:160], "flags": sorted(set(flags))[:8],
        })
        status = {
            "last_checked_at": now,
            "mismatch_count": int(previous.get("mismatch_count", 0)) + 1,
            "recent_mismatches": events[-20:],
        }
        db.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            ("live_score_provider_quality_status", json.dumps(status, ensure_ascii=False, separators=(",", ":"))),
        )
    return status


def store_live_scorecard(match_id: str, data: dict, db_path: str | None = None) -> bool:
    path = db_path or os.getenv("CRICKET_GURU_DB_PATH", DB_PATH)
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


async def _sync_live_scores() -> dict:
    """Poll at most 20 current live matches from the configured trusted provider."""
    path = os.getenv("CRICKET_GURU_DB_PATH", DB_PATH)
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
        url = os.getenv("CRICKET_GURU_LIVE_SCORE_PROVIDER_URL", "").strip()
        token = os.getenv("CRICKET_GURU_LIVE_SCORE_PROVIDER_TOKEN", "").strip()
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

    updated = rejected = accepted = quality_warnings = score_alerts = 0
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
                with connect_sqlite(path, timeout=20) as db:
                    previous_row = db.execute(
                        "SELECT teams_json FROM match_details WHERE match_id=?", (match["id"],)
                    ).fetchone()
                if previous_row is not None:
                    try:
                        previous_data = {"teams": json.loads(previous_row["teams_json"])}
                    except (TypeError, ValueError):
                        previous_data = {"teams": []}
                    flags = compare_scorecard_consistency(previous_data, data)
                    if flags:
                        quality_warnings += 1
                        _record_scorecard_quality_event(
                            path, match_id=match["id"], match_title=match["title"],
                            source=data["source"], flags=flags,
                        )
                        continue
                if store_live_scorecard(match["id"], data, path):
                    updated += 1
                    score_changed = previous_row is None
                    if previous_row is not None:
                        try:
                            score_changed = json.loads(previous_row["teams_json"]) != data["teams"]
                        except (TypeError, ValueError):
                            score_changed = True
                    if score_changed:
                        try:
                            from .notifications import publish_score_update
                            alert = publish_score_update(match["id"], match["title"], data["teams"])
                            if alert.get("published"):
                                score_alerts += 1
                        except Exception:
                            # Notification delivery must never interrupt trusted score ingestion.
                            failures.append("score_notification_publish_failed")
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
    health = "healthy" if accepted > 0 and rejected == 0 and quality_warnings == 0 else (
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
        "quality_warnings": quality_warnings,
        "score_alerts": score_alerts,
        "health": health,
    }


async def sync_live_scores(*, include_status: bool = True) -> dict:
    """Run the existing live-score poll, optionally including trusted status polling.

    When the dedicated Match Controller owns status polling, the API worker
    calls this with include_status=False to avoid a second provider poll.
    """
    if include_status:
        from .match_status import sync_match_statuses
        status_result = await sync_match_statuses()
    else:
        status_result = {"enabled": False, "delegated_to_match_controller": True}
    score_result = await _sync_live_scores()
    score_result["status_sync"] = status_result
    return score_result

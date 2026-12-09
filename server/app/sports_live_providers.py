"""Optional, quota-aware live sports data adapters.

API keys are read only from server-side environment variables. Responses are
reduced to a small allow-listed schema before they reach the AI model.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import HTTPException

_FOOTBALL_CACHE: dict[str, Any] = {"expires_at": 0.0, "payload": None}
_FOOTBALL_CACHE_TTL_SECONDS = 60


def _safe_text(value: Any, limit: int = 120) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text[:limit] if text else None


def _sanitize_football_fixture(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    fixture = item.get("fixture") if isinstance(item.get("fixture"), dict) else {}
    teams = item.get("teams") if isinstance(item.get("teams"), dict) else {}
    goals = item.get("goals") if isinstance(item.get("goals"), dict) else {}
    league = item.get("league") if isinstance(item.get("league"), dict) else {}
    status = fixture.get("status") if isinstance(fixture.get("status"), dict) else {}
    home = teams.get("home") if isinstance(teams.get("home"), dict) else {}
    away = teams.get("away") if isinstance(teams.get("away"), dict) else {}
    fixture_id = fixture.get("id")
    if not isinstance(fixture_id, (str, int)):
        return None
    return {
        "fixture_id": str(fixture_id)[:40],
        "kickoff_utc": _safe_text(fixture.get("date"), 40),
        "timestamp": fixture.get("timestamp") if isinstance(fixture.get("timestamp"), int) else None,
        "status": _safe_text(status.get("long"), 40),
        "status_short": _safe_text(status.get("short"), 12),
        "elapsed_minutes": status.get("elapsed") if isinstance(status.get("elapsed"), int) else None,
        "league": _safe_text(league.get("name"), 100),
        "country": _safe_text(league.get("country"), 80),
        "home_team": _safe_text(home.get("name"), 100),
        "away_team": _safe_text(away.get("name"), 100),
        "home_goals": goals.get("home") if isinstance(goals.get("home"), int) else None,
        "away_goals": goals.get("away") if isinstance(goals.get("away"), int) else None,
    }


async def fetch_live_football_scores(*, api_key: str | None = None) -> dict[str, Any]:
    """Fetch currently live football fixtures; cache successful results for 60s."""
    key = (api_key or os.getenv("CRICKET_GURU_API_FOOTBALL_KEY", "")).strip()
    if not key:
        raise HTTPException(status_code=503, detail="Live football data provider is not configured")
    now = time.monotonic()
    cached = _FOOTBALL_CACHE.get("payload")
    if cached is not None and now < float(_FOOTBALL_CACHE.get("expires_at", 0)):
        return cached
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=4.0)) as client:
            response = await client.get(
                "https://v3.football.api-sports.io/fixtures",
                params={"live": "all"},
                headers={"x-apisports-key": key},
            )
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=503, detail="Live football provider timed out") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="Live football provider is unreachable") from exc

    if response.status_code == 429:
        raise HTTPException(status_code=503, detail="Live football provider quota or rate limit reached")
    if response.status_code >= 500:
        raise HTTPException(status_code=503, detail="Live football provider is temporarily unavailable")
    if response.status_code in {401, 403}:
        raise HTTPException(status_code=503, detail="Live football provider credentials were rejected")
    if response.status_code != 200:
        raise HTTPException(status_code=502, detail="Live football provider returned an unexpected response")
    try:
        body = response.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="Live football provider returned invalid data") from exc
    if not isinstance(body, dict) or body.get("errors"):
        raise HTTPException(status_code=502, detail="Live football provider reported a data error")
    raw_items = body.get("response")
    if not isinstance(raw_items, list):
        raise HTTPException(status_code=502, detail="Live football provider response schema was invalid")
    matches = [row for row in (_sanitize_football_fixture(item) for item in raw_items) if row]
    payload = {
        "sport": "Football",
        "provider": "API-Football",
        "source_url": "https://www.api-football.com/documentation-v3",
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "match_count": len(matches),
        "matches": matches[:100],
        "freshness": "retrieved_now; provider fixture update time is not exposed by this adapter",
    }
    _FOOTBALL_CACHE["payload"] = payload
    _FOOTBALL_CACHE["expires_at"] = time.monotonic() + _FOOTBALL_CACHE_TTL_SECONDS
    return payload

"""SportAPI.ai football data adapter.

The API key is read only from the server environment. Provider payloads are
reduced to an allow-listed schema before they leave this module.
"""
from __future__ import annotations

import os
import re
import time
from datetime import date, datetime, timezone
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

router = APIRouter()
BASE_URL = "https://sportapi.ai/api"
_CACHE: dict[str, Any] = {"expires_at": 0.0, "payload": None}
_CACHE_TTL_SECONDS = 300
_LOGO_CACHE: dict[int, tuple[float, bytes, str]] = {}
_LOGO_CACHE_TTL_SECONDS = 86400


def _safe_text(value: Any, limit: int = 120) -> str | None:
    if value is None:
        return None
    value = " ".join(str(value).split())
    return value[:limit] if value else None


def normalize_fixture(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    fixture_id = item.get("id")
    if not isinstance(fixture_id, (int, str)):
        return None
    return {
        "fixture_id": str(fixture_id)[:40],
        "kickoff_utc": _safe_text(item.get("kickoff_utc"), 40),
        "status": _safe_text(item.get("status"), 24),
        "minute": _safe_text(item.get("minute"), 12),
        "league_id": item.get("league_id") if isinstance(item.get("league_id"), int) else None,
        "league": _safe_text(item.get("league_name"), 100),
        "country": _safe_text(item.get("league_zone"), 80),
        "home_team_id": item.get("home_id") if isinstance(item.get("home_id"), int) else None,
        "home_team": _safe_text(item.get("home_team"), 100),
        "home_logo": _safe_text(item.get("home_logo"), 100),
        "home_goals": item.get("home_score") if isinstance(item.get("home_score"), int) else None,
        "away_team_id": item.get("away_id") if isinstance(item.get("away_id"), int) else None,
        "away_team": _safe_text(item.get("away_team"), 100),
        "away_logo": _safe_text(item.get("away_logo"), 100),
        "away_goals": item.get("away_score") if isinstance(item.get("away_score"), int) else None,
        "penalty_home": item.get("penalty_home") if isinstance(item.get("penalty_home"), int) else None,
        "penalty_away": item.get("penalty_away") if isinstance(item.get("penalty_away"), int) else None,
    }


async def fetch_football_fixtures(*, fixture_date: str | None = None,
                                 api_key: str | None = None) -> dict[str, Any]:
    key = (api_key or os.getenv("CRICKET_GURU_SPORTAPI_KEY", "")).strip()
    if not key:
        raise HTTPException(status_code=503, detail="Football data provider is not configured")
    requested_date = fixture_date or datetime.now(timezone.utc).date().isoformat()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", requested_date):
        raise HTTPException(status_code=422, detail="Date must use YYYY-MM-DD")
    try:
        date.fromisoformat(requested_date)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Date is invalid") from exc

    now = time.monotonic()
    cache_key = requested_date
    cached = _CACHE.get("payload")
    if cached is not None and _CACHE.get("date") == cache_key and now < float(_CACHE.get("expires_at", 0)):
        return cached
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=4.0),
                                     follow_redirects=False, trust_env=False) as client:
            response = await client.get(
                f"{BASE_URL}/fixtures/date/{requested_date}",
                headers={"X-Api-Key": key, "Accept": "application/json"},
            )
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=503, detail="Football provider timed out") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="Football provider is unreachable") from exc

    if response.status_code == 429:
        raise HTTPException(status_code=503, detail="Football provider quota limit reached")
    if response.status_code in {401, 403}:
        raise HTTPException(status_code=503, detail="Football provider credentials were rejected")
    if response.status_code >= 500:
        raise HTTPException(status_code=503, detail="Football provider is temporarily unavailable")
    if response.status_code != 200:
        raise HTTPException(status_code=502, detail="Football provider returned an unexpected response")
    try:
        body = response.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="Football provider returned invalid JSON") from exc
    if not isinstance(body, dict) or body.get("success") is not True or not isinstance(body.get("data"), list):
        raise HTTPException(status_code=502, detail="Football provider response schema was invalid")

    matches = [match for match in (normalize_fixture(row) for row in body["data"]) if match]
    payload = {
        "sport": "Football",
        "provider": "SportAPI.ai",
        "date": requested_date,
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "match_count": len(matches),
        "matches": matches[:200],
    }
    _CACHE.update({"date": cache_key, "payload": payload,
                   "expires_at": time.monotonic() + _CACHE_TTL_SECONDS})
    return payload


async def fetch_football_team_logo(team_id: int, api_key: str | None = None) -> Response:
    if team_id < 1 or team_id > 2_147_483_647:
        raise HTTPException(status_code=422, detail="Invalid football team ID")
    cached = _LOGO_CACHE.get(team_id)
    now = time.monotonic()
    if cached is not None and now < cached[0]:
        return Response(content=cached[1], media_type=cached[2],
                        headers={"Cache-Control": "public, max-age=86400"})
    key = (api_key or os.getenv("CRICKET_GURU_SPORTAPI_KEY", "")).strip()
    if not key:
        raise HTTPException(status_code=503, detail="Football data provider is not configured")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=4.0),
                                     follow_redirects=False, trust_env=False) as client:
            response = await client.get(
                f"{BASE_URL}/teams/{team_id}/logo",
                headers={"X-Api-Key": key, "Accept": "image/png,image/svg+xml,image/jpeg"},
            )
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=503, detail="Football logo provider timed out") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="Football logo provider is unreachable") from exc
    if response.status_code in {401, 403}:
        raise HTTPException(status_code=503, detail="Football provider credentials were rejected")
    if response.status_code == 429:
        raise HTTPException(status_code=503, detail="Football provider quota limit reached")
    if response.status_code != 200:
        raise HTTPException(status_code=502, detail="Football team logo is unavailable")
    media_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if media_type not in {"image/png", "image/jpeg", "image/svg+xml", "image/webp"}:
        raise HTTPException(status_code=502, detail="Football provider returned an invalid logo")
    if not response.content or len(response.content) > 2 * 1024 * 1024:
        raise HTTPException(status_code=502, detail="Football team logo size is invalid")
    _LOGO_CACHE[team_id] = (time.monotonic() + _LOGO_CACHE_TTL_SECONDS,
                            response.content, media_type)
    if len(_LOGO_CACHE) > 500:
        for old_id in list(_LOGO_CACHE)[:200]:
            _LOGO_CACHE.pop(old_id, None)
    return Response(content=response.content, media_type=media_type,
                    headers={"Cache-Control": "public, max-age=86400"})


@router.get("/v1/football/teams/{team_id}/logo")
async def get_football_team_logo(team_id: int):
    return await fetch_football_team_logo(team_id)


@router.get("/v1/football/fixtures/{fixture_date}")
async def get_football_fixtures(fixture_date: str):
    return await fetch_football_fixtures(fixture_date=fixture_date)


@router.get("/v1/football/live")
async def get_live_football_fixtures():
    payload = await fetch_football_fixtures()
    live_statuses = {"LIVE", "HT", "1H", "2H", "ET", "PENS"}
    live = [row for row in payload["matches"]
            if str(row.get("status") or "").upper() in live_statuses]
    return {**payload, "matches": live, "match_count": len(live)}

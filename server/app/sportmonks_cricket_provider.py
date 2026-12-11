"""Server-side Sportmonks Cricket API adapter.

Credentials stay server-side. Public routes return bounded cricket data only.
"""
from __future__ import annotations

import os
import re
import time
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Query

router = APIRouter()
BASE_URL = "https://cricket.sportmonks.com/api/v2.0"
_CACHE: dict[str, Any] = {"expires_at": 0.0, "payload": None}
_CACHE_TTL_SECONDS = 3600
_ALLOWED_INCLUDES = {"countries"}
_MATCH_INCLUDES = {"localteam", "visitorteam", "league", "venue", "runs", "scoreboards"}
_MATCH_FIELDS = {
    "id", "league_id", "season_id", "stage_id", "round", "localteam_id",
    "visitorteam_id", "starting_at", "type", "live", "status", "last_period",
    "note", "venue_id", "toss_won_team_id", "winner_team_id", "draw_noresult",
    "total_overs_played", "elected", "super_over", "follow_on",
    "localteam_dl_data", "visitorteam_dl_data", "rpc_overs", "rpc_target",
    "updated_at", "runs", "scoreboards", "localteam", "visitorteam", "league", "venue",
}


def _clean_text(value: Any, limit: int = 120) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text[:limit] if text else None


def _normalize_continent(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict) or item.get("id") is None:
        return None
    result: dict[str, Any] = {"id": str(item["id"])[:40], "name": _clean_text(item.get("name"))}
    if isinstance(item.get("countries"), list):
        result["countries"] = [
            {"id": str(c["id"])[:40], "name": _clean_text(c.get("name")),
             "image_path": _clean_text(c.get("image_path"), 500), "iso2": _clean_text(c.get("iso2"), 2)}
            for c in item["countries"] if isinstance(c, dict) and c.get("id") is not None
        ][:300]
    return result


def _safe_value(value: Any, depth: int = 0) -> Any:
    if depth > 4:
        return None
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _clean_text(value, 500)
    if isinstance(value, list):
        return [_safe_value(item, depth + 1) for item in value[:100]]
    if isinstance(value, dict):
        return {str(key)[:60]: _safe_value(item, depth + 1)
                for key, item in list(value.items())[:80]
                if str(key).lower() not in {"api_token", "token", "authorization", "password", "secret"}}
    return None


def _normalize_match(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict) or item.get("id") is None:
        return None
    return {key: _safe_value(value) for key, value in item.items() if key in _MATCH_FIELDS}


async def _request_collection(path: str, params: dict[str, str], cache_ttl: int) -> dict[str, Any]:
    token = os.getenv("CRICKET_GURU_SPORTMONKS_API_TOKEN", "").strip()
    if not token:
        raise HTTPException(status_code=503, detail="Cricket data provider is not configured")
    cache_key = path + "|" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))
    now = time.monotonic()
    cached = _CACHE.get(cache_key)
    if cached and now < cached[0]:
        return cached[1]
    request_params = {"api_token": token, **params}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=4.0),
                                     follow_redirects=False, trust_env=False) as client:
            response = await client.get(f"{BASE_URL}/{path}", params=request_params,
                                        headers={"Accept": "application/json"})
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=503, detail="Cricket provider timed out") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="Cricket provider is unreachable") from exc
    if response.status_code in {401, 403}:
        raise HTTPException(status_code=503, detail="Cricket provider credentials were rejected")
    if response.status_code == 429:
        raise HTTPException(status_code=503, detail="Cricket provider quota limit reached")
    if response.status_code >= 500:
        raise HTTPException(status_code=503, detail="Cricket provider is temporarily unavailable")
    if response.status_code != 200:
        raise HTTPException(status_code=502, detail="Cricket provider returned an unexpected response")
    try:
        body = response.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="Cricket provider returned invalid JSON") from exc
    if not isinstance(body, dict) or not isinstance(body.get("data"), (list, dict)):
        raise HTTPException(status_code=502, detail="Cricket provider response schema was invalid")
    source_rows = body["data"] if isinstance(body["data"], list) else [body["data"]]
    matches = [row for row in (_normalize_match(item) for item in source_rows) if row]
    payload = {"sport": "Cricket", "provider": "Sportmonks", "count": len(matches),
               "matches": matches[:100], "pagination": _safe_value(body.get("meta"))}
    _CACHE[cache_key] = (time.monotonic() + cache_ttl, payload)
    if len(_CACHE) > 80:
        for key in list(_CACHE)[:40]:
            if key not in {"payload", "expires_at", "key"}:
                _CACHE.pop(key, None)
    return payload


async def fetch_continents(include: str = "", api_token: str | None = None) -> dict[str, Any]:
    token = (api_token or os.getenv("CRICKET_GURU_SPORTMONKS_API_TOKEN", "")).strip()
    if not token:
        raise HTTPException(status_code=503, detail="Cricket data provider is not configured")
    requested = sorted({part.strip() for part in include.split(",") if part.strip()})
    if any(part not in _ALLOWED_INCLUDES for part in requested):
        raise HTTPException(status_code=422, detail="Unsupported include; allowed value: countries")
    cache_key = ",".join(requested)
    now = time.monotonic()
    if _CACHE.get("payload") is not None and _CACHE.get("key") == cache_key and now < float(_CACHE.get("expires_at", 0)):
        return _CACHE["payload"]
    params = {"api_token": token}
    if requested:
        params["include"] = ",".join(requested)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=4.0),
                                     follow_redirects=False, trust_env=False) as client:
            response = await client.get(f"{BASE_URL}/continents", params=params,
                                        headers={"Accept": "application/json"})
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=503, detail="Cricket provider timed out") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="Cricket provider is unreachable") from exc
    if response.status_code in {401, 403}:
        raise HTTPException(status_code=503, detail="Cricket provider credentials were rejected")
    if response.status_code == 429:
        raise HTTPException(status_code=503, detail="Cricket provider quota limit reached")
    if response.status_code >= 500:
        raise HTTPException(status_code=503, detail="Cricket provider is temporarily unavailable")
    if response.status_code != 200:
        raise HTTPException(status_code=502, detail="Cricket provider returned an unexpected response")
    try:
        body = response.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="Cricket provider returned invalid JSON") from exc
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        raise HTTPException(status_code=502, detail="Cricket provider response schema was invalid")
    continents = [row for row in (_normalize_continent(item) for item in body["data"]) if row]
    payload = {"sport": "Cricket", "provider": "Sportmonks", "catalogue": "continents",
               "include": requested, "count": len(continents), "data": continents[:200]}
    _CACHE.update({"key": cache_key, "payload": payload,
                   "expires_at": time.monotonic() + _CACHE_TTL_SECONDS})
    return payload


def _validate_includes(include: str) -> str:
    requested = [part.strip().lower() for part in include.split(",") if part.strip()]
    if len(requested) > 6 or any(part not in _MATCH_INCLUDES for part in requested):
        raise HTTPException(status_code=422, detail="Unsupported match include")
    return ",".join(dict.fromkeys(requested))


@router.get("/v1/cricket/continents")
async def get_cricket_continents(include: str = Query(default="", max_length=80)):
    return await fetch_continents(include=include)


@router.get("/v1/cricket/fixtures/{fixture_date}")
async def get_cricket_fixtures(fixture_date: str, include: str = Query(default="localteam,visitorteam,league", max_length=120)):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fixture_date):
        raise HTTPException(status_code=422, detail="fixture_date must be YYYY-MM-DD")
    from datetime import date
    try:
        date.fromisoformat(fixture_date)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid fixture_date") from exc
    params = {"filter[starts_between]": f"{fixture_date},{fixture_date}",
              "include": _validate_includes(include), "page": "1"}
    return await _request_collection("fixtures", params, 1800)


@router.get("/v1/cricket/today")
async def get_cricket_today(include: str = Query(default="localteam,visitorteam,league,runs", max_length=120)):
    params = {"include": _validate_includes(include)}
    return await _request_collection("livescores", params, 30)


@router.get("/v1/cricket/live")
async def get_cricket_live(include: str = Query(default="localteam,visitorteam,league,runs", max_length=120)):
    params = {"include": _validate_includes(include)}
    return await _request_collection("livescores/now", params, 300)


@router.get("/v1/cricket/fixtures/{fixture_id}/details")
async def get_cricket_fixture_details(fixture_id: str, include: str = Query(default="localteam,visitorteam,league,venue,runs,scoreboards", max_length=120)):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", fixture_id):
        raise HTTPException(status_code=422, detail="Invalid fixture_id")
    payload = await _request_collection(f"fixtures/{fixture_id}",
                                        {"include": _validate_includes(include)}, 30)
    return {"sport": payload["sport"], "provider": payload["provider"],
            "match": payload["matches"][0] if payload["matches"] else None}

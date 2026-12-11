"""Server-side Sportmonks Cricket API adapter.

The Sportmonks token is read only from the server environment and is never
returned to clients. This adapter intentionally exposes only the continents
catalogue endpoint for the initial integration.
"""
from __future__ import annotations

import os
import time
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Query

router = APIRouter()
BASE_URL = "https://cricket.sportmonks.com/api/v2.0"
_CACHE: dict[str, Any] = {"expires_at": 0.0, "payload": None}
_CACHE_TTL_SECONDS = 3600
_ALLOWED_INCLUDES = {"countries"}


def _clean_text(value: Any, limit: int = 120) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text[:limit] if text else None


def _normalize_continent(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict) or item.get("id") is None:
        return None
    result: dict[str, Any] = {
        "id": str(item["id"])[:40],
        "name": _clean_text(item.get("name")),
    }
    if isinstance(item.get("countries"), list):
        result["countries"] = [
            {
                "id": str(country.get("id"))[:40],
                "name": _clean_text(country.get("name")),
                "image_path": _clean_text(country.get("image_path"), 500),
                "iso2": _clean_text(country.get("iso2"), 2),
            }
            for country in item["countries"]
            if isinstance(country, dict) and country.get("id") is not None
        ][:300]
    return result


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
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(12.0, connect=4.0),
            follow_redirects=False,
            trust_env=False,
        ) as client:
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
    payload = {
        "sport": "Cricket",
        "provider": "Sportmonks",
        "catalogue": "continents",
        "include": requested,
        "count": len(continents),
        "data": continents[:200],
    }
    _CACHE.update({"key": cache_key, "payload": payload,
                   "expires_at": time.monotonic() + _CACHE_TTL_SECONDS})
    return payload


@router.get("/v1/cricket/continents")
async def get_cricket_continents(
    include: str = Query(default="", max_length=80, description="Optional: countries"),
):
    return await fetch_continents(include=include)

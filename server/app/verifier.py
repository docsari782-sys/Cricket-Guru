"""Strict adapter for a configured, trusted match-results provider.

The provider URL is configured by the server operator, never supplied by an API
request. A response is accepted only when it explicitly confirms the exact
match ID and a finished status.
"""
from __future__ import annotations

import os
from typing import Any

import httpx


async def verify_with_provider(
    match_id: str,
    title: str,
    sport: str,
    finished_at: str | None,
) -> dict[str, Any]:
    url = os.getenv("CRICKET_GURU_VERIFIER_URL", "").strip()
    if not url:
        return {"verified": False, "reason": "verifier_not_configured"}

    headers = {"Accept": "application/json"}
    token = os.getenv("CRICKET_GURU_VERIFIER_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(8.0)) as client:
            response = await client.get(
                url,
                params={"match_id": match_id, "title": title, "sport": sport},
                headers=headers,
            )
            response.raise_for_status()
            data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        return {"verified": False, "reason": f"provider_error:{type(exc).__name__}"}

    if not isinstance(data, dict):
        return {"verified": False, "reason": "invalid_provider_response"}

    source = data.get("source")
    accepted = (
        data.get("match_id") == match_id
        and str(data.get("status", "")).lower() == "finished"
        and data.get("verified") is True
        and isinstance(source, str)
        and 2 <= len(source.strip()) <= 160
    )
    if not accepted:
        return {"verified": False, "reason": "provider_did_not_confirm_exact_match"}

    return {"verified": True, "source": source.strip(), "reason": "confirmed"}

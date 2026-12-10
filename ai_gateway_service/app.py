"""Region-isolated Gemini OpenAI-compatible relay for Cricket Guru AI."""
from __future__ import annotations

import asyncio
from collections import deque
from contextlib import asynccontextmanager
import os
import hmac
import json
import logging
import re
import time
import httpx
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import Response

app = FastAPI(title="Cricket Guru AI Relay", docs_url=None, redoc_url=None)
UPSTREAM = "https://generativelanguage.googleapis.com"
RELAY_TOKEN = os.getenv("CRICKET_GURU_AI_RELAY_TOKEN", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
logger = logging.getLogger("cricket_guru.ai_relay")


def _log_upstream_error(upstream: httpx.Response, endpoint: str, attempt: int) -> None:
    """Log provider diagnostics without recording prompts, headers, or credentials."""
    try:
        payload = upstream.json()
    except (ValueError, json.JSONDecodeError):
        payload = {}

    error = payload.get("error", {}) if isinstance(payload, dict) else {}
    if not isinstance(error, dict):
        error = {}

    message = str(error.get("message", ""))[:600]
    message = re.sub(r"AIza[0-9A-Za-z_-]{20,}", "[REDACTED]", message)
    message = re.sub(r"(?i)(key=)[^&\\s]+", r"\\1[REDACTED]", message)
    message = re.sub(r"(?i)Bearer\\s+\\S+", "Bearer [REDACTED]", message)

    safe_details = []
    details = error.get("details", [])
    if isinstance(details, list):
        for item in details[:8]:
            if not isinstance(item, dict):
                continue
            safe_item = {}
            for key in ("@type", "reason", "domain"):
                value = item.get(key)
                if isinstance(value, (str, int, float)):
                    safe_item[key] = str(value)[:160]
            metadata = item.get("metadata")
            if isinstance(metadata, dict):
                safe_metadata = {}
                for key in ("service", "quota_metric", "quota_id", "quota_limit", "quota_location", "retry_delay"):
                    value = metadata.get(key)
                    if isinstance(value, (str, int, float)):
                        safe_metadata[key] = str(value)[:160]
                if safe_metadata:
                    safe_item["metadata"] = safe_metadata
            if safe_item:
                safe_details.append(safe_item)

    logger.warning(
        "Gemini upstream failure endpoint=%s http_status=%s attempt=%s provider_code=%s "
        "provider_status=%s provider_message=%s provider_details=%s retry_after=%s",
        endpoint,
        upstream.status_code,
        attempt,
        error.get("code"),
        str(error.get("status", ""))[:80],
        message,
        json.dumps(safe_details, ensure_ascii=True, separators=(",", ":")),
        upstream.headers.get("retry-after", ""),
    )


def _authorize(request: Request) -> None:
    supplied = request.headers.get("authorization", "")
    expected = f"Bearer {RELAY_TOKEN}" if RELAY_TOKEN else ""
    if not expected or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Relay authentication failed")
    if not GEMINI_API_KEY:
        raise HTTPException(status_code=503, detail="Gemini provider is not configured")
RETRYABLE_STATUSES = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 3

# One relay instance: serialize provider calls and keep below the Free-tier RPM peak.
PROVIDER_RPM_LIMIT = 8
PROVIDER_MIN_INTERVAL = 60.0 / PROVIDER_RPM_LIMIT
MAX_QUEUED_REQUESTS = 20
PROVIDER_QUEUE_TIMEOUT = 90.0
_provider_semaphore = asyncio.Semaphore(1)
_provider_queue_lock = asyncio.Lock()
_provider_waiting = 0
_provider_starts: deque[float] = deque()
_provider_last_start = 0.0


@asynccontextmanager
async def _provider_slot():
    """Bound the in-process queue and serialize all Gemini calls."""
    global _provider_waiting
    async with _provider_queue_lock:
        if _provider_waiting >= MAX_QUEUED_REQUESTS:
            raise HTTPException(
                status_code=429,
                detail="AI provider queue is busy; retry shortly",
                headers={"Retry-After": "8"},
            )
        _provider_waiting += 1

    acquired = False
    try:
        try:
            await asyncio.wait_for(
                _provider_semaphore.acquire(),
                timeout=PROVIDER_QUEUE_TIMEOUT,
            )
            acquired = True
        except asyncio.TimeoutError as exc:
            raise HTTPException(
                status_code=429,
                detail="AI provider queue wait timed out; retry shortly",
                headers={"Retry-After": "8"},
            ) from exc
        async with _provider_queue_lock:
            _provider_waiting -= 1
        yield
    finally:
        if not acquired:
            async with _provider_queue_lock:
                _provider_waiting -= 1
        else:
            _provider_semaphore.release()


async def _wait_for_provider_rate_slot() -> None:
    """Enforce a rolling RPM ceiling plus smooth spacing between calls."""
    global _provider_last_start
    now = time.monotonic()
    while _provider_starts and now - _provider_starts[0] >= 60.0:
        _provider_starts.popleft()
    delay = max(0.0, _provider_last_start + PROVIDER_MIN_INTERVAL - now)
    if len(_provider_starts) >= PROVIDER_RPM_LIMIT:
        delay = max(delay, _provider_starts[0] + 60.0 - now)
    if delay > 0:
        await asyncio.sleep(delay)
    now = time.monotonic()
    while _provider_starts and now - _provider_starts[0] >= 60.0:
        _provider_starts.popleft()
    _provider_starts.append(now)
    _provider_last_start = now

@app.get("/health")
async def health():
    return {"ok": True, "service": "cricket-guru-ai-relay"}

@app.post("/v1beta/openai/chat/completions")
async def gemini_chat(request: Request):
    _authorize(request)
    authorization = f"Bearer {GEMINI_API_KEY}"
    body = await request.body()
    if len(body) > 256_000:
        raise HTTPException(status_code=413, detail="Request too large")
    headers = {
        "Authorization": authorization,
        "Content-Type": "application/json",
    }
    timeout = httpx.Timeout(45.0, connect=10.0)
    async with _provider_slot():
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            upstream = None
            for attempt in range(MAX_ATTEMPTS):
                await _wait_for_provider_rate_slot()
                try:
                    upstream = await client.post(
                        UPSTREAM + "/v1beta/openai/chat/completions",
                        headers=headers,
                        content=body,
                    )
                except httpx.TimeoutException:
                    raise HTTPException(status_code=504, detail="Gemini upstream timed out")
                except httpx.HTTPError:
                    raise HTTPException(status_code=502, detail="Gemini upstream connection failed")

                if upstream.status_code not in RETRYABLE_STATUSES or attempt == MAX_ATTEMPTS - 1:
                    break

                retry_after = upstream.headers.get("retry-after", "")
                try:
                    delay = min(max(float(retry_after), 0.0), 30.0) if retry_after else 1.0 * (2 ** attempt)
                except ValueError:
                    delay = 1.0 * (2 ** attempt)
                await asyncio.sleep(delay)

    if upstream.status_code >= 400:
        _log_upstream_error(upstream, "openai/chat/completions", attempt + 1)

    response_headers = {}
    for name in ("content-type", "retry-after"):
        if name in upstream.headers:
            response_headers[name] = upstream.headers[name]
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=response_headers,
        media_type=upstream.headers.get("content-type"),
    )


@app.post("/v1beta/models/{model_name}:generateContent")
async def gemini_grounded_generate(model_name: str, request: Request):
    """Relay Gemini native generateContent requests used by Google Search grounding."""
    _authorize(request)
    if not model_name.replace("-", "").replace(".", "").isalnum():
        raise HTTPException(status_code=400, detail="Invalid Gemini model name")
    body = await request.body()
    if len(body) > 256_000:
        raise HTTPException(status_code=413, detail="Request too large")

    headers = {"Content-Type": "application/json"}
    timeout = httpx.Timeout(45.0, connect=10.0)
    async with _provider_slot():
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            upstream = None
            for attempt in range(MAX_ATTEMPTS):
                await _wait_for_provider_rate_slot()
                try:
                    upstream = await client.post(
                        f"{UPSTREAM}/v1beta/models/{model_name}:generateContent",
                        params={"key": GEMINI_API_KEY},
                        headers=headers,
                        content=body,
                    )
                except httpx.TimeoutException:
                    raise HTTPException(status_code=504, detail="Gemini grounded search timed out")
                except httpx.HTTPError:
                    raise HTTPException(status_code=502, detail="Gemini grounded search connection failed")

                if upstream.status_code not in RETRYABLE_STATUSES or attempt == MAX_ATTEMPTS - 1:
                    break

                retry_after = upstream.headers.get("retry-after", "")
                try:
                    delay = min(max(float(retry_after), 0.0), 30.0) if retry_after else 1.0 * (2 ** attempt)
                except ValueError:
                    delay = 1.0 * (2 ** attempt)
                await asyncio.sleep(delay)

    if upstream.status_code >= 400:
        _log_upstream_error(upstream, f"models/{model_name}:generateContent", attempt + 1)

    response_headers = {
        name: upstream.headers[name]
        for name in ("content-type", "retry-after")
        if name in upstream.headers
    }
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=response_headers,
        media_type=upstream.headers.get("content-type"),
    )

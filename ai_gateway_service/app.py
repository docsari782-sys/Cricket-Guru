"""Region-isolated Gemini OpenAI-compatible relay for Cricket Guru AI."""
from __future__ import annotations

import asyncio
import os
import hmac
import httpx
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import Response

app = FastAPI(title="Cricket Guru AI Relay", docs_url=None, redoc_url=None)
UPSTREAM = "https://generativelanguage.googleapis.com"
RELAY_TOKEN = os.getenv("CRICKET_GURU_AI_RELAY_TOKEN", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()


def _authorize(request: Request) -> None:
    supplied = request.headers.get("authorization", "")
    expected = f"Bearer {RELAY_TOKEN}" if RELAY_TOKEN else ""
    if not expected or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Relay authentication failed")
    if not GEMINI_API_KEY:
        raise HTTPException(status_code=503, detail="Gemini provider is not configured")
RETRYABLE_STATUSES = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 3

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
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        upstream = None
        for attempt in range(MAX_ATTEMPTS):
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

            # Respect a short provider Retry-After hint; otherwise use bounded backoff.
            retry_after = upstream.headers.get("retry-after", "")
            try:
                delay = min(max(float(retry_after), 0.0), 3.0) if retry_after else 0.8 * (2 ** attempt)
            except ValueError:
                delay = 0.8 * (2 ** attempt)
            await asyncio.sleep(delay)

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
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        upstream = None
        for attempt in range(MAX_ATTEMPTS):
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
                delay = min(max(float(retry_after), 0.0), 3.0) if retry_after else 0.8 * (2 ** attempt)
            except ValueError:
                delay = 0.8 * (2 ** attempt)
            await asyncio.sleep(delay)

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

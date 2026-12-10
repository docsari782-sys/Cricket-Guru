"""Read-only TodayMatchPrediction source contract test; no DB writes."""
from __future__ import annotations

import asyncio
import json
import sys

import httpx

from app.todaymatchprediction_source import extract_todaymatchprediction_candidates

PAGES = (
    "https://www.todaymatchprediction.com/todays-cricket-predictions.html",
    "https://www.todaymatchprediction.com/tomorrow-cricket-predictions.html",
)
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


async def main() -> int:
    total = 0
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(20.0, connect=8.0),
        follow_redirects=False,
    ) as client:
        for url in PAGES:
            response = await client.get(url, headers={
                "Accept": "text/html,application/xhtml+xml",
                "User-Agent": "CricketGuru-MatchDiscovery-ReadOnlyTest/1.0",
            })
            response.raise_for_status()
            content_type = response.headers.get("content-type", "").lower()
            if "text/html" not in content_type:
                raise RuntimeError(f"unexpected_content_type:{content_type[:80]}")
            if len(response.content) > MAX_RESPONSE_BYTES:
                raise RuntimeError("response_too_large")
            candidates = extract_todaymatchprediction_candidates(response.text, url)
            total += len(candidates)
            print(json.dumps({
                "page": url,
                "http_status": response.status_code,
                "response_bytes": len(response.content),
                "parsed_candidates": len(candidates),
                "timezone_confirmed": False,
                "ingestion_eligible": False,
                "sample": candidates[:5],
            }, ensure_ascii=False))
    if total == 0:
        print("WARNING: pages reachable but no supported cricket fixture candidates parsed.", file=sys.stderr)
    else:
        print(f"PASS: parsed {total} read-only cricket candidates; no DB writes.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

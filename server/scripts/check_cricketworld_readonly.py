"""Read-only live contract check for CricketWorld pages; never writes to app DB."""
from __future__ import annotations

import asyncio
import json
import sys

import httpx

from app.cricketworld_source import extract_cricketworld_events

PAGES = (
    "https://www.cricketworld.com/cricket/upcoming",
    "https://www.cricketworld.com/cricket/live",
)
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


async def main() -> int:
    total = 0
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(20.0, connect=8.0),
        follow_redirects=False,
    ) as client:
        for url in PAGES:
            response = await client.get(
                url,
                headers={
                    "Accept": "text/html,application/xhtml+xml",
                    "User-Agent": "CricketGuru-MatchDiscovery-ReadOnlyTest/1.0",
                },
            )
            response.raise_for_status()
            content_type = response.headers.get("content-type", "").lower()
            if "text/html" not in content_type:
                raise RuntimeError(f"unexpected_content_type:{content_type[:80]}")
            if len(response.content) > MAX_RESPONSE_BYTES:
                raise RuntimeError("response_too_large")
            events = extract_cricketworld_events(response.text, url)
            total += len(events)
            print(json.dumps({
                "page": url,
                "http_status": response.status_code,
                "content_type": content_type,
                "response_bytes": len(response.content),
                "structured_events": len(events),
                "sample": [
                    {
                        "id": event.get("id"),
                        "title": event.get("title"),
                        "home_team": event.get("home_team"),
                        "away_team": event.get("away_team"),
                        "status": event.get("status"),
                        "scheduled_at": event.get("scheduled_at"),
                    }
                    for event in events[:5]
                ],
            }, ensure_ascii=False))
    if total == 0:
        print("FAIL: CricketWorld returned no events supported by the current structured-data parser.", file=sys.stderr)
        return 1
    print(f"PASS: parsed {total} structured CricketWorld cricket events; read-only, no database writes.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

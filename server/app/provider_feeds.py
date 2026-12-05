"""Configured public-feed adapter for live sports source discovery.

Only Owner-configured feed URLs are fetched. Feed entries must carry an exact
existing live match_id; title-only guesses are intentionally rejected.
"""
from __future__ import annotations

import json
import os
import re
from urllib.parse import urlsplit

import httpx

from .discovery import DiscoveredSourceInput, submit_discovered_source
from .streams import validate_public_url

MAX_FEED_BYTES = 2 * 1024 * 1024
MAX_FEEDS_PER_CYCLE = 10
MAX_ENTRIES_PER_FEED = 200
FETCH_TIMEOUT = httpx.Timeout(8.0, connect=4.0)
M3U_ATTR = re.compile(r'([A-Za-z0-9_-]+)="([^"]*)"')


def _configured_feeds() -> list[dict]:
    raw = os.getenv("CRICFY_DISCOVERY_FEEDS_JSON", "").strip()
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("CRICFY_DISCOVERY_FEEDS_JSON must be valid JSON") from exc
    if not isinstance(value, list):
        raise ValueError("Discovery feeds config must be a JSON array")
    if len(value) > MAX_FEEDS_PER_CYCLE:
        raise ValueError(f"At most {MAX_FEEDS_PER_CYCLE} feeds may be configured")
    feeds = []
    for item in value:
        if not isinstance(item, dict):
            continue
        feed_url = str(item.get("url", "")).strip()
        feed_type = str(item.get("type", "auto")).lower().strip()
        if feed_type not in {"auto", "m3u", "json"} or not feed_url:
            continue
        # Feed URLs are Owner-provisioned, never accepted from public requests.
        validate_public_url(feed_url)
        host = (urlsplit(feed_url).hostname or "").lower()
        feeds.append({
            "url": feed_url,
            "type": feed_type,
            "provider": str(item.get("provider", host))[:100],
            "country": str(item.get("country", ""))[:100],
        })
    return feeds


def _parse_m3u(text: str, provider: str, country: str) -> list[dict]:
    lines = [line.strip() for line in text.splitlines()]
    found: list[dict] = []
    label = ""
    metadata: dict[str, str] = {}
    for line in lines:
        if line.startswith("#EXTINF:"):
            comma = line.rfind(",")
            metadata = dict(M3U_ATTR.findall(line))
            label = line[comma + 1:].strip() if comma >= 0 else metadata.get("tvg-name", "")
        elif line and not line.startswith("#"):
            match_id = metadata.get("match_id") or metadata.get("match-id")
            if match_id:
                found.append({
                    "match_id": match_id.strip(),
                    "label": (label or metadata.get("tvg-name") or "Live sports source")[:160],
                    "url": line,
                    "country": metadata.get("tvg-country", country),
                    "quality": metadata.get("quality", ""),
                    "provider": provider,
                })
            label, metadata = "", {}
            if len(found) >= MAX_ENTRIES_PER_FEED:
                break
    return found


def _parse_json(text: str, provider: str, country: str) -> list[dict]:
    value = json.loads(text)
    if isinstance(value, dict):
        value = value.get("sources", value.get("items", []))
    if not isinstance(value, list):
        raise ValueError("JSON feed must be an array or contain sources/items array")
    found = []
    for item in value[:MAX_ENTRIES_PER_FEED]:
        if not isinstance(item, dict):
            continue
        match_id = str(item.get("match_id", "")).strip()
        url = str(item.get("url", item.get("stream_url", ""))).strip()
        if not match_id or not url:
            continue
        found.append({
            "match_id": match_id,
            "label": str(item.get("label", item.get("name", "Live sports source")))[:160],
            "url": url,
            "country": str(item.get("country", country))[:100],
            "quality": str(item.get("quality", ""))[:24],
            "provider": provider,
        })
    return found


async def discover_from_configured_feeds() -> dict:
    """Fetch configured public M3U/JSON feeds and enqueue exact-match candidates."""
    feeds = _configured_feeds()
    if not feeds:
        return {"configured": False, "feeds_checked": 0, "submitted": 0, "rejected": 0}

    agent_token = os.getenv("CRICFY_DISCOVERY_TOKEN", "").strip()
    if not agent_token:
        return {"configured": True, "feeds_checked": 0, "submitted": 0,
                "rejected": 0, "error": "discovery_agent_token_missing"}

    submitted = rejected = checked = 0
    errors: list[str] = []
    headers = {"Accept": "application/json, application/x-mpegURL, audio/x-mpegurl, text/plain"}
    async with httpx.AsyncClient(timeout=FETCH_TIMEOUT, follow_redirects=False,
                                 trust_env=False, headers=headers) as client:
        for feed in feeds:
            checked += 1
            try:
                async with client.stream("GET", feed["url"]) as response:
                    response.raise_for_status()
                    chunks = []
                    total = 0
                    async for chunk in response.aiter_bytes():
                        total += len(chunk)
                        if total > MAX_FEED_BYTES:
                            raise ValueError("feed_exceeds_2MiB")
                        chunks.append(chunk)
                    body = b"".join(chunks).decode("utf-8-sig")
                feed_type = feed["type"]
                if feed_type == "auto":
                    feed_type = "m3u" if body.lstrip().startswith("#EXTM3U") else "json"
                entries = (_parse_m3u(body, feed["provider"], feed["country"])
                           if feed_type == "m3u"
                           else _parse_json(body, feed["provider"], feed["country"]))
                for entry in entries:
                    try:
                        validate_public_url(entry["url"])
                        result = submit_discovered_source(
                            DiscoveredSourceInput(
                                match_id=entry["match_id"],
                                label=entry["label"] or "Live sports source",
                                url=entry["url"],
                                source_country=entry["country"],
                                quality=entry["quality"],
                                discovery_method=f"{feed_type}_feed",
                                evidence={"provider": entry["provider"], "channel": entry["label"]},
                            ),
                            authorization=f"Bearer {agent_token}",
                        )
                        if result.get("duplicate"):
                            continue
                        submitted += 1
                    except (ValueError, httpx.HTTPError, Exception):
                        # One bad item must not stop other feed entries. Do not log URLs.
                        rejected += 1
            except Exception as exc:
                rejected += 1
                errors.append(f"{feed['provider']}:{type(exc).__name__}")
    return {
        "configured": True,
        "feeds_checked": checked,
        "submitted": submitted,
        "rejected": rejected,
        "feed_errors": errors[:10],
    }

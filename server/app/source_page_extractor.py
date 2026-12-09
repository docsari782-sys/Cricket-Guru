"""Bounded, non-executing extraction of public media-manifest links from source pages.

Only public HTTPS pages are fetched. Redirects, scripts, authentication, DRM and
paywall bypass are not attempted. Extracted URLs are untrusted Pending candidates.
"""
from __future__ import annotations

import asyncio
import json
import re
import uuid
from datetime import datetime, timezone
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, parse_qsl

import aiohttp

from .discovery import db_connect, ensure_schema
from .streams import validate_public_url

MAX_PAGES_PER_CYCLE = 4
MAX_PAGE_BYTES = 128 * 1024
MAX_LINKS_PER_PAGE = 12
EXTRACTION_INTERVAL_SECONDS = 6 * 60 * 60
MEDIA_SUFFIXES = (".m3u8", ".m3u", ".mpd")
SENSITIVE_QUERY_KEYS = {
    "token", "access_token", "auth", "authorization", "api_key", "apikey",
    "password", "signature", "sig", "key",
}
URL_PATTERN = re.compile(
    r"""(?i)(?:https?:)?//[^\s"'<>\\]+?\.(?:m3u8|m3u|mpd)(?:\?[^\s"'<>\\]*)?"""
)


class _PageLinks(HTMLParser):
    """Collect only URL-bearing attributes and text; never execute page scripts."""
    ATTRS = {"href", "src", "data-src", "data-url", "data-stream", "data-hls", "data-mpd"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.values: list[str] = []

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key and value and key.lower() in self.ATTRS:
                self.values.append(value[:2048])

    def handle_data(self, data):
        if data and len(self.values) < 200:
            self.values.extend(URL_PATTERN.findall(re.sub(r"\\+/", "/", data)[:MAX_PAGE_BYTES]))


def _safe_manifest_url(raw: str, page_url: str) -> str | None:
    value = unescape(str(raw or "")).strip().strip("'\\\"),;]")
    value = value.replace("\\/", "/").replace("\\u0026", "&")
    if value.startswith("//"):
        value = "https:" + value
    absolute = urljoin(page_url, value)
    try:
        parsed = urlsplit(absolute)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username
                or parsed.password or parsed.fragment
                or not parsed.path.lower().endswith(MEDIA_SUFFIXES)):
            return None
        if any(key.lower() in SENSITIVE_QUERY_KEYS for key, _ in parse_qsl(parsed.query, keep_blank_values=True)):
            return None
        validate_public_url(absolute)
        return absolute
    except Exception:
        return None


def extract_manifest_urls(html: str, page_url: str) -> list[str]:
    """Extract a small deduplicated set of public HTTPS manifest URLs."""
    parser = _PageLinks()
    try:
        parser.feed(html[:MAX_PAGE_BYTES])
    except Exception:
        pass
    found = []
    seen = set()
    for raw in parser.values:
        candidates = [raw]
        candidates.extend(URL_PATTERN.findall(re.sub(r"\\+/", "/", raw)))
        for candidate in candidates:
            url = _safe_manifest_url(candidate, page_url)
            if url and url not in seen:
                seen.add(url)
                found.append(url)
                if len(found) >= MAX_LINKS_PER_PAGE:
                    return found
    return found


async def _fetch_page(session, url: str) -> tuple[str | None, str]:
    """Fetch public HTML using the existing DNS-pinned public-IP transport."""
    try:
        if urlsplit(url).scheme != "https":
            return None, "https_required"
        async with session.get(url, allow_redirects=False, headers={
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.8",
            "User-Agent": "CricketGuru-SourceResearch/1.0",
        }) as response:
            if response.status in {301, 302, 303, 307, 308}:
                return None, "redirect_blocked"
            if response.status < 200 or response.status >= 300:
                return None, f"http_{response.status}"
            mime = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if mime not in {"text/html", "application/xhtml+xml", "application/json"}:
                return None, "not_html_or_json"
            if response.content_length and response.content_length > MAX_PAGE_BYTES:
                return None, "page_too_large"
            data = bytearray()
            async for chunk in response.content.iter_chunked(16 * 1024):
                data.extend(chunk)
                if len(data) > MAX_PAGE_BYTES:
                    return None, "page_too_large"
            return bytes(data).decode("utf-8", errors="replace"), ""
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        return None, f"fetch_failed:{type(exc).__name__}"


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _update_page_evidence(raw: str, status: str, count: int, error: str = "") -> str:
    try:
        evidence = json.loads(raw or "{}")
        if not isinstance(evidence, dict):
            evidence = {}
    except (TypeError, ValueError):
        evidence = {}
    evidence["source_page_extraction"] = {
        "status": status, "manifest_candidates_found": count,
        "error_code": error[:80], "checked_at": _stamp(),
        "method": "bounded_html_attribute_and_text_scan",
    }
    return json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))


async def extract_pending_source_pages(force: bool = False) -> dict:
    """Fetch a bounded batch of pending pages and enqueue discovered manifests."""
    ensure_schema()
    cutoff = datetime.now(timezone.utc).timestamp() - EXTRACTION_INTERVAL_SECONDS
    with db_connect() as db:
        rows = db.execute(
            """SELECT discovery_id,match_id,url,label,evidence_json
               FROM discovered_stream_sources
               WHERE status='pending'
                 AND CASE WHEN json_valid(evidence_json) THEN COALESCE(json_extract(evidence_json, '$.candidate_kind'), '') ELSE '' END='source_page'
                 AND (
                   ? = 1
                   OR CASE WHEN json_valid(evidence_json)
                     THEN json_extract(evidence_json, '$.source_page_extraction.checked_at')
                     ELSE NULL END IS NULL
                   OR julianday(CASE WHEN json_valid(evidence_json)
                     THEN json_extract(evidence_json, '$.source_page_extraction.checked_at')
                     ELSE NULL END) IS NULL
                   OR julianday(CASE WHEN json_valid(evidence_json)
                     THEN json_extract(evidence_json, '$.source_page_extraction.checked_at')
                     ELSE NULL END) <= julianday(?)
                 )
               ORDER BY submitted_at ASC LIMIT 200""", (int(force), datetime.fromtimestamp(cutoff, timezone.utc).isoformat())
        ).fetchall()

    counts = {"pages_checked": 0, "manifests_found": 0, "submitted": 0,
              "duplicates": 0, "failed": 0, "skipped": 0}
    from .xtream import _pinned_session
    timeout = aiohttp.ClientTimeout(total=8.0, sock_connect=3.0, sock_read=5.0)
    async with _pinned_session(timeout) as session:
        for row in rows:
            if counts["pages_checked"] + counts["failed"] >= MAX_PAGES_PER_CYCLE:
                break
            try:
                evidence = json.loads(row["evidence_json"] or "{}")
                if not isinstance(evidence, dict):
                    evidence = {}
                previous = evidence.get("source_page_extraction", {})
                checked_at = previous.get("checked_at") if isinstance(previous, dict) else None
                if not force and checked_at:
                    try:
                        checked = datetime.fromisoformat(str(checked_at).replace("Z", "+00:00"))
                        if checked.tzinfo is None:
                            checked = checked.replace(tzinfo=timezone.utc)
                        if checked.timestamp() > cutoff:
                            counts["skipped"] += 1
                            continue
                    except ValueError:
                        pass
                html, error = await _fetch_page(session, row["url"])
                if html is None:
                    with db_connect() as db:
                        db.execute(
                            "UPDATE discovered_stream_sources SET evidence_json=? "
                            "WHERE discovery_id=? AND status='pending'",
                            (_update_page_evidence(row["evidence_json"], "failed", 0, error), row["discovery_id"]),
                        )
                    counts["failed"] += 1
                    continue
                urls = extract_manifest_urls(html, row["url"])
                counts["pages_checked"] += 1
                counts["manifests_found"] += len(urls)
                with db_connect() as db:
                    for url in urls:
                        host = (urlsplit(url).hostname or "")[:200]
                        child_evidence = {
                            "provider": "source_page_extractor",
                            "channel": host,
                            "event": str(evidence.get("event") or "")[:200],
                            "observed_at": _stamp(),
                            "content_type": "extracted_public_manifest",
                            "candidate_kind": "media_manifest",
                            "rights_status": "unknown",
                            "requires_owner_review": True,
                            "source_page_url": row["url"][:2048],
                            "parent_discovery_id": row["discovery_id"],
                            "match_identity": evidence.get("match_identity", {}) if isinstance(evidence.get("match_identity"), dict) else {},
                            "extraction_method": "bounded_html_attribute_and_text_scan",
                        }
                        existing = db.execute(
                            "SELECT discovery_id FROM discovered_stream_sources WHERE match_id=? AND url=?",
                            (row["match_id"], url),
                        ).fetchone()
                        if existing:
                            counts["duplicates"] += 1
                            continue
                        db.execute(
                            """INSERT INTO discovered_stream_sources
                               (discovery_id,match_id,label,url,discovery_method,evidence_json,status,submitted_at)
                               VALUES(?,?,?,?,?,?,'pending',?)""",
                            (uuid.uuid4().hex, row["match_id"],
                             f"Extracted manifest: {host}"[:160], url,
                             "source_page_extraction",
                             json.dumps(child_evidence, ensure_ascii=False, separators=(",", ":")),
                             _stamp()),
                        )
                        counts["submitted"] += 1
                    db.execute(
                        "UPDATE discovered_stream_sources SET evidence_json=? "
                        "WHERE discovery_id=? AND status='pending'",
                        (_update_page_evidence(row["evidence_json"], "complete", len(urls)), row["discovery_id"]),
                    )
            except asyncio.CancelledError:
                raise
            except Exception:
                counts["failed"] += 1
    return {
        "ok": counts["failed"] == 0,
        **counts,
        "auto_approved": 0,
        "viewer_eligible": 0,
        "note": "Extracted manifests remain Pending; no rights inference, approval, or playback activation is performed.",
    }


def source_page_extraction_capability() -> dict:
    return {
        "available": True,
        "automatic": True,
        "pages_per_cycle": MAX_PAGES_PER_CYCLE,
        "max_page_bytes": MAX_PAGE_BYTES,
        "max_manifests_per_page": MAX_LINKS_PER_PAGE,
        "follows_redirects": False,
        "dns_pinned_public_ip_transport": True,
        "executes_page_scripts": False,
        "auto_approves": False,
        "viewer_activation": False,
    }

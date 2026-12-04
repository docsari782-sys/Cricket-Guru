"""Bounded HTTP media validation shared by stream and channel monitors."""
from __future__ import annotations

from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

import httpx


MAX_PROBE_BYTES = 64 * 1024


def _manifest_kind(url: str, content_type: str, body: bytes) -> str:
    path = urlsplit(url).path.lower()
    mime = content_type.lower().split(";", 1)[0].strip()
    prefix = body.lstrip()[:256].lower()
    if (path.endswith((".m3u8", ".m3u")) or
            "mpegurl" in mime or prefix.startswith(b"#extm3u")):
        return "hls"
    if (path.endswith(".mpd") or "dash+xml" in mime or
            (prefix.startswith(b"<?xml") and b"<mpd" in body[:2048].lower()) or\n            prefix.startswith(b"<mpd")):
        return "dash"
    return "media"


def validate_media_payload(url: str, content_type: str, body: bytes) -> tuple[bool, str]:
    """Validate manifest structure when identifiable; otherwise bounded reachability."""
    if not body:
        return False, "empty_response"
    kind = _manifest_kind(url, content_type, body)
    if kind == "hls":
        text = body.decode("utf-8-sig", errors="replace")
        if not text.lstrip().startswith("#EXTM3U"):
            return False, "invalid_hls_header"
        if not any(tag in text for tag in (
            "#EXT-X-STREAM-INF", "#EXTINF:", "#EXT-X-TARGETDURATION:"
        )):
            return False, "invalid_hls_playlist"
        return True, ""
    if kind == "dash":
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            return False, "invalid_dash_xml"
        if root.tag.rsplit("}", 1)[-1].lower() != "mpd":
            return False, "invalid_dash_root"
        return True, ""
    return True, ""


async def probe_http_media(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str] | None = None,
) -> tuple[bool, str]:
    """Read at most 64 KiB, never follow redirects, and validate known manifests."""
    try:
        request_headers = {
            "Range": f"bytes=0-{MAX_PROBE_BYTES - 1}",
            "Accept": "*/*",
            "User-Agent": "CRICFY-TV-Media-Health/1.0",
            **(headers or {}),
        }
        async with client.stream("GET", url, headers=request_headers) as response:
            if response.status_code < 200 or response.status_code >= 300:
                return False, f"http_{response.status_code}"
            chunks = bytearray()
            async for chunk in response.aiter_bytes():
                remaining = MAX_PROBE_BYTES - len(chunks)
                if remaining <= 0:
                    break
                chunks.extend(chunk[:remaining])
                if len(chunks) >= MAX_PROBE_BYTES:
                    break
            return validate_media_payload(
                url, response.headers.get("content-type", ""), bytes(chunks)
            )
    except httpx.TimeoutException:
        return False, "timeout"
    except httpx.HTTPError as exc:
        return False, f"network_error:{type(exc).__name__}"
    except Exception:
        return False, "probe_error"

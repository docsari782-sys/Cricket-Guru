"""Bounded HTTP media validation shared by stream and channel monitors."""
from __future__ import annotations

from urllib.parse import urljoin, urlsplit
import ipaddress
import re
import socket
import xml.etree.ElementTree as ET

import httpx


MAX_PROBE_BYTES = 64 * 1024
MAX_SEGMENT_PROBE_BYTES = 1024

def _manifest_kind(url: str, content_type: str, body: bytes) -> str:
    path = urlsplit(url).path.lower()
    mime = (content_type or "").lower()
    sample = body.lstrip()[:256].lower()
    if path.endswith((".m3u8", ".m3u")) or "mpegurl" in mime or sample.startswith(b"#extm3u"):
        return "hls"
    if path.endswith(".mpd") or "dash+xml" in mime or b"<mpd" in sample:
        return "dash"
    return "direct"


def validate_media_payload(url: str, content_type: str, body: bytes) -> tuple[bool, str]:
    """Validate a bounded HLS/DASH manifest sample or non-empty direct media."""
    if not body:
        return False, "empty_response"
    kind = _manifest_kind(url, content_type, body)
    if kind == "hls":
        text = body.decode("utf-8-sig", errors="replace").lstrip()
        if not text.startswith("#EXTM3U"):
            return False, "invalid_hls_header"
        if "#EXT-X-STREAM-INF:" not in text and "#EXTINF:" not in text:
            return False, "invalid_hls_playlist"
        return True, ""
    if kind == "dash":
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            return False, "invalid_dash_xml"
        if root.tag.split("}", 1)[-1].lower() != "mpd":
            return False, "invalid_dash_root"
        return True, ""
    return True, ""



def _validate_public_child_url(url: str) -> bool:
    """Reject unsafe manifest references before making a secondary request."""
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return False
        if parsed.username or parsed.password:
            return False
        host = parsed.hostname.rstrip(".").lower()
        if host == "localhost" or host.endswith((".localhost", ".local")):
            return False
        try:
            addresses = {ipaddress.ip_address(host)}
        except ValueError:
            addresses = {
                ipaddress.ip_address(item[4][0])
                for item in socket.getaddrinfo(
                    host, parsed.port or (443 if parsed.scheme == "https" else 80),
                    type=socket.SOCK_STREAM,
                )
            }
        return bool(addresses) and all(address.is_global for address in addresses)
    except (ValueError, OSError, socket.gaierror):
        return False


def _first_hls_child(body: bytes, base_url: str) -> tuple[str | None, str]:
    text = body.decode("utf-8-sig", errors="replace")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for index, line in enumerate(lines):
        if line.startswith("#EXT-X-STREAM-INF:"):
            for candidate in lines[index + 1:]:
                if not candidate.startswith("#"):
                    return urljoin(base_url, candidate), "variant"
        if line.startswith("#EXTINF:"):
            for candidate in lines[index + 1:]:
                if not candidate.startswith("#"):
                    return urljoin(base_url, candidate), "segment"
    return None, "no_segment_reference"


def _first_hls_initialization(body: bytes, base_url: str) -> str | None:
    text = body.decode("utf-8-sig", errors="replace")
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXT-X-MAP:"):
            match = re.search(r'(?:^|,)URI="([^"]+)"', line.split(":", 1)[1])
            if match:
                return urljoin(base_url, match.group(1))
    return None


def _first_dash_child(body: bytes, base_url: str) -> str | None:
    root = ET.fromstring(body)
    namespace = root.tag.split("}", 1)[0] + "}" if "}" in root.tag else ""
    base = root.find(f".//{namespace}BaseURL")
    resolved_base = urljoin(base_url, (base.text or "").strip()) if base is not None and base.text else base_url
    segment = root.find(f".//{namespace}SegmentURL")
    if segment is not None and segment.attrib.get("media"):
        return urljoin(resolved_base, segment.attrib["media"])
    initialization = root.find(f".//{namespace}Initialization")
    if initialization is not None and initialization.attrib.get("sourceURL"):
        return urljoin(resolved_base, initialization.attrib["sourceURL"])
    # Resolve a deterministic first SegmentTemplate URL where the MPD
    # provides enough information to substitute its DASH identifiers.
    template = root.find(f".//{namespace}SegmentTemplate")
    if template is not None and template.attrib.get("media"):
        representation = root.find(f".//{namespace}Representation")
        values = {
            "Number": template.attrib.get("startNumber", "1"),
            "RepresentationID": representation.attrib.get("id", "") if representation is not None else "",
            "Bandwidth": representation.attrib.get("bandwidth", "") if representation is not None else "",
        }
        timeline = template.find(f"{namespace}SegmentTimeline")
        if timeline is not None:
            first_s = timeline.find(f"{namespace}S")
            if first_s is not None and first_s.attrib.get("t") is not None:
                values["Time"] = first_s.attrib["t"]
        media = template.attrib["media"].replace("$", "__DASH_DOLLAR__")

        def substitute(match: re.Match[str]) -> str:
            token = match.group(1)
            name = re.match(r"^(Number|Time|RepresentationID|Bandwidth)", token)
            if not name:
                return match.group(0)
            key = name.group(1)
            if key not in values or not values[key]:
                return match.group(0)
            value = values[key]
            width = re.search(r"%0(\\d+)d$", token)
            if width and key in {"Number", "Time", "Bandwidth"}:
                value = value.zfill(int(width.group(1)))
            return value

        media = re.sub(r"\\$([^$]+)\\$", substitute, media).replace("__DASH_DOLLAR__", "$")
        if "$" not in media:
            return urljoin(resolved_base, media)
    # Do not guess dynamic identifiers that the MPD does not provide.
    return None


async def _read_bounded(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    limit: int,
) -> tuple[bool, str, bytes, str]:
    try:
        async with client.stream(
            "GET", url,
            headers={**headers, "Range": f"bytes=0-{limit - 1}"},
        ) as response:
            if response.status_code < 200 or response.status_code >= 300:
                return False, f"http_{response.status_code}", b"", ""
            data = bytearray()
            async for chunk in response.aiter_bytes():
                remaining = limit - len(data)
                if remaining <= 0:
                    break
                data.extend(chunk[:remaining])
                if len(data) >= limit:
                    break
            if not data:
                return False, "empty_response", b"", ""
            return True, "", bytes(data), response.headers.get("content-type", "")
    except httpx.TimeoutException:
        return False, "timeout", b"", ""
    except httpx.HTTPError as exc:
        return False, f"network_error:{type(exc).__name__}", b"", ""
    except Exception:
        return False, "probe_error", b"", ""


async def _probe_referenced_media(
    client: httpx.AsyncClient,
    manifest_url: str,
    manifest_body: bytes,
    kind: str,
    headers: dict[str, str],
) -> tuple[bool, str]:
    child_url: str | None = None
    child_kind = "segment"
    try:
        if kind == "hls":
            child_url, child_kind = _first_hls_child(manifest_body, manifest_url)
            if child_url is None:
                return False, child_kind
            if not _validate_public_child_url(child_url):
                return False, "unsafe_manifest_reference"
            child_limit = MAX_PROBE_BYTES if child_kind == "variant" else MAX_SEGMENT_PROBE_BYTES
            ok, error, child_body, child_mime = await _read_bounded(
                client, child_url, headers, child_limit
            )
            if not ok:
                return False, f"{child_kind}_{error}"
            if child_kind == "variant":
                valid, error = validate_media_payload(child_url, child_mime, child_body)
                if not valid:
                    return False, f"variant_{error}"
                nested_url, nested_kind = _first_hls_child(child_body, child_url)
                if nested_url is None:
                    return False, f"variant_{nested_kind}"
                if not _validate_public_child_url(nested_url):
                    return False, "unsafe_manifest_reference"
                ok, error, nested_body, _ = await _read_bounded(
                    client, nested_url, headers, MAX_SEGMENT_PROBE_BYTES
                )
                if not ok:
                    return False, f"segment_{error}"
                init_url = _first_hls_initialization(child_body, child_url)
                if init_url:
                    if not _validate_public_child_url(init_url):
                        return False, "unsafe_manifest_reference"
                    ok, error, _, _ = await _read_bounded(
                        client, init_url, headers, MAX_SEGMENT_PROBE_BYTES
                    )
                    if not ok:
                        return False, f"initialization_{error}"
                return True, ""
            init_url = _first_hls_initialization(manifest_body, manifest_url)
            if init_url:
                if not _validate_public_child_url(init_url):
                    return False, "unsafe_manifest_reference"
                ok, error, _, _ = await _read_bounded(
                    client, init_url, headers, MAX_SEGMENT_PROBE_BYTES
                )
                if not ok:
                    return False, f"initialization_{error}"
            return True, ""
        if kind == "dash":
            child_url = _first_dash_child(manifest_body, manifest_url)
            if child_url is None:
                return True, ""
            if not _validate_public_child_url(child_url):
                return False, "unsafe_manifest_reference"
            ok, error, _, _ = await _read_bounded(
                client, child_url, headers, MAX_SEGMENT_PROBE_BYTES
            )
            return (True, "") if ok else (False, f"segment_{error}")
        return True, ""
    except ET.ParseError:
        return False, "invalid_dash_xml"


async def probe_http_media(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str] | None = None,
) -> tuple[bool, str]:
    """Validate a bounded manifest sample and one referenced media resource."""
    if not _validate_public_child_url(url):
        return False, "unsafe_source_url"
    request_headers = {
        "Accept": "*/*",
        "User-Agent": "CRICFY-TV-Media-Health/1.0",
        **(headers or {}),
    }
    ok, error, body, content_type = await _read_bounded(
        client, url, request_headers, MAX_PROBE_BYTES
    )
    if not ok:
        return False, error
    valid, error = validate_media_payload(url, content_type, body)
    if not valid:
        return False, error
    kind = _manifest_kind(url, content_type, body)
    return await _probe_referenced_media(client, url, body, kind, request_headers)


"""Sports stream source intake registry. Candidates are never activated automatically."""
from __future__ import annotations
import hashlib
import http.client
import ipaddress
import re
import socket
import sqlite3
import ssl
from datetime import datetime, timezone
from urllib.parse import urlsplit
from .database import connect_sqlite


def classify_source_url(url: str) -> str:
    value = str(url or "").strip()
    if not value or len(value) > 2048 or any(ord(ch) < 32 for ch in value):
        raise ValueError("URL is empty, too long, or contains control characters")
    parsed = urlsplit(value)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Only public HTTP(S) URLs without embedded credentials can be collected")
    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".test", ".invalid")):
        raise ValueError("Local or reserved hostnames cannot be collected")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        try:
            ascii_host = host.encode("idna").decode("ascii")
        except UnicodeError as exc:
            raise ValueError("Invalid internationalized hostname") from exc
        labels = ascii_host.split(".")
        if len(labels) < 2 or any(not label or len(label) > 63 or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label) for label in labels):
            raise ValueError("Invalid public hostname")
    else:
        if not address.is_global:
            raise ValueError("Private, loopback, link-local, or reserved IP addresses cannot be collected")
    try:
        if parsed.port is not None and not (1 <= parsed.port <= 65535):
            raise ValueError("Invalid URL port")
    except ValueError as exc:
        raise ValueError("Invalid URL port") from exc
    path = parsed.path.casefold()
    if path.endswith(".m3u8"):
        return "hls_m3u8"
    if path.endswith(".m3u"):
        return "playlist_m3u"
    if path.endswith((".mpd", ".ism", ".isml")):
        return "stream_manifest"
    return "web_source"


def classify_stream_source_url(url: str) -> str:
    """Validate a client-playable stream URL without fetching non-HTTP protocols."""
    value = str(url or "").strip()
    if not value or len(value) > 2048 or any(ord(ch) < 32 for ch in value):
        raise ValueError("URL is empty, too long, or contains control characters")
    parsed = urlsplit(value)
    scheme = parsed.scheme.lower()
    if scheme in {"http", "https"}:
        return classify_source_url(value)
    if scheme not in {"rtsp", "rtmp", "rtmps", "srt", "udp", "rtp"}:
        raise ValueError("Unsupported stream protocol")
    if not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("A host is required and embedded URL credentials are not allowed")
    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".test", ".invalid")):
        raise ValueError("Local or reserved hostnames cannot be used for public streams")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid stream port") from exc
    if scheme in {"srt", "udp", "rtp"} and port is None:
        raise ValueError("This stream protocol requires an explicit port")
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("Invalid stream port")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        try:
            ascii_host = host.encode("idna").decode("ascii")
            labels = ascii_host.split(".")
            if len(labels) < 2 or any(
                not label or len(label) > 63 or
                not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label)
                for label in labels
            ):
                raise ValueError("Invalid public hostname")
            lookup_port = port or (1935 if scheme in {"rtmp", "rtmps"} else 554)
            records = socket.getaddrinfo(host, lookup_port, type=socket.SOCK_STREAM)
            addresses = {ipaddress.ip_address(item[4][0]) for item in records}
        except (UnicodeError, OSError, socket.gaierror) as exc:
            raise ValueError("Stream host could not be safely resolved") from exc
        if not addresses or any(not item.is_global for item in addresses):
            raise ValueError("Private or reserved network addresses are blocked")
    else:
        is_allowed_multicast = scheme in {"udp", "rtp"} and address.is_multicast
        if not is_allowed_multicast and not address.is_global:
            raise ValueError("Private, loopback, link-local, or reserved IP addresses are blocked")
    return {"rtsp": "rtsp", "rtmp": "rtmp", "rtmps": "rtmp",
            "srt": "srt", "udp": "udp", "rtp": "rtp"}[scheme]


def extract_playlist_entries(text: str, *, max_entries: int = 500) -> list[dict[str, str]]:
    """Parse M3U text already supplied by the owner; never fetch arbitrary URLs."""
    if len(text) > 2_000_000:
        raise ValueError("Playlist exceeds 2 MB")
    entries, pending_name = [], ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTINF:"):
            pending_name = line.split(",", 1)[-1].strip()[:180]
        elif line.startswith("#"):
            continue
        else:
            try:
                kind = classify_stream_source_url(line)
            except ValueError:
                pending_name = ""
                continue
            entries.append({"name": pending_name or "Unlabelled source", "url": line[:2048], "source_type": kind})
            pending_name = ""
            if len(entries) >= max_entries:
                break
    return entries



class _PinnedHTTPConnection(http.client.HTTPConnection):
    """HTTP connection pinned to a previously validated public IP address."""
    def __init__(self, host: str, port: int, pinned_ip: str, timeout: float):
        super().__init__(host, port=port, timeout=timeout)
        self.pinned_ip = pinned_ip

    def connect(self):
        self.sock = socket.create_connection((self.pinned_ip, self.port), self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection pinned to an IP while retaining hostname SNI/certificate checks."""
    def __init__(self, host: str, port: int, pinned_ip: str, timeout: float):
        super().__init__(host, port=port, timeout=timeout, context=ssl.create_default_context())
        self.pinned_ip = pinned_ip

    def connect(self):
        raw = socket.create_connection((self.pinned_ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


def fetch_public_m3u_playlist(url: str, *, timeout: float = 6.0, max_bytes: int = 2_000_000) -> str:
    """Fetch one public M3U playlist with DNS pinning, no redirects and a strict byte cap."""
    classify_source_url(url)
    parsed = urlsplit(url)
    host = parsed.hostname.rstrip(".").lower()
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    try:
        records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        addresses = sorted({item[4][0].split("%", 1)[0] for item in records})
        parsed_addresses = [ipaddress.ip_address(item) for item in addresses]
    except (OSError, socket.gaierror, ValueError):
        raise ValueError("Playlist host DNS could not be safely resolved")
    if not parsed_addresses or any(not address.is_global for address in parsed_addresses):
        raise ValueError("Playlist host resolves to a non-public network address")
    target = parsed.path or "/"
    if parsed.query:
        target += "?" + parsed.query
    if any(ch in target for ch in "\\r\\n"):
        raise ValueError("Invalid playlist request path")
    connection_type = _PinnedHTTPSConnection if parsed.scheme.lower() == "https" else _PinnedHTTPConnection
    connection = connection_type(host, port, addresses[0], timeout)
    try:
        host_header = f"[{host}]" if ":" in host else host
        default_port = 443 if parsed.scheme.lower() == "https" else 80
        if port != default_port:
            host_header = f"{host_header}:{port}"
        connection.request("GET", target, headers={
            "Host": host_header,
            "User-Agent": "CricketGuru-M3U-Import/1.0",
            "Accept": "application/x-mpegURL, audio/x-mpegurl, text/plain, */*",
            "Range": f"bytes=0-{max_bytes}",
            "Connection": "close",
        })
        response = connection.getresponse()
        if response.status in {301, 302, 303, 307, 308}:
            raise ValueError("Playlist redirects are not followed; use the final public HTTPS URL")
        if response.status not in {200, 206}:
            raise ValueError(f"Playlist server returned HTTP {response.status}")
        body = response.read(max_bytes + 1)
        if len(body) > max_bytes:
            raise ValueError("Playlist exceeds the 2 MB import limit")
        try:
            text = body.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("Playlist must be UTF-8 text") from exc
        if not any(line.strip().upper() == "#EXTM3U" for line in text.splitlines()[:5]):
            raise ValueError("The URL did not return a valid M3U playlist")
        return text
    finally:
        connection.close()


def probe_public_hls_url(url: str, *, timeout: float = 4.0, max_bytes: int = 65536) -> dict:
    """Bounded HLS health probe. DNS is validated and the TCP connection is IP-pinned.

    Redirects are never followed; credentials, private IPs, non-HLS sources, and
    oversized response bodies are rejected. The playlist body is never returned.
    """
    source_type = classify_source_url(url)
    if source_type != "hls_m3u8":
        return {"technical_status": "unsupported_probe_type", "http_status": None,
                "content_type": "", "playlist_valid": False}
    parsed = urlsplit(url)
    host = parsed.hostname.rstrip(".").lower()
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    try:
        records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, socket.gaierror):
        return {"technical_status": "dns_error", "http_status": None,
                "content_type": "", "playlist_valid": False}
    addresses = sorted({item[4][0].split("%", 1)[0] for item in records})
    if not addresses:
        return {"technical_status": "dns_error", "http_status": None,
                "content_type": "", "playlist_valid": False}
    try:
        parsed_addresses = [ipaddress.ip_address(item) for item in addresses]
    except ValueError:
        return {"technical_status": "dns_error", "http_status": None,
                "content_type": "", "playlist_valid": False}
    if any(not address.is_global for address in parsed_addresses):
        return {"technical_status": "blocked_non_public_dns", "http_status": None,
                "content_type": "", "playlist_valid": False}
    target = parsed.path or "/"
    if parsed.query:
        target += "?" + parsed.query
    if any(ch in target for ch in "\\r\\n"):
        return {"technical_status": "invalid_request_target", "http_status": None,
                "content_type": "", "playlist_valid": False}
    connection_type = _PinnedHTTPSConnection if parsed.scheme.lower() == "https" else _PinnedHTTPConnection
    connection = connection_type(host, port, addresses[0], timeout)
    try:
        host_header = f"[{host}]" if ":" in host else host
        default_port = 443 if parsed.scheme.lower() == "https" else 80
        if port != default_port:
            host_header = f"{host_header}:{port}"
        connection.request("GET", target, headers={
            "Host": host_header,
            "User-Agent": "CricketGuru-SourceHealth/1.0",
            "Accept": "application/vnd.apple.mpegurl,application/x-mpegURL,*/*",
            "Range": f"bytes=0-{max_bytes - 1}",
            "Connection": "close",
        })
        response = connection.getresponse()
        status = int(response.status)
        content_type = str(response.getheader("Content-Type", "")).split(";", 1)[0].strip().lower()[:120]
        if 300 <= status < 400:
            return {"technical_status": "redirect_manual_review", "http_status": status,
                    "content_type": content_type, "playlist_valid": False}
        if status < 200 or status >= 300:
            return {"technical_status": f"http_{status}", "http_status": status,
                    "content_type": content_type, "playlist_valid": False}
        body = response.read(max_bytes)
        valid = body.lstrip(b"\\xef\\xbb\\xbf\\r\\n\\t ").startswith(b"#EXTM3U")
        return {"technical_status": "reachable_hls_playlist" if valid else "http_2xx_not_hls_playlist",
                "http_status": status, "content_type": content_type, "playlist_valid": valid}
    except (OSError, TimeoutError, ssl.SSLError, http.client.HTTPException):
        return {"technical_status": "connection_error", "http_status": None,
                "content_type": "", "playlist_valid": False}
    finally:
        connection.close()


def get_source_candidate(db: sqlite3.Connection, source_id: str) -> dict | None:
    ensure_schema(db)
    row = db.execute(
        "SELECT source_id,url,source_type,review_status,authorization_status,technical_status,updated_at "
        "FROM sports_source_candidates WHERE source_id=?", (source_id,)
    ).fetchone()
    return dict(row) if row else None


def record_source_probe(db: sqlite3.Connection, source_id: str, result: dict) -> None:
    ensure_schema(db)
    db.execute(
        "UPDATE sports_source_candidates SET technical_status=?,updated_at=? WHERE source_id=?",
        (str(result.get("technical_status", "probe_error"))[:80],
         datetime.now(timezone.utc).isoformat(), source_id),
    )

def ensure_schema(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS sports_source_candidates (
      source_id TEXT PRIMARY KEY, url TEXT NOT NULL, url_hash TEXT NOT NULL UNIQUE,
      source_type TEXT NOT NULL, source_name TEXT NOT NULL DEFAULT '', sport TEXT NOT NULL DEFAULT '',
      match_reference TEXT NOT NULL DEFAULT '', discovered_from TEXT NOT NULL DEFAULT '',
      authorization_status TEXT NOT NULL DEFAULT 'unknown',
      review_status TEXT NOT NULL DEFAULT 'pending_review',
      technical_status TEXT NOT NULL DEFAULT 'not_checked', notes TEXT NOT NULL DEFAULT '',
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    # Queue review is not proof of broadcast-rights verification.
    db.execute("UPDATE sports_source_candidates SET authorization_status='unknown' WHERE authorization_status IN ('approved','rejected')")


def store_source_candidates(db: sqlite3.Connection, candidates: list[dict], *, sport: str = "",
                            match_reference: str = "", discovered_from: str = "ai_research") -> dict:
    ensure_schema(db)
    now = datetime.now(timezone.utc).isoformat()
    stored, duplicates, rejected = [], 0, 0
    for item in candidates[:100]:
        if not isinstance(item, dict):
            rejected += 1
            continue
        url = str(item.get("url") or "").strip()
        try:
            source_type = classify_source_url(url)
        except ValueError:
            rejected += 1
            continue
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
        source_id = "src-" + digest[:24]
        cursor = db.execute("""INSERT OR IGNORE INTO sports_source_candidates
          (source_id,url,url_hash,source_type,source_name,sport,match_reference,discovered_from,
           authorization_status,review_status,technical_status,notes,created_at,updated_at)
          VALUES(?,?,?,?,?,?,?,?,'unknown','pending_review','syntax_valid_not_fetched','',?,?)""",
          (source_id, url[:2048], digest, source_type, str(item.get("name") or "")[:180],
           sport[:80], match_reference[:240], discovered_from[:120], now, now))
        if cursor.rowcount:
            stored.append({"source_id": source_id, "source_type": source_type, "review_status": "pending_review"})
        else:
            duplicates += 1
    return {"stored": stored, "stored_count": len(stored), "duplicates": duplicates, "rejected": rejected}



def list_source_candidates(db: sqlite3.Connection, *, status: str = "pending_review", limit: int = 100) -> list[dict]:
    ensure_schema(db)
    allowed = {"pending_review", "approved", "rejected", "all"}
    if status not in allowed:
        raise ValueError("Invalid review status")
    sql = "SELECT source_id,url,source_type,source_name,sport,match_reference,discovered_from,authorization_status,review_status,technical_status,notes,created_at,updated_at FROM sports_source_candidates"
    params: tuple = ()
    if status != "all":
        sql += " WHERE review_status=?"
        params = (status,)
    sql += " ORDER BY created_at DESC LIMIT ?"
    rows = db.execute(sql, (*params, max(1, min(int(limit), 200)))).fetchall()
    return [dict(row) for row in rows]


def review_source_candidate(db: sqlite3.Connection, source_id: str, decision: str, notes: str = "") -> dict:
    ensure_schema(db)
    if decision not in {"approved", "rejected"}:
        raise ValueError("Review decision must be approved or rejected")
    row = db.execute("SELECT source_id,review_status FROM sports_source_candidates WHERE source_id=?", (source_id,)).fetchone()
    if row is None:
        raise LookupError("Source candidate not found")
    now = datetime.now(timezone.utc).isoformat()
    # Curatorial review is not proof of broadcast rights or legal authorization.
    db.execute("UPDATE sports_source_candidates SET review_status=?,authorization_status='unknown',notes=?,updated_at=? WHERE source_id=?",
               (decision, notes[:500], now, source_id))
    return {"source_id": source_id, "review_status": decision, "authorization_status": "unknown",
            "activation_performed": False}

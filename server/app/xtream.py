"""Owner-managed Xtream provider integration with DNS-pinned stream proxy.

Provider credentials remain encrypted at rest and server-side. Imported
channels use opaque proxy URLs; upstream hosts are resolved to public IPs by a
custom connector resolver so DNS rebinding cannot redirect outbound requests.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import socket
import time
from datetime import datetime, timezone
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

import aiohttp
import httpx
from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from . import channels as channel_store
from .channels import validate_public_url
from .database import connect_sqlite
from .provider_config import decrypt_provider_token, encrypt_provider_token
from .security import require_owner_access

DB_PATH = os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3")
MAX_PROVIDER_RESPONSE_BYTES = 4 * 1024 * 1024
PROXY_TOKEN_TTL_SECONDS = 10 * 60
HLS_STABLE_RESOURCE_TTL_SECONDS = 7 * 24 * 60 * 60
STREAM_IDLE_TIMEOUT_SECONDS = 45
MAX_HLS_KEY_BYTES = 64 * 1024
ALLOWED_PROXY_EXTENSIONS = {"ts", "mp4", "m3u8", "m4s", "aac", "key"}
ALLOWED_STREAM_CONTENT_TYPES = {"video/mp2t", "video/mp4", "application/octet-stream", "video/mpeg", "audio/aac", "audio/mpeg", "video/iso.segment", "application/mp4", "text/plain"}
class _PinnedPublicResolver(aiohttp.abc.AbstractResolver):
    async def resolve(self, host, port=0, family=socket.AF_UNSPEC):
        loop = asyncio.get_running_loop()
        try:
            results = await loop.getaddrinfo(host, port, family=family, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise OSError('Provider hostname could not be resolved safely.') from exc
        addresses = []
        seen = set()
        for resolved_family, _socktype, proto, _canonname, sockaddr in results:
            address = sockaddr[0]
            try:
                parsed = ipaddress.ip_address(address.split('%', 1)[0])
            except ValueError as exc:
                raise OSError('Provider DNS returned an invalid address.') from exc
            if not parsed.is_global:
                raise OSError('Provider DNS resolved to a private or reserved address.')
            key = (resolved_family, address)
            if key in seen:
                continue
            seen.add(key)
            addresses.append({'hostname': host, 'host': address, 'port': port, 'family': resolved_family, 'proto': proto, 'flags': socket.AI_NUMERICHOST})
        if not addresses:
            raise OSError('Provider hostname returned no public addresses.')
        return addresses

    async def close(self):
        return None


def _pinned_session(timeout, headers=None):
    connector = aiohttp.TCPConnector(resolver=_PinnedPublicResolver(), use_dns_cache=False)
    return aiohttp.ClientSession(connector=connector, timeout=timeout, trust_env=False, auto_decompress=False, headers=headers or {})

router = APIRouter()


def db_connect():
    return connect_sqlite(DB_PATH, timeout=20)


def ensure_schema() -> None:
    with db_connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS xtream_account (
                id INTEGER PRIMARY KEY CHECK(id=1),
                server_url TEXT NOT NULL,
                credentials_enc TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)


class XtreamAccountInput(BaseModel):
    # Existing accounts may update only username/password. A server URL is
    # required only when creating the first provider account.
    server_url: str | None = Field(default=None, min_length=8, max_length=2048)
    username: str | None = Field(default=None, min_length=1, max_length=128)
    password: str | None = Field(default=None, min_length=1, max_length=256)


def _normalize_server_url(value: str) -> str:
    raw = value.strip()
    parsed = urlsplit(raw)
    if parsed.scheme not in {"https", "http"} or not parsed.hostname:
        raise HTTPException(422, "Provider URL must use HTTP or HTTPS.")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise HTTPException(422, "Provider URL must not contain credentials, query parameters or fragments.")
    if parsed.path not in {"", "/"}:
        raise HTTPException(422, "Enter the provider base URL only, without an API path.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise HTTPException(422, "Provider port is invalid.") from exc
    if port is not None and not 1 <= port <= 65535:
        raise HTTPException(422, "Provider port is invalid.")
    normalized = urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), "", "", "")).rstrip("/")
    validate_public_url(normalized)
    return normalized


def _load_account() -> dict | None:
    ensure_schema()
    with db_connect() as db:
        row = db.execute(
            "SELECT server_url,credentials_enc,updated_at FROM xtream_account WHERE id=1"
        ).fetchone()
    if row is None:
        return None
    try:
        credentials = json.loads(decrypt_provider_token(row["credentials_enc"]))
    except (RuntimeError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(503, "Stored provider credentials cannot be decrypted; reconfigure the account.") from exc
    return {
        "server_url": row["server_url"],
        "username": credentials.get("username", ""),
        "password": credentials.get("password", ""),
        "updated_at": row["updated_at"],
    }


def account_status(authorization: str | None = None) -> dict:
    require_owner_access(authorization)
    account = _load_account()
    if account is None:
        return {"configured": False, "server_url": "", "username_hint": "", "updated_at": None}
    username = account["username"]
    return {
        "configured": True,
        "server_url": account["server_url"],
        "username_hint": (username[:2] + "••••") if len(username) > 2 else "••••",
        "updated_at": account["updated_at"],
        "transport_security": "encrypted" if account["server_url"].startswith("https://") else "plaintext_warning",
    }


def save_account(payload: XtreamAccountInput, authorization: str | None = None) -> dict:
    require_owner_access(authorization)
    existing = _load_account()
    supplied_url = (payload.server_url or "").strip()
    supplied_username = (payload.username or "").strip()
    supplied_password = payload.password or ""

    # Keep saved values when optional fields are left blank. This lets an
    # owner update credentials without re-entering the provider host/port.
    raw_url = supplied_url or (existing["server_url"] if existing else "")
    username = supplied_username or (existing["username"] if existing else "")
    password = supplied_password or (existing["password"] if existing else "")
    if not raw_url or not username or not password:
        raise HTTPException(
            422,
            "For a new provider, enter Server URL, username and password. "
            "For an existing provider, leave unchanged fields blank.",
        )
    server_url = _normalize_server_url(raw_url)
    credentials = json.dumps(
        {"username": username, "password": password},
        separators=(",", ":"),
    )
    try:
        encrypted = encrypt_provider_token(credentials)
    except RuntimeError as exc:
        raise HTTPException(503, "Server credential encryption is not configured.") from exc
    updated_at = datetime.now(timezone.utc).isoformat()
    ensure_schema()
    with db_connect() as db:
        db.execute(
            "INSERT INTO xtream_account(id,server_url,credentials_enc,updated_at) VALUES(1,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET server_url=excluded.server_url,"
            "credentials_enc=excluded.credentials_enc,updated_at=excluded.updated_at",
            (server_url, encrypted, updated_at),
        )
    return {"ok": True, "configured": True, "updated_at": updated_at}


def delete_account(authorization: str | None = None) -> dict:
    require_owner_access(authorization)
    ensure_schema()
    with db_connect() as db:
        db.execute("DELETE FROM xtream_account WHERE id=1")
    return {"ok": True, "configured": False}


async def _provider_request(action: str | None = None, category_id: str | None = None) -> object:
    account = _load_account()
    if account is None:
        raise HTTPException(409, 'Configure an Xtream-compatible provider account first.')
    params = {'username': account['username'], 'password': account['password']}
    if action:
        params['action'] = action
    if category_id is not None:
        if not category_id.isdigit() or len(category_id) > 20:
            raise HTTPException(422, 'Invalid provider category ID.')
        params['category_id'] = category_id
    endpoint = account['server_url'] + '/player_api.php'
    try:
        async with _pinned_session(aiohttp.ClientTimeout(total=10.0, connect=5.0), {'Accept': 'application/json', 'User-Agent': 'CRICKET_GURU-TV-Server/1.0'}) as client:
            async with client.get(endpoint, params=params, allow_redirects=False) as response:
                if 300 <= response.status < 400:
                    raise HTTPException(502, 'Provider redirected the request; redirects are blocked for safety.')
                if response.status in {401, 403}:
                    raise HTTPException(401, 'Provider rejected the configured credentials.')
                if response.status != 200:
                    raise HTTPException(502, f'Provider API returned HTTP {response.status}.')
                chunks = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    chunks.extend(chunk)
                    if len(chunks) > MAX_PROVIDER_RESPONSE_BYTES:
                        raise HTTPException(502, 'Provider response exceeded the 4 MiB safety limit.')
    except HTTPException:
        raise
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
        raise HTTPException(502, 'Provider connection failed or DNS validation blocked the request.') from exc
    try:
        return json.loads(chunks.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(502, 'Provider returned invalid JSON.') from exc


def create_proxy_token(stream_id: str, extension: str) -> str:
    """Create a short-lived encrypted capability for one provider stream."""
    if not stream_id.isdigit() or len(stream_id) > 20:
        raise HTTPException(422, "Invalid provider stream ID.")
    extension = extension.lower().lstrip(".")
    if extension not in ALLOWED_PROXY_EXTENSIONS:
        raise HTTPException(422, "Unsupported Xtream stream extension.")
    account = _load_account()
    if account is None:
        raise HTTPException(409, "Configure an Xtream-compatible provider account first.")
    payload = json.dumps({
        "stream_id": stream_id,
        "extension": extension,
        "resource_path": f"/live/{quote(account['username'], safe='')}/{quote(account['password'], safe='')}/{stream_id}.{extension}",
        "expires_at": int(time.time()) + PROXY_TOKEN_TTL_SECONDS,
    }, separators=(",", ":"))
    try:
        return encrypt_provider_token(payload)
    except RuntimeError as exc:
        raise HTTPException(503, "Server proxy-token encryption is not configured.") from exc


def read_proxy_token(token: str) -> dict:
    if len(token) > 4096:
        raise HTTPException(404, "Stream token is invalid or expired.")
    try:
        payload = json.loads(decrypt_provider_token(token))
        if (
            not isinstance(payload, dict)
            or not str(payload.get("stream_id", "")).isdigit()
            or payload.get("extension") not in ALLOWED_PROXY_EXTENSIONS
            or not isinstance(payload.get("resource_path"), str)
            or not payload["resource_path"].startswith("/live/")
            or ".." in payload["resource_path"].split("/")
            or int(payload.get("expires_at", 0)) < int(time.time())
        ):
            raise ValueError("invalid token claims")
        return payload
    except (RuntimeError, ValueError, TypeError, json.JSONDecodeError, KeyError) as exc:
        raise HTTPException(404, "Stream token is invalid or expired.") from exc


@router.post("/v1/xtream/proxy-token")
def issue_xtream_proxy_token(
    stream_id: str = Query(min_length=1, max_length=20),
    extension: str = Query(default="ts", max_length=8),
    authorization: str | None = Header(default=None),
):
    require_owner_access(authorization)
    token = create_proxy_token(stream_id, extension)
    return {
        "proxy_url": f"/v1/xtream/proxy/{token}",
        "expires_in": PROXY_TOKEN_TTL_SECONDS,
        "stream_id": stream_id,
    }


def _proxy_resource_token(resource_path: str, extension: str, expires_at: int) -> str:
    account = _load_account()
    if account is None:
        raise HTTPException(404, "Stream is unavailable.")
    prefix = f"/live/{quote(account['username'], safe='')}/{quote(account['password'], safe='')}/"
    if (
        extension not in ALLOWED_PROXY_EXTENSIONS
        or len(resource_path) > 4096
        or not resource_path.startswith(prefix)
        or not resource_path.startswith("/")
        or "\\\\" in resource_path
        or any(ord(char) < 32 or ord(char) == 127 for char in resource_path)
    ):
        raise HTTPException(502, "Provider playlist referenced an unsupported resource.")
    raw_path, _, query = resource_path.partition("?")
    decoded_tail = unquote(raw_path[len(prefix):])
    if not decoded_tail or "\\" in decoded_tail or any(ord(char) < 32 or ord(char) == 127 for char in decoded_tail) or any(part in {".", ".."} for part in decoded_tail.split("/")) or len(query) > 2048:
        raise HTTPException(502, "Provider playlist referenced an unsafe resource path.")
    suffix = decoded_tail.rsplit("/", 1)[-1].rsplit(".", 1)
    actual_extension = suffix[-1].lower() if len(suffix) == 2 else "ts"
    if actual_extension != extension:
        raise HTTPException(502, "Provider playlist resource extension did not match its token.")
    payload = json.dumps({"stream_id": "0", "extension": extension, "resource_path": resource_path, "expires_at": expires_at}, separators=(",", ":"))
    try:
        return encrypt_provider_token(payload)
    except RuntimeError as exc:
        raise HTTPException(503, "Server proxy-token encryption is not configured.") from exc


def _rewrite_hls_playlist(content: str, playlist_url: str, server_url: str, expires_at: int) -> str:
    import re
    base = urlsplit(server_url)
    account = _load_account()
    if account is None:
        raise HTTPException(404, "Stream is unavailable.")
    prefix = f"/live/{quote(account['username'], safe='')}/{quote(account['password'], safe='')}/"
    def proxy_uri(uri: str) -> str:
        absolute = urljoin(playlist_url, uri)
        parsed = urlsplit(absolute)
        if (parsed.scheme, parsed.netloc) != (base.scheme, base.netloc) or not parsed.path.startswith(prefix) or ".." in parsed.path.split("/") or parsed.fragment:
            raise HTTPException(502, "Provider playlist referenced an external resource.")
        filename = parsed.path.rsplit("/", 1)[-1]
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "ts"
        if ext not in {"ts", "mp4", "m3u8", "m4s", "aac", "key"}:
            raise HTTPException(502, "Provider playlist contains an unsupported resource type.")
        token_ext = ext
        resource = parsed.path + (("?" + parsed.query) if parsed.query else "")
        # Playlist and encryption-key URLs are reused across many reloads;
        # media segment capabilities remain short-lived.
        if ext in {"m3u8", "key"}:
            resource_expires_at = int(time.time()) + HLS_STABLE_RESOURCE_TTL_SECONDS
        else:
            resource_expires_at = min(expires_at, int(time.time()) + PROXY_TOKEN_TTL_SECONDS)
        token = _proxy_resource_token(resource, token_ext, resource_expires_at)
        return "/v1/xtream/proxy/" + token
    output = []
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped:
            output.append(line)
        elif stripped.startswith("#"):
            output.append(re.sub(r'URI="([^"]+)"', lambda m: 'URI="' + proxy_uri(m.group(1)) + '"', line))
        else:
            output.append(proxy_uri(stripped))
    return "\n".join(output) + "\n"


@router.get("/v1/xtream/live/{stream_id}.{extension}")
async def proxy_xtream_live_entry(stream_id: str, extension: str):
    """Stable channel URL; issues a fresh opaque token for each playback session."""
    token = create_proxy_token(stream_id, extension)
    return await proxy_xtream_stream(token, None, None)


class XtreamImportInput(BaseModel):
    stream_ids: list[str] = Field(min_length=1, max_length=500)
    category_id: str = Field(min_length=1, max_length=20)
    country: str = Field(default="International", min_length=2, max_length=100)


@router.post("/v1/xtream/import")
async def import_xtream_channels(payload: XtreamImportInput, authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    if len(set(payload.stream_ids)) != len(payload.stream_ids) or any(
        not item.isdigit() or len(item) > 20 for item in payload.stream_ids
    ):
        raise HTTPException(422, "Selected provider stream IDs must be unique numeric IDs.")
    provider_rows = await _provider_request("get_live_streams", payload.category_id)
    if not isinstance(provider_rows, list):
        raise HTTPException(502, "Provider returned an invalid live-channel list.")
    selected = set(payload.stream_ids)
    categories = await _provider_request("get_live_categories")
    category_names = {
        str(item.get("category_id")): str(item.get("category_name", "Other")).strip()[:80]
        for item in categories if isinstance(item, dict)
    } if isinstance(categories, list) else {}
    category_name = category_names.get(payload.category_id, "Other") or "Other"
    stamp = datetime.now(timezone.utc).isoformat()
    accepted = []
    found = set()
    for item in provider_rows:
        if not isinstance(item, dict):
            continue
        stream_id = str(item.get("stream_id", ""))
        if stream_id not in selected:
            continue
        name = str(item.get("name", "")).strip()
        if not name:
            continue
        raw_extension = str(item.get("container_extension", "ts")).lower().lstrip(".")
        extension = raw_extension if raw_extension in {"ts", "m3u8", "mp4"} else "ts"
        channel_id = "xtream-" + stream_id
        stream_url = f"/v1/xtream/live/{stream_id}.{extension}"
        accepted.append((
            channel_id, name[:160], payload.country.strip(), category_name,
            str(item.get("stream_icon", "")).strip()[:2048],
            stream_url, "[]", "{}", "{}", "hls" if extension == "m3u8" else ("mp4" if extension == "mp4" else "auto"),
            1, stamp, stamp,
        ))
        found.add(stream_id)
    if found != selected:
        missing = sorted(selected - found)
        raise HTTPException(422, "Some selected provider streams are no longer available: " + ", ".join(missing[:20]))
    channel_store.ensure_schema()
    with channel_store.db_connect() as db:
        db.executemany("""
            INSERT INTO channels(channel_id,name,country,category,logo_url,stream_url,backup_urls,
                http_headers,source_headers,stream_type,enabled,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(channel_id) DO UPDATE SET
                name=excluded.name,country=excluded.country,category=excluded.category,
                stream_url=excluded.stream_url,stream_type=excluded.stream_type,
                enabled=1,updated_at=excluded.updated_at
        """, accepted)
    return {"ok": True, "imported": len(accepted), "channel_ids": ["xtream-" + item for item in payload.stream_ids]}


def _proxy_request_headers(range_header: str | None, if_range: str | None) -> dict[str, str]:
    import re
    headers = {}
    if range_header:
        if len(range_header) > 128 or not range_header.startswith('bytes=') or any(char in range_header for char in '\r\n'):
            raise HTTPException(416, 'Invalid byte range.')
        if ',' in range_header or not re.fullmatch(r'bytes=(?:[0-9]+-[0-9]*|-[0-9]+)', range_header):
            raise HTTPException(416, 'Only a single valid byte range is supported.')
        headers['Range'] = range_header
    if if_range:
        if len(if_range) > 256 or any(char in if_range for char in '\r\n'):
            raise HTTPException(400, 'Invalid If-Range header.')
        headers['If-Range'] = if_range
    return headers


def _proxy_response_headers(source: httpx.Headers) -> dict[str, str]:
    allowed = ('content-length', 'content-range', 'accept-ranges', 'etag', 'last-modified')
    result = {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'}
    for name in allowed:
        value = source.get(name)
        if value and len(value) <= 512 and '\r' not in value and '\n' not in value:
            result[name.title()] = value
    return result

@router.get("/v1/xtream/proxy/{token}")
async def proxy_xtream_stream(token: str, range_header: str | None = Header(default=None, alias='Range'), if_range: str | None = Header(default=None, alias='If-Range')):
    claims = read_proxy_token(token)
    account = _load_account()
    if account is None:
        raise HTTPException(404, 'Stream is unavailable.')
    server_url = account['server_url']
    resource_path = claims['resource_path']
    prefix = f"/live/{quote(account['username'], safe='')}/{quote(account['password'], safe='')}/"
    if not resource_path.startswith(prefix) or not resource_path.startswith('/') or '\\' in resource_path or len(resource_path) > 4096:
        raise HTTPException(404, 'Stream resource is invalid.')
    raw_path, _, query = resource_path.partition('?')
    decoded_tail = unquote(raw_path[len(prefix):])
    if not decoded_tail or '\\' in decoded_tail or any(ord(char) < 32 or ord(char) == 127 for char in decoded_tail) or any(part in {'.', '..'} for part in decoded_tail.split('/')) or len(query) > 2048 or any(ord(char) < 32 or ord(char) == 127 for char in resource_path):
        raise HTTPException(404, 'Stream resource is invalid.')
    suffix = decoded_tail.rsplit('/', 1)[-1].rsplit('.', 1)
    actual_extension = suffix[-1].lower() if len(suffix) == 2 else 'ts'
    if actual_extension != claims['extension']:
        raise HTTPException(404, 'Stream resource extension is invalid.')
    if claims['extension'] == 'key' and range_header:
        raise HTTPException(416, 'Byte ranges are not supported for encryption keys.')
    upstream_url = server_url + resource_path
    request_headers = _proxy_request_headers(range_header, if_range)
    client = _pinned_session(aiohttp.ClientTimeout(total=None, connect=5.0, sock_connect=5.0, sock_read=STREAM_IDLE_TIMEOUT_SECONDS), {'User-Agent': 'CRICKET_GURU-TV-Stream-Proxy/1.0'})
    try:
        upstream = await client.get(upstream_url, headers=request_headers, allow_redirects=False)
        if 300 <= upstream.status < 400:
            upstream.release()
            await client.close()
            raise HTTPException(502, 'Provider stream redirect was blocked.')
        if upstream.status not in {200, 206}:
            status = upstream.status
            upstream.release()
            await client.close()
            raise HTTPException(502, f'Provider stream returned HTTP {status}.')
        content_type = upstream.headers.get('Content-Type', '').split(';', 1)[0].lower()
        if claims['extension'] == 'key':
            if content_type and content_type not in {'application/octet-stream', 'application/x-binary', 'binary/octet-stream', 'text/plain'}:
                upstream.release()
                await client.close()
                raise HTTPException(502, 'Provider returned an unsupported encryption-key content type.')
            key_data = bytearray()
            async for chunk in upstream.content.iter_chunked(8192):
                key_data.extend(chunk)
                if len(key_data) > MAX_HLS_KEY_BYTES:
                    upstream.release()
                    await client.close()
                    raise HTTPException(502, 'Provider encryption key exceeded the 64 KiB safety limit.')
            upstream.release()
            await client.close()
            if not key_data:
                raise HTTPException(502, 'Provider returned an empty encryption key.')
            return Response(content=bytes(key_data), media_type='application/octet-stream', headers={'Cache-Control': 'no-store', 'Pragma': 'no-cache', 'X-Content-Type-Options': 'nosniff'})
        is_hls = claims['extension'] == 'm3u8' or content_type in {'application/vnd.apple.mpegurl', 'application/x-mpegurl', 'audio/mpegurl'}
        if is_hls:
            data = bytearray()
            async for chunk in upstream.content.iter_chunked(65536):
                data.extend(chunk)
                if len(data) > 2 * 1024 * 1024:
                    raise HTTPException(502, 'Provider HLS playlist exceeded the 2 MiB safety limit.')
            playlist = data.decode('utf-8-sig')
            if not playlist.lstrip().startswith('#EXTM3U'):
                raise HTTPException(502, 'Provider returned an invalid HLS playlist.')
            rewritten = _rewrite_hls_playlist(playlist, upstream_url, server_url, int(claims['expires_at']))
            upstream.release()
            await client.close()
            return StreamingResponse(iter([rewritten]), media_type='application/vnd.apple.mpegurl', headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})
        if content_type and content_type not in ALLOWED_STREAM_CONTENT_TYPES:
            upstream.release()
            await client.close()
            raise HTTPException(502, 'Provider returned an unsupported stream content type.')
    except HTTPException:
        await client.close()
        raise
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, UnicodeDecodeError) as exc:
        await client.close()
        raise HTTPException(502, 'Provider stream connection failed, DNS validation failed, or returned invalid text.') from exc
    async def relay():
        try:
            async for chunk in upstream.content.iter_chunked(65536):
                yield chunk
        finally:
            upstream.release()
            await client.close()
    headers = _proxy_response_headers(upstream.headers)
    return StreamingResponse(relay(), status_code=upstream.status, media_type=content_type or 'application/octet-stream', headers=headers)

def _account_summary(payload: object) -> dict:
    if not isinstance(payload, dict):
        raise HTTPException(502, "Provider returned an unexpected account response.")
    user_info = payload.get("user_info")
    if not isinstance(user_info, dict) or str(user_info.get("auth", "0")) != "1":
        raise HTTPException(401, "Provider credentials are invalid or account access is disabled.")
    expiry = user_info.get("exp_date")
    expires_at = None
    if expiry not in (None, "", "0"):
        try:
            expires_at = datetime.fromtimestamp(int(expiry), timezone.utc).isoformat()
        except (ValueError, TypeError, OverflowError, OSError):
            expires_at = None
    return {
        "authenticated": True,
        "status": str(user_info.get("status", "unknown"))[:40],
        "expires_at": expires_at,
        "is_trial": str(user_info.get("is_trial", "0")) == "1",
        "active_cons": str(user_info.get("active_cons", "0"))[:12],
        "max_connections": str(user_info.get("max_connections", "0"))[:12],
        "server_info": {
            key: str((payload.get("server_info") or {}).get(key, ""))[:120]
            for key in ("timezone", "server_protocol", "url", "port", "https_port")
            if isinstance(payload.get("server_info"), dict) and (payload.get("server_info") or {}).get(key) is not None
        },
    }


@router.get("/v1/xtream/account")
def get_xtream_account(authorization: str | None = Header(default=None)):
    return account_status(authorization)


@router.put("/v1/xtream/account")
def put_xtream_account(payload: XtreamAccountInput, authorization: str | None = Header(default=None)):
    return save_account(payload, authorization)


@router.delete("/v1/xtream/account")
def remove_xtream_account(authorization: str | None = Header(default=None)):
    return delete_account(authorization)


@router.post("/v1/xtream/test")
async def test_xtream_account(authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    return _account_summary(await _provider_request())


@router.get("/v1/xtream/categories")
async def list_xtream_categories(authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    payload = await _provider_request("get_live_categories")
    if not isinstance(payload, list):
        raise HTTPException(502, "Provider returned an invalid live-category list.")
    categories = []
    for item in payload[:2000]:
        if not isinstance(item, dict):
            continue
        category_id = str(item.get("category_id", ""))
        name = str(item.get("category_name", "")).strip()
        if category_id.isdigit() and name:
            categories.append({"category_id": category_id, "category_name": name[:120]})
    return {"categories": categories, "count": len(categories)}


@router.get("/v1/xtream/streams")
async def list_xtream_streams(
    category_id: str | None = Query(default=None, max_length=20),
    authorization: str | None = Header(default=None),
):
    require_owner_access(authorization)
    payload = await _provider_request("get_live_streams", category_id)
    if not isinstance(payload, list):
        raise HTTPException(502, "Provider returned an invalid live-channel list.")
    streams = []
    for item in payload[:5000]:
        if not isinstance(item, dict):
            continue
        stream_id = str(item.get("stream_id", ""))
        name = str(item.get("name", "")).strip()
        if not stream_id.isdigit() or not name:
            continue
        streams.append({
            "stream_id": stream_id,
            "name": name[:160],
            "category_id": str(item.get("category_id", ""))[:20],
            "stream_type": str(item.get("container_extension", "ts"))[:8],
            "logo": str(item.get("stream_icon", ""))[:2048],
        })
    return {"streams": streams, "count": len(streams)}

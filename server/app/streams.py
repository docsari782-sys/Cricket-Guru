"""Per-match stream registry and conservative source health checks."""
from __future__ import annotations
import asyncio, hmac, ipaddress, os, socket, sqlite3
from datetime import datetime, timezone
from urllib.parse import urlsplit
import httpx
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

DB_PATH=os.getenv("CRICFY_DB_PATH","data/cricfy_bot.sqlite3")
ADMIN_TOKEN=os.getenv("CRICFY_ADMIN_TOKEN","")
router=APIRouter()

def now(): return datetime.now(timezone.utc).isoformat()
def db_connect():
    db=sqlite3.connect(DB_PATH,timeout=20); db.row_factory=sqlite3.Row; return db
def admin(authorization):
    if not ADMIN_TOKEN: raise HTTPException(503,"Server admin token is not configured")
    supplied=authorization.removeprefix("Bearer ").strip() if authorization else ""
    if not hmac.compare_digest(supplied,ADMIN_TOKEN): raise HTTPException(401,"Unauthorized")

class StreamSourceInput(BaseModel):
    source_id: str=Field(min_length=1,max_length=120,pattern=r'^[A-Za-z0-9._-]+
    label: str=Field(min_length=1,max_length=160)
    url: str=Field(min_length=8,max_length=2048)
    priority: int=Field(default=100,ge=1,le=10000)
    approved: bool=False

def validate_public_url(url):
    try:
        u=urlsplit(url)
        if u.scheme not in ("http","https") or not u.hostname or u.username or u.password:
            raise ValueError("A valid HTTP(S) URL without embedded credentials is required")
        host=u.hostname.rstrip(".").lower()
        if host=="localhost" or host.endswith((".localhost",".local")): raise ValueError("Local hosts are blocked")
        try: ips={ipaddress.ip_address(host)}
        except ValueError:
            ips={ipaddress.ip_address(x[4][0]) for x in socket.getaddrinfo(host,u.port or (443 if u.scheme=="https" else 80),type=socket.SOCK_STREAM)}
        if not ips or any(not ip.is_global for ip in ips): raise ValueError("Private or reserved network addresses are blocked")
    except (ValueError,OSError,socket.gaierror) as e:
        raise HTTPException(422,detail=f"Unsafe or invalid source URL: {e}") from e

@router.post("/v1/matches/{match_id}/streams")
def add_stream(match_id:str,payload:StreamSourceInput,authorization:str|None=Header(default=None)):
    admin(authorization); validate_public_url(payload.url)
    with db_connect() as db:
        if not db.execute("SELECT 1 FROM matches WHERE id=?",(match_id,)).fetchone():
            raise HTTPException(404,"Match not found; create the match first")
        db.execute("""INSERT INTO stream_sources(match_id,source_id,label,url,priority,approved,enabled,health,updated_at)
        VALUES(?,?,?,?,?,?,1,'pending',?) ON CONFLICT(match_id,source_id) DO UPDATE SET
        label=excluded.label,url=excluded.url,priority=excluded.priority,approved=excluded.approved,
        enabled=1,health='pending',consecutive_failures=0,last_error=NULL,updated_at=excluded.updated_at""",
        (match_id,payload.source_id,payload.label,payload.url,payload.priority,int(payload.approved),now()))
    return {"ok":True,"match_id":match_id,"source_id":payload.source_id,"health":"pending"}

@router.get("/v1/matches/{match_id}/streams")
def viewer_streams(match_id:str):
    # Do not serve old health results: if the bot is offline or monitoring is
    # stale, the player must not be told that an unverified source is healthy.
    freshness_cutoff = datetime.now(timezone.utc).timestamp() - 180
    cutoff = datetime.fromtimestamp(freshness_cutoff, timezone.utc).isoformat()
    with db_connect() as db:
        match = db.execute("SELECT status FROM matches WHERE id=?",(match_id,)).fetchone()
        if not match: raise HTTPException(404,"Match not found")
        if match["status"] != "live":
            return {"match_id":match_id,"sources":[]}
        rows=db.execute("""SELECT source_id,label,url,priority,health,checked_at FROM stream_sources
        WHERE match_id=? AND approved=1 AND enabled=1 AND health='healthy'
          AND checked_at IS NOT NULL AND checked_at >= ?
        ORDER BY priority ASC,checked_at DESC LIMIT 10""",(match_id,cutoff)).fetchall()
    return {"match_id":match_id,"sources":[dict(r) for r in rows]}

class StreamSourceControl(BaseModel):
    enabled: bool | None = None
    approved: bool | None = None
    priority: int | None = Field(default=None, ge=1, le=10000)


@router.patch("/v1/matches/{match_id}/streams/{source_id}")
def control_stream(match_id: str, source_id: str, payload: StreamSourceControl,
                   authorization: str | None = Header(default=None)):
    admin(authorization)
    fields = []
    values = []
    for key in ("enabled", "approved", "priority"):
        value = getattr(payload, key)
        if value is not None:
            fields.append(f"{key}=?")
            values.append(int(value) if key in ("enabled", "approved") else value)
    if not fields:
        raise HTTPException(422, detail="At least one control field is required")
    values.extend([match_id, source_id])
    with db_connect() as db:
        cursor = db.execute(
            f"UPDATE stream_sources SET {','.join(fields)},updated_at=? WHERE match_id=? AND source_id=?",
            [*values[:-2], now(), *values[-2:]],
        )
        if cursor.rowcount == 0:
            raise HTTPException(404, detail="Stream source not found")
    return {"ok": True, "match_id": match_id, "source_id": source_id}



class PlaybackFeedbackInput(BaseModel):
    event: str = Field(pattern="^(started|stalled|failed|recovered)$")
    error_code: str = Field(default="", max_length=80)
    duration_ms: int | None = Field(default=None, ge=0, le=600000)


@router.post("/v1/matches/{match_id}/streams/{source_id}/playback-feedback")
def playback_feedback(match_id: str, source_id: str, payload: PlaybackFeedbackInput):
    """Accept bounded anonymous telemetry; a single viewer cannot disable a source."""
    stamp = now()
    with db_connect() as db:
        row = db.execute(
            "SELECT 1 FROM stream_sources WHERE match_id=? AND source_id=? AND enabled=1",
            (match_id, source_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, detail="Stream source not found")
        # One report per source/event per client-network window is not possible
        # without identity; aggregate only server-side and never alter health
        # from client feedback alone. Store a capped event trail for diagnostics.
        db.execute("""
            CREATE TABLE IF NOT EXISTS playback_feedback (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              match_id TEXT NOT NULL,
              source_id TEXT NOT NULL,
              event TEXT NOT NULL,
              error_code TEXT NOT NULL DEFAULT '',
              duration_ms INTEGER,
              created_at TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_playback_feedback_source
            ON playback_feedback(match_id,source_id,event,created_at)
        """)
        # Global per-source/event cooldown prevents an untrusted viewer from
        # flooding telemetry. Reports never directly change source health.
        previous = db.execute("""
            SELECT created_at FROM playback_feedback
            WHERE match_id=? AND source_id=? AND event=?
            ORDER BY id DESC LIMIT 1
        """, (match_id, source_id, payload.event)).fetchone()
        if previous:
            try:
                elapsed = (datetime.fromisoformat(stamp) -
                           datetime.fromisoformat(previous["created_at"])).total_seconds()
            except ValueError:
                elapsed = 999
            if elapsed < 5:
                return {"ok": True, "accepted": False, "reason": "cooldown"}
        db.execute("""
            INSERT INTO playback_feedback(match_id,source_id,event,error_code,duration_ms,created_at)
            VALUES(?,?,?,?,?,?)
        """, (match_id, source_id, payload.event, payload.error_code,
              payload.duration_ms, stamp))
        db.execute("""
            DELETE FROM playback_feedback
            WHERE id NOT IN (
              SELECT id FROM playback_feedback
              ORDER BY id DESC LIMIT 5000
            )
        """)
    return {"ok": True}


@router.get("/v1/matches/{match_id}/streams/admin")
def admin_streams(match_id:str,authorization:str|None=Header(default=None)):
    admin(authorization)
    with db_connect() as db:
        rows=db.execute("""SELECT source_id,label,url,priority,approved,enabled,health,consecutive_failures,checked_at,last_error
        FROM stream_sources WHERE match_id=? ORDER BY priority""",(match_id,)).fetchall()
    return {"match_id":match_id,"sources":[dict(r) for r in rows]}

async def probe_source(url):
    try:
        validate_public_url(url)
        async with httpx.AsyncClient(timeout=httpx.Timeout(8.0,connect=4.0),follow_redirects=False) as client:
            async with client.stream("GET",url,headers={"Range":"bytes=0-1023","User-Agent":"CRICFY-TV-Health/1.0"}) as response:
                return (True,"") if response.status_code in (200,206) else (False,f"http_{response.status_code}")
    except Exception as e: return False,type(e).__name__

async def check_live_sources():
    with db_connect() as db:
        rows=db.execute("""SELECT s.match_id,s.source_id,s.url FROM stream_sources s
        JOIN matches m ON m.id=s.match_id WHERE m.status='live' AND s.enabled=1 ORDER BY s.priority LIMIT 200""").fetchall()
    sem=asyncio.Semaphore(8)
    async def check(row):
        async with sem:
            ok,error=await probe_source(row["url"]); stamp=now()
            with db_connect() as db:
                old=db.execute("SELECT consecutive_failures FROM stream_sources WHERE match_id=? AND source_id=?",
                (row["match_id"],row["source_id"])).fetchone()
                if old is None: return
                failures=0 if ok else int(old["consecutive_failures"])+1
                health="healthy" if ok else ("unhealthy" if failures>=3 else "degraded")
                db.execute("""UPDATE stream_sources SET health=?,consecutive_failures=?,checked_at=?,last_error=?,updated_at=?
                WHERE match_id=? AND source_id=?""",(health,failures,stamp,error or None,stamp,row["match_id"],row["source_id"]))
    await asyncio.gather(*(check(r) for r in rows),return_exceptions=True)
)
    label: str=Field(min_length=1,max_length=160)
    url: str=Field(min_length=8,max_length=2048)
    priority: int=Field(default=100,ge=1,le=10000)
    approved: bool=False

def validate_public_url(url):
    try:
        u=urlsplit(url)
        if u.scheme not in ("http","https") or not u.hostname or u.username or u.password:
            raise ValueError("A valid HTTP(S) URL without embedded credentials is required")
        host=u.hostname.rstrip(".").lower()
        if host=="localhost" or host.endswith((".localhost",".local")): raise ValueError("Local hosts are blocked")
        try: ips={ipaddress.ip_address(host)}
        except ValueError:
            ips={ipaddress.ip_address(x[4][0]) for x in socket.getaddrinfo(host,u.port or (443 if u.scheme=="https" else 80),type=socket.SOCK_STREAM)}
        if not ips or any(not ip.is_global for ip in ips): raise ValueError("Private or reserved network addresses are blocked")
    except (ValueError,OSError,socket.gaierror) as e:
        raise HTTPException(422,detail=f"Unsafe or invalid source URL: {e}") from e

@router.post("/v1/matches/{match_id}/streams")
def add_stream(match_id:str,payload:StreamSourceInput,authorization:str|None=Header(default=None)):
    admin(authorization); validate_public_url(payload.url)
    with db_connect() as db:
        if not db.execute("SELECT 1 FROM matches WHERE id=?",(match_id,)).fetchone():
            raise HTTPException(404,"Match not found; create the match first")
        db.execute("""INSERT INTO stream_sources(match_id,source_id,label,url,priority,approved,enabled,health,updated_at)
        VALUES(?,?,?,?,?,?,1,'pending',?) ON CONFLICT(match_id,source_id) DO UPDATE SET
        label=excluded.label,url=excluded.url,priority=excluded.priority,approved=excluded.approved,
        enabled=1,health='pending',consecutive_failures=0,last_error=NULL,updated_at=excluded.updated_at""",
        (match_id,payload.source_id,payload.label,payload.url,payload.priority,int(payload.approved),now()))
    return {"ok":True,"match_id":match_id,"source_id":payload.source_id,"health":"pending"}

@router.get("/v1/matches/{match_id}/streams")
def viewer_streams(match_id:str):
    # Do not serve old health results: if the bot is offline or monitoring is
    # stale, the player must not be told that an unverified source is healthy.
    freshness_cutoff = datetime.now(timezone.utc).timestamp() - 180
    cutoff = datetime.fromtimestamp(freshness_cutoff, timezone.utc).isoformat()
    with db_connect() as db:
        match = db.execute("SELECT status FROM matches WHERE id=?",(match_id,)).fetchone()
        if not match: raise HTTPException(404,"Match not found")
        if match["status"] != "live":
            return {"match_id":match_id,"sources":[]}
        rows=db.execute("""SELECT source_id,label,url,priority,health,checked_at FROM stream_sources
        WHERE match_id=? AND approved=1 AND enabled=1 AND health='healthy'
          AND checked_at IS NOT NULL AND checked_at >= ?
        ORDER BY priority ASC,checked_at DESC LIMIT 10""",(match_id,cutoff)).fetchall()
    return {"match_id":match_id,"sources":[dict(r) for r in rows]}

class StreamSourceControl(BaseModel):
    enabled: bool | None = None
    approved: bool | None = None
    priority: int | None = Field(default=None, ge=1, le=10000)


@router.patch("/v1/matches/{match_id}/streams/{source_id}")
def control_stream(match_id: str, source_id: str, payload: StreamSourceControl,
                   authorization: str | None = Header(default=None)):
    admin(authorization)
    fields = []
    values = []
    for key in ("enabled", "approved", "priority"):
        value = getattr(payload, key)
        if value is not None:
            fields.append(f"{key}=?")
            values.append(int(value) if key in ("enabled", "approved") else value)
    if not fields:
        raise HTTPException(422, detail="At least one control field is required")
    values.extend([match_id, source_id])
    with db_connect() as db:
        cursor = db.execute(
            f"UPDATE stream_sources SET {','.join(fields)},updated_at=? WHERE match_id=? AND source_id=?",
            [*values[:-2], now(), *values[-2:]],
        )
        if cursor.rowcount == 0:
            raise HTTPException(404, detail="Stream source not found")
    return {"ok": True, "match_id": match_id, "source_id": source_id}



class PlaybackFeedbackInput(BaseModel):
    event: str = Field(pattern="^(started|stalled|failed|recovered)$")
    error_code: str = Field(default="", max_length=80)
    duration_ms: int | None = Field(default=None, ge=0, le=600000)


@router.post("/v1/matches/{match_id}/streams/{source_id}/playback-feedback")
def playback_feedback(match_id: str, source_id: str, payload: PlaybackFeedbackInput):
    """Accept bounded anonymous telemetry; a single viewer cannot disable a source."""
    stamp = now()
    with db_connect() as db:
        row = db.execute(
            "SELECT 1 FROM stream_sources WHERE match_id=? AND source_id=? AND enabled=1",
            (match_id, source_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, detail="Stream source not found")
        # One report per source/event per client-network window is not possible
        # without identity; aggregate only server-side and never alter health
        # from client feedback alone. Store a capped event trail for diagnostics.
        db.execute("""
            CREATE TABLE IF NOT EXISTS playback_feedback (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              match_id TEXT NOT NULL,
              source_id TEXT NOT NULL,
              event TEXT NOT NULL,
              error_code TEXT NOT NULL DEFAULT '',
              duration_ms INTEGER,
              created_at TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_playback_feedback_source
            ON playback_feedback(match_id,source_id,event,created_at)
        """)
        # Global per-source/event cooldown prevents an untrusted viewer from
        # flooding telemetry. Reports never directly change source health.
        previous = db.execute("""
            SELECT created_at FROM playback_feedback
            WHERE match_id=? AND source_id=? AND event=?
            ORDER BY id DESC LIMIT 1
        """, (match_id, source_id, payload.event)).fetchone()
        if previous:
            try:
                elapsed = (datetime.fromisoformat(stamp) -
                           datetime.fromisoformat(previous["created_at"])).total_seconds()
            except ValueError:
                elapsed = 999
            if elapsed < 5:
                return {"ok": True, "accepted": False, "reason": "cooldown"}
        db.execute("""
            INSERT INTO playback_feedback(match_id,source_id,event,error_code,duration_ms,created_at)
            VALUES(?,?,?,?,?,?)
        """, (match_id, source_id, payload.event, payload.error_code,
              payload.duration_ms, stamp))
        db.execute("""
            DELETE FROM playback_feedback
            WHERE id NOT IN (
              SELECT id FROM playback_feedback
              ORDER BY id DESC LIMIT 5000
            )
        """)
    return {"ok": True}


@router.get("/v1/matches/{match_id}/streams/admin")
def admin_streams(match_id:str,authorization:str|None=Header(default=None)):
    admin(authorization)
    with db_connect() as db:
        rows=db.execute("""SELECT source_id,label,url,priority,approved,enabled,health,consecutive_failures,checked_at,last_error
        FROM stream_sources WHERE match_id=? ORDER BY priority""",(match_id,)).fetchall()
    return {"match_id":match_id,"sources":[dict(r) for r in rows]}

async def probe_source(url):
    try:
        validate_public_url(url)
        async with httpx.AsyncClient(timeout=httpx.Timeout(8.0,connect=4.0),follow_redirects=False) as client:
            async with client.stream("GET",url,headers={"Range":"bytes=0-1023","User-Agent":"CRICFY-TV-Health/1.0"}) as response:
                return (True,"") if response.status_code in (200,206) else (False,f"http_{response.status_code}")
    except Exception as e: return False,type(e).__name__

async def check_live_sources():
    with db_connect() as db:
        rows=db.execute("""SELECT s.match_id,s.source_id,s.url FROM stream_sources s
        JOIN matches m ON m.id=s.match_id WHERE m.status='live' AND s.enabled=1 ORDER BY s.priority LIMIT 200""").fetchall()
    sem=asyncio.Semaphore(8)
    async def check(row):
        async with sem:
            ok,error=await probe_source(row["url"]); stamp=now()
            with db_connect() as db:
                old=db.execute("SELECT consecutive_failures FROM stream_sources WHERE match_id=? AND source_id=?",
                (row["match_id"],row["source_id"])).fetchone()
                if old is None: return
                failures=0 if ok else int(old["consecutive_failures"])+1
                health="healthy" if ok else ("unhealthy" if failures>=3 else "degraded")
                db.execute("""UPDATE stream_sources SET health=?,consecutive_failures=?,checked_at=?,last_error=?,updated_at=?
                WHERE match_id=? AND source_id=?""",(health,failures,stamp,error or None,stamp,row["match_id"],row["source_id"]))
    await asyncio.gather(*(check(r) for r in rows),return_exceptions=True)

"""AI-assisted, source-grounded sports team and tournament branding."""
from __future__ import annotations

import base64
import binascii
import json
import re
from difflib import SequenceMatcher
from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from .database import connect_sqlite
from .security import require_owner_access

router = APIRouter()


class BrandingResolveInput(BaseModel):
    match_id: str = Field(min_length=1, max_length=180)
    title: str = Field(min_length=1, max_length=240)
    sport: str = Field(min_length=1, max_length=80)
    team1_name: str = Field(min_length=1, max_length=120)
    team2_name: str = Field(min_length=1, max_length=120)


class BrandingApprovalInput(BaseModel):
    approved: bool


class ManualBrandingInput(BaseModel):
    asset: str = Field(pattern=r"^(team1|team2|tournament)$")
    image_url: str = Field(default="", max_length=2048)
    image_data: str = Field(default="", max_length=700000)


def _db():
    from pathlib import Path
    import os
    path = Path(os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3"))
    db = connect_sqlite(path, timeout=10)
    db.execute("""
        CREATE TABLE IF NOT EXISTS match_branding (
          match_id TEXT PRIMARY KEY,
          team1_name TEXT NOT NULL DEFAULT '',
          team1_logo_url TEXT NOT NULL DEFAULT '',
          team1_source TEXT NOT NULL DEFAULT '',
          team2_name TEXT NOT NULL DEFAULT '',
          team2_logo_url TEXT NOT NULL DEFAULT '',
          team2_source TEXT NOT NULL DEFAULT '',
          tournament_name TEXT NOT NULL DEFAULT '',
          tournament_logo_url TEXT NOT NULL DEFAULT '',
          tournament_source TEXT NOT NULL DEFAULT '',
          status TEXT NOT NULL DEFAULT 'approved' CHECK(status IN ('pending','approved','rejected')),
          source_title TEXT NOT NULL DEFAULT '',
          source_sport TEXT NOT NULL DEFAULT '',
          updated_at TEXT NOT NULL
        )
    """)
    columns = {row['name'] for row in db.execute('PRAGMA table_info(match_branding)').fetchall()}
    if 'source_title' not in columns:
        db.execute("ALTER TABLE match_branding ADD COLUMN source_title TEXT NOT NULL DEFAULT ''")
    if 'source_sport' not in columns:
        db.execute("ALTER TABLE match_branding ADD COLUMN source_sport TEXT NOT NULL DEFAULT ''")
    return db


def ensure_branding_schema(db_path=None):
    from pathlib import Path
    import os
    path = Path(db_path or os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3"))
    with connect_sqlite(path, timeout=10) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS match_branding (
              match_id TEXT PRIMARY KEY,
              team1_name TEXT NOT NULL DEFAULT '',
              team1_logo_url TEXT NOT NULL DEFAULT '',
              team1_source TEXT NOT NULL DEFAULT '',
              team2_name TEXT NOT NULL DEFAULT '',
              team2_logo_url TEXT NOT NULL DEFAULT '',
              team2_source TEXT NOT NULL DEFAULT '',
              tournament_name TEXT NOT NULL DEFAULT '',
              tournament_logo_url TEXT NOT NULL DEFAULT '',
              tournament_source TEXT NOT NULL DEFAULT '',
              status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),
              source_title TEXT NOT NULL DEFAULT '',
              source_sport TEXT NOT NULL DEFAULT '',
              updated_at TEXT NOT NULL
            )
        """)
        columns = {row["name"] for row in db.execute("PRAGMA table_info(match_branding)").fetchall()}
        if "source_title" not in columns:
            db.execute("ALTER TABLE match_branding ADD COLUMN source_title TEXT NOT NULL DEFAULT ''")
        if "source_sport" not in columns:
            db.execute("ALTER TABLE match_branding ADD COLUMN source_sport TEXT NOT NULL DEFAULT ''")
        db.execute("UPDATE match_branding SET status='approved' WHERE status='pending'")


def _ai_entities(title: str, sport: str) -> dict:
    from .ai_gateway import _enabled, _model, _provider_request, _extract_text
    import httpx
    import uuid
    if not _enabled():
        raise HTTPException(status_code=503, detail="Cricket Guru AI provider is not configured on the server")
    request_id = str(uuid.uuid4())
    prompt = (
        "Extract the two competing sports teams and the tournament/competition from this match. "
        "Return ONLY valid JSON with keys teams (exactly two objects with name, type, country), "
        "and tournament (object with name). Team type must be national, club, franchise, or unknown. "
        "Use null/empty strings when a name is not identifiable. Never invent teams or competitions. "
        "Match title: " + title + "\nSport: " + sport
    )
    payload = {
        "model": _model(),
        "instructions": "You are a sports entity name classifier. Do not guess. Output strict JSON only.",
        "input": prompt,
        "max_output_tokens": 350,
        "store": False,
    }
    try:
        url, headers, provider_payload = _provider_request(payload, request_id)
        with httpx.Client(timeout=httpx.Timeout(20.0, connect=5.0), follow_redirects=False) as client:
            response = client.post(url, headers=headers, json=provider_payload)
        if response.status_code != 200:
            raise HTTPException(status_code=503, detail="AI recognition provider is temporarily unavailable")
        answer = _extract_text(response.json())
        if not answer:
            raise ValueError("empty AI response")
        match = re.search(r"\{.*\}", answer, re.S)
        if not match:
            raise ValueError("AI response was not JSON")
        result = json.loads(match.group(0))
        teams = result.get("teams", [])
        if not isinstance(teams, list):
            teams = []
        cleaned = []
        for item in teams[:2]:
            if not isinstance(item, dict):
                continue
            cleaned.append({
                "name": str(item.get("name") or "")[:100].strip(),
                "type": str(item.get("type") or "unknown").lower(),
                "country": str(item.get("country") or "")[:100].strip(),
            })
        while len(cleaned) < 2:
            cleaned.append({"name": "", "type": "unknown", "country": ""})
        tournament = result.get("tournament") if isinstance(result.get("tournament"), dict) else {}
        return {
            "teams": cleaned,
            "tournament": {"name": str(tournament.get("name") or "")[:120].strip()},
            "model": _model(),
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail="AI could not reliably identify the teams and tournament") from exc


async def _wikidata_image(search_name: str, property_id: str) -> tuple[str, str]:
    if not search_name:
        return "", ""
    headers = {"User-Agent": "CricketGuru/1.0 (sports branding metadata; contact: support@cricketguru.app)"}
    async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=4.0), follow_redirects=False, headers=headers) as client:
        search = await client.get("https://www.wikidata.org/w/api.php", params={
            "action": "wbsearchentities", "search": search_name, "language": "en",
            "format": "json", "limit": "5",
        })
        search.raise_for_status()
        candidates = search.json().get("search", [])
        for candidate in candidates[:5]:
            entity_id = candidate.get("id")
            label = str(candidate.get("label") or "").strip()
            if not isinstance(entity_id, str) or not label:
                continue
            similarity = SequenceMatcher(None, search_name.casefold(), label.casefold()).ratio()
            if similarity < 0.76 and search_name.casefold() not in label.casefold():
                continue
            entity = await client.get("https://www.wikidata.org/w/api.php", params={
                "action": "wbgetentities", "ids": entity_id, "props": "claims",
                "format": "json",
            })
            entity.raise_for_status()
            claims = entity.json().get("entities", {}).get(entity_id, {}).get("claims", {})
            values = claims.get(property_id, [])
            filename = ""
            for claim in values:
                try:
                    filename = claim["mainsnak"]["datavalue"]["value"]
                    if isinstance(filename, str) and filename:
                        break
                except (KeyError, TypeError):
                    continue
            if not filename:
                continue
            commons = await client.get("https://commons.wikimedia.org/w/api.php", params={
                "action": "query", "titles": "File:" + filename,
                "prop": "imageinfo", "iiprop": "url", "iiurlwidth": "320",
                "format": "json",
            })
            commons.raise_for_status()
            pages = commons.json().get("query", {}).get("pages", {})
            for page in pages.values():
                info = (page.get("imageinfo") or [{}])[0]
                image_url = info.get("thumburl") or info.get("url") or ""
                if image_url.startswith("https://upload.wikimedia.org/"):
                    return image_url, "Wikimedia Commons / Wikidata"
    return "", ""


@router.post("/v1/branding/resolve")
async def resolve_match_branding(body: BrandingResolveInput, authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    with _db() as db:
        cached = db.execute("""
            SELECT * FROM match_branding
            WHERE match_id=? AND source_title=? AND source_sport=?
              AND team1_name=? AND team2_name=?
              AND status IN ('pending','approved')
        """, (body.match_id, body.title.strip(), body.sport.strip(),
              body.team1_name.strip(), body.team2_name.strip())).fetchone()
    if cached is not None:
        return {
            "ok": True, "status": cached["status"], "recognition": "AI",
            "cached": True,
            "teams": [
                {"name": cached["team1_name"], "type": "unknown", "country": "",
                 "image_url": cached["team1_logo_url"], "source": cached["team1_source"]},
                {"name": cached["team2_name"], "type": "unknown", "country": "",
                 "image_url": cached["team2_logo_url"], "source": cached["team2_source"]},
            ],
            "tournament": {"name": cached["tournament_name"],
                           "image_url": cached["tournament_logo_url"],
                           "source": cached["tournament_source"]},
            "message": "Previously verified AI suggestions were reused.",
        }
    try:
        parsed = _ai_entities(body.title, body.sport)
    except HTTPException:
        # Team logos are resolved from the explicit team names even when AI
        # tournament-name extraction is temporarily unavailable.
        parsed = {"tournament": {"name": ""}}
    teams = [
        {"name": body.team1_name.strip(), "type": "unknown", "country": ""},
        {"name": body.team2_name.strip(), "type": "unknown", "country": ""},
    ]
    results = []
    for team in teams:
        name = team["name"]
        image_url, source = "", ""
        if name:
            # Prefer a team crest/logo; fall back to a national flag when a crest is unavailable.
            for property_id in ("P94", "P154", "P41"):
                image_url, source = await _wikidata_image(name, property_id)
                if image_url:
                    break
        results.append({"name": name, "type": team["type"], "country": team["country"],
                        "image_url": image_url, "source": source})
    tournament_name = parsed["tournament"]["name"]
    tournament_url, tournament_source = await _wikidata_image(tournament_name, "P154") if tournament_name else ("", "")
    record = {
        "match_id": body.match_id,
        "team1_name": results[0]["name"], "team1_logo_url": results[0]["image_url"],
        "team1_source": results[0]["source"],
        "team2_name": results[1]["name"], "team2_logo_url": results[1]["image_url"],
        "team2_source": results[1]["source"],
        "tournament_name": tournament_name, "tournament_logo_url": tournament_url,
        "tournament_source": tournament_source, "status": "approved",
        "source_title": body.title.strip(), "source_sport": body.sport.strip(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    with _db() as db:
        db.execute("""
            INSERT INTO match_branding(
              match_id,team1_name,team1_logo_url,team1_source,team2_name,team2_logo_url,
              team2_source,tournament_name,tournament_logo_url,tournament_source,status,source_title,source_sport,updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(match_id) DO UPDATE SET
              team1_name=excluded.team1_name,
              team1_logo_url=CASE WHEN match_branding.team1_source='Manual upload' THEN match_branding.team1_logo_url ELSE excluded.team1_logo_url END,
              team1_source=CASE WHEN match_branding.team1_source='Manual upload' THEN match_branding.team1_source ELSE excluded.team1_source END,
              team2_name=excluded.team2_name,
              team2_logo_url=CASE WHEN match_branding.team2_source='Manual upload' THEN match_branding.team2_logo_url ELSE excluded.team2_logo_url END,
              team2_source=CASE WHEN match_branding.team2_source='Manual upload' THEN match_branding.team2_source ELSE excluded.team2_source END,
              tournament_name=excluded.tournament_name,
              tournament_logo_url=CASE WHEN match_branding.tournament_source='Manual upload' THEN match_branding.tournament_logo_url ELSE excluded.tournament_logo_url END,
              tournament_source=CASE WHEN match_branding.tournament_source='Manual upload' THEN match_branding.tournament_source ELSE excluded.tournament_source END,
              status='approved',
              source_title=excluded.source_title,source_sport=excluded.source_sport,updated_at=excluded.updated_at
        """, tuple(record[key] for key in (
            "match_id","team1_name","team1_logo_url","team1_source","team2_name","team2_logo_url",
            "team2_source","tournament_name","tournament_logo_url","tournament_source","status","source_title","source_sport","updated_at"
        )))
    return {"ok": True, "status": "approved", "recognition": "AI", "teams": results,
            "tournament": {"name": tournament_name, "image_url": tournament_url, "source": tournament_source},
            "message": "AI branding matched and is available automatically."}


@router.put("/v1/branding/{match_id}/manual")
def set_manual_match_branding(match_id: str, body: ManualBrandingInput,
                              authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    image_value = body.image_url.strip()
    if body.image_data:
        match = re.fullmatch(r"data:image/(jpeg|png|webp);base64,([A-Za-z0-9+/=]+)", body.image_data)
        if not match:
            raise HTTPException(status_code=400, detail="Use a JPG, PNG, or WebP image.")
        try:
            raw = base64.b64decode(match.group(2), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Invalid image data.") from exc
        if not raw or len(raw) > 512 * 1024:
            raise HTTPException(status_code=413, detail="Image must be 512 KB or smaller.")
        image_value = body.image_data
    elif image_value:
        from urllib.parse import urlparse
        parsed = urlparse(image_value)
        if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
            raise HTTPException(status_code=400, detail="Image URL must be a valid HTTPS link.")
    else:
        raise HTTPException(status_code=400, detail="Select an image or enter an image URL.")
    columns = {
        "team1": ("team1_logo_url", "team1_source"),
        "team2": ("team2_logo_url", "team2_source"),
        "tournament": ("tournament_logo_url", "tournament_source"),
    }
    url_column, source_column = columns[body.asset]
    with _db() as db:
        db.execute("""
            INSERT INTO match_branding(match_id, status, updated_at)
            VALUES(?, 'approved', ?)
            ON CONFLICT(match_id) DO NOTHING
        """, (match_id, datetime.now(timezone.utc).isoformat()))
        db.execute(
            f"UPDATE match_branding SET {url_column}=?, {source_column}='Manual upload', "
            "status='approved', updated_at=? WHERE match_id=?",
            (image_value, datetime.now(timezone.utc).isoformat(), match_id),
        )
    return {"ok": True, "match_id": match_id, "asset": body.asset, "manual": True}


@router.delete("/v1/branding/{match_id}/manual/{asset}")
def clear_manual_match_branding(match_id: str, asset: str,
                                authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    columns = {
        "team1": ("team1_logo_url", "team1_source"),
        "team2": ("team2_logo_url", "team2_source"),
        "tournament": ("tournament_logo_url", "tournament_source"),
    }
    if asset not in columns:
        raise HTTPException(status_code=400, detail="Unknown branding item.")
    url_column, source_column = columns[asset]
    with _db() as db:
        db.execute(
            f"UPDATE match_branding SET {url_column}='', {source_column}='', updated_at=? "
            "WHERE match_id=?",
            (datetime.now(timezone.utc).isoformat(), match_id),
        )
    return {"ok": True, "match_id": match_id, "asset": asset, "cleared": True}


@router.post("/v1/branding/{match_id}/approval")
def approve_match_branding(match_id: str, body: BrandingApprovalInput, authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    with _db() as db:
        row = db.execute("SELECT match_id FROM match_branding WHERE match_id=?", (match_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="No branding suggestion found for this match")
        status = "approved" if body.approved else "rejected"
        db.execute("UPDATE match_branding SET status=?,updated_at=? WHERE match_id=?",
                   (status, datetime.now(timezone.utc).isoformat(), match_id))
    return {"ok": True, "match_id": match_id, "status": status}


@router.get("/v1/branding/{match_id}")
def get_match_branding(match_id: str):
    with _db() as db:
        row = db.execute("""
            SELECT team1_name,team1_logo_url,team2_name,team2_logo_url,
                   tournament_name,tournament_logo_url,status
            FROM match_branding WHERE match_id=? AND status='approved'
        """, (match_id,)).fetchone()
    return {"branding": dict(row) if row else None}

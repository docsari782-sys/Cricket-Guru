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
          team1_license TEXT NOT NULL DEFAULT '',
          team1_attribution TEXT NOT NULL DEFAULT '',
          team1_source_page TEXT NOT NULL DEFAULT '',
          team1_restrictions TEXT NOT NULL DEFAULT '',
          team2_license TEXT NOT NULL DEFAULT '',
          team2_attribution TEXT NOT NULL DEFAULT '',
          team2_source_page TEXT NOT NULL DEFAULT '',
          team2_restrictions TEXT NOT NULL DEFAULT '',
          tournament_license TEXT NOT NULL DEFAULT '',
          tournament_attribution TEXT NOT NULL DEFAULT '',
          tournament_source_page TEXT NOT NULL DEFAULT '',
          tournament_restrictions TEXT NOT NULL DEFAULT '',
          updated_at TEXT NOT NULL
        )
    """)
    _ensure_branding_columns(db)
    # All previously pending suggestions were held only by the obsolete
    # Commons metadata gate. The user has confirmed authorization for these
    # sources, so release those existing records as well as new discoveries.
    db.execute("UPDATE match_branding SET status='approved' WHERE status='pending'")
    return db


def _ensure_branding_columns(db):
    """Apply additive-only branding metadata migrations for existing installations."""
    columns = {row["name"] for row in db.execute("PRAGMA table_info(match_branding)").fetchall()}
    additions = {
        "source_title": "TEXT NOT NULL DEFAULT ''",
        "source_sport": "TEXT NOT NULL DEFAULT ''",
        "team1_flag_url": "TEXT NOT NULL DEFAULT ''",
        "team2_flag_url": "TEXT NOT NULL DEFAULT ''",
        "team1_license": "TEXT NOT NULL DEFAULT ''",
        "team1_attribution": "TEXT NOT NULL DEFAULT ''",
        "team1_source_page": "TEXT NOT NULL DEFAULT ''",
        "team1_restrictions": "TEXT NOT NULL DEFAULT ''",
        "team2_license": "TEXT NOT NULL DEFAULT ''",
        "team2_attribution": "TEXT NOT NULL DEFAULT ''",
        "team2_source_page": "TEXT NOT NULL DEFAULT ''",
        "team2_restrictions": "TEXT NOT NULL DEFAULT ''",
        "tournament_license": "TEXT NOT NULL DEFAULT ''",
        "tournament_attribution": "TEXT NOT NULL DEFAULT ''",
        "tournament_source_page": "TEXT NOT NULL DEFAULT ''",
        "tournament_restrictions": "TEXT NOT NULL DEFAULT ''",
    }
    for name, declaration in additions.items():
        if name not in columns:
            db.execute(f"ALTER TABLE match_branding ADD COLUMN {name} {declaration}")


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
              team1_license TEXT NOT NULL DEFAULT '',
              team1_attribution TEXT NOT NULL DEFAULT '',
              team1_source_page TEXT NOT NULL DEFAULT '',
              team1_restrictions TEXT NOT NULL DEFAULT '',
              team2_license TEXT NOT NULL DEFAULT '',
              team2_attribution TEXT NOT NULL DEFAULT '',
              team2_source_page TEXT NOT NULL DEFAULT '',
              team2_restrictions TEXT NOT NULL DEFAULT '',
              tournament_license TEXT NOT NULL DEFAULT '',
              tournament_attribution TEXT NOT NULL DEFAULT '',
              tournament_source_page TEXT NOT NULL DEFAULT '',
              tournament_restrictions TEXT NOT NULL DEFAULT '',
              updated_at TEXT NOT NULL
            )
        """)
        _ensure_branding_columns(db)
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


def _normalise_entity_text(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()




_FOOTBALL_LOGO_CATALOG_BASE = "https://cdn.jsdelivr.net/gh/julianYaman/football-logos@main/catalog/v1"
_FOOTBALL_LOGO_META_CACHE: dict | None = None
_FOOTBALL_LOGO_COUNTRY_CACHE: dict[str, dict] = {}


async def _football_logos_asset(search_name: str, country_name: str) -> dict:
    """Resolve a football club crest from football-logos.cc's published catalog."""
    empty = {"image_url": "", "source": "", "license": "", "attribution": "",
             "source_page": "", "restrictions": ""}
    if not search_name or not country_name:
        return empty
    headers = {"User-Agent": "CricketGuru/1.0 (football club logo lookup)", "Accept": "application/json"}
    try:
        global _FOOTBALL_LOGO_META_CACHE
        async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=4.0),
                                     follow_redirects=False, headers=headers) as client:
            if _FOOTBALL_LOGO_META_CACHE is None:
                response = await client.get(f"{_FOOTBALL_LOGO_CATALOG_BASE}/meta.json")
                response.raise_for_status()
                _FOOTBALL_LOGO_META_CACHE = response.json()
            countries = _FOOTBALL_LOGO_META_CACHE.get("countries", [])
            wanted_country = _normalise_entity_text(country_name)
            country = next((item for item in countries if
                _normalise_entity_text(item.get("name", "")) == wanted_country or
                _normalise_entity_text(item.get("slug", "")) == wanted_country or
                str(item.get("iso2", "")).casefold() == country_name.casefold()), None)
            # Common competition-data country aliases.
            if country is None:
                aliases = {"uk": "england", "united kingdom": "england", "eng": "england",
                           "usa": "united states", "us": "united states", "south korea": "korea republic"}
                alias = aliases.get(wanted_country)
                if alias:
                    country = next((item for item in countries if
                        _normalise_entity_text(item.get("name", "")) == _normalise_entity_text(alias) or
                        _normalise_entity_text(item.get("slug", "")) == _normalise_entity_text(alias)), None)
            if country is None:
                return empty
            country_slug = str(country.get("slug", ""))
            if not re.fullmatch(r"[a-z0-9-]{1,80}", country_slug):
                return empty
            if country_slug not in _FOOTBALL_LOGO_COUNTRY_CACHE:
                response = await client.get(f"{_FOOTBALL_LOGO_CATALOG_BASE}/countries/{country_slug}.json")
                response.raise_for_status()
                payload = response.json()
                _FOOTBALL_LOGO_COUNTRY_CACHE[country_slug] = payload.get("country", {})
            record = _FOOTBALL_LOGO_COUNTRY_CACHE[country_slug]
            wanted = _normalise_entity_text(search_name)
            entries = []
            for slug, club in (record.get("clubs") or {}).items():
                entries.append(("club", slug, club))
            for slug, league in (record.get("leagues") or {}).items():
                entries.append(("league", slug, league))
            ranked = []
            for kind, slug, item in entries:
                name = str(item.get("name") or "").strip()
                if not name or not item.get("hash"):
                    continue
                candidate = _normalise_entity_text(name)
                score = SequenceMatcher(None, wanted, candidate).ratio()
                if wanted == candidate or wanted in candidate or candidate in wanted:
                    score = max(score, 0.94)
                ranked.append((score, kind, slug, item, name))
            ranked.sort(key=lambda row: row[0], reverse=True)
            if not ranked or ranked[0][0] < 0.90:
                return empty
            if len(ranked) > 1 and ranked[1][0] >= ranked[0][0] - 0.025:
                return empty
            score, kind, slug, item, display_name = ranked[0]
            if kind != "club" and "national team" not in display_name.casefold():
                return empty
            if not re.fullmatch(r"[a-z0-9-]{1,100}", slug):
                return empty
            image_hash = str(item.get("hash") or "")
            if not re.fullmatch(r"[a-f0-9]{8,64}", image_hash):
                return empty
            page = f"https://football-logos.cc/{country_slug}/{slug}/"
            return {
                "image_url": f"https://assets.football-logos.cc/logos/{country_slug}/512x512/{slug}.{image_hash}.png",
                "source": "football-logos.cc",
                "license": "Covered by Cricket Guru agreement (user-confirmed)",
                "attribution": "football-logos.cc",
                "source_page": page,
                "restrictions": "Club, league, and federation marks remain the property of their respective owners.",
            }
    except Exception:
        # Source outages must not block match creation or the existing fallback resolver.
        return empty
    return empty



async def _thesportsdb_asset(search_name: str, sport: str = "") -> dict:
    """Search TheSportsDB for team badge artwork only (never consume score/event data)."""
    empty = {"image_url": "", "source": "", "license": "", "attribution": "",
             "source_page": "", "restrictions": "", "country": ""}
    if not search_name:
        return empty
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(10.0, connect=4.0), follow_redirects=True,
            headers={"User-Agent": "CricketGuru/1.0 (team badge lookup)"}
        ) as client:
            response = await client.get(
                "https://www.thesportsdb.com/api/v1/json/123/searchteams.php",
                params={"t": search_name},
            )
            response.raise_for_status()
            teams = response.json().get("teams") or []
            wanted = _normalise_entity_text(search_name)
            ranked = []
            for team in teams:
                if not isinstance(team, dict):
                    continue
                team_sport = str(team.get("strSport") or "").casefold()
                sport_name = (sport or "").casefold()
                if sport_name and not any(x in sport_name for x in ("football", "soccer", "cricket")):
                    continue
                if team_sport and sport_name and not (
                    ("football" in sport_name or "soccer" in sport_name) and team_sport == "soccer"
                    or "cricket" in sport_name and team_sport == "cricket"
                ):
                    continue
                label = str(team.get("strTeam") or "").strip()
                image_url = str(team.get("strBadge") or "").strip()
                if not label:
                    continue
                score = SequenceMatcher(None, wanted, _normalise_entity_text(label)).ratio()
                if wanted == _normalise_entity_text(label):
                    score = 1.0
                ranked.append((score, team, label, image_url))
            ranked.sort(key=lambda row: row[0], reverse=True)
            if not ranked or ranked[0][0] < 0.88:
                return empty
            if len(ranked) > 1 and ranked[1][0] >= ranked[0][0] - 0.02:
                return empty
            _, team, label, image_url = ranked[0]
            has_badge = image_url.startswith("https://")
            return {
                "image_url": image_url if has_badge else "",
                "source": "TheSportsDB (logo only)" if has_badge else "",
                "license": "Covered by Cricket Guru agreement (user-confirmed)" if has_badge else "",
                "attribution": "", "source_page": "https://www.thesportsdb.com/",
                "restrictions": "", "country": str(team.get("strCountry") or "").strip(),
            }
    except Exception:
        return empty


async def _footylogos_asset(search_name: str) -> dict:
    """Resolve the current crest from the team's FootyLogos public logo page."""
    empty = {"image_url": "", "source": "", "license": "", "attribution": "",
             "source_page": "", "restrictions": "", "country": ""}
    if not search_name:
        return empty
    import unicodedata
    slug = unicodedata.normalize("NFKD", search_name).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", slug).strip("-").lower()
    if not slug:
        return empty
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(10.0, connect=4.0), follow_redirects=True,
            headers={"User-Agent": "CricketGuru/1.0 (football identity lookup)",
                     "Accept": "text/html,application/xhtml+xml"}
        ) as client:
            response = await client.get(f"https://www.footylogos.com/logos/{slug}")
            if response.status_code != 200:
                return empty
            page = response.text[:2_000_000]
            title_match = re.search(
                r"""<meta[^>]+property=["']og:title["'][^>]+content=["']([^"']+)""",
                page, re.I
            )
            if not title_match:
                title_match = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
            page_title = re.sub(r"<[^>]+>", " ", title_match.group(1) if title_match else "")
            page_title = re.sub(r"\s+", " ", page_title).strip()
            wanted = _normalise_entity_text(search_name)
            title_norm = _normalise_entity_text(page_title)
            if not title_norm or not (
                wanted in title_norm or title_norm.startswith(wanted)
                or SequenceMatcher(None, wanted, title_norm).ratio() >= 0.82
            ):
                return empty
            image_match = re.search(
                r"""<meta[^>]+(?:property|name)=["'](?:og:image|twitter:image)["'][^>]+content=["']([^"']+)""",
                page, re.I
            )
            if not image_match:
                image_match = re.search(
                    r"""<meta[^>]+content=["']([^"']+)["'][^>]+(?:property|name)=["'](?:og:image|twitter:image)["']""",
                    page, re.I
                )
            image_url = (image_match.group(1).replace("&amp;", "&").strip()
                         if image_match else "")
            if not image_url.startswith("https://"):
                return empty
            return {
                "image_url": image_url, "source": "FootyLogos.com",
                "license": "Covered by Cricket Guru agreement (user-confirmed)",
                "attribution": "", "source_page": f"https://www.footylogos.com/logos/{slug}",
                "restrictions": "", "country": "",
            }
    except Exception:
        return empty

def _has_relevant_team_description(description: str, sport: str) -> bool:
    text = (description or "").casefold()
    if not any(word in text for word in ("team", "club", "franchise", "national side")):
        return False
    sport_name = (sport or "").casefold()
    if "cricket" in sport_name:
        return "cricket" in text
    if "football" in sport_name or "soccer" in sport_name:
        return "football" in text or "soccer" in text
    return True

def _has_sport_team_claims(claims: dict, sport: str) -> bool:
    """Use structured Wikidata facts when its human-written description is sparse."""
    sport_name = (sport or "").casefold()
    accepted_sport_ids = {"Q5375"} if "cricket" in sport_name else set()
    accepted_class_ids = {"Q86255944"} if "cricket" in sport_name else set()
    for property_id, accepted_ids in (("P641", accepted_sport_ids), ("P31", accepted_class_ids)):
        for claim in claims.get(property_id, []):
            try:
                entity_id = claim["mainsnak"]["datavalue"]["value"]["id"]
                if entity_id in accepted_ids:
                    return True
            except (KeyError, TypeError):
                continue
    return False


def _commons_metadata_asset(page: dict) -> dict:
    info = (page.get("imageinfo") or [{}])[0]
    image_url = info.get("thumburl") or info.get("url") or ""
    if not image_url.startswith("https://upload.wikimedia.org/"):
        return {}
    metadata = info.get("extmetadata") or {}
    def meta(key: str) -> str:
        item = metadata.get(key) or {}
        return re.sub(r"<[^>]*>", "", str(item.get("value") or "")).strip()
    # Image discovery must not fail just because Commons omits license fields.
    # Keep all available provenance metadata for admin review and attribution.
    license_name = meta("LicenseShortName")
    license_url = meta("LicenseUrl")
    usage_terms = meta("UsageTerms")
    attribution = meta("Attribution") or meta("Artist") or meta("Credit")
    attribution_required = meta("AttributionRequired").casefold() == "true"
    license_display = license_name + (f" ({license_url})" if license_url else "")
    if not license_display:
        license_display = usage_terms
    # Cricket Guru has user-confirmed authorization to use Wikimedia/Wikidata
    # sources. Preserve per-file metadata for attribution, but do not block
    # publication solely because Commons extmetadata is incomplete.
    review_required = False
    return {
        "image_url": image_url, "source": "Wikimedia Commons",
        "license": license_display,
        "attribution": attribution,
        "source_page": str(page.get("canonicalurl") or f"https://commons.wikimedia.org/wiki/{page.get('title', '')}"),
        "restrictions": meta("Restrictions"),
        "review_required": review_required,
    }


def _asset_requires_manual_review(asset: dict | None) -> bool:
    if not asset or not asset.get("image_url"):
        return False
    return bool(asset.get("review_required"))


async def _wikidata_asset(search_name: str, property_ids: tuple[str, ...],
                          sport: str = "", team_type: str = "unknown",
                          require_team: bool = True) -> dict:
    """Resolve a strongly matching team entity and its image; preserve license metadata without gating discovery."""
    empty = {"image_url": "", "source": "", "license": "", "attribution": "",
             "source_page": "", "restrictions": ""}
    if not search_name:
        return empty
    headers = {"User-Agent": "CricketGuru/1.0 (team logo lookup)"}
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(12.0, connect=4.0), follow_redirects=False, headers=headers
    ) as client:
        search = await client.get("https://www.wikidata.org/w/api.php", params={
            "action": "wbsearchentities",
            "search": f"{search_name} {sport} team".strip() if require_team else search_name,
            "language": "en", "format": "json", "limit": "8",
        })
        search.raise_for_status()
        candidates = search.json().get("search", [])
        wanted = _normalise_entity_text(search_name)
        verified_team_entity = False
        for candidate in candidates[:8]:
            entity_id = candidate.get("id")
            label = str(candidate.get("label") or "").strip()
            description = str(candidate.get("description") or "").strip()
            if not isinstance(entity_id, str) or not label:
                continue
            label_norm = _normalise_entity_text(label)
            similarity = SequenceMatcher(None, wanted, label_norm).ratio()
            if similarity < 0.76 and wanted not in label_norm and label_norm not in wanted:
                continue
            entity = await client.get("https://www.wikidata.org/w/api.php", params={
                "action": "wbgetentities", "ids": entity_id, "props": "claims|descriptions",
                "languages": "en", "format": "json",
            })
            entity.raise_for_status()
            record = entity.json().get("entities", {}).get(entity_id, {})
            entity_description = str((record.get("descriptions") or {}).get("en", {}).get("value") or description)
            claims = record.get("claims", {})
            if require_team and not (
                _has_relevant_team_description(entity_description, sport)
                or _has_sport_team_claims(claims, sport)
            ):
                continue
            if require_team:
                verified_team_entity = True
            for property_id in property_ids:
                filename = ""
                for claim in claims.get(property_id, []):
                    try:
                        value = claim["mainsnak"]["datavalue"]["value"]
                        if isinstance(value, str) and value.strip():
                            filename = value.strip()
                            break
                    except (KeyError, TypeError):
                        continue
                if not filename:
                    continue
                commons = await client.get("https://commons.wikimedia.org/w/api.php", params={
                    "action": "query", "titles": "File:" + filename,
                    "prop": "imageinfo", "inprop": "url", "iiprop": "url|extmetadata",
                    "iiurlwidth": "320", "format": "json",
                })
                commons.raise_for_status()
                pages = commons.json().get("query", {}).get("pages", {})
                for page in pages.values():
                    asset = _commons_metadata_asset(page)
                    if asset:
                        asset["source"] = "Wikimedia Commons / Wikidata"
                        return asset

        # Never search Commons until Wikidata has positively identified a
        # matching team entity. This prevents country/place entities from
        # returning unrelated images for a team name.
        if require_team and not verified_team_entity:
            return empty

        # Some verified teams have Commons logo files but no logo/crest
        # statement in Wikidata. Search Commons directly as a fallback, then
        # accept only filenames clearly identifying a logo, crest, or emblem.
        query = await client.get("https://commons.wikimedia.org/w/api.php", params={
            "action": "query", "list": "search",
            "srsearch": f'{search_name} {sport} (logo OR crest OR emblem)',
            "srnamespace": "6", "srlimit": "20", "format": "json",
        })
        query.raise_for_status()
        candidates = query.json().get("query", {}).get("search", [])
        for candidate in candidates:
            title = str(candidate.get("title") or "")
            title_norm = _normalise_entity_text(title)
            team_tokens = _normalise_entity_text(search_name).split()
            sport_tokens = _normalise_entity_text(sport).split()
            if (
                not team_tokens
                or not all(token in title_norm.split() for token in team_tokens)
                or (sport_tokens and not any(token in title_norm.split() for token in sport_tokens))
                or not any(word in title_norm.split() for word in ("logo", "crest", "emblem"))
            ):
                continue
            file_result = await client.get("https://commons.wikimedia.org/w/api.php", params={
                "action": "query", "titles": title,
                "prop": "imageinfo", "inprop": "url",
                "iiprop": "url|extmetadata", "iiurlwidth": "320", "format": "json",
            })
            file_result.raise_for_status()
            pages = file_result.json().get("query", {}).get("pages", {})
            for page in pages.values():
                asset = _commons_metadata_asset(page)
                if asset:
                    asset["source"] = "Wikimedia Commons direct search"
                    return asset
    return empty

@router.post("/v1/branding/resolve")
async def resolve_match_branding(body: BrandingResolveInput, authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    with _db() as db:
        cached = db.execute("""
            SELECT * FROM match_branding
            WHERE match_id=? AND source_title=? AND source_sport=?
              AND team1_name=? AND team2_name=?
              AND team1_logo_url<>'' AND team2_logo_url<>''
              AND team1_flag_url<>'' AND team2_flag_url<>''
              AND status IN ('pending','approved')
        """, (body.match_id, body.title.strip(), body.sport.strip(),
              body.team1_name.strip(), body.team2_name.strip())).fetchone()
    if cached is not None:
        return {
            "ok": True, "status": cached["status"], "recognition": "AI",
            "cached": True,
            "teams": [
                {"name": cached["team1_name"], "type": "unknown", "country": "",
                 "image_url": cached["team1_logo_url"], "flag_url": cached["team1_flag_url"], "source": cached["team1_source"],
                 "license": cached["team1_license"], "attribution": cached["team1_attribution"],
                 "source_page": cached["team1_source_page"], "restrictions": cached["team1_restrictions"]},
                {"name": cached["team2_name"], "type": "unknown", "country": "",
                 "image_url": cached["team2_logo_url"], "flag_url": cached["team2_flag_url"], "source": cached["team2_source"],
                 "license": cached["team2_license"], "attribution": cached["team2_attribution"],
                 "source_page": cached["team2_source_page"], "restrictions": cached["team2_restrictions"]},
            ],
            "tournament": {"name": cached["tournament_name"],
                           "image_url": cached["tournament_logo_url"],
                           "source": cached["tournament_source"],
                           "license": cached["tournament_license"],
                           "attribution": cached["tournament_attribution"],
                           "source_page": cached["tournament_source_page"],
                           "restrictions": cached["tournament_restrictions"]},
            "message": "Previously verified AI suggestions were reused.",
        }
    try:
        parsed = _ai_entities(body.title, body.sport)
    except HTTPException:
        # Team logos are resolved from the explicit team names even when AI
        # tournament-name extraction is temporarily unavailable.
        parsed = {"tournament": {"name": ""}}
    extracted_teams = parsed.get("teams", []) if isinstance(parsed, dict) else []
    results = []
    for name in (body.team1_name.strip(), body.team2_name.strip()):
        extracted = {}
        best_score = 0.0
        for candidate in extracted_teams:
            if not isinstance(candidate, dict):
                continue
            candidate_name = str(candidate.get("name") or "").strip()
            score = SequenceMatcher(
                None, _normalise_entity_text(name), _normalise_entity_text(candidate_name)
            ).ratio()
            if _normalise_entity_text(name) and (
                _normalise_entity_text(name) in _normalise_entity_text(candidate_name)
                or _normalise_entity_text(candidate_name) in _normalise_entity_text(name)
            ):
                score = max(score, 0.85)
            if score > best_score:
                best_score, extracted = score, candidate
        if best_score < 0.70:
            extracted = {}
        team_type = str(extracted.get("type") or "unknown").lower()
        if team_type not in {"national", "club", "franchise", "unknown"}:
            team_type = "unknown"
        country = str(extracted.get("country") or "")[:100]
        properties = ("P154", "P94")
        asset = {}
        sportsdb_asset = await _thesportsdb_asset(name, body.sport) if name else {}
        if not country:
            country = str(sportsdb_asset.get("country") or "")[:100]
        is_football = any(token in body.sport.casefold() for token in ("football", "soccer"))
        if name and is_football:
            asset = await _footylogos_asset(name)
            if not asset.get("image_url"):
                asset = await _football_logos_asset(name, country)
        if not asset.get("image_url") and sportsdb_asset.get("image_url"):
            asset = sportsdb_asset
        if not asset.get("image_url"):
            try:
                asset = await _wikidata_asset(
                    name, properties, body.sport, team_type, require_team=True
                ) if name else {}
            except Exception:
                # External metadata outages must never prevent an administrator from saving a match.
                asset = {}
        flag_asset = {}
        if country:
            try:
                flag_asset = await _wikidata_asset(
                    country, ("P41",), require_team=False
                )
            except Exception:
                flag_asset = {}
        results.append({
            "name": name, "type": team_type, "country": country,
            "flag_url": flag_asset.get("image_url", ""),
            "flag_review_required": _asset_requires_manual_review(flag_asset),
            "image_url": asset.get("image_url", ""), "source": asset.get("source", ""),
            "license": asset.get("license", ""), "attribution": asset.get("attribution", ""),
            "source_page": asset.get("source_page", ""), "restrictions": asset.get("restrictions", ""),
            "review_required": _asset_requires_manual_review(asset),
        })
    tournament_name = str((parsed.get("tournament") or {}).get("name") or "") if isinstance(parsed, dict) else ""
    try:
        tournament_asset = await _wikidata_asset(
            tournament_name, ("P154",), require_team=False
        ) if tournament_name else {}
    except Exception:
        tournament_asset = {}
    review_required = any(
        item.get("review_required") or item.get("flag_review_required")
        for item in results
    ) or _asset_requires_manual_review(tournament_asset)
    branding_status = "pending" if review_required else "approved"
    record = {
        "match_id": body.match_id,
        "team1_name": results[0]["name"], "team1_logo_url": results[0]["image_url"],
        "team1_flag_url": results[0].get("flag_url", ""),
        "team1_source": results[0]["source"], "team1_license": results[0]["license"],
        "team1_attribution": results[0]["attribution"], "team1_source_page": results[0]["source_page"],
        "team1_restrictions": results[0]["restrictions"],
        "team2_name": results[1]["name"], "team2_logo_url": results[1]["image_url"],
        "team2_flag_url": results[1].get("flag_url", ""),
        "team2_source": results[1]["source"], "team2_license": results[1]["license"],
        "team2_attribution": results[1]["attribution"], "team2_source_page": results[1]["source_page"],
        "team2_restrictions": results[1]["restrictions"],
        "tournament_name": tournament_name, "tournament_logo_url": tournament_asset.get("image_url", ""),
        "tournament_source": tournament_asset.get("source", ""),
        "tournament_license": tournament_asset.get("license", ""),
        "tournament_attribution": tournament_asset.get("attribution", ""),
        "tournament_source_page": tournament_asset.get("source_page", ""),
        "tournament_restrictions": tournament_asset.get("restrictions", ""),
        "status": branding_status, "source_title": body.title.strip(), "source_sport": body.sport.strip(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    columns = tuple(record.keys())
    placeholders = ",".join("?" for _ in columns)
    updates = []
    for key in columns:
        if key in {"match_id", "updated_at"}:
            continue
        if key.startswith(("team1_", "team2_", "tournament_")) and key not in {
            "team1_name", "team2_name", "tournament_name"
        }:
            source_column = key.split("_", 1)[0] + "_source"
            updates.append(
                f"{key}=CASE WHEN match_branding.{source_column}='Manual upload' "
                f"THEN match_branding.{key} ELSE excluded.{key} END"
            )
        else:
            updates.append(f"{key}=excluded.{key}")
    with _db() as db:
        db.execute(
            f"INSERT INTO match_branding({','.join(columns)}) VALUES({placeholders}) "
            f"ON CONFLICT(match_id) DO UPDATE SET {','.join(updates)}",
            tuple(record[key] for key in columns),
        )
    return {
        "ok": True, "status": branding_status, "recognition": "FootyLogos.com + football-logos.cc + TheSportsDB (logo only) + Wikidata + Wikimedia Commons",
        "teams": results,
        "tournament": {
            "name": tournament_name, "image_url": tournament_asset.get("image_url", ""),
            "source": tournament_asset.get("source", ""), "license": tournament_asset.get("license", ""),
            "attribution": tournament_asset.get("attribution", ""),
            "source_page": tournament_asset.get("source_page", ""),
            "restrictions": tournament_asset.get("restrictions", ""),
        },
        "message": "Team logos and flags are added automatically from the configured authorized sources when team names are entered; no manual credit or approval step is required.",
    }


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
            SELECT team1_name,team1_logo_url,team1_flag_url,team1_source,team1_license,team1_attribution,team1_source_page,team1_restrictions,
                   team2_name,team2_logo_url,team2_flag_url,team2_source,team2_license,team2_attribution,team2_source_page,team2_restrictions,
                   tournament_name,tournament_logo_url,tournament_source,tournament_license,tournament_attribution,
                   tournament_source_page,tournament_restrictions,status
            FROM match_branding WHERE match_id=? AND status='approved'
        """, (match_id,)).fetchone()
    return {"branding": dict(row) if row else None}

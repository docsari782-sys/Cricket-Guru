"""Direct, allow-listed logo discovery from Cricket Guru's authorized sports sites.

Only team-profile or team-logo search results from the configured publisher
allowlist are considered. Results are cached by the existing branding table;
the search-provider credentials remain server-side.
"""
from __future__ import annotations

import os
import re
from urllib.parse import urljoin, urlsplit

import httpx

from .streams import validate_public_url

AUTHORIZED_SPORTS_SITES = (
    "espncricinfo.com",
    "cricbuzz.com",
    "espn.com",
    "goal.com",
    "skysports.com",
    "prothomalo.com",
)
SERPER_URL = "https://google.serper.dev/search"
TAVILY_URL = "https://api.tavily.com/search"
TIMEOUT = httpx.Timeout(8.0, connect=4.0)
MAX_HTML_BYTES = 1_000_000


def _allowed_site(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    for domain in AUTHORIZED_SPORTS_SITES:
        if host == domain or host.endswith("." + domain):
            return domain
    return ""


def _team_terms(name: str) -> set[str]:
    ignored = {"fc", "sc", "club", "team", "the", "women", "men"}
    return {part for part in re.findall(r"[a-z0-9]+", name.casefold())
            if len(part) > 1 and part not in ignored}


def _identity_matches(name: str, title: str, snippet: str) -> bool:
    terms = _team_terms(name)
    if not terms:
        return False
    haystack = set(re.findall(r"[a-z0-9]+", f"{title} {snippet}".casefold()))
    return len(terms & haystack) >= max(1, (len(terms) + 1) // 2)


def _extract_image(html: str, page_url: str) -> str:
    patterns = (
        r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\']',
        r'<link[^>]+rel=["\']image_src["\'][^>]+href=["\']([^"\']+)["\']',
    )
    for pattern in patterns:
        match = re.search(pattern, html, re.IGNORECASE)
        if not match:
            continue
        image_url = urljoin(page_url, match.group(1).strip())
        parsed = urlsplit(image_url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            continue
        try:
            validate_public_url(image_url)
        except Exception:
            continue
        return image_url[:2048]
    return ""


async def _search(client: httpx.AsyncClient, query: str) -> list[dict]:
    serper = os.getenv("CRICKET_GURU_SERPER_API_KEY", "").strip()
    tavily = os.getenv("CRICKET_GURU_TAVILY_API_KEY", "").strip()
    if serper:
        try:
            response = await client.post(
                SERPER_URL,
                json={"q": query[:500], "gl": "bd", "num": 10},
                headers={"X-API-KEY": serper, "Accept": "application/json"},
            )
            if response.status_code == 200 and len(response.content) <= 256_000:
                payload = response.json()
                rows = payload.get("organic", []) if isinstance(payload, dict) else []
                if rows:
                    return [{"title": row.get("title", ""), "url": row.get("link", ""),
                             "snippet": row.get("snippet", "")}
                            for row in rows if isinstance(row, dict)]
        except (httpx.HTTPError, ValueError):
            pass
    if tavily:
        try:
            response = await client.post(
                TAVILY_URL,
                json={"query": query[:500], "topic": "general", "search_depth": "basic",
                      "max_results": 10, "include_domains": list(AUTHORIZED_SPORTS_SITES),
                      "include_domains_mode": "prefer", "include_raw_content": False,
                      "include_answer": False},
                headers={"Authorization": f"Bearer {tavily}", "Accept": "application/json"},
            )
            if response.status_code == 200 and len(response.content) <= 256_000:
                payload = response.json()
                rows = payload.get("results", []) if isinstance(payload, dict) else []
                return [{"title": row.get("title", ""), "url": row.get("url", ""),
                         "snippet": row.get("content", "")}
                        for row in rows if isinstance(row, dict)]
        except (httpx.HTTPError, ValueError):
            pass
    return []


async def find_authorized_site_team_logo(team_name: str, sport: str) -> dict:
    """Return a strong team-name match and its publisher page's declared image."""
    empty = {"image_url": "", "source": "", "license": "", "attribution": "",
             "source_page": "", "restrictions": ""}
    if not team_name.strip():
        return empty
    query = f'"{team_name.strip()}" {sport.strip()} team official logo crest'
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False,
                                     trust_env=False, headers={
                                         "User-Agent": "CricketGuru/1.0 (+authorized sports metadata lookup)",
                                         "Accept": "text/html,application/xhtml+xml",
                                     }) as client:
            results = await _search(client, query)
            for item in results[:10]:
                page_url = str(item.get("url") or "").strip()
                site = _allowed_site(page_url)
                if not site or not _identity_matches(
                    team_name, str(item.get("title") or ""), str(item.get("snippet") or "")
                ):
                    continue
                try:
                    validate_public_url(page_url)
                    response = await client.get(page_url)
                except Exception:
                    continue
                if response.status_code != 200 or len(response.content) > MAX_HTML_BYTES:
                    continue
                content_type = response.headers.get("content-type", "").lower()
                if "html" not in content_type:
                    continue
                try:
                    html = response.content.decode(response.encoding or "utf-8", errors="replace")
                except Exception:
                    continue
                image_url = _extract_image(html, page_url)
                if not image_url:
                    continue
                return {
                    "image_url": image_url,
                    "source": f"Authorized sports website: {site}",
                    "license": "",
                    "attribution": site,
                    "source_page": page_url,
                    "restrictions": "",
                }
    except (httpx.HTTPError, ValueError):
        return empty
    return empty

"""Read-only extraction of cricket fixture candidates from TodayMatchPrediction.

This source is a secondary discovery signal only. Its displayed date/time has no
explicit timezone, so candidates are deliberately not converted to scheduled_at
and must be corroborated by a timezone-explicit source before ingestion.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

ALLOWED_HOSTS = {"todaymatchprediction.com", "www.todaymatchprediction.com"}
MAX_HTML_BYTES = 2 * 1024 * 1024
MATCH_PATH_RE = re.compile(r"^/game-tips/cricket/(\\d+)/([^/]+)$", re.IGNORECASE)
DATE_TIME_RE = re.compile(
    r"\\b((?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\\s*"
    r"\\d{1,2}-\\d{1,2})\\s+(\\d{1,2}:\\d{2})\\b",
    re.IGNORECASE,
)


class _CricketAnchorParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[dict] = []
        self.current: dict | None = None
        self.depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.lower() == "a" and self.current is None:
            href = dict(attrs).get("href", "")
            if isinstance(href, str) and "/game-tips/cricket/" in href.lower():
                self.current = {"href": href, "text": []}
                self.depth = 1
        elif self.current is not None and tag.lower() not in {
            "area", "base", "br", "col", "embed", "hr", "img", "input",
            "link", "meta", "param", "source", "track", "wbr",
        }:
            self.depth += 1

    def handle_startendtag(self, tag: str, attrs) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, data: str) -> None:
        if self.current is not None:
            self.current["text"].append(data)

    def handle_endtag(self, tag: str) -> None:
        if self.current is None:
            return
        if tag.lower() == "a" and self.depth == 1:
            self.links.append(self.current)
            self.current = None
            self.depth = 0
        elif self.depth > 1:
            self.depth -= 1


def _team_name(slug: str) -> str:
    return " ".join(slug.replace("-", " ").split()).strip()


def extract_todaymatchprediction_candidates(html: str, source_url: str) -> list[dict]:
    """Extract match identity/date labels only; never import predictions or odds."""
    parts = urlsplit(source_url)
    if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS:
        raise ValueError("untrusted_todaymatchprediction_source_url")
    if not isinstance(html, str) or len(html.encode("utf-8")) > MAX_HTML_BYTES:
        raise ValueError("todaymatchprediction_response_too_large")

    parser = _CricketAnchorParser()
    parser.feed(html)
    results: list[dict] = []
    seen: set[str] = set()
    for link in parser.links:
        href = link["href"]
        resolved = href if href.startswith("https://") else (
            f"https://{parts.hostname}" + (href if href.startswith("/") else "/" + href)
        )
        target = urlsplit(resolved)
        if target.scheme != "https" or target.hostname not in ALLOWED_HOSTS:
            continue
        match = MATCH_PATH_RE.fullmatch(target.path)
        if not match:
            continue
        external_id, raw_slug = match.groups()
        slug = unquote(raw_slug).removesuffix(".html")
        if "---" in slug:
            teams_slug, competition_slug = slug.split("---", 1)
        else:
            teams_slug, competition_slug = slug, ""
        pair = re.split(r"-vs-", teams_slug, maxsplit=1, flags=re.IGNORECASE)
        if len(pair) != 2:
            continue
        home, away = (_team_name(value) for value in pair)
        if not home or not away or home.lower() in {"tba", "tbc"} or away.lower() in {"tba", "tbc"}:
            continue
        anchor_text = " ".join(" ".join(link["text"]).split())
        date_time = DATE_TIME_RE.search(anchor_text)
        if not date_time:
            continue
        candidate_id = f"todaymatchprediction:{external_id}"
        if candidate_id in seen:
            continue
        seen.add(candidate_id)
        results.append({
            "id": candidate_id,
            "sport": "cricket",
            "home_team": home,
            "away_team": away,
            "competition": _team_name(competition_slug)[:160],
            "date_label": date_time.group(1).strip(),
            "time_label": date_time.group(2),
            "source_url": resolved,
            "source_status": "upcoming_candidate",
            "timezone_confirmed": False,
            "ingestion_eligible": False,
        })
    return results

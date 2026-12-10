"""CricketWorld HTML structured-data extractor (prototype; no network side effects)."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit


class _JsonLdParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self._inside = False
        self._parts = []
        self.documents = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "script" and dict(attrs).get("type", "").lower() == "application/ld+json":
            self._inside = True
            self._parts = []

    def handle_data(self, data):
        if self._inside:
            self._parts.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "script" and self._inside:
            raw = "".join(self._parts).strip()
            if raw:
                try:
                    self.documents.append(json.loads(raw))
                except (ValueError, TypeError):
                    pass
            self._inside = False
            self._parts = []


def _walk(value):
    if isinstance(value, dict):
        yield value
        graph = value.get("@graph")
        if isinstance(graph, list):
            for item in graph:
                yield from _walk(item)
        for key in ("itemListElement", "mainEntity", "mainEntityOfPage", "item", "itemOffered", "subjectOf"):
            nested = value.get(key)
            if isinstance(nested, (dict, list)):
                yield from _walk(nested)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


def _name(value):
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        name = value.get("name")
        return name.strip() if isinstance(name, str) else ""
    if isinstance(value, list):
        for item in value:
            name = _name(item)
            if name:
                return name
    return ""


def _team_names(item):
    competitors = item.get("competitor") or item.get("competitors") or []
    if isinstance(competitors, dict):
        competitors = [competitors]
    names = [_name(value) for value in competitors]
    names = [name for name in names if name]
    if len(names) == 2:
        return names
    home = _name(item.get("homeTeam"))
    away = _name(item.get("awayTeam"))
    return [home, away] if home and away else []


def _stable_event_id(names, scheduled, title, competition, event_url, source_url):
    # A page URL is not a per-event identifier: hashing the event facts keeps
    # multiple events on one page distinct and stable across source pages.
    if event_url and event_url != source_url:
        return event_url
    identity = json.dumps(
        [sorted(name.casefold() for name in names), scheduled,
         str(title or "").strip(), str(competition or "").strip()],
        ensure_ascii=False, separators=(",", ":"),
    )
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _event_status(value):
    raw = str(value or "").rsplit("/", 1)[-1].lower()
    if raw in {"eventscheduled", "scheduled"}:
        return "upcoming"
    if raw in {"eventinprogress", "inprogress", "live"}:
        return "live"
    # Completed, cancelled, postponed-with-unknown-date and unknown statuses
    # are intentionally not ingested as active fixtures.
    return None


def extract_cricketworld_events(html: str, source_url: str, now: datetime | None = None) -> list[dict]:
    """Extract only explicit SportsEvent JSON-LD; never guess from free-form text."""
    parsed_source = urlsplit(source_url)
    if parsed_source.scheme != "https" or parsed_source.hostname not in {"cricketworld.com", "www.cricketworld.com"}:
        raise ValueError("untrusted_cricketworld_source_url")
    parser = _JsonLdParser()
    parser.feed(html[:2 * 1024 * 1024])
    results, seen = [], set()
    for document in parser.documents:
        for item in _walk(document):
            types = item.get("@type", [])
            if isinstance(types, str):
                types = [types]
            if not any(str(t).lower().rsplit("/", 1)[-1] in {"sportsevent", "cricketmatch"} for t in types):
                continue
            names = _team_names(item)
            if len(names) != 2:
                continue
            status = _event_status(item.get("eventStatus"))
            if status is None:
                continue
            start = item.get("startDate")
            if not isinstance(start, str):
                continue
            try:
                parsed_start = datetime.fromisoformat(start.replace("Z", "+00:00"))
                if parsed_start.tzinfo is None or parsed_start.utcoffset() is None:
                    continue
                scheduled = parsed_start.isoformat(timespec="seconds").replace("+00:00", "Z")
            except ValueError:
                continue
            event_url = item.get("url")
            if isinstance(event_url, dict):
                event_url = event_url.get("@id") or event_url.get("url")
            if isinstance(event_url, str):
                event_url = urljoin(source_url, event_url)
            else:
                event_url = source_url
            parts = urlsplit(event_url)
            if parts.scheme != "https" or parts.hostname not in {"cricketworld.com", "www.cricketworld.com"}:
                continue
            location = item.get("location")
            venue = _name(location)
            competition = _name(item.get("superEvent")) or _name(item.get("organizer"))
            title = item.get("name")
            external_id = item.get("@id") or item.get("identifier")
            if isinstance(external_id, dict):
                external_id = external_id.get("value") or external_id.get("@id")
            if isinstance(external_id, str):
                external_id = external_id.strip()
            else:
                external_id = ""
            if not external_id:
                external_id = _stable_event_id(names, scheduled, title, competition, event_url, source_url)
            if not re.fullmatch(r"[A-Za-z0-9._:/#?=&%-]{1,160}", external_id):
                external_id = hashlib.sha256(external_id.encode("utf-8")).hexdigest()
            if external_id in seen:
                continue
            seen.add(external_id)
            results.append({
                "id": external_id,
                "sport": "cricket",
                "home_team": names[0],
                "away_team": names[1],
                "title": title if isinstance(title, str) and title.strip() else f"{names[0]} vs {names[1]}",
                "status": status,
                "scheduled_at": scheduled,
                "competition": competition[:160],
                "venue": venue[:160],
                "source_url": event_url,
            })
    return results

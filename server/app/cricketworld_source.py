"""CricketWorld fixture extraction from explicit JSON-LD or match-row HTML."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit


ALLOWED_HOSTS = {"cricketworld.com", "www.cricketworld.com"}
MAX_HTML_BYTES = 2 * 1024 * 1024
_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input",
              "link", "meta", "param", "source", "track", "wbr"}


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


class _MatchRowParser(HTMLParser):
    """Read CricketWorld's explicit .match-row card fields without executing scripts."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.current = None
        self.stack = []
        self.captures = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set((attrs.get("class") or "").split())
        if tag.lower() == "a" and "match-row" in classes and self.current is None:
            self.current = {"href": attrs.get("href", ""), "classes": classes}
            self.stack = []
            self.captures = []
        if self.current is None:
            return

        side = None
        for _, ancestor_classes in reversed(self.stack):
            if "teama" in ancestor_classes:
                side = "home"
                break
            if "teamb" in ancestor_classes:
                side = "away"
                break

        field = None
        if "day" in classes:
            field = "day"
        elif "time" in classes:
            field = "time"
        elif "status" in classes:
            field = "status"
        elif "match-subtitle" in classes:
            field = "subtitle"
        elif "venue-location" in classes:
            field = "venue"
        elif "teamName" in classes and side:
            field = f"{side}_team"
        if field:
            self.captures.append((len(self.stack), tag.lower(), field, []))

        if tag.lower() not in _VOID_TAGS:
            self.stack.append((tag.lower(), classes))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, data):
        if self.current is not None:
            for _, _, _, parts in self.captures:
                parts.append(data)

    def handle_endtag(self, tag):
        if self.current is None:
            return
        tag = tag.lower()
        match_index = next(
            (index for index in range(len(self.stack) - 1, -1, -1)
             if self.stack[index][0] == tag),
            None,
        )
        if match_index is None:
            return

        remaining = []
        for depth, target_tag, field, parts in self.captures:
            if depth == match_index and target_tag == tag:
                value = " ".join("".join(parts).split())
                if value:
                    self.current[field] = value
            else:
                remaining.append((depth, target_tag, field, parts))
        self.captures = remaining

        is_row_anchor = tag == "a" and match_index == 0
        self.stack = self.stack[:match_index]
        if is_row_anchor:
            self.rows.append(self.current)
            self.current = None
            self.stack = []
            self.captures = []


def _walk(value):
    if isinstance(value, dict):
        yield value
        for key in ("@graph", "itemListElement", "mainEntity", "mainEntityOfPage", "item"):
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
            found = _name(item)
            if found:
                return found
    return ""


def _event_status(value):
    raw = str(value or "").rsplit("/", 1)[-1].lower()
    if raw in {"eventscheduled", "scheduled"}:
        return "upcoming"
    if raw in {"eventinprogress", "inprogress", "live"}:
        return "live"
    return None


def _trusted_event_url(source_url: str, event_url: object) -> str | None:
    if isinstance(event_url, dict):
        event_url = event_url.get("@id") or event_url.get("url")
    resolved = urljoin(source_url, event_url) if isinstance(event_url, str) else source_url
    parts = urlsplit(resolved)
    if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS:
        return None
    return resolved


def _stable_id(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("missing_event_id")
    if not re.fullmatch(r"[A-Za-z0-9._:/#?=&%-]{1,160}", value):
        return hashlib.sha256(value.encode("utf-8")).hexdigest()
    return value


def _jsonld_events(html: str, source_url: str) -> list[dict]:
    parser = _JsonLdParser()
    parser.feed(html[:MAX_HTML_BYTES])
    results, seen = [], set()
    for document in parser.documents:
        for item in _walk(document):
            types = item.get("@type", [])
            if isinstance(types, str):
                types = [types]
            if not any(str(t).lower().rsplit("/", 1)[-1] in {"sportsevent", "cricketmatch"} for t in types):
                continue
            competitors = item.get("competitor") or item.get("competitors") or []
            if isinstance(competitors, dict):
                competitors = [competitors]
            names = [_name(x) for x in competitors]
            names = [n for n in names if n]
            if len(names) != 2:
                names = [_name(item.get("homeTeam")), _name(item.get("awayTeam"))]
            if len(names) != 2 or not all(names):
                continue
            status = _event_status(item.get("eventStatus"))
            start = item.get("startDate")
            if status is None or not isinstance(start, str):
                continue
            try:
                parsed_start = datetime.fromisoformat(start.replace("Z", "+00:00"))
                if parsed_start.tzinfo is None or parsed_start.utcoffset() is None:
                    continue
                scheduled = parsed_start.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
            except ValueError:
                continue
            event_url = _trusted_event_url(source_url, item.get("url"))
            if not event_url:
                continue
            external_id = item.get("@id") or item.get("identifier") or event_url
            if isinstance(external_id, dict):
                external_id = external_id.get("value") or external_id.get("@id")
            if not isinstance(external_id, str) or not external_id.strip():
                external_id = event_url
            external_id = _stable_id(external_id)
            if external_id in seen:
                continue
            seen.add(external_id)
            venue = _name(item.get("location"))
            competition = _name(item.get("superEvent")) or _name(item.get("organizer"))
            title = item.get("name")
            results.append({
                "id": external_id, "sport": "cricket",
                "home_team": names[0], "away_team": names[1],
                "title": title.strip() if isinstance(title, str) and title.strip() else f"{names[0]} vs {names[1]}",
                "status": status, "scheduled_at": scheduled,
                "competition": competition[:160], "venue": venue[:160],
                "source_url": event_url,
            })
    return results


def _html_events(html: str, source_url: str) -> list[dict]:
    parser = _MatchRowParser()
    parser.feed(html[:MAX_HTML_BYTES])
    results, seen = [], set()
    for row in parser.rows:
        home = (row.get("home_team") or "").strip()
        away = (row.get("away_team") or "").strip()
        if not home or not away or home.lower() in {"tba", "tbc"} or away.lower() in {"tba", "tbc"}:
            continue
        label = (row.get("status") or "").strip().lower()
        if label == "scheduled":
            status = "upcoming"
        elif label in {"live", "in play", "in progress"}:
            status = "live"
        else:
            continue

        time_match = re.fullmatch(r"(\d{1,2}:\d{2})\s+(GMT|UTC)", (row.get("time") or "").strip(), re.IGNORECASE)
        if not time_match:
            continue
        try:
            parsed_start = datetime.strptime(
                f"{row.get('day', '')} {time_match.group(1)}",
                "%A, %B %d, %Y %H:%M",
            ).replace(tzinfo=timezone.utc)
        except ValueError:
            continue

        event_url = _trusted_event_url(source_url, row.get("href"))
        if not event_url:
            continue
        path_match = re.search(r"/match/live/(\d+)(?:/)?$", urlsplit(event_url).path)
        if not path_match:
            continue
        external_id = f"cricketworld:{path_match.group(1)}"
        if external_id in seen:
            continue
        seen.add(external_id)
        subtitle = (row.get("subtitle") or "").strip()
        title = f"{home} vs {away}" + (f" — {subtitle}" if subtitle else "")
        results.append({
            "id": external_id, "sport": "cricket",
            "home_team": home, "away_team": away,
            "title": title[:240], "status": status,
            "scheduled_at": parsed_start.isoformat(timespec="seconds").replace("+00:00", "Z"),
            "competition": "", "venue": (row.get("venue") or "")[:160],
            "source_url": event_url,
        })
    return results


def extract_cricketworld_events(html: str, source_url: str, now: datetime | None = None) -> list[dict]:
    """Extract explicitly labelled CricketWorld fixtures; never infer from free text."""
    parsed_source = urlsplit(source_url)
    if parsed_source.scheme != "https" or parsed_source.hostname not in ALLOWED_HOSTS:
        raise ValueError("untrusted_cricketworld_source_url")
    if not isinstance(html, str) or len(html.encode("utf-8")) > MAX_HTML_BYTES:
        raise ValueError("cricketworld_response_too_large")
    structured = _jsonld_events(html, source_url)
    if structured:
        return structured
    return _html_events(html, source_url)

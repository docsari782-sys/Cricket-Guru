"""Tests for CricketWorld structured and explicit match-row extraction."""
import json
import unittest

from app.cricketworld_source import extract_cricketworld_events


class CricketWorldSourceTests(unittest.TestCase):
    def test_extracts_explicit_scheduled_and_live_jsonld_events(self):
        html = '<script type="application/ld+json">' + json.dumps({"@graph": [
            {"@type": "SportsEvent", "@id": "https://www.cricketworld.com/match/1",
             "name": "Bangladesh vs India", "startDate": "2026-12-11T14:00:00+06:00",
             "eventStatus": "https://schema.org/EventScheduled",
             "competitor": [{"name": "Bangladesh"}, {"name": "India"}],
             "location": {"name": "Dhaka"}, "superEvent": {"name": "Test Series"}},
            {"@type": "SportsEvent", "@id": "https://www.cricketworld.com/match/2",
             "startDate": "2026-12-11T15:00:00Z", "eventStatus": "EventInProgress",
             "competitor": [{"name": "Australia"}, {"name": "England"}]},
            {"@type": "SportsEvent", "@id": "https://www.cricketworld.com/match/3",
             "startDate": "2026-12-11T16:00:00Z", "eventStatus": "EventCompleted",
             "competitor": [{"name": "A"}, {"name": "B"}]}
        ]}) + "</script>"
        events = extract_cricketworld_events(html, "https://www.cricketworld.com/live/")
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["status"], "upcoming")
        self.assertEqual(events[0]["home_team"], "Bangladesh")
        self.assertEqual(events[0]["venue"], "Dhaka")
        self.assertEqual(events[1]["status"], "live")

    def test_parses_actual_cricketworld_match_row_markup(self):
        html = """
        <a class="match-row nu-match-status-1 match-format-2"
           href="/cricket/new-zealand-women-vs-bangladesh-women/match/live/99061">
          <div class="column-meta">
            <div class="date"><span class="status status-1">Scheduled</span>
              <span class="match-subtitle">1st Match</span></div>
            <div class="match-date"><span class="day">Thursday, December 10, 2026</span>
              <span class="time">03:00 GMT</span></div>
          </div>
          <div class="column-teams"><div class="teams">
            <div class="teama"><div class="teamName">New Zealand Women</div></div>
            <div class="teamb"><div class="teamName">Bangladesh Women</div></div>
          </div></div>
          <div class="venue-location">Saxton Oval, Nelson</div>
        </a>
        <a class="match-row nu-match-status-3 match-format-2"
           href="/cricket/north-west-vs-western-province/match/live/99423">
          <div class="date"><span class="status status-3">Live</span>
            <span class="match-subtitle">20th Match</span></div>
          <div class="match-date"><span class="day">Wednesday, December 9, 2026</span>
            <span class="time">08:00 GMT</span></div>
          <div class="teama"><div class="teamName">North West</div></div>
          <div class="teamb"><div class="teamName">Western Province</div></div>
          <div class="venue-location">Ground, South Africa</div>
        </a>
        """
        events = extract_cricketworld_events(html, "https://www.cricketworld.com/cricket/upcoming")
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["id"], "cricketworld:99061")
        self.assertEqual(events[0]["home_team"], "New Zealand Women")
        self.assertEqual(events[0]["away_team"], "Bangladesh Women")
        self.assertEqual(events[0]["scheduled_at"], "2026-12-10T03:00:00Z")
        self.assertEqual(events[0]["status"], "upcoming")
        self.assertEqual(events[0]["venue"], "Saxton Oval, Nelson")
        self.assertEqual(events[1]["status"], "live")

    def test_rejects_finished_postponed_tba_and_missing_timezone_rows(self):
        def row(status, href, time="03:00 GMT", home="Team A", away="Team B"):
            return f"""
            <a class="match-row" href="{href}">
              <span class="status">{status}</span>
              <span class="day">Thursday, December 10, 2026</span>
              <span class="time">{time}</span>
              <div class="teama"><span class="teamName">{home}</span></div>
              <div class="teamb"><span class="teamName">{away}</span></div>
            </a>"""
        html = row("Result", "/cricket/a-vs-b/match/live/1")
        html += row("Postponed", "/cricket/c-vs-d/match/live/2")
        html += row("Scheduled", "/cricket/e-vs-f/match/live/3", home="TBA")
        html += row("Scheduled", "/cricket/g-vs-h/match/live/4", time="03:00")
        self.assertEqual(extract_cricketworld_events(html, "https://www.cricketworld.com/cricket/upcoming"), [])

    def test_deduplicates_rows_and_rejects_untrusted_source(self):
        row = """
        <a class="match-row" href="/cricket/a-vs-b/match/live/9">
          <span class="status">Scheduled</span><span class="day">Thursday, December 10, 2026</span>
          <span class="time">03:00 GMT</span><div class="teama"><span class="teamName">A</span></div>
          <div class="teamb"><span class="teamName">B</span></div>
        </a>"""
        self.assertEqual(len(extract_cricketworld_events(row + row, "https://www.cricketworld.com/cricket/upcoming")), 1)
        with self.assertRaises(ValueError):
            extract_cricketworld_events(row, "https://example.com/")

    def test_jsonld_rejects_naive_time_and_untrusted_event_url(self):
        html = '<script type="application/ld+json">' + json.dumps({
            "@type": "SportsEvent", "@id": "https://evil.example/match/1",
            "startDate": "2026-12-11T10:00:00", "eventStatus": "EventScheduled",
            "competitor": [{"name": "A"}, {"name": "B"}],
        }) + "</script>"
        self.assertEqual(extract_cricketworld_events(html, "https://www.cricketworld.com/cricket/upcoming"), [])


if __name__ == "__main__":
    unittest.main()

"""Tests for CricketWorld structured-data extraction."""
import unittest
from app.cricketworld_source import extract_cricketworld_events


class CricketWorldSourceTests(unittest.TestCase):
    def test_extracts_explicit_scheduled_and_live_events(self):
        html = """
        <script type="application/ld+json">
        {"@context":"https://schema.org","@graph":[
          {"@type":"SportsEvent","@id":"https://www.cricketworld.com/match/1",
           "name":"Bangladesh vs India","startDate":"2026-12-11T14:00:00+06:00",
           "eventStatus":"https://schema.org/EventScheduled",
           "competitor":[{"name":"Bangladesh"},{"name":"India"}],
           "location":{"name":"Dhaka"},"superEvent":{"name":"Test Series"}},
          {"@type":"SportsEvent","@id":"https://www.cricketworld.com/match/2",
           "startDate":"2026-12-11T15:00:00Z","eventStatus":"EventInProgress",
           "competitor":[{"name":"Australia"},{"name":"England"}]},
          {"@type":"SportsEvent","@id":"https://www.cricketworld.com/match/3",
           "startDate":"2026-12-11T16:00:00Z","eventStatus":"EventCompleted",
           "competitor":[{"name":"A"},{"name":"B"}]}
        ]}
        </script>"""
        events = extract_cricketworld_events(html, "https://www.cricketworld.com/live/")
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["status"], "upcoming")
        self.assertEqual(events[0]["home_team"], "Bangladesh")
        self.assertEqual(events[0]["venue"], "Dhaka")
        self.assertEqual(events[1]["status"], "live")

    def test_rejects_naive_time_and_untrusted_source(self):
        html = """<script type="application/ld+json">
        {"@type":"SportsEvent","startDate":"2026-12-11T10:00:00",
         "eventStatus":"EventScheduled",
         "competitor":[{"name":"A"},{"name":"B"}]}
        </script>"""
        self.assertEqual(extract_cricketworld_events(html, "https://www.cricketworld.com/live/"), [])
        with self.assertRaises(ValueError):
            extract_cricketworld_events(html, "https://example.com/")


if __name__ == "__main__":
    unittest.main()

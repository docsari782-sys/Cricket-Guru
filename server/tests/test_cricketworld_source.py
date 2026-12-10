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

    def test_rejects_postponed_events_and_hashes_long_external_ids(self):
        long_id = "https://www.cricketworld.com/match/" + ("x" * 220)
        import json
        html = '<script type="application/ld+json">' + json.dumps({"@graph": [
            {"@type":"SportsEvent","@id":"https://www.cricketworld.com/match/postponed",
             "startDate":"2026-12-11T10:00:00Z","eventStatus":"EventPostponed",
             "competitor":[{"name":"A"},{"name":"B"}]},
            {"@type":"SportsEvent","@id":long_id,
             "startDate":"2026-12-11T11:00:00Z","eventStatus":"EventScheduled",
             "competitor":[{"name":"C"},{"name":"D"}]}
        ]}) + "</script>"
        events = extract_cricketworld_events(html, "https://www.cricketworld.com/cricket/upcoming")
        self.assertEqual(len(events), 1)
        self.assertEqual(len(events[0]["id"]), 64)


    def test_home_away_team_properties_and_nested_item_list_are_supported(self):
        import json
        html = '<script type="application/ld+json">' + json.dumps({
            "@type": "ItemList",
            "itemListElement": [
                {"@type": "ListItem", "item": {
                    "@type": "https://schema.org/SportsEvent",
                    "name": "South Africa vs Bangladesh, 1st T20I",
                    "startDate": "2026-12-10T16:00:00Z",
                    "eventStatus": "https://schema.org/EventScheduled",
                    "homeTeam": {"name": "South Africa"},
                    "awayTeam": {"name": "Bangladesh"},
                }}
            ]
        }) + "</script>"
        events = extract_cricketworld_events(html, "https://www.cricketworld.com/cricket/upcoming")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["home_team"], "South Africa")
        self.assertEqual(events[0]["away_team"], "Bangladesh")

    def test_events_without_individual_urls_get_distinct_stable_ids(self):
        import json
        document = {"@graph": [
            {"@type": "SportsEvent", "name": "Match 1", "startDate": "2026-12-10T10:00:00Z",
             "eventStatus": "EventScheduled", "competitor": [{"name": "Team A"}, {"name": "Team B"}]},
            {"@type": "SportsEvent", "name": "Match 2", "startDate": "2026-12-10T11:00:00Z",
             "eventStatus": "EventScheduled", "competitor": [{"name": "Team C"}, {"name": "Team D"}]},
        ]}
        html = '<script type="application/ld+json">' + json.dumps(document) + "</script>"
        url = "https://www.cricketworld.com/cricket/upcoming"
        first = extract_cricketworld_events(html, url)
        second = extract_cricketworld_events(html, url)
        self.assertEqual(len(first), 2)
        self.assertEqual(len({event["id"] for event in first}), 2)
        self.assertEqual([event["id"] for event in first], [event["id"] for event in second])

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

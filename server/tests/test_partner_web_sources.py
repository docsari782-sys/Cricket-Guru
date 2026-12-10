"""Tests for authorized partner website discovery."""
import json
import unittest
from unittest.mock import patch

from app import partner_web_sources as partner


class PartnerWebSourceTests(unittest.TestCase):
    def test_configured_pages_are_exact_host_https_only(self):
        with patch.dict("os.environ", {
            "CRICKET_GURU_CRICBUZZ_PAGES": "https://www.cricbuzz.com/live-cricket-scores",
        }, clear=True):
            self.assertEqual(len(partner._configured_pages("cricbuzz")), 1)
        with patch.dict("os.environ", {
            "CRICKET_GURU_CRICBUZZ_PAGES": "https://evil.example/page",
        }, clear=True):
            with self.assertRaises(ValueError):
                partner._configured_pages("cricbuzz")

    def test_parses_only_explicit_timezone_and_home_away(self):
        html = """<script type="application/ld+json">""" + json.dumps({
            "@type": "SportsEvent", "@id": "event-1",
            "name": "Bangladesh vs India",
            "startDate": "2026-12-11T10:00:00+06:00",
            "homeTeam": {"name": "Bangladesh"},
            "awayTeam": {"name": "India"},
            "sport": "Cricket",
        }) + """</script>"""
        events = partner._parse_structured_events(html, "cricbuzz")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["scheduled_at"], "2026-12-11T04:00:00Z")
        self.assertEqual(events[0]["provider"], "cricbuzz")

    def test_rejects_timezone_naive_or_missing_home_away(self):
        payload = {
            "@type": "SportsEvent", "@id": "event-2",
            "name": "Team A vs Team B", "startDate": "2026-12-11T10:00:00",
            "competitor": [{"name": "Team A"}, {"name": "Team B"}],
        }
        html = '<script type="application/ld+json">' + json.dumps(payload) + '</script>'
        self.assertEqual(partner._parse_structured_events(html, "sofascore"), [])

    def test_unknown_provider_rejected(self):
        with self.assertRaises(ValueError):
            partner._configured_pages("unknown")


if __name__ == "__main__":
    unittest.main()

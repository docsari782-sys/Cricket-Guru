"""Regression tests for global cricket/football public-source discovery."""
import unittest
from unittest.mock import patch

from app import partner_web_sources as sources


class GlobalSportsSourceTests(unittest.TestCase):
    def _page(self, sport="Football"):
        return '''<script type="application/ld+json">
        {
          "@type": "SportsEvent",
          "@id": "https://example.test/events/fixture-1",
          "name": "Home vs Away",
          "startDate": "2027-01-05T18:30:00+01:00",
          "homeTeam": {"name": "Home"},
          "awayTeam": {"name": "Away"},
          "competition": {"name": "Continental Cup"}
        }
        </script>'''

    def test_global_provider_catalog_covers_official_and_secondary_sources(self):
        self.assertEqual(sources.PROVIDERS["icc"]["sport"], "Cricket")
        self.assertEqual(sources.PROVIDERS["fifa"]["sport"], "Football")
        self.assertEqual(sources.PROVIDERS["espncricinfo"]["tier"], "secondary")
        self.assertEqual(sources.PROVIDERS["sofascore_football"]["sport"], "Football")
        self.assertIn("Reuters Sports", [item["name"] for item in sources.NEWS_SOURCES])

    def test_event_parser_preserves_provider_sport_and_timezone(self):
        cricket = sources._parse_structured_events(self._page(), "icc")
        football = sources._parse_structured_events(self._page(), "fifa")
        self.assertEqual(cricket[0]["sport"], "Cricket")
        self.assertEqual(football[0]["sport"], "Football")
        self.assertEqual(football[0]["scheduled_at"], "2027-01-05T17:30:00Z")
        self.assertEqual(football[0]["source_tier"], "official")

    def test_event_parser_rejects_timezone_naive_kickoff(self):
        html = self._page().replace("2027-01-05T18:30:00+01:00", "2027-01-05T18:30:00")
        self.assertEqual(sources._parse_structured_events(html, "fifa"), [])

    def test_provider_page_allowlist_rejects_unapproved_host(self):
        with patch.dict("os.environ", {
            "CRICKET_GURU_FIFA_PAGES": "https://example.org/fixtures"
        }, clear=False):
            with self.assertRaises(ValueError):
                sources._configured_pages("fifa")

    def test_unknown_provider_is_not_parsed(self):
        self.assertEqual(sources._parse_structured_events(self._page(), "unknown"), [])


if __name__ == "__main__":
    unittest.main()

"""Tests for read-only TodayMatchPrediction cricket candidate extraction."""
import unittest

from app.todaymatchprediction_source import extract_todaymatchprediction_candidates


class TodayMatchPredictionSourceTests(unittest.TestCase):
    def test_extracts_cricket_fixture_identity_without_claiming_timezone(self):
        html = """
        <a href="/game-tips/cricket/198879891/Welsh-Fire-%28W%29-vs-Southern-Brave-%28W%29---The-Hundred.html">
          <span>Monday, 03-08 15:00</span>
          <span>Welsh Fire (W) vs Southern Brave (W)</span>
          <span>The Hundred Women</span>
          <span>View Prediction</span>
        </a>
        """
        events = extract_todaymatchprediction_candidates(
            html, "https://www.todaymatchprediction.com/todays-cricket-predictions.html"
        )
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["id"], "todaymatchprediction:198879891")
        self.assertEqual(events[0]["home_team"], "Welsh Fire (W)")
        self.assertEqual(events[0]["away_team"], "Southern Brave (W)")
        self.assertEqual(events[0]["competition"], "The Hundred")
        self.assertEqual(events[0]["date_label"], "Monday, 03-08")
        self.assertEqual(events[0]["time_label"], "15:00")
        self.assertFalse(events[0]["timezone_confirmed"])
        self.assertFalse(events[0]["ingestion_eligible"])

    def test_ignores_non_cricket_links_and_duplicate_ids(self):
        row = """
        <a href="/game-tips/cricket/7/A-vs-B---T20.html">Tuesday, 04-08 10:00 A vs B</a>
        """
        html = row + row + '<a href="/game-tips/football/8/C-vs-D.html">Tuesday, 04-08 11:00</a>'
        self.assertEqual(len(extract_todaymatchprediction_candidates(
            html, "https://www.todaymatchprediction.com/todays-cricket-predictions.html"
        )), 1)

    def test_rejects_untrusted_host(self):
        with self.assertRaises(ValueError):
            extract_todaymatchprediction_candidates(
                "<a href='/game-tips/cricket/1/A-vs-B.html'>Monday, 01-01 10:00</a>",
                "https://example.com/",
            )


if __name__ == "__main__":
    unittest.main()

"""Tests for CricketWorld-only autonomous fixture ingestion."""
import asyncio
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app import main, fixture_provider


class FixtureProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "fixtures.sqlite3")
        self.env = patch.dict(os.environ, {
            "CRICKET_GURU_DB_PATH": self.db_path,
            "CRICKET_GURU_FIXTURE_SYNC_ENABLED": "true",
        }, clear=False)
        self.env.start()
        main.DB_PATH = Path(self.db_path)
        main.initialize_database()
        fixture_provider.ensure_schema()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_imports_cricketworld_fixture_and_deduplicates(self):
        future = (datetime.now(timezone.utc) + timedelta(days=2)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        html = """<html><script type="application/ld+json">
        {"@type":"SportsEvent","@id":"https://www.cricketworld.com/match/abc",
         "name":"Bangladesh vs South Africa, 1st T20I",
         "eventStatus":"https://schema.org/EventScheduled",
         "startDate":"__FUTURE__",
         "competitor":[{"name":"South Africa"},{"name":"Bangladesh"}],
         "superEvent":{"name":"Bangladesh tour of South Africa"}}
        </script></html>""".replace("__FUTURE__", future)
        class Response:
            content = html.encode()
            text = html
            headers = {"content-type": "text/html; charset=utf-8"}
            def raise_for_status(self): pass
        class Client:
            def __init__(self, *args, **kwargs): self.calls = 0
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
            async def get(self, *args, **kwargs): return Response()
        with patch("app.fixture_provider.httpx.AsyncClient", Client), patch.object(
            fixture_provider, "CRICKETWORLD_PAGES", ("https://www.cricketworld.com/cricket/upcoming",)
        ):
            first = asyncio.run(fixture_provider.sync_fixtures(force=True))
            second = asyncio.run(fixture_provider.sync_fixtures(force=True))
        self.assertEqual(first["inserted"], 1)
        self.assertEqual(second["inserted"], 0)
        self.assertEqual(second["duplicates"], 1)
        with main.connect() as db:
            row = db.execute("SELECT title,sport,status,scheduled_at FROM matches").fetchone()
        self.assertEqual(row["title"], "Bangladesh vs South Africa, 1st T20I")
        self.assertEqual(row["sport"], "Cricket")
        self.assertEqual(row["status"], "upcoming")
        self.assertEqual(row["scheduled_at"], future)

    def test_admin_match_collision_is_never_overwritten(self):
        external_id = "https://www.cricketworld.com/match/collision"
        match_id = fixture_provider._local_match_id("cricketworld", external_id)
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                (match_id, "Admin-owned title", "Cricket", "upcoming", main.utc_now()),
            )
        html = f"""<script type="application/ld+json">
        {json.dumps({"@type":"SportsEvent","@id":external_id,"name":"Other vs Match",
         "eventStatus":"EventScheduled","startDate":"2026-12-13T10:00:00Z",
         "competitor":[{"name":"Other"},{"name":"Match"}]})}
        </script>"""
        class Response:
            content = html.encode()
            text = html
            headers = {"content-type": "text/html"}
            def raise_for_status(self): pass
        class Client:
            def __init__(self, *args, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
            async def get(self, *args, **kwargs): return Response()
        with patch("app.fixture_provider.httpx.AsyncClient", Client), patch.object(
            fixture_provider, "CRICKETWORLD_PAGES", ("https://www.cricketworld.com/cricket/upcoming",)
        ):
            result = asyncio.run(fixture_provider.sync_fixtures(force=True))
        self.assertEqual(result["rejected"], 1)
        with main.connect() as db:
            row = db.execute("SELECT title FROM matches WHERE id=?", (match_id,)).fetchone()
        self.assertEqual(row["title"], "Admin-owned title")

    def test_finished_unknown_and_timezone_naive_events_are_rejected(self):
        future = (datetime.now(timezone.utc) + timedelta(days=2)).replace(microsecond=0).isoformat()
        base = {
            "id": "event-1", "sport": "cricket", "home_team": "Bangladesh",
            "away_team": "India", "status": "upcoming",
            "scheduled_at": future,
        }
        self.assertEqual(fixture_provider._normalise_event(base)["status"], "upcoming")
        with self.assertRaises(ValueError):
            fixture_provider._normalise_event({**base, "status": "finished"})
        with self.assertRaises(ValueError):
            fixture_provider._normalise_event({**base, "scheduled_at": "2026-12-10T10:00:00"})

    def test_cricketdata_environment_key_is_not_selected(self):
        with patch.dict(os.environ, {
            "CRICKET_GURU_CRICKETDATA_API_KEY": "old-unused-secret",
            "CRICKET_GURU_FIXTURE_SYNC_ENABLED": "true",
        }, clear=False):
            config = fixture_provider._config()
        self.assertEqual(config["provider"], "cricketworld")
        self.assertEqual(config["adapter"], "cricketworld_html+todaymatchprediction_secondary")
        self.assertFalse(config["token_configured"])


    def test_read_only_preview_cross_checks_todaymatchprediction_without_database_writes(self):
        cricketworld_html = """<script type="application/ld+json">
        {"@type":"SportsEvent","@id":"https://www.cricketworld.com/match/abc",
         "name":"South Africa vs Bangladesh, 1st T20I",
         "eventStatus":"EventScheduled","startDate":"2026-12-10T16:00:00Z",
         "competitor":[{"name":"South Africa"},{"name":"Bangladesh"}],
         "location":{"name":"Diamond Oval"}}
        </script>"""
        today_html = """
        <a href="/game-tips/cricket/999/South-Africa-vs-Bangladesh---1st-T20-Match.html">
          <span>Thursday, 10-12 16:00</span>
        </a>
        """
        class Response:
            def __init__(self, body):
                self.content = body.encode()
                self.text = body
                self.headers = {"content-type": "text/html"}
            def raise_for_status(self): pass
        class Client:
            def __init__(self, *args, **kwargs): pass
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def get(self, url, **kwargs):
                return Response(today_html if "todaymatchprediction" in url else cricketworld_html)
        with patch("app.fixture_provider.httpx.Client", Client), \
             patch.object(fixture_provider, "CRICKETWORLD_PAGES",
                          ("https://www.cricketworld.com/cricket/upcoming",)), \
             patch.object(fixture_provider, "TODAYMATCHPREDICTION_PAGES",
                          ("https://www.todaymatchprediction.com/todays-cricket-predictions.html",)):
            result = fixture_provider.preview_fixture_sources(limit=10)
        self.assertTrue(result["read_only"])
        self.assertEqual(result["database_writes"], 0)
        self.assertEqual(result["sources"]["cricketworld"]["parsed_events"], 1)
        self.assertEqual(result["sources"]["todaymatchprediction"]["parsed_candidates"], 1)
        self.assertEqual(result["cross_source"]["corroborated_candidates"], 1)
        self.assertTrue(result["fixtures"][0]["secondary_source_confirmed"])
        self.assertFalse(result["secondary_candidates"][0]["ingestion_eligible"])
        with main.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM matches").fetchone()[0], 0)

    def test_secondary_candidate_does_not_match_wrong_time_or_team(self):
        candidate = {
            "home_team": "South Africa", "away_team": "Bangladesh",
            "date_label": "Thursday, 10-12", "time_label": "16:00",
        }
        event = {
            "home_team": "South Africa", "away_team": "Bangladesh",
            "scheduled_at": "2026-12-10T16:00:00Z",
        }
        self.assertTrue(fixture_provider._candidate_matches_event(candidate, event))
        self.assertFalse(fixture_provider._candidate_matches_event(
            {**candidate, "time_label": "17:00"}, event
        ))
        self.assertFalse(fixture_provider._candidate_matches_event(
            {**candidate, "away_team": "India"}, event
        ))

    def test_rejects_past_event_mislabeled_as_upcoming(self):
        event = {
            "id": "past-fixture-2020",
            "sport": "cricket",
            "home_team": "Bangladesh",
            "away_team": "South Africa",
            "status": "upcoming",
            "scheduled_at": "2020-12-10T16:00:00Z",
        }
        with self.assertRaisesRegex(ValueError, "past_event_marked_upcoming"):
            fixture_provider._normalise_event(event)

    def test_accepts_future_event_as_upcoming(self):
        future = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        event = {
            "id": "future-fixture-test",
            "sport": "cricket",
            "home_team": "Bangladesh",
            "away_team": "South Africa",
            "status": "upcoming",
            "scheduled_at": future,
        }
        result = fixture_provider._normalise_event(event)
        self.assertEqual(result["status"], "upcoming")

    def test_disabled_by_default(self):
        with patch.dict(os.environ, {"CRICKET_GURU_FIXTURE_SYNC_ENABLED": "false"}):
            result = asyncio.run(fixture_provider.sync_fixtures(force=True))
        self.assertEqual(result["reason"], "fixture_sync_disabled")


if __name__ == "__main__":
    unittest.main()

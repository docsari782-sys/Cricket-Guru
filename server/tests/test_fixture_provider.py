"""Tests for provider-neutral autonomous fixture ingestion."""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import main, fixture_provider


class FixtureProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "fixtures.sqlite3")
        self.env = patch.dict(os.environ, {
            "CRICKET_GURU_DB_PATH": self.db_path,
            "CRICKET_GURU_FIXTURE_PROVIDER_URL": "https://fixtures.example/api/events",
            "CRICKET_GURU_FIXTURE_PROVIDER_NAME": "test-provider",
            "CRICKET_GURU_FIXTURE_PROVIDER_KEY": "private-test-key",
            "CRICKET_GURU_FIXTURE_SYNC_ENABLED": "true",
        }, clear=False)
        self.env.start()
        main.DB_PATH = Path(self.db_path)
        main.initialize_database()
        fixture_provider.ensure_schema()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def payload(self):
        return {"events": [{
            "id": "event-123",
            "sport": "cricket",
            "home_team": "Bangladesh",
            "away_team": "India",
            "status": "upcoming",
            "scheduled_at": "2027-01-10T10:00:00+06:00",
            "competition": "Test Series",
        }]}

    def test_imports_fixture_and_deduplicates_provider_event_id(self):
        payload = self.payload()
        class Response:
            content = json.dumps(payload).encode()
            def raise_for_status(self): pass
            def json(self): return payload
        class Client:
            def __init__(self, *args, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
            async def get(self, *args, **kwargs): return Response()
        with patch("app.fixture_provider.httpx.AsyncClient", Client):
            first = asyncio.run(fixture_provider.sync_fixtures(force=True))
            second = asyncio.run(fixture_provider.sync_fixtures(force=True))
        self.assertEqual(first["inserted"], 1)
        self.assertEqual(second["inserted"], 0)
        self.assertEqual(second["duplicates"], 1)
        with main.connect() as db:
            row = db.execute("SELECT title,sport,status,scheduled_at FROM matches").fetchone()
        self.assertEqual(row["title"], "Bangladesh vs India")
        self.assertEqual(row["sport"], "Cricket")
        self.assertEqual(row["status"], "upcoming")
        self.assertEqual(row["scheduled_at"], "2027-01-10T04:00:00Z")

    def test_does_not_overwrite_admin_match_collision(self):
        event = self.payload()["events"][0]
        match_id = fixture_provider._local_match_id("test-provider", event["id"])
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                (match_id, "Admin-owned title", "Cricket", "upcoming", main.utc_now()),
            )
        payload = self.payload()
        class Response:
            content = json.dumps(payload).encode()
            def raise_for_status(self): pass
            def json(self): return payload
        class Client:
            def __init__(self, *args, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
            async def get(self, *args, **kwargs): return Response()
        with patch("app.fixture_provider.httpx.AsyncClient", Client):
            result = asyncio.run(fixture_provider.sync_fixtures(force=True))
        self.assertEqual(result["rejected"], 1)
        with main.connect() as db:
            row = db.execute("SELECT title FROM matches WHERE id=?", (match_id,)).fetchone()
        self.assertEqual(row["title"], "Admin-owned title")

    def test_rejects_naive_kickoff_and_untrusted_status(self):
        event = self.payload()["events"][0]
        event["scheduled_at"] = "2027-01-10T10:00:00"
        with self.assertRaises(ValueError):
            fixture_provider._normalise_event(event)
        event["scheduled_at"] = "2027-01-10T10:00:00Z"
        event["status"] = "finished"
        with self.assertRaises(ValueError):
            fixture_provider._normalise_event(event)

    def test_disabled_by_default_and_rejects_http_provider_url(self):
        with patch.dict(os.environ, {"CRICKET_GURU_FIXTURE_SYNC_ENABLED": "false"}):
            result = asyncio.run(fixture_provider.sync_fixtures(force=True))
        self.assertEqual(result["reason"], "fixture_sync_disabled")
        with patch.dict(os.environ, {
            "CRICKET_GURU_FIXTURE_SYNC_ENABLED": "true",
            "CRICKET_GURU_FIXTURE_PROVIDER_URL": "http://fixtures.example/events",
        }):
            self.assertFalse(fixture_provider.fixture_provider_status()["configured"])


    def test_cricketdata_status_mapping_and_rejects_unknown_or_finished(self):
        base = {
            "id": "c3c3d06a-5c48-4b5c-9a32-5d3efdd8d125",
            "teams": ["Bangladesh", "South Africa"],
            "dateTimeGMT": "2026-12-10T13:00:00",
        }
        upcoming = fixture_provider._cricketdata_event_to_normalized({
            **base, "matchStarted": False, "matchEnded": False, "status": "Match not started"
        })
        live = fixture_provider._cricketdata_event_to_normalized({
            **base, "matchStarted": True, "matchEnded": False, "status": "In progress"
        })
        finished = fixture_provider._cricketdata_event_to_normalized({
            **base, "matchStarted": True, "matchEnded": True, "status": "Finished"
        })
        unknown = fixture_provider._cricketdata_event_to_normalized({
            **base, "status": "Weather watch"
        })
        self.assertEqual(upcoming["status"], "upcoming")
        self.assertEqual(upcoming["scheduled_at"], "2026-12-10T13:00:00Z")
        offset_event = fixture_provider._cricketdata_event_to_normalized({
            **{**base, "dateTimeGMT": "2026-12-10T13:00:00+06:00"},
            "matchStarted": False, "matchEnded": False, "status": "Match not started"
        })
        self.assertEqual(offset_event["scheduled_at"], "2026-12-10T13:00:00+06:00")
        self.assertEqual(live["status"], "live")
        self.assertIsNone(finished)
        self.assertIsNone(unknown)

    def test_sync_uses_cricketdata_query_key_and_api_envelope(self):
        payload = {"status": "success", "data": [{
            "id": "c3c3d06a-5c48-4b5c-9a32-5d3efdd8d125",
            "name": "Bangladesh vs South Africa, 1st ODI",
            "teams": ["Bangladesh", "South Africa"],
            "matchStarted": False,
            "matchEnded": False,
            "status": "Match not started",
            "dateTimeGMT": "2026-12-10T13:00:00",
            "matchType": "odi",
            "venue": "Example Ground",
        }], "info": {"hitsToday": 1, "hitsLimit": 100}}
        captured = {}
        class Response:
            content = json.dumps(payload).encode()
            def raise_for_status(self): pass
            def json(self): return payload
        class Client:
            def __init__(self, *args, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
            async def get(self, url, **kwargs):
                captured["url"] = url
                captured.update(kwargs)
                return Response()
        with patch.dict(os.environ, {
            "CRICKET_GURU_FIXTURE_PROVIDER_URL": "",
            "CRICKET_GURU_FIXTURE_PROVIDER_KEY": "",
            "CRICKET_GURU_CRICKETDATA_API_KEY": "private-test-secret",
            "CRICKET_GURU_FIXTURE_PROVIDER_NAME": "",
            "CRICKET_GURU_FIXTURE_SYNC_ENABLED": "true",
        }, clear=False), patch("app.fixture_provider.httpx.AsyncClient", Client):
            result = asyncio.run(fixture_provider.sync_fixtures(force=True))
        self.assertTrue(result["ok"])
        self.assertEqual(result["inserted"], 1)
        self.assertEqual(captured["params"]["apikey"], "private-test-secret")
        self.assertEqual(captured["params"]["offset"], "0")
        self.assertNotIn("Authorization", captured["headers"])
        with main.connect() as db:
            row = db.execute("SELECT title,status FROM matches WHERE title LIKE 'Bangladesh%'").fetchone()
        self.assertEqual(row["title"], "Bangladesh vs South Africa, 1st ODI")
        self.assertEqual(row["status"], "upcoming")

    def test_cricketdata_api_key_is_not_leaked_in_http_error(self):
        import httpx
        secret = "do-not-leak-this-key"
        class Client:
            def __init__(self, *args, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
            async def get(self, url, **kwargs):
                request = httpx.Request("GET", url, params=kwargs.get("params"))
                response = httpx.Response(403, request=request)
                raise httpx.HTTPStatusError("forbidden", request=request, response=response)
        with patch.dict(os.environ, {
            "CRICKET_GURU_FIXTURE_PROVIDER_URL": "",
            "CRICKET_GURU_CRICKETDATA_API_KEY": secret,
            "CRICKET_GURU_FIXTURE_SYNC_ENABLED": "true",
        }, clear=False), patch("app.fixture_provider.httpx.AsyncClient", Client):
            result = asyncio.run(fixture_provider.sync_fixtures(force=True))
        self.assertEqual(result["error_code"], "http_status_403")
        self.assertNotIn(secret, json.dumps(result))
        with main.connect() as db:
            row = db.execute("SELECT error_code FROM fixture_provider_sync_runs ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(row["error_code"], "http_status_403")
        self.assertNotIn(secret, row["error_code"])

if __name__ == "__main__":
    unittest.main()

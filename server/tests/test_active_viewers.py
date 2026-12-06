"""Tests for anonymous active playback session counting."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from app import main


class ActiveViewerSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "active-viewers.sqlite3")
        self.env = patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": self.db_path}, clear=False)
        self.env.start()
        self.db_patch = patch.object(main, "DB_PATH", Path(self.db_path))
        self.db_patch.start()
        main.initialize_database()
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                ("match-1", "Team A vs Team B", "Cricket", "live", main.utc_now()),
            )

    def tearDown(self):
        self.db_patch.stop()
        self.env.stop()
        self.temp.cleanup()

    def test_heartbeat_counts_anonymous_session_once_and_end_removes_it(self):
        payload = main.ViewerSessionInput(session_id="a" * 32, match_id="match-1")
        first = main.viewer_session_heartbeat(payload)
        second = main.viewer_session_heartbeat(payload)
        self.assertTrue(first["ok"])
        self.assertTrue(second["ok"])
        counts = main.active_viewer_count(match_id="match-1")
        self.assertEqual(counts["active_viewers"], 1)
        self.assertEqual(counts["active_match_viewers"], 1)
        self.assertEqual(counts["active_window_seconds"], 90)

        ended = main.viewer_session_end(payload)
        self.assertTrue(ended["ok"])
        counts = main.active_viewer_count(match_id="match-1")
        self.assertEqual(counts["active_viewers"], 0)
        self.assertEqual(counts["active_match_viewers"], 0)

    def test_unknown_match_is_rejected(self):
        payload = main.ViewerSessionInput(session_id="b" * 32, match_id="missing-match")
        with self.assertRaises(HTTPException) as caught:
            main.viewer_session_heartbeat(payload)
        self.assertEqual(caught.exception.status_code, 404)

    def test_session_endpoints_use_public_ingestion_rate_limit(self):
        expected = {
            "/v1/analytics/sessions/heartbeat",
            "/v1/analytics/sessions/end",
        }
        self.assertTrue(expected.issubset(main.PUBLIC_INGESTION_PATHS))
        with patch.object(main, "PUBLIC_INGESTION_LIMIT", 1):
            main._PUBLIC_INGESTION_WINDOWS.clear()
            for path in expected:
                limited, retry_after = main._public_ingestion_rate_limited(
                    "192.0.2.10", path, now=100.0
                )
                self.assertFalse(limited)
                self.assertEqual(retry_after, 0)
                limited, retry_after = main._public_ingestion_rate_limited(
                    "192.0.2.10", path, now=101.0
                )
                self.assertTrue(limited)
                self.assertGreaterEqual(retry_after, 1)
        main._PUBLIC_INGESTION_WINDOWS.clear()

    def test_old_heartbeat_is_not_counted(self):
        payload = main.ViewerSessionInput(session_id="c" * 32, match_id="match-1")
        main.viewer_session_heartbeat(payload)
        with main.connect() as db:
            db.execute(
                "UPDATE viewer_sessions SET last_seen_at=? WHERE session_hash=?",
                ("2000-01-01T00:00:00+00:00", __import__("hashlib").sha256(("c" * 32).encode()).hexdigest()),
            )
        counts = main.active_viewer_count(match_id="match-1")
        self.assertEqual(counts["active_viewers"], 0)
        self.assertEqual(counts["active_match_viewers"], 0)


if __name__ == "__main__":
    unittest.main()

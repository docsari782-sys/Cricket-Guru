"""Regression tests for high-traffic SQLite query indexes."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import main
from app import streams


class DatabaseIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_db_path = main.DB_PATH
        self.env = patch.dict(os.environ, {"CRICFY_DB_PATH": os.path.join(self.temp.name, "cricfy.sqlite3")})
        self.env.start()
        main.DB_PATH = Path(os.environ["CRICFY_DB_PATH"])
        main.initialize_database()
        with main.connect() as db:
            streams.ensure_feedback_schema(db)

    def tearDown(self):
        main.DB_PATH = self.old_db_path
        self.env.stop()
        self.temp.cleanup()

    def _plan(self, sql, params=()):
        with main.connect() as db:
            return " ".join(row["detail"] for row in db.execute("EXPLAIN QUERY PLAN " + sql, params))

    def test_match_catalogue_and_stream_priority_queries_use_indexes(self):
        schedule = self._plan(
            "SELECT id FROM matches WHERE status=? ORDER BY scheduled_at LIMIT 50",
            ("upcoming",),
        )
        live = self._plan(
            "SELECT id FROM matches WHERE status=? ORDER BY updated_at DESC LIMIT 10",
            ("live",),
        )
        sources = self._plan(
            "SELECT source_id FROM stream_sources WHERE match_id=? ORDER BY priority,source_id LIMIT 30",
            ("match-1",),
        )
        self.assertIn("idx_matches_status_schedule", schedule)
        self.assertIn("idx_matches_status_updated", live)
        self.assertIn("idx_stream_sources_match_priority", sources)

    def test_pending_alert_dispatch_uses_partial_due_queue_index(self):
        plan = self._plan(
            "SELECT match_id FROM pre_match_readiness_alerts "
            "WHERE alert_queued=1 AND sent_at IS NULL AND next_attempt_at<=? "
            "ORDER BY next_attempt_at,scheduled_at LIMIT 5",
            ("2099-01-01T00:00:00+00:00",),
        )
        self.assertIn("idx_pre_match_alerts_due", plan)

    def test_playback_and_reliability_history_use_composite_indexes(self):
        runtime = self._plan(
            "SELECT source_id,event FROM playback_runtime_events "
            "WHERE match_id=? AND created_at>=? GROUP BY source_id",
            ("match-1", "2026-01-01T00:00:00+00:00"),
        )
        alerts = self._plan(
            "SELECT alert_id FROM stream_reliability_alerts "
            "WHERE match_id=? ORDER BY updated_at DESC LIMIT 20",
            ("match-1",),
        )
        self.assertIn("idx_playback_runtime_match_time", runtime)
        self.assertIn("idx_stream_reliability_alerts_match_history", alerts)

    def test_event_retention_and_ordered_event_history_are_indexed(self):
        plan = self._plan(
            "SELECT id FROM events WHERE created_at<? ORDER BY created_at,id LIMIT 10000",
            ("2026-01-01T00:00:00+00:00",),
        )
        self.assertIn("idx_events_created", plan)


if __name__ == "__main__":
    unittest.main()

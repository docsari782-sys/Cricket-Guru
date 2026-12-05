"""Tests for isolated, approved pre-match preview feeds."""
import asyncio
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app import main
from app import streams


class PreviewStreamTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.temp.name, "preview.sqlite3")
        self.env = patch.dict(os.environ, {"CRICFY_DB_PATH": self.path}, clear=True)
        self.env.start()
        main.DB_PATH = Path(self.path)
        streams.DB_PATH = self.path
        main.initialize_database()
        self.now = datetime.now(timezone.utc)
        self.checked = self.now.isoformat()
        self.kickoff = (self.now + timedelta(minutes=5)).isoformat()
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,scheduled_at,updated_at) VALUES(?,?,?,?,?,?)",
                ("preview-1", "A vs B", "Cricket", "upcoming", self.kickoff, self.checked),
            )
            db.execute(
                """INSERT INTO stream_sources
                   (match_id,source_id,label,url,priority,approved,enabled,health,checked_at,updated_at,source_type)
                   VALUES(?,?,?,?,?,1,1,'healthy',?,?, 'preview')""",
                ("preview-1", "preview-a", "Preview A", "https://example.com/preview.m3u8",
                 1, self.checked, self.checked),
            )
            db.execute(
                "INSERT INTO matches(id,title,sport,status,scheduled_at,updated_at) VALUES(?,?,?,?,?,?)",
                ("live-1", "C vs D", "Cricket", "live", self.kickoff, self.checked),
            )
            db.execute(
                """INSERT INTO stream_sources
                   (match_id,source_id,label,url,priority,approved,enabled,health,checked_at,updated_at,source_type)
                   VALUES(?,?,?,?,?,1,1,'healthy',?,?, 'preview')""",
                ("live-1", "preview-live", "Preview", "https://example.com/preview-live.m3u8",
                 1, self.checked, self.checked),
            )

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_upcoming_match_gets_only_approved_healthy_preview(self):
        result = streams.viewer_preview_streams("preview-1")
        self.assertTrue(result["preview_available"])
        self.assertEqual([item["source_id"] for item in result["sources"]], ["preview-a"])

    def test_pending_unapproved_preview_is_not_viewer_eligible(self):
        with main.connect() as db:
            db.execute(
                """INSERT INTO stream_sources
                   (match_id,source_id,label,url,priority,approved,enabled,health,checked_at,updated_at,source_type)
                   VALUES(?,?,?,?,?,0,1,'healthy',?,?, 'preview')""",
                ("preview-1", "pending-preview", "Pending", "https://example.com/pending.m3u8",
                 2, self.checked, self.checked),
            )
        result = streams.viewer_preview_streams("preview-1")
        self.assertEqual([item["source_id"] for item in result["sources"]], ["preview-a"])

    def test_preview_not_available_outside_ten_minute_window(self):
        with main.connect() as db:
            db.execute(
                "UPDATE matches SET scheduled_at=? WHERE id='preview-1'",
                ((self.now + timedelta(minutes=11)).isoformat(),),
            )
        result = streams.viewer_preview_streams("preview-1")
        self.assertFalse(result["preview_available"])
        self.assertEqual(result["sources"], [])

    def test_preview_remains_available_for_delayed_kickoff_grace(self):
        with main.connect() as db:
            db.execute(
                "UPDATE matches SET scheduled_at=? WHERE id='preview-1'",
                ((self.now - timedelta(minutes=5)).isoformat(),),
            )
        result = streams.viewer_preview_streams("preview-1")
        self.assertTrue(result["preview_available"])
        self.assertEqual([item["source_id"] for item in result["sources"]], ["preview-a"])

    def test_preview_expires_after_ten_minute_kickoff_grace(self):
        with main.connect() as db:
            db.execute(
                "UPDATE matches SET scheduled_at=? WHERE id='preview-1'",
                ((self.now - timedelta(minutes=11)).isoformat(),),
            )
        result = streams.viewer_preview_streams("preview-1")
        self.assertFalse(result["preview_available"])
        self.assertEqual(result["sources"], [])

    def test_preview_source_never_leaks_to_live_endpoint(self):
        result = streams.viewer_streams("live-1")
        self.assertEqual(result["sources"], [])

    def test_finished_or_live_match_cannot_use_preview_endpoint(self):
        with main.connect() as db:
            db.execute("UPDATE matches SET status='finished' WHERE id='preview-1'")
        result = streams.viewer_preview_streams("preview-1")
        self.assertFalse(result["preview_available"])
        self.assertEqual(result["sources"], [])

    def test_probe_groups_duplicate_urls_per_match_but_keeps_source_ids(self):
        rows = [
            {"match_id": "preview-1", "source_id": "one", "url": "https://same.example/feed.m3u8"},
            {"match_id": "preview-1", "source_id": "two", "url": "https://same.example/feed.m3u8"},
            {"match_id": "live-1", "source_id": "three", "url": "https://same.example/feed.m3u8"},
            {"match_id": "preview-1", "source_id": "four", "url": "https://other.example/feed.m3u8"},
        ]
        groups = streams.group_probe_rows_by_match_url(rows)
        self.assertEqual(len(groups), 3)
        same_match_duplicate = next(
            group for group in groups if group[0]["match_id"] == "preview-1"
            and group[0]["url"] == "https://same.example/feed.m3u8"
        )
        self.assertEqual(
            {item["source_id"] for item in same_match_duplicate},
            {"one", "two"},
        )


if __name__ == "__main__":
    unittest.main()


class SourceHealthProbeLockTests(unittest.IsolatedAsyncioTestCase):
    async def test_overlapping_health_checks_are_serialized(self):
        active = 0
        peak_active = 0
        completed = []

        async def operation(label):
            nonlocal active, peak_active
            active += 1
            peak_active = max(peak_active, active)
            await asyncio.sleep(0.01)
            completed.append(label)
            active -= 1
            return label

        first = asyncio.create_task(
            streams.run_exclusive_source_health_check(lambda: operation("worker"))
        )
        second = asyncio.create_task(
            streams.run_exclusive_source_health_check(lambda: operation("manual"))
        )
        self.assertEqual(await asyncio.gather(first, second), ["worker", "manual"])
        self.assertEqual(peak_active, 1)
        self.assertEqual(set(completed), {"worker", "manual"})

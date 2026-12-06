"""Tests for Cricket Guru's 12-hour live-sports data retention policy."""
import asyncio
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import channels, main, streams


class TwelveHourRetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = str(Path(self.temp.name) / "retention.sqlite3")
        self.main_path = main.DB_PATH
        self.streams_path = streams.DB_PATH
        self.channels_path = channels.DB_PATH
        self.admin_token = streams.ADMIN_TOKEN
        self.old_env_admin_token = os.environ.get("CRICKET_GURU_ADMIN_TOKEN")
        os.environ["CRICKET_GURU_ADMIN_TOKEN"] = "retention-test-token"
        streams.ADMIN_TOKEN = "retention-test-token"
        main.DB_PATH = Path(self.database)
        streams.DB_PATH = self.database
        channels.DB_PATH = self.database
        main.initialize_database()
        channels.ensure_schema()
        with streams.db_connect() as db:
            streams.ensure_feedback_schema(db)
        now = datetime.now(timezone.utc)
        self.stale = (now - timedelta(hours=13)).isoformat()
        self.recent = (now - timedelta(hours=2)).isoformat()
        self.old_finished = "finished-old"
        with main.connect() as db:
            db.executemany(
                """INSERT INTO matches(id,title,sport,status,finished_at,updated_at)
                   VALUES(?,?,?,?,?,?)""",
                [
                    (self.old_finished, "Old Finished", "Cricket", "finished", self.stale, self.stale),
                    ("finished-recent", "Recently Finished", "Cricket", "finished", self.recent, self.recent),
                    ("live-current", "Live Now", "Cricket", "live", None, self.recent),
                    ("upcoming-current", "Upcoming", "Football", "upcoming", None, self.recent),
                ],
            )
            db.execute(
                """INSERT INTO stream_sources
                   (match_id,source_id,label,url,updated_at)
                   VALUES(?,?,?,?,?)""",
                (self.old_finished, "old-source", "Old Source", "https://example.com/old.m3u8", self.stale),
            )
        with streams.db_connect() as db:
            db.execute(
                """INSERT INTO playback_feedback(match_id,source_id,event,created_at)
                   VALUES(?,?,?,?)""",
                (self.old_finished, "old-source", "failed", self.stale),
            )
            db.execute(
                """INSERT INTO playback_runtime_events(match_id,source_id,event,created_at)
                   VALUES(?,?,?,?)""",
                (self.old_finished, "old-source", "buffering_start", self.stale),
            )
            db.execute(
                """INSERT INTO playback_feedback(match_id,source_id,event,created_at)
                   VALUES(?,?,?,?)""",
                ("live-current", "live-source", "failed", self.stale),
            )
            db.execute(
                """INSERT INTO playback_feedback(match_id,source_id,event,created_at)
                   VALUES(?,?,?,?)""",
                ("live-current", "live-source", "started", self.recent),
            )
            db.execute(
                """INSERT INTO stream_health_events
                   (match_id,source_id,previous_health,current_health,checked_at)
                   VALUES(?,?,?,?,?)""",
                (self.old_finished, "old-source", "healthy", "degraded", self.stale),
            )
            db.execute(
                """INSERT INTO stream_reliability_alerts
                   (alert_id,dedupe_key,match_id,source_id,alert_type,severity,title,
                    status,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                ("old-alert", "old-key", self.old_finished, "old-source", "test",
                 "warning", "Old alert", "open", self.stale, self.stale),
            )
            db.execute(
                """INSERT INTO telegram_notification_outbox
                   (alert_id,payload_json,next_attempt_at,created_at)
                   VALUES(?,?,?,?)""",
                ("old-alert", "{}", self.stale, self.stale),
            )
        channels.ensure_schema()
        with channels.db_connect() as db:
            db.execute(
                """INSERT INTO channels
                   (channel_id,name,country,category,stream_url,enabled,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?)""",
                ("keep-channel", "Keep Channel", "Bangladesh", "Sports",
                 "https://example.com/channel.m3u8", 1, self.stale, self.stale),
            )
            db.execute(
                """INSERT INTO channel_stream_health
                   (channel_id,stream_url,health,checked_at)
                   VALUES(?,?,?,?)""",
                ("keep-channel", "https://example.com/channel.m3u8", "healthy", self.stale),
            )
            db.execute(
                """INSERT INTO channel_source_events
                   (channel_id,stream_url,event,health,created_at)
                   VALUES(?,?,?,?,?)""",
                ("keep-channel", "https://example.com/channel.m3u8",
                 "recovered", "healthy", self.stale),
            )

    def tearDown(self):
        main.DB_PATH = self.main_path
        streams.DB_PATH = self.streams_path
        channels.DB_PATH = self.channels_path
        streams.ADMIN_TOKEN = self.admin_token
        self.temp.cleanup()

    def test_finished_match_and_all_match_linked_data_expire_after_12_hours(self):
        asyncio.run(main.automation_cycle())
        with main.connect() as db:
            matches = {row["id"] for row in db.execute("SELECT id FROM matches")}
            sources = db.execute(
                "SELECT COUNT(*) AS n FROM stream_sources WHERE match_id=?",
                (self.old_finished,),
            ).fetchone()["n"]
        self.assertNotIn(self.old_finished, matches)
        self.assertIn("finished-recent", matches)
        self.assertIn("live-current", matches)
        self.assertIn("upcoming-current", matches)
        self.assertEqual(sources, 0)
        with streams.db_connect() as db:
            old_feedback = db.execute(
                "SELECT COUNT(*) AS n FROM playback_feedback WHERE match_id=?",
                (self.old_finished,),
            ).fetchone()["n"]
            self.assertEqual(old_feedback, 0)
            live_feedback = db.execute(
                "SELECT event FROM playback_feedback WHERE match_id='live-current' ORDER BY created_at"
            ).fetchall()
            self.assertEqual([row["event"] for row in live_feedback], ["started"])
            for table in (
                "playback_runtime_events", "stream_health_events",
                "stream_reliability_alerts", "telegram_notification_outbox",
            ):
                count = db.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
                self.assertEqual(count, 0, table)


    def test_stream_analytics_reject_windows_over_12_hours(self):
        from fastapi import HTTPException

        authorization = "Bearer retention-test-token"
        checks = (
            lambda: streams.stream_recovery_performance(13, authorization),
            lambda: streams.stream_failure_analytics(13, authorization),
            lambda: streams.match_stream_quality_comparison("live-current", 13, authorization),
            lambda: streams.match_recovery_quality_report("live-current", 13, authorization),
        )
        for index, check in enumerate(checks):
            with self.subTest(endpoint=index):
                with self.assertRaises(HTTPException) as raised:
                    check()
                self.assertEqual(raised.exception.status_code, 422)

    def test_channel_directory_and_current_health_survive_history_cleanup(self):
        asyncio.run(main.automation_cycle())
        with channels.db_connect() as db:
            channel = db.execute(
                "SELECT channel_id FROM channels WHERE channel_id='keep-channel'"
            ).fetchone()
            health = db.execute(
                "SELECT health FROM channel_stream_health WHERE channel_id='keep-channel'"
            ).fetchone()
            events = db.execute(
                "SELECT COUNT(*) AS n FROM channel_source_events WHERE channel_id='keep-channel'"
            ).fetchone()["n"]
        self.assertIsNotNone(channel)
        self.assertEqual(health["health"], "healthy")
        self.assertEqual(events, 0)


if __name__ == "__main__":
    unittest.main()

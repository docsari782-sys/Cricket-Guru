"""Tests for the server-side pre-match readiness monitor."""
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app import main


class PreMatchReadinessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp.name, "cricket_guru.sqlite3")
        self.env = patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": self.db_path}, clear=True)
        self.env.start()
        main.DB_PATH = Path(self.db_path)
        main.initialize_database()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def _add_match(self, match_id="upcoming-1", kickoff=None):
        kickoff = kickoff or (datetime.now(timezone.utc) + timedelta(seconds=90))
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,scheduled_at,updated_at) VALUES(?,?,?,?,?,?)",
                (match_id, "Bangladesh v India", "Cricket", "upcoming", kickoff.isoformat(), main.utc_now()),
            )
            stamp = datetime.now(timezone.utc).isoformat()
            for index in range(4):
                db.execute("""
                    INSERT INTO stream_sources
                      (match_id,source_id,label,url,priority,approved,enabled,health,
                       consecutive_failures,checked_at,updated_at)
                    VALUES(?,?,?,?,?,1,1,'healthy',0,?,?)
                """, (match_id, f"ready-{index}", f"Ready {index}",
                      f"https://1.1.1.{index + 1}/live.m3u8", index + 1, stamp, stamp))
            db.execute("""
                INSERT INTO stream_sources
                  (match_id,source_id,label,url,priority,approved,enabled,health,
                   consecutive_failures,checked_at,updated_at)
                VALUES(?,?,?,?,?,0,1,'healthy',0,?,?)
            """, (match_id, "unapproved", "Unapproved",
                  "https://1.1.1.8/live.m3u8", 5, stamp, stamp))
        return kickoff

    def test_due_match_queues_one_warning_for_less_than_five_sources(self):
        kickoff = self._add_match()
        now = datetime.now(timezone.utc)
        first = main.monitor_pre_match_readiness(now)
        second = main.monitor_pre_match_readiness(now + timedelta(seconds=5))
        self.assertEqual(first["matches_examined"], 1)
        self.assertEqual(first["alerts_queued"], 1)
        self.assertEqual(second["alerts_queued"], 0)
        with main.connect() as db:
            row = db.execute(
                "SELECT ready_sources,missing_sources,alert_queued FROM pre_match_readiness_alerts WHERE match_id=?",
                ("upcoming-1",),
            ).fetchone()
        self.assertEqual(row["ready_sources"], 4)
        self.assertEqual(row["missing_sources"], 1)
        self.assertEqual(row["alert_queued"], 1)

    def test_far_future_and_finished_matches_are_not_monitored(self):
        future = datetime.now(timezone.utc) + timedelta(minutes=10)
        self._add_match("later", future)
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,scheduled_at,updated_at) VALUES(?,?,?,?,?,?)",
                ("finished", "Finished", "Cricket", "finished",
                 (datetime.now(timezone.utc) + timedelta(seconds=30)).isoformat(), main.utc_now()),
            )
        result = main.monitor_pre_match_readiness()
        self.assertEqual(result["matches_examined"], 0)
        self.assertEqual(result["alerts_queued"], 0)

    def test_telegram_alert_delivery_marks_success_and_omits_stream_urls(self):
        self._add_match()
        main.monitor_pre_match_readiness()
        with patch.object(main, "telegram_status", return_value={"configured": True, "enabled": True}), \
             patch.object(main, "send_telegram_message", return_value={"sent": True}) as send:
            result = main.dispatch_pre_match_readiness_alerts()
        self.assertEqual(result["sent"], 1)
        message = send.call_args.args[0]
        self.assertIn("Ready approved sources: 4/5", message)
        self.assertNotIn("https://", message)
        with main.connect() as db:
            row = db.execute(
                "SELECT sent_at FROM pre_match_readiness_alerts WHERE match_id='upcoming-1'"
            ).fetchone()
        self.assertIsNotNone(row["sent_at"])


if __name__ == "__main__":
    unittest.main()

"""Tests for trusted provider automatic match status transitions."""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import main
from app.match_status import (
    apply_status_transition, normalize_status_payload, sync_match_statuses,
)


class AutomaticMatchStatusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp.name, "status.sqlite3")
        self.env = patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": self.db_path}, clear=True)
        self.env.start()
        main.DB_PATH = Path(self.db_path)
        main.initialize_database()
        with main.connect() as db:
            db.execute("INSERT INTO matches(id,title,sport,status,scheduled_at,updated_at) VALUES(?,?,?,?,?,?)",
                       ("up-1","A vs B","Cricket","upcoming","2026-12-05T12:00:00+00:00",main.utc_now()))
            db.execute("INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                       ("live-1","C vs D","Cricket","live",main.utc_now()))

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_exact_upcoming_match_can_become_live(self):
        data = normalize_status_payload(
            {"match_id":"up-1","status":"live","source":"Trusted","source_version":"1",
             "started_at":"2026-12-05T12:05:00Z"},
            "up-1","upcoming")
        self.assertEqual(data["status"], "live")
        self.assertEqual(data["started_at"], "2026-12-05T12:05:00+00:00")
        self.assertTrue(apply_status_transition("up-1","upcoming",data,self.db_path))
        with main.connect() as db:
            row = db.execute("SELECT status,started_at FROM matches WHERE id='up-1'").fetchone()
        self.assertEqual(row["status"], "live")
        self.assertEqual(row["started_at"], "2026-12-05T12:05:00+00:00")

    def test_live_transition_requires_timezone_aware_actual_start(self):
        base = {"match_id":"up-1","status":"live","source":"Trusted"}
        with self.assertRaisesRegex(ValueError,"started_at_required"):
            normalize_status_payload(base,"up-1","upcoming")
        with self.assertRaisesRegex(ValueError,"started_at_timezone_required"):
            normalize_status_payload({**base,"started_at":"2026-12-05T12:00:00"},"up-1","upcoming")
        data = normalize_status_payload(
            {**base,"started_at":"2026-12-05T18:00:00+06:00"},"up-1","upcoming")
        self.assertEqual(data["started_at"],"2026-12-05T12:00:00+00:00")

    def test_live_match_requires_timezone_aware_finished_at(self):
        base = {"match_id":"live-1","status":"finished","source":"Trusted"}
        with self.assertRaisesRegex(ValueError,"finished_at_required"):
            normalize_status_payload(base,"live-1","live")
        with self.assertRaisesRegex(ValueError,"finished_at_timezone_required"):
            normalize_status_payload({**base,"finished_at":"2026-12-05T12:00:00"},"live-1","live")
        data = normalize_status_payload(
            {**base,"finished_at":"2026-12-05T18:00:00+06:00"},"live-1","live")
        self.assertEqual(data["finished_at"],"2026-12-05T12:00:00+00:00")
        self.assertTrue(apply_status_transition("live-1","live",data,self.db_path))
        with main.connect() as db:
            row = db.execute("SELECT status,finished_at,status_verified FROM matches WHERE id='live-1'").fetchone()
        self.assertEqual(row["status"],"finished")
        self.assertEqual(row["finished_at"],"2026-12-05T12:00:00+00:00")
        self.assertEqual(row["status_verified"],1)

    def test_wrong_id_unknown_status_and_regression_are_rejected(self):
        with self.assertRaisesRegex(ValueError,"provider_match_id_mismatch"):
            normalize_status_payload({"match_id":"other","status":"live","source":"Trusted"},"up-1","upcoming")
        with self.assertRaisesRegex(ValueError,"provider_status_unknown"):
            normalize_status_payload({"match_id":"up-1","status":"postponed","source":"Trusted"},"up-1","upcoming")
        unsupported = normalize_status_payload(
            {"match_id":"up-1","status":"finished","source":"Trusted",
             "finished_at":"2026-12-05T12:00:00Z"}, "up-1", "upcoming")
        self.assertIsNone(unsupported["status"])

    def test_compare_and_set_prevents_overwriting_owner_change(self):
        with main.connect() as db:
            db.execute("UPDATE matches SET status='finished' WHERE id='up-1'")
        data={"status":"live","source":"Trusted","started_at":"2026-12-05T12:05:00+00:00","finished_at":None}
        self.assertFalse(apply_status_transition("up-1","upcoming",data,self.db_path))

    def test_worker_status_poll_is_opt_in(self):
        result=asyncio.run(sync_match_statuses())
        self.assertFalse(result["enabled"])
        self.assertEqual(result["checked"],0)

    def test_invalid_or_naive_timestamp_never_changes_live_match(self):
        for stamp in ("not-a-date","2026-12-05T12:00:00"):
            with self.assertRaises(ValueError):
                normalize_status_payload({"match_id":"live-1","status":"finished","source":"Trusted",
                                          "finished_at":stamp},"live-1","live")
        with main.connect() as db:
            self.assertEqual(db.execute("SELECT status FROM matches WHERE id='live-1'").fetchone()[0],"live")

    def test_match_input_rejects_timezone_naive_schedule(self):
        base = {"id":"tz-1","title":"A vs B","sport":"Cricket","status":"upcoming",
                "scheduled_at":"2026-12-05T12:00:00"}
        with self.assertRaisesRegex(ValueError, "scheduled_at_timezone_required"):
            main.MatchInput(**base)
        valid = main.MatchInput(**{**base,"scheduled_at":"2026-12-05T18:00:00+06:00"})
        self.assertEqual(valid.scheduled_at,"2026-12-05T18:00:00+06:00")

    def test_admin_status_control_is_off_by_default(self):
        result = main.get_match_status_automation()
        self.assertFalse(result["enabled"])
        self.assertFalse(result["provider_enabled"])

    def test_admin_cannot_enable_status_without_shared_provider(self):
        with self.assertRaises(main.HTTPException) as raised:
            main.update_match_status_automation(main.MatchStatusAutomationInput(enabled=True))
        self.assertEqual(raised.exception.status_code, 409)

    def test_admin_can_keep_status_automation_disabled(self):
        result = main.update_match_status_automation(main.MatchStatusAutomationInput(enabled=False))
        self.assertFalse(result["enabled"])
        with main.connect() as db:
            row = db.execute(
                "SELECT value FROM settings WHERE key='match_status_automation_enabled'"
            ).fetchone()
        self.assertEqual(row["value"], "0")


if __name__ == "__main__":
    unittest.main()

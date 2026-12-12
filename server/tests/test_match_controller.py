"""Tests for the isolated Match Controller bot/outbox."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import main
from app.match_status import apply_status_transition
from app import match_controller


class MatchControllerOutboxTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp.name, "controller.sqlite3")
        self.env = patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": self.db_path}, clear=True)
        self.env.start()
        main.DB_PATH = Path(self.db_path)
        match_controller.DB_PATH = Path(self.db_path)
        main.initialize_database()
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,scheduled_at,updated_at) "
                "VALUES(?,?,?,?,?,?)",
                ("match-1", "Bangladesh vs India", "cricket", "upcoming",
                 "2026-12-13T14:00:00+00:00", main.utc_now()),
            )

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_live_transition_queues_one_durable_controller_event(self):
        transition = {
            "status": "live", "source": "Trusted Provider",
            "started_at": "2026-12-13T14:02:00+00:00", "finished_at": None,
        }
        self.assertTrue(apply_status_transition("match-1", "upcoming", transition, self.db_path))
        self.assertFalse(apply_status_transition("match-1", "upcoming", transition, self.db_path))
        with main.connect() as db:
            rows = db.execute(
                "SELECT match_id,previous_status,new_status,match_title,sent_at,transition_at "
                "FROM match_controller_outbox"
            ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["match_id"], "match-1")
        self.assertEqual(rows[0]["previous_status"], "upcoming")
        self.assertEqual(rows[0]["new_status"], "live")
        self.assertEqual(rows[0]["match_title"], "Bangladesh vs India")
        self.assertIsNone(rows[0]["sent_at"])
        self.assertEqual(rows[0]["transition_at"], "2026-12-13T14:02:00+00:00")

    def test_finished_transition_queues_event_with_exact_match_id(self):
        with main.connect() as db:
            db.execute("UPDATE matches SET status='live' WHERE id='match-1'")
        transition = {
            "status": "finished", "source": "Trusted Provider",
            "finished_at": "2026-12-13T16:00:00+00:00",
        }
        self.assertTrue(apply_status_transition("match-1", "live", transition, self.db_path))
        with main.connect() as db:
            row = db.execute(
                "SELECT match_id,previous_status,new_status FROM match_controller_outbox"
            ).fetchone()
        self.assertEqual(tuple(row), ("match-1", "live", "finished"))

    def test_worker_can_own_status_engine_before_bot_token_is_configured(self):
        with patch.dict(os.environ, {"CRICKET_GURU_MATCH_CONTROLLER_ENABLED": "1"}, clear=True):
            self.assertTrue(match_controller.worker_enabled())
            self.assertFalse(match_controller.configured())

    def test_bot_is_disabled_without_its_own_enable_flag(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(match_controller.worker_enabled())
            self.assertFalse(match_controller.configured())

    def test_controller_reuses_existing_telegram_bot_configuration(self):
        env = {
            "CRICKET_GURU_MATCH_CONTROLLER_ENABLED": "1",
            "CRICKET_GURU_TELEGRAM_ENABLED": "1",
            "CRICKET_GURU_TELEGRAM_BOT_TOKEN": "existing-token",
            "CRICKET_GURU_TELEGRAM_CHAT_ID": "123456",
            "CRICKET_GURU_TELEGRAM_OWNER_USER_ID": "123456",
        }
        with patch.dict(os.environ, env, clear=True):
            self.assertTrue(match_controller.configured())
            self.assertEqual(match_controller.BOT_TOKEN_ENV, "CRICKET_GURU_TELEGRAM_BOT_TOKEN")
            self.assertEqual(match_controller.CHAT_ID_ENV, "CRICKET_GURU_TELEGRAM_CHAT_ID")


if __name__ == "__main__":
    unittest.main()

"""Telegram Owner commands for reviewing discovered stream candidates."""
import asyncio
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import discovery, main


class TelegramDiscoveryCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = os.path.join(self.temp.name, "cricket_guru.sqlite3")
        self.env = patch.dict(os.environ, {
            "CRICKET_GURU_DB_PATH": self.database,
            "CRICKET_GURU_OWNER_TOKEN": "owner-secret",
            "CRICKET_GURU_DISCOVERY_TOKEN": "agent-secret",
        }, clear=True)
        self.env.start()
        main.DB_PATH = Path(self.database)
        main.initialize_database()
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                ("upcoming-1", "Upcoming match", "Cricket", "upcoming", main.utc_now()),
            )
        discovery.ensure_schema()
        self.candidate = discovery.submit_discovered_source(
            discovery.DiscoveredSourceInput(
                match_id="upcoming-1",
                label="Preview feed",
                url="https://example.com/live/index.m3u8",
                quality="720p",
                discovery_method="configured_provider",
            ),
            authorization="Bearer agent-secret",
        )

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def _confirm(self, request_text):
        match = re.search(r"/confirm ([A-F0-9]{6})", request_text)
        self.assertIsNotNone(match, request_text)
        return asyncio.run(
            main.handle_telegram_admin_command(f"/confirm {match.group(1)}", "12345")
        )

    def test_pending_command_lists_candidate_without_exposing_full_url(self):
        response = asyncio.run(
            main.handle_telegram_admin_command("/discovery_pending 5", "12345")
        )
        self.assertIn(self.candidate["discovery_id"], response)
        self.assertIn("upcoming-1", response)
        self.assertIn("example.com", response)
        self.assertNotIn("https://example.com", response)

    def test_accept_requires_confirmation_and_does_not_register_or_publish(self):
        request = asyncio.run(
            main.handle_telegram_admin_command(
                f"/discovery_accept {self.candidate['discovery_id']} checked_by_owner",
                "12345",
            )
        )
        self.assertIn("CONFIRMATION REQUIRED", request)
        with discovery.db_connect() as db:
            row = db.execute(
                "SELECT status FROM discovered_stream_sources WHERE discovery_id=?",
                (self.candidate["discovery_id"],),
            ).fetchone()
        self.assertEqual(row["status"], "pending")

        confirmed = self._confirm(request)
        self.assertIn("accepted", confirmed.lower())
        with discovery.db_connect() as db:
            row = db.execute(
                "SELECT status,registered_source_id FROM discovered_stream_sources WHERE discovery_id=?",
                (self.candidate["discovery_id"],),
            ).fetchone()
        self.assertEqual(row["status"], "accepted")
        self.assertIsNone(row["registered_source_id"])
        with main.connect() as db:
            count = db.execute(
                "SELECT COUNT(*) AS n FROM stream_sources WHERE match_id='upcoming-1'"
            ).fetchone()["n"]
        self.assertEqual(count, 0)

    def test_registration_requires_separate_confirmation_and_stays_unapproved(self):
        discovery.review_discovered_source(
            self.candidate["discovery_id"],
            discovery.DiscoveryReviewInput(decision="accept", note="Owner reviewed"),
            authorization="Bearer owner-secret",
        )
        request = asyncio.run(
            main.handle_telegram_admin_command(
                f"/discovery_register {self.candidate['discovery_id']}", "12345"
            )
        )
        self.assertIn("CONFIRMATION REQUIRED", request)
        confirmed = self._confirm(request)
        self.assertIn("approved=False", confirmed)
        self.assertIn("viewer_eligible=False", confirmed)
        with main.connect() as db:
            row = db.execute(
                "SELECT approved,health FROM stream_sources WHERE match_id='upcoming-1'",
            ).fetchone()
        self.assertEqual(row["approved"], 0)
        self.assertEqual(row["health"], "pending")

    def test_reject_requires_confirmation(self):
        request = asyncio.run(
            main.handle_telegram_admin_command(
                f"/discovery_reject {self.candidate['discovery_id']} not_relevant",
                "12345",
            )
        )
        confirmed = self._confirm(request)
        self.assertIn("rejected", confirmed.lower())
        with discovery.db_connect() as db:
            row = db.execute(
                "SELECT status FROM discovered_stream_sources WHERE discovery_id=?",
                (self.candidate["discovery_id"],),
            ).fetchone()
        self.assertEqual(row["status"], "rejected")

    def test_invalid_discovery_id_is_rejected(self):
        response = asyncio.run(
            main.handle_telegram_admin_command("/discovery_accept invalid", "12345")
        )
        self.assertIn("Usage:", response)


if __name__ == "__main__":
    unittest.main()

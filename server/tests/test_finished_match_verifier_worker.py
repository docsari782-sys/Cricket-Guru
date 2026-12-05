"""Tests for the existing trusted match verifier and its worker integration."""
import asyncio
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app import main


class FinishedMatchVerifierWorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_db_path = main.DB_PATH
        self.old_interval = main.VERIFIER_CHECK_INTERVAL_SECONDS
        self.db_path = Path(self.temp.name) / "verifier.sqlite3"
        main.DB_PATH = self.db_path
        main.VERIFIER_CHECK_INTERVAL_SECONDS = 60
        main.initialize_database()
        with main.connect() as db:
            db.execute(
                """INSERT INTO matches
                   (id,title,sport,status,finished_at,updated_at)
                   VALUES(?,?,?,?,?,?)""",
                ("finished-1", "Bangladesh v India", "Cricket", "finished",
                 datetime.now(timezone.utc).isoformat(), datetime.now(timezone.utc).isoformat()),
            )
            db.execute(
                """INSERT INTO matches
                   (id,title,sport,status,scheduled_at,updated_at)
                   VALUES(?,?,?,?,?,?)""",
                ("upcoming-1", "Upcoming match", "Cricket", "upcoming",
                 datetime.now(timezone.utc).isoformat(), datetime.now(timezone.utc).isoformat()),
            )

    def tearDown(self):
        main.DB_PATH = self.old_db_path
        main.VERIFIER_CHECK_INTERVAL_SECONDS = self.old_interval
        self.temp.cleanup()

    def test_trusted_provider_confirmation_marks_only_exact_finished_match(self):
        provider = AsyncMock(return_value={
            "verified": True, "source": "Trusted Results Provider", "reason": "confirmed"
        })
        with patch.object(main, "verify_with_provider", new=provider):
            asyncio.run(main.verify_pending_matches())

        provider.assert_awaited_once()
        self.assertEqual(provider.await_args.args[0], "finished-1")
        with main.connect() as db:
            finished = db.execute(
                "SELECT status_verified,verification_source,verified_at FROM matches WHERE id='finished-1'"
            ).fetchone()
            upcoming = db.execute(
                "SELECT status_verified FROM matches WHERE id='upcoming-1'"
            ).fetchone()
        self.assertEqual(finished["status_verified"], 1)
        self.assertEqual(finished["verification_source"], "Trusted Results Provider")
        self.assertIsNotNone(finished["verified_at"])
        self.assertEqual(upcoming["status_verified"], 0)

    def test_unconfirmed_provider_result_never_marks_match_verified(self):
        provider = AsyncMock(return_value={
            "verified": False, "reason": "provider_did_not_confirm_exact_match"
        })
        with patch.object(main, "verify_with_provider", new=provider):
            asyncio.run(main.verify_pending_matches())
        with main.connect() as db:
            row = db.execute(
                "SELECT status_verified,verification_error FROM matches WHERE id='finished-1'"
            ).fetchone()
        self.assertEqual(row["status_verified"], 0)
        self.assertEqual(row["verification_error"], "provider_did_not_confirm_exact_match")

    def test_recently_checked_match_respects_existing_retry_interval(self):
        with main.connect() as db:
            db.execute(
                "UPDATE matches SET verification_checked_at=? WHERE id='finished-1'",
                (datetime.now(timezone.utc).isoformat(),),
            )
        provider = AsyncMock(return_value={
            "verified": False, "reason": "provider_did_not_confirm_exact_match"
        })
        with patch.object(main, "verify_with_provider", new=provider):
            asyncio.run(main.verify_pending_matches())
        provider.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()

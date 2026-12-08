"""Owner-approved AI match creation tests."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.approvals import router
from app import security


class AIMatchCreationApprovalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "matches.sqlite3"
        self.env = patch.dict(os.environ, {
            "CRICKET_GURU_DB_PATH": str(self.db_path),
            "CRICKET_GURU_OWNER_TOKEN": "owner-test-secret",
        }, clear=False)
        self.env.start()
        import sqlite3
        with sqlite3.connect(self.db_path) as db:
            db.execute("""
                CREATE TABLE matches (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, sport TEXT NOT NULL,
                    status TEXT NOT NULL, scheduled_at TEXT, finished_at TEXT,
                    stream_url TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, level TEXT, event TEXT,
                    details TEXT, created_at TEXT
                )
            """)
        security.set_emergency_lock(False)
        app = FastAPI()
        app.include_router(router)
        self.client = TestClient(app)
        self.owner = {"Authorization": "Bearer owner-test-secret"}

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def _proposal(self, scheduled_at="2026-12-10T14:30:00+06:00"):
        return self.client.post("/v1/ai/actions/propose", headers=self.owner, json={
            "action": "match_create",
            "match_id": "match_test_001",
            "target_value": (
                '{"title":"Bangladesh vs India","sport":"Cricket",'
                '"status":"upcoming","scheduled_at":"' + scheduled_at + '"}'
            ),
            "reason": "Owner requested a new upcoming match",
        })

    def test_match_is_created_only_after_owner_confirmation(self):
        proposal = self._proposal()
        self.assertEqual(proposal.status_code, 200, proposal.text)
        body = proposal.json()
        self.assertEqual(body["status"], "pending")
        import sqlite3
        with sqlite3.connect(self.db_path) as db:
            self.assertIsNone(db.execute("SELECT id FROM matches WHERE id='match_test_001'").fetchone())
        approved = self.client.post(
            f"/v1/ai/actions/{body['action_id']}/approve",
            headers=self.owner, json={"confirmation": body["confirmation"]},
        )
        self.assertEqual(approved.status_code, 200, approved.text)
        with sqlite3.connect(self.db_path) as db:
            row = db.execute(
                "SELECT title,sport,status,scheduled_at,stream_url FROM matches WHERE id='match_test_001'"
            ).fetchone()
        self.assertEqual(row[0], "Bangladesh vs India")
        self.assertEqual(row[1], "Cricket")
        self.assertEqual(row[2], "upcoming")
        self.assertEqual(row[4], "")

    def test_match_creation_rejects_timezone_naive_schedule(self):
        response = self._proposal("2026-12-10T14:30:00")
        self.assertEqual(response.status_code, 422)

    def test_match_creation_rejects_duplicate_id(self):
        import sqlite3
        with sqlite3.connect(self.db_path) as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,scheduled_at,updated_at) VALUES(?,?,?,?,?,?)",
                ("match_test_001", "Existing", "Cricket", "upcoming",
                 "2026-12-10T14:30:00+06:00", "2026-12-08T00:00:00+00:00"),
            )
        response = self._proposal()
        self.assertEqual(response.status_code, 409)


if __name__ == "__main__":
    unittest.main()

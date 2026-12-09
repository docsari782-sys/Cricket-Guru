import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from app import ai_action_approvals as approvals


class OwnerActionApprovalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": str(Path(self.temp.name) / "actions.sqlite3")})
        self.env.start()
        self.auth = patch.object(approvals, "require_owner_access")
        self.auth.start()

    def tearDown(self):
        self.auth.stop()
        self.env.stop()
        self.temp.cleanup()

    def test_match_creation_is_only_queued_until_owner_approval(self):
        proposal = approvals.create_action_request("create_match", {
            "title": "Bangladesh vs South Africa", "sport": "Cricket",
            "status": "upcoming", "scheduled_at": "2026-12-12T14:00:00+06:00",
        })
        self.assertEqual(proposal["status"], "pending_owner_approval")
        self.assertFalse(proposal["executed"])
        with approvals._db() as db:
            row = db.execute("SELECT arguments_json,status FROM ai_owner_action_requests WHERE action_id=?",
                             (proposal["action_id"],)).fetchone()
        args = json.loads(row["arguments_json"])
        self.assertEqual(args["scheduled_at"], "2026-12-12T08:00:00Z")
        self.assertEqual(row["status"], "pending_owner_approval")

    def test_approval_requires_exact_confirmation_and_executes_once(self):
        proposal = approvals.create_action_request("create_match", {
            "title": "Team A vs Team B", "sport": "Cricket",
            "status": "upcoming", "scheduled_at": "2026-12-12T14:00:00Z",
        })
        wrong = approvals.ActionReview(decision="approve", confirmation="yes")
        with self.assertRaises(HTTPException) as denied:
            approvals.review_action_request(proposal["action_id"], wrong, "Bearer owner")
        self.assertEqual(denied.exception.status_code, 403)

        result = {"created": True, "verified": True, "match_id": "cg-ai-test"}
        with patch.object(approvals, "_execute", return_value=result) as execute:
            approved = approvals.review_action_request(
                proposal["action_id"],
                approvals.ActionReview(decision="approve", confirmation=proposal["confirmation_phrase"]),
                "Bearer owner",
            )
            self.assertEqual(approved["status"], "executed")
            self.assertTrue(approved["verified"])
            execute.assert_called_once()
            with self.assertRaises(HTTPException) as replay:
                approvals.review_action_request(
                    proposal["action_id"],
                    approvals.ActionReview(decision="approve", confirmation=proposal["confirmation_phrase"]),
                    "Bearer owner",
                )
            self.assertEqual(replay.exception.status_code, 409)

    def test_rejection_never_executes(self):
        proposal = approvals.create_action_request("create_match", {
            "title": "Team C vs Team D", "sport": "Cricket",
            "status": "upcoming", "scheduled_at": "2026-12-12T14:00:00Z",
        })
        with patch.object(approvals, "_execute") as execute:
            result = approvals.review_action_request(
                proposal["action_id"],
                approvals.ActionReview(decision="reject", confirmation=proposal["confirmation_phrase"]),
                "Bearer owner",
            )
        self.assertEqual(result["status"], "rejected")
        execute.assert_not_called()

    def test_invalid_timezone_and_unknown_fields_are_rejected(self):
        with self.assertRaises(ValueError):
            approvals.create_action_request("create_match", {
                "title": "Team E vs Team F", "sport": "Cricket",
                "status": "upcoming", "scheduled_at": "2026-12-12T14:00:00",
            })
        with self.assertRaises(ValueError):
            approvals.create_action_request("create_match", {
                "title": "Team E vs Team F", "sport": "Cricket",
                "status": "upcoming", "scheduled_at": "2026-12-12T14:00:00Z",
                "stream_url": "https://example.invalid/live.m3u8",
            })

    def test_expired_action_cannot_be_approved(self):
        proposal = approvals.create_action_request("create_match", {
            "title": "Team G vs Team H", "sport": "Cricket",
            "status": "upcoming", "scheduled_at": "2026-12-12T14:00:00Z",
        })
        with approvals._db() as db:
            db.execute("UPDATE ai_owner_action_requests SET expires_at=0 WHERE action_id=?",
                       (proposal["action_id"],))
        with self.assertRaises(HTTPException) as expired:
            approvals.review_action_request(
                proposal["action_id"],
                approvals.ActionReview(decision="approve", confirmation=proposal["confirmation_phrase"]),
                "Bearer owner",
            )
        self.assertEqual(expired.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()

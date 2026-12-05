"""Tests for Owner-approved AI action controls."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi import HTTPException
from app import approvals, security


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {
            "CRICFY_DB_PATH": str(Path(self.temp.name) / "approval.sqlite3"),
            "CRICFY_OWNER_TOKEN": "owner-approval-secret",
        }, clear=False)
        self.env.start()
        security.set_emergency_lock(False)
        with approvals._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,level TEXT,event TEXT,details TEXT,created_at TEXT)")

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_proposal_does_not_execute_until_explicit_approval(self):
        result = approvals.propose_action(
            approvals.ActionProposal(action="bot_stop", reason="Stop bot for maintenance"),
            "Bearer owner-approval-secret")
        self.assertEqual(result["status"], "pending")
        with approvals._db() as db:
            self.assertIsNone(db.execute("SELECT value FROM settings WHERE key='bot_enabled'").fetchone())
        done = approvals.approve_action(
            result["action_id"],
            approvals.ActionApproval(confirmation=result["confirmation"]),
            "Bearer owner-approval-secret")
        self.assertEqual(done["status"], "executed")
        with approvals._db() as db:
            self.assertEqual(db.execute("SELECT value FROM settings WHERE key='bot_enabled'").fetchone()[0], "0")

    def test_wrong_confirmation_does_not_execute(self):
        result = approvals.propose_action(
            approvals.ActionProposal(action="maintenance_on", reason="Pause automation safely"),
            "Bearer owner-approval-secret")
        with self.assertRaises(HTTPException) as err:
            approvals.approve_action(result["action_id"], approvals.ActionApproval(confirmation="wrong"),
                                     "Bearer owner-approval-secret")
        self.assertEqual(err.exception.status_code, 403)

    def test_approval_is_single_use(self):
        result = approvals.propose_action(
            approvals.ActionProposal(action="bot_start", reason="Resume automation"),
            "Bearer owner-approval-secret")
        body = approvals.ActionApproval(confirmation=result["confirmation"])
        approvals.approve_action(result["action_id"], body, "Bearer owner-approval-secret")
        with self.assertRaises(HTTPException) as err:
            approvals.approve_action(result["action_id"], body, "Bearer owner-approval-secret")
        self.assertEqual(err.exception.status_code, 409)

    def test_owner_auth_and_emergency_lock_are_enforced(self):
        with self.assertRaises(HTTPException):
            approvals.propose_action(
                approvals.ActionProposal(action="bot_start", reason="Resume automation"), "Bearer bad")
        security.set_emergency_lock(True)
        with self.assertRaises(HTTPException) as err:
            approvals.propose_action(
                approvals.ActionProposal(action="bot_start", reason="Resume automation"),
                "Bearer owner-approval-secret")
        self.assertEqual(err.exception.status_code, 423)

    def test_cancelled_proposal_cannot_be_approved(self):
        result = approvals.propose_action(
            approvals.ActionProposal(action="maintenance_off", reason="Resume service"),
            "Bearer owner-approval-secret")
        approvals.cancel_action(result["action_id"], approvals.ActionCancellation(),
                                "Bearer owner-approval-secret")
        with self.assertRaises(HTTPException) as err:
            approvals.approve_action(result["action_id"],
                approvals.ActionApproval(confirmation=result["confirmation"]),
                "Bearer owner-approval-secret")
        self.assertEqual(err.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()

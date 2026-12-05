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


    def _create_eligible_source(self):
        from datetime import datetime, timezone
        with approvals._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS stream_sources(
                match_id TEXT,source_id TEXT,approved INTEGER,enabled INTEGER,
                health TEXT,checked_at TEXT,priority INTEGER,updated_at TEXT,
                PRIMARY KEY(match_id,source_id))""")
            db.execute(
                "INSERT OR REPLACE INTO stream_sources VALUES(?,?,?,?,?,?,?,?)",
                ("match-A", "backup-A", 1, 1, "healthy",
                 datetime.now(timezone.utc).isoformat(), 50, datetime.now(timezone.utc).isoformat()),
            )

    def test_stream_priority_requires_exact_match_eligible_source_and_owner_approval(self):
        self._create_eligible_source()
        proposal = approvals.propose_action(
            approvals.ActionProposal(
                action="stream_priority_set", match_id="match-A",
                source_id="backup-A", target_priority=1,
                reason="Promote verified backup for this exact match"),
            "Bearer owner-approval-secret")
        with approvals._db() as db:
            self.assertEqual(db.execute(
                "SELECT priority FROM stream_sources WHERE match_id=? AND source_id=?",
                ("match-A", "backup-A")).fetchone()[0], 50)
        done = approvals.approve_action(
            proposal["action_id"],
            approvals.ActionApproval(confirmation=proposal["confirmation"]),
            "Bearer owner-approval-secret")
        self.assertEqual(done["status"], "executed")
        with approvals._db() as db:
            self.assertEqual(db.execute(
                "SELECT priority FROM stream_sources WHERE match_id=? AND source_id=?",
                ("match-A", "backup-A")).fetchone()[0], 1)

    def test_stream_priority_rejects_source_from_other_match_or_stale_health(self):
        self._create_eligible_source()
        with self.assertRaises(HTTPException) as wrong_match:
            approvals.propose_action(
                approvals.ActionProposal(
                    action="stream_priority_set", match_id="match-B",
                    source_id="backup-A", target_priority=1,
                    reason="Promote a backup source"),
                "Bearer owner-approval-secret")
        self.assertEqual(wrong_match.exception.status_code, 404)
        with approvals._db() as db:
            db.execute("UPDATE stream_sources SET checked_at='2000-01-01T00:00:00+00:00'")
        with self.assertRaises(HTTPException) as stale:
            approvals.propose_action(
                approvals.ActionProposal(
                    action="stream_priority_set", match_id="match-A",
                    source_id="backup-A", target_priority=1,
                    reason="Promote a backup source"),
                "Bearer owner-approval-secret")
        self.assertEqual(stale.exception.status_code, 409)


    def test_stream_priority_revalidates_source_at_approval_time(self):
        self._create_eligible_source()
        proposal = approvals.propose_action(
            approvals.ActionProposal(
                action="stream_priority_set", match_id="match-A",
                source_id="backup-A", target_priority=1,
                reason="Promote verified backup for this exact match"),
            "Bearer owner-approval-secret")
        with approvals._db() as db:
            db.execute("UPDATE stream_sources SET health='unhealthy' WHERE match_id='match-A' AND source_id='backup-A'")
        with self.assertRaises(HTTPException) as rejected:
            approvals.approve_action(
                proposal["action_id"],
                approvals.ActionApproval(confirmation=proposal["confirmation"]),
                "Bearer owner-approval-secret")
        self.assertEqual(rejected.exception.status_code, 409)
        with approvals._db() as db:
            self.assertEqual(db.execute(
                "SELECT priority FROM stream_sources WHERE match_id='match-A' AND source_id='backup-A'"
            ).fetchone()[0], 50)
            self.assertEqual(db.execute(
                "SELECT status FROM ai_action_approvals WHERE action_id=?",
                (proposal["action_id"],)).fetchone()[0], "pending")


    def _create_pending_or_disabled_source(self, *, approved, enabled, health="healthy"):
        from datetime import datetime, timezone
        with approvals._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS stream_sources(
                match_id TEXT,source_id TEXT,approved INTEGER,enabled INTEGER,
                health TEXT,checked_at TEXT,priority INTEGER,updated_at TEXT,
                PRIMARY KEY(match_id,source_id))""")
            db.execute(
                "INSERT OR REPLACE INTO stream_sources VALUES(?,?,?,?,?,?,?,?)",
                ("match-A", "source-A", int(approved), int(enabled), health,
                 datetime.now(timezone.utc).isoformat(), 50, datetime.now(timezone.utc).isoformat()),
            )

    def test_source_approval_requires_fresh_healthy_exact_match_and_owner_confirmation(self):
        self._create_pending_or_disabled_source(approved=False, enabled=True)
        proposal = approvals.propose_action(
            approvals.ActionProposal(
                action="stream_source_approve", match_id="match-A", source_id="source-A",
                reason="Owner reviewed this exact match source"),
            "Bearer owner-approval-secret")
        with approvals._db() as db:
            self.assertEqual(db.execute(
                "SELECT approved FROM stream_sources WHERE match_id='match-A' AND source_id='source-A'"
            ).fetchone()[0], 0)
        done = approvals.approve_action(
            proposal["action_id"], approvals.ActionApproval(confirmation=proposal["confirmation"]),
            "Bearer owner-approval-secret")
        self.assertEqual(done["status"], "executed")
        with approvals._db() as db:
            self.assertEqual(tuple(db.execute(
                "SELECT approved,enabled FROM stream_sources WHERE match_id='match-A' AND source_id='source-A'"
            ).fetchone()), (1, 1))

    def test_source_enable_requires_prior_approval_and_fresh_health(self):
        self._create_pending_or_disabled_source(approved=True, enabled=False)
        proposal = approvals.propose_action(
            approvals.ActionProposal(
                action="stream_source_enable", match_id="match-A", source_id="source-A",
                reason="Enable approved healthy backup for this match"),
            "Bearer owner-approval-secret")
        done = approvals.approve_action(
            proposal["action_id"], approvals.ActionApproval(confirmation=proposal["confirmation"]),
            "Bearer owner-approval-secret")
        self.assertEqual(done["status"], "executed")
        with approvals._db() as db:
            self.assertEqual(db.execute(
                "SELECT enabled FROM stream_sources WHERE match_id='match-A' AND source_id='source-A'"
            ).fetchone()[0], 1)

    def test_source_approval_rejects_unhealthy_candidate(self):
        self._create_pending_or_disabled_source(approved=False, enabled=True, health="unhealthy")
        with self.assertRaises(HTTPException) as rejected:
            approvals.propose_action(
                approvals.ActionProposal(
                    action="stream_source_approve", match_id="match-A", source_id="source-A",
                    reason="Try to approve unhealthy source"),
                "Bearer owner-approval-secret")
        self.assertEqual(rejected.exception.status_code, 409)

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

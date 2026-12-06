"""Tests for temporary Owner-controlled AI Developer access."""
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from app import ai_developer_access as access
from app import security


class AIDeveloperAccessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {
            "CRICKET_GURU_DB_PATH": str(Path(self.temp.name) / "developer.sqlite3"),
            "CRICKET_GURU_OWNER_TOKEN": "owner-test-secret",
        }, clear=False)
        self.env.start()
        security.set_emergency_lock(False)

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_access_is_off_by_default_and_owner_only(self):
        status = access.developer_access_status("Bearer owner-test-secret")
        self.assertFalse(status["enabled"])
        self.assertIsNone(status["session"])
        self.assertFalse(status["credential_disclosed"])
        with self.assertRaises(HTTPException) as denied:
            access.developer_access_status("Bearer wrong")
        self.assertEqual(denied.exception.status_code, 401)

    def test_grant_returns_one_time_separate_credential_and_scope(self):
        result = access.grant_developer_access(
            access.GrantRequest(duration_minutes=15, scopes=["diagnostics_read"]),
            "Bearer owner-test-secret",
        )
        token = result["credential"]
        self.assertTrue(result["enabled"])
        self.assertEqual(result["scopes"], ["diagnostics_read"])
        self.assertTrue(result["credential_disclosed_once"])
        self.assertNotEqual(token, "owner-test-secret")
        with access._db() as db:
            row = db.execute(
                "SELECT token_hash,status FROM ai_developer_sessions WHERE session_id=?",
                (result["session_id"],),
            ).fetchone()
        self.assertEqual(row["token_hash"], hashlib.sha256(token.encode()).hexdigest())
        self.assertNotIn(token, str(access.developer_access_status("Bearer owner-test-secret")))
        permitted = access.require_ai_developer_scope("Bearer " + token, "diagnostics_read")
        self.assertEqual(permitted["session_id"], result["session_id"])
        with self.assertRaises(HTTPException) as denied:
            access.require_ai_developer_scope("Bearer " + token, "change_proposals")
        self.assertEqual(denied.exception.status_code, 403)

    def test_revoke_immediately_invalidates_token(self):
        grant = access.grant_developer_access(
            access.GrantRequest(scopes=["diagnostics_read"]), "Bearer owner-test-secret"
        )
        result = access.revoke_developer_access(
            access.RevokeRequest(reason="Owner disabled access"), "Bearer owner-test-secret"
        )
        self.assertTrue(result["revoked"])
        with self.assertRaises(HTTPException) as denied:
            access.require_ai_developer_scope("Bearer " + grant["credential"], "diagnostics_read")
        self.assertEqual(denied.exception.status_code, 401)
        self.assertFalse(access.developer_access_status("Bearer owner-test-secret")["enabled"])

    def test_new_grant_replaces_previous_session(self):
        first = access.grant_developer_access(
            access.GrantRequest(), "Bearer owner-test-secret"
        )
        second = access.grant_developer_access(
            access.GrantRequest(), "Bearer owner-test-secret"
        )
        with self.assertRaises(HTTPException):
            access.require_ai_developer_scope("Bearer " + first["credential"], "diagnostics_read")
        self.assertTrue(access.require_ai_developer_scope(
            "Bearer " + second["credential"], "diagnostics_read"
        ))

    def test_expiry_and_emergency_lock_fail_closed(self):
        grant = access.grant_developer_access(
            access.GrantRequest(duration_minutes=1), "Bearer owner-test-secret"
        )
        with access._db() as db:
            db.execute(
                "UPDATE ai_developer_sessions SET expires_at=? WHERE session_id=?",
                (0, grant["session_id"]),
            )
        with self.assertRaises(HTTPException) as expired:
            access.require_ai_developer_scope("Bearer " + grant["credential"], "diagnostics_read")
        self.assertEqual(expired.exception.status_code, 401)

        security.set_emergency_lock(True)
        with self.assertRaises(HTTPException) as locked:
            access.grant_developer_access(access.GrantRequest(), "Bearer owner-test-secret")
        self.assertEqual(locked.exception.status_code, 423)

    def test_scope_check_requires_explicit_bearer_scheme(self):
        grant = access.grant_developer_access(
            access.GrantRequest(scopes=["diagnostics_read"]), "Bearer owner-test-secret"
        )
        with self.assertRaises(HTTPException) as missing_scheme:
            access.require_ai_developer_scope(grant["credential"], "diagnostics_read")
        self.assertEqual(missing_scheme.exception.status_code, 401)
        with self.assertRaises(HTTPException) as wrong_scheme:
            access.require_ai_developer_scope("Basic " + grant["credential"], "diagnostics_read")
        self.assertEqual(wrong_scheme.exception.status_code, 401)

    def test_emergency_lock_invalidates_existing_ai_session_immediately(self):
        grant = access.grant_developer_access(
            access.GrantRequest(scopes=["diagnostics_read"]), "Bearer owner-test-secret"
        )
        security.set_emergency_lock(True)
        with self.assertRaises(HTTPException) as locked:
            access.require_ai_developer_scope("Bearer " + grant["credential"], "diagnostics_read")
        self.assertEqual(locked.exception.status_code, 423)

    def test_grant_duration_is_bounded_by_schema(self):
        with self.assertRaises(ValueError):
            access.GrantRequest(duration_minutes=61)
        with self.assertRaises(ValueError):
            access.GrantRequest(duration_minutes=0)


    def test_owner_can_update_active_session_permissions_immediately(self):
        grant = access.grant_developer_access(
            access.GrantRequest(scopes=["diagnostics_read", "change_proposals"]),
            "Bearer owner-test-secret",
        )
        updated = access.update_developer_permissions(
            access.PermissionUpdateRequest(scopes=["diagnostics_read"]),
            "Bearer owner-test-secret",
        )
        self.assertEqual(updated["scopes"], ["diagnostics_read"])
        self.assertFalse(updated["credential_disclosed"])
        self.assertTrue(access.require_ai_developer_scope(
            "Bearer " + grant["credential"], "diagnostics_read"
        ))
        with self.assertRaises(HTTPException) as denied:
            access.require_ai_developer_scope(
                "Bearer " + grant["credential"], "change_proposals"
            )
        self.assertEqual(denied.exception.status_code, 403)
        status = access.developer_access_status("Bearer owner-test-secret")
        self.assertIn("permissions_updated", [item["event"] for item in status["recent_audit"]])

    def test_permission_update_is_owner_only_and_requires_active_session(self):
        with self.assertRaises(HTTPException) as missing:
            access.update_developer_permissions(
                access.PermissionUpdateRequest(scopes=["diagnostics_read"]),
                "Bearer owner-test-secret",
            )
        self.assertEqual(missing.exception.status_code, 409)
        grant = access.grant_developer_access(
            access.GrantRequest(scopes=["diagnostics_read"]),
            "Bearer owner-test-secret",
        )
        with self.assertRaises(HTTPException) as denied:
            access.update_developer_permissions(
                access.PermissionUpdateRequest(scopes=["change_proposals"]),
                "Bearer " + grant["credential"],
            )
        self.assertEqual(denied.exception.status_code, 401)

    def test_permission_update_rejects_empty_scope_list(self):
        with self.assertRaises(ValueError):
            access.PermissionUpdateRequest(scopes=[])


if __name__ == "__main__":
    unittest.main()

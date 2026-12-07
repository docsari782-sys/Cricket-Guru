"""Tests for owner-only authentication and persistent Emergency Lock."""
import os
import tempfile
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import main, security


class OwnerSecurityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "security.sqlite3")
        self.env = patch.dict(os.environ, {
            "CRICKET_GURU_DB_PATH": self.db_path,
            "CRICKET_GURU_OWNER_TOKEN": "owner-secret",
            "CRICKET_GURU_ADMIN_TOKEN": "legacy-secret",
            "CRICKET_GURU_ADMIN_USERNAME": "admin",
            "CRICKET_GURU_ADMIN_PASSWORD_HASH": "pbkdf2_sha256$310000$K96DeFf_dwkXFZIwVFm6ow$r8VPoQLW03w0yKWCFCewFDZSjjPtW9eAKNlT2GmNHKI",
            "CRICKET_GURU_ADMIN_SESSION_SECRET": "test-session-secret-that-is-long-enough-123456789",
        }, clear=False)
        self.env.start()
        self.firebase_context = security.firebase_id_token_context.set(None)
        self.session_token = security.issue_admin_session("admin")
        security.set_emergency_lock(False)

    def tearDown(self):
        security.firebase_id_token_context.reset(self.firebase_context)
        self.env.stop()
        self.temp.cleanup()

    def test_only_owner_credential_is_accepted(self):
        security.verify_owner(f"Bearer {self.session_token}")
        with self.assertRaises(HTTPException) as caught:
            security.verify_owner("Bearer owner-secret")
        self.assertEqual(caught.exception.status_code, 401)

    def test_http_owner_endpoint_rejects_owner_token_without_firebase_header(self):
        with TestClient(main.app) as client:
            response = client.get(
                "/v1/security/status",
                headers={"Authorization": "Bearer owner-secret"},
            )
        self.assertEqual(response.status_code, 401)

    def test_admin_username_password_login_issues_session(self):
        with TestClient(main.app) as client:
            response = client.post(
                "/v1/admin/auth/login",
                json={"username": "admin", "password": "XbzPkk3fcFVl07SiVPVDEbEc"},
            )
        self.assertEqual(response.status_code, 200)
        token = response.json()["access_token"]
        security.verify_admin_session(token)

    def test_admin_login_rejects_wrong_password(self):
        with TestClient(main.app) as client:
            response = client.post(
                "/v1/admin/auth/login",
                json={"username": "admin", "password": "wrong-password"},
            )
        self.assertEqual(response.status_code, 401)

    def test_http_owner_endpoint_accepts_username_password_session(self):
        with TestClient(main.app) as client:
            response = client.get(
                "/v1/security/status",
                headers={"Authorization": f"Bearer {self.session_token}"},
            )
        self.assertEqual(response.status_code, 200)

    def test_missing_firebase_id_token_is_rejected(self):
        with self.assertRaises(HTTPException) as caught:
            security.verify_firebase_id_token(None)
        self.assertEqual(caught.exception.status_code, 401)

    def test_missing_owner_firebase_uid_fails_closed(self):
        with patch.dict(os.environ, {"CRICKET_GURU_OWNER_FIREBASE_UID": ""}):
            with self.assertRaises(HTTPException) as caught:
                security.verify_firebase_id_token("unit-test-firebase-id-token")
        self.assertEqual(caught.exception.status_code, 503)

    def test_emergency_lock_blocks_privileged_operations(self):
        security.require_owner_access(f"Bearer {self.session_token}")
        security.set_emergency_lock(True)
        self.assertTrue(security.emergency_lock_status())
        with self.assertRaises(HTTPException) as caught:
            security.require_owner_access(f"Bearer {self.session_token}")
        self.assertEqual(caught.exception.status_code, 423)

    def test_security_status_endpoint_remains_available_during_emergency_lock(self):
        security.set_emergency_lock(True)
        status = main.security_status(f"Bearer {self.session_token}")
        self.assertTrue(status["owner_only"])
        self.assertTrue(status["emergency_lock"])

    def test_owner_can_authenticate_to_recover_during_lock(self):
        security.set_emergency_lock(True)
        security.verify_owner(f"Bearer {self.session_token}")
        security.set_emergency_lock(False)
        security.require_owner_access(f"Bearer {self.session_token}")
        self.assertFalse(security.emergency_lock_status())

    def test_repeated_owner_auth_failures_trigger_temporary_lockout(self):
        now = 10000.0
        for _ in range(security.OWNER_FAILURE_LIMIT):
            result = security.record_owner_auth_failure("203.0.113.42", now=now)
        self.assertTrue(result["blocked"])
        status = security.owner_rate_limit_status("203.0.113.42", now=now + 1)
        self.assertTrue(status["blocked"])
        self.assertGreater(status["retry_after"], 0)

    def test_owner_auth_lockout_expires(self):
        now = 20000.0
        for _ in range(security.OWNER_FAILURE_LIMIT):
            security.record_owner_auth_failure("198.51.100.17", now=now)
        status = security.owner_rate_limit_status(
            "198.51.100.17",
            now=now + security.OWNER_LOCKOUT_SECONDS + 1,
        )
        self.assertFalse(status["blocked"])

    def test_failure_counter_resets_when_shorter_lockout_expires(self):
        now = 40000.0
        with patch.object(security, "OWNER_FAILURE_WINDOW_SECONDS", 3600), patch.object(
            security, "OWNER_LOCKOUT_SECONDS", 60
        ):
            for _ in range(security.OWNER_FAILURE_LIMIT):
                security.record_owner_auth_failure("203.0.113.88", now=now)
            next_attempt = security.record_owner_auth_failure(
                "203.0.113.88", now=now + 61
            )
        self.assertFalse(next_attempt["blocked"])
        self.assertEqual(next_attempt["attempts"], 1)

    def test_rate_limit_stores_hashed_client_key_not_raw_ip(self):
        security.record_owner_auth_failure("192.0.2.99", now=30000.0)
        with sqlite3.connect(self.db_path) as db:
            row = db.execute("SELECT client_key FROM owner_auth_failures").fetchone()
        self.assertIsNotNone(row)
        self.assertNotEqual(row[0], "192.0.2.99")
        self.assertEqual(len(row[0]), 64)

    def test_lock_state_persists_in_database(self):
        security.set_emergency_lock(True)
        self.assertTrue(security.emergency_lock_status())


if __name__ == "__main__":
    unittest.main()

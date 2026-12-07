"""Tests for owner-only authentication and persistent Emergency Lock."""
import os
import tempfile
import sqlite3
import hashlib
import time
import re
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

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
            "CRICKET_GURU_OWNER_FIREBASE_UID": "owner-uid",
        }, clear=False)
        self.env.start()
        self.firebase_context = security.firebase_id_token_context.set("unit-test-firebase-id-token")
        self.firebase_verifier = patch.object(
            security, "verify_firebase_id_token", return_value={"uid": "owner-uid"}
        )
        self.firebase_verifier.start()
        self.owner_session_token = "test-owner-session-token"
        with security._connect() as db:
            security._ensure_email_otp_tables(db)
            db.execute(
                "INSERT INTO owner_sessions(token_hash,uid,expires_at,created_at) VALUES(?,?,?,?)",
                (hashlib.sha256(self.owner_session_token.encode()).hexdigest(),
                 "owner-uid", time.time() + 3600, time.time()),
            )
        security.set_emergency_lock(False)

    def tearDown(self):
        self.firebase_verifier.stop()
        security.firebase_id_token_context.reset(self.firebase_context)
        self.env.stop()
        self.temp.cleanup()

    def test_only_owner_credential_is_accepted(self):
        security.verify_owner("Bearer " + self.owner_session_token)
        security.verify_firebase_id_token.assert_called_with("unit-test-firebase-id-token")
        with self.assertRaises(HTTPException) as caught:
            security.verify_owner("Bearer legacy-secret")
        self.assertEqual(caught.exception.status_code, 401)

    def test_http_owner_endpoint_rejects_missing_firebase_header(self):
        self.firebase_verifier.stop()
        with TestClient(main.app) as client:
            response = client.get(
                "/v1/security/status",
                headers={"Authorization": "Bearer " + self.owner_session_token},
            )
        self.assertEqual(response.status_code, 401)

    def test_http_owner_endpoint_accepts_verified_firebase_and_owner_tokens(self):
        with patch.object(security, "verify_firebase_id_token", return_value={"uid": "owner-uid"}):
            with TestClient(main.app) as client:
                response = client.get(
                    "/v1/security/status",
                    headers={
                        "Authorization": "Bearer " + self.owner_session_token,
                        "X-Firebase-ID-Token": "valid-test-token",
                    },
                )
        self.assertEqual(response.status_code, 200)

    def test_email_otp_is_single_use_and_creates_short_lived_owner_session(self):
        smtp = MagicMock()
        smtp.__enter__.return_value = smtp
        smtp.__exit__.return_value = False
        settings = {
            "CRICKET_GURU_SMTP_HOST": "smtp.gmail.com",
            "CRICKET_GURU_SMTP_PORT": "587",
            "CRICKET_GURU_SMTP_USER": "sender@example.com",
            "CRICKET_GURU_SMTP_PASSWORD": "app-password",
            "CRICKET_GURU_SMTP_FROM": "sender@example.com",
        }
        with patch.dict(os.environ, settings), patch.object(
            security.smtplib, "SMTP", return_value=smtp
        ), patch.object(
            security, "verify_firebase_id_token",
            return_value={"uid": "owner-uid", "email": "owner@example.com"},
        ):
            result = security.send_owner_email_otp("firebase-token")
            self.assertTrue(result["sent"])
            message = smtp.send_message.call_args.args[0]
            code = re.search(r"(?<!\\d)\\d{6}(?!\\d)", message.get_content()).group(0)
            issued = security.verify_owner_email_otp("firebase-token", code)
            self.assertGreaterEqual(len(issued["owner_session"]), 32)
            self.assertEqual(issued["expires_in"], security.OWNER_SESSION_TTL_SECONDS)
            with self.assertRaises(HTTPException) as caught:
                security.verify_owner_email_otp("firebase-token", code)
            self.assertEqual(caught.exception.status_code, 400)

    def test_missing_firebase_id_token_is_rejected(self):
        self.firebase_verifier.stop()
        with self.assertRaises(HTTPException) as caught:
            security.verify_firebase_id_token(None)
        self.assertEqual(caught.exception.status_code, 401)

    def test_missing_owner_firebase_uid_fails_closed(self):
        self.firebase_verifier.stop()
        with patch.dict(os.environ, {"CRICKET_GURU_OWNER_FIREBASE_UID": ""}):
            with self.assertRaises(HTTPException) as caught:
                security.verify_firebase_id_token("unit-test-firebase-id-token")
        self.assertEqual(caught.exception.status_code, 503)

    def test_emergency_lock_blocks_privileged_operations(self):
        security.require_owner_access("Bearer " + self.owner_session_token)
        security.set_emergency_lock(True)
        self.assertTrue(security.emergency_lock_status())
        with self.assertRaises(HTTPException) as caught:
            security.require_owner_access("Bearer " + self.owner_session_token)
        self.assertEqual(caught.exception.status_code, 423)

    def test_security_status_endpoint_remains_available_during_emergency_lock(self):
        security.set_emergency_lock(True)
        status = main.security_status("Bearer " + self.owner_session_token)
        self.assertTrue(status["owner_only"])
        self.assertTrue(status["emergency_lock"])

    def test_owner_can_authenticate_to_recover_during_lock(self):
        security.set_emergency_lock(True)
        security.verify_owner("Bearer " + self.owner_session_token)
        security.set_emergency_lock(False)
        security.require_owner_access("Bearer " + self.owner_session_token)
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

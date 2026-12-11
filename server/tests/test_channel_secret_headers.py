"""Tests for encrypted live-provider authentication headers."""
import os
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi import HTTPException

from app import channels


class ChannelSecretHeaderTests(unittest.TestCase):
    def test_secret_headers_round_trip_encrypted_at_rest(self):
        key = Fernet.generate_key().decode("ascii")
        with patch.dict(os.environ, {"CRICKET_GURU_STREAM_SECRET_KEY": key}):
            encrypted = channels.encrypt_secret_headers({
                "Authorization": "Bearer demo-token",
                "Cookie": "session=demo",
            })
            self.assertNotIn("demo-token", encrypted)
            self.assertNotIn("session=demo", encrypted)
            self.assertEqual(channels.decrypt_secret_headers(encrypted), {
                "Authorization": "Bearer demo-token",
                "Cookie": "session=demo",
            })

    def test_secret_headers_require_server_encryption_key(self):
        with patch.dict(os.environ, {"CRICKET_GURU_STREAM_SECRET_KEY": ""}):
            with self.assertRaises(HTTPException) as raised:
                channels.encrypt_secret_headers({"Authorization": "Bearer demo-token"})
        self.assertEqual(raised.exception.status_code, 503)

    def test_only_allowlisted_credential_headers_are_accepted(self):
        with self.assertRaises(HTTPException):
            channels.validate_secret_headers({"X-Evil-Header": "demo"})
        with self.assertRaises(HTTPException):
            channels.validate_secret_headers({"Cookie": "session=demo\r\nInjected: yes"})

    def test_empty_credentials_do_not_require_encryption_key(self):
        with patch.dict(os.environ, {"CRICKET_GURU_STREAM_SECRET_KEY": ""}):
            self.assertEqual(channels.encrypt_secret_headers({}), "")

    def test_m3u_import_persists_encrypted_credentials_without_sql_mismatch(self):
        import tempfile
        from pathlib import Path

        key = Fernet.generate_key().decode("ascii")
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "channels.sqlite3")
            payload = channels.ChannelImport(channels=[
                channels.ChannelInput(
                    channel_id="credential-test",
                    name="Test Channel",
                    country="Bangladesh",
                    stream_url="https://1.1.1.1/live.m3u8",
                    secret_headers={"Authorization": "Bearer demo-token"},
                )
            ])
            with (
                patch.object(channels, "DB_PATH", db_path),
                patch.object(channels, "require_admin"),
                patch.object(channels, "validate_public_url"),
                patch.dict(os.environ, {"CRICKET_GURU_STREAM_SECRET_KEY": key}),
            ):
                result = channels.import_channels(payload, authorization="Bearer owner")
                self.assertEqual(result["imported"], 1)
                with channels.db_connect(db_path) as db:
                    row = db.execute(
                        "SELECT secret_headers_encrypted FROM channels WHERE channel_id=?",
                        ("credential-test",),
                    ).fetchone()
                self.assertTrue(row["secret_headers_encrypted"])
                self.assertNotIn("demo-token", row["secret_headers_encrypted"])


if __name__ == "__main__":
    unittest.main()

"""Unit tests for Telegram notification configuration and delivery."""
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from fastapi import HTTPException

from app import telegram


class TelegramNotificationTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {}, clear=True)
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_status_never_exposes_secrets(self):
        os.environ["CRICFY_TELEGRAM_BOT_TOKEN"] = "secret-token-value"
        os.environ["CRICFY_TELEGRAM_CHAT_ID"] = "private-chat-id"
        status = telegram.telegram_status()
        self.assertTrue(status["configured"])
        self.assertTrue(status["enabled"])
        self.assertNotIn("secret-token-value", str(status))
        self.assertNotIn("private-chat-id", str(status))

    def test_send_is_skipped_when_not_configured(self):
        result = telegram.send_telegram_message("test")
        self.assertFalse(result["sent"])
        self.assertEqual(result["reason"], "telegram_not_configured")

    def test_send_is_skipped_when_disabled(self):
        os.environ["CRICFY_TELEGRAM_BOT_TOKEN"] = "token"
        os.environ["CRICFY_TELEGRAM_CHAT_ID"] = "chat"
        os.environ["CRICFY_TELEGRAM_ENABLED"] = "0"
        result = telegram.send_telegram_message("test")
        self.assertEqual(result["reason"], "telegram_disabled")

    def test_send_uses_telegram_api_and_returns_message_id(self):
        os.environ["CRICFY_TELEGRAM_BOT_TOKEN"] = "test-token"
        os.environ["CRICFY_TELEGRAM_CHAT_ID"] = "test-chat"
        response = Mock(status_code=200)
        response.json.return_value = {"ok": True, "result": {"message_id": 42}}
        client = Mock()
        client.__enter__ = Mock(return_value=client)
        client.__exit__ = Mock(return_value=False)
        client.post.return_value = response
        with patch("app.telegram.httpx.Client", return_value=client):
            result = telegram.send_telegram_message("safe test")
        self.assertTrue(result["sent"])
        self.assertEqual(result["message_id"], 42)
        args, kwargs = client.post.call_args
        self.assertIn("bottest-token/sendMessage", args[0])
        self.assertEqual(kwargs["json"]["chat_id"], "test-chat")

    def test_message_escapes_untrusted_match_and_source_fields(self):
        message = telegram.build_reliability_alert_message({
            "severity": "critical",
            "title": "<script>alert(1)</script>",
            "match_id": "match<&>",
            "source_id": "src<&>",
            "details": {"message": "bad <html>"},
            "recommendations": [{"label": "backup <1>"}],
        })
        self.assertNotIn("<script>", message)
        self.assertIn("&lt;script&gt;", message)
        self.assertIn("match&lt;&amp;&gt;", message)

    def test_allowed_user_ids_are_parsed_as_numeric_ids_only(self):
        os.environ["CRICFY_TELEGRAM_ALLOWED_USER_IDS"] = "12345, 67890, not-a-number, -44"
        self.assertEqual(telegram._allowed_user_ids(), {"12345", "67890"})

    def test_commands_are_disabled_without_explicit_user_allowlist(self):
        os.environ["CRICFY_TELEGRAM_BOT_TOKEN"] = "token"
        os.environ["CRICFY_TELEGRAM_CHAT_ID"] = "chat"
        status = telegram.telegram_status()
        self.assertFalse(status["commands_enabled"])
        self.assertEqual(status["allowed_users_count"], 0)

    def test_polling_is_noop_without_allowlisted_admins(self):
        os.environ["CRICFY_TELEGRAM_BOT_TOKEN"] = "token"
        os.environ["CRICFY_TELEGRAM_CHAT_ID"] = "chat"
        async def handler(command):
            raise AssertionError("handler must not run without allowlist")
        import asyncio
        result = asyncio.run(telegram.poll_telegram_commands(handler))
        self.assertFalse(result["polled"])
        self.assertFalse(result["commands_enabled"])

    def test_admin_confirmation_is_bound_to_user_and_one_time(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"CRICFY_DB_PATH": os.path.join(directory, "telegram.sqlite3")}):
                code = telegram.create_admin_confirmation("12345", "bot_stop")
                self.assertIsNone(telegram.consume_admin_confirmation("99999", code))
                confirmed = telegram.consume_admin_confirmation("12345", code)
                self.assertEqual(confirmed, {"action": "bot_stop", "payload": ""})
                self.assertIsNone(telegram.consume_admin_confirmation("12345", code))

    def test_admin_confirmation_expires(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"CRICFY_DB_PATH": os.path.join(directory, "telegram.sqlite3")}):
                code = telegram.create_admin_confirmation("12345", "maintenance_on")
                with patch("app.telegram.time.time", return_value=10**12):
                    self.assertIsNone(telegram.consume_admin_confirmation("12345", code))

    def test_admin_audit_is_persisted_without_secrets(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"CRICFY_DB_PATH": os.path.join(directory, "telegram.sqlite3")}):
                telegram.record_admin_audit("12345", "bot_stop", "completed", "automation stopped")
                rows = telegram.recent_admin_audit(5)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["action"], "bot_stop")
                self.assertEqual(rows[0]["result"], "completed")

    def test_status_endpoint_requires_admin_authentication(self):
        with self.assertRaises(HTTPException) as raised:
            telegram.get_telegram_status(authorization=None)
        self.assertEqual(raised.exception.status_code, 401)

    def test_test_message_requires_configured_bot(self):
        os.environ["CRICFY_ADMIN_TOKEN"] = "admin-secret"
        with self.assertRaises(HTTPException) as raised:
            telegram.send_telegram_test(authorization="Bearer admin-secret")
        self.assertEqual(raised.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()

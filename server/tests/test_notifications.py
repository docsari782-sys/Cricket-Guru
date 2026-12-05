"""Tests for owner-authenticated Firebase notification delivery."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from app import notifications, security


class FirebaseNotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {
            "CRICFY_DB_PATH": str(Path(self.temp.name) / "notifications.sqlite3"),
            "CRICFY_OWNER_TOKEN": "owner-secret",
            "CRICFY_FIREBASE_SERVICE_ACCOUNT_JSON": "",
            "CRICFY_FIREBASE_SERVICE_ACCOUNT_PATH": "",
        }, clear=False)
        self.env.start()
        security.set_emergency_lock(False)

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_status_is_owner_only(self):
        result = notifications.notification_status("Bearer owner-secret")
        self.assertFalse(result["configured"])
        with self.assertRaises(HTTPException) as caught:
            notifications.notification_status("Bearer wrong")
        self.assertEqual(caught.exception.status_code, 401)

    def test_send_fails_closed_without_firebase_credentials(self):
        payload = notifications.PushNotificationInput(title="Match live", body="Watch now")
        with self.assertRaises(HTTPException) as caught:
            notifications.send_notification(payload, "Bearer owner-secret")
        self.assertEqual(caught.exception.status_code, 503)

    def test_send_uses_fcm_topic_and_returns_message_id(self):
        os.environ["CRICFY_FIREBASE_SERVICE_ACCOUNT_JSON"] = '{"project_id":"test"}'
        payload = notifications.PushNotificationInput(title=" Match live ", body=" Watch now ")
        with patch.object(notifications, "send_topic_notification", return_value="projects/test/messages/1") as sender:
            result = notifications.send_notification(payload, "Bearer owner-secret")
        sender.assert_called_once_with("Match live", "Watch now")
        self.assertTrue(result["ok"])
        self.assertEqual(result["topic"], "cricfy_tv_all")
        self.assertEqual(result["message_id"], "projects/test/messages/1")


if __name__ == "__main__":
    unittest.main()

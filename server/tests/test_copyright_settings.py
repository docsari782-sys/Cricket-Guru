"""Owner-managed public copyright setting tests."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import main, security


class CopyrightSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {
            "CRICKET_GURU_DB_PATH": str(Path(self.temp.name) / "copyright.sqlite3"),
            "CRICKET_GURU_ADMIN_USERNAME": "admin",
            "CRICKET_GURU_ADMIN_PASSWORD_HASH": "pbkdf2_sha256$310000$K96DeFf_dwkXFZIwVFm6ow$r8VPoQLW03w0yKWCFCewFDZSjjPtW9eAKNlT2GmNHKI",
            "CRICKET_GURU_ADMIN_SESSION_SECRET": "copyright-test-session-secret-long-enough-123456",
        }, clear=False)
        self.env.start()
        self.db_path_patch = patch.object(
            main, "DB_PATH", Path(self.temp.name) / "copyright.sqlite3"
        )
        self.db_path_patch.start()
        self.token = security.issue_admin_session("admin")
        self.client = TestClient(main.app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.db_path_patch.stop()
        self.env.stop()
        self.temp.cleanup()

    def test_owner_can_save_read_update_and_clear_bengali_copyright(self):
        self.assertEqual(self.client.get("/v1/copyright").json(), {"text": ""})
        text = "© ২০২৬ ক্রিকেট গুরু — All rights reserved.\nনিজস্ব লেখা।"
        saved = self.client.put("/v1/copyright", json={"text": text},
                                headers={"Authorization": f"Bearer {self.token}"})
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["text"], text)
        self.assertEqual(self.client.get("/v1/copyright").json()["text"], text)

        updated = self.client.put("/v1/copyright", json={"text": "নতুন কপিরাইট"},
                                  headers={"Authorization": f"Bearer {self.token}"})
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(self.client.get("/v1/app-config").json()["copyright_text"], "নতুন কপিরাইট")

        cleared = self.client.put("/v1/copyright", json={"text": ""},
                                  headers={"Authorization": f"Bearer {self.token}"})
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(self.client.get("/v1/copyright").json()["text"], "")


    def test_admin_can_update_drawer_email_telegram_and_update_links(self):
        payload = {
            "app_name": "Cricket Guru",
            "home_message": "",
            "maintenance_enabled": False,
            "maintenance_message": "",
            "contact_email": "support@example.com",
            "telegram_url": "https://t.me/cricketguru",
            "update_url": "https://example.com/cricket-guru.apk",
        }
        saved = self.client.put(
            "/v1/app-config", json=payload,
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(saved.status_code, 200)
        public = self.client.get("/v1/app-config").json()
        self.assertEqual(public["contact_email"], payload["contact_email"])
        self.assertEqual(public["telegram_url"], payload["telegram_url"])
        self.assertEqual(public["update_url"], payload["update_url"])

        payload["telegram_url"] = "javascript:alert(1)"
        rejected = self.client.put(
            "/v1/app-config", json=payload,
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(rejected.status_code, 422)

    def test_copyright_write_requires_admin_and_enforces_limit(self):
        denied = self.client.put("/v1/copyright", json={"text": "not allowed"})
        self.assertEqual(denied.status_code, 401)

        too_long = self.client.put(
            "/v1/copyright", json={"text": "x" * 20001},
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(too_long.status_code, 422)


if __name__ == "__main__":
    unittest.main()

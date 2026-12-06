"""Production readiness preflight tests."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import main


class ProductionReadinessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_db = main.DB_PATH
        self.old_worker = dict(main.WORKER_STATE)
        self.db = Path(self.temp.name) / "data" / "cricket_guru.sqlite3"
        main.DB_PATH = self.db
        main.initialize_database()
        main.WORKER_STATE.update({
            "running": True,
            "heartbeat_at": main.utc_now(),
            "last_error": None,
        })

    def tearDown(self):
        main.DB_PATH = self.old_db
        main.WORKER_STATE.clear()
        main.WORKER_STATE.update(self.old_worker)
        self.temp.cleanup()

    def test_report_contains_expected_preflight_checks_without_secrets(self):
        backup_dir = Path(self.temp.name) / "backups"
        with patch.dict(os.environ, {
            "CRICKET_GURU_OWNER_TOKEN": "x" * 40,
            "CRICKET_GURU_BACKUP_DIR": str(backup_dir),
            "CRICKET_GURU_CONFIG_ENCRYPTION_KEY": "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=",
        }):
            report = main.production_readiness_report()
        names = {item["name"] for item in report["checks"]}
        self.assertTrue({
            "owner_credential", "provider_encryption_key", "database_integrity", "backup_storage",
            "recent_backup", "automation_worker", "telegram_configuration",
        }.issubset(names))
        serialized = str(report)
        self.assertNotIn("x" * 40, serialized)
        self.assertIn(report["overall"], {"ready", "needs_attention"})

    def test_invalid_provider_encryption_key_is_reported_without_echoing_value(self):
        invalid_key = "not-a-valid-fernet-key"
        with patch.dict(os.environ, {
            "CRICKET_GURU_OWNER_TOKEN": "k" * 40,
            "CRICKET_GURU_CONFIG_ENCRYPTION_KEY": invalid_key,
        }):
            report = main.production_readiness_report()
        check = next(item for item in report["checks"] if item["name"] == "provider_encryption_key")
        self.assertEqual(check["status"], "needs_attention")
        self.assertNotIn(invalid_key, str(report))

    def test_missing_owner_credential_is_reported(self):
        with patch.dict(os.environ, {"CRICKET_GURU_OWNER_TOKEN": "", "CRICKET_GURU_ADMIN_TOKEN": ""}):
            report = main.production_readiness_report()
        check = next(item for item in report["checks"] if item["name"] == "owner_credential")
        self.assertEqual(check["status"], "needs_attention")

    def test_redis_not_configured_reports_single_process_mode(self):
        with patch.dict(os.environ, {"CRICKET_GURU_OWNER_TOKEN": "r" * 40, "CRICKET_GURU_REDIS_URL": ""}):
            report = main.production_readiness_report()
        check = next(item for item in report["checks"] if item["name"] == "redis_coordination")
        self.assertEqual(check["status"], "ready")
        self.assertIn("single-process", check["detail"])

    def test_configured_redis_must_respond_to_ping(self):
        class FakeRedis:
            def ping(self):
                return True
            def close(self):
                self.closed = True

        fake = FakeRedis()
        with patch.dict(os.environ, {"CRICKET_GURU_OWNER_TOKEN": "r" * 40, "CRICKET_GURU_REDIS_URL": "redis://private:6379/0"}):
            with patch("redis.Redis.from_url", return_value=fake) as factory:
                report = main.production_readiness_report()
        check = next(item for item in report["checks"] if item["name"] == "redis_coordination")
        self.assertEqual(check["status"], "ready")
        factory.assert_called_once()
        self.assertTrue(fake.closed)

    def test_configured_unreachable_redis_is_not_ready(self):
        with patch.dict(os.environ, {"CRICKET_GURU_OWNER_TOKEN": "r" * 40, "CRICKET_GURU_REDIS_URL": "redis://unavailable:6379/0"}):
            with patch("redis.Redis.from_url", side_effect=OSError("offline")):
                report = main.production_readiness_report()
        check = next(item for item in report["checks"] if item["name"] == "redis_coordination")
        self.assertEqual(check["status"], "needs_attention")
        self.assertNotIn("unavailable", str(check))

    def test_corrupt_database_is_not_ready(self):
        self.db.write_bytes(b"not sqlite")
        with patch.dict(os.environ, {"CRICKET_GURU_OWNER_TOKEN": "z" * 40}):
            report = main.production_readiness_report()
        check = next(item for item in report["checks"] if item["name"] == "database_integrity")
        self.assertEqual(check["status"], "needs_attention")


if __name__ == "__main__":
    unittest.main()

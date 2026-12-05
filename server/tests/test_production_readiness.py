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
        self.db = Path(self.temp.name) / "data" / "cricfy.sqlite3"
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
            "CRICFY_OWNER_TOKEN": "x" * 40,
            "CRICFY_BACKUP_DIR": str(backup_dir),
        }):
            report = main.production_readiness_report()
        names = {item["name"] for item in report["checks"]}
        self.assertTrue({
            "owner_credential", "database_integrity", "backup_storage",
            "recent_backup", "automation_worker", "telegram_configuration",
        }.issubset(names))
        serialized = str(report)
        self.assertNotIn("x" * 40, serialized)
        self.assertIn(report["overall"], {"ready", "needs_attention"})

    def test_missing_owner_credential_is_reported(self):
        with patch.dict(os.environ, {"CRICFY_OWNER_TOKEN": "", "CRICFY_ADMIN_TOKEN": ""}):
            report = main.production_readiness_report()
        check = next(item for item in report["checks"] if item["name"] == "owner_credential")
        self.assertEqual(check["status"], "needs_attention")

    def test_corrupt_database_is_not_ready(self):
        self.db.write_bytes(b"not sqlite")
        with patch.dict(os.environ, {"CRICFY_OWNER_TOKEN": "z" * 40}):
            report = main.production_readiness_report()
        check = next(item for item in report["checks"] if item["name"] == "database_integrity")
        self.assertEqual(check["status"], "needs_attention")


if __name__ == "__main__":
    unittest.main()

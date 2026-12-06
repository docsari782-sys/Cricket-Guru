"""Tests for verified SQLite backup and restore operations."""
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import main


class DatabaseBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.old_db_path = main.DB_PATH
        self.db_path = self.root / "data" / "cricket_guru.sqlite3"
        self.backup_path = self.root / "backups"
        self.backup_path.mkdir(parents=True, exist_ok=True)
        self.env = patch.dict(os.environ, {
            "CRICKET_GURU_BACKUP_DIR": str(self.backup_path),
        })
        self.env.start()
        main.DB_PATH = self.db_path
        main.initialize_database()
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                ("match-1", "Team A vs Team B", "Cricket", "upcoming", main.utc_now()),
            )

    def tearDown(self):
        main.DB_PATH = self.old_db_path
        self.env.stop()
        self.temp.cleanup()

    def test_backup_is_created_and_integrity_checked(self):
        result = main.create_database_backup()
        self.assertEqual(result["integrity"], "ok")
        backup = self.backup_path / result["backup_id"]
        self.assertTrue(backup.is_file())
        self.assertGreater(result["size_bytes"], 0)
        self.assertEqual(main._sqlite_integrity(backup), "ok")

    def test_local_backup_verification_is_non_destructive(self):
        backup = main.create_database_backup()
        with main.connect() as db:
            db.execute("INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                       ("live-only", "Keep live row", "Cricket", "upcoming", main.utc_now()))
        before = main._sqlite_integrity(main.DB_PATH)
        snapshot = main.inspect_database_backup_snapshot(backup["backup_id"])
        self.assertEqual(snapshot["integrity"], "ok")
        self.assertTrue(snapshot["schema_valid"])
        self.assertEqual(main._sqlite_integrity(main.DB_PATH), before)
        with main.connect() as db:
            self.assertIsNotNone(db.execute(
                "SELECT id FROM matches WHERE id='live-only'").fetchone())

    def test_local_backup_verification_rejects_missing_core_schema(self):
        incomplete = self.backup_path / "cricket_guru-incomplete-verify.sqlite3"
        with sqlite3.connect(incomplete) as db:
            db.execute("CREATE TABLE unrelated(id INTEGER PRIMARY KEY)")
        snapshot = main.inspect_database_backup_snapshot(incomplete.name)
        self.assertEqual(snapshot["integrity"], "ok")
        self.assertFalse(snapshot["schema_valid"])
        self.assertIn("matches", snapshot["missing_tables"])

    def test_restore_recovers_database_and_creates_pre_restore_snapshot(self):
        backup = main.create_database_backup()
        with main.connect() as db:
            db.execute("DELETE FROM matches WHERE id='match-1'")
        result = main.restore_database_backup(backup["backup_id"])
        with main.connect() as db:
            row = db.execute("SELECT title FROM matches WHERE id='match-1'").fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["title"], "Team A vs Team B")
        self.assertTrue((self.backup_path / result["pre_restore_backup_id"]).is_file())
        self.assertEqual(main._sqlite_integrity(main.DB_PATH), "ok")

    def test_restore_rejects_path_traversal(self):
        with self.assertRaises(ValueError):
            main.restore_database_backup("../outside.sqlite3")

    def test_restore_rejects_corrupt_backup(self):
        corrupt = self.backup_path / "cricket_guru-corrupt.sqlite3"
        corrupt.parent.mkdir(parents=True, exist_ok=True)
        corrupt.write_bytes(b"not a sqlite database")
        with self.assertRaises(Exception):
            main.restore_database_backup(corrupt.name)

    def test_restore_rejects_integrity_valid_database_without_core_schema(self):
        incomplete = self.backup_path / "cricket_guru-incomplete.sqlite3"
        with sqlite3.connect(incomplete) as db:
            db.execute("CREATE TABLE unrelated(id INTEGER PRIMARY KEY)")
        self.assertEqual(main._sqlite_integrity(incomplete), "ok")
        with self.assertRaises(sqlite3.DatabaseError):
            main.restore_database_backup(incomplete.name)

    def test_restore_rejects_symbolic_link_backup(self):
        valid = main.create_database_backup()
        linked = self.backup_path / "cricket_guru-linked.sqlite3"
        try:
            linked.symlink_to(self.backup_path / valid["backup_id"])
        except (NotImplementedError, OSError):
            self.skipTest("Symbolic links are unavailable in this environment")
        with self.assertRaises(ValueError):
            main.restore_database_backup(linked.name)

    def test_backup_listing_ignores_symlinks_and_non_regular_entries(self):
        valid = main.create_database_backup()
        external = self.root / "outside.sqlite3"
        external.write_bytes((self.backup_path / valid["backup_id"]).read_bytes())
        linked = self.backup_path / "cricket_guru-external.sqlite3"
        try:
            linked.symlink_to(external)
        except (NotImplementedError, OSError):
            self.skipTest("Symbolic links are unavailable in this environment")
        directory_entry = self.backup_path / "cricket_guru-directory.sqlite3"
        directory_entry.mkdir()
        result = main.list_database_backups()
        ids = [item["backup_id"] for item in result["backups"]]
        self.assertEqual(ids, [valid["backup_id"]])
        self.assertEqual(result["count"], 1)

    def test_offsite_upload_rejects_oversized_backup_before_reading(self):
        oversized = self.backup_path / "cricket_guru-oversized.sqlite3"
        with oversized.open("wb") as handle:
            handle.truncate(main.MAX_OFFSITE_BACKUP_BYTES + 1)
        with patch.object(
            main, "offsite_backup_configuration",
            return_value=({"encryption_key": "unused"}, "configured"),
        ), patch.object(main, "_offsite_s3_client") as client:
            with self.assertRaisesRegex(ValueError, "size is outside"):
                main.upload_encrypted_offsite_backup(oversized)
            client.assert_not_called()

    def test_backup_listing_is_newest_first_and_bounded(self):
        first = main.create_database_backup()
        second = main.create_database_backup()
        result = main.list_database_backups(limit=1)
        self.assertEqual(result["count"], 2)
        self.assertEqual(len(result["backups"]), 1)
        self.assertEqual(result["backups"][0]["backup_id"], second["backup_id"])
        self.assertNotEqual(first["backup_id"], second["backup_id"])

    def test_daily_backup_runs_once_per_utc_day(self):
        first = main.maybe_create_daily_database_backup()
        second = main.maybe_create_daily_database_backup()
        self.assertIsNotNone(first)
        self.assertIsNone(second)


if __name__ == "__main__":
    unittest.main()

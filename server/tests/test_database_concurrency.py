"""Tests for SQLite connection lifecycle, WAL and concurrent readers."""
import copy
import tempfile
import unittest
from pathlib import Path

from app import main, streams, channels


class DatabaseConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_state = copy.deepcopy(main.WORKER_STATE)
        self.old_main_path = main.DB_PATH
        self.old_stream_path = streams.DB_PATH
        self.old_channel_path = channels.DB_PATH
        self.db_path = Path(self.temp.name) / "cricket_guru.sqlite3"
        main.DB_PATH = self.db_path
        streams.DB_PATH = str(self.db_path)
        channels.DB_PATH = str(self.db_path)
        main.initialize_database()

    def tearDown(self):
        main.WORKER_STATE.clear()
        main.WORKER_STATE.update(self.old_state)
        main.DB_PATH = self.old_main_path
        streams.DB_PATH = self.old_stream_path
        channels.DB_PATH = self.old_channel_path
        self.temp.cleanup()

    def test_database_uses_wal_and_safe_connection_pragmas(self):
        with main.connect() as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 1)
            self.assertGreaterEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 1000)

    def test_context_manager_closes_connection_after_commit(self):
        db = main.connect()
        with db:
            db.execute("INSERT INTO events(level,event,details,created_at) VALUES(?,?,?,?)",
                       ("INFO", "connection_close_test", "", main.utc_now()))
        with self.assertRaises(Exception):
            db.execute("SELECT 1")
        with main.connect() as verify:
            count = verify.execute("SELECT COUNT(*) FROM events WHERE event=?",
                                   ("connection_close_test",)).fetchone()[0]
        self.assertEqual(count, 1)

    def test_context_manager_rolls_back_and_closes_on_exception(self):
        db = main.connect()
        with self.assertRaises(RuntimeError):
            with db:
                db.execute("INSERT INTO events(level,event,details,created_at) VALUES(?,?,?,?)",
                           ("INFO", "rollback_test", "", main.utc_now()))
                raise RuntimeError("force rollback")
        with main.connect() as verify:
            count = verify.execute("SELECT COUNT(*) FROM events WHERE event=?",
                                   ("rollback_test",)).fetchone()[0]
        self.assertEqual(count, 0)
        with self.assertRaises(Exception):
            db.execute("SELECT 1")

    def test_wal_allows_reader_while_writer_holds_reserved_lock(self):
        writer = main.connect()
        reader = main.connect()
        try:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("INSERT INTO events(level,event,details,created_at) VALUES(?,?,?,?)",
                           ("INFO", "wal_writer_test", "", main.utc_now()))
            rows = reader.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            self.assertGreaterEqual(rows, 0)
            writer.rollback()
        finally:
            writer.close()
            reader.close()

    def test_stream_and_channel_connections_share_policy(self):
        for opener in (streams.db_connect, channels.db_connect):
            with opener() as db:
                self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
                self.assertGreaterEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 1000)
                self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")


    def test_worker_phase_records_duration_and_clears_current_phase(self):
        import asyncio
        async def operation():
            await asyncio.sleep(0)
            return {"ok": True}
        result = asyncio.run(main.run_worker_phase("test_phase", operation()))
        self.assertEqual(result, {"ok": True})
        self.assertIsNone(main.WORKER_STATE["current_phase"])
        self.assertEqual(main.WORKER_STATE["last_phase"], "test_phase")
        self.assertGreaterEqual(main.WORKER_STATE["last_phase_duration_ms"], 0)
        self.assertIn("test_phase", main.WORKER_STATE["phase_durations_ms"])

    def test_worker_phase_records_safe_error_type(self):
        import asyncio
        async def operation():
            raise ValueError("sensitive detail should not be stored")
        with self.assertRaises(ValueError):
            asyncio.run(main.run_worker_phase("failing_test_phase", operation()))
        self.assertEqual(main.WORKER_STATE["phase_errors"]["failing_test_phase"], "ValueError")
        self.assertNotIn("sensitive detail", str(main.WORKER_STATE["phase_errors"]))
        self.assertIsNone(main.WORKER_STATE["current_phase"])


    def test_shared_helper_preserves_autocommit_mode(self):
        from app.database import connect_sqlite
        with connect_sqlite(self.db_path, timeout=10, isolation_level=None) as db:
            db.execute(
                "INSERT INTO events(level,event,details,created_at) VALUES(?,?,?,?)",
                ("INFO", "autocommit_test", "", main.utc_now()),
            )
            self.assertFalse(db.in_transaction)
        with main.connect() as verify:
            count = verify.execute("SELECT COUNT(*) FROM events WHERE event=?",
                                   ("autocommit_test",)).fetchone()[0]
        self.assertEqual(count, 1)


if __name__ == "__main__":
    unittest.main()
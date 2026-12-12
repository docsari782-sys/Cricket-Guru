"""Telegram backup-pool status command tests."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import main, discovery, streams, streams
from app.streams import db_connect as streams_db_connect, ensure_feedback_schema


class BackupPoolCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "backup-pool.sqlite3")
        self.env = patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": self.db_path}, clear=False)
        self.env.start()
        self.old_db_path = main.DB_PATH
        self.old_stream_db_path = streams.DB_PATH
        main.DB_PATH = Path(self.db_path)
        streams.DB_PATH = self.db_path
        main.initialize_database()
        discovery.ensure_schema()
        with streams_db_connect() as db:
            ensure_feedback_schema(db)
        with main.connect() as db:
            stamp = main.utc_now()
            db.execute(
                "INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                ("match-live", "Bangladesh vs India", "Cricket", "live", stamp),
            )
            db.execute("""
                INSERT INTO stream_sources
                  (match_id,source_id,label,url,priority,approved,enabled,health,
                   consecutive_failures,checked_at,source_type,updated_at)
                VALUES(?,?,?,?,?,1,1,'healthy',0,?,'live',?)
            """, ("match-live", "primary", "Primary", "https://primary.example/live.m3u8",
                  10, stamp, stamp))
            db.execute("""
                INSERT INTO stream_sources
                  (match_id,source_id,label,url,priority,approved,enabled,health,
                   consecutive_failures,checked_at,source_type,updated_at)
                VALUES(?,?,?,?,?,1,1,'degraded',2,?,'live',?)
            """, ("match-live", "backup-bad", "Unhealthy backup",
                  "https://backup.example/live.m3u8", 20, stamp, stamp))
            db.execute("""
                INSERT INTO discovered_stream_sources
                  (discovery_id,match_id,label,url,source_country,quality,
                   discovery_method,evidence_json,status,submitted_at)
                VALUES(?,?,?,?,?,?,?,?, 'pending',?)
            """, ("a" * 32, "match-live", "Candidate",
                  "https://candidate.example/live.m3u8", "", "unknown",
                  "test", '{"match_identity":{"confidence":"high"},"technical_probe":{"status":"healthy"}}',
                  stamp))

    def tearDown(self):
        main.DB_PATH = self.old_db_path
        streams.DB_PATH = self.old_stream_db_path
        self.env.stop()
        self.temp.cleanup()

    def test_backup_status_reports_only_fresh_approved_healthy_exact_match_sources(self):
        response = asyncio.run(main.handle_telegram_admin_command(
            "/backup_status match-live", "123456"
        ))
        self.assertIn("Viewer-eligible healthy sources: 1", response)
        self.assertIn("Eligible pool: primary", response)
        self.assertIn("Backup capacity: 0", response)
        self.assertIn("backup-bad", response)
        self.assertIn("not healthy", response)
        self.assertIn("Pending: 1", response)

    def test_backup_status_does_not_mix_sources_from_other_matches(self):
        with main.connect() as db:
            stamp = main.utc_now()
            db.execute(
                "INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                ("match-other", "Other vs Teams", "Football", "live", stamp),
            )
            db.execute("""
                INSERT INTO stream_sources
                  (match_id,source_id,label,url,priority,approved,enabled,health,
                   consecutive_failures,checked_at,source_type,updated_at)
                VALUES(?,?,?,?,?,1,1,'healthy',0,?,'live',?)
            """, ("match-other", "other-source", "Other", "https://other.example/live.m3u8",
                  1, stamp, stamp))
        response = asyncio.run(main.handle_telegram_admin_command(
            "/backup_status match-live", "123456"
        ))
        self.assertNotIn("other-source", response)
        self.assertIn("Eligible pool: primary", response)

    def test_backup_status_requires_an_exact_match_id(self):
        response = asyncio.run(main.handle_telegram_admin_command(
            "/backup_status missing", "123456"
        ))
        self.assertEqual(response, "Exact Match ID not found.")


if __name__ == "__main__":
    unittest.main()

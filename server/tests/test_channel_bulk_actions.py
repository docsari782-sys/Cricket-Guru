"""Tests for owner-only bulk channel management."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app import channels


class ChannelBulkActionTests(unittest.TestCase):
    def test_bulk_enable_disable_and_delete(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "bulk.sqlite3")
            with patch.object(channels, "DB_PATH", db_path), patch.object(channels, "require_admin"):
                channels.ensure_schema(db_path)
                with channels.db_connect(db_path) as db:
                    for channel_id in ("bulk-one", "bulk-two"):
                        db.execute(
                            "INSERT INTO channels(channel_id,name,country,category,stream_url,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                            (channel_id, channel_id, "Bangladesh", "Sports", "https://1.1.1.1/live.m3u8", channels.now(), channels.now()),
                        )
                enabled = channels.bulk_manage_channels(channels.ChannelBulkAction(channel_ids=["bulk-one", "bulk-two"], action="enable"), "Bearer owner")
                self.assertEqual(enabled["affected"], 2)
                disabled = channels.bulk_manage_channels(channels.ChannelBulkAction(channel_ids=["bulk-one"], action="disable"), "Bearer owner")
                self.assertEqual(disabled["affected"], 1)
                with channels.db_connect(db_path) as db:
                    states = dict(db.execute("SELECT channel_id,enabled FROM channels").fetchall())
                self.assertEqual(states, {"bulk-one": 0, "bulk-two": 1})
                deleted = channels.bulk_manage_channels(channels.ChannelBulkAction(channel_ids=["bulk-one", "bulk-two"], action="delete"), "Bearer owner")
                self.assertEqual(deleted["affected"], 2)
                with channels.db_connect(db_path) as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM channels").fetchone()[0], 0)

    def test_bulk_action_validation(self):
        with self.assertRaises(Exception):
            channels.ChannelBulkAction(channel_ids=[], action="delete")
        with self.assertRaises(Exception):
            channels.ChannelBulkAction(channel_ids=["one"], action="purge")


if __name__ == "__main__":
    unittest.main()

"""Owner-gated activation tests for discovered stream candidates."""
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from app import main, discovery, streams
from app.streams import db_connect as streams_db_connect, ensure_feedback_schema


class DiscoveryActivationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "discovery-activation.sqlite3")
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
        self.stamp = datetime.now(timezone.utc).isoformat()
        self.discovery_id = "b" * 32
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                ("match-activation", "Bangladesh vs India", "Cricket", "live", self.stamp),
            )
            evidence = {
                "match_identity": {
                    "confidence": "high",
                    "reason": "both_team_names_found",
                    "left_team_confirmed": True,
                    "right_team_confirmed": True,
                    "conflicting_team_pair_detected": False,
                    "matched_team_count": 2,
                },
                "technical_probe": {
                    "status": "healthy",
                    "checked_at": self.stamp,
                    "method": "bounded_manifest_and_media_probe",
                },
            }
            db.execute("""
                INSERT INTO discovered_stream_sources
                  (discovery_id,match_id,label,url,source_country,quality,
                   discovery_method,evidence_json,status,submitted_at)
                VALUES(?,?,?,?,?,?,?,?, 'accepted',?)
            """, (self.discovery_id, "match-activation", "Official source",
                  "https://authorized.example/live.m3u8", "", "HD", "test",
                  json.dumps(evidence), self.stamp))

    def tearDown(self):
        main.DB_PATH = self.old_db_path
        streams.DB_PATH = self.old_stream_db_path
        self.env.stop()
        self.temp.cleanup()

    def test_owner_accepted_fresh_exact_match_source_is_activated_pending_server_probe(self):
        with patch("app.discovery.require_owner_access"), patch("app.discovery.validate_public_url"):
            result = discovery.activate_accepted_discovery_source(
                self.discovery_id, authorization="Bearer test-owner"
            )
        self.assertTrue(result["approved"])
        self.assertTrue(result["enabled"])
        self.assertFalse(result["viewer_eligible"])
        self.assertTrue(result["awaiting_server_probe"])
        with main.connect() as db:
            source = db.execute(
                "SELECT approved,enabled,health,checked_at,source_type FROM stream_sources "
                "WHERE match_id=? AND source_id=?",
                ("match-activation", "disc_" + self.discovery_id),
            ).fetchone()
        self.assertEqual(source["approved"], 1)
        self.assertEqual(source["enabled"], 1)
        self.assertEqual(source["health"], "pending")
        self.assertIsNone(source["checked_at"])
        self.assertEqual(source["source_type"], "live")

    def test_activation_rejects_low_confidence_match_identity(self):
        with main.connect() as db:
            row = db.execute(
                "SELECT evidence_json FROM discovered_stream_sources WHERE discovery_id=?",
                (self.discovery_id,),
            ).fetchone()
            evidence = json.loads(row["evidence_json"])
            evidence["match_identity"]["confidence"] = "medium"
            db.execute(
                "UPDATE discovered_stream_sources SET evidence_json=? WHERE discovery_id=?",
                (json.dumps(evidence), self.discovery_id),
            )
        with patch("app.discovery.require_owner_access"):
            with self.assertRaises(HTTPException) as error:
                discovery.activate_accepted_discovery_source(
                    self.discovery_id, authorization="Bearer test-owner"
                )
        self.assertEqual(error.exception.status_code, 409)

    def test_activation_rejects_stale_technical_probe(self):
        with main.connect() as db:
            row = db.execute(
                "SELECT evidence_json FROM discovered_stream_sources WHERE discovery_id=?",
                (self.discovery_id,),
            ).fetchone()
            evidence = json.loads(row["evidence_json"])
            evidence["technical_probe"]["checked_at"] = (
                datetime.now(timezone.utc) - timedelta(minutes=16)
            ).isoformat()
            db.execute(
                "UPDATE discovered_stream_sources SET evidence_json=? WHERE discovery_id=?",
                (json.dumps(evidence), self.discovery_id),
            )
        with patch("app.discovery.require_owner_access"):
            with self.assertRaises(HTTPException) as error:
                discovery.activate_accepted_discovery_source(
                    self.discovery_id, authorization="Bearer test-owner"
                )
        self.assertEqual(error.exception.status_code, 409)

    def test_activation_rejects_unreviewed_candidate(self):
        with main.connect() as db:
            db.execute(
                "UPDATE discovered_stream_sources SET status='pending' WHERE discovery_id=?",
                (self.discovery_id,),
            )
        with patch("app.discovery.require_owner_access"):
            with self.assertRaises(HTTPException) as error:
                discovery.activate_accepted_discovery_source(
                    self.discovery_id, authorization="Bearer test-owner"
                )
        self.assertEqual(error.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()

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


    def test_admin_approve_links_verified_candidate_to_exact_match(self):
        with main.connect() as db:
            db.execute(
                "UPDATE discovered_stream_sources SET status='pending' WHERE discovery_id=?",
                (self.discovery_id,),
            )
        with patch("app.discovery.require_owner_access"), patch("app.discovery.validate_public_url"):
            result = discovery.approve_discovered_source(
                self.discovery_id, authorization="Bearer test-owner"
            )
        self.assertEqual(result["match_id"], "match-activation")
        self.assertTrue(result["approved"])
        self.assertFalse(result["viewer_eligible"])
        with main.connect() as db:
            row = db.execute(
                "SELECT approved,enabled,health,added_by FROM stream_sources WHERE match_id=? AND source_id=?",
                ("match-activation", "disc_" + self.discovery_id),
            ).fetchone()
        self.assertEqual(row["approved"], 1)
        self.assertEqual(row["enabled"], 1)
        self.assertEqual(row["health"], "pending")
        self.assertEqual(row["added_by"], "ai_discovery")

    def test_admin_approve_does_not_activate_unknown_or_unhealthy_candidate(self):
        with main.connect() as db:
            row = db.execute(
                "SELECT evidence_json FROM discovered_stream_sources WHERE discovery_id=?",
                (self.discovery_id,),
            ).fetchone()
            evidence = json.loads(row["evidence_json"])
            evidence["technical_probe"]["status"] = "unknown"
            db.execute(
                "UPDATE discovered_stream_sources SET status='pending',evidence_json=? WHERE discovery_id=?",
                (json.dumps(evidence), self.discovery_id),
            )
        with patch("app.discovery.require_owner_access"), patch("app.discovery.validate_public_url"):
            with self.assertRaises(HTTPException) as error:
                discovery.approve_discovered_source(
                    self.discovery_id, authorization="Bearer test-owner"
                )
        self.assertEqual(error.exception.status_code, 409)
        with main.connect() as db:
            count = db.execute(
                "SELECT COUNT(*) AS n FROM stream_sources WHERE match_id=?",
                ("match-activation",),
            ).fetchone()["n"]
        self.assertEqual(count, 0)

    def test_delete_candidate_removes_only_its_own_registered_stream(self):
        own_source = "disc_" + self.discovery_id
        with main.connect() as db:
            db.execute(
                "UPDATE discovered_stream_sources SET registered_source_id=? WHERE discovery_id=?",
                (own_source, self.discovery_id),
            )
            db.execute("""
                INSERT INTO stream_sources
                  (match_id,source_id,label,url,priority,approved,enabled,health,
                   consecutive_failures,updated_at,added_by)
                VALUES(?,?,?,?,100,0,1,'pending',0,?,'ai_discovery')
            """, ("match-activation", own_source, "Own candidate",
                  "https://authorized.example/live.m3u8", self.stamp))
            db.execute("""
                INSERT INTO stream_sources
                  (match_id,source_id,label,url,priority,approved,enabled,health,
                   consecutive_failures,updated_at,added_by)
                VALUES(?,?,?,?,100,0,1,'pending',0,?,'admin')
            """, ("match-activation", "keep-me", "Manual source",
                  "https://manual.example/live.m3u8", self.stamp))
        with patch("app.discovery.require_owner_access"):
            result = discovery.delete_discovered_source(
                self.discovery_id, authorization="Bearer test-owner"
            )
        self.assertTrue(result["deleted"])
        with main.connect() as db:
            own = db.execute(
                "SELECT COUNT(*) AS n FROM stream_sources WHERE match_id=? AND source_id=?",
                ("match-activation", own_source),
            ).fetchone()["n"]
            other = db.execute(
                "SELECT COUNT(*) AS n FROM stream_sources WHERE match_id=? AND source_id='keep-me'",
                ("match-activation",),
            ).fetchone()["n"]
            candidate = db.execute(
                "SELECT COUNT(*) AS n FROM discovered_stream_sources WHERE discovery_id=?",
                (self.discovery_id,),
            ).fetchone()["n"]
        self.assertEqual(own, 0)
        self.assertEqual(other, 1)
        self.assertEqual(candidate, 0)


if __name__ == "__main__":
    unittest.main()

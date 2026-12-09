"""Tests for autonomous stream-candidate technical triage."""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import main, discovery, source_orchestrator


class SourceOrchestratorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "triage.sqlite3")
        self.env = patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": self.db_path}, clear=False)
        self.env.start()
        main.DB_PATH = Path(self.db_path)
        main.initialize_database()
        discovery.ensure_schema()
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                ("match-1", "Bangladesh vs India", "Cricket", "upcoming", main.utc_now()),
            )
            db.execute(
                """INSERT INTO discovered_stream_sources
                (discovery_id,match_id,label,url,evidence_json,status,submitted_at)
                VALUES(?,?,?,?,?,'pending',?)""",
                ("candidate-1", "match-1", "Candidate", "https://media.example/live.m3u8",
                 json.dumps({"provider": "test"}), main.utc_now()),
            )

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_healthy_probe_records_evidence_but_never_approves(self):
        async def fake_probe(client, url):
            self.assertEqual(url, "https://media.example/live.m3u8")
            return True, ""
        with patch("app.source_orchestrator.probe_http_media", fake_probe):
            result = asyncio.run(source_orchestrator.probe_pending_sources(force=True))
        self.assertEqual(result["healthy"], 1)
        self.assertEqual(result["auto_approved"], 0)
        self.assertEqual(result["viewer_eligible"], 0)
        with main.connect() as db:
            row = db.execute(
                "SELECT status,evidence_json FROM discovered_stream_sources WHERE discovery_id='candidate-1'"
            ).fetchone()
        self.assertEqual(row["status"], "pending")
        evidence = json.loads(row["evidence_json"])
        self.assertEqual(evidence["technical_probe"]["status"], "healthy")
        self.assertEqual(evidence["provider"], "test")

    def test_failed_probe_is_recorded_as_unhealthy_and_pending(self):
        async def fake_probe(client, url):
            return False, "invalid_hls_playlist"
        with patch("app.source_orchestrator.probe_http_media", fake_probe):
            result = asyncio.run(source_orchestrator.probe_pending_sources(force=True))
        self.assertEqual(result["unhealthy"], 1)
        with main.connect() as db:
            row = db.execute(
                "SELECT status,evidence_json FROM discovered_stream_sources WHERE discovery_id='candidate-1'"
            ).fetchone()
        self.assertEqual(row["status"], "pending")
        self.assertEqual(json.loads(row["evidence_json"])["technical_probe"]["error_code"],
                         "invalid_hls_playlist")

    def test_source_pages_are_retained_for_review_but_not_probed_as_media(self):
        with main.connect() as db:
            db.execute(
                "INSERT INTO discovered_stream_sources"
                "(discovery_id,match_id,label,url,evidence_json,status,submitted_at) "
                "VALUES(?,?,?,?,?,'pending',?)",
                ("page-1", "match-1", "Watch page", "https://media.example/watch",
                 json.dumps({"candidate_kind": "source_page"}), main.utc_now()),
            )
        probed_urls = []
        async def fake_probe(client, url):
            probed_urls.append(url)
            return True, ""
        async def fake_extract(force=False):
            return {"ok": True, "pages_checked": 0, "failed": 0}
        with patch("app.source_orchestrator.probe_http_media", fake_probe):
            with patch("app.source_page_extractor.extract_pending_source_pages", fake_extract):
                result = asyncio.run(source_orchestrator.probe_pending_sources(force=True))
        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["skipped"], 0)
        self.assertEqual(probed_urls, ["https://media.example/live.m3u8"])
        with main.connect() as db:
            row = db.execute(
                "SELECT status FROM discovered_stream_sources WHERE discovery_id='page-1'"
            ).fetchone()
        self.assertEqual(row["status"], "pending")

    def test_capability_explicitly_disables_auto_approval(self):
        capability = source_orchestrator.source_probe_capability()
        self.assertTrue(capability["automatic"])
        self.assertFalse(capability["auto_approves"])
        self.assertFalse(capability["viewer_activation"])


if __name__ == "__main__":
    unittest.main()

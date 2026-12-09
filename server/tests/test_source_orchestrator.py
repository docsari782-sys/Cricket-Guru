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


    def test_probe_batch_round_robins_across_matches(self):
        with main.connect() as db:
            for index in range(1, 15):
                db.execute(
                    """INSERT INTO discovered_stream_sources
                    (discovery_id,match_id,label,url,evidence_json,status,submitted_at)
                    VALUES(?,?,?,?,?,'pending',?)""",
                    (f"older-{index}", "match-1", f"Old {index}",
                     f"https://media.example/old-{index}.m3u8",
                     json.dumps({"candidate_kind": "media_manifest",
                                 "match_identity": {"confidence": "high"}}),
                     "2026-01-01T00:00:00+00:00"),
                )
            db.execute(
                "INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                ("match-2", "Australia vs England", "Cricket", "upcoming", main.utc_now()),
            )
            db.execute(
                """INSERT INTO discovered_stream_sources
                (discovery_id,match_id,label,url,evidence_json,status,submitted_at)
                VALUES(?,?,?,?,?,'pending',?)""",
                ("other-match", "match-2", "Other match", "https://other.example/live.m3u8",
                 json.dumps({"candidate_kind": "media_manifest",
                             "match_identity": {"confidence": "high"}}), main.utc_now()),
            )
        probed = []
        async def fake_probe(client, url):
            probed.append(url)
            return True, ""
        async def fake_extract(force=False):
            return {"ok": True, "pages_checked": 0, "failed": 0}
        with patch("app.source_orchestrator.probe_http_media", fake_probe):
            with patch("app.source_page_extractor.extract_pending_source_pages", fake_extract):
                result = asyncio.run(source_orchestrator.probe_pending_sources(force=True))
        self.assertEqual(result["checked"], source_orchestrator.MAX_CANDIDATES_PER_CYCLE)
        self.assertIn("https://other.example/live.m3u8", probed)
        self.assertLess(probed.index("https://other.example/live.m3u8"), 12)

    def test_source_pages_do_not_consume_candidate_query_batch(self):
        with main.connect() as db:
            for index in range(510):
                db.execute(
                    """INSERT INTO discovered_stream_sources
                    (discovery_id,match_id,label,url,evidence_json,status,submitted_at)
                    VALUES(?,?,?,?,?,'pending',?)""",
                    (f"page-{index}", "match-1", "Watch page",
                     f"https://pages.example/watch/{index}",
                     json.dumps({"candidate_kind": "source_page"}),
                     "2026-01-01T00:00:00+00:00"),
                )
        probed = []
        async def fake_probe(client, url):
            probed.append(url)
            return True, ""
        async def fake_extract(force=False):
            return {"ok": True, "pages_checked": 0, "failed": 0}
        with patch("app.source_orchestrator.probe_http_media", fake_probe):
            with patch("app.source_page_extractor.extract_pending_source_pages", fake_extract):
                result = asyncio.run(source_orchestrator.probe_pending_sources(force=True))
        self.assertEqual(result["checked"], 1)
        self.assertEqual(probed, ["https://media.example/live.m3u8"])

    def test_recently_probed_candidates_do_not_fill_bounded_query_batch(self):
        recent = main.utc_now()
        with main.connect() as db:
            for index in range(510):
                db.execute(
                    """INSERT INTO discovered_stream_sources
                    (discovery_id,match_id,label,url,evidence_json,status,submitted_at)
                    VALUES(?,?,?,?,?,'pending',?)""",
                    (f"recent-{index}", "match-1", "Recently checked",
                     f"https://media.example/recent-{index}.m3u8",
                     json.dumps({"technical_probe": {"checked_at": recent}}),
                     "2026-01-01T00:00:00+00:00"),
                )
        probed = []
        async def fake_probe(client, url):
            probed.append(url)
            return True, ""
        async def fake_extract(force=False):
            return {"ok": True, "pages_checked": 0, "failed": 0}
        with patch("app.source_orchestrator.probe_http_media", fake_probe):
            with patch("app.source_page_extractor.extract_pending_source_pages", fake_extract):
                result = asyncio.run(source_orchestrator.probe_pending_sources(force=False))
        self.assertEqual(result["checked"], 1)
        self.assertEqual(probed, ["https://media.example/live.m3u8"])

    def test_capability_explicitly_disables_auto_approval(self):
        capability = source_orchestrator.source_probe_capability()
        self.assertTrue(capability["automatic"])
        self.assertFalse(capability["auto_approves"])
        self.assertFalse(capability["viewer_activation"])
        self.assertEqual(capability["scheduling_strategy"], "round_robin_by_match")
        self.assertTrue(capability["match_fairness"])
        self.assertTrue(capability["source_pages_excluded_before_batch_limit"])


if __name__ == "__main__":
    unittest.main()

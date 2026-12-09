"""Tests for safe source-page manifest extraction."""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import main, discovery, source_page_extractor


class SourcePageExtractorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "extractor.sqlite3")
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
                ("page-1", "match-1", "Watch page", "https://pages.example/watch",
                 json.dumps({"candidate_kind": "source_page", "event": "Bangladesh vs India",
                             "rights_status": "unknown", "requires_owner_review": True}),
                 main.utc_now()),
            )

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_extracts_https_manifests_from_html_and_resolves_relative_urls(self):
        html = """
          <video data-hls="https://cdn.example/live.m3u8"></video>
          <a href="/streams/backup.mpd">Backup</a>
          <script>var playlist = "https://cdn.example/live.m3u8";</script>
          <a href="http://insecure.example/no.m3u8">Insecure</a>
          <a href="https://cdn.example/private.m3u8?token=secret">Signed</a>
        """
        with patch("app.source_page_extractor.validate_public_url"):
            found = source_page_extractor.extract_manifest_urls(html, "https://pages.example/watch")
        self.assertEqual(found, [
            "https://cdn.example/live.m3u8",
            "https://pages.example/streams/backup.mpd",
        ])

    def test_source_page_fetch_inserts_pending_manifest_with_provenance(self):
        async def fake_fetch(client, url):
            self.assertEqual(url, "https://pages.example/watch")
            return '<video data-hls="https://cdn.example/live.m3u8"></video>', ""

        with patch("app.source_page_extractor._fetch_page", fake_fetch):
            with patch("app.source_page_extractor.validate_public_url"):
                result = asyncio.run(source_page_extractor.extract_pending_source_pages(force=True))

        self.assertEqual(result["pages_checked"], 1)
        self.assertEqual(result["submitted"], 1)
        self.assertEqual(result["auto_approved"], 0)
        self.assertEqual(result["viewer_eligible"], 0)
        with main.connect() as db:
            child = db.execute(
                "SELECT status,url,evidence_json FROM discovered_stream_sources "
                "WHERE discovery_id!='page-1'"
            ).fetchone()
            parent = db.execute(
                "SELECT evidence_json FROM discovered_stream_sources WHERE discovery_id='page-1'"
            ).fetchone()
        self.assertEqual(child["status"], "pending")
        self.assertEqual(child["url"], "https://cdn.example/live.m3u8")
        evidence = json.loads(child["evidence_json"])
        self.assertEqual(evidence["candidate_kind"], "media_manifest")
        self.assertEqual(evidence["parent_discovery_id"], "page-1")
        self.assertEqual(evidence["rights_status"], "unknown")
        self.assertTrue(evidence["requires_owner_review"])
        self.assertEqual(json.loads(parent["evidence_json"])["source_page_extraction"]["status"], "complete")

    def test_extraction_is_idempotent(self):
        async def fake_fetch(client, url):
            return '<a href="https://cdn.example/live.m3u8">watch</a>', ""

        with patch("app.source_page_extractor._fetch_page", fake_fetch):
            with patch("app.source_page_extractor.validate_public_url"):
                first = asyncio.run(source_page_extractor.extract_pending_source_pages(force=True))
                second = asyncio.run(source_page_extractor.extract_pending_source_pages(force=True))

        self.assertEqual(first["submitted"], 1)
        self.assertEqual(second["submitted"], 0)
        self.assertEqual(second["duplicates"], 1)

    def test_recently_extracted_pages_do_not_starve_older_unchecked_pages(self):
        recent = main.utc_now()
        with main.connect() as db:
            for index in range(205):
                db.execute(
                    """INSERT INTO discovered_stream_sources
                    (discovery_id,match_id,label,url,evidence_json,status,submitted_at)
                    VALUES(?,?,?,?,?,'pending',?)""",
                    (f"recent-page-{index}", "match-1", "Recently extracted",
                     f"https://pages.example/recent/{index}",
                     json.dumps({"candidate_kind": "source_page",
                                 "source_page_extraction": {"checked_at": recent}}),
                     "2026-01-01T00:00:00+00:00"),
                )
        fetched = []
        async def fake_fetch(client, url):
            fetched.append(url)
            return "<html>no manifests</html>", ""
        with patch("app.source_page_extractor._fetch_page", fake_fetch):
            result = asyncio.run(source_page_extractor.extract_pending_source_pages(force=False))
        self.assertEqual(result["pages_checked"], 1)
        self.assertEqual(fetched, ["https://pages.example/watch"])

    def test_capability_keeps_activation_disabled(self):
        capability = source_page_extractor.source_page_extraction_capability()
        self.assertTrue(capability["automatic"])
        self.assertFalse(capability["follows_redirects"])
        self.assertFalse(capability["executes_page_scripts"])
        self.assertFalse(capability["auto_approves"])
        self.assertFalse(capability["viewer_activation"])


    def test_fetch_page_rejects_redirects_without_following_them(self):
        class Response:
            status = 302
            headers = {"Content-Type": "text/html"}
            content_length = 0
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                return False

        class Session:
            calls = 0
            def get(self, url, **kwargs):
                self.calls += 1
                self.assert_no_redirect = kwargs.get("allow_redirects") is False
                return Response()

        session = Session()
        html, error = asyncio.run(source_page_extractor._fetch_page(session, "https://pages.example/watch"))
        self.assertIsNone(html)
        self.assertEqual(error, "redirect_blocked")
        self.assertEqual(session.calls, 1)
        self.assertTrue(session.assert_no_redirect)

    def test_fetch_page_rejects_unexpected_mime_type(self):
        class Response:
            status = 200
            headers = {"Content-Type": "application/octet-stream"}
            content_length = 0
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                return False

        class Session:
            def get(self, url, **kwargs):
                return Response()

        html, error = asyncio.run(source_page_extractor._fetch_page(Session(), "https://pages.example/watch"))
        self.assertIsNone(html)
        self.assertEqual(error, "not_html_or_json")

    def test_fetch_page_enforces_streamed_body_size_limit(self):
        class Content:
            async def iter_chunked(self, size):
                yield b"x" * 32

        class Response:
            status = 200
            headers = {"Content-Type": "text/html"}
            content_length = None
            content = Content()
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                return False

        class Session:
            def get(self, url, **kwargs):
                return Response()

        with patch("app.source_page_extractor.MAX_PAGE_BYTES", 16):
            html, error = asyncio.run(source_page_extractor._fetch_page(Session(), "https://pages.example/watch"))
        self.assertIsNone(html)
        self.assertEqual(error, "page_too_large")

    def test_fetch_page_rejects_non_https_before_network_request(self):
        class Session:
            called = False
            def get(self, url, **kwargs):
                self.called = True
                raise AssertionError("network request must not be made")

        session = Session()
        html, error = asyncio.run(source_page_extractor._fetch_page(session, "http://pages.example/watch"))
        self.assertIsNone(html)
        self.assertEqual(error, "https_required")
        self.assertFalse(session.called)



    def test_extracts_escaped_manifest_urls_from_static_script_text(self):
        html = r'<script>const playlist = "https:\\/\\/cdn.example\\/live.m3u8";</script>'
        with patch("app.source_page_extractor.validate_public_url"):
            found = source_page_extractor.extract_manifest_urls(html, "https://pages.example/watch")
        self.assertEqual(found, ["https://cdn.example/live.m3u8"])


if __name__ == "__main__":
    unittest.main()

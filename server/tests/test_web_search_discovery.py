"""Tests for broad web search discovery and strict Pending-only intake."""
import asyncio
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app import main, web_search_discovery


class FakeResponse:
    status_code = 200
    content = b'{}'

    def json(self):
        return {
            "sportsResults": [{"title": "Bangladesh live score"}],
            "organic": [
                {"title": "Official match broadcast information", "link": "https://example.com/match.m3u8", "snippet": "Team Alpha vs Team Beta"},
                {"title": "Watch page result", "link": "https://example.com/watch-match", "snippet": "Team Alpha vs Team Beta"},
                {"title": "Insecure result", "link": "http://example.com/live", "snippet": "unsafe"},
            ]
        }


class FakeAsyncClient:
    def __init__(self, **kwargs):
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def post(self, url, *, json, headers):
        self.calls.append((url, json, headers))
        return FakeResponse()


class WebSearchDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "web-search.sqlite3")
        self.env = patch.dict(os.environ, {
            "CRICKET_GURU_DB_PATH": self.db_path,
            "CRICKET_GURU_SERPER_API_KEY": "test-search-key",
            "CRICKET_GURU_TAVILY_API_KEY": "",
        }, clear=True)
        self.env.start()
        self.db_patch = patch.object(main, "DB_PATH", Path(self.db_path))
        self.db_patch.start()
        main.initialize_database()
        scheduled = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,scheduled_at,updated_at) "
                "VALUES(?,?,?,?,?,?)",
                ("match-web-1", "Team Alpha vs Team Beta", "Cricket", "upcoming",
                 scheduled, main.utc_now()),
            )

    def tearDown(self):
        self.db_patch.stop()
        self.env.stop()
        self.temp.cleanup()

    def test_web_results_enter_pending_queue_only_and_are_deduplicated(self):
        fake_client = FakeAsyncClient()
        with patch.object(web_search_discovery.httpx, "AsyncClient", return_value=fake_client):
            with patch.object(web_search_discovery, "validate_public_url"):
                result = asyncio.run(web_search_discovery.discover_web_candidates())
            self.assertEqual(result["last_status"], "success")
            self.assertEqual(result["submitted"], 2)
            self.assertEqual(result["rejected"], 8)
            self.assertEqual(result["duplicates"], 14)
            self.assertEqual(len(fake_client.calls), 8)
            self.assertEqual(fake_client.calls[0][0], "https://google.serper.dev/search")
            self.assertEqual(fake_client.calls[0][1]["gl"], "bd")
            self.assertEqual(fake_client.calls[0][2]["X-API-KEY"], "test-search-key")
            with main.connect() as db:
                rows = db.execute(
                    "SELECT discovery_method,status,url,evidence_json FROM discovered_stream_sources"
                ).fetchall()
            self.assertEqual(len(rows), 2)
            manifest_row = next(row for row in rows if row["url"] == "https://example.com/match.m3u8")
            page_row = next(row for row in rows if row["url"] == "https://example.com/watch-match")
            self.assertEqual(manifest_row["discovery_method"], "serper_web_search")
            self.assertEqual(manifest_row["status"], "pending")
            evidence = json.loads(manifest_row["evidence_json"])
            self.assertEqual(evidence["candidate_kind"], "media_manifest")
            self.assertEqual(json.loads(page_row["evidence_json"])["candidate_kind"], "source_page")
            self.assertEqual(evidence["provider"], "Serper Search API")
            self.assertEqual(evidence["match_identity"]["confidence"], "high")
            self.assertEqual(evidence["rights_status"], "unknown")
            self.assertTrue(evidence["requires_owner_review"])
            self.assertEqual(evidence["authorization_evidence"], "not_provided_by_search_result")

            duplicate_scan = asyncio.run(web_search_discovery.discover_web_candidates())
            self.assertTrue(duplicate_scan["skipped"])
            self.assertEqual(len(fake_client.calls), 8)

    def test_web_discovery_includes_matches_scheduled_within_48_hours(self):
        scheduled = (datetime.now(timezone.utc) + timedelta(hours=36)).isoformat()
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,scheduled_at,updated_at) VALUES(?,?,?,?,?,?)",
                ("match-web-48h", "Team Gamma vs Team Delta", "Football", "upcoming", scheduled, main.utc_now()),
            )
        fake_client = FakeAsyncClient()
        with patch.object(web_search_discovery.httpx, "AsyncClient", return_value=fake_client), \
             patch.object(web_search_discovery, "validate_public_url"):
            result = asyncio.run(web_search_discovery.discover_web_candidates())
        self.assertEqual(result["matches_checked"], 2)
        self.assertTrue(any("Team Gamma vs Team Delta" in call[1]["q"] for call in fake_client.calls))

    def test_discovery_selects_least_recently_scanned_match_first(self):
        scheduled = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,scheduled_at,updated_at) VALUES(?,?,?,?,?,?)",
                ("match-web-2", "Team Gamma vs Team Delta", "Cricket", "upcoming", scheduled, main.utc_now()),
            )
        main.set_setting(
            "web_search_match_last_scan:match-web-1",
            (datetime.now(timezone.utc) - timedelta(minutes=90)).isoformat(),
        )
        fake_client = FakeAsyncClient()
        with patch.object(web_search_discovery.httpx, "AsyncClient", return_value=fake_client), \
             patch.object(web_search_discovery, "validate_public_url"):
            result = asyncio.run(web_search_discovery.discover_web_candidates())
        self.assertEqual(result["matches_checked"], 2)
        self.assertIn("Team Gamma vs Team Delta", fake_client.calls[0][1]["q"])
        self.assertEqual(result["selection_strategy"], "oldest_scan_first_live_tiebreak")
        self.assertEqual(result["eligible_matches_available"], 2)

    def test_recently_scanned_match_is_skipped_during_one_hour_cooldown(self):
        scheduled = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,scheduled_at,updated_at) VALUES(?,?,?,?,?,?)",
                ("match-web-2", "Team Gamma vs Team Delta", "Cricket", "upcoming", scheduled, main.utc_now()),
            )
        main.set_setting(
            "web_search_match_last_scan:match-web-1",
            (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat(),
        )
        fake_client = FakeAsyncClient()
        with patch.object(web_search_discovery.httpx, "AsyncClient", return_value=fake_client):
            with patch.object(web_search_discovery, "validate_public_url"):
                result = asyncio.run(web_search_discovery.discover_web_candidates())
        self.assertEqual(result["matches_checked"], 1)
        self.assertEqual(result["eligible_matches_available"], 1)
        self.assertIn("Team Gamma vs Team Delta", fake_client.calls[0][1]["q"])

    def test_scan_timestamp_parser_normalizes_offsets_and_rejects_invalid_values(self):
        parsed = web_search_discovery._parse_scan_timestamp("2026-12-09T12:00:00+06:00")
        self.assertEqual(parsed.utcoffset(), timedelta(0))
        self.assertIsNone(web_search_discovery._parse_scan_timestamp("not-a-date"))

    def test_match_identity_scoring_requires_both_team_names_for_high_confidence(self):
        high = web_search_discovery._match_identity_assessment(
            "Team Alpha vs Team Beta",
            "Team Alpha vs Team Beta official live",
            "Live coverage for Team Alpha against Team Beta",
        )
        self.assertEqual(high["confidence"], "high")
        self.assertTrue(high["left_team_confirmed"])
        self.assertTrue(high["right_team_confirmed"])
        medium = web_search_discovery._match_identity_assessment(
            "Team Alpha vs Team Beta", "Team Alpha live stream", ""
        )
        self.assertEqual(medium["confidence"], "medium")
        low = web_search_discovery._match_identity_assessment(
            "Team Alpha vs Team Beta", "Official broadcast", ""
        )
        self.assertEqual(low["confidence"], "low")

    def test_explicitly_different_opponent_pair_is_flagged_as_mismatch(self):
        result = web_search_discovery._match_identity_assessment(
            "Bangladesh vs South Africa",
            "Bangladesh vs India T20 live stream",
            "Coverage of Bangladesh against India",
        )
        self.assertEqual(result["confidence"], "low")
        self.assertEqual(result["reason"], "conflicting_opponent_pair")
        self.assertTrue(result["conflicting_team_pair_detected"])
        self.assertFalse(result["left_team_confirmed"])
        self.assertFalse(result["right_team_confirmed"])

    def test_reversed_expected_opponent_pair_is_not_flagged_as_mismatch(self):
        result = web_search_discovery._match_identity_assessment(
            "Bangladesh vs South Africa",
            "South Africa vs Bangladesh official live",
            "",
        )
        self.assertEqual(result["confidence"], "high")
        self.assertFalse(result["conflicting_team_pair_detected"])
        self.assertEqual(result["matched_team_count"], 2)

    def test_unstructured_match_title_never_receives_high_identity_confidence(self):
        result = web_search_discovery._match_identity_assessment(
            "T20 World Cup Final", "T20 World Cup Final official stream", ""
        )
        self.assertEqual(result["confidence"], "low")
        self.assertEqual(result["reason"], "team_names_not_confirmed")

    def test_daily_query_budget_stops_external_search(self):
        usage = {
            "day": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "queries": web_search_discovery.MAX_DAILY_QUERIES,
        }
        main.set_setting("web_search_daily_usage", json.dumps(usage))
        fake_client = FakeAsyncClient()
        with patch.object(web_search_discovery.httpx, "AsyncClient", return_value=fake_client):
            result = asyncio.run(web_search_discovery.discover_web_candidates())
        self.assertTrue(result["skipped"])
        self.assertEqual(result["reason"], "daily_query_budget_reached")
        self.assertEqual(fake_client.calls, [])

    def test_automatic_discovery_falls_back_to_brave(self):
        class Response:
            def __init__(self, status, payload):
                self.status_code = status
                self._payload = payload
                self.content = b"{}"

            def json(self):
                return self._payload

        class Client:
            def __init__(self):
                self.calls = []
                self.responses = [
                    Response(429, {}),
                    Response(200, {"web": {"results": [
                        {"title": "Team Alpha vs Team Beta official", "url": "https://example.org/live",
                         "description": "Team Alpha versus Team Beta"}
                    ]}}),
                ]

            async def post(self, url, *, json, headers):
                self.calls.append((url, json, headers))
                return self.responses.pop(0)

        client = Client()
        results = asyncio.run(web_search_discovery._search_match(
            client, "serper-test-key", "Team Alpha vs Team Beta live stream", "brave-test-key"
        ))
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["provider"], "Brave")
        self.assertEqual(client.calls[0][0], web_search_discovery.SERPER_SEARCH_URL)
        self.assertEqual(client.calls[1][0], web_search_discovery.BRAVE_SEARCH_URL)
        self.assertEqual(client.calls[1][2]["X-Subscription-Token"], "brave-test-key")

    def test_automatic_discovery_falls_back_to_tavily_after_serper(self):
        class Response:
            def __init__(self, status, payload):
                self.status_code = status
                self._payload = payload
                self.content = b"{}"
            def json(self):
                return self._payload

        class Client:
            def __init__(self):
                self.calls = []
                self.responses = [
                    Response(429, {}), Response(503, {}),
                    Response(200, {"results": [
                        {"title": "Team Alpha vs Team Beta match update",
                         "url": "https://espncricinfo.com/story/match",
                         "content": "Latest verified match update"}
                    ]}),
                ]
            async def post(self, url, *, json, headers):
                self.calls.append((url, json, headers))
                return self.responses.pop(0)

        client = Client()
        results = asyncio.run(web_search_discovery._search_match(
            client, "serper-key", "Team Alpha vs Team Beta update", "", "tavily-key"
        ))
        self.assertEqual(results[0]["provider"], "Tavily")
        self.assertEqual(results[0]["description"], "Latest verified match update")
        self.assertEqual(client.calls[1][0], web_search_discovery.TAVILY_SEARCH_URL)
        self.assertEqual(client.calls[1][1]["topic"], "news")
        self.assertIn("espncricinfo.com", client.calls[1][1]["include_domains"])
        self.assertEqual(client.calls[1][2]["Authorization"], "Bearer tavily-key")

    def test_automatic_discovery_uses_brave_only_after_serper_and_tavily_fail(self):
        class Response:
            def __init__(self, status, payload):
                self.status_code = status
                self._payload = payload
                self.content = b"{}"
            def json(self):
                return self._payload

        class Client:
            def __init__(self):
                self.calls = []
                self.responses = [
                    Response(503, {}), Response(429, {}),
                    Response(200, {"web": {"results": [
                        {"title": "Team Alpha vs Team Beta", "url": "https://example.org/live",
                         "description": "Team Alpha versus Team Beta match"}
                    ]}}),
                ]
            async def post(self, url, *, json, headers):
                self.calls.append((url, json, headers))
                return self.responses.pop(0)

        client = Client()
        results = asyncio.run(web_search_discovery._search_match(
            client, "serper-key", "Team Alpha vs Team Beta", "brave-key", "tavily-key"
        ))
        self.assertEqual(results[0]["provider"], "Brave")
        self.assertEqual(client.calls[1][0], web_search_discovery.TAVILY_SEARCH_URL)
        self.assertEqual(client.calls[2][0], web_search_discovery.BRAVE_SEARCH_URL)

    def test_search_is_disabled_without_server_secret(self):
        with patch.dict(os.environ, {"CRICKET_GURU_SERPER_API_KEY": ""}, clear=False):
            result = asyncio.run(web_search_discovery.discover_web_candidates())
        self.assertTrue(result["skipped"])
        self.assertEqual(result["reason"], "api_key_missing")

    def test_non_https_results_are_rejected_before_url_validation(self):
        self.assertIsNone(web_search_discovery._candidate_url("http://example.com/live.m3u8"))
        with patch.object(web_search_discovery, "validate_public_url"):
            page = web_search_discovery._candidate_url("https://example.com/watch-page")
        self.assertEqual(web_search_discovery._candidate_kind(page), "source_page")
        self.assertIsNone(web_search_discovery._candidate_url(
            "https://example.com/live.m3u8?api_key=secret"
        ))
        self.assertIsNone(web_search_discovery._candidate_url("javascript:alert(1)"))


if __name__ == "__main__":
    unittest.main()

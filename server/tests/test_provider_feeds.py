"""Tests for Owner-configured M3U and JSON discovery feeds."""
import json
import os
import unittest
from unittest.mock import patch

from app import provider_feeds


class ProviderFeedParserTests(unittest.TestCase):
    def test_m3u_requires_exact_match_id_metadata(self):
        text = """#EXTM3U
#EXTINF:-1 tvg-name="Bangladesh v India" match_id="live-1",Bangladesh v India HD
https://1.1.1.1/live.m3u8
#EXTINF:-1 tvg-name="Unmapped sports channel",Unknown
https://1.1.1.1/other.m3u8
"""
        parsed = provider_feeds._parse_m3u(text, "public-feed", "SG")
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["match_id"], "live-1")
        self.assertEqual(parsed[0]["label"], "Bangladesh v India HD")

    def test_json_feed_accepts_sources_array_and_exact_match_id(self):
        body = json.dumps({"sources": [
            {"match_id": "live-2", "url": "https://1.1.1.1/a.m3u8", "name": "Feed A"},
            {"url": "https://1.1.1.1/no-match.m3u8", "name": "No mapping"},
        ]})
        parsed = provider_feeds._parse_json(body, "provider-x", "GB")
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["match_id"], "live-2")
        self.assertEqual(parsed[0]["provider"], "provider-x")

    def test_feed_config_must_be_json_array(self):
        import tempfile
        from pathlib import Path
        from app import main
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "invalid-config.sqlite3")
            with patch.dict(os.environ, {
                "CRICKET_GURU_DB_PATH": db_path,
                "CRICKET_GURU_DISCOVERY_FEEDS_JSON": '{"url":"https://1.1.1.1/feed.m3u',
            }):
                with patch.object(main, "DB_PATH", Path(db_path)):
                    with self.assertRaises(ValueError):
                        provider_feeds._configured_feeds()

    def test_unconfigured_feeds_do_not_fetch(self):
        with patch.dict(os.environ, {"CRICKET_GURU_DISCOVERY_FEEDS_JSON": ""}, clear=False):
            import asyncio
            result = asyncio.run(provider_feeds.discover_from_configured_feeds())
        self.assertFalse(result["configured"])
        self.assertEqual(result["feeds_checked"], 0)


    def test_owner_can_manage_feed_registry(self):
        import tempfile
        from pathlib import Path
        from app import main
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "feeds.sqlite3")
            with patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": db_path, "CRICKET_GURU_OWNER_TOKEN": "owner-secret"}):
                with patch.object(main, "DB_PATH", Path(db_path)):
                    created = provider_feeds.create_discovery_feed(
                        provider_feeds.DiscoveryFeedInput(
                            url="https://1.1.1.1/sports.m3u",
                            feed_type="m3u", provider="Test Feed", country="BD",
                        ),
                        authorization="Bearer owner-secret",
                    )
                    feed_id = created["feed"]["feed_id"]
                    self.assertTrue(created["feed"]["enabled"])
                    self.assertEqual(len(provider_feeds.list_discovery_feeds(
                        authorization="Bearer owner-secret")["feeds"]), 1)
                    updated = provider_feeds.update_discovery_feed(
                        feed_id, provider_feeds.DiscoveryFeedPatch(enabled=False),
                        authorization="Bearer owner-secret",
                    )
                    self.assertFalse(updated["feed"]["enabled"])
                    deleted = provider_feeds.delete_discovery_feed(
                        feed_id, authorization="Bearer owner-secret")
                    self.assertTrue(deleted["deleted"])
                    self.assertEqual(provider_feeds.list_discovery_feeds(
                        authorization="Bearer owner-secret")["feeds"], [])

    def test_feed_url_rejects_secret_query_parameters(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException):
            provider_feeds._validate_feed_url("https://1.1.1.1/feed.m3u?api_key=secret")

    def test_feed_registry_requires_owner_authentication(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException):
            provider_feeds.list_discovery_feeds(authorization="Bearer wrong")


    def test_scan_history_is_owner_only_and_keeps_bounded_diagnostics(self):
        import tempfile
        from pathlib import Path
        from app import main
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "feed-history.sqlite3")
            with patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": db_path, "CRICKET_GURU_OWNER_TOKEN": "owner-secret"}):
                with patch.object(main, "DB_PATH", Path(db_path)):
                    created = provider_feeds.create_discovery_feed(
                        provider_feeds.DiscoveryFeedInput(
                            url="https://1.1.1.1/history.m3u", feed_type="m3u",
                            provider="History Feed", country="BD",
                        ), authorization="Bearer owner-secret",
                    )
                    feed = {"feed_id": created["feed"]["feed_id"], "provider": "History Feed", "country": "BD"}
                    provider_feeds._record_feed_run(
                        feed, status="partial", entries_seen=4, submitted=2,
                        duplicates=1, rejected=1, error_code="ValueError",
                        started_at="2026-12-05T00:00:00+00:00",
                    )
                    history = provider_feeds.list_discovery_feed_history(
                        feed_id=feed["feed_id"], limit=10,
                        authorization="Bearer owner-secret",
                    )
                    self.assertEqual(len(history["runs"]), 1)
                    self.assertEqual(history["runs"][0]["status"], "partial")
                    self.assertEqual(history["runs"][0]["entries_seen"], 4)
                    self.assertEqual(history["runs"][0]["submitted"], 2)
                    self.assertEqual(history["runs"][0]["duplicates"], 1)
                    self.assertEqual(history["runs"][0]["rejected"], 1)
                    self.assertNotIn("url", history["runs"][0])
                    self.assertEqual(history["retention_hours"], 12)

    def test_scan_history_requires_owner_authentication(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException):
            provider_feeds.list_discovery_feed_history(authorization="Bearer wrong")



    def test_scan_history_excludes_records_older_than_12_hours(self):
        import tempfile
        from datetime import datetime, timedelta, timezone
        from pathlib import Path
        from app import main
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "old-feed-history.sqlite3")
            with patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": db_path, "CRICKET_GURU_OWNER_TOKEN": "owner-secret"}):
                with patch.object(main, "DB_PATH", Path(db_path)):
                    provider_feeds.ensure_feed_schema()
                    old = (datetime.now(timezone.utc) - timedelta(hours=13)).isoformat()
                    with main.connect() as db:
                        db.execute("""
                          INSERT INTO discovery_feed_runs
                            (run_id,feed_id,provider,country,status,entries_seen,submitted,
                             duplicates,rejected,error_code,started_at,completed_at)
                          VALUES('old-run','feed-1','Old Feed','BD','success',1,1,0,0,'',?,?)
                        """, (old, old))
                    history = provider_feeds.list_discovery_feed_history(
                        feed_id="feed-1", authorization="Bearer owner-secret",
                    )
                    self.assertEqual(history["runs"], [])


    def test_manual_scan_requires_owner_authentication(self):
        import asyncio
        from fastapi import HTTPException
        with self.assertRaises(HTTPException):
            asyncio.run(provider_feeds.scan_discovery_feed_now(
                "feed-id", authorization="Bearer wrong"))

    def test_manual_scan_rejects_missing_and_paused_feeds(self):
        import asyncio
        import tempfile
        from pathlib import Path
        from fastapi import HTTPException
        from app import main
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "manual-scan.sqlite3")
            with patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": db_path, "CRICKET_GURU_OWNER_TOKEN": "owner-secret"}):
                with patch.object(main, "DB_PATH", Path(db_path)):
                    with self.assertRaises(HTTPException) as missing:
                        asyncio.run(provider_feeds.scan_discovery_feed_now(
                            "missing", authorization="Bearer owner-secret"))
                    self.assertEqual(missing.exception.status_code, 404)
                    created = provider_feeds.create_discovery_feed(
                        provider_feeds.DiscoveryFeedInput(
                            url="https://1.1.1.1/paused.m3u", feed_type="m3u",
                            provider="Paused Feed", enabled=False,
                        ), authorization="Bearer owner-secret")
                    with self.assertRaises(HTTPException) as paused:
                        asyncio.run(provider_feeds.scan_discovery_feed_now(
                            created["feed"]["feed_id"], authorization="Bearer owner-secret"))
                    self.assertEqual(paused.exception.status_code, 409)

    def test_manual_scan_records_blocked_history_when_agent_token_missing(self):
        import asyncio
        import tempfile
        from pathlib import Path
        from app import main
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "manual-blocked.sqlite3")
            with patch.dict(os.environ, {
                "CRICKET_GURU_DB_PATH": db_path, "CRICKET_GURU_OWNER_TOKEN": "owner-secret",
                "CRICKET_GURU_DISCOVERY_TOKEN": "",
            }):
                with patch.object(main, "DB_PATH", Path(db_path)):
                    created = provider_feeds.create_discovery_feed(
                        provider_feeds.DiscoveryFeedInput(
                            url="https://1.1.1.1/manual.m3u", feed_type="m3u",
                            provider="Manual Feed",
                        ), authorization="Bearer owner-secret")
                    result = asyncio.run(provider_feeds.scan_discovery_feed_now(
                        created["feed"]["feed_id"], authorization="Bearer owner-secret"))
                    self.assertTrue(result["ok"])
                    self.assertEqual(result["error"], "discovery_agent_token_missing")
                    history = provider_feeds.list_discovery_feed_history(
                        feed_id=created["feed"]["feed_id"],
                        authorization="Bearer owner-secret")
                    self.assertEqual(history["runs"][0]["status"], "blocked")


    def test_feed_scan_interval_and_retry_settings_are_persisted(self):
        import tempfile
        from pathlib import Path
        from app import main
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "feed-schedule.sqlite3")
            with patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": db_path, "CRICKET_GURU_OWNER_TOKEN": "owner-secret"}):
                with patch.object(main, "DB_PATH", Path(db_path)):
                    created = provider_feeds.create_discovery_feed(
                        provider_feeds.DiscoveryFeedInput(
                            url="https://1.1.1.1/schedule.m3u", feed_type="m3u",
                            provider="Schedule Feed", scan_interval_minutes=30, retry_attempts=2,
                        ), authorization="Bearer owner-secret")
                    feed = created["feed"]
                    self.assertEqual(feed["scan_interval_minutes"], 30)
                    self.assertEqual(feed["retry_attempts"], 2)
                    updated = provider_feeds.update_discovery_feed(
                        feed["feed_id"],
                        provider_feeds.DiscoveryFeedPatch(scan_interval_minutes=60, retry_attempts=0),
                        authorization="Bearer owner-secret")
                    self.assertEqual(updated["feed"]["scan_interval_minutes"], 60)
                    self.assertEqual(updated["feed"]["retry_attempts"], 0)

    def test_feed_scheduler_respects_interval_and_due_time(self):
        import tempfile
        from datetime import datetime, timedelta, timezone
        from pathlib import Path
        from app import main
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "feed-due.sqlite3")
            with patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": db_path, "CRICKET_GURU_OWNER_TOKEN": "owner-secret"}):
                with patch.object(main, "DB_PATH", Path(db_path)):
                    created = provider_feeds.create_discovery_feed(
                        provider_feeds.DiscoveryFeedInput(
                            url="https://1.1.1.1/due.m3u", feed_type="m3u",
                            provider="Due Feed", scan_interval_minutes=30,
                        ), authorization="Bearer owner-secret")
                    feed = {**created["feed"], "type": "m3u"}
                    self.assertEqual(provider_feeds._feeds_due_for_scan([feed]), [feed])
                    now = datetime.now(timezone.utc)
                    provider_feeds._record_feed_run(
                        feed, status="success", started_at=(now - timedelta(minutes=2)).isoformat())
                    self.assertEqual(provider_feeds._feeds_due_for_scan([feed], now=now), [])
                    self.assertEqual(provider_feeds._feeds_due_for_scan(
                        [feed], now=now + timedelta(minutes=31)), [feed])

    def test_feed_schedule_validation_is_bounded(self):
        from pydantic import ValidationError
        with self.assertRaises(ValidationError):
            provider_feeds.DiscoveryFeedInput(
                url="https://1.1.1.1/bad.m3u", provider="Bad", scan_interval_minutes=0)
        with self.assertRaises(ValidationError):
            provider_feeds.DiscoveryFeedInput(
                url="https://1.1.1.1/bad.m3u", provider="Bad", retry_attempts=9)




    def test_feed_auto_pauses_after_three_consecutive_failures(self):
        import tempfile
        from pathlib import Path
        from app import main
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "auto-pause.sqlite3"
            with patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": str(db_path), "CRICKET_GURU_OWNER_TOKEN": "owner-secret"}):
                with patch.object(main, "DB_PATH", db_path):
                    created = provider_feeds.create_discovery_feed(
                        provider_feeds.DiscoveryFeedInput(
                            url="https://1.1.1.1/failing.m3u", provider="Failing Feed"),
                        authorization="Bearer owner-secret")
                    feed = {"feed_id": created["feed"]["feed_id"], "provider": "Failing Feed"}
                    for _ in range(3):
                        provider_feeds._record_feed_run(
                            feed, status="error", error_code="ConnectError",
                            started_at=provider_feeds.datetime.now(provider_feeds.timezone.utc).isoformat())
                    listed = provider_feeds.list_discovery_feeds(authorization="Bearer owner-secret")["feeds"][0]
                    self.assertFalse(listed["enabled"])
                    self.assertEqual(listed["consecutive_failures"], 3)
                    self.assertEqual(listed["last_status"], "error")
                    self.assertIsNotNone(listed["auto_paused_at"])
                    self.assertEqual(provider_feeds._configured_feeds(), [])

    def test_success_resets_failures_and_blocked_does_not_increment(self):
        import tempfile
        from pathlib import Path
        from app import main
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "health-reset.sqlite3"
            with patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": str(db_path), "CRICKET_GURU_OWNER_TOKEN": "owner-secret"}):
                with patch.object(main, "DB_PATH", db_path):
                    created = provider_feeds.create_discovery_feed(
                        provider_feeds.DiscoveryFeedInput(
                            url="https://1.1.1.1/healthy.m3u", provider="Healthy Feed"),
                        authorization="Bearer owner-secret")
                    feed = {"feed_id": created["feed"]["feed_id"], "provider": "Healthy Feed"}
                    provider_feeds._record_feed_run(
                        feed, status="error", error_code="Timeout",
                        started_at=provider_feeds.datetime.now(provider_feeds.timezone.utc).isoformat())
                    provider_feeds._record_feed_run(
                        feed, status="blocked", error_code="discovery_agent_token_missing",
                        started_at=provider_feeds.datetime.now(provider_feeds.timezone.utc).isoformat())
                    current = provider_feeds.list_discovery_feeds(authorization="Bearer owner-secret")["feeds"][0]
                    self.assertEqual(current["consecutive_failures"], 1)
                    self.assertEqual(current["last_status"], "blocked")
                    provider_feeds._record_feed_run(
                        feed, status="success",
                        started_at=provider_feeds.datetime.now(provider_feeds.timezone.utc).isoformat())
                    current = provider_feeds.list_discovery_feeds(authorization="Bearer owner-secret")["feeds"][0]
                    self.assertEqual(current["consecutive_failures"], 0)
                    self.assertEqual(current["last_status"], "success")

    def test_owner_reenable_clears_auto_pause_state(self):
        import tempfile
        from pathlib import Path
        from app import main
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "reenable.sqlite3"
            with patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": str(db_path), "CRICKET_GURU_OWNER_TOKEN": "owner-secret"}):
                with patch.object(main, "DB_PATH", db_path):
                    created = provider_feeds.create_discovery_feed(
                        provider_feeds.DiscoveryFeedInput(
                            url="https://1.1.1.1/re-enable.m3u", provider="Re-enable Feed"),
                        authorization="Bearer owner-secret")
                    feed_id = created["feed"]["feed_id"]
                    feed = {"feed_id": feed_id, "provider": "Re-enable Feed"}
                    for _ in range(3):
                        provider_feeds._record_feed_run(
                            feed, status="error", error_code="Timeout",
                            started_at=provider_feeds.datetime.now(provider_feeds.timezone.utc).isoformat())
                    result = provider_feeds.update_discovery_feed(
                        feed_id, provider_feeds.DiscoveryFeedPatch(enabled=True),
                        authorization="Bearer owner-secret")["feed"]
                    self.assertTrue(result["enabled"])
                    self.assertEqual(result["consecutive_failures"], 0)
                    self.assertIsNone(result["auto_paused_at"])

    def test_auto_pause_configuration_is_bounded(self):
        from pydantic import ValidationError
        with self.assertRaises(ValidationError):
            provider_feeds.DiscoveryFeedInput(
                url="https://1.1.1.1/feed.m3u", provider="Bad", failure_threshold=0)

if __name__ == "__main__":
    unittest.main()

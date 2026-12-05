"""Tests for the public read-only Home Screen match catalogue."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from app import main


class ViewerMatchCatalogueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp.name, "cricfy.sqlite3")
        self.env = patch.dict(os.environ, {"CRICFY_DB_PATH": self.db_path}, clear=True)
        self.env.start()
        main.DB_PATH = Path(self.db_path)
        main.initialize_database()
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,scheduled_at,updated_at) VALUES(?,?,?,?,?,?)",
                ("upcoming-1", "Bangladesh vs India", "Cricket", "upcoming",
                 "2026-12-06T10:00:00+00:00", main.utc_now()),
            )
            db.execute(
                "INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                ("live-1", "Team A v Team B", "Football", "live", main.utc_now()),
            )
            db.execute(
                "INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                ("finished-1", "Team C vs Team D", "Cricket", "finished", main.utc_now()),
            )

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_public_catalogue_returns_all_statuses_without_stream_urls(self):
        result = main.viewer_matches()
        self.assertEqual({item["id"] for item in result["matches"]},
                         {"upcoming-1", "live-1", "finished-1"})
        self.assertEqual(result["matches"][0]["status"], "live")
        self.assertTrue(all("stream_url" not in item for item in result["matches"]))

    def test_status_filter_returns_only_requested_status(self):
        result = main.viewer_matches(status="upcoming")
        self.assertEqual([item["id"] for item in result["matches"]], ["upcoming-1"])

    def test_invalid_status_is_rejected(self):
        with self.assertRaises(HTTPException) as raised:
            main.viewer_matches(status="pending")
        self.assertEqual(raised.exception.status_code, 422)

    def test_announcement_defaults_to_disabled(self):
        result = main.public_announcement()
        self.assertEqual(result, {"text": "", "enabled": False, "link_url": ""})

    def test_owner_announcement_update_is_persisted(self):
        payload = main.AnnouncementInput(
            text="Match starts soon", enabled=True, link_url="https://example.com/info"
        )
        result = main.update_announcement(payload)
        self.assertTrue(result["ok"])
        self.assertEqual(main.public_announcement(), {
            "text": "Match starts soon", "enabled": True,
            "link_url": "https://example.com/info",
        })

    def test_announcement_rejects_non_http_link(self):
        payload = main.AnnouncementInput(
            text="Important update", enabled=True, link_url="javascript:alert(1)"
        )
        with self.assertRaises(HTTPException) as raised:
            main.update_announcement(payload)
        self.assertEqual(raised.exception.status_code, 422)

    def test_app_config_defaults_are_safe(self):
        self.assertEqual(main.public_app_config(), {
            "app_name": "CRICFY TV",
            "home_message": "",
            "maintenance_enabled": False,
            "maintenance_message": "",
        })

    def test_owner_app_config_update_is_persisted(self):
        payload = main.AppConfigInput(
            app_name="CRICFY LIVE", home_message="Welcome",
            maintenance_enabled=True, maintenance_message="Service update in progress"
        )
        result = main.update_app_config(payload)
        self.assertTrue(result["ok"])
        self.assertEqual(main.public_app_config(), {
            "app_name": "CRICFY LIVE",
            "home_message": "Welcome",
            "maintenance_enabled": True,
            "maintenance_message": "Service update in progress",
        })

    def test_app_config_requires_maintenance_message_when_enabled(self):
        payload = main.AppConfigInput(
            app_name="CRICFY TV", maintenance_enabled=True, maintenance_message=""
        )
        with self.assertRaises(HTTPException) as raised:
            main.update_app_config(payload)
        self.assertEqual(raised.exception.status_code, 422)

    def test_app_health_events_store_only_safe_aggregate_diagnostics(self):
        self.assertEqual(main.record_app_health_event(
            main.AppHealthEventInput(event_type="app_start", app_version="1.0.0+1")
        ), {"ok": True})
        main.record_app_health_event(
            main.AppHealthEventInput(
                event_type="flutter_fatal",
                error_code="uncaught_flutter_error",
                app_version="1.0.0+1",
            )
        )
        report = main.app_health_summary(hours=24)
        self.assertEqual(report["total_events"], 2)
        counts = {item["event_type"]: item["count"] for item in report["by_type"]}
        self.assertEqual(counts, {"app_start": 1, "flutter_fatal": 1})
        self.assertEqual(report["recent_errors"][0]["error_code"], "uncaught_flutter_error")
        self.assertIn("no stack trace, account, device ID", report["privacy"])

    def test_app_health_rejects_unknown_event_types_and_unsafe_error_codes(self):
        with self.assertRaises(Exception):
            main.AppHealthEventInput(event_type="custom_event")
        with self.assertRaises(Exception):
            main.AppHealthEventInput(
                event_type="flutter_fatal", error_code="email@example.com"
            )

    def test_app_health_summary_bounds_hours(self):
        with self.assertRaises(HTTPException):
            main.app_health_summary(hours=0)
        with self.assertRaises(HTTPException):
            main.app_health_summary(hours=721)

    def test_viewer_analytics_records_aggregate_events_without_identity(self):
        self.assertEqual(main.record_viewer_analytics(
            main.ViewerAnalyticsEventInput(event_name="app_open")
        ), {"ok": True})
        main.record_viewer_analytics(
            main.ViewerAnalyticsEventInput(event_name="match_open", match_id="live-1")
        )
        main.record_viewer_analytics(
            main.ViewerAnalyticsEventInput(event_name="player_open", match_id="live-1")
        )
        report = main.viewer_analytics_summary(hours=24)
        self.assertEqual(report["total_events"], 3)
        counts = {item["event_name"]: item["count"] for item in report["by_event"]}
        self.assertEqual(counts, {"app_open": 1, "match_open": 1, "player_open": 1})
        self.assertEqual(report["top_matches"][0]["match_id"], "live-1")
        self.assertIn("no account, device, IP", report["privacy"])

    def test_viewer_analytics_rejects_invalid_event_match_combinations(self):
        with self.assertRaises(HTTPException):
            main.record_viewer_analytics(
                main.ViewerAnalyticsEventInput(event_name="app_open", match_id="live-1")
            )
        with self.assertRaises(HTTPException):
            main.record_viewer_analytics(
                main.ViewerAnalyticsEventInput(event_name="match_open", match_id="missing")
            )

    def test_viewer_analytics_summary_bounds_hours(self):
        with self.assertRaises(HTTPException):
            main.viewer_analytics_summary(hours=0)
        with self.assertRaises(HTTPException):
            main.viewer_analytics_summary(hours=721)

    def test_limit_is_bounded(self):
        self.assertEqual(len(main.viewer_matches(limit=0)["matches"]), 1)
        self.assertEqual(len(main.viewer_matches(limit=999)["matches"]), 3)


if __name__ == "__main__":
    unittest.main()

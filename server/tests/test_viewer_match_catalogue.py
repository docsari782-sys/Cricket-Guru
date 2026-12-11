"""Tests for the public read-only Home Screen match catalogue."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import main, security


class ViewerMatchCatalogueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp.name, "cricket_guru.sqlite3")
        self.env = patch.dict(os.environ, {
            "CRICKET_GURU_DB_PATH": self.db_path,
            "CRICKET_GURU_ADMIN_USERNAME": "test-admin",
            "CRICKET_GURU_ADMIN_PASSWORD_HASH": "pbkdf2_sha256$310000$K96DeFf_dwkXFZIwVFm6ow$r8VPoQLW03w0yKWCFCewFDZSjjPtW9eAKNlT2GmNHKI",
            "CRICKET_GURU_ADMIN_SESSION_SECRET": "test-session-secret-that-is-long-enough-123456789",
        }, clear=True)
        self.env.start()
        self.firebase_verifier = patch.object(
            security, "verify_firebase_id_token", return_value={"uid": "test-owner"}
        )
        self.firebase_verifier.start()
        self.admin_token = security.issue_admin_session("test-admin")
        main.DB_PATH = Path(self.db_path)
        main.initialize_database()
        main._clear_match_catalogue_cache()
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
        self.firebase_verifier.stop()
        self.env.stop()
        self.temp.cleanup()

    def test_admin_upsert_persists_separate_team_names_for_viewer(self):
        main.upsert_match(main.MatchInput(
            id="upcoming-1",
            title="ICC T20 World Cup",
            team1_name="Bangladesh",
            team2_name="South Africa",
            sport="Cricket",
            status="upcoming",
            scheduled_at="2026-12-06T10:00:00+00:00",
        ))
        result = main.viewer_matches()
        match = next(item for item in result["matches"] if item["id"] == "upcoming-1")
        self.assertEqual(match["title"], "ICC T20 World Cup")
        self.assertEqual(match["team1_name"], "Bangladesh")
        self.assertEqual(match["team2_name"], "South Africa")

    def test_admin_upsert_publishes_only_real_status_transitions(self):
        with patch("app.notifications.publish_match_status_change", return_value={"published": True}) as publish:
            main.upsert_match(main.MatchInput(
                id="upcoming-1", title="Bangladesh vs India", sport="Cricket", status="live",
                scheduled_at="2026-12-06T10:00:00+00:00",
            ))
            publish.assert_called_once()
            args = publish.call_args.args
            self.assertEqual(args[:4], ("upcoming-1", "Bangladesh vs India", "upcoming", "live"))
            publish.reset_mock()
            main.upsert_match(main.MatchInput(
                id="upcoming-1", title="Bangladesh vs India", sport="Cricket", status="live",
                scheduled_at="2026-12-06T10:00:00+00:00",
            ))
            publish.assert_not_called()

    def test_admin_upsert_publishes_live_to_finished(self):
        with patch("app.notifications.publish_match_status_change", return_value={"published": True}) as publish:
            main.upsert_match(main.MatchInput(
                id="live-1", title="Team A v Team B", sport="Football", status="finished",
            ))
        publish.assert_called_once()
        self.assertEqual(publish.call_args.args[:4], ("live-1", "Team A v Team B", "live", "finished"))

    def test_admin_upsert_notifies_only_when_existing_schedule_changes(self):
        with patch("app.notifications.publish_match_schedule_change", return_value={"published": True}) as publish:
            main.upsert_match(main.MatchInput(
                id="upcoming-1", title="Bangladesh vs India", sport="Cricket", status="upcoming",
                scheduled_at="2026-12-06T11:00:00+00:00",
            ))
            publish.assert_called_once_with(
                "upcoming-1", "Bangladesh vs India",
                "2026-12-06T10:00:00+00:00", "2026-12-06T11:00:00+00:00",
            )
            publish.reset_mock()
            main.upsert_match(main.MatchInput(
                id="upcoming-1", title="Bangladesh vs India", sport="Cricket", status="upcoming",
                scheduled_at="2026-12-06T11:00:00+00:00",
            ))
            publish.assert_not_called()

    def test_worker_kickoff_reminders_only_for_upcoming_matches(self):
        with patch("app.notifications.publish_kickoff_reminder", return_value={"published": True}) as publish:
            now = main.datetime.fromisoformat("2026-12-06T09:30:00+00:00")
            result = main.dispatch_kickoff_reminders(now=now)
        self.assertEqual(result["matches_examined"], 1)
        self.assertEqual(result["reminders_published"], 2)
        self.assertEqual(publish.call_count, 2)
        self.assertEqual({call.args[3] for call in publish.call_args_list}, {30, 5})

    def test_public_catalogue_returns_all_statuses_without_stream_urls(self):
        result = main.viewer_matches()
        self.assertEqual({item["id"] for item in result["matches"]},
                         {"upcoming-1", "live-1", "finished-1"})
        self.assertEqual(result["matches"][0]["status"], "live")
        self.assertTrue(all("stream_url" not in item for item in result["matches"]))

    def test_public_match_detail_returns_safe_exact_match_metadata(self):
        with main.connect() as db:
            db.execute(
                "INSERT INTO match_details(match_id,provider_source,updated_at) VALUES(?,?,?)",
                ("upcoming-1", "internal-partner:private-event-reference", main.utc_now()),
            )
        result = main.viewer_match_detail("upcoming-1")
        self.assertEqual(result["match"]["id"], "upcoming-1")
        self.assertEqual(result["match"]["title"], "Bangladesh vs India")
        self.assertNotIn("stream_url", result["match"])
        self.assertNotIn("provider_source", result["match"])
        self.assertNotIn("private-event-reference", str(result["match"]))

    def test_public_match_detail_rejects_missing_or_invalid_id(self):
        with self.assertRaises(HTTPException) as missing:
            main.viewer_match_detail("missing-match")
        self.assertEqual(missing.exception.status_code, 404)
        with self.assertRaises(HTTPException) as invalid:
            main.viewer_match_detail(" " * 2)
        self.assertEqual(invalid.exception.status_code, 422)

    def test_owner_can_save_and_public_viewer_can_read_match_scorecard(self):
        payload = main.MatchDataInput(
            venue="Sher-e-Bangla National Cricket Stadium",
            summary="Bangladesh need 42 runs from 30 balls",
            teams=[
                main.TeamScoreInput(team_name="Bangladesh", score="150/4", overs="15.0", wickets=4),
                main.TeamScoreInput(team_name="India", score="190/8", overs="20.0", wickets=8),
            ],
            statistics=[
                main.MatchStatisticInput(label="Required run rate", value="8.40"),
            ],
        )
        saved = main.update_match_data("live-1", payload)
        self.assertTrue(saved["ok"])
        result = main.viewer_match_detail("live-1")["match"]
        self.assertEqual(result["venue"], "Sher-e-Bangla National Cricket Stadium")
        self.assertEqual(result["teams"][0]["score"], "150/4")
        self.assertEqual(result["statistics"][0]["label"], "Required run rate")
        self.assertNotIn("stream_url", result)

    def test_match_data_rejects_unknown_fields_and_more_than_two_teams(self):
        with self.assertRaises(Exception):
            main.MatchDataInput(venue="Venue", unexpected="not allowed")
        with self.assertRaises(Exception):
            main.MatchDataInput(teams=[
                {"team_name": "A"}, {"team_name": "B"}, {"team_name": "C"},
            ])

    def test_match_data_http_route_requires_owner_authentication(self):
        client = TestClient(main.app)
        payload = {
            "venue": "National Stadium",
            "teams": [{"team_name": "Bangladesh", "score": "150/4", "overs": "15.0", "wickets": 4}],
        }
        with patch.dict(os.environ, {"CRICKET_GURU_OWNER_TOKEN": "test-owner-token"}):
            denied = client.put("/v1/matches/live-1/data", json=payload)
            self.assertEqual(denied.status_code, 401)
            accepted = client.put(
                "/v1/matches/live-1/data",
                json=payload,
                headers={"Authorization": f"Bearer {self.admin_token}"},
            )
            self.assertEqual(accepted.status_code, 200)
            public = client.get("/v1/matches/live-1/details")
            self.assertEqual(public.status_code, 200)
            self.assertEqual(public.json()["match"]["teams"][0]["score"], "150/4")

    def test_match_data_update_requires_existing_match(self):
        with self.assertRaises(HTTPException) as raised:
            main.update_match_data("not-found", main.MatchDataInput(venue="Venue"))
        self.assertEqual(raised.exception.status_code, 404)

    def test_match_updates_returns_only_records_changed_after_cursor(self):
        old = "2026-12-01T00:00:00+00:00"
        new = "2026-12-05T12:00:00+00:00"
        with main.connect() as db:
            db.execute("UPDATE matches SET updated_at=? WHERE id='upcoming-1'", (old,))
            db.execute("UPDATE matches SET updated_at=? WHERE id='finished-1'", (old,))
            db.execute("UPDATE matches SET updated_at=? WHERE id='live-1'", (new,))
        result = main.viewer_match_updates(since="2026-12-05T11:00:00+00:00")
        self.assertEqual([item["id"] for item in result["matches"]], ["live-1"])
        self.assertNotIn("stream_url", result["matches"][0])
        self.assertFalse(result["has_more"])

    def test_match_updates_rejects_naive_or_invalid_cursor(self):
        for cursor in ("not-a-date", "2026-12-05T11:00:00"):
            with self.assertRaises(HTTPException) as raised:
                main.viewer_match_updates(since=cursor)
            self.assertEqual(raised.exception.status_code, 422)

    def test_match_updates_clamps_limit_and_reports_more(self):
        with main.connect() as db:
            db.execute(
                "UPDATE matches SET updated_at=?",
                ("2026-12-05T11:00:00+00:00",),
            )
        for index in range(205):
            with main.connect() as db:
                db.execute(
                    "INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                    (f"delta-{index}", f"Team {index} vs Team X", "Cricket", "upcoming",
                     "2026-12-05T13:00:00+00:00"),
                )
        result = main.viewer_match_updates(since="2026-12-05T12:00:00+00:00", limit=200)
        self.assertEqual(len(result["matches"]), 200)
        self.assertTrue(result["has_more"])
        next_page = main.viewer_match_updates(since="2026-12-05T12:00:00+00:00", limit=200, offset=200)
        self.assertEqual(len(next_page["matches"]), 5)
        self.assertFalse(next_page["has_more"])

    def test_status_filter_returns_only_requested_status(self):
        result = main.viewer_matches(status="upcoming")
        self.assertEqual([item["id"] for item in result["matches"]], ["upcoming-1"])

    def test_invalid_status_is_rejected(self):
        with self.assertRaises(HTTPException) as raised:
            main.viewer_matches(status="pending")
        self.assertEqual(raised.exception.status_code, 422)


    def test_catalogue_returns_bounded_pagination_metadata(self):
        result = main.viewer_matches(limit=2, offset=0)
        self.assertEqual(len(result["matches"]), 2)
        self.assertEqual(result["pagination"], {
            "limit": 2, "offset": 0, "total": None, "has_more": True,
        })
        next_page = main.viewer_matches(limit=2, offset=2)
        self.assertEqual(len(next_page["matches"]), 1)
        self.assertFalse(next_page["pagination"]["has_more"])
        self.assertEqual(next_page["pagination"]["offset"], 2)

    def test_catalogue_clamps_page_size_and_offset(self):
        result = main.viewer_matches(limit=999, offset=-5)
        self.assertEqual(result["pagination"]["limit"], 200)
        self.assertEqual(result["pagination"]["offset"], 0)

    def test_catalogue_stops_pagination_at_maximum_offset(self):
        result = main.viewer_matches(limit=1, offset=5000)
        self.assertEqual(result["pagination"]["offset"], 5000)
        self.assertFalse(result["pagination"]["has_more"])

    def test_catalogue_cache_is_reused_and_can_be_invalidated(self):
        first = main.viewer_matches()
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                ("live-2", "Team D v Team E", "Football", "live", main.utc_now()),
            )
        cached = main.viewer_matches()
        self.assertEqual(len(first["matches"]), 3)
        self.assertEqual(len(cached["matches"]), 3)
        main._clear_match_catalogue_cache()
        refreshed = main.viewer_matches()
        self.assertEqual(len(refreshed["matches"]), 4)



    def test_catalogue_emits_short_lived_public_cache_header(self):
        client = TestClient(main.app)
        response = client.get("/v1/matches?limit=2")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("cache-control"), "public, max-age=3")
        self.assertNotIn("stream_url", response.json()["matches"][0])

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
            "app_name": "Cricket Guru",
            "home_message": "",
            "maintenance_enabled": False,
            "maintenance_message": "",
            "copyright_text": "",
            "contact_email": "",
            "telegram_url": "",
            "update_url": "",
        })

    def test_owner_app_config_update_is_persisted(self):
        payload = main.AppConfigInput(
            app_name="Cricket Guru", home_message="Welcome",
            maintenance_enabled=True, maintenance_message="Service update in progress"
        )
        result = main.update_app_config(payload)
        self.assertTrue(result["ok"])
        self.assertEqual(main.public_app_config(), {
            "app_name": "Cricket Guru",
            "home_message": "Welcome",
            "maintenance_enabled": True,
            "maintenance_message": "Service update in progress",
            "copyright_text": "",
            "contact_email": "",
            "telegram_url": "",
            "update_url": "",
        })

    def test_app_config_requires_maintenance_message_when_enabled(self):
        payload = main.AppConfigInput(
            app_name="CRICKET_GURU TV", maintenance_enabled=True, maintenance_message=""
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

    def test_api_models_reject_unknown_fields_and_control_characters(self):
        with self.assertRaises(Exception):
            main.AnnouncementInput(text="hello", unexpected="not-allowed")
        with self.assertRaises(Exception):
            main.AnnouncementInput(text="hello" + chr(0) + "world")
        payload = main.AnnouncementInput(text="  safe message  ")
        self.assertEqual(payload.text, "safe message")

    def test_public_telemetry_rate_limit_is_bounded_and_path_scoped(self):
        main._PUBLIC_INGESTION_WINDOWS.clear()
        with patch.object(main, "PUBLIC_INGESTION_LIMIT", 2):
            self.assertEqual(main._public_ingestion_rate_limited("203.0.113.1", "/v1/analytics/events", now=100), (False, 0))
            self.assertEqual(main._public_ingestion_rate_limited("203.0.113.1", "/v1/analytics/events", now=101), (False, 0))
            limited, retry = main._public_ingestion_rate_limited("203.0.113.1", "/v1/analytics/events", now=102)
            self.assertTrue(limited)
            self.assertGreater(retry, 0)
            self.assertEqual(main._public_ingestion_rate_limited("203.0.113.1", "/v1/app-health/events", now=102), (False, 0))
        self.assertTrue(all("203.0.113.1" not in str(key) for key in main._PUBLIC_INGESTION_WINDOWS))

    def test_telemetry_retention_removes_only_records_older_than_90_days(self):
        old = (main.datetime.now(main.timezone.utc) - main.timedelta(days=100)).isoformat()
        recent = main.utc_now()
        with main.connect() as db:
            db.execute("INSERT INTO viewer_analytics(event_name,created_at) VALUES('app_open',?)", (old,))
            db.execute("INSERT INTO viewer_analytics(event_name,created_at) VALUES('app_open',?)", (recent,))
            db.execute("INSERT INTO app_health_events(event_type,created_at) VALUES('app_start',?)", (old,))
            db.execute("INSERT INTO app_health_events(event_type,created_at) VALUES('app_start',?)", (recent,))
        result = main.purge_expired_viewer_telemetry()
        self.assertEqual(result["viewer_analytics_deleted"], 1)
        self.assertEqual(result["app_health_events_deleted"], 1)
        with main.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM viewer_analytics").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM app_health_events").fetchone()[0], 1)

    def test_limit_is_bounded(self):
        self.assertEqual(len(main.viewer_matches(limit=0)["matches"]), 1)
        self.assertEqual(len(main.viewer_matches(limit=999)["matches"]), 3)


if __name__ == "__main__":
    unittest.main()

"""Integration checks for the Player -> feedback API -> viewer failover contract.

These tests exercise the real FastAPI route functions against an isolated SQLite
schema. They do not emulate a Flutter decoder or claim device playback success.
"""
import os
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timezone

from app import streams


class PlayerServerRecoveryIntegrationTests(unittest.TestCase):
    def setUp(self):
        handle, self.db_path = tempfile.mkstemp(suffix=".sqlite3")
        os.close(handle)
        self.old_db_path = streams.DB_PATH
        self.old_admin_token = streams.ADMIN_TOKEN
        self.old_env_admin_token = os.environ.get("CRICKET_GURU_ADMIN_TOKEN")
        os.environ["CRICKET_GURU_ADMIN_TOKEN"] = "integration-test-token"
        streams.DB_PATH = self.db_path
        streams.ADMIN_TOKEN = "integration-test-token"
        with streams.db_connect() as db:
            db.executescript("""
                CREATE TABLE matches (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL
                );
                CREATE TABLE stream_sources (
                    match_id TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    label TEXT NOT NULL,
                    url TEXT NOT NULL,
                    priority INTEGER NOT NULL,
                    approved INTEGER NOT NULL,
                    enabled INTEGER NOT NULL,
                    health TEXT NOT NULL,
                    checked_at TEXT,
                    quality_urls TEXT NOT NULL DEFAULT '{}',
                    consecutive_failures INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT,
                    updated_at TEXT,
                    PRIMARY KEY(match_id, source_id)
                );
            """)
            db.executemany(
                "INSERT INTO matches(id,title,status) VALUES(?,?,?)",
                [("match-A", "Match A", "live"), ("match-B", "Match B", "live")],
            )
            streams.ensure_feedback_schema(db)
            checked = datetime.now(timezone.utc).isoformat()
            sources = [
                ("match-A", "primary", "Primary", "https://primary.example/live.m3u8", 1, 1, 1, "healthy", checked, "{}", 0, None, checked),
                # The third-priority source must win when its actual Player
                # feedback is materially better than the second-priority source.
                ("match-A", "backup-good", "Backup Good", "https://good.example/live.m3u8", 3, 1, 1, "healthy", checked, "{}", 0, None, checked),
                ("match-A", "backup-weak", "Backup Weak", "https://weak.example/live.m3u8", 2, 1, 1, "healthy", checked, "{}", 0, None, checked),
                ("match-B", "other-match", "Other Match", "https://other.example/live.m3u8", 1, 1, 1, "healthy", checked, "{}", 0, None, checked),
            ]
            db.executemany("""
                INSERT INTO stream_sources
                (match_id,source_id,label,url,priority,approved,enabled,health,
                 checked_at,quality_urls,consecutive_failures,last_error,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, sources)

    def tearDown(self):
        streams.DB_PATH = self.old_db_path
        streams.ADMIN_TOKEN = self.old_admin_token
        if self.old_env_admin_token is None:
            os.environ.pop("CRICKET_GURU_ADMIN_TOKEN", None)
        else:
            os.environ["CRICKET_GURU_ADMIN_TOKEN"] = self.old_env_admin_token
        try:
            os.remove(self.db_path)
        except FileNotFoundError:
            pass

    def test_player_feedback_is_saved_only_for_exact_match_source(self):
        result = streams.playback_feedback(
            "match-A", "primary",
            streams.PlaybackFeedbackInput(event="failed", error_code="network_timeout", duration_ms=12000),
        )
        self.assertTrue(result["accepted"])
        with streams.db_connect() as db:
            rows = db.execute(
                "SELECT match_id,source_id,event,error_code,duration_ms FROM playback_feedback"
            ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(tuple(rows[0]), (
            "match-A", "primary", "failed", "network_timeout", 12000,
        ))

    def test_unknown_source_cannot_submit_feedback_for_another_match(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as raised:
            streams.playback_feedback(
                "match-A", "other-match",
                streams.PlaybackFeedbackInput(event="failed"),
            )
        self.assertEqual(raised.exception.status_code, 404)

    def test_exact_match_feedback_changes_only_that_match_failover_order(self):
        # Primary is the source that failed. The good backup receives five
        # positive events; the weak backup receives five failure events.
        # Insert distinct timestamps directly: the public feedback endpoint
        # intentionally rate-limits repeated events from one source.
        now = datetime.now(timezone.utc)
        with streams.db_connect() as db:
            good_events = ("started", "started", "started", "started", "recovered")
            weak_events = ("failed", "failed", "failed", "stalled", "stalled")
            for index, event in enumerate(good_events):
                stamp = (now - __import__("datetime").timedelta(seconds=10 + index * 6)).isoformat()
                db.execute(
                    "INSERT INTO playback_feedback(match_id,source_id,event,created_at) VALUES(?,?,?,?)",
                    ("match-A", "backup-good", event, stamp),
                )
            for index, event in enumerate(weak_events):
                stamp = (now - __import__("datetime").timedelta(seconds=10 + index * 6)).isoformat()
                db.execute(
                    "INSERT INTO playback_feedback(match_id,source_id,event,created_at) VALUES(?,?,?,?)",
                    ("match-A", "backup-weak", event, stamp),
                )

        response_a = streams.viewer_streams("match-A")
        ids_a = [item["source_id"] for item in response_a["sources"]]
        self.assertEqual(response_a["match_id"], "match-A")
        self.assertEqual(ids_a[0], "backup-good")
        self.assertIn("primary", ids_a)
        self.assertNotIn("other-match", ids_a)
        self.assertEqual(response_a["primary_source_id"], "backup-good")
        self.assertEqual(response_a["backup_source_ids"], ["backup-weak", "primary"])
        good_source = next(item for item in response_a["sources"]
                           if item["source_id"] == "backup-good")
        weak_source = next(item for item in response_a["sources"]
                           if item["source_id"] == "backup-weak")
        self.assertGreater(good_source["source_quality_score"],
                           weak_source["source_quality_score"])
        self.assertGreaterEqual(good_source["source_quality_samples"], 5)
        self.assertEqual(good_source["priority"], 3)
        self.assertEqual(weak_source["priority"], 2)
        self.assertEqual(response_a["failover_sequence"], ids_a)
        self.assertTrue(response_a["failover_candidates_ready"])
        self.assertEqual(
            response_a["failover_policy"],
            "ordered_approved_enabled_healthy_fresh_exact_match_sources",
        )

        response_b = streams.viewer_streams("match-B")
        ids_b = [item["source_id"] for item in response_b["sources"]]
        self.assertEqual(ids_b, ["other-match"])

    def test_failover_sequence_excludes_unapproved_disabled_unhealthy_and_stale_sources(self):
        old = (datetime.now(timezone.utc) - __import__("datetime").timedelta(minutes=10)).isoformat()
        with streams.db_connect() as db:
            db.execute("UPDATE stream_sources SET approved=0 WHERE match_id='match-A' AND source_id='backup-weak'")
            db.execute("UPDATE stream_sources SET enabled=0 WHERE match_id='match-A' AND source_id='backup-good'")
            db.execute("UPDATE stream_sources SET checked_at=? WHERE match_id='match-A' AND source_id='primary'", (old,))
        result = streams.viewer_streams("match-A")
        self.assertEqual(result["sources"], [])
        self.assertIsNone(result["primary_source_id"])
        self.assertEqual(result["backup_source_ids"], [])
        self.assertEqual(result["failover_sequence"], [])
        self.assertFalse(result["failover_candidates_ready"])

    def test_runtime_events_are_match_scoped_and_visible_in_timeline(self):
        result = streams.playback_runtime_event(
            "match-A", "primary",
            streams.PlaybackRuntimeEventInput(
                event="source_switch_success", detail_code="backup_promoted", duration_ms=2300,
            ),
        )
        self.assertTrue(result["accepted"])
        report = streams.playback_runtime_timeline(
            "match-A", limit=20, authorization="Bearer integration-test-token",
        )
        self.assertEqual(report["match_id"], "match-A")
        self.assertEqual(len(report["events"]), 1)
        self.assertEqual(report["events"][0]["source_id"], "primary")
        self.assertEqual(report["events"][0]["event"], "source_switch_success")
        self.assertEqual(report["events"][0]["duration_ms"], 2300)

    def test_runtime_event_unknown_source_is_rejected(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as raised:
            streams.playback_runtime_event(
                "match-A", "not-a-source",
                streams.PlaybackRuntimeEventInput(event="retry_exhausted"),
            )
        self.assertEqual(raised.exception.status_code, 404)

    def test_recovery_performance_aggregates_runtime_and_feedback(self):
        streams.playback_runtime_event(
            "match-A", "primary",
            streams.PlaybackRuntimeEventInput(event="buffering_start"),
        )
        streams.playback_runtime_event(
            "match-A", "primary",
            streams.PlaybackRuntimeEventInput(event="source_switch_start"),
        )
        streams.playback_runtime_event(
            "match-A", "primary",
            streams.PlaybackRuntimeEventInput(
                event="source_switch_success", duration_ms=1800,
            ),
        )
        streams.playback_runtime_event(
            "match-A", "backup-good",
            streams.PlaybackRuntimeEventInput(event="quality_fallback", detail_code="480p"),
        )
        streams.playback_feedback(
            "match-A", "primary",
            streams.PlaybackFeedbackInput(event="stalled"),
        )
        report = streams.stream_recovery_performance(
            hours=12, authorization="Bearer integration-test-token",
        )
        self.assertEqual(report["player"]["buffering_starts"], 1)
        self.assertEqual(report["player"]["source_switch_started"], 1)
        self.assertEqual(report["player"]["source_switch_success"], 1)
        self.assertEqual(report["player"]["source_switch_success_rate_percent"], 100.0)
        self.assertEqual(report["player"]["average_switch_duration_ms"], 1800)
        self.assertEqual(report["player"]["quality_fallbacks"], 1)
        self.assertEqual(report["playback_feedback"]["stalled"], 1)
        self.assertEqual(len(report["sources"]), 2)

    def test_match_recovery_quality_report_is_exact_match_scoped(self):
        for source_id, event, duration in [
            ("primary", "buffering_start", None),
            ("primary", "source_switch_start", None),
            ("primary", "source_switch_success", 1450),
            ("backup-good", "quality_fallback", None),
            ("other-match", "source_switch_success", 900),
        ]:
            match_id = "match-B" if source_id == "other-match" else "match-A"
            streams.playback_runtime_event(
                match_id, source_id,
                streams.PlaybackRuntimeEventInput(
                    event=event, duration_ms=duration,
                ),
            )
        streams.playback_feedback(
            "match-A", "primary",
            streams.PlaybackFeedbackInput(event="stalled"),
        )
        report = streams.match_recovery_quality_report(
            "match-A", hours=12, authorization="Bearer integration-test-token",
        )
        self.assertEqual(report["comparison_scope"], "exact_match_only")
        self.assertEqual(report["match_id"], "match-A")
        self.assertEqual(report["summary"]["buffering_starts"], 1)
        self.assertEqual(report["summary"]["source_switch_started"], 1)
        self.assertEqual(report["summary"]["source_switch_success"], 1)
        self.assertEqual(report["summary"]["average_switch_setup_ms"], 1450)
        self.assertEqual(len(report["sources"]), 3)
        primary = next(item for item in report["sources"] if item["source_id"] == "primary")
        self.assertEqual(primary["runtime_buffering"], 1)
        self.assertEqual(primary["feedback_stalled"], 1)
        self.assertEqual(report["stored_priorities_changed"], False)

    def test_reliability_alerts_are_deduplicated_and_recommend_same_match_backups(self):
        with streams.db_connect() as db:
            db.execute("""
                UPDATE stream_sources SET health='unhealthy',consecutive_failures=3,
                  last_error='HTTP 503' WHERE match_id='match-A' AND source_id='primary'
            """)
            db.execute("""
                UPDATE stream_sources SET approved=0
                WHERE match_id='match-A' AND source_id='backup-weak'
            """)
            for index in range(5):
                db.execute("""
                    INSERT INTO playback_feedback
                    (match_id,source_id,event,error_code,created_at)
                    VALUES('match-A','primary','failed','network_timeout',?)
                """, (datetime.now(timezone.utc).isoformat(),))
            for index in range(2):
                db.execute("""
                    INSERT INTO playback_runtime_events
                    (match_id,source_id,event,detail_code,created_at)
                    VALUES('match-A','primary','retry_exhausted','',?)
                """, (datetime.now(timezone.utc).isoformat(),))
        first = streams.check_stream_reliability_alerts()
        second = streams.check_stream_reliability_alerts()
        self.assertEqual(first["checked_sources"], 4)
        self.assertGreaterEqual(first["alerts_created_or_updated"], 1)
        self.assertGreaterEqual(second["alerts_created_or_updated"], 1)
        report = streams.list_reliability_alerts(
            status="open", limit=100,
            authorization="Bearer integration-test-token",
        )
        alerts = report["alerts"]
        unhealthy = next(item for item in alerts
                         if item["match_id"] == "match-A"
                         and item["source_id"] == "primary"
                         and item["alert_type"] == "probe_unhealthy")
        self.assertEqual(unhealthy["severity"], "critical")
        self.assertEqual(
            [item["source_id"] for item in unhealthy["recommendations"]],
            ["backup-good"],
        )
        dedupe_keys = [item["dedupe_key"] for item in alerts]
        self.assertEqual(len(dedupe_keys), len(set(dedupe_keys)))
        self.assertFalse(any(item["match_id"] == "match-B"
                             and item["source_id"] == "primary" for item in alerts))

    def test_reliability_alert_acknowledgement_and_auto_resolution(self):
        with streams.db_connect() as db:
            db.execute("""
                UPDATE stream_sources SET health='unhealthy',consecutive_failures=3
                WHERE match_id='match-A' AND source_id='primary'
            """)
        streams.check_stream_reliability_alerts()
        report = streams.list_reliability_alerts(
            status="open", limit=100,
            authorization="Bearer integration-test-token",
        )
        alert = next(item for item in report["alerts"]
                     if item["match_id"] == "match-A" and item["source_id"] == "primary")
        acknowledged = streams.acknowledge_reliability_alert(
            alert["alert_id"], authorization="Bearer integration-test-token",
        )
        self.assertEqual(acknowledged["status"], "acknowledged")
        with streams.db_connect() as db:
            db.execute("""
                UPDATE stream_sources SET health='healthy',consecutive_failures=0
                WHERE match_id='match-A' AND source_id='primary'
            """)
        streams.check_stream_reliability_alerts()
        resolved = streams.list_reliability_alerts(
            status="resolved", limit=100,
            authorization="Bearer integration-test-token",
        )
        self.assertTrue(any(item["alert_id"] == alert["alert_id"] for item in resolved["alerts"]))

    def test_reliability_alert_is_queued_until_telegram_is_configured(self):
        with patch.dict(os.environ, {
            "CRICKET_GURU_TELEGRAM_BOT_TOKEN": "",
            "CRICKET_GURU_TELEGRAM_CHAT_ID": "",
            "CRICKET_GURU_TELEGRAM_ENABLED": "1",
        }):
            with streams.db_connect() as db:
                db.execute("""
                    UPDATE stream_sources SET health='unhealthy',consecutive_failures=3
                    WHERE match_id='match-A' AND source_id='primary'
                """)
            result = streams.check_stream_reliability_alerts()
            self.assertEqual(result["telegram_delivery"], "not_configured_or_disabled")
            with streams.db_connect() as db:
                rows = db.execute("""
                    SELECT alert_id,attempts,sent_at
                    FROM telegram_notification_outbox
                    WHERE alert_id IN (
                      SELECT alert_id FROM stream_reliability_alerts
                      WHERE match_id='match-A' AND source_id='primary'
                        AND alert_type='probe_unhealthy'
                    )
                """).fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["attempts"], 0)
            self.assertIsNone(rows[0]["sent_at"])

    def test_reliability_alerts_do_not_escalate_small_viewer_samples(self):
        with streams.db_connect() as db:
            for index in range(4):
                db.execute("""
                    INSERT INTO playback_feedback
                    (match_id,source_id,event,error_code,created_at)
                    VALUES('match-A','primary','failed','network_timeout',?)
                """, (datetime.now(timezone.utc).isoformat(),))
        streams.check_stream_reliability_alerts()
        report = streams.list_reliability_alerts(
            status="open", limit=100,
            authorization="Bearer integration-test-token",
        )
        self.assertFalse(any(
            item["match_id"] == "match-A"
            and item["source_id"] == "primary"
            and item["alert_type"] == "viewer_failure_rate"
            for item in report["alerts"]
        ))

    def test_reliability_alert_endpoints_require_admin_authentication(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as raised:
            streams.list_reliability_alerts(status="open", authorization=None)
        self.assertEqual(raised.exception.status_code, 401)
        with self.assertRaises(HTTPException) as raised:
            streams.acknowledge_reliability_alert("missing", authorization=None)
        self.assertEqual(raised.exception.status_code, 401)

    def test_match_recovery_report_rejects_unknown_match(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as raised:
            streams.match_recovery_quality_report(
                "missing-match", hours=12,
                authorization="Bearer integration-test-token",
            )
        self.assertEqual(raised.exception.status_code, 404)

    def test_recovery_performance_rejects_invalid_window(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as raised:
            streams.stream_recovery_performance(
                hours=0, authorization="Bearer integration-test-token",
            )
        self.assertEqual(raised.exception.status_code, 422)

    def test_runtime_timeline_requires_admin_authentication(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as raised:
            streams.playback_runtime_timeline("match-A", limit=20, authorization=None)
        self.assertEqual(raised.exception.status_code, 401)

    def test_viewer_feedback_does_not_mutate_admin_source_controls(self):
        before = streams.viewer_streams("match-A")
        streams.playback_feedback(
            "match-A", "primary",
            streams.PlaybackFeedbackInput(event="failed", error_code="decoder_error"),
        )
        with streams.db_connect() as db:
            row = db.execute("""
                SELECT priority,approved,enabled,health
                FROM stream_sources WHERE match_id=? AND source_id=?
            """, ("match-A", "primary")).fetchone()
        self.assertEqual(tuple(row), (1, 1, 1, "healthy"))
        self.assertTrue(before["prediction_is_advisory"])


if __name__ == "__main__":
    unittest.main()

"""Tests for the safe live-source discovery intake and review queue."""
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app import discovery, main


class DiscoveryQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp.name, "cricfy.sqlite3")
        self.env = patch.dict(os.environ, {
            "CRICKET_GURU_DB_PATH": self.db_path,
            "CRICKET_GURU_DISCOVERY_TOKEN": "agent-secret",
            "CRICKET_GURU_OWNER_TOKEN": "owner-secret",
        }, clear=True)
        self.env.start()
        main.DB_PATH = __import__("pathlib").Path(self.db_path)
        main.initialize_database()
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                ("live-1", "Bangladesh v India", "Cricket", "live", main.utc_now()),
            )
            db.execute(
                "INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                ("old-1", "Finished match", "Cricket", "finished", main.utc_now()),
            )
            db.execute(
                "INSERT INTO matches(id,title,sport,status,scheduled_at,updated_at) VALUES(?,?,?,?,?,?)",
                ("upcoming-1", "Upcoming match", "Cricket", "upcoming", main.utc_now(), main.utc_now()),
            )
        discovery.ensure_schema()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_agent_submission_is_pending_and_not_viewer_eligible(self):
        result = discovery.submit_discovered_source(
            discovery.DiscoveredSourceInput(
                match_id="live-1", label="Candidate feed",
                url="https://1.1.1.1/live.m3u8", source_country="SG",
                quality="720p", discovery_method="licensed_provider",
                evidence={"provider": "provider-a", "api_key": "must-not-store"},
            ),
            authorization="Bearer agent-secret",
        )
        self.assertEqual(result["status"], "pending")
        self.assertFalse(result["viewer_eligible"])
        with discovery.db_connect() as db:
            row = db.execute(
                "SELECT status,evidence_json FROM discovered_stream_sources WHERE discovery_id=?",
                (result["discovery_id"],),
            ).fetchone()
        self.assertEqual(row["status"], "pending")
        self.assertNotIn("api_key", row["evidence_json"])

    def test_candidate_review_evidence_keeps_bounded_identity_and_probe_metadata(self):
        result = discovery.submit_discovered_source(
            discovery.DiscoveredSourceInput(
                match_id="live-1", label="Research result",
                url="https://1.1.1.6/research.m3u8",
                evidence={
                    "provider": "Brave Search API",
                    "result_title": "Bangladesh vs India live",
                    "result_description": "Public result snippet",
                    "match_identity": {
                        "confidence": "high", "reason": "both_team_names_found",
                        "left_team_confirmed": True, "right_team_confirmed": True,
                        "conflicting_team_pair_detected": False,
                        "matched_team_count": 2,
                        "unexpected": "must be discarded",
                    },
                    "technical_probe": {
                        "status": "healthy", "error_code": "", "checked_at": "2026-12-09T00:00:00Z",
                        "method": "bounded_manifest_and_media_probe", "response_body": "must not store",
                    },
                    "rights_status": "unknown",
                    "requires_owner_review": True,
                    "authorization_evidence": "not_provided_by_search_result",
                    "api_key": "must-not-store",
                },
            ),
            authorization="Bearer agent-secret",
        )
        listed = discovery.list_discovered_sources(
            status="pending", authorization="Bearer owner-secret"
        )
        item = next(x for x in listed["sources"] if x["discovery_id"] == result["discovery_id"])
        evidence = item["evidence"]
        self.assertEqual(item["match_title"], "Bangladesh v India")
        self.assertEqual(item["match_sport"], "Cricket")
        self.assertEqual(evidence["match_identity"]["confidence"], "high")
        self.assertTrue(evidence["match_identity"]["right_team_confirmed"])
        self.assertFalse(evidence["match_identity"]["conflicting_team_pair_detected"])
        self.assertEqual(evidence["match_identity"]["matched_team_count"], 2)
        self.assertNotIn("unexpected", evidence["match_identity"])
        self.assertEqual(evidence["technical_probe"]["status"], "healthy")
        self.assertNotIn("response_body", evidence["technical_probe"])
        self.assertEqual(evidence["rights_status"], "unknown")
        self.assertTrue(evidence["requires_owner_review"])
        self.assertNotIn("api_key", evidence)

    def test_ai_operations_status_is_database_grounded_and_owner_only(self):
        with self.assertRaises(HTTPException) as denied:
            discovery.sports_operations_status(authorization="Bearer wrong")
        self.assertEqual(denied.exception.status_code, 401)
        result = discovery.sports_operations_status(authorization="Bearer owner-secret")
        self.assertTrue(result["ok"])
        self.assertEqual(result["matches"]["live"], 1)
        self.assertEqual(result["matches"]["upcoming"], 1)
        self.assertEqual(result["source_review"]["pending"], 0)
        self.assertFalse(result["automation"]["automatic_rights_approval"])
        self.assertFalse(result["automation"]["automatic_unapproved_source_activation"])
        self.assertIn("as_of", result)

    def test_operations_snapshot_reports_pending_candidate_kinds(self):
        with main.connect() as db:
            db.executemany(
                "INSERT INTO discovered_stream_sources"
                "(discovery_id,match_id,label,url,evidence_json,status,submitted_at) "
                "VALUES(?,?,?,?,?,'pending',?)",
                [
                    ("manifest-candidate", "live-1", "Manifest", "https://1.1.1.4/live.m3u8",
                     '{"candidate_kind":"media_manifest"}', main.utc_now()),
                    ("page-candidate", "live-1", "Watch page", "https://example.com/watch",
                     '{"candidate_kind":"source_page"}', main.utc_now()),
                ],
            )
        result = discovery.sports_operations_status(authorization="Bearer owner-secret")
        self.assertEqual(result["source_review"]["pending"], 2)
        self.assertEqual(result["source_review"]["pending_by_kind"], {
            "media_manifest": 1, "source_page": 1,
        })

    def test_operations_snapshot_reports_exact_live_match_backup_readiness(self):
        from datetime import datetime, timezone
        stamp = datetime.now(timezone.utc).isoformat()
        with main.connect() as db:
            for index in range(2):
                db.execute("""
                    INSERT INTO stream_sources
                      (match_id,source_id,label,url,priority,approved,enabled,health,
                       consecutive_failures,checked_at,updated_at,source_type)
                    VALUES(?,?,?,?,?,1,1,'healthy',0,?,?,'live')
                """, ("live-1", f"ready-{index}", f"Ready {index}",
                      f"https://1.1.1.{index + 1}/live.m3u8", index + 1, stamp, stamp))
            db.execute("""
                INSERT INTO stream_sources
                  (match_id,source_id,label,url,priority,approved,enabled,health,
                   consecutive_failures,checked_at,updated_at,source_type)
                VALUES(?,?,?,?,?,0,1,'healthy',0,?,?,'live')
            """, ("live-1", "unapproved", "Unapproved",
                  "https://1.1.1.3/live.m3u8", 3, stamp, stamp))
        result = discovery.sports_operations_status(authorization="Bearer owner-secret")
        live = next(item for item in result["live_match_stream_readiness"]
                    if item["match_id"] == "live-1")
        self.assertEqual(live["ready_sources"], 2)
        self.assertEqual(live["backup_sources"], 1)
        self.assertTrue(live["failover_candidates_ready"])

    def test_bad_agent_token_is_rejected(self):
        payload = discovery.DiscoveredSourceInput(
            match_id="live-1", label="Candidate",
            url="https://1.1.1.1/live.m3u8",
        )
        with self.assertRaises(HTTPException) as raised:
            discovery.submit_discovered_source(payload, authorization="Bearer wrong")
        self.assertEqual(raised.exception.status_code, 401)

    def test_upcoming_match_candidate_is_queued_without_viewer_access(self):
        result = discovery.submit_discovered_source(
            discovery.DiscoveredSourceInput(
                match_id="upcoming-1", label="Pre-match candidate",
                url="https://1.1.1.8/upcoming.m3u8",
            ), authorization="Bearer agent-secret",
        )
        self.assertEqual(result["status"], "pending")
        self.assertFalse(result["viewer_eligible"])
        with discovery.db_connect() as db:
            row = db.execute(
                "SELECT status FROM discovered_stream_sources WHERE discovery_id=?",
                (result["discovery_id"],),
            ).fetchone()
        self.assertEqual(row["status"], "pending")

    def test_upcoming_candidate_registration_stays_unapproved(self):
        submitted = discovery.submit_discovered_source(
            discovery.DiscoveredSourceInput(
                match_id="upcoming-1", label="Pre-match candidate",
                url="https://1.1.1.7/pre-match.m3u8",
            ), authorization="Bearer agent-secret",
        )
        discovery.review_discovered_source(
            submitted["discovery_id"],
            discovery.DiscoveryReviewInput(decision="accept"),
            authorization="Bearer owner-secret",
        )
        result = discovery.register_accepted_discovery_source(
            submitted["discovery_id"], authorization="Bearer owner-secret",
        )
        self.assertFalse(result["approved"])
        self.assertFalse(result["viewer_eligible"])
        with main.connect() as db:
            row = db.execute(
                "SELECT approved,health FROM stream_sources WHERE match_id=? AND source_id=?",
                ("upcoming-1", result["source_id"]),
            ).fetchone()
        self.assertEqual(row["approved"], 0)
        self.assertEqual(row["health"], "pending")

    def test_candidate_must_belong_to_live_match(self):
        payload = discovery.DiscoveredSourceInput(
            match_id="old-1", label="Candidate",
            url="https://1.1.1.1/live.m3u8",
        )
        with self.assertRaises(HTTPException) as raised:
            discovery.submit_discovered_source(payload, authorization="Bearer agent-secret")
        self.assertEqual(raised.exception.status_code, 409)

    def test_duplicate_candidate_is_idempotent(self):
        payload = discovery.DiscoveredSourceInput(
            match_id="live-1", label="Candidate",
            url="https://1.1.1.1/live.m3u8",
        )
        first = discovery.submit_discovered_source(payload, "Bearer agent-secret")
        second = discovery.submit_discovered_source(payload, "Bearer agent-secret")
        self.assertEqual(first["discovery_id"], second["discovery_id"])
        self.assertTrue(second["duplicate"])

    def test_owner_acceptance_does_not_register_or_approve_stream(self):
        submitted = discovery.submit_discovered_source(
            discovery.DiscoveredSourceInput(
                match_id="live-1", label="Candidate",
                url="https://1.1.1.1/live.m3u8",
            ),
            authorization="Bearer agent-secret",
        )
        reviewed = discovery.review_discovered_source(
            submitted["discovery_id"],
            discovery.DiscoveryReviewInput(decision="accept", note="Reviewed"),
            authorization="Bearer owner-secret",
        )
        self.assertEqual(reviewed["status"], "accepted")
        self.assertFalse(reviewed["stream_registry_changed"])
        self.assertFalse(reviewed["viewer_eligible"])
        with main.connect() as db:
            count = db.execute(
                "SELECT COUNT(*) AS n FROM stream_sources WHERE match_id='live-1'"
            ).fetchone()["n"]
        self.assertEqual(count, 0)

    def test_review_is_one_time(self):
        submitted = discovery.submit_discovered_source(
            discovery.DiscoveredSourceInput(
                match_id="live-1", label="Candidate",
                url="https://1.1.1.1/live.m3u8",
            ),
            authorization="Bearer agent-secret",
        )
        payload = discovery.DiscoveryReviewInput(decision="reject")
        discovery.review_discovered_source(submitted["discovery_id"], payload, "Bearer owner-secret")
        with self.assertRaises(HTTPException) as raised:
            discovery.review_discovered_source(submitted["discovery_id"], payload, "Bearer owner-secret")
        self.assertEqual(raised.exception.status_code, 409)


    def test_accepted_candidate_registers_pending_unapproved_source(self):
        submitted = discovery.submit_discovered_source(
            discovery.DiscoveredSourceInput(
                match_id="live-1", label="Reviewed candidate",
                url="https://1.1.1.1/reviewed.m3u8",
            ),
            authorization="Bearer agent-secret",
        )
        discovery.review_discovered_source(
            submitted["discovery_id"],
            discovery.DiscoveryReviewInput(decision="accept"),
            authorization="Bearer owner-secret",
        )
        result = discovery.register_accepted_discovery_source(
            submitted["discovery_id"], authorization="Bearer owner-secret",
        )
        self.assertFalse(result["approved"])
        self.assertFalse(result["viewer_eligible"])
        self.assertEqual(result["health"], "pending")
        with main.connect() as db:
            row = db.execute(
                "SELECT approved,enabled,health,url FROM stream_sources WHERE match_id='live-1' AND source_id=?",
                (result["source_id"],),
            ).fetchone()
        self.assertEqual(row["approved"], 0)
        self.assertEqual(row["enabled"], 1)
        self.assertEqual(row["health"], "pending")
        self.assertEqual(row["url"], "https://1.1.1.1/reviewed.m3u8")

    def test_registration_is_idempotent(self):
        submitted = discovery.submit_discovered_source(
            discovery.DiscoveredSourceInput(
                match_id="live-1", label="Candidate",
                url="https://1.1.1.1/idempotent.m3u8",
            ), authorization="Bearer agent-secret",
        )
        discovery.review_discovered_source(
            submitted["discovery_id"],
            discovery.DiscoveryReviewInput(decision="accept"),
            authorization="Bearer owner-secret",
        )
        first = discovery.register_accepted_discovery_source(
            submitted["discovery_id"], authorization="Bearer owner-secret",
        )
        second = discovery.register_accepted_discovery_source(
            submitted["discovery_id"], authorization="Bearer owner-secret",
        )
        self.assertEqual(first["source_id"], second["source_id"])
        self.assertTrue(second["already_registered"])

    def test_pending_candidate_cannot_be_registered(self):
        submitted = discovery.submit_discovered_source(
            discovery.DiscoveredSourceInput(
                match_id="live-1", label="Candidate",
                url="https://1.1.1.1/pending.m3u8",
            ), authorization="Bearer agent-secret",
        )
        with self.assertRaises(HTTPException) as raised:
            discovery.register_accepted_discovery_source(
                submitted["discovery_id"], authorization="Bearer owner-secret",
            )
        self.assertEqual(raised.exception.status_code, 409)




    def test_source_readiness_requires_five_fresh_approved_sources(self):
        from datetime import datetime, timezone
        stamp = datetime.now(timezone.utc).isoformat()
        with main.connect() as db:
            for index in range(4):
                db.execute("""
                    INSERT INTO stream_sources
                      (match_id,source_id,label,url,priority,approved,enabled,health,
                       consecutive_failures,checked_at,updated_at)
                    VALUES(?,?,?,?,?,1,1,'healthy',0,?,?)
                """, ("live-1", f"ready-{index}", f"Ready {index}",
                      f"https://1.1.1.{index + 1}/live.m3u8", index + 1, stamp, stamp))
        result = discovery.match_source_readiness(
            "live-1", target=5, authorization="Bearer owner-secret")
        self.assertEqual(result["ready_sources"], 4)
        self.assertEqual(result["missing_sources"], 1)
        self.assertFalse(result["ready"])
        self.assertEqual(result["target_sources"], 5)

    def test_source_readiness_excludes_pending_unapproved_and_stale_sources(self):
        from datetime import datetime, timedelta, timezone
        fresh = datetime.now(timezone.utc).isoformat()
        stale = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        with main.connect() as db:
            for index in range(5):
                db.execute("""
                    INSERT INTO stream_sources
                      (match_id,source_id,label,url,priority,approved,enabled,health,
                       consecutive_failures,checked_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,0,?,?)
                """, ("live-1", f"candidate-{index}", f"Candidate {index}",
                      f"https://1.1.1.{index + 1}/live.m3u8", index + 1,
                      0 if index == 0 else 1, 1, "healthy",
                      stale if index == 1 else fresh, fresh))
        discovery.submit_discovered_source(
            discovery.DiscoveredSourceInput(
                match_id="live-1", label="Pending review",
                url="https://1.1.1.9/pending.m3u8"),
            authorization="Bearer agent-secret")
        result = discovery.match_source_readiness(
            "live-1", authorization="Bearer owner-secret")
        self.assertEqual(result["ready_sources"], 3)
        self.assertEqual(result["missing_sources"], 2)
        self.assertEqual(result["pending_review_candidates"], 1)
        self.assertFalse(result["pending_candidates_count_toward_target"])

    def test_source_readiness_rejects_invalid_target_and_unknown_match(self):
        with self.assertRaises(HTTPException) as invalid:
            discovery.match_source_readiness(
                "live-1", target=0, authorization="Bearer owner-secret")
        self.assertEqual(invalid.exception.status_code, 422)
        with self.assertRaises(HTTPException) as missing:
            discovery.match_source_readiness(
                "unknown", authorization="Bearer owner-secret")
        self.assertEqual(missing.exception.status_code, 404)

if __name__ == "__main__":
    unittest.main()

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
            "CRICFY_DB_PATH": self.db_path,
            "CRICFY_DISCOVERY_TOKEN": "agent-secret",
            "CRICFY_OWNER_TOKEN": "owner-secret",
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

    def test_bad_agent_token_is_rejected(self):
        payload = discovery.DiscoveredSourceInput(
            match_id="live-1", label="Candidate",
            url="https://1.1.1.1/live.m3u8",
        )
        with self.assertRaises(HTTPException) as raised:
            discovery.submit_discovered_source(payload, authorization="Bearer wrong")
        self.assertEqual(raised.exception.status_code, 401)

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



if __name__ == "__main__":
    unittest.main()

"""Tests for trusted-provider live score ingestion."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app import main, security
from app.live_scores import (
    _record_sync_status, compare_scorecard_consistency, normalize_live_score_payload,
    store_live_scorecard,
)
from app.provider_config import load_provider_config


class LiveScoreIngestionTests(unittest.TestCase):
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
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                ("live-1", "Bangladesh vs India", "Cricket", "live", main.utc_now()),
            )
            db.execute(
                "INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                ("upcoming-1", "Team A vs Team B", "Cricket", "upcoming", main.utc_now()),
            )

    def tearDown(self):
        self.firebase_verifier.stop()
        self.env.stop()
        self.temp.cleanup()

    def payload(self):
        return {
            "match_id": "live-1",
            "status": "live",
            "source": "Trusted Score Provider",
            "venue": "National Stadium",
            "summary": "Bangladesh batting",
            "teams": [
                {"team_name": "Bangladesh", "score": "120/3", "overs": "14.2", "wickets": 3},
                {"team_name": "India", "score": "180/7", "overs": "20.0", "wickets": 7},
            ],
            "statistics": [{"label": "Required run rate", "value": "7.2"}],
        }

    def test_scorecard_consistency_detects_regressions_and_team_changes(self):
        previous = {"teams": [
            {"team_name": "Bangladesh", "score": "120/3", "overs": "14.2", "wickets": 3},
            {"team_name": "India", "score": "180/7", "overs": "20.0", "wickets": 7},
        ]}
        regressed = {"teams": [
            {"team_name": "Bangladesh", "score": "115/2", "overs": "13.5", "wickets": 2},
            {"team_name": "India", "score": "180/7", "overs": "20.0", "wickets": 7},
        ]}
        flags = compare_scorecard_consistency(previous, regressed)
        self.assertIn("score_regressed", flags)
        self.assertIn("overs_regressed", flags)
        self.assertIn("wickets_regressed", flags)
        changed = {"teams": [{"team_name": "Pakistan", "score": "10/0"}]}
        self.assertEqual(
            compare_scorecard_consistency(previous, changed),
            ["team_identity_changed"],
        )

    def test_scorecard_consistency_accepts_forward_progress(self):
        previous = {"teams": [
            {"team_name": "Bangladesh", "score": "120/3", "overs": "14.2", "wickets": 3},
        ]}
        incoming = {"teams": [
            {"team_name": "Bangladesh", "score": "125/4", "overs": "15.1", "wickets": 4},
        ]}
        self.assertEqual(compare_scorecard_consistency(previous, incoming), [])

    def test_sync_publishes_only_when_scorecard_teams_change(self):
        import asyncio
        from app import live_scores

        payload = self.payload()
        class FakeResponse:
            status_code = 200
            content = b'{}'
            def raise_for_status(self):
                return None
            def json(self):
                return payload

        class FakeClient:
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                return False
            async def get(self, *args, **kwargs):
                return FakeResponse()

        with patch("app.live_scores.load_provider_config", return_value={
            "url": "https://scores.example/api/live", "enabled": True, "token": "",
        }), patch("app.live_scores.httpx.AsyncClient", return_value=FakeClient()), patch(
            "app.notifications.publish_score_update", return_value={"published": True}
        ) as publish:
            first = asyncio.run(live_scores.sync_live_scores())
            second = asyncio.run(live_scores.sync_live_scores())

        self.assertEqual(first["score_alerts"], 1)
        self.assertEqual(second["score_alerts"], 0)
        publish.assert_called_once_with("live-1", "Bangladesh vs India", payload["teams"])

    def test_sync_holds_regressed_provider_score_and_records_quality_alert(self):
        import asyncio
        from app import live_scores

        previous = {
            "venue": "National Stadium",
            "summary": "Earlier trusted score",
            "teams": [{"team_name": "Bangladesh", "score": "120/3", "overs": "14.2", "wickets": 3}],
            "statistics": [],
            "source": "Trusted Score Provider",
        }
        store_live_scorecard("live-1", previous, self.db_path)

        class FakeResponse:
            status_code = 200
            content = b'{}'
            def raise_for_status(self):
                return None
            def json(self):
                return {
                    "match_id": "live-1", "status": "live", "source": "Trusted Score Provider",
                    "teams": [{"team_name": "Bangladesh", "score": "110/2", "overs": "13.0", "wickets": 2}],
                    "statistics": [],
                }

        class FakeClient:
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                return False
            async def get(self, *args, **kwargs):
                return FakeResponse()

        with patch("app.live_scores.load_provider_config", return_value={
            "url": "https://scores.example/api/live", "enabled": True, "token": "",
        }), patch("app.live_scores.httpx.AsyncClient", return_value=FakeClient()):
            result = asyncio.run(live_scores.sync_live_scores())

        self.assertEqual(result["quality_warnings"], 1)
        self.assertEqual(result["health"], "degraded")
        with main.connect() as db:
            row = db.execute(
                "SELECT teams_json FROM match_details WHERE match_id='live-1'"
            ).fetchone()
            status = db.execute(
                "SELECT value FROM settings WHERE key='live_score_provider_quality_status'"
            ).fetchone()
        self.assertEqual(json.loads(row["teams_json"])[0]["score"], "120/3")
        quality = json.loads(status["value"])
        self.assertIn("score_regressed", quality["recent_mismatches"][-1]["flags"])

    def test_normalizes_exact_live_match_payload(self):
        result = normalize_live_score_payload(self.payload(), "live-1")
        self.assertEqual(result["teams"][0]["score"], "120/3")
        self.assertEqual(result["source"], "Trusted Score Provider")

    def test_rejects_wrong_match_or_non_live_provider_status(self):
        wrong = self.payload()
        wrong["match_id"] = "another-match"
        with self.assertRaises(ValueError):
            normalize_live_score_payload(wrong, "live-1")
        finished = self.payload()
        finished["status"] = "finished"
        with self.assertRaises(ValueError):
            normalize_live_score_payload(finished, "live-1")

    def test_rejects_invalid_scorecard_bounds_and_values(self):
        too_many = self.payload()
        too_many["teams"] = [{"team_name": str(i)} for i in range(3)]
        with self.assertRaises(ValueError):
            normalize_live_score_payload(too_many, "live-1")
        bad_wickets = self.payload()
        bad_wickets["teams"][0]["wickets"] = 11
        with self.assertRaises(ValueError):
            normalize_live_score_payload(bad_wickets, "live-1")

    def test_owner_provider_configuration_encrypts_token_and_never_returns_it(self):
        key = Fernet.generate_key().decode("ascii")
        client = TestClient(main.app)
        with patch.dict(os.environ, {
            "CRICKET_GURU_OWNER_TOKEN": "owner-secret",
            "CRICKET_GURU_CONFIG_ENCRYPTION_KEY": key,
        }):
            denied = client.get("/v1/admin/live-score-provider")
            self.assertEqual(denied.status_code, 401)
            saved = client.put(
                "/v1/admin/live-score-provider",
                headers={"Authorization": f"Bearer {self.admin_token}"},
                json={
                    "endpoint_url": "https://scores.example/api/live",
                    "access_token": "provider-private-token",
                    "enabled": True,
                },
            )
            self.assertEqual(saved.status_code, 200)
            self.assertTrue(saved.json()["enabled"])
            self.assertTrue(saved.json()["token_configured"])
            self.assertNotIn("access_token", saved.json())
            config = load_provider_config(self.db_path)
            self.assertEqual(config["token"], "provider-private-token")
            with main.connect() as db:
                stored = db.execute(
                    "SELECT value FROM settings WHERE key='live_score_provider_token_enc'"
                ).fetchone()[0]
            self.assertNotIn("provider-private-token", stored)

    def test_provider_configuration_rejects_non_https_and_missing_encryption_key(self):
        client = TestClient(main.app)
        with patch.dict(os.environ, {
            "CRICKET_GURU_ADMIN_USERNAME": "test-admin",
            "CRICKET_GURU_ADMIN_PASSWORD_HASH": "pbkdf2_sha256$310000$K96DeFf_dwkXFZIwVFm6ow$r8VPoQLW03w0yKWCFCewFDZSjjPtW9eAKNlT2GmNHKI",
            "CRICKET_GURU_ADMIN_SESSION_SECRET": "test-session-secret-that-is-long-enough-123456789",
        }, clear=True):
            invalid = client.put(
                "/v1/admin/live-score-provider",
                headers={"Authorization": f"Bearer {self.admin_token}"},
                json={"endpoint_url": "http://scores.example/live", "enabled": False},
            )
            self.assertEqual(invalid.status_code, 422)
            missing_key = client.put(
                "/v1/admin/live-score-provider",
                headers={"Authorization": f"Bearer {self.admin_token}"},
                json={
                    "endpoint_url": "https://scores.example/live",
                    "access_token": "secret",
                    "enabled": True,
                },
            )
            self.assertEqual(missing_key.status_code, 503)

    def test_provider_sync_status_keeps_last_success_and_bounded_failure_history(self):
        first = _record_sync_status(
            self.db_path, health="healthy", checked=2, accepted=2, updated=1,
        )
        self.assertIsNotNone(first["last_success_at"])
        second = _record_sync_status(
            self.db_path, health="degraded", checked=2, accepted=1,
            updated=0, rejected=1, failures=["provider_timeout"],
        )
        self.assertEqual(second["last_success_at"], first["last_success_at"])
        self.assertEqual(second["recent_failures"][-1]["reason"], "provider_timeout")
        for index in range(12):
            _record_sync_status(
                self.db_path, health="error", failures=[f"failure_{index}"],
            )
        with main.connect() as db:
            stored = db.execute(
                "SELECT value FROM settings WHERE key='live_score_provider_sync_status'"
            ).fetchone()["value"]
        import json
        history = json.loads(stored)["recent_failures"]
        self.assertEqual(len(history), 10)
        self.assertEqual(history[-1]["reason"], "failure_11")

    def test_owner_provider_config_endpoint_returns_sync_status_without_secret(self):
        key = Fernet.generate_key().decode("ascii")
        _record_sync_status(
            self.db_path, health="healthy", checked=1, accepted=1, updated=1,
        )
        client = TestClient(main.app)
        with patch.dict(os.environ, {
            "CRICKET_GURU_OWNER_TOKEN": "owner-secret",
            "CRICKET_GURU_CONFIG_ENCRYPTION_KEY": key,
        }):
            response = client.get(
                "/v1/admin/live-score-provider",
                headers={"Authorization": f"Bearer {self.admin_token}"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["sync_status"]["health"], "healthy")
        self.assertNotIn("access_token", response.json())

    def test_owner_provider_connection_test_validates_response_without_persisting_score(self):
        class FakeResponse:
            status_code = 200
            content = b'{"ok":true}'
            def json(self):
                return {
                    "match_id": "live-1",
                    "status": "live",
                    "source": "Trusted Provider",
                    "teams": [{"team_name": "Bangladesh", "score": "100/2", "overs": "12.0", "wickets": 2}],
                    "statistics": [],
                }

        class FakeClient:
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                return False
            async def get(self, *args, **kwargs):
                return FakeResponse()

        client = TestClient(main.app)
        with patch.dict(os.environ, {"CRICKET_GURU_OWNER_TOKEN": "owner-secret"}):
            with patch("app.main.httpx.AsyncClient", return_value=FakeClient()):
                response = client.post(
                    "/v1/admin/live-score-provider/test",
                    headers={"Authorization": f"Bearer {self.admin_token}"},
                    json={"endpoint_url": "https://scores.example/api/live", "access_token": "temporary-token"},
                )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["success"])
        self.assertEqual(response.json()["provider_source"], "Trusted Provider")
        self.assertNotIn("temporary-token", response.text)
        with main.connect() as db:
            self.assertIsNone(db.execute(
                "SELECT match_id FROM match_details WHERE match_id='live-1'"
            ).fetchone())

    def test_provider_connection_test_requires_owner_and_live_match(self):
        client = TestClient(main.app)
        with patch.dict(os.environ, {"CRICKET_GURU_OWNER_TOKEN": "owner-secret"}):
            denied = client.post(
                "/v1/admin/live-score-provider/test",
                json={"endpoint_url": "https://scores.example/api/live"},
            )
            self.assertEqual(denied.status_code, 401)
            with main.connect() as db:
                db.execute("UPDATE matches SET status='finished' WHERE id='live-1'")
            no_live = client.post(
                "/v1/admin/live-score-provider/test",
                headers={"Authorization": f"Bearer {self.admin_token}"},
                json={"endpoint_url": "https://scores.example/api/live"},
            )
        self.assertEqual(no_live.status_code, 409)

    def test_provider_connection_test_rejects_non_https_endpoint(self):
        client = TestClient(main.app)
        with patch.dict(os.environ, {"CRICKET_GURU_OWNER_TOKEN": "owner-secret"}):
            response = client.post(
                "/v1/admin/live-score-provider/test",
                headers={"Authorization": f"Bearer {self.admin_token}"},
                json={"endpoint_url": "http://scores.example/api/live"},
            )
        self.assertEqual(response.status_code, 422)

    def test_persists_only_live_match_and_skips_unchanged_scorecard(self):
        data = normalize_live_score_payload(self.payload(), "live-1")
        self.assertTrue(store_live_scorecard("live-1", data, self.db_path))
        self.assertFalse(store_live_scorecard("live-1", data, self.db_path))
        self.assertFalse(store_live_scorecard("upcoming-1", data, self.db_path))
        result = main.viewer_match_detail("live-1")["match"]
        self.assertEqual(result["teams"][0]["score"], "120/3")
        self.assertEqual(result["statistics"][0]["value"], "7.2")
        with main.connect() as db:
            provenance = db.execute(
                "SELECT provider_source FROM match_details WHERE match_id=?",
                ("live-1",),
            ).fetchone()
        self.assertEqual(provenance["provider_source"], "Trusted Score Provider")
        self.assertNotIn("provider_source", result)
        self.assertNotIn("stream_url", result)


if __name__ == "__main__":
    unittest.main()

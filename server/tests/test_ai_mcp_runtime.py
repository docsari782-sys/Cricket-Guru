"""Tests for the CRICKET_GURU AI Developer MCP Streamable HTTP runtime."""
import base64
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app import ai_developer_access as access
from app import main as app_main
from app import security


class AIDeveloperMCPRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {
            "CRICKET_GURU_DB_PATH": str(Path(self.temp.name) / "mcp.sqlite3"),
            "CRICKET_GURU_OWNER_TOKEN": "owner-test-secret",
            "CRICKET_GURU_AI_GITHUB_PUBLIC_REPOSITORY": "",
        }, clear=False)
        self.env.start()
        security.set_emergency_lock(False)
        app = FastAPI()
        app.include_router(access.router)
        self.client = TestClient(app)
        self.owner = {"Authorization": "Bearer owner-test-secret"}

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def _grant(self, scopes):
        return access.grant_developer_access(
            access.GrantRequest(duration_minutes=15, scopes=scopes),
            "Bearer owner-test-secret",
        )

    def test_status_reports_access_off_until_owner_grants_a_session(self):
        status = access.developer_access_status("Bearer owner-test-secret")
        self.assertFalse(status["enabled"])
        self.assertFalse(status["full_access"])
        self.assertEqual(status["access_mode"], "off")
        self.assertIn("emergency_lock", status)
        self.assertFalse(status["credential_disclosed"])

    def test_owner_can_grant_all_configured_project_tools_with_one_request(self):
        with patch.dict(os.environ, {"CRICKET_GURU_AI_GITHUB_PUBLIC_REPOSITORY": "docsari782-sys/cricfy_tv"}):
            grant = access.grant_developer_access(access.GrantRequest(duration_minutes=20), "Bearer owner-test-secret")
            expected = {"diagnostics_read", "change_proposals", "matches_read", "matches_write", "channels_manage", "repository_review"}
            self.assertEqual(set(grant["scopes"]), expected)
            self.assertTrue(grant["full_access"])
            self.assertEqual(grant["access_mode"], "full_project_access")
            status = access.developer_access_status("Bearer owner-test-secret")
            self.assertTrue(status["full_access"])
            self.assertEqual(status["access_mode"], "full_project_access")

    def test_oauth_readiness_is_owner_only_and_reports_not_implemented(self):
        response = self.client.get(
            "/v1/ai/developer-access/oauth-readiness",
            headers=self.owner,
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertFalse(body["oauth_implemented"])
        self.assertFalse(body["oauth_enabled"])
        self.assertFalse(body["oauth_ready"])
        self.assertFalse(body["public_base_url"]["configured"])
        self.assertTrue(any("not implemented" in item for item in body["blockers"]))

    def test_oauth_readiness_rejects_non_https_base_url(self):
        with patch.dict(os.environ, {"CRICKET_GURU_PUBLIC_BASE_URL": "http://cricket-guru.example"}):
            response = self.client.get(
                "/v1/ai/developer-access/oauth-readiness",
                headers=self.owner,
            )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["public_base_url"]["configured"])
        self.assertFalse(response.json()["public_base_url"]["valid_https"])
        self.assertFalse(response.json()["oauth_ready"])

    def test_oauth_readiness_accepts_canonical_https_base_url(self):
        cases = [
            "https://cricket-guru.example",
            "https://cricket-guru.example:8443/api",
            "https://xn--bcher-kva.example/base",
            "https://[2001:db8::1]:8443",
        ]
        for value in cases:
            with self.subTest(value=value), patch.dict(os.environ, {"CRICKET_GURU_PUBLIC_BASE_URL": value}):
                result = access._oauth_base_url_status()
                self.assertTrue(result["configured"])
                self.assertTrue(result["valid_https"])

    def test_oauth_readiness_rejects_ambiguous_or_malformed_urls(self):
        cases = [
            "https://user:pass@cricket-guru.example",
            "https://cricket-guru.example?next=/",
            "https://cricket-guru.example#fragment",
            "https://cricket-guru.example:99999",
            "https://bad host.example",
            "https://cricket-guru.example/../admin",
            "https://cricket-guru.example\\\\admin",
            "https://cricket-guru.example.",
            "https://",
        ]
        for value in cases:
            with self.subTest(value=value), patch.dict(os.environ, {"CRICKET_GURU_PUBLIC_BASE_URL": value}):
                result = access._oauth_base_url_status()
                self.assertTrue(result["configured"])
                self.assertFalse(result["valid_https"])

    def test_oauth_readiness_requires_owner_authentication(self):
        response = self.client.get("/v1/ai/developer-access/oauth-readiness")
        self.assertIn(response.status_code, (401, 403))

    def test_mcp_authentication_does_not_probe_or_deny_unrequested_scopes(self):
        with patch.dict(os.environ, {
            "CRICKET_GURU_AI_GITHUB_PUBLIC_REPOSITORY": "docsari782-sys/cricfy_tv"
        }):
            grant = self._grant(["repository_review"])
            response = self.client.post(
                "/v1/ai/developer-access/mcp",
                headers={"Authorization": "Bearer " + grant["credential"]},
                json={"jsonrpc": "2.0", "id": 8, "method": "initialize", "params": {}},
            )
            self.assertEqual(response.status_code, 200)
            with access._db() as db:
                events = [row["event"] for row in db.execute(
                    "SELECT event FROM ai_developer_access_audit ORDER BY created_at"
                ).fetchall()]
            self.assertIn("session_authenticated", events)
            self.assertNotIn("scope_denied", events)

    def test_mcp_initialize_and_scoped_tool_catalog(self):
        grant = self._grant(["diagnostics_read", "change_proposals"])
        headers = {"Authorization": "Bearer " + grant["credential"]}
        response = self.client.post(
            "/v1/ai/developer-access/mcp",
            headers=headers,
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["result"]["serverInfo"]["name"], "cricket_guru-ai-developer-runtime")

        listed = self.client.post(
            "/v1/ai/developer-access/mcp",
            headers=headers,
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        ).json()["result"]["tools"]
        self.assertEqual({item["name"] for item in listed}, {"get_app_diagnostics", "submit_change_proposal"})

    def test_match_read_tools_are_scoped_and_never_return_stream_urls(self):
        grant = self._grant(["matches_read"])
        headers = {"Authorization": "Bearer " + grant["credential"]}
        with patch("app.main.viewer_matches", return_value={
            "matches": [{"id": "m1", "title": "A vs B", "sport": "Cricket",
                        "status": "upcoming", "scheduled_at": "2026-12-09T12:00:00+00:00",
                        "finished_at": None, "updated_at": "2026-12-08T10:00:00+00:00",
                        "stream_url": "https://private.example/live"}],
            "pagination": {"limit": 10, "offset": 0, "has_more": False}
        }) as catalogue:
            response = self.client.post(
                "/v1/ai/developer-access/mcp", headers=headers,
                json={"jsonrpc": "2.0", "id": 41, "method": "tools/call",
                      "params": {"name": "inspect_match_catalogue",
                                 "arguments": {"status": "upcoming", "limit": 10, "offset": 0}}}
            )
        self.assertFalse(response.json()["result"]["isError"])
        output = response.json()["result"]["structuredContent"]
        self.assertEqual(output["matches"][0]["id"], "m1")
        self.assertNotIn("'stream_url':", str(output))
        catalogue.assert_called_once_with(limit=10, status="upcoming", offset=0)

        with patch("app.main.viewer_match_detail", return_value={"match": {"id": "m1", "title": "A vs B"}}) as detail:
            detail_response = self.client.post(
                "/v1/ai/developer-access/mcp", headers=headers,
                json={"jsonrpc": "2.0", "id": 42, "method": "tools/call",
                      "params": {"name": "inspect_match", "arguments": {"match_id": "m1"}}}
            )
        self.assertFalse(detail_response.json()["result"]["isError"])
        self.assertTrue(detail_response.json()["result"]["structuredContent"]["read_only"])
        detail.assert_called_once_with("m1")

        draft = self.client.post(
            "/v1/ai/developer-access/mcp", headers=headers,
            json={"jsonrpc": "2.0", "id": 45, "method": "tools/call",
                  "params": {"name": "prepare_match_draft", "arguments": {
                      "title": "Team C vs Team D", "sport": "Cricket", "status": "upcoming",
                      "scheduled_at": "2026-12-09T18:30:00+06:00"
                  }}}
        )
        self.assertFalse(draft.json()["result"]["isError"])
        draft_output = draft.json()["result"]["structuredContent"]
        self.assertEqual(draft_output["draft"]["scheduled_at"], "2026-12-09T12:30:00Z")
        self.assertTrue(draft_output["requires_owner_confirmation"])
        self.assertFalse(draft_output["write_executed"])
        self.assertFalse(draft_output["stored"])

        naive = self.client.post(
            "/v1/ai/developer-access/mcp", headers=headers,
            json={"jsonrpc": "2.0", "id": 46, "method": "tools/call",
                  "params": {"name": "prepare_match_draft", "arguments": {
                      "title": "Team C vs Team D", "sport": "Cricket", "status": "upcoming",
                      "scheduled_at": "2026-12-09T18:30:00"
                  }}}
        )
        self.assertTrue(naive.json()["result"]["isError"])
        self.assertIn("timezone offset", naive.json()["result"]["content"][0]["text"])

    def test_match_read_tools_require_scope_and_validate_arguments(self):
        grant = self._grant(["diagnostics_read"])
        headers = {"Authorization": "Bearer " + grant["credential"]}
        denied = self.client.post(
            "/v1/ai/developer-access/mcp", headers=headers,
            json={"jsonrpc": "2.0", "id": 43, "method": "tools/call",
                  "params": {"name": "inspect_match_catalogue", "arguments": {}}}
        )
        self.assertTrue(denied.json()["result"]["isError"])
        self.assertIn("permission scope not granted", denied.json()["result"]["content"][0]["text"])

        grant2 = self._grant(["matches_read"])
        invalid = self.client.post(
            "/v1/ai/developer-access/mcp",
            headers={"Authorization": "Bearer " + grant2["credential"]},
            json={"jsonrpc": "2.0", "id": 44, "method": "tools/call",
                  "params": {"name": "inspect_match_catalogue", "arguments": {"limit": True}}}
        )
        self.assertTrue(invalid.json()["result"]["isError"])
        self.assertIn("limit must be an integer", invalid.json()["result"]["content"][0]["text"])
    def test_owner_app_can_submit_ai_draft_to_review_queue_without_creating_match(self):
        response = self.client.post(
            "/v1/ai/developer-access/match-requests",
            headers=self.owner,
            json={
                "title": "Bangladesh vs India", "sport": "Cricket",
                "status": "upcoming", "scheduled_at": "2026-12-10T19:00:00+06:00",
            },
        )
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertFalse(result["created"])
        self.assertTrue(result["requires_owner_approval"])
        self.assertEqual(result["status"], "pending_owner_review")
        queued = self.client.get("/v1/ai/developer-access/match-requests", headers=self.owner)
        self.assertEqual(queued.status_code, 200)
        self.assertEqual(queued.json()["requests"][0]["title"], "Bangladesh vs India")
        denied = self.client.post(
            "/v1/ai/developer-access/match-requests",
            json={
                "title": "Unauthorized Match", "sport": "Cricket",
                "status": "upcoming", "scheduled_at": "2026-12-10T19:00:00+06:00",
            },
        )
        self.assertIn(denied.status_code, (401, 403))

    def test_match_creation_request_waits_for_owner_approval_and_creates_without_upsert(self):
        grant = self._grant(["matches_read"])
        headers = {"Authorization": "Bearer " + grant["credential"]}
        response = self.client.post(
            "/v1/ai/developer-access/mcp", headers=headers,
            json={"jsonrpc": "2.0", "id": 51, "method": "tools/call",
                  "params": {"name": "submit_match_creation_request", "arguments": {
                      "title": "Team E vs Team F", "sport": "Cricket", "status": "upcoming",
                      "scheduled_at": "2026-12-10T19:00:00+06:00"
                  }}}
        )
        self.assertFalse(response.json()["result"]["isError"])
        result = response.json()["result"]["structuredContent"]
        self.assertFalse(result["created"])
        self.assertTrue(result["requires_owner_approval"])
        request_id = result["request_id"]
        queued = self.client.get("/v1/ai/developer-access/match-requests", headers=self.owner)
        self.assertEqual(queued.status_code, 200)
        self.assertEqual(queued.json()["requests"][0]["request_status"], "pending_owner_review")
        with patch("app.main.create_match_record", side_effect=lambda payload: {"ok": True, "id": payload.id}) as create:
            approved = self.client.post(
                f"/v1/ai/developer-access/match-requests/{request_id}/review",
                headers=self.owner, json={"decision": "approve", "reason": "Owner confirmed exact match details"},
            )
        self.assertEqual(approved.status_code, 200)
        self.assertTrue(approved.json()["created"])
        self.assertEqual(approved.json()["status"], "executed")
        payload = create.call_args.args[0]
        self.assertEqual(payload.id, approved.json()["match_id"])
        self.assertTrue(payload.id.startswith("cg-ai-"))
        self.assertEqual(payload.title, "Team E vs Team F")
        self.assertEqual(payload.scheduled_at, "2026-12-10T13:00:00Z")
        self.assertEqual(payload.stream_url, "")
        again = self.client.post(
            f"/v1/ai/developer-access/match-requests/{request_id}/review",
            headers=self.owner, json={"decision": "approve", "reason": "Repeated approval"},
        )
        self.assertEqual(again.status_code, 409)
        create.assert_called_once()

    def test_match_creation_request_can_be_rejected_without_creating(self):
        grant = self._grant(["matches_read"])
        response = self.client.post(
            "/v1/ai/developer-access/mcp",
            headers={"Authorization": "Bearer " + grant["credential"]},
            json={"jsonrpc": "2.0", "id": 52, "method": "tools/call",
                  "params": {"name": "submit_match_creation_request", "arguments": {
                      "title": "Team G vs Team H", "sport": "Cricket", "status": "upcoming",
                      "scheduled_at": "2026-12-10T19:00:00+06:00"
                  }}}
        )
        request_id = response.json()["result"]["structuredContent"]["request_id"]
        rejected = self.client.post(
            f"/v1/ai/developer-access/match-requests/{request_id}/review",
            headers=self.owner, json={"decision": "reject", "reason": "Details are incorrect"},
        )
        self.assertEqual(rejected.status_code, 200)
        self.assertFalse(rejected.json()["created"])
        self.assertEqual(rejected.json()["status"], "rejected")

    def test_create_match_record_never_overwrites_existing_match_id(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE matches (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, sport TEXT NOT NULL,
            status TEXT NOT NULL, scheduled_at TEXT, finished_at TEXT,
            stream_url TEXT NOT NULL, updated_at TEXT NOT NULL
        )""")
        with patch("app.main.connect", return_value=db), \
             patch("app.main._clear_match_catalogue_cache"), \
             patch("app.main.record_event"):
            payload = app_main.MatchInput(
                id="cg-ai-fixed-id", title="Original Match", sport="Cricket",
                status="upcoming", scheduled_at="2026-12-10T13:00:00Z",
                finished_at=None, stream_url="",
            )
            created = app_main.create_match_record(payload)
            self.assertEqual(created["id"], "cg-ai-fixed-id")
            with self.assertRaises(HTTPException) as caught:
                app_main.create_match_record(app_main.MatchInput(
                    id="cg-ai-fixed-id", title="Changed Match", sport="Football",
                    status="live", scheduled_at=None, finished_at=None, stream_url="",
                ))
            self.assertEqual(caught.exception.status_code, 409)
            row = db.execute("SELECT title,sport,status FROM matches WHERE id='cg-ai-fixed-id'").fetchone()
            self.assertEqual(tuple(row), ("Original Match", "Cricket", "upcoming"))
        db.close()

    def test_match_creation_review_requires_owner_authentication(self):
        response = self.client.get("/v1/ai/developer-access/match-requests")
        self.assertIn(response.status_code, (401, 403))

    def test_change_proposal_is_saved_for_owner_review_not_executed(self):
        grant = self._grant(["change_proposals"])
        headers = {"Authorization": "Bearer " + grant["credential"]}
        response = self.client.post(
            "/v1/ai/developer-access/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {
                    "name": "submit_change_proposal",
                    "arguments": {
                        "title": "Improve viewer startup",
                        "description": "Review the startup sequence and propose a safer loading flow.",
                        "affected_area": "viewer_app",
                        "risk": "low",
                    },
                },
            },
        )
        result = response.json()["result"]["structuredContent"]
        self.assertEqual(result["status"], "pending_owner_review")
        self.assertFalse(result["executed"])
        proposals = self.client.get(
            "/v1/ai/developer-access/proposals", headers=self.owner
        ).json()["proposals"]
        self.assertEqual(len(proposals), 1)
        self.assertEqual(proposals[0]["proposal_id"], result["proposal_id"])

    def test_runtime_rejects_missing_or_revoked_credentials(self):
        response = self.client.post(
            "/v1/ai/developer-access/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        self.assertEqual(response.status_code, 401)
        grant = self._grant(["diagnostics_read"])
        missing_scheme = self.client.post(
            "/v1/ai/developer-access/mcp",
            headers={"Authorization": grant["credential"]},
            json={"jsonrpc": "2.0", "id": 9, "method": "ping", "params": {}},
        )
        self.assertEqual(missing_scheme.status_code, 401)
        access.revoke_developer_access(
            access.RevokeRequest(), "Bearer owner-test-secret"
        )
        denied = self.client.post(
            "/v1/ai/developer-access/mcp",
            headers={"Authorization": "Bearer " + grant["credential"]},
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        self.assertEqual(denied.status_code, 401)


    def test_owner_can_approve_proposal_without_executing_changes(self):
        grant = self._grant(["change_proposals"])
        headers = {"Authorization": "Bearer " + grant["credential"]}
        created = self.client.post(
            "/v1/ai/developer-access/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0", "id": 11, "method": "tools/call",
                "params": {
                    "name": "submit_change_proposal",
                    "arguments": {
                        "title": "Review admin navigation",
                        "description": "Review the admin navigation structure for clarity and accessibility.",
                        "affected_area": "admin_app",
                        "risk": "low",
                    },
                },
            },
        ).json()["result"]["structuredContent"]
        reviewed = self.client.post(
            f"/v1/ai/developer-access/proposals/{created['proposal_id']}/review",
            headers=self.owner,
            json={"decision": "approve_for_implementation", "reason": "Reviewed by Owner"},
        )
        self.assertEqual(reviewed.status_code, 200)
        self.assertEqual(reviewed.json()["status"], "owner_approved_for_implementation")
        self.assertFalse(reviewed.json()["executed"])
        proposals = self.client.get(
            "/v1/ai/developer-access/proposals", headers=self.owner
        ).json()["proposals"]
        self.assertEqual(proposals[0]["status"], "owner_approved_for_implementation")

    def test_proposal_review_is_owner_only_and_cannot_be_repeated(self):
        grant = self._grant(["change_proposals"])
        headers = {"Authorization": "Bearer " + grant["credential"]}
        created = self.client.post(
            "/v1/ai/developer-access/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0", "id": 12, "method": "tools/call",
                "params": {
                    "name": "submit_change_proposal",
                    "arguments": {
                        "title": "Review backend logging",
                        "description": "Review backend logging for unnecessary sensitive information.",
                        "affected_area": "backend",
                        "risk": "medium",
                    },
                },
            },
        ).json()["result"]["structuredContent"]
        url = f"/v1/ai/developer-access/proposals/{created['proposal_id']}/review"
        denied = self.client.post(
            url,
            headers={"Authorization": "Bearer " + grant["credential"]},
            json={"decision": "reject", "reason": "AI cannot approve its own proposal"},
        )
        self.assertEqual(denied.status_code, 401)
        first = self.client.post(
            url, headers=self.owner,
            json={"decision": "reject", "reason": "Not accepted by Owner"},
        )
        self.assertEqual(first.status_code, 200)
        repeated = self.client.post(
            url, headers=self.owner,
            json={"decision": "approve_for_implementation", "reason": "Trying to change decision"},
        )
        self.assertEqual(repeated.status_code, 409)


    def test_mcp_tool_catalog_and_calls_follow_live_owner_permission_changes(self):
        grant = self._grant(["diagnostics_read", "change_proposals"])
        headers = {"Authorization": "Bearer " + grant["credential"]}
        catalog_before = self.client.post(
            "/v1/ai/developer-access/mcp",
            headers=headers,
            json={"jsonrpc": "2.0", "id": 20, "method": "tools/list", "params": {}},
        ).json()["result"]["tools"]
        self.assertEqual(
            {tool["name"] for tool in catalog_before},
            {"get_app_diagnostics", "submit_change_proposal"},
        )

        access.update_developer_permissions(
            access.PermissionUpdateRequest(scopes=["diagnostics_read"]),
            "Bearer owner-test-secret",
        )
        catalog_after = self.client.post(
            "/v1/ai/developer-access/mcp",
            headers=headers,
            json={"jsonrpc": "2.0", "id": 21, "method": "tools/list", "params": {}},
        ).json()["result"]["tools"]
        self.assertEqual(
            {tool["name"] for tool in catalog_after},
            {"get_app_diagnostics"},
        )

        denied = self.client.post(
            "/v1/ai/developer-access/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0", "id": 22, "method": "tools/call",
                "params": {
                    "name": "submit_change_proposal",
                    "arguments": {
                        "title": "Should be blocked",
                        "description": "This proposal must not be accepted after Owner removes the permission.",
                        "affected_area": "backend",
                        "risk": "low",
                    },
                },
            },
        )
        self.assertEqual(denied.status_code, 200)
        self.assertTrue(denied.json()["result"]["isError"])
        self.assertIn("permission scope not granted", denied.json()["result"]["content"][0]["text"])

    def test_mcp_initialization_supports_change_proposals_only_session(self):
        grant = self._grant(["change_proposals"])
        response = self.client.post(
            "/v1/ai/developer-access/mcp",
            headers={"Authorization": "Bearer " + grant["credential"]},
            json={"jsonrpc": "2.0", "id": 23, "method": "initialize", "params": {}},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["result"]["protocolVersion"],
            "2025-03-26",
        )


    def test_repository_review_is_not_grantable_until_public_repo_is_configured(self):
        status = access.developer_access_status("Bearer owner-test-secret")
        self.assertNotIn("repository_review", status["available_scopes"])
        with self.assertRaises(HTTPException):
            access.grant_developer_access(
                access.GrantRequest(scopes=["repository_review"]),
                "Bearer owner-test-secret",
            )

    def test_repository_review_tools_are_read_only_and_scope_gated(self):
        with patch.dict(os.environ, {
            "CRICKET_GURU_AI_GITHUB_PUBLIC_REPOSITORY": "docsari782-sys/cricfy_tv"
        }):
            grant = self._grant(["repository_review"])
            headers = {"Authorization": "Bearer " + grant["credential"]}
            catalog = self.client.post(
                "/v1/ai/developer-access/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 30, "method": "tools/list", "params": {}},
            ).json()["result"]["tools"]
            self.assertEqual(
                {item["name"] for item in catalog},
                {"list_repository_files", "read_repository_file", "submit_repository_finding"},
            )
            with patch.object(
                access, "_list_public_repository_files",
                new=AsyncMock(return_value={
                    "repository": "docsari782-sys/cricfy_tv",
                    "path": "server/app",
                    "entries": [{"name": "main.py", "path": "server/app/main.py", "type": "file", "size": 100, "sha": "abc"}],
                    "truncated": False,
                }),
            ) as listing:
                response = self.client.post(
                    "/v1/ai/developer-access/mcp",
                    headers=headers,
                    json={
                        "jsonrpc": "2.0", "id": 31, "method": "tools/call",
                        "params": {"name": "list_repository_files", "arguments": {"path": "server/app"}},
                    },
                )
            self.assertFalse(response.json()["result"]["isError"])
            self.assertEqual(response.json()["result"]["structuredContent"]["repository"], "docsari782-sys/cricfy_tv")
            listing.assert_awaited_once_with("server/app")

            access.update_developer_permissions(
                access.PermissionUpdateRequest(scopes=["change_proposals"]),
                "Bearer owner-test-secret",
            )
            revoked_tool = self.client.post(
                "/v1/ai/developer-access/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0", "id": 32, "method": "tools/call",
                    "params": {
                        "name": "list_repository_files",
                        "arguments": {"path": ""},
                    },
                },
            )
            self.assertTrue(revoked_tool.json()["result"]["isError"])
            self.assertIn(
                "permission scope not granted",
                revoked_tool.json()["result"]["content"][0]["text"],
            )

    def test_repository_review_rejects_path_traversal_and_private_repository(self):
        with self.assertRaises(ValueError):
            access._validate_repository_path("../../secrets.env")
        with patch.dict(os.environ, {
            "CRICKET_GURU_AI_GITHUB_PUBLIC_REPOSITORY": "docsari782-sys/cricfy_tv"
        }), patch.object(
            access, "_github_public_request",
            new=AsyncMock(return_value={
                "full_name": "docsari782-sys/cricfy_tv",
                "private": True,
                "archived": False,
            }),
        ):
            with self.assertRaises(HTTPException) as denied:
                import asyncio
                asyncio.run(access._verify_public_repository())
            self.assertEqual(denied.exception.status_code, 403)

    def test_repository_file_reader_enforces_utf8_and_64k_limit(self):
        with patch.dict(os.environ, {
            "CRICKET_GURU_AI_GITHUB_PUBLIC_REPOSITORY": "docsari782-sys/cricfy_tv"
        }), patch.object(access, "_verify_public_repository", new=AsyncMock(return_value="docsari782-sys/cricfy_tv")):
            with patch.object(
                access, "_github_public_request",
                new=AsyncMock(return_value={
                    "type": "file", "size": 4, "encoding": "base64",
                    "content": base64.b64encode(b"test").decode(), "sha": "abc",
                }),
            ):
                import asyncio
                result = asyncio.run(access._read_public_repository_file("README.md"))
                self.assertEqual(result["content"], "test")
                self.assertTrue(result["read_only"])
            with patch.object(
                access, "_github_public_request",
                new=AsyncMock(return_value={
                    "type": "file", "size": 70000, "encoding": "base64",
                    "content": "", "sha": "large",
                }),
            ):
                with self.assertRaises(HTTPException) as oversized:
                    asyncio.run(access._read_public_repository_file("large.txt"))
                self.assertEqual(oversized.exception.status_code, 413)


    def test_repository_finding_is_submitted_for_owner_review_without_execution(self):
        with patch.dict(os.environ, {
            "CRICKET_GURU_AI_GITHUB_PUBLIC_REPOSITORY": "docsari782-sys/cricfy_tv"
        }):
            grant = self._grant(["repository_review"])
            headers = {"Authorization": "Bearer " + grant["credential"]}
            response = self.client.post(
                "/v1/ai/developer-access/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0", "id": 70, "method": "tools/call",
                    "params": {
                        "name": "submit_repository_finding",
                        "arguments": {
                            "path": "server/app/main.py",
                            "title": "Potential unsafe error disclosure",
                            "severity": "medium",
                            "category": "security",
                            "description": "An exception response may expose internal implementation details to a remote caller.",
                            "recommendation": "Return a generic error response and record detailed diagnostics only in protected server logs.",
                            "line_start": 120,
                            "line_end": 124,
                            "file_sha": "a" * 40,
                        },
                    },
                },
            )
            self.assertFalse(response.json()["result"]["isError"])
            result = response.json()["result"]["structuredContent"]
            self.assertEqual(result["status"], "pending_owner_review")
            self.assertFalse(result["executed"])

            findings = self.client.get(
                "/v1/ai/developer-access/findings", headers=self.owner
            ).json()["findings"]
            self.assertEqual(len(findings), 1)
            self.assertEqual(findings[0]["finding_id"], result["finding_id"])
            self.assertEqual(findings[0]["severity"], "medium")

            reviewed = self.client.post(
                f"/v1/ai/developer-access/findings/{result['finding_id']}/review",
                headers=self.owner,
                json={"decision": "acknowledged", "reason": "Owner reviewed the report"},
            )
            self.assertEqual(reviewed.status_code, 200)
            self.assertFalse(reviewed.json()["executed"])
            again = self.client.post(
                f"/v1/ai/developer-access/findings/{result['finding_id']}/review",
                headers=self.owner,
                json={"decision": "resolved", "reason": "Attempt second review"},
            )
            self.assertEqual(again.status_code, 409)

    def test_repository_finding_requires_repository_scope_and_validates_fields(self):
        with patch.dict(os.environ, {
            "CRICKET_GURU_AI_GITHUB_PUBLIC_REPOSITORY": "docsari782-sys/cricfy_tv"
        }):
            grant = self._grant(["diagnostics_read"])
            headers = {"Authorization": "Bearer " + grant["credential"]}
            denied = self.client.post(
                "/v1/ai/developer-access/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0", "id": 71, "method": "tools/call",
                    "params": {
                        "name": "submit_repository_finding",
                        "arguments": {},
                    },
                },
            )
            self.assertTrue(denied.json()["result"]["isError"])
            self.assertIn("permission scope not granted",
                          denied.json()["result"]["content"][0]["text"])
            with self.assertRaises(ValueError):
                access._create_repository_finding({
                    "path": "../secrets.env",
                    "title": "Unsafe path",
                    "severity": "high",
                    "category": "security",
                    "description": "This description is sufficiently long for validation.",
                    "recommendation": "Use a safe normalized path instead.",
                }, "test-session")


if __name__ == "__main__":
    unittest.main()

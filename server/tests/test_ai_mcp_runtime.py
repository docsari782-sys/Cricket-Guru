"""Tests for the CRICFY AI Developer MCP Streamable HTTP runtime."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import ai_developer_access as access
from app import security


class AIDeveloperMCPRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {
            "CRICFY_DB_PATH": str(Path(self.temp.name) / "mcp.sqlite3"),
            "CRICFY_OWNER_TOKEN": "owner-test-secret",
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

    def test_mcp_initialize_and_scoped_tool_catalog(self):
        grant = self._grant(["diagnostics_read", "change_proposals"])
        headers = {"Authorization": "Bearer " + grant["credential"]}
        response = self.client.post(
            "/v1/ai/developer-access/mcp",
            headers=headers,
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["result"]["serverInfo"]["name"], "cricfy-ai-developer-runtime")

        listed = self.client.post(
            "/v1/ai/developer-access/mcp",
            headers=headers,
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        ).json()["result"]["tools"]
        self.assertEqual({item["name"] for item in listed}, {"get_app_diagnostics", "submit_change_proposal"})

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


if __name__ == "__main__":
    unittest.main()

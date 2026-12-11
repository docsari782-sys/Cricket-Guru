"""Tests for the read-only AI capability inventory."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

from app import ai_gateway


class AICapabilityRegistryTests(unittest.TestCase):
    def test_registry_lists_real_routes_and_typed_agent_tools_separately(self):
        routes = [
            SimpleNamespace(path="/v1/channels", methods={"GET"}, endpoint=lambda: None),
            SimpleNamespace(path="/v1/channels", methods={"POST"}, endpoint=lambda: None),
            SimpleNamespace(path="/health", methods={"GET"}, endpoint=lambda: None),
        ]
        request = SimpleNamespace(app=SimpleNamespace(routes=routes))
        with patch.object(ai_gateway, "require_owner_access") as authorize:
            result = ai_gateway.ai_capability_registry(request, "Bearer owner")
        authorize.assert_called_once_with("Bearer owner")
        self.assertEqual(result["route_count"], 2)
        self.assertEqual(result["domains"], ["channels"])
        self.assertTrue(result["read_only"])
        self.assertTrue(result["agent_execution_enabled"])
        self.assertEqual(result["registry_version"], 3)
        self.assertTrue(result["typed_tool_execution_enabled"])
        self.assertFalse(result["raw_api_route_execution_enabled"])
        self.assertGreaterEqual(result["agent_tool_count"], 8)
        tool_names = {item["name"] for item in result["agent_tools"]}
        self.assertIn("inspect_stream_health", tool_names)
        self.assertIn("propose_automation_control", tool_names)
        tools_by_name = {item["name"]: item for item in result["agent_tools"]}
        self.assertEqual(tools_by_name["propose_match_creation"]["execution_mode"], "direct_owner_session")
        self.assertFalse(tools_by_name["propose_match_creation"]["owner_approval_required"])
        self.assertEqual(tools_by_name["propose_stream_source_action"]["execution_mode"], "action_dependent")
        self.assertTrue(tools_by_name["propose_stream_source_action"]["owner_approval_required"])
        self.assertIn("inspect_external_api_status", result["typed_tool_domains"]["external_integrations"])
        read_route = next(item for item in result["routes"] if item["method"] == "GET")
        write_route = next(item for item in result["routes"] if item["method"] == "POST")
        self.assertEqual(read_route["risk_class"], "read_only")
        self.assertFalse(read_route["owner_approval_required"])
        self.assertEqual(write_route["risk_class"], "write")
        self.assertTrue(write_route["owner_approval_required"])
        self.assertFalse(read_route["agent_tool_enabled"])
        self.assertFalse(write_route["agent_tool_enabled"])

    def test_registry_requires_owner_access(self):
        request = SimpleNamespace(app=SimpleNamespace(routes=[]))
        with patch.object(ai_gateway, "require_owner_access", side_effect=HTTPException(status_code=401)):
            with self.assertRaises(HTTPException) as denied:
                ai_gateway.ai_capability_registry(request, "Bearer wrong")
        self.assertEqual(denied.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()

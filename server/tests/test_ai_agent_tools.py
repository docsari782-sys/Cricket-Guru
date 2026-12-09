import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app import ai_agent_tools


class AIAgentReadToolTests(unittest.TestCase):
    def test_app_health_tool_returns_safe_read_only_diagnostics(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import sqlite3
        with TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "health.sqlite3"
            with sqlite3.connect(db_path) as db:
                db.execute("CREATE TABLE matches (id TEXT, status TEXT)")
                db.execute("INSERT INTO matches VALUES ('m1','upcoming')")
                db.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
                db.execute("INSERT INTO settings VALUES ('bot_enabled','1')")
                db.execute("INSERT INTO settings VALUES ('maintenance_mode','0')")
            with patch.dict("os.environ", {"CRICKET_GURU_DB_PATH": str(db_path)}), \
                 patch("app.main.worker_health_snapshot", return_value={"health": "healthy"}), \
                 patch("app.main.WORKER_STATE", {"running": True, "cycle_count": 4,
                     "heartbeat_at": "2026-12-09T00:00:00Z", "last_cycle_at": None,
                     "current_phase": "idle", "last_error": None}), \
                 patch("app.main.utc_now", return_value="2026-12-09T00:00:00Z"):
                result = ai_agent_tools.execute_read_tool("inspect_app_health", {})
        self.assertEqual(result["database"]["integrity"], "ok")
        self.assertEqual(result["database"]["match_counts"]["upcoming"], 1)
        self.assertTrue(result["automation"]["bot_enabled"])
        self.assertFalse(result["secrets_included"])
        self.assertEqual(result["overall"], "healthy")

    def test_app_health_tool_rejects_arguments(self):
        with self.assertRaises(ValueError):
            ai_agent_tools.execute_read_tool("inspect_app_health", {"include_secrets": True})

    def test_catalogue_tool_is_bounded_and_redacts_stream_urls(self):
        with patch("app.main.viewer_matches", return_value={
            "matches": [{
                "id": "m1", "title": "A vs B", "sport": "Cricket",
                "status": "live", "scheduled_at": None, "finished_at": None,
                "updated_at": "2026-12-09T00:00:00Z",
                "stream_url": "https://secret.example/live.m3u8",
            }],
            "pagination": {"limit": 1, "offset": 0, "has_more": False},
        }):
            result = ai_agent_tools.execute_read_tool(
                "inspect_match_catalogue", {"status": "live", "limit": 1, "offset": 0}
            )
        self.assertEqual(result["matches"][0]["id"], "m1")
        self.assertNotIn("stream_url", result["matches"][0])
        self.assertFalse(result["stream_urls_included"])

    def test_catalogue_tool_rejects_unknown_or_unbounded_arguments(self):
        with self.assertRaises(ValueError):
            ai_agent_tools.execute_read_tool("inspect_match_catalogue", {"limit": 1000})
        with self.assertRaises(ValueError):
            ai_agent_tools.execute_read_tool("inspect_match_catalogue", {"sql": "DROP TABLE matches"})

    def test_unknown_tool_is_never_executed(self):
        with self.assertRaises(HTTPException):
            ai_agent_tools.execute_read_tool("run_shell_command", {"command": "id"})

    def test_write_tools_only_create_owner_approval_proposals(self):
        proposal = {
            "action_id": "cga-test", "status": "pending_owner_approval",
            "requires_owner_confirmation": True, "executed": False,
        }
        with patch("app.ai_action_approvals.create_action_request", return_value=proposal) as create:
            result = ai_agent_tools.execute_agent_tool("propose_match_status_change", {
                "match_id": "match-123", "target_status": "live"
            })
        create.assert_called_once_with("set_match_status", {
            "match_id": "match-123", "target_status": "live"
        })
        self.assertFalse(result["write_executed"])
        self.assertTrue(result["requires_owner_confirmation"])
        self.assertEqual(result["proposal"]["action_id"], "cga-test")

    def test_stream_source_proposal_uses_owner_approval_endpoint(self):
        proposal = {"action_id": "stream-test", "status": "pending", "confirmation": "one-time-code"}
        with patch("app.approvals.propose_action", return_value=proposal) as propose:
            result = ai_agent_tools.execute_agent_tool(
                "propose_stream_source_action",
                {"action": "stream_source_disable", "match_id": "match-1",
                 "source_id": "source-1", "reason": "Disable the failed source"},
                "Bearer owner-session",
            )
        body = propose.call_args.args[0]
        self.assertEqual(body.action, "stream_source_disable")
        self.assertEqual(body.match_id, "match-1")
        self.assertEqual(body.source_id, "source-1")
        self.assertEqual(propose.call_args.args[1], "Bearer owner-session")
        self.assertFalse(result["write_executed"])
        self.assertTrue(result["requires_owner_confirmation"])

    def test_schedule_proposal_requires_timezone_and_owner_confirmation(self):
        proposal = {"action_id": "schedule-test", "status": "pending"}
        with patch("app.approvals.propose_action", return_value=proposal) as propose:
            result = ai_agent_tools.execute_agent_tool(
                "propose_match_schedule_change",
                {"match_id": "match-2", "scheduled_at": "2026-12-10T19:00:00+06:00",
                 "reason": "Owner asked to correct kickoff time"},
                "Bearer owner-session",
            )
        self.assertEqual(propose.call_args.args[0].action, "match_schedule_set")
        self.assertEqual(propose.call_args.args[0].target_value, "2026-12-10T19:00:00+06:00")
        self.assertTrue(result["requires_owner_confirmation"])

    def test_automation_and_discovery_tools_only_create_approval_requests(self):
        proposal = {"action_id": "approval-test", "status": "pending"}
        with patch("app.approvals.propose_action", return_value=proposal) as propose:
            bot = ai_agent_tools.execute_agent_tool(
                "propose_automation_control",
                {"action": "bot_stop", "reason": "Owner requested automation pause"},
                "Bearer owner-session",
            )
            discovery = ai_agent_tools.execute_agent_tool(
                "propose_discovery_action",
                {"action": "discovery_accept", "discovery_id": "a" * 32,
                 "reason": "Candidate reviewed by Owner"},
                "Bearer owner-session",
            )
        self.assertEqual(propose.call_count, 2)
        self.assertEqual(propose.call_args_list[0].args[0].action, "discovery_accept")
        self.assertEqual(bot["proposal"]["action_id"], "approval-test")
        self.assertFalse(bot["write_executed"])
        self.assertFalse(discovery["write_executed"])

    def test_stream_health_tool_returns_counts_without_urls(self):
        class FakeDB:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def execute(self, query):
                class Rows:
                    def fetchall(self):
                        return [{"health": "healthy", "total": 3}, {"health": "failed", "total": 1}]
                    def fetchone(self): return {"latest_checked_at": "2026-12-09T00:00:00Z"}
                return Rows()
        with patch("app.streams.db_connect", return_value=FakeDB()):
            result = ai_agent_tools.execute_read_tool("inspect_stream_health", {})
        self.assertEqual(result["live_enabled_sources"], 4)
        self.assertEqual(result["health_counts"]["healthy"], 3)
        self.assertFalse(result["stream_urls_included"])

    def test_unknown_agent_tool_is_rejected(self):
        with self.assertRaises(HTTPException):
            ai_agent_tools.execute_agent_tool("run_shell_command", {"command": "whoami"})

    def test_monitoring_tool_rejects_boolean_limit(self):
        with self.assertRaises(ValueError):
            ai_agent_tools.execute_read_tool("inspect_match_monitoring", {"limit": True})


if __name__ == "__main__":
    unittest.main()

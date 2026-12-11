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


    def test_fixture_discovery_tool_is_read_only_and_bounded(self):
        preview = {
            "ok": True, "read_only": True, "database_writes": 0,
            "cross_source": {"secondary_candidates": 2, "corroborated_candidates": 1,
                             "unmatched_candidates": 1},
        }
        with patch("app.fixture_provider.preview_fixture_sources", return_value=preview) as run:
            result = ai_agent_tools.execute_read_tool(
                "inspect_fixture_discovery_sources", {"limit": 5}
            )
        run.assert_called_once_with(limit=5)
        self.assertEqual(result["cross_source"]["corroborated_candidates"], 1)
        self.assertTrue(result["read_only"])
        self.assertEqual(result["database_writes"], 0)
        with self.assertRaises(ValueError):
            ai_agent_tools.execute_read_tool("inspect_fixture_discovery_sources", {"limit": 500})

    def test_ai_provider_status_is_available_as_secret_free_owner_tool(self):
        status = {"ok": True, "providers": [{"name": "groq", "configured": True}],
                  "secrets_exposed": False}
        with patch("app.ai_gateway.ai_provider_status", return_value=status) as inspect:
            result = ai_agent_tools.execute_agent_tool(
                "inspect_ai_provider_status", {}, "Bearer owner-session"
            )
        inspect.assert_called_once_with("Bearer owner-session")
        self.assertTrue(result["ok"])
        self.assertFalse(result["secrets_exposed"])
        self.assertEqual(result["tool"], "inspect_ai_provider_status")

    def test_external_api_status_reports_configuration_without_secrets(self):
        import os
        with patch.dict(os.environ, {
            "CRICKET_GURU_API_FOOTBALL_KEY": "football-secret",
            "CRICKET_GURU_CRICKET_DATABASE_API_KEY": "cricket-database-secret",
            "CRICKET_GURU_SPORTSTATS_API_KEY": "sportstats-secret",
            "CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_JSON": '{"private_key":"firebase-secret"}',
            "CRICKET_GURU_FIREBASE_PROJECT_ID": "cricket-guru",
        }), patch("app.ai_gateway.ai_provider_status", return_value={
            "ok": True, "providers": [{"name": "groq", "configured": True}],
            "secrets_exposed": False,
        }), patch("app.web_search_discovery.web_search_discovery_status", return_value={
            "configured": True, "provider": "Brave Search API", "last_status": "success",
        }), patch("app.provider_config.load_provider_config", return_value={
            "url": "https://scores.example.com/api", "enabled": True,
            "token": "live-score-secret", "token_configured": True,
        }), patch("app.telegram.telegram_status", return_value={
            "configured": True, "enabled": True, "token_present": True,
            "chat_id_present": True, "commands_enabled": True,
        }):
            result = ai_agent_tools.execute_agent_tool(
                "inspect_external_api_status", {}, "Bearer owner-session"
            )
        self.assertTrue(result["read_only"])
        self.assertTrue(result["api_football"]["configured"])
        self.assertTrue(result["brave_search"]["configured"])
        self.assertTrue(result["live_cricket_score_provider"]["enabled"])
        self.assertEqual(result["live_cricket_score_provider"]["endpoint_host"], "scores.example.com")
        self.assertTrue(result["telegram"]["commands_enabled"])
        self.assertTrue(result["firebase"]["service_account_configured"])
        self.assertTrue(result["additional_sports_api_credentials"]["cricket_database"]["key_present"])
        self.assertFalse(result["additional_sports_api_credentials"]["cricket_database"]["active_ai_adapter"])
        self.assertTrue(result["additional_sports_api_credentials"]["sportstats"]["key_present"])
        self.assertFalse(result["additional_sports_api_credentials"]["sportstats"]["active_ai_adapter"])
        self.assertFalse(result["secrets_exposed"])
        for secret in ("football-secret", "cricket-database-secret", "sportstats-secret",
                       "firebase-secret", "live-score-secret"):
            self.assertNotIn(secret, str(result))

    def test_unknown_tool_is_never_executed(self):
        with self.assertRaises(HTTPException):
            ai_agent_tools.execute_read_tool("run_shell_command", {"command": "id"})

    def test_match_status_tool_executes_and_verifies_in_owner_session(self):
        action = {"action_id": "cga-test", "confirmation_phrase": "CONFIRM cga-test"}
        verified = {"executed": True, "status": "executed", "result": {"updated": True, "verified": True}}
        with patch("app.ai_action_approvals.create_action_request", return_value=action) as create, \
             patch("app.ai_action_approvals.review_action_request", return_value=verified) as review:
            result = ai_agent_tools.execute_agent_tool(
                "propose_match_status_change",
                {"match_id": "match-123", "target_status": "live"},
                "Bearer owner-session",
            )
        create.assert_called_once_with("set_match_status", {
            "match_id": "match-123", "target_status": "live"
        })
        self.assertEqual(review.call_args.args[0], "cga-test")
        self.assertEqual(review.call_args.args[1].confirmation, "CONFIRM cga-test")
        self.assertEqual(review.call_args.args[2], "Bearer owner-session")
        self.assertTrue(result["write_executed"])
        self.assertFalse(result["requires_owner_confirmation"])

    def test_stream_source_disable_executes_but_source_publication_stays_gated(self):
        proposal = {"action_id": "stream-test", "status": "pending", "confirmation": "one-time-code"}
        with patch("app.approvals.propose_action", return_value=proposal) as propose, \
             patch("app.approvals.approve_action", return_value={"status": "executed"}) as approve:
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
        self.assertEqual(approve.call_args.args[0], "stream-test")
        self.assertTrue(result["write_executed"])
        self.assertFalse(result["requires_owner_confirmation"])

    def test_schedule_change_executes_after_owner_command_and_verifies(self):
        proposal = {"action_id": "schedule-test", "status": "pending", "confirmation": "schedule-confirm"}
        with patch("app.approvals.propose_action", return_value=proposal) as propose, \
             patch("app.approvals.approve_action", return_value={"status": "executed"}) as approve:
            result = ai_agent_tools.execute_agent_tool(
                "propose_match_schedule_change",
                {"match_id": "match-2", "scheduled_at": "2026-12-10T19:00:00+06:00",
                 "reason": "Owner asked to correct kickoff time"},
                "Bearer owner-session",
            )
        self.assertEqual(propose.call_args.args[0].action, "match_schedule_set")
        self.assertEqual(propose.call_args.args[0].target_value, "2026-12-10T19:00:00+06:00")
        self.assertEqual(approve.call_args.args[0], "schedule-test")
        self.assertTrue(result["write_executed"])
        self.assertFalse(result["requires_owner_confirmation"])

    def test_reversible_automation_and_discovery_actions_execute_in_owner_session(self):
        proposal = {"action_id": "approval-test", "status": "pending", "confirmation": "owner-confirm"}
        with patch("app.approvals.propose_action", return_value=proposal) as propose, \
             patch("app.approvals.approve_action", return_value={"status": "executed"}) as approve:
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
        self.assertEqual(propose.call_args_list[1].args[0].action, "discovery_accept")
        self.assertEqual(approve.call_count, 2)
        self.assertTrue(bot["write_executed"])
        self.assertTrue(discovery["write_executed"])
        self.assertFalse(bot["requires_owner_confirmation"])
        self.assertFalse(discovery["requires_owner_confirmation"])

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

    def test_channel_catalogue_is_safe_and_bounded(self):
        class FakeDB:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def execute(self, query, params):
                class Rows:
                    def fetchall(self):
                        return [{"channel_id": "ch-1", "name": "Sports HD", "country": "BD",
                                 "category": "Sports", "enabled": 1,
                                 "stream_url": "https://secret.invalid/live"}]
                return Rows()
        with patch("app.channels.ensure_schema"), patch("app.channels.db_connect", return_value=FakeDB()):
            result = ai_agent_tools.execute_read_tool("inspect_channel_catalogue", {"search": "Sports"})
        self.assertEqual(result["channels"][0]["channel_id"], "ch-1")
        self.assertNotIn("stream_url", result["channels"][0])
        self.assertFalse(result["stream_urls_included"])

    def test_match_stream_sources_returns_ids_but_not_stream_urls(self):
        class FakeDB:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def execute(self, query, params):
                class Rows:
                    def fetchall(self):
                        return [{"source_id": "src-1", "label": "Main feed", "priority": 1,
                                 "approved": 1, "enabled": 1, "health": "healthy",
                                 "checked_at": "2026-12-09T00:00:00Z", "consecutive_failures": 0,
                                 "last_error": "", "url": "https://secret.invalid/live"}]
                return Rows()
        with patch("app.streams.db_connect", return_value=FakeDB()):
            result = ai_agent_tools.execute_read_tool(
                "inspect_match_stream_sources", {"match_id": "match-1"}
            )
        self.assertEqual(result["sources"][0]["source_id"], "src-1")
        self.assertNotIn("url", result["sources"][0])
        self.assertFalse(result["stream_urls_included"])

    def test_discovery_candidates_returns_safe_ids_and_status_only(self):
        class FakeDB:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def execute(self, query, params):
                class Rows:
                    def fetchall(self):
                        return [{"discovery_id": "a" * 32, "match_id": "match-1",
                                 "label": "Sports feed", "source_country": "BD", "quality": "HD",
                                 "discovery_method": "feed", "status": "pending",
                                 "submitted_at": "2026-12-09T00:00:00Z", "reviewed_at": None,
                                 "review_note": "", "registered_source_id": None}]
                return Rows()
        with patch("app.discovery.ensure_schema"), patch("app.discovery.db_connect", return_value=FakeDB()):
            result = ai_agent_tools.execute_read_tool("inspect_discovery_candidates", {"status": "pending"})
        self.assertEqual(result["candidates"][0]["discovery_id"], "a" * 32)
        self.assertNotIn("url", result["candidates"][0])
        self.assertFalse(result["raw_urls_included"])

    def test_unknown_agent_tool_is_rejected(self):
        with self.assertRaises(HTTPException):
            ai_agent_tools.execute_agent_tool("run_shell_command", {"command": "whoami"})

    def test_monitoring_tool_rejects_boolean_limit(self):
        with self.assertRaises(ValueError):
            ai_agent_tools.execute_read_tool("inspect_match_monitoring", {"limit": True})


if __name__ == "__main__":
    unittest.main()

    def test_all_eight_operational_tools_are_registered(self):
        names = {item["function"]["name"] for item in ai_agent_tools.TOOL_DEFINITIONS}
        self.assertEqual(len(names), 14)
        self.assertTrue({
            "inspect_channel_catalogue",
            "inspect_match_stream_sources",
            "inspect_discovery_candidates",
            "inspect_stream_health",
            "propose_stream_source_action",
            "propose_match_schedule_change",
            "propose_automation_control",
            "propose_discovery_action",
        }.issubset(names))

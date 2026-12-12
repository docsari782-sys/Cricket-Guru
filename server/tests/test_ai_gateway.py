"""Tests for the read-only OpenAI gateway."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from fastapi import HTTPException

from app import ai_gateway, security


class AIGatewayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {
            "CRICKET_GURU_DB_PATH": str(Path(self.temp.name) / "ai.sqlite3"),
            "CRICKET_GURU_OWNER_TOKEN": "owner-ai-secret",
            "OPENAI_API_KEY": "provider-secret",
            "CRICKET_GURU_AI_PAID_API_ENABLED": "true",
            "CRICKET_GURU_OPENAI_MODEL": "test-model",
            "CRICKET_GURU_AI_REQUESTS_PER_MINUTE": "10",
        }, clear=False)
        self.env.start()
        security.set_emergency_lock(False)

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_status_reports_operational_agent_without_exposing_provider_key(self):
        result = ai_gateway.ai_status("Bearer owner-ai-secret")
        self.assertTrue(result["configured"])
        self.assertEqual(result["mode"], "owner_authenticated_operational_agent")
        self.assertTrue(result["tools_enabled"])
        self.assertTrue(result["privileged_actions_enabled"])
        self.assertTrue(result["action_proposals_enabled"])
        self.assertTrue(result["owner_confirmation_required"])
        self.assertTrue(result["execution_policy"]["approval_gated_actions"])
        self.assertFalse(result["execution_policy"]["secrets_exposed"])
        self.assertNotIn("provider-secret", str(result))

    def test_capability_registry_distinguishes_direct_owner_actions_from_gated_actions(self):
        from types import SimpleNamespace
        request = SimpleNamespace(app=SimpleNamespace(routes=[]))
        with patch("app.ai_gateway.require_owner_access"):
            result = ai_gateway.ai_capability_registry(request, "Bearer owner-ai-secret")
        tools = {item["name"]: item for item in result["agent_tools"]}
        self.assertTrue(result["typed_tool_execution_enabled"])
        self.assertFalse(result["raw_api_route_execution_enabled"])
        self.assertEqual(tools["propose_match_creation"]["execution_mode"], "direct_owner_session")
        self.assertFalse(tools["propose_match_creation"]["owner_approval_required"])
        self.assertEqual(tools["propose_stream_source_action"]["execution_mode"], "action_dependent")
        self.assertTrue(tools["propose_stream_source_action"]["owner_approval_required"])
        self.assertIn("inspect_external_api_status", result["typed_tool_domains"]["external_integrations"])

    def test_provider_status_separates_chat_search_and_function_calling_capabilities(self):
        with patch.dict(os.environ, {
            "CRICKET_GURU_AI_PAID_API_ENABLED": "false",
            "CRICKET_GURU_AI_FREE_API_ENABLED": "true",
            "GEMINI_API_KEY": "gemini-secret",
            "CRICKET_GURU_AI_GROQ_API_ENABLED": "true",
            "GROQ_API_KEY": "groq-secret",
            "CRICKET_GURU_AI_DEEPSEEK_ENABLED": "true",
            "DEEPSEEK_API_KEY": "deepseek-secret",
            "CRICKET_GURU_AI_PROVIDER_ORDER": "gemini,groq,deepseek",
        }):
            result = ai_gateway.ai_provider_status("Bearer owner-ai-secret")
        by_name = {item["name"]: item for item in result["providers"]}
        self.assertEqual(result["web_search_providers"], ["gemini", "groq"])
        self.assertEqual(result["function_calling_providers"], ["groq", "deepseek"])
        self.assertFalse(by_name["gemini"]["function_calling_api_compatible"])
        self.assertTrue(by_name["groq"]["function_calling_api_compatible"])
        self.assertTrue(by_name["deepseek"]["agent_tool_calling"])
        self.assertFalse(result["secrets_exposed"])
        self.assertNotIn("gemini-secret", str(result))
        self.assertNotIn("groq-secret", str(result))
        self.assertNotIn("deepseek-secret", str(result))

    def test_gemini_free_provider_requires_explicit_opt_in_and_server_key(self):
        with patch.dict(os.environ, {
            "CRICKET_GURU_AI_PAID_API_ENABLED": "false",
            "CRICKET_GURU_AI_FREE_API_ENABLED": "false",
            "GEMINI_API_KEY": "gemini-secret",
        }):
            self.assertIsNone(ai_gateway._provider())
        with patch.dict(os.environ, {
            "CRICKET_GURU_AI_PAID_API_ENABLED": "false",
            "CRICKET_GURU_AI_FREE_API_ENABLED": "true",
        }):
            self.assertIsNone(ai_gateway._provider())
        with patch.dict(os.environ, {
            "CRICKET_GURU_AI_PAID_API_ENABLED": "false",
            "CRICKET_GURU_AI_FREE_API_ENABLED": "true",
            "GEMINI_API_KEY": "gemini-secret",
            "CRICKET_GURU_GEMINI_MODEL": "gemini-test-free",
        }):
            self.assertEqual(ai_gateway._provider(), "gemini")
            self.assertEqual(ai_gateway._model(), "gemini-test-free")
            status = ai_gateway.ai_status("Bearer owner-ai-secret")
            self.assertTrue(status["configured"])
            self.assertEqual(status["provider"], "gemini")
            self.assertEqual(status["billing_mode"], "free_api_opt_in")
            self.assertFalse(status["paid_api_enabled"])
            self.assertIn("improve Google products", status["provider_data_notice"])
            self.assertNotIn("gemini-secret", str(status))

    def test_gemini_adapter_uses_chat_completions_and_does_not_send_responses_fields(self):
        with patch.dict(os.environ, {
            "CRICKET_GURU_AI_PAID_API_ENABLED": "false",
            "CRICKET_GURU_AI_FREE_API_ENABLED": "true",
            "GEMINI_API_KEY": "gemini-secret",
            "CRICKET_GURU_GEMINI_MODEL": "gemini-test-free",
        }):
            url, headers, body = ai_gateway._provider_request({
                "instructions": "System rules",
                "input": {"match_id": "safe-match"},
                "max_output_tokens": 120,
                "store": False,
            }, "request-123")
        self.assertEqual(url, "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer gemini-secret")
        self.assertEqual(body["model"], "gemini-test-free")
        self.assertEqual(body["messages"][0], {"role": "system", "content": "System rules"})
        self.assertIn('"match_id":"safe-match"', body["messages"][1]["content"])
        self.assertEqual(body["max_tokens"], 120)
        self.assertNotIn("store", body)
        self.assertNotIn("tools", body)

    def test_extracts_gemini_chat_completion_text(self):
        result = ai_gateway._extract_text({
            "choices": [{"message": {"role": "assistant", "content": "বাংলায় উত্তর"}}]
        })
        self.assertEqual(result, "বাংলায় উত্তর")

    def test_paid_api_is_off_without_explicit_owner_opt_in(self):
        with patch.dict(os.environ, {"CRICKET_GURU_AI_PAID_API_ENABLED": "false"}):
            self.assertFalse(ai_gateway._enabled())
            result = ai_gateway.ai_status("Bearer owner-ai-secret")
            self.assertFalse(result["configured"])
            self.assertEqual(result["billing_mode"], "zero_cost_manual")
            self.assertFalse(result["api_calls_enabled"])

        with patch.dict(os.environ, {"CRICKET_GURU_AI_PAID_API_ENABLED": "true"}):
            self.assertTrue(ai_gateway._enabled())

    def test_gateway_requires_owner_and_respects_emergency_lock(self):
        with self.assertRaises(HTTPException) as denied:
            ai_gateway.ai_status("Bearer wrong")
        self.assertEqual(denied.exception.status_code, 401)
        security.set_emergency_lock(True)
        with self.assertRaises(HTTPException) as locked:
            ai_gateway.ai_status("Bearer owner-ai-secret")
        self.assertEqual(locked.exception.status_code, 423)

    def test_extracts_only_output_text(self):
        result = ai_gateway._extract_text({
            "output": [
                {"type": "reasoning", "summary": [{"text": "hidden"}]},
                {"type": "message", "content": [
                    {"type": "output_text", "text": "Safe answer"}
                ]},
            ]
        })
        self.assertEqual(result, "Safe answer")

    def test_rate_limit_is_enforced(self):
        os.environ["CRICKET_GURU_AI_REQUESTS_PER_MINUTE"] = "1"
        ai_gateway._reserve_request("one")
        with self.assertRaises(HTTPException) as limited:
            ai_gateway._reserve_request("two")
        self.assertEqual(limited.exception.status_code, 429)

    def test_fixture_discovery_falls_back_to_official_web_search_read_only(self):
        import asyncio
        empty_adapter = {
            "ok": False, "read_only": True, "database_writes": 0,
            "fixtures": [], "sources": {
                "cricketworld": {"errors": ["http_status_403"]},
                "todaymatchprediction": {"errors": ["http_status_403"]},
            },
        }
        research = (
            "ICC official fixtures: Bangladesh vs South Africa, 1st T20I. "
            "CSA official schedule: 10 December, 18:00 local, Kimberley Oval."
        )
        sources = [
            {"title": "ICC Fixtures & Results", "url": "https://www.icc-cricket.com/fixtures-results"},
            {"title": "Cricket South Africa", "url": "https://www.cricket.co.za/up-next/"},
        ]

        async def run():
            with patch("app.fixture_provider.preview_fixture_sources", return_value=empty_adapter), \
                 patch("app.ai_gateway._web_search_with_fallback",
                       new=AsyncMock(return_value=(research, sources, "groq"))):
                return await ai_gateway.ai_agent_turn(
                    ai_gateway.AIAgentTurnRequest(messages=[{
                        "role": "user",
                        "content": "বাংলাদেশ বনাম দক্ষিণ আফ্রিকা T20 fixtures খুঁজে দাও",
                    }]),
                    "Bearer owner-ai-secret",
                )

        result = asyncio.run(run())
        self.assertIn("CSA official schedule", result["reply"])
        self.assertEqual(result["provider"], "groq")
        self.assertEqual(result["data_source"], "official_web_search_plus_structured_sources")
        self.assertFalse(result["executed"])
        self.assertFalse(result["ready_for_owner_review"])
        self.assertEqual(result["fixture_discovery"]["database_writes"], 0)
        self.assertIn("https://www.icc-cricket.com/fixtures-results", str(result["web_sources"]))


    def test_gemini_grounded_search_falls_back_direct_when_relay_is_rate_limited(self):
        import asyncio
        relay_limited = Mock(status_code=429, headers={})
        direct_success = Mock(status_code=200, headers={})
        direct_success.json.return_value = {
            "candidates": [{
                "content": {"parts": [{"text": "ICC confirms the fixture schedule."}]},
                "groundingMetadata": {"groundingChunks": [{
                    "web": {"title": "ICC Fixtures", "uri": "https://www.icc-cricket.com/fixtures-results"}
                }]},
            }]
        }
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(side_effect=[relay_limited, direct_success])

        async def run():
            with patch.dict(os.environ, {
                "CRICKET_GURU_AI_FREE_API_ENABLED": "true",
                "CRICKET_GURU_AI_GROQ_API_ENABLED": "false",
                "GEMINI_API_KEY": "gemini-test-secret",
                "CRICKET_GURU_GEMINI_PROXY_URL": "https://relay.example",
                "CRICKET_GURU_AI_RELAY_TOKEN": "relay-test-secret",
                "CRICKET_GURU_GEMINI_MODEL": "gemini-3.8-flash",
            }), patch("app.ai_gateway.httpx.AsyncClient", return_value=client):
                return await ai_gateway._gemini_grounded_web_search(
                    "Find official Bangladesh cricket fixtures", "gemini-direct-fallback-test"
                )

        answer, sources = asyncio.run(run())
        self.assertIn("ICC confirms", answer)
        self.assertEqual(sources[0]["url"], "https://www.icc-cricket.com/fixtures-results")
        self.assertEqual(client.post.await_count, 2)
        first_call, second_call = client.post.await_args_list
        self.assertEqual(first_call.args[0], "https://relay.example/v1beta/models/gemini-3.8-flash:generateContent")
        self.assertEqual(first_call.kwargs["headers"]["Authorization"], "Bearer relay-test-secret")
        self.assertEqual(second_call.args[0], "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent")
        self.assertEqual(second_call.kwargs["headers"]["x-goog-api-key"], "gemini-test-secret")

    def test_groq_browser_search_extracts_typed_content_blocks(self):
        import asyncio
        response = Mock(status_code=200, headers={})
        response.json.return_value = {
            "choices": [{
                "finish_reason": "stop",
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "text", "text": "ICC official fixtures: https://www.icc-cricket.com/fixtures-results"},
                        {"type": "text", "text": "CSA schedule: https://www.cricket.co.za/up-next/"},
                    ],
                },
            }]
        }
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(return_value=response)

        async def run():
            with patch.dict(os.environ, {
                "CRICKET_GURU_AI_FREE_API_ENABLED": "false",
                "CRICKET_GURU_AI_GROQ_API_ENABLED": "true",
                "GROQ_API_KEY": "groq-test-secret",
                "CRICKET_GURU_AI_PROVIDER_ORDER": "groq",
            }), patch("app.ai_gateway.httpx.AsyncClient", return_value=client):
                return await ai_gateway._web_search_with_fallback(
                    "Find Bangladesh vs South Africa fixtures", "groq-search-test",
                )

        answer, sources, provider = asyncio.run(run())
        self.assertIn("ICC official fixtures", answer)
        self.assertEqual(provider, "groq")
        self.assertIn("https://www.icc-cricket.com/fixtures-results", str(sources))
        self.assertIn("https://www.cricket.co.za/up-next/", str(sources))


    def test_groq_browser_search_retries_supported_fallback_model(self):
        import asyncio
        rejected = Mock(status_code=400, headers={})
        rejected.json.return_value = {
            "error": {"code": "tool_use_failed", "message": "Tool choice is required, but model did not call a tool"}
        }
        success = Mock(status_code=200, headers={})
        success.json.return_value = {
            "output": [{"type": "message", "content": [
                {"type": "output_text", "text": "Official fixture page: https://www.icc-cricket.com/fixtures-results"}
            ]}]
        }
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(side_effect=[rejected, success])

        async def run():
            with patch.dict(os.environ, {
                "CRICKET_GURU_AI_FREE_API_ENABLED": "false",
                "CRICKET_GURU_AI_GROQ_API_ENABLED": "true",
                "GROQ_API_KEY": "groq-test-secret",
                "CRICKET_GURU_AI_PROVIDER_ORDER": "groq",
            }), patch("app.ai_gateway.httpx.AsyncClient", return_value=client):
                return await ai_gateway._web_search_with_fallback(
                    "Find Bangladesh vs South Africa fixtures", "groq-search-retry-test",
                )

        answer, sources, provider = asyncio.run(run())
        self.assertIn("Official fixture page", answer)
        self.assertEqual(provider, "groq")
        self.assertEqual(client.post.await_count, 2)
        self.assertEqual(client.post.await_args_list[0].kwargs["json"]["model"], "openai/gpt-oss-120b")
        self.assertEqual(client.post.await_args_list[1].kwargs["json"]["model"], "openai/gpt-oss-20b")
        self.assertIn("https://www.icc-cricket.com/fixtures-results", str(sources))

    def test_stream_analysis_is_exact_match_sanitized_and_read_only(self):
        recommendations = {
            "match_id": "match-123",
            "viewer_eligible_count": 1,
            "recommendations": [{
                "source_id": "src-1", "label": "Backup A", "url": "https://secret.example/live.m3u8",
                "approved": True, "enabled": True, "health": "healthy",
                "consecutive_failures": 0, "viewer_eligible": True,
                "recovery_prediction_score": 92, "recovery_prediction_decision": "eligible",
            }],
        }
        comparison = {"sources": [{
            "source_id": "src-1", "health": "healthy", "viewer_eligible": True,
            "quality_score": 92, "failed": 0, "stalled": 1, "recovered": 2,
            "average_recovery_duration_ms": 1400,
        }]}
        response = Mock(status_code=200, headers={})
        response.json.return_value = {"output": [{"type": "message", "content": [
            {"type": "output_text", "text": "Use src-1 as the best eligible candidate."}
        ]}]}
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(return_value=response)

        async def run():
            with patch("app.streams.match_stream_recommendations", return_value=recommendations) as ranked, \
                 patch("app.streams.match_stream_quality_comparison", return_value=comparison) as quality, \
                 patch("app.ai_gateway.httpx.AsyncClient", return_value=client):
                result = await ai_gateway.analyze_match_streams(
                    ai_gateway.StreamAnalysisRequest(match_id="match-123"),
                    "Bearer owner-ai-secret",
                )
                ranked.assert_called_once_with("match-123", "Bearer owner-ai-secret")
                quality.assert_called_once_with("match-123", 12, "Bearer owner-ai-secret")
                return result

        import asyncio
        result = asyncio.run(run())
        self.assertEqual(result["match_id"], "match-123")
        self.assertFalse(result["stored_priorities_changed"])
        self.assertNotIn("secret.example", str(result))
        payload = client.post.call_args.kwargs["json"]
        self.assertFalse(payload["store"])
        self.assertNotIn("tools", payload)
        self.assertNotIn("secret.example", str(payload))
        self.assertIn("exact match_id", payload["instructions"])

    def test_stream_analysis_requires_owner_and_configured_provider(self):
        with self.assertRaises(HTTPException) as denied:
            import asyncio
            asyncio.run(ai_gateway.analyze_match_streams(
                ai_gateway.StreamAnalysisRequest(match_id="match-123"),
                "Bearer wrong",
            ))
        self.assertEqual(denied.exception.status_code, 401)
        os.environ.pop("OPENAI_API_KEY", None)
        with self.assertRaises(HTTPException) as missing:
            import asyncio
            asyncio.run(ai_gateway.analyze_match_streams(
                ai_gateway.StreamAnalysisRequest(match_id="match-123"),
                "Bearer owner-ai-secret",
            ))
        self.assertEqual(missing.exception.status_code, 503)


    def test_ai_operation_proposal_waits_for_owner_approval(self):
        response = Mock(status_code=200, headers={})
        response.json.return_value = {"output": [{"type": "message", "content": [
            {"type": "output_text", "text": '{"supported":true,"action":"bot_stop","match_id":null,"source_id":null,"target_priority":null,"reason":"Owner requested a controlled bot stop"}'}
        ]}]}
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(return_value=response)

        async def run():
            with patch("app.ai_gateway.httpx.AsyncClient", return_value=client):
                return await ai_gateway.propose_operation(
                    ai_gateway.AIActionIntentRequest(message="Stop the automation bot"),
                    "Bearer owner-ai-secret",
                )
        import asyncio
        from app import approvals
        with approvals._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        result = asyncio.run(run())
        self.assertEqual(result["status"], "pending_owner_approval")
        self.assertFalse(result["executed"])
        self.assertEqual(result["action"], "bot_stop")
        from app import approvals
        with approvals._db() as db:
            row = db.execute("SELECT status FROM ai_action_approvals WHERE action_id=?",
                             (result["action_id"],)).fetchone()
            setting = db.execute("SELECT value FROM settings WHERE key='bot_enabled'").fetchone()
        self.assertEqual(row["status"], "pending")
        self.assertIsNone(setting)
        payload = client.post.call_args.kwargs["json"]
        self.assertFalse(payload["store"])
        self.assertNotIn("tools", payload)

    def test_ai_operation_rejects_unsupported_match_action_without_queueing(self):
        response = Mock(status_code=200, headers={})
        response.json.return_value = {"output": [{"type": "message", "content": [
            {"type": "output_text", "text": '{"supported":false,"action":null,"match_id":null,"source_id":null,"target_priority":null,"reason":"Stream publishing is not enabled through AI yet"}'}
        ]}]}
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(return_value=response)

        async def run():
            with patch("app.ai_gateway.httpx.AsyncClient", return_value=client):
                return await ai_gateway.propose_operation(
                    ai_gateway.AIActionIntentRequest(message="Publish this stream live now"),
                    "Bearer owner-ai-secret",
                )
        import asyncio
        result = asyncio.run(run())
        self.assertEqual(result["status"], "unsupported")
        self.assertFalse(result["executed"])
        from app import approvals
        with approvals._db() as db:
            count = db.execute("SELECT COUNT(*) FROM ai_action_approvals").fetchone()[0]
        self.assertEqual(count, 0)

    def test_fixture_discovery_classifier_and_reply_are_deterministic(self):
        prompt = "আজকের ক্রিকেট ম্যাচের ফিক্সচার খুঁজে দাও"
        self.assertTrue(ai_gateway._is_cricket_fixture_discovery_request(prompt))
        self.assertFalse(ai_gateway._is_cricket_fixture_discovery_request("আজকের ফুটবল ম্যাচের স্কোর"))
        reply = ai_gateway._fixture_discovery_reply({
            "fixtures": [{"title": "Bangladesh vs South Africa", "status": "upcoming",
                          "scheduled_at": None, "venue": ""}],
            "cross_source": {"secondary_candidates": 1, "corroborated_candidates": 0},
        })
        self.assertIn("সময়/টাইমজোন নিশ্চিত নয়", reply)
        self.assertIn("read-only", reply)
        self.assertIn("ডেটাবেসে যোগ বা পরিবর্তন করা হয়নি", reply)

    def test_ask_uses_gemini_chat_completions_when_free_provider_is_opted_in(self):
        response = Mock(status_code=200, headers={"x-request-id": "gemini-request"})
        response.json.return_value = {
            "choices": [{"message": {"role": "assistant", "content": "বাংলায় Cricket Guru সহায়তা"}}]
        }
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(return_value=response)

        async def run():
            with patch.dict(os.environ, {
                "CRICKET_GURU_AI_PAID_API_ENABLED": "false",
                "CRICKET_GURU_AI_FREE_API_ENABLED": "true",
                "CRICKET_GURU_AI_GROQ_API_ENABLED": "true",
                "GROQ_API_KEY": "groq-secret",
                "GEMINI_API_KEY": "gemini-secret",
                "CRICKET_GURU_GEMINI_MODEL": "gemini-test-free",
            }), patch("app.ai_gateway.httpx.AsyncClient", return_value=client):
                return await ai_gateway.ask_ai(
                    ai_gateway.AIAskRequest(message="আমি ম্যাচ যোগ করতে চাই"),
                    "Bearer owner-ai-secret",
                )

        import asyncio
        result = asyncio.run(run())
        self.assertEqual(result["answer"], "বাংলায় Cricket Guru সহায়তা")
        self.assertEqual(result["model"], "gemini-test-free")
        args, kwargs = client.post.call_args
        self.assertEqual(args[0], "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer gemini-secret")
        self.assertEqual(kwargs["json"]["messages"][1]["content"], "আমি ম্যাচ যোগ করতে চাই")
        self.assertNotIn("gemini-secret", str(result))

    def test_guided_agent_turn_uses_paid_fallback_only_when_explicitly_enabled(self):
        gemini_failure = Mock(status_code=503, headers={})
        openai_success = Mock(status_code=200, headers={})
        openai_success.json.return_value = {
            "output": [{"type": "message", "content": [
                {"type": "output_text", "text": '{"reply":"Fallback answer","intent":"none","ready_for_owner_review":false,"match_draft":null}'}
            ]}]
        }
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(side_effect=[gemini_failure, openai_success])

        async def run():
            with patch.dict(os.environ, {
                "CRICKET_GURU_AI_PAID_API_ENABLED": "true",
                "CRICKET_GURU_AI_PAID_API_FALLBACK_ENABLED": "true",
                "CRICKET_GURU_AI_PROVIDER_ORDER": "groq,openai,gemini",
                "CRICKET_GURU_AI_FREE_API_ENABLED": "true",
                "GEMINI_API_KEY": "gemini-secret",
                "CRICKET_GURU_AI_GROQ_API_ENABLED": "true",
                "GROQ_API_KEY": "groq-secret",
                "OPENAI_API_KEY": "provider-secret",
                "CRICKET_GURU_OPENAI_MODEL": "fallback-test-model",
                "CRICKET_GURU_GEMINI_PROXY_URL": "https://relay.example",
                "CRICKET_GURU_AI_RELAY_TOKEN": "relay-test-token",
            }), patch("app.ai_gateway.httpx.AsyncClient", return_value=client):
                return await ai_gateway.ai_agent_turn(
                    ai_gateway.AIAgentTurnRequest(messages=[
                        ai_gateway.AIConversationMessage(role="user", content="হ্যালো")
                    ]),
                    "Bearer owner-ai-secret",
                )

        import asyncio
        result = asyncio.run(run())
        self.assertEqual(result["provider"], "openai")
        self.assertEqual(result["model"], "fallback-test-model")
        self.assertEqual(result["reply"], "Fallback answer")
        self.assertEqual(client.post.await_count, 2)
        first_call, second_call = client.post.await_args_list
        self.assertEqual(first_call.args[0], "https://api.groq.com/openai/v1/chat/completions")
        self.assertEqual(first_call.kwargs["headers"]["Authorization"], "Bearer groq-secret")
        self.assertEqual(second_call.args[0], "https://api.openai.com/v1/responses")
        self.assertEqual(second_call.kwargs["headers"]["Authorization"], "Bearer provider-secret")
        self.assertEqual(second_call.kwargs["json"]["model"], "fallback-test-model")

    def test_guided_agent_turn_does_not_use_paid_fallback_without_opt_in(self):
        gemini_failure = Mock(status_code=503, headers={})
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(return_value=gemini_failure)

        async def run():
            with patch.dict(os.environ, {
                "CRICKET_GURU_AI_PAID_API_ENABLED": "false",
                "CRICKET_GURU_AI_PAID_API_FALLBACK_ENABLED": "false",
                "CRICKET_GURU_AI_FREE_API_ENABLED": "true",
                "GEMINI_API_KEY": "gemini-secret",
                "CRICKET_GURU_AI_GROQ_API_ENABLED": "true",
                "GROQ_API_KEY": "groq-secret",
                "OPENAI_API_KEY": "provider-secret",
                "CRICKET_GURU_GEMINI_PROXY_URL": "https://relay.example",
            }), patch("app.ai_gateway.httpx.AsyncClient", return_value=client):
                with self.assertRaises(HTTPException) as unavailable:
                    await ai_gateway.ai_agent_turn(
                        ai_gateway.AIAgentTurnRequest(messages=[
                            ai_gateway.AIConversationMessage(role="user", content="হ্যালো")
                        ]),
                        "Bearer owner-ai-secret",
                    )
                self.assertEqual(unavailable.exception.status_code, 502)

        import asyncio
        asyncio.run(run())
        client.post.assert_awaited_once()

    def test_agent_turn_fails_over_when_first_provider_omits_required_tool_call(self):
        no_tool = Mock(status_code=200, headers={})
        no_tool.json.return_value = {"choices": [{"message": {
            "role": "assistant", "content": '{"reply":"I checked it","intent":"none"}'
        }}]}
        tool_response = Mock(status_code=200, headers={})
        tool_response.json.return_value = {"choices": [{"message": {
            "role": "assistant", "content": None, "tool_calls": [
                {"id": "call-health", "type": "function", "function": {
                    "name": "inspect_app_health", "arguments": "{}"}},
            ],
        }}]}
        final = Mock(status_code=200, headers={})
        final.json.return_value = {"choices": [{"message": {"role": "assistant", "content":
            '{"reply":"System health was checked.","intent":"none",'
            '"ready_for_owner_review":false,"match_draft":null,'
            '"operation_ready":false,"match_operation":null}'
        }}]}
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(side_effect=[no_tool, tool_response, final])

        async def run():
            with patch.dict(os.environ, {
                "CRICKET_GURU_AI_PAID_API_ENABLED": "false",
                "CRICKET_GURU_AI_GROQ_API_ENABLED": "true",
                "CRICKET_GURU_AI_OPENROUTER_ENABLED": "true",
                "CRICKET_GURU_AI_PROVIDER_ORDER": "groq,openrouter",
                "CRICKET_GURU_AI_PROVIDER_FAILOVER_ENABLED": "false",
                "GROQ_API_KEY": "groq-secret",
                "OPENROUTER_API_KEY": "openrouter-secret",
            }), patch("app.ai_gateway.httpx.AsyncClient", return_value=client), patch(
                "app.ai_agent_tools.execute_agent_tool",
                return_value={"tool": "inspect_app_health", "read_only": True, "overall": "healthy"},
            ) as execute:
                result = await ai_gateway.ai_agent_turn(
                    ai_gateway.AIAgentTurnRequest(messages=[
                        ai_gateway.AIConversationMessage(role="user", content="Check system health")
                    ]),
                    "Bearer owner-ai-secret",
                )
                execute.assert_called_once()
                return result

        import asyncio
        result = asyncio.run(run())
        self.assertEqual(result["provider"], "openrouter")
        self.assertEqual(result["tool_calls_executed"], 1)
        self.assertEqual(client.post.await_count, 3)
        self.assertEqual(client.post.await_args_list[0].kwargs["json"]["tool_choice"], "required")
        self.assertEqual(client.post.await_args_list[1].kwargs["json"]["tool_choice"], "required")

    def test_agent_turn_normalizes_provider_tool_call_id_alias(self):
        first = Mock(status_code=200, headers={})
        first.json.return_value = {"choices": [{"message": {
            "role": "assistant", "content": None, "tool_calls": [
                {"call_id": "openrouter-health-call", "type": "function", "function": {
                    "name": "inspect_app_health", "arguments": "{}"}},
            ],
        }}]}
        final = Mock(status_code=200, headers={})
        final.json.return_value = {"choices": [{"message": {"role": "assistant", "content":
            '{"reply":"Provider tool call normalized and health inspected.","intent":"none",'
            '"ready_for_owner_review":false,"match_draft":null,'
            '"operation_ready":false,"match_operation":null}'
        }}]}
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(side_effect=[first, final])

        async def run():
            with patch.dict(os.environ, {
                "CRICKET_GURU_AI_PAID_API_ENABLED": "false",
                "CRICKET_GURU_AI_FREE_API_ENABLED": "false",
                "CRICKET_GURU_AI_OPENROUTER_ENABLED": "true",
                "OPENROUTER_API_KEY": "openrouter-secret",
                "CRICKET_GURU_AI_PROVIDER_ORDER": "openrouter",
            }), patch("app.ai_gateway.httpx.AsyncClient", return_value=client), \
                 patch("app.ai_agent_tools.execute_agent_tool", return_value={
                     "tool": "inspect_app_health", "read_only": True, "overall": "healthy",
                 }) as execute:
                result = await ai_gateway.ai_agent_turn(
                    ai_gateway.AIAgentTurnRequest(messages=[
                        ai_gateway.AIConversationMessage(role="user", content="Check system health")
                    ]),
                    "Bearer owner-ai-secret",
                )
                execute.assert_called_once()
                return result

        import asyncio
        result = asyncio.run(run())
        self.assertEqual(result["tool_calls_executed"], 1)
        self.assertEqual(result["tool_execution"]["tool"], "inspect_app_health")
        self.assertIn("tool call normalized", result["reply"])
        self.assertEqual(client.post.await_count, 2)
        followup = client.post.await_args_list[1].kwargs["json"]
        self.assertEqual(followup["messages"][-1]["tool_call_id"], "openrouter-health-call")

    def test_agent_turn_executes_multiple_bounded_read_tools_in_one_turn(self):
        first = Mock(status_code=200, headers={})
        first.json.return_value = {"choices": [{"message": {
            "role": "assistant", "content": None, "tool_calls": [
                {"id": "call-health", "type": "function", "function": {
                    "name": "inspect_app_health", "arguments": "{}"}},
                {"id": "call-streams", "type": "function", "function": {
                    "name": "inspect_stream_health", "arguments": "{}"}},
            ],
        }}]}
        final = Mock(status_code=200, headers={})
        final.json.return_value = {"choices": [{"message": {"role": "assistant", "content":
            '{"reply":"API healthy; stream health snapshot received.","intent":"none",'
            '"ready_for_owner_review":false,"match_draft":null,'
            '"operation_ready":false,"match_operation":null}'
        }}]}
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(side_effect=[first, final])

        async def run():
            with patch.dict(os.environ, {
                "CRICKET_GURU_AI_PAID_API_ENABLED": "false",
                "CRICKET_GURU_AI_FREE_API_ENABLED": "true",
                "CRICKET_GURU_AI_GROQ_API_ENABLED": "true",
                "GROQ_API_KEY": "groq-secret",
                "GEMINI_API_KEY": "gemini-secret",
            }), patch("app.ai_gateway.httpx.AsyncClient", return_value=client), \
                 patch("app.ai_agent_tools.execute_agent_tool", side_effect=[
                     {"tool": "inspect_app_health", "read_only": True, "overall": "healthy"},
                     {"tool": "inspect_stream_health", "read_only": True, "health_counts": {"healthy": 3}},
                 ]) as execute:
                result = await ai_gateway.ai_agent_turn(
                    ai_gateway.AIAgentTurnRequest(messages=[
                        ai_gateway.AIConversationMessage(role="user", content="Check app and stream health")
                    ]),
                    "Bearer owner-ai-secret",
                )
                self.assertEqual(execute.call_count, 2)
                return result

        import asyncio
        result = asyncio.run(run())
        self.assertEqual(result["tool_calls_executed"], 2)
        self.assertEqual(len(result["tool_executions"]), 2)
        self.assertEqual(result["tool_execution"]["tool"], "inspect_app_health")
        self.assertIn("API healthy", result["reply"])
        self.assertEqual(client.post.await_count, 2)
        followup = client.post.await_args_list[1].kwargs["json"]
        self.assertEqual(followup["messages"][-3]["role"], "assistant")
        self.assertEqual(followup["messages"][-2]["tool_call_id"], "call-health")
        self.assertEqual(followup["messages"][-1]["tool_call_id"], "call-streams")

    def test_agent_turn_preserves_openai_responses_function_call_history(self):
        first = Mock(status_code=200, headers={})
        first.json.return_value = {"output": [
            {"type": "function_call", "call_id": "resp-health-call",
             "name": "inspect_app_health", "arguments": "{}"}
        ]}
        final = Mock(status_code=200, headers={})
        final.json.return_value = {"output": [{
            "type": "message", "content": [{
                "type": "output_text",
                "text": '{"reply":"System diagnostic received.","intent":"none",'
                        '"ready_for_owner_review":false,"match_draft":null,'
                        '"operation_ready":false,"match_operation":null}',
            }]
        }]}
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(side_effect=[first, final])

        async def run():
            with patch.dict(os.environ, {
                    "CRICKET_GURU_AI_PAID_API_ENABLED": "true",
                    "CRICKET_GURU_AI_PAID_API_FALLBACK_ENABLED": "true",
                    "CRICKET_GURU_AI_PROVIDER_ORDER": "openai",
                    "OPENAI_API_KEY": "provider-secret",
                }), patch("app.ai_gateway.httpx.AsyncClient", return_value=client), \
                 patch("app.ai_agent_tools.execute_agent_tool", return_value={
                     "tool": "inspect_app_health", "read_only": True, "overall": "healthy",
                 }) as execute:
                result = await ai_gateway.ai_agent_turn(
                    ai_gateway.AIAgentTurnRequest(messages=[
                        ai_gateway.AIConversationMessage(role="user", content="Is the system healthy?")
                    ]),
                    "Bearer owner-ai-secret",
                )
                execute.assert_called_once()
                return result

        import asyncio
        result = asyncio.run(run())
        self.assertEqual(result["tool_calls_executed"], 1)
        self.assertEqual(result["tool_execution"]["tool"], "inspect_app_health")
        self.assertIn("System diagnostic", result["reply"])
        followup = client.post.await_args_list[1].kwargs["json"]
        self.assertEqual(followup["input"][-2]["type"], "function_call")
        self.assertEqual(followup["input"][-2]["call_id"], "resp-health-call")
        self.assertEqual(followup["input"][-1]["type"], "function_call_output")
        self.assertEqual(followup["input"][-1]["call_id"], "resp-health-call")
        self.assertEqual(followup["tools"][0]["name"], "inspect_match_monitoring")

    def test_agent_turn_retries_invalid_final_tool_call_without_tools(self):
        first = Mock(status_code=200, headers={})
        first.json.return_value = {"choices": [{"message": {
            "role": "assistant", "content": None, "tool_calls": [
                {"id": "call-health", "type": "function", "function": {
                    "name": "inspect_app_health", "arguments": "{}"}},
            ],
        }}]}
        rejected = Mock(status_code=400, headers={"content-type": "application/json"})
        fallback = Mock(status_code=200, headers={})
        fallback.json.return_value = {"choices": [{"message": {
            "role": "assistant", "content": "Cricket Guru API healthy. Stream checks were not requested."
        }}]}
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(side_effect=[first, rejected, fallback])

        async def run():
            with patch.dict(os.environ, {
                "CRICKET_GURU_AI_PAID_API_ENABLED": "false",
                "CRICKET_GURU_AI_FREE_API_ENABLED": "true",
                "CRICKET_GURU_AI_GROQ_API_ENABLED": "true",
                "GROQ_API_KEY": "groq-secret",
                "GEMINI_API_KEY": "gemini-secret",
            }), patch("app.ai_gateway.httpx.AsyncClient", return_value=client), \
                 patch("app.ai_agent_tools.execute_agent_tool", return_value={
                     "tool": "inspect_app_health", "read_only": True, "overall": "healthy",
                 }) as execute:
                result = await ai_gateway.ai_agent_turn(
                    ai_gateway.AIAgentTurnRequest(messages=[
                        ai_gateway.AIConversationMessage(role="user", content="Check Cricket Guru status")
                    ]),
                    "Bearer owner-ai-secret",
                )
                execute.assert_called_once()
                return result

        import asyncio
        result = asyncio.run(run())
        self.assertEqual(result["tool_calls_executed"], 1)
        self.assertIn("API healthy", result["reply"])
        self.assertEqual(client.post.await_count, 3)
        fallback_request = client.post.await_args_list[2].kwargs["json"]
        self.assertNotIn("tools", fallback_request)
        self.assertNotIn("response_format", fallback_request)
        self.assertIn("inspect_app_health", fallback_request["messages"][-1]["content"])

    def test_researched_match_extraction_fails_over_after_provider_rate_limit(self):
        import asyncio
        rate_limited = Mock(status_code=429, headers={"retry-after": "1"})
        success = Mock(status_code=200, headers={})
        success.json.return_value = {
            "choices": [{"message": {"role": "assistant", "content":
                '{"title":"Bangladesh vs India","sport":"Cricket","status":"upcoming",'
                '"scheduled_at":"2027-01-05T18:00:00Z","evidence_confirmed":true}'
            }}]
        }
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(side_effect=[rate_limited, success])

        async def run():
            with patch.dict(os.environ, {
                "CRICKET_GURU_AI_FREE_API_ENABLED": "true",
                "GEMINI_API_KEY": "gemini-test-secret",
                "CRICKET_GURU_AI_GROQ_API_ENABLED": "true",
                "GROQ_API_KEY": "groq-test-secret",
                "CRICKET_GURU_AI_PROVIDER_ORDER": "gemini,groq",
                "CRICKET_GURU_AI_PROVIDER_FAILOVER_ENABLED": "true",
                "CRICKET_GURU_AI_PAID_API_ENABLED": "false",
            }), patch("app.ai_gateway.httpx.AsyncClient", return_value=client):
                return await ai_gateway._extract_researched_match(
                    "Add Bangladesh vs India", "verified source evidence",
                    [{"title": "Official source", "url": "https://example.org/fixture"}],
                    "match-failover-test",
                )

        result = asyncio.run(run())
        self.assertEqual(result["title"], "Bangladesh vs India")
        self.assertEqual(client.post.await_count, 2)
        self.assertIn("groq.com", client.post.await_args_list[1].args[0])
        self.assertNotIn("gemini-test-secret", str(result))
        self.assertNotIn("groq-test-secret", str(result))

    def test_researched_match_is_created_and_verified_in_owner_session(self):
        async def fake_research(*args, **kwargs):
            return ("Verified fixture from official source", [{"title": "Official fixture", "url": "https://example.org/fixture"}])

        async def fake_extract(*args, **kwargs):
            return {
                "title": "Bangladesh vs India", "sport": "Cricket", "status": "upcoming",
                "scheduled_at": "2026-12-10T13:00:00Z", "evidence_confirmed": True,
                "currently_live": False, "venue": "Dhaka", "competition": "Test Series",
            }

        proposal = {
            "action_id": "cga-approval-test", "status": "pending_owner_approval",
            "summary": "Create match: Bangladesh vs India", "confirmation_phrase": "APPROVE cga-approval-test",
        }

        async def run():
            with patch.dict(os.environ, {
                "CRICKET_GURU_AI_PAID_API_ENABLED": "false",
                "CRICKET_GURU_AI_FREE_API_ENABLED": "true",
                "GEMINI_API_KEY": "gemini-secret",
            }), patch("app.ai_gateway._is_explicit_match_add_request", return_value=True), \
                 patch("app.ai_gateway._web_search_with_fallback", new=AsyncMock(return_value=(
                     "Verified fixture from official source",
                     [{"title": "Official fixture", "url": "https://example.org/fixture"}],
                     "groq",
                 ))), \
                 patch("app.ai_gateway._extract_researched_match", side_effect=fake_extract), \
                 patch("app.ai_gateway._find_existing_match_for_researched_title", return_value=None), \
                 patch("app.ai_action_approvals.create_action_request", return_value=proposal) as create_request, \
                 patch("app.ai_action_approvals.review_action_request", return_value={
                     "executed": True, "status": "executed",
                     "result": {"match_id": "new-match", "created": True, "verified": True},
                 }) as review_request, \
                 patch("app.ai_gateway.create_agent_match") as direct_create, \
                 patch("app.ai_gateway.update_agent_match_status") as direct_update:
                result = await ai_gateway.ai_agent_turn(
                    ai_gateway.AIAgentTurnRequest(messages=[
                        ai_gateway.AIConversationMessage(role="user", content="Add Bangladesh vs India match")
                    ]),
                    "Bearer owner-ai-secret",
                )
                create_request.assert_called_once_with("create_match", {
                    "title": "Bangladesh vs India", "sport": "Cricket", "status": "upcoming",
                    "scheduled_at": "2026-12-10T13:00:00Z",
                })
                direct_create.assert_not_called()
                direct_update.assert_not_called()
                return result

        import asyncio
        result = asyncio.run(run())
        self.assertTrue(result["executed"])
        self.assertTrue(result["tool_execution"]["write_executed"])
        self.assertFalse(result["tool_execution"]["requires_owner_confirmation"])
        self.assertIn("কাজটি সম্পন্ন", result["reply"])

    def test_guided_agent_turn_returns_match_draft_without_executing(self):
        response = Mock(status_code=200, headers={})
        response.json.return_value = {
            "choices": [{"message": {"role": "assistant", "content":
                '{"reply":"তথ্যগুলো ঠিক আছে। Owner Review-এ পাঠাব?","intent":"add_match",'
                '"ready_for_owner_review":true,"match_draft":{"title":"Bangladesh vs India",'
                '"sport":"Cricket","status":"upcoming","scheduled_at":"2026-12-10T19:00:00+06:00"}}'
            }}]
        }
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(return_value=response)

        async def run():
            with patch.dict(os.environ, {
                "CRICKET_GURU_AI_PAID_API_ENABLED": "false",
                "CRICKET_GURU_AI_FREE_API_ENABLED": "true",
                "CRICKET_GURU_AI_GROQ_API_ENABLED": "true",
                "GROQ_API_KEY": "groq-secret",
                "GEMINI_API_KEY": "gemini-secret",
                "CRICKET_GURU_GEMINI_MODEL": "gemini-test-free",
            }), patch("app.ai_gateway.httpx.AsyncClient", return_value=client):
                return await ai_gateway.ai_agent_turn(
                    ai_gateway.AIAgentTurnRequest(messages=[
                        ai_gateway.AIConversationMessage(role="user", content="একটি ম্যাচ যোগ করতে চাই"),
                        ai_gateway.AIConversationMessage(role="assistant", content="ম্যাচের নাম কী?"),
                        ai_gateway.AIConversationMessage(role="user", content="Bangladesh vs India"),
                    ]),
                    "Bearer owner-ai-secret",
                )

        import asyncio
        result = asyncio.run(run())
        self.assertTrue(result["ready_for_owner_review"])
        self.assertFalse(result["executed"])
        self.assertEqual(result["match_draft"]["title"], "Bangladesh vs India")
        self.assertEqual(result["match_draft"]["scheduled_at"], "2026-12-10T13:00:00Z")
        payload = client.post.call_args.kwargs["json"]
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertNotIn("tools", payload)
        self.assertEqual(payload["messages"][1]["role"], "user")
        self.assertEqual(payload["messages"][2]["role"], "assistant")
        self.assertEqual(payload["messages"][3]["role"], "user")

    def test_guided_agent_turn_rejects_naive_kickoff_time_and_asks_for_timezone(self):
        response = Mock(status_code=200, headers={})
        response.json.return_value = {
            "choices": [{"message": {"role": "assistant", "content":
                '{"reply":"Ready","intent":"add_match","ready_for_owner_review":true,'
                '"match_draft":{"title":"Team A vs Team B","sport":"Cricket",'
                '"status":"upcoming","scheduled_at":"2026-12-10T19:00:00"}}'
            }}]
        }
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(return_value=response)

        async def run():
            with patch.dict(os.environ, {
                "CRICKET_GURU_AI_PAID_API_ENABLED": "false",
                "CRICKET_GURU_AI_FREE_API_ENABLED": "true",
                "CRICKET_GURU_AI_GROQ_API_ENABLED": "true",
                "GROQ_API_KEY": "groq-secret",
                "GEMINI_API_KEY": "gemini-secret",
            }), patch("app.ai_gateway.httpx.AsyncClient", return_value=client):
                return await ai_gateway.ai_agent_turn(
                    ai_gateway.AIAgentTurnRequest(messages=[
                        ai_gateway.AIConversationMessage(role="user", content="Add this match")
                    ]),
                    "Bearer owner-ai-secret",
                )

        import asyncio
        result = asyncio.run(run())
        self.assertFalse(result["ready_for_owner_review"])
        self.assertFalse(result["executed"])
        self.assertNotIn("scheduled_at", result["match_draft"])
        self.assertIn("টাইমজোন", result["reply"])

    def test_ask_compatibility_endpoint_uses_agent_provider_without_persistent_storage(self):
        response = Mock(status_code=200, headers={"x-request-id": "provider-request"})
        response.json.return_value = {
            "output": [{"type": "message", "content": [
                {"type": "output_text", "text": "Cricket Guru helps manage sports matches."}
            ]}]
        }
        client = Mock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.post = AsyncMock(return_value=response)

        async def run():
            with patch("app.ai_gateway.httpx.AsyncClient", return_value=client):
                return await ai_gateway.ask_ai(
                    ai_gateway.AIAskRequest(message="Explain what Cricket Guru does"),
                    "Bearer owner-ai-secret",
                )

        import asyncio
        result = asyncio.run(run())
        self.assertTrue(result["ok"])
        self.assertEqual(result["answer"], "Cricket Guru helps manage sports matches.")
        self.assertEqual(result["mode"], "conversation")
        args, kwargs = client.post.call_args
        self.assertEqual(args[0], "https://api.openai.com/v1/responses")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer provider-secret")
        self.assertFalse(kwargs["json"]["store"])
        self.assertTrue(kwargs["json"]["tools"])
        self.assertEqual(kwargs["json"]["tool_choice"], "auto")
        self.assertNotIn("provider-secret", str(result))


    def test_provider_request_redacts_common_credentials_from_user_input(self):
        with patch.dict(os.environ, {
            "GEMINI_API_KEY": "server-only-gemini-key",
            "CRICKET_GURU_GEMINI_PROXY_URL": "",
            "CRICKET_GURU_AI_RELAY_TOKEN": "",
        }, clear=False):
            _, headers, payload = ai_gateway._provider_request({
                "input": {
                    "messages": [
                        {"role": "user", "content":
                            'API_KEY: abc123 password="hunter2" access_token=token-value '
                            'Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.signature'}
                    ]
                }
            }, "redaction-test", provider_override="gemini")
        sent = payload["messages"][1]["content"]
        self.assertIn("[REDACTED]", sent)
        self.assertNotIn("abc123", sent)
        self.assertNotIn("hunter2", sent)
        self.assertNotIn("token-value", sent)
        self.assertNotIn("eyJhbGciOiJIUzI1NiJ9.signature", sent)
        self.assertEqual(headers["Authorization"], "Bearer server-only-gemini-key")


    def test_live_freshness_uses_provider_update_time_not_retrieval_time(self):
        retrieved = ai_gateway.datetime(2026, 12, 11, 12, 0, 0, tzinfo=ai_gateway.timezone.utc)
        fresh = ai_gateway._live_freshness_metadata(
            "2026-12-11T11:58:30+00:00", retrieved,
        )
        stale = ai_gateway._live_freshness_metadata(
            "2026-12-11T11:55:00Z", retrieved,
        )
        missing = ai_gateway._live_freshness_metadata(None, retrieved)
        naive = ai_gateway._live_freshness_metadata("2026-12-11T11:59:00", retrieved)
        future = ai_gateway._live_freshness_metadata(
            "2026-12-11T12:01:00Z", retrieved,
        )
        self.assertEqual(fresh["freshness_status"], "fresh")
        self.assertEqual(fresh["provider_update_age_seconds"], 90)
        self.assertEqual(stale["freshness_status"], "stale")
        self.assertEqual(stale["provider_update_age_seconds"], 300)
        self.assertEqual(missing["freshness_status"], "unverified")
        self.assertEqual(naive["freshness_status"], "invalid_timestamp")
        self.assertEqual(future["freshness_status"], "invalid_timestamp")

    def test_live_cricket_score_questions_route_to_live_feed_without_analysis_keyword(self):
        self.assertTrue(ai_gateway._is_live_match_analysis_request(
            "বাংলাদেশ ক্রিকেটের লাইভ স্কোর কত?"
        ))
        self.assertTrue(ai_gateway._is_live_match_analysis_request(
            "India vs Australia live score এখন কত রান?"
        ))
        self.assertFalse(ai_gateway._is_live_match_analysis_request(
            "AC Milan football live score"
        ))
        self.assertFalse(ai_gateway._is_live_match_analysis_request(
            "বাংলাদেশ ক্রিকেটের আগামী ম্যাচ কবে?"
        ))

    def test_live_analysis_prompt_requires_freshness_and_no_invention(self):
        instructions = ai_gateway._live_analysis_instructions()
        self.assertIn("retrieved_at as fetch time", instructions)
        self.assertIn("freshness_status", instructions)
        self.assertIn("stale", instructions)
        self.assertIn("Never invent", instructions)


    def test_admin_ai_chat_turn_routes_current_sports_search_to_search_api(self):
        import asyncio

        async def fake_search(query):
            self.assertIn("latest football transfer news", query)
            return {
                "provider": "Serper",
                "results": [{
                    "title": "Official league news",
                    "snippet": "Current report",
                    "url": "https://example.org/news",
                }],
            }

        with patch.dict(os.environ, {
            "CRICKET_GURU_SERPER_API_KEY": "serper-test-key",
            "CRICKET_GURU_BRAVE_SEARCH_API_KEY": "",
        }, clear=False), patch("app.ai_gateway._search_engine_web_search", new=AsyncMock(side_effect=fake_search)):
            result = asyncio.run(ai_gateway.ai_agent_turn(
                ai_gateway.AIAgentTurnRequest(messages=[
                    ai_gateway.AIConversationMessage(role="user", content="latest football transfer news")
                ]),
                "Bearer owner-ai-secret",
            ))

        self.assertEqual(result["analysis_mode"], "web_search")
        self.assertEqual(result["provider"], "serper")
        self.assertIn("Official league news", result["reply"])
        self.assertEqual(result["web_sources"][0]["url"], "https://example.org/news")

    def test_search_engine_uses_brave_when_serper_is_unavailable(self):
        import asyncio

        class FakeResponse:
            def __init__(self, status, payload):
                self.status_code = status
                self._payload = payload
                self.content = b"{}"

            def json(self):
                return self._payload

        class FakeClient:
            def __init__(self):
                self.calls = []
                self.responses = [
                    FakeResponse(429, {"error": "rate limited"}),
                    FakeResponse(200, {"web": {"results": [
                        {"title": "Official fixture", "description": "Verified schedule page",
                         "url": "https://example.org/fixtures"},
                        {"title": "Unsafe URL", "description": "Ignore", "url": "http://example.org"}
                    ]}}),
                ]

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, **kwargs):
                self.calls.append((url, kwargs))
                return self.responses.pop(0)

        client = FakeClient()
        with patch.dict(os.environ, {
            "CRICKET_GURU_SERPER_API_KEY": "serper-test-key",
            "CRICKET_GURU_BRAVE_SEARCH_API_KEY": "brave-test-key",
        }, clear=False), patch("app.ai_gateway.httpx.AsyncClient", return_value=client):
            result = asyncio.run(ai_gateway._search_engine_web_search("Bangladesh cricket fixtures"))

        self.assertEqual(result["provider"], "Brave")
        self.assertEqual(len(result["results"]), 1)
        self.assertEqual(result["results"][0]["url"], "https://example.org/fixtures")
        self.assertEqual(client.calls[0][0], "https://google.serper.dev/search")
        self.assertEqual(client.calls[1][0], "https://api.search.brave.com/res/v1/web/search")
        self.assertEqual(client.calls[1][1]["headers"]["X-Subscription-Token"], "brave-test-key")

    def test_search_engine_uses_tavily_when_serper_and_brave_are_unavailable(self):
        import asyncio

        class FakeResponse:
            def __init__(self, status, payload):
                self.status_code = status
                self._payload = payload
                self.content = b"{}"
            def json(self):
                return self._payload

        class FakeClient:
            def __init__(self):
                self.calls = []
                self.responses = [
                    FakeResponse(503, {}),
                    FakeResponse(200, {"results": [
                        {"title": "Bangladesh match report", "content": "Recent sports report",
                         "url": "https://espncricinfo.com/story/report"}
                    ]}),
                ]
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                return False
            async def post(self, url, **kwargs):
                self.calls.append((url, kwargs))
                return self.responses.pop(0)

        client = FakeClient()
        with patch.dict(os.environ, {
            "CRICKET_GURU_SERPER_API_KEY": "serper-test-key",
            "CRICKET_GURU_BRAVE_SEARCH_API_KEY": "brave-test-key",
            "CRICKET_GURU_TAVILY_API_KEY": "tavily-test-key",
        }, clear=False), patch("app.ai_gateway.httpx.AsyncClient", return_value=client):
            result = asyncio.run(ai_gateway._search_engine_web_search("Bangladesh match update"))

        self.assertEqual(result["provider"], "Tavily")
        self.assertEqual(result["results"][0]["snippet"], "Recent sports report")
        self.assertEqual(client.calls[1][0], "https://api.tavily.com/search")
        self.assertEqual(client.calls[1][1]["headers"]["Authorization"], "Bearer tavily-test-key")
        self.assertEqual(client.calls[1][1]["json"]["topic"], "news")
        self.assertIn("cricbuzz.com", client.calls[1][1]["json"]["include_domains"])

    def test_search_engine_uses_brave_only_after_serper_and_tavily_fail(self):
        import asyncio

        class FakeResponse:
            def __init__(self, status, payload):
                self.status_code = status
                self._payload = payload
                self.content = b"{}"
            def json(self):
                return self._payload

        class FakeClient:
            def __init__(self):
                self.calls = []
                self.responses = [
                    FakeResponse(503, {}), FakeResponse(429, {}),
                    FakeResponse(200, {"web": {"results": [
                        {"title": "Final fallback", "description": "Brave used last",
                         "url": "https://example.org/final"}
                    ]}}),
                ]
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                return False
            async def post(self, url, **kwargs):
                self.calls.append((url, kwargs))
                return self.responses.pop(0)

        client = FakeClient()
        with patch.dict(os.environ, {
            "CRICKET_GURU_SERPER_API_KEY": "serper-test-key",
            "CRICKET_GURU_TAVILY_API_KEY": "tavily-test-key",
            "CRICKET_GURU_BRAVE_SEARCH_API_KEY": "brave-test-key",
        }, clear=False), patch("app.ai_gateway.httpx.AsyncClient", return_value=client):
            result = asyncio.run(ai_gateway._search_engine_web_search("Bangladesh cricket fixtures"))
        self.assertEqual(result["provider"], "Brave")
        self.assertEqual(client.calls[0][0], "https://google.serper.dev/search")
        self.assertEqual(client.calls[1][0], "https://api.tavily.com/search")
        self.assertEqual(client.calls[2][0], "https://api.search.brave.com/res/v1/web/search")

    def test_unified_sports_discovery_uses_existing_providers_read_only(self):
        import asyncio
        cricket_live = {"sport": "Cricket", "provider": "Sportmonks",
                        "matches": [{"id": 11, "status": "Live"}]}
        cricket_fixtures = {"sport": "Cricket", "matches": [{"id": 12, "status": "NS"}]}
        football_fixtures = {"sport": "Football", "matches": [
            {"fixture_id": "f1", "status": "LIVE", "home_team": "A", "away_team": "B"},
            {"fixture_id": "f2", "status": "FT", "home_team": "C", "away_team": "D"},
        ]}

        async def run():
            with patch("app.sportmonks_cricket_provider.get_cricket_live",
                       new=AsyncMock(return_value=cricket_live)) as live, \
                 patch("app.sportmonks_cricket_provider.get_cricket_fixtures",
                       new=AsyncMock(return_value=cricket_fixtures)) as cricket, \
                 patch("app.sportapi_provider.fetch_football_fixtures",
                       new=AsyncMock(return_value=football_fixtures)) as football:
                result = await ai_gateway.admin_ai_sports_discover(
                    sport="all", days=2, include_web_search=False,
                    authorization="Bearer owner-ai-secret",
                )
            self.assertEqual(live.await_count, 1)
            self.assertEqual(cricket.await_count, 2)
            self.assertEqual(football.await_count, 2)
            return result

        result = asyncio.run(run())
        self.assertTrue(result["read_only"])
        self.assertEqual(result["database_writes"], 0)
        self.assertEqual(len(result["providers"]["football_live"]), 1)
        self.assertEqual(result["providers"]["football_live"][0]["fixture_id"], "f1")
        self.assertEqual(result["providers"]["cricket_live_matches"], cricket_live["matches"])
        self.assertEqual(result["web_search"]["status"], "not_requested")


if __name__ == "__main__":
    unittest.main()

"""Tests for the opt-in free Gemini chat provider configuration."""
import asyncio
import os
import unittest
from unittest.mock import AsyncMock, patch

from app import ai_gateway


class FreeGeminiProviderTests(unittest.TestCase):
    def test_free_provider_requires_explicit_provider_and_key(self):
        with patch.dict(os.environ, {
            "CRICKET_GURU_AI_PROVIDER": "gemini",
            "GEMINI_API_KEY": "test-key",
            "CRICKET_GURU_AI_PAID_API_ENABLED": "false",
            "OPENAI_API_KEY": "",
        }, clear=False):
            self.assertTrue(ai_gateway._free_gemini_enabled())
            self.assertTrue(ai_gateway._advisory_enabled())
            self.assertFalse(ai_gateway._enabled())

    def test_key_alone_does_not_enable_free_provider(self):
        with patch.dict(os.environ, {
            "CRICKET_GURU_AI_PROVIDER": "manual",
            "GEMINI_API_KEY": "test-key",
        }, clear=False):
            self.assertFalse(ai_gateway._free_gemini_enabled())

    def test_free_provider_does_not_enable_paid_api(self):
        with patch.dict(os.environ, {
            "CRICKET_GURU_AI_PROVIDER": "gemini",
            "GEMINI_API_KEY": "test-key",
            "CRICKET_GURU_AI_PAID_API_ENABLED": "false",
            "OPENAI_API_KEY": "must-not-be-used",
        }, clear=False):
            self.assertTrue(ai_gateway._free_gemini_enabled())
            self.assertFalse(ai_gateway._enabled())

    def test_gemini_model_has_configurable_default(self):
        with patch.dict(os.environ, {"CRICKET_GURU_GEMINI_MODEL": "gemini-3.8-flash"}, clear=False):
            self.assertEqual(ai_gateway._gemini_model(), "gemini-3.8-flash")

    def test_gemini_request_redacts_common_credentials_and_uses_server_key_header(self):
        class Response:
            status_code = 200
            def json(self):
                return {"candidates": [{"content": {"parts": [{"text": "ঠিক আছে"}]}}]}

        client = AsyncMock()
        client.post = AsyncMock(return_value=Response())
        client.__aenter__.return_value = client
        with patch.dict(os.environ, {"GEMINI_API_KEY": "server-only-test-key"}, clear=False):
            with patch.object(ai_gateway.httpx, "AsyncClient", return_value=client):
                answer, model = asyncio.run(ai_gateway._ask_gemini(
                    "Read-only assistant", "আমার API_KEY: abc123, একটা ম্যাচ যোগ করতে সাহায্য করো"
                ))

        self.assertEqual(answer, "ঠিক আছে")
        self.assertEqual(model, ai_gateway._gemini_model())
        kwargs = client.post.await_args.kwargs
        self.assertEqual(kwargs["headers"]["x-goog-api-key"], "server-only-test-key")
        sent_text = kwargs["json"]["contents"][0]["parts"][0]["text"]
        self.assertIn("REDACTED", sent_text)
        self.assertNotIn("abc123", sent_text)


if __name__ == "__main__":
    unittest.main()

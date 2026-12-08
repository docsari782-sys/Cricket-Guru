"""Tests for the opt-in free Gemini chat provider configuration."""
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


if __name__ == "__main__":
    unittest.main()

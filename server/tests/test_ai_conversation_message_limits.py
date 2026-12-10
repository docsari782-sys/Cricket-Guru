"""Regression tests for bounded AI conversation message sizes."""
import unittest

from pydantic import ValidationError

from app.ai_gateway import AIConversationMessage


class AIConversationMessageLimitTests(unittest.TestCase):
    def test_accepts_research_context_over_previous_2000_character_limit(self):
        message = AIConversationMessage(role="assistant", content="x" * 3000)
        self.assertEqual(len(message.content), 3000)

    def test_rejects_unbounded_message_content(self):
        with self.assertRaises(ValidationError):
            AIConversationMessage(role="assistant", content="x" * 12001)


if __name__ == "__main__":
    unittest.main()

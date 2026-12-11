"""Tests for owner-only persistent AI conversation storage and turns."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from app import ai_conversations, ai_gateway, security


class AIConversationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {
            "CRICKET_GURU_DB_PATH": str(Path(self.temp.name) / "conversations.sqlite3"),
            "CRICKET_GURU_OWNER_TOKEN": "conversation-owner-secret",
        }, clear=False)
        self.env.start()
        security.set_emergency_lock(False)

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_owner_can_create_list_and_read_conversation(self):
        created = ai_conversations.create_conversation("Bearer conversation-owner-secret")
        conversation_id = created["conversation_id"]
        self.assertTrue(conversation_id.startswith("cgchat_"))
        listed = ai_conversations.list_conversations("Bearer conversation-owner-secret")
        self.assertEqual(listed["conversations"][0]["conversation_id"], conversation_id)
        messages = ai_conversations.get_messages(conversation_id, "Bearer conversation-owner-secret")
        self.assertEqual(messages["messages"], [])
        self.assertEqual(listed["retention_days"], 30)

    def test_conversation_endpoints_require_owner(self):
        with self.assertRaises(HTTPException) as denied:
            ai_conversations.create_conversation("Bearer wrong")
        self.assertEqual(denied.exception.status_code, 401)

    def test_turn_persists_user_and_assistant_messages_and_uses_history(self):
        created = ai_conversations.create_conversation("Bearer conversation-owner-secret")
        conversation_id = created["conversation_id"]
        expected = {"ok": True, "reply": "ম্যাচের অবস্থা যাচাই করছি", "intent": "none"}
        with patch.object(ai_gateway, "ai_agent_turn", new=AsyncMock(return_value=expected)) as model:
            result = asyncio.run(ai_conversations.conversation_turn(
                conversation_id,
                ai_conversations.ConversationTurn(message="এখন কয়টি লাইভ ম্যাচ?"),
                "Bearer conversation-owner-secret",
            ))
        self.assertEqual(result["reply"], expected["reply"])
        self.assertEqual(model.await_count, 1)
        messages = ai_conversations.get_messages(conversation_id, "Bearer conversation-owner-secret")
        self.assertEqual([item["role"] for item in messages["messages"]], ["user", "assistant"])
        self.assertEqual(messages["messages"][0]["content"], "এখন কয়টি লাইভ ম্যাচ?")
        self.assertEqual(messages["messages"][1]["content"], expected["reply"])

    def test_retry_after_provider_failure_does_not_duplicate_pending_user_message(self):
        created = ai_conversations.create_conversation("Bearer conversation-owner-secret")
        conversation_id = created["conversation_id"]
        expected = {"ok": True, "reply": "এবার উত্তর তৈরি হয়েছে", "intent": "none"}
        with patch.object(ai_gateway, "ai_agent_turn", new=AsyncMock(side_effect=[
            RuntimeError("provider temporarily unavailable"), expected
        ])) as model:
            with self.assertRaises(RuntimeError):
                asyncio.run(ai_conversations.conversation_turn(
                    conversation_id,
                    ai_conversations.ConversationTurn(message="Provider status দেখাও"),
                    "Bearer conversation-owner-secret",
                ))
            result = asyncio.run(ai_conversations.conversation_turn(
                conversation_id,
                ai_conversations.ConversationTurn(message="Provider status দেখাও"),
                "Bearer conversation-owner-secret",
            ))
        self.assertEqual(result["reply"], expected["reply"])
        self.assertEqual(model.await_count, 2)
        messages = ai_conversations.get_messages(conversation_id, "Bearer conversation-owner-secret")["messages"]
        self.assertEqual([item["role"] for item in messages], ["user", "assistant"])
        self.assertEqual(messages[0]["content"], "Provider status দেখাও")

    def test_owner_can_delete_conversation_and_its_messages(self):
        created = ai_conversations.create_conversation("Bearer conversation-owner-secret")
        conversation_id = created["conversation_id"]
        deleted = ai_conversations.delete_conversation(conversation_id, "Bearer conversation-owner-secret")
        self.assertTrue(deleted["deleted"])
        with self.assertRaises(HTTPException) as missing:
            ai_conversations.get_messages(conversation_id, "Bearer conversation-owner-secret")
        self.assertEqual(missing.exception.status_code, 404)

    def test_unknown_conversation_is_not_created_by_turn(self):
        with self.assertRaises(HTTPException) as missing:
            asyncio.run(ai_conversations.conversation_turn(
                "cgchat_" + "0" * 32,
                ai_conversations.ConversationTurn(message="hello"),
                "Bearer conversation-owner-secret",
            ))
        self.assertEqual(missing.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()

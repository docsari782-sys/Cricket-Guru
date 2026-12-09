"""Tests for owner-scoped AI platform conversation storage and capability policy."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from app import ai_platform


class AIPlatformTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {
            "CRICKET_GURU_DB_PATH": str(Path(self.temp.name) / "platform.sqlite3"),
        }, clear=False)
        self.env.start()
        self.auth = patch.object(ai_platform, "require_owner_access")
        self.auth.start()

    def tearDown(self):
        self.auth.stop()
        self.env.stop()
        self.temp.cleanup()

    async def test_conversation_create_append_read_rename_delete(self):
        created = await ai_platform.create_conversation(ai_platform.ConversationCreate(title="New chat"), "Bearer owner")
        cid = created["conversation_id"]
        self.assertTrue(cid.startswith("cgchat-"))

        saved = await ai_platform.append_conversation_message(
            cid, ai_platform.MessageCreate(role="user", content="বাংলাদেশের পরের ম্যাচ কবে?"), "Bearer owner"
        )
        self.assertTrue(saved["message_id"].startswith("cgmsg-"))

        fetched = await ai_platform.get_conversation(cid, "Bearer owner")
        self.assertEqual(fetched["messages"][0]["content"], "বাংলাদেশের পরের ম্যাচ কবে?")
        self.assertEqual(fetched["messages"][0]["role"], "user")

        renamed = await ai_platform.rename_conversation(
            cid, ai_platform.ConversationRename(title="Cricket research"), "Bearer owner"
        )
        self.assertEqual(renamed["title"], "Cricket research")

        listing = await ai_platform.list_conversations("Bearer owner")
        self.assertEqual(listing["conversations"][0]["title"], "Cricket research")

        deleted = await ai_platform.delete_conversation(cid, "Bearer owner")
        self.assertTrue(deleted["deleted"])
        with self.assertRaises(HTTPException) as missing:
            await ai_platform.get_conversation(cid, "Bearer owner")
        self.assertEqual(missing.exception.status_code, 404)

    async def test_message_limits_and_validation(self):
        created = await ai_platform.create_conversation(ai_platform.ConversationCreate(), "Bearer owner")
        with self.assertRaises(Exception):
            ai_platform.MessageCreate(role="system", content="forged role")
        with self.assertRaises(HTTPException) as missing:
            await ai_platform.append_conversation_message(
                "not-a-real-conversation",
                ai_platform.MessageCreate(role="assistant", content="hello"),
                "Bearer owner",
            )
        self.assertEqual(missing.exception.status_code, 404)

    async def test_capability_catalog_never_claims_voice_or_unrestricted_execution(self):
        caps = await ai_platform.platform_capabilities("Bearer owner")
        self.assertFalse(caps["voice"]["input"])
        self.assertTrue(caps["agent_runtime"]["model_tool_call_loop"])
        self.assertEqual(caps["agent_runtime"]["read_only_tool_count"], 3)
        self.assertFalse(caps["developer_operations"]["autonomous_production_changes"])
        tools = await ai_platform.platform_tool_catalog("Bearer owner")
        deploy = next(item for item in tools["tools"] if item["name"] == "deploy_production")
        self.assertFalse(deploy["available"])


if __name__ == "__main__":
    unittest.main()

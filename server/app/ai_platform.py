"""Owner-scoped persistence and capability registry for Cricket Guru AI.

This module deliberately provides a safe foundation: conversation storage and
an explicit capability catalogue. It does not execute arbitrary model-supplied
code or grant permissions. High-impact operations remain in their existing
owner-confirmed endpoints.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from .database import connect_sqlite
from .security import require_owner_access

router = APIRouter()
MAX_CONVERSATIONS = 100
MAX_MESSAGES_PER_CONVERSATION = 500


def _db() -> sqlite3.Connection:
    path = Path(os.getenv("CRICKET_GURU_DB_PATH", "data/cricket_guru.sqlite3"))
    db = connect_sqlite(path, timeout=10)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS ai_conversations (
      conversation_id TEXT PRIMARY KEY,
      title TEXT NOT NULL DEFAULT 'New chat',
      created_at REAL NOT NULL,
      updated_at REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS ai_conversation_messages (
      message_id TEXT PRIMARY KEY,
      conversation_id TEXT NOT NULL,
      role TEXT NOT NULL CHECK(role IN ('user','assistant')),
      content TEXT NOT NULL,
      created_at REAL NOT NULL,
      FOREIGN KEY(conversation_id) REFERENCES ai_conversations(conversation_id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_ai_conversation_updated
      ON ai_conversations(updated_at DESC);
    CREATE INDEX IF NOT EXISTS idx_ai_messages_conversation
      ON ai_conversation_messages(conversation_id, created_at);
    """)
    db.execute("PRAGMA foreign_keys=ON")
    return db


class ConversationCreate(BaseModel):
    title: str = Field(default="New chat", min_length=1, max_length=120)


class MessageCreate(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=12000)


class ConversationRename(BaseModel):
    title: str = Field(min_length=1, max_length=120)


def _conversation_or_404(db: sqlite3.Connection, conversation_id: str):
    row = db.execute(
        "SELECT conversation_id,title,created_at,updated_at FROM ai_conversations WHERE conversation_id=?",
        (conversation_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return row


@router.get("/v1/ai/platform/capabilities")
async def platform_capabilities(authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    from .fixture_provider import fixture_provider_status
    fixture_status = fixture_provider_status()
    from .source_orchestrator import source_probe_capability
    from .web_search_discovery import web_search_discovery_status
    source_probe = source_probe_capability()
    from .source_page_extractor import source_page_extraction_capability
    page_extraction = source_page_extraction_capability()
    source_research = web_search_discovery_status()
    return {
        "chat": {"persistent_history_api": True, "admin_client_integrated": False, "sse_delivery": True, "token_streaming": False, "safe_markdown_client_required": True},
        "agent_runtime": {
            "catalog_available": True,
            "model_tool_call_loop": True,
            "read_only_tool_count": 7,
            "owner_confirmed_action_proposals": True,
            "owner_confirmed_action_types": ["create_match", "set_match_status", "set_channel_enabled", "stream_source_approve", "stream_source_enable", "stream_source_disable", "stream_priority_set", "match_schedule_set", "bot_start", "bot_stop", "maintenance_on", "maintenance_off", "discovery_accept", "discovery_reject", "discovery_register"],
            "arbitrary_code_execution": False,
            "high_impact_actions_require_owner_confirmation": True,
        },
        "sports_intelligence": {
            "grounded_research": True,
            "live_cricket_adapter": True,
            "fixture_provider_adapter": True,
            "live_football_adapter": True,
            "autonomous_fixture_ingestion": fixture_status["runtime_ready"],
            "fixture_provider_configured": fixture_status["configured"],
            "owner_m3u_playlist_import": True,
            "source_url_syntax_validation": True,
            "manual_hls_health_probe": True,
            "autonomous_candidate_technical_triage": source_probe["automatic"],
            "grounded_sports_operations_snapshot": True,
            "candidate_manifest_and_segment_probe": source_probe["checks_manifest_and_referenced_media"],
            "autonomous_web_source_research": source_research["configured"],
            "source_research_provider": source_research["provider"],
            "source_research_queries_per_match": 3,
            "source_research_results_per_query": 20,
            "source_page_candidate_collection": source_research["configured"],
            "source_page_extraction": page_extraction["automatic"],
            "source_page_extraction_limits": page_extraction,
            "source_research_daily_queries_remaining": max(0, source_research["daily_query_limit"] - source_research["daily_query_count"]),
            "candidate_probe_auto_approval": source_probe["auto_approves"],
            "probe_dns_ip_pinning": True,
            "probe_redirect_following": False,
            "source_activation": False,
            "automatic_stream_fetch": False,
            "broadcast_rights_verification": False,
            "multi_provider_cross_check": False,
        },
        "developer_operations": {
            "read_only_diagnostics": True,
            "isolated_test_workflows": True,
            "autonomous_production_changes": False,
        },
        "voice": {"input": False, "output": False, "reason": "No speech provider is configured in this build."},
    }


@router.get("/v1/ai/platform/tools")
async def platform_tool_catalog(authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    # Descriptions are informational. Each operation is still served by its
    # own authenticated endpoint and its own validation/confirmation policy.
    return {
        "tools": [
            {"name": "inspect_app_health", "risk": "read_only", "scope": "owner_session", "available": True},
            {"name": "inspect_match_monitoring", "risk": "read_only", "scope": "owner_session", "available": True},
            {"name": "inspect_match_catalogue", "risk": "read_only", "scope": "owner_session", "available": True},
            {"name": "inspect_stream_health", "risk": "read_only", "scope": "owner_session", "available": True},
            {"name": "inspect_channel_catalogue", "risk": "read_only", "scope": "owner_session", "available": True},
            {"name": "inspect_match_stream_sources", "risk": "read_only", "scope": "owner_session", "available": True},
            {"name": "inspect_discovery_candidates", "risk": "read_only", "scope": "owner_session", "available": True},
            {"name": "inspect_sports_operations_status", "risk": "read_only", "scope": "owner_session", "available": True},
            {"name": "inspect_fixture_provider_status", "risk": "read_only", "scope": "owner_session", "available": True},
            {"name": "research_live_sports", "risk": "read_only", "scope": "research", "available": False},
            {"name": "propose_match_creation", "risk": "owner_confirmed_write", "scope": "owner_session", "available": True},
            {"name": "propose_match_status_change", "risk": "owner_confirmed_write", "scope": "owner_session", "available": True},
            {"name": "propose_stream_source_action", "risk": "owner_confirmed_write", "scope": "stream_operations", "available": True},
            {"name": "propose_match_schedule_change", "risk": "owner_confirmed_write", "scope": "match_operations", "available": True},
            {"name": "propose_automation_control", "risk": "owner_confirmed_write", "scope": "automation_control", "available": True},
            {"name": "propose_discovery_action", "risk": "owner_confirmed_write", "scope": "source_discovery", "available": True},
            {"name": "review_stream_source", "risk": "owner_confirmed_write", "scope": "sources_review", "available": False},
            {"name": "propose_channel_toggle", "risk": "owner_confirmed_write", "scope": "owner_session", "available": True},
            {"name": "propose_code_change", "risk": "proposal_only", "scope": "change_proposals", "available": False},
            {"name": "deploy_production", "risk": "blocked_without_separate_owner_approval", "scope": "production_deploy", "available": False},
        ],
        "execution_policy": "No arbitrary shell, SQL, filesystem, or unrestricted network tools. Tool execution must be server-validated and audited.",
    }


@router.post("/v1/ai/platform/conversations")
async def create_conversation(body: ConversationCreate, authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    now = time.time()
    conversation_id = "cgchat-" + uuid.uuid4().hex
    with _db() as db:
        count = db.execute("SELECT COUNT(*) FROM ai_conversations").fetchone()[0]
        if count >= MAX_CONVERSATIONS:
            oldest = db.execute(
                "SELECT conversation_id FROM ai_conversations ORDER BY updated_at ASC LIMIT 1"
            ).fetchone()
            if oldest:
                db.execute("DELETE FROM ai_conversations WHERE conversation_id=?", (oldest[0],))
        db.execute(
            "INSERT INTO ai_conversations(conversation_id,title,created_at,updated_at) VALUES(?,?,?,?)",
            (conversation_id, body.title.strip(), now, now),
        )
    return {"conversation_id": conversation_id, "title": body.title.strip(), "created_at": now, "updated_at": now}


@router.get("/v1/ai/platform/conversations")
async def list_conversations(authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    with _db() as db:
        rows = db.execute(
            "SELECT c.conversation_id,c.title,c.created_at,c.updated_at,"
            "(SELECT COUNT(*) FROM ai_conversation_messages m WHERE m.conversation_id=c.conversation_id) AS message_count "
            "FROM ai_conversations c ORDER BY c.updated_at DESC LIMIT ?",
            (MAX_CONVERSATIONS,),
        ).fetchall()
    return {"conversations": [dict(row) for row in rows]}


@router.get("/v1/ai/platform/conversations/{conversation_id}")
async def get_conversation(conversation_id: str, authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    with _db() as db:
        conversation = _conversation_or_404(db, conversation_id)
        messages = db.execute(
            "SELECT message_id,role,content,created_at FROM ai_conversation_messages "
            "WHERE conversation_id=? ORDER BY created_at ASC LIMIT ?",
            (conversation_id, MAX_MESSAGES_PER_CONVERSATION),
        ).fetchall()
    return {"conversation": dict(conversation), "messages": [dict(row) for row in messages]}


@router.post("/v1/ai/platform/conversations/{conversation_id}/messages")
async def append_conversation_message(
    conversation_id: str, body: MessageCreate, authorization: str | None = Header(default=None)
):
    require_owner_access(authorization)
    now = time.time()
    message_id = "cgmsg-" + uuid.uuid4().hex
    with _db() as db:
        _conversation_or_404(db, conversation_id)
        count = db.execute(
            "SELECT COUNT(*) FROM ai_conversation_messages WHERE conversation_id=?", (conversation_id,)
        ).fetchone()[0]
        if count >= MAX_MESSAGES_PER_CONVERSATION:
            raise HTTPException(status_code=409, detail="Conversation message limit reached")
        db.execute(
            "INSERT INTO ai_conversation_messages(message_id,conversation_id,role,content,created_at) VALUES(?,?,?,?,?)",
            (message_id, conversation_id, body.role, body.content.strip(), now),
        )
        db.execute(
            "UPDATE ai_conversations SET updated_at=?,title=CASE WHEN title='New chat' AND ?='user' "
            "THEN substr(?,1,120) ELSE title END WHERE conversation_id=?",
            (now, body.role, body.content.strip(), conversation_id),
        )
    return {"message_id": message_id, "conversation_id": conversation_id, "role": body.role, "created_at": now}


@router.patch("/v1/ai/platform/conversations/{conversation_id}")
async def rename_conversation(
    conversation_id: str, body: ConversationRename, authorization: str | None = Header(default=None)
):
    require_owner_access(authorization)
    with _db() as db:
        _conversation_or_404(db, conversation_id)
        db.execute(
            "UPDATE ai_conversations SET title=?,updated_at=? WHERE conversation_id=?",
            (body.title.strip(), time.time(), conversation_id),
        )
    return {"conversation_id": conversation_id, "title": body.title.strip()}


@router.delete("/v1/ai/platform/conversations/{conversation_id}")
async def delete_conversation(conversation_id: str, authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    with _db() as db:
        _conversation_or_404(db, conversation_id)
        db.execute("DELETE FROM ai_conversations WHERE conversation_id=?", (conversation_id,))
    return {"deleted": True, "conversation_id": conversation_id}

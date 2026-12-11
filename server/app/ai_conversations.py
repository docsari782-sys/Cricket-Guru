"""Owner-only persistent AI conversations with bounded SSE delivery."""
from __future__ import annotations

import json
import time
import uuid
from typing import Any

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import ai_gateway
from .security import require_owner_access

router = APIRouter()
RETENTION_SECONDS = 30 * 24 * 60 * 60
MAX_CONVERSATIONS = 100
MAX_MESSAGES = 500


class ConversationTurn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


def _ensure_schema(db) -> None:
    db.execute("""
        CREATE TABLE IF NOT EXISTS ai_conversations (
          conversation_id TEXT PRIMARY KEY,
          title TEXT NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS ai_conversation_messages (
          message_id TEXT PRIMARY KEY,
          conversation_id TEXT NOT NULL REFERENCES ai_conversations(conversation_id) ON DELETE CASCADE,
          role TEXT NOT NULL CHECK(role IN ('user','assistant')),
          content TEXT NOT NULL CHECK(length(content) BETWEEN 1 AND 2000),
          created_at REAL NOT NULL
        )
    """)
    db.execute("CREATE INDEX IF NOT EXISTS idx_ai_conversation_messages_order ON ai_conversation_messages(conversation_id, created_at, message_id)")
    db.execute("DELETE FROM ai_conversations WHERE updated_at < ?", (time.time() - RETENTION_SECONDS,))


def _conversation(db, conversation_id: str):
    row = db.execute("SELECT conversation_id,title,created_at,updated_at FROM ai_conversations WHERE conversation_id=?", (conversation_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return dict(row)


@router.post("/v1/ai/conversations")
def create_conversation(authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    now = time.time()
    conversation_id = "cgchat_" + uuid.uuid4().hex
    with ai_gateway._db() as db:
        _ensure_schema(db)
        count = db.execute("SELECT COUNT(*) FROM ai_conversations").fetchone()[0]
        if count >= MAX_CONVERSATIONS:
            raise HTTPException(status_code=409, detail="Conversation limit reached; delete an old conversation first")
        db.execute("INSERT INTO ai_conversations(conversation_id,title,created_at,updated_at) VALUES(?,?,?,?)",
                   (conversation_id, "নতুন কথোপকথন", now, now))
    return {"ok": True, "conversation_id": conversation_id, "created_at": now}


@router.get("/v1/ai/conversations")
def list_conversations(authorization: str | None = Header(default=None), limit: int = 30):
    require_owner_access(authorization)
    limit = max(1, min(limit, 100))
    with ai_gateway._db() as db:
        _ensure_schema(db)
        rows = db.execute("SELECT conversation_id,title,created_at,updated_at FROM ai_conversations ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
    return {"ok": True, "conversations": [dict(row) for row in rows], "retention_days": 30}


@router.get("/v1/ai/conversations/{conversation_id}/messages")
def get_messages(conversation_id: str, authorization: str | None = Header(default=None), limit: int = 100):
    require_owner_access(authorization)
    limit = max(1, min(limit, 200))
    with ai_gateway._db() as db:
        _ensure_schema(db)
        _conversation(db, conversation_id)
        rows = db.execute(
            "SELECT message_id,role,content,created_at FROM ai_conversation_messages WHERE conversation_id=? ORDER BY created_at DESC,message_id DESC LIMIT ?",
            (conversation_id, limit),
        ).fetchall()
    return {"ok": True, "messages": [dict(row) for row in reversed(rows)]}


@router.delete("/v1/ai/conversations/{conversation_id}")
def delete_conversation(conversation_id: str, authorization: str | None = Header(default=None)):
    require_owner_access(authorization)
    with ai_gateway._db() as db:
        _ensure_schema(db)
        _conversation(db, conversation_id)
        db.execute("DELETE FROM ai_conversations WHERE conversation_id=?", (conversation_id,))
    return {"ok": True, "deleted": True, "conversation_id": conversation_id}


async def _run_turn(conversation_id: str, message: str, authorization: str | None) -> dict[str, Any]:
    require_owner_access(authorization)
    with ai_gateway._db() as db:
        _ensure_schema(db)
        conversation = _conversation(db, conversation_id)
        count = db.execute("SELECT COUNT(*) FROM ai_conversation_messages WHERE conversation_id=?", (conversation_id,)).fetchone()[0]
        if count >= MAX_MESSAGES:
            raise HTTPException(status_code=409, detail="Conversation message limit reached; start a new conversation")
        rows = db.execute(
            "SELECT role,content FROM ai_conversation_messages WHERE conversation_id=? ORDER BY created_at DESC,message_id DESC LIMIT 16",
            (conversation_id,),
        ).fetchall()
        history = [{"role": row["role"], "content": row["content"]} for row in reversed(rows)]
        # If the previous request failed after storing the user message, retry that
        # pending turn instead of inserting the same user message a second time.
        pending_retry = bool(
            history and history[-1]["role"] == "user"
            and history[-1]["content"] == message
        )
        if not pending_retry:
            db.execute("INSERT INTO ai_conversation_messages(message_id,conversation_id,role,content,created_at) VALUES(?,?,?,?,?)",
                       (uuid.uuid4().hex, conversation_id, "user", message, time.time()))
            history.append({"role": "user", "content": message})
    request = ai_gateway.AIAgentTurnRequest(messages=history)
    try:
        result = await ai_gateway.ai_agent_turn(request, authorization)
    except Exception:
        # Failed turns remain visible as user messages so the owner can retry.
        raise
    answer = str(result.get("reply") or "").strip()[:2000]
    if not answer:
        raise HTTPException(status_code=502, detail="AI returned an empty reply")
    now = time.time()
    with ai_gateway._db() as db:
        _ensure_schema(db)
        _conversation(db, conversation_id)
        db.execute("INSERT INTO ai_conversation_messages(message_id,conversation_id,role,content,created_at) VALUES(?,?,?,?,?)",
                   (uuid.uuid4().hex, conversation_id, "assistant", answer, now))
        if conversation["title"] == "নতুন কথোপকথন":
            title = message.strip().replace("\n", " ")[:72] or "নতুন কথোপকথন"
        else:
            title = conversation["title"]
        db.execute("UPDATE ai_conversations SET title=?,updated_at=? WHERE conversation_id=?", (title, now, conversation_id))
    return result


@router.post("/v1/ai/conversations/{conversation_id}/turn")
async def conversation_turn(conversation_id: str, body: ConversationTurn, authorization: str | None = Header(default=None)):
    result = await _run_turn(conversation_id, body.message, authorization)
    return {"ok": True, "conversation_id": conversation_id, **result}


@router.post("/v1/ai/conversations/{conversation_id}/turn/stream")
async def conversation_turn_stream(conversation_id: str, body: ConversationTurn, authorization: str | None = Header(default=None)):
    # The provider response is currently buffered by the existing AI gateway.
    # SSE frames are emitted after completion; this is not token-level provider streaming.
    result = await _run_turn(conversation_id, body.message, authorization)
    payload = json.dumps({"type": "message", "conversation_id": conversation_id, "result": result}, ensure_ascii=False)
    async def events():
        yield "event: message\ndata: " + payload + "\n\n"
        yield "event: done\ndata: " + json.dumps({"ok": True}) + "\n\n"
    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

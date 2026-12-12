"""Provider-neutral operational tools for Owner-authenticated Cricket Guru actions."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException


TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "inspect_match_monitoring",
            "description": "Inspect Cricket Guru's current match counts, live/upcoming match freshness and worker health. Read-only; no stream URLs or credentials.",
            "parameters": {
                "type": "object",
                "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 30}},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_app_health",
            "description": "Run a read-only Cricket Guru system health check: API process, background worker heartbeat, database integrity and match counts, automation/provider configuration and recent sync health. Use whenever the Owner asks whether the app/system/server is working, asks for diagnostics, or says the AI cannot inspect the app. Never expose secrets, tokens, stream URLs or personal data.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_ai_provider_status",
            "description": "Inspect every configured AI provider, its chat/search/function-calling capabilities, provider order, failover and paid-fallback gates. Owner-only and secret-free; this reports configuration, not a live credential test.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_external_api_status",
            "description": "Inspect safe configuration status for external integrations used by Cricket Guru: AI providers, Serper primary, Tavily backup and Brave final web-search fallback, Live Cricket score provider, API-Football, Telegram and Firebase. Never returns credentials. Reports configured/last-known status, not a guaranteed live connectivity test.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_match_catalogue",
            "description": "List exact match records from Cricket Guru. Read-only; never includes stream URLs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {"type": ["string", "null"], "enum": ["upcoming", "live", "finished", None]},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                    "offset": {"type": "integer", "minimum": 0, "maximum": 500},
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_fixture_discovery_sources",
            "description": "Read-only cricket fixture discovery. Check legacy structured sources, then always cross-check through live web search prioritizing ICC and the relevant national cricket board's official fixtures/schedule pages: Cricket South Africa, Bangladesh Cricket Board/TigerCricket, BCCI, ECB, Cricket Australia, Pakistan Cricket Board, New Zealand Cricket, Sri Lanka Cricket, Cricket West Indies, Afghanistan Cricket Board, Cricket Ireland and Zimbabwe Cricket. Use established publishers such as ESPNcricinfo only as secondary corroboration. If structured sources return no rows or access errors, do not conclude that no fixtures exist; use official-web search and report source errors transparently. Never infer timezone or import a fixture from an unverified source. Never writes to the match database.",
            "parameters": {"type": "object", "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 50}
            }, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_match_creation",
            "description": "Create a new match immediately in the authenticated Owner session. Validate all fields and verify the saved match before reporting success.",
            "parameters": {"type": "object", "properties": {
                "title": {"type": "string", "minLength": 1, "maxLength": 240},
                "sport": {"type": "string", "minLength": 1, "maxLength": 80},
                "status": {"type": "string", "enum": ["upcoming", "live", "finished"]},
                "scheduled_at": {"type": ["string", "null"]},
                "finished_at": {"type": ["string", "null"]}
            }, "required": ["title", "sport", "status"], "additionalProperties": False}
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_match_status_change",
            "description": "Change one exact match ID immediately in the authenticated Owner session. Only upcoming-to-live and live-to-finished are allowed; verify the saved status.",
            "parameters": {"type": "object", "properties": {
                "match_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "target_status": {"type": "string", "enum": ["live", "finished"]}
            }, "required": ["match_id", "target_status"], "additionalProperties": False}
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_channel_catalogue",
            "description": "List channel IDs, names, countries, categories, enabled state and aggregate health. Never return stream URLs or headers.",
            "parameters": {"type": "object", "properties": {
                "search": {"type": ["string", "null"], "maxLength": 80},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50}
            }, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_match_stream_sources",
            "description": "List stream source IDs and safe operational status for one exact match ID. Never return URLs, tokens or headers.",
            "parameters": {"type": "object", "properties": {
                "match_id": {"type": "string", "minLength": 1, "maxLength": 160}
            }, "required": ["match_id"], "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_discovery_candidates",
            "description": "List pending/accepted/rejected discovered source candidate IDs and safe metadata for owner review. Never return raw source URLs.",
            "parameters": {"type": "object", "properties": {
                "status": {"type": "string", "enum": ["pending", "accepted", "rejected", "all"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50}
            }, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_stream_health",
            "description": "Inspect enabled live-match stream source health by status counts only. Never return stream URLs, credentials, or private viewer data.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_stream_source_action",
            "description": "Manage one exact stream source. Priority changes and disabling execute immediately in the authenticated Owner session; approval/enabling remain Owner-confirmed.",
            "parameters": {"type": "object", "properties": {
                "action": {"type": "string", "enum": ["stream_source_approve", "stream_source_enable", "stream_source_disable", "stream_priority_set"]},
                "match_id": {"type": "string", "minLength": 1, "maxLength": 160},
                "source_id": {"type": "string", "minLength": 1, "maxLength": 160},
                "target_priority": {"type": ["integer", "null"], "minimum": 0, "maximum": 100000},
                "reason": {"type": "string", "minLength": 5, "maxLength": 500}
            }, "required": ["action", "match_id", "source_id", "reason"], "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_match_schedule_change",
            "description": "Apply a timezone-aware ISO-8601 schedule change immediately in the authenticated Owner session.",
            "parameters": {"type": "object", "properties": {
                "match_id": {"type": "string", "minLength": 1, "maxLength": 160},
                "scheduled_at": {"type": "string", "minLength": 20, "maxLength": 64},
                "reason": {"type": "string", "minLength": 5, "maxLength": 500}
            }, "required": ["match_id", "scheduled_at", "reason"], "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_automation_control",
            "description": "Apply explicitly requested bot start/stop or maintenance mode changes immediately in the authenticated Owner session.",
            "parameters": {"type": "object", "properties": {
                "action": {"type": "string", "enum": ["bot_start", "bot_stop", "maintenance_on", "maintenance_off"]},
                "reason": {"type": "string", "minLength": 5, "maxLength": 500}
            }, "required": ["action", "reason"], "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_discovery_action",
            "description": "Accept/reject one exact discovery candidate immediately. Registering/publishing a source still requires separate Owner approval.",
            "parameters": {"type": "object", "properties": {
                "action": {"type": "string", "enum": ["discovery_accept", "discovery_reject", "discovery_register"]},
                "discovery_id": {"type": "string", "minLength": 32, "maxLength": 32},
                "reason": {"type": "string", "minLength": 5, "maxLength": 500}
            }, "required": ["action", "discovery_id", "reason"], "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_match_auto_live",
            "description": "Enable or disable scheduled Auto Live for one exact Upcoming match ID. Enabling requires a scheduled kickoff; the server will transition it around one minute before kickoff only if a freshly checked, approved, enabled, healthy Live source exists. This is reversible and Owner-authenticated.",
            "parameters": {"type": "object", "properties": {
                "match_id": {"type": "string", "minLength": 1, "maxLength": 160},
                "enabled": {"type": "boolean"}
            }, "required": ["match_id", "enabled"], "additionalProperties": False}
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_channel_toggle",
            "description": "Enable or disable one exact channel immediately in the authenticated Owner session. Never changes stream URLs or credentials.",
            "parameters": {"type": "object", "properties": {
                "channel_id": {"type": "string", "minLength": 1, "maxLength": 120},
                "enabled": {"type": "boolean"}
            }, "required": ["channel_id", "enabled"], "additionalProperties": False}
        },
    },
]


def _safe_json_status(value: str | None) -> dict[str, Any]:
    if not value:
        return {"configured": False, "status": "not_recorded"}
    try:
        data = __import__("json").loads(value)
        if not isinstance(data, dict):
            return {"configured": True, "status": "invalid_record"}
        allowed = ("enabled", "health", "checked", "accepted", "updated", "changed",
                   "rejected", "last_attempt_at", "failures", "error")
        return {key: data[key] for key in allowed if key in data}
    except (TypeError, ValueError):
        return {"configured": True, "status": "invalid_record"}


def execute_read_tool(name: str, arguments: dict[str, Any], authorization: str | None = None) -> dict[str, Any]:
    """Execute one strictly allow-listed, bounded, read-only operational tool."""
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be an object")
    if name == "inspect_ai_provider_status":
        if arguments:
            raise ValueError("inspect_ai_provider_status takes no arguments")
        from .ai_gateway import ai_provider_status
        return {"tool": name, **ai_provider_status(authorization)}
    if name == "inspect_external_api_status":
        if arguments:
            raise ValueError("inspect_external_api_status takes no arguments")
        import os
        from pathlib import Path
        from urllib.parse import urlsplit
        from . import main as app_main
        from .ai_gateway import ai_provider_status
        from .provider_config import load_provider_config
        from .telegram import telegram_status
        from .web_search_discovery import web_search_discovery_status

        search_status = web_search_discovery_status()
        result: dict[str, Any] = {
            "tool": name,
            "read_only": True,
            "secrets_included": False,
            "ai_providers": ai_provider_status(authorization),
            "web_search": search_status,
            "brave_search": search_status,  # Backward-compatible status alias.
            "api_football": {
                "configured": bool(os.getenv("CRICKET_GURU_API_FOOTBALL_KEY", "").strip()),
                "connection_test": "not_performed",
            },
            "telegram": telegram_status(),
            "firebase": {
                "service_account_configured": bool(
                    os.getenv("CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
                ),
                "project_id_configured": bool(
                    os.getenv("CRICKET_GURU_FIREBASE_PROJECT_ID", "").strip()
                ),
                "connection_test": "not_performed",
            },
            "additional_sports_api_credentials": {
                "cricket_database": {
                    "key_present": bool(os.getenv("CRICKET_GURU_CRICKET_DATABASE_API_KEY", "").strip()),
                    "active_ai_adapter": False,
                },
                "sportstats": {
                    "key_present": bool(os.getenv("CRICKET_GURU_SPORTSTATS_API_KEY", "").strip()),
                    "active_ai_adapter": False,
                },
            },
        }
        db_path = Path(os.getenv("CRICKET_GURU_DB_PATH", str(app_main.DB_PATH)))
        try:
            live_config = load_provider_config(str(db_path))
            provider_url = str(live_config.get("url") or "")
            result["live_cricket_score_provider"] = {
                "configured": bool(provider_url and live_config.get("token_configured")),
                "enabled": bool(live_config.get("enabled")),
                "token_configured": bool(live_config.get("token_configured")),
                "endpoint_host": urlsplit(provider_url).hostname if provider_url else None,
                "connection_test": "not_performed",
            }
        except Exception as exc:
            result["live_cricket_score_provider"] = {
                "configured": False,
                "status": "configuration_unavailable",
                "error_type": type(exc).__name__,
                "connection_test": "not_performed",
            }
        result["secrets_exposed"] = False
        return result
    if name == "inspect_fixture_discovery_sources":
        if set(arguments) - {"limit"}:
            raise ValueError("Unsupported fixture discovery argument")
        limit = arguments.get("limit", 20)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
            raise ValueError("limit must be an integer from 1 to 50")
        from .fixture_provider import preview_fixture_sources
        result = preview_fixture_sources(limit=limit)
        result["tool"] = name
        return result
    if name == "inspect_app_health":
        if arguments:
            raise ValueError("inspect_app_health takes no arguments")
        from . import main as app_main
        from .database import connect_sqlite
        from pathlib import Path
        import os, json, time
        path = Path(os.getenv("CRICKET_GURU_DB_PATH", str(app_main.DB_PATH)))
        result: dict[str, Any] = {
            "tool": name, "read_only": True, "secrets_included": False,
            "checked_at": app_main.utc_now(),
        }
        try:
            worker = app_main.worker_health_snapshot()
            result["api"] = {"process": "running", "service_health": "ok"}
            result["worker"] = {
                "health": worker.get("health"),
                "running": bool(app_main.WORKER_STATE.get("running")),
                "cycle_count": int(app_main.WORKER_STATE.get("cycle_count", 0)),
                "heartbeat_at": app_main.WORKER_STATE.get("heartbeat_at"),
                "last_cycle_at": app_main.WORKER_STATE.get("last_cycle_at"),
                "current_phase": app_main.WORKER_STATE.get("current_phase"),
                "last_error_present": bool(app_main.WORKER_STATE.get("last_error")),
            }
            if path.exists():
                with connect_sqlite(path, timeout=8) as db:
                    integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
                    counts = {str(row["status"]): int(row["total"]) for row in db.execute(
                        "SELECT status,COUNT(*) AS total FROM matches GROUP BY status"
                    ).fetchall()}
                    settings = {str(row["key"]): str(row["value"]) for row in db.execute(
                        "SELECT key,value FROM settings WHERE key IN "
                        "('bot_enabled','maintenance_mode','match_status_automation_enabled',"
                        "'match_status_sync_status','live_score_provider_sync_status')"
                    ).fetchall()}
                result["database"] = {"available": True, "integrity": integrity, "match_counts": counts}
                result["automation"] = {
                    "bot_enabled": settings.get("bot_enabled") == "1",
                    "maintenance_mode": settings.get("maintenance_mode") == "1",
                    "match_status_automation_enabled": settings.get("match_status_automation_enabled") == "1",
                    "match_status_sync": _safe_json_status(settings.get("match_status_sync_status")),
                    "live_score_sync": _safe_json_status(settings.get("live_score_provider_sync_status")),
                }
            else:
                result["database"] = {"available": False, "integrity": "not_checked"}
                result["automation"] = {"configuration": "database_unavailable"}
            result["overall"] = "healthy" if (
                result["database"].get("integrity") == "ok"
                and result["worker"].get("health") == "healthy"
            ) else "degraded"
        except Exception as exc:
            result["overall"] = "diagnostic_error"
            result["diagnostic_error"] = type(exc).__name__
        return result
    if name == "inspect_match_monitoring":
        if set(arguments) - {"limit"}:
            raise ValueError("Unsupported monitoring argument")
        limit = arguments.get("limit", 20)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 30:
            raise ValueError("limit must be an integer from 1 to 30")
        from .ai_gateway import _build_match_monitoring_context
        snapshot = _build_match_monitoring_context(limit=limit)
        return {"tool": name, "read_only": True, "data": snapshot}
    if name == "inspect_channel_catalogue":
        if set(arguments) - {"search", "limit"}:
            raise ValueError("Unsupported channel catalogue argument")
        search = arguments.get("search")
        if search is not None and (not isinstance(search, str) or len(search) > 80):
            raise ValueError("search must be a string of at most 80 characters")
        limit = arguments.get("limit", 30)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
            raise ValueError("limit must be an integer from 1 to 50")
        from . import channels
        channels.ensure_schema()
        with channels.db_connect() as db:
            if search:
                term = "%" + search + "%"
                rows = db.execute("""
                    SELECT channel_id,name,country,category,enabled
                    FROM channels WHERE name LIKE ? OR country LIKE ? OR category LIKE ?
                    ORDER BY country,category,name LIMIT ?
                """, (term, term, term, limit)).fetchall()
            else:
                rows = db.execute("""
                    SELECT channel_id,name,country,category,enabled FROM channels
                    ORDER BY country,category,name LIMIT ?
                """, (limit,)).fetchall()
        return {"tool": name, "read_only": True, "channels": [
            {"channel_id": row["channel_id"], "name": row["name"], "country": row["country"],
             "category": row["category"], "enabled": bool(row["enabled"])} for row in rows
        ], "stream_urls_included": False}
    if name == "inspect_match_stream_sources":
        if set(arguments) != {"match_id"}:
            raise ValueError("An exact match_id is required")
        match_id = arguments.get("match_id")
        if not isinstance(match_id, str) or not match_id.strip() or len(match_id) > 160:
            raise ValueError("Invalid match_id")
        from .streams import db_connect
        with db_connect() as db:
            rows = db.execute("""
                SELECT source_id,label,priority,approved,enabled,health,checked_at,
                       consecutive_failures,last_error
                FROM stream_sources WHERE match_id=? ORDER BY priority,source_id LIMIT 50
            """, (match_id.strip(),)).fetchall()
        safe_fields = ("source_id", "label", "priority", "health", "checked_at",
                       "consecutive_failures", "last_error")
        safe_sources = []
        for row in rows:
            item = {key: row[key] for key in safe_fields if key in row.keys()}
            item["approved"] = bool(row["approved"])
            item["enabled"] = bool(row["enabled"])
            safe_sources.append(item)
        return {"tool": name, "read_only": True, "match_id": match_id.strip(),
                "sources": safe_sources, "stream_urls_included": False}
    if name == "inspect_discovery_candidates":
        if set(arguments) - {"status", "limit"}:
            raise ValueError("Unsupported discovery argument")
        status = arguments.get("status", "pending")
        limit = arguments.get("limit", 30)
        if status not in {"pending", "accepted", "rejected", "all"}:
            raise ValueError("Invalid discovery status")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
            raise ValueError("limit must be an integer from 1 to 50")
        from . import discovery
        discovery.ensure_schema()
        with discovery.db_connect() as db:
            if status == "all":
                rows = db.execute("""
                    SELECT discovery_id,match_id,label,source_country,quality,discovery_method,
                           status,submitted_at,reviewed_at,review_note,registered_source_id
                    FROM discovered_stream_sources ORDER BY submitted_at DESC LIMIT ?
                """, (limit,)).fetchall()
            else:
                rows = db.execute("""
                    SELECT discovery_id,match_id,label,source_country,quality,discovery_method,
                           status,submitted_at,reviewed_at,review_note,registered_source_id
                    FROM discovered_stream_sources WHERE status=? ORDER BY submitted_at DESC LIMIT ?
                """, (status, limit)).fetchall()
        return {"tool": name, "read_only": True, "candidates": [dict(row) for row in rows],
                "raw_urls_included": False}
    if name == "inspect_stream_health":
        if arguments:
            raise ValueError("inspect_stream_health takes no arguments")
        from .streams import db_connect
        with db_connect() as db:
            rows = db.execute("""
                SELECT s.health, COUNT(*) AS total
                FROM stream_sources s JOIN matches m ON m.id=s.match_id
                WHERE m.status='live' AND s.enabled=1
                GROUP BY s.health
            """).fetchall()
            latest = db.execute("""
                SELECT MAX(s.checked_at) AS latest_checked_at
                FROM stream_sources s JOIN matches m ON m.id=s.match_id
                WHERE m.status='live' AND s.enabled=1
            """).fetchone()
        counts = {str(row["health"] or "unknown"): int(row["total"]) for row in rows}
        return {"tool": name, "read_only": True, "live_enabled_sources": sum(counts.values()),
                "health_counts": counts, "latest_check_at": latest["latest_checked_at"] if latest else None,
                "stream_urls_included": False}
    if name == "inspect_match_catalogue":
        if set(arguments) - {"status", "limit", "offset"}:
            raise ValueError("Unsupported catalogue argument")
        status = arguments.get("status")
        if status is not None and status not in {"upcoming", "live", "finished"}:
            raise ValueError("Invalid match status")
        limit = arguments.get("limit", 20)
        offset = arguments.get("offset", 0)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
            raise ValueError("limit must be an integer from 1 to 50")
        if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= 500:
            raise ValueError("offset must be an integer from 0 to 500")
        from . import main as app_main
        result = app_main.viewer_matches(limit=limit, status=status, offset=offset)
        matches = result.get("matches", [])
        safe = []
        for item in matches:
            safe.append({key: item.get(key) for key in (
                "id", "title", "sport", "status", "scheduled_at", "finished_at", "updated_at"
            )})
        return {
            "tool": name, "read_only": True,
            "matches": safe, "pagination": result.get("pagination", {}),
            "stream_urls_included": False,
        }
    raise HTTPException(status_code=400, detail="Tool is not in the read-only allow-list")



def execute_agent_tool(name: str, arguments: dict[str, Any], authorization: str | None = None) -> dict[str, Any]:
    """Dispatch a typed tool. Routine owner-requested match/channel actions execute and verify immediately; sensitive actions remain approval-gated."""
    if name in {"inspect_app_health", "inspect_ai_provider_status", "inspect_external_api_status", "inspect_match_monitoring", "inspect_match_catalogue", "inspect_stream_health", "inspect_channel_catalogue", "inspect_match_stream_sources", "inspect_discovery_candidates", "inspect_fixture_discovery_sources"}:
        return execute_read_tool(name, arguments, authorization)
    mapping = {
        "propose_match_creation": "create_match",
        "propose_match_status_change": "set_match_status",
        "propose_channel_toggle": "set_channel_enabled",
    }
    if name == "propose_match_auto_live":
        if set(arguments) != {"match_id", "enabled"} or not isinstance(arguments["enabled"], bool):
            raise ValueError("match_id and enabled are required")
        from .security import require_owner_access
        require_owner_access(authorization)
        from .streams import ensure_match_auto_live_schema
        match_id = str(arguments["match_id"]).strip()
        if not match_id or len(match_id) > 160:
            raise ValueError("Invalid exact match ID")
        from .main import connect, utc_now
        with connect() as db:
            match = db.execute(
                "SELECT status,scheduled_at FROM matches WHERE id=?", (match_id,)
            ).fetchone()
            if match is None:
                raise HTTPException(status_code=404, detail="Match not found")
            if arguments["enabled"] and (match["status"] != "upcoming" or not match["scheduled_at"]):
                raise HTTPException(status_code=409, detail="Auto Live requires a scheduled Upcoming match")
            ensure_match_auto_live_schema(db)
            db.execute("""
                INSERT INTO match_auto_live(match_id,enabled,updated_at,last_error)
                VALUES(?,?,?,'')
                ON CONFLICT(match_id) DO UPDATE SET enabled=excluded.enabled,
                  updated_at=excluded.updated_at,last_error=''
            """, (match_id, int(arguments["enabled"]), utc_now()))
        return {"tool": name, "match_id": match_id, "enabled": arguments["enabled"], "write_executed": True}

    if name in {"propose_stream_source_action", "propose_match_schedule_change",
                "propose_automation_control", "propose_discovery_action"}:
        from . import approvals
        from .approvals import ActionProposal
        if not isinstance(arguments, dict):
            raise ValueError("Tool arguments must be an object")
        if name == "propose_stream_source_action":
            allowed = {"action", "match_id", "source_id", "target_priority", "reason"}
            if set(arguments) - allowed:
                raise ValueError("Unsupported stream action fields")
            body = ActionProposal(action=arguments.get("action"), match_id=arguments.get("match_id"),
                                  source_id=arguments.get("source_id"),
                                  target_priority=arguments.get("target_priority"),
                                  reason=arguments.get("reason", "AI-proposed stream source action"))
        elif name == "propose_match_schedule_change":
            if set(arguments) != {"match_id", "scheduled_at", "reason"}:
                raise ValueError("match_id, scheduled_at and reason are required")
            body = ActionProposal(action="match_schedule_set", match_id=arguments["match_id"],
                                  target_value=arguments["scheduled_at"], reason=arguments["reason"])
        elif name == "propose_automation_control":
            if set(arguments) != {"action", "reason"}:
                raise ValueError("action and reason are required")
            body = ActionProposal(action=arguments["action"], reason=arguments["reason"])
        else:
            if set(arguments) != {"action", "discovery_id", "reason"}:
                raise ValueError("action, discovery_id and reason are required")
            body = ActionProposal(action=arguments["action"], discovery_id=arguments["discovery_id"],
                                  reason=arguments["reason"])
        proposal = approvals.propose_action(body, authorization)
        # Execute reversible, explicitly requested Owner operations directly
        # in this authenticated session. Keep source publication/activation and
        # registration behind a separate review because they can expose media.
        autonomous_actions = {
            "stream_priority_set", "stream_source_disable", "match_schedule_set",
            "bot_start", "bot_stop", "maintenance_on", "maintenance_off",
            "discovery_accept", "discovery_reject",
        }
        if body.action in autonomous_actions:
            executed = approvals.approve_action(
                proposal["action_id"],
                approvals.ActionApproval(confirmation=proposal["confirmation"]),
                authorization,
            )
            return {
                "tool": name, "action_id": proposal["action_id"],
                "write_executed": bool(executed.get("status") == "executed"),
                "requires_owner_confirmation": False,
                "result": executed,
            }
        return {"tool": name, "proposal": proposal, "write_executed": False,
                "requires_owner_confirmation": True}
    if name not in mapping:
        raise HTTPException(status_code=400, detail="Tool is not in the agent allow-list")
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be an object")
    # The Agent Turn endpoint is Owner-authenticated. A tool call made within
    # that session is the Owner's explicit instruction for this exact action.
    # Reuse the existing validation, one-time action record, execution and
    # post-write verification path rather than creating a dead-end proposal.
    from .ai_action_approvals import (
        ActionReview, create_action_request, review_action_request,
    )
    action = create_action_request(mapping[name], arguments)
    executed = review_action_request(
        action["action_id"],
        ActionReview(decision="approve", confirmation=action["confirmation_phrase"]),
        authorization,
    )
    return {
        "tool": name, "action_id": action["action_id"],
        "write_executed": bool(executed.get("executed")),
        "requires_owner_confirmation": False,
        "result": executed.get("result"),
        "status": executed.get("status"),
    }

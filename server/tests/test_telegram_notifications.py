"""Unit tests for Telegram notification configuration and delivery."""
import asyncio
from datetime import datetime, timedelta, timezone
import os
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import HTTPException

from app import channels, main, telegram


class TelegramNotificationTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {}, clear=True)
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_status_never_exposes_secrets(self):
        os.environ["CRICKET_GURU_TELEGRAM_BOT_TOKEN"] = "secret-token-value"
        os.environ["CRICKET_GURU_TELEGRAM_CHAT_ID"] = "private-chat-id"
        status = telegram.telegram_status()
        self.assertTrue(status["configured"])
        self.assertTrue(status["enabled"])
        self.assertNotIn("secret-token-value", str(status))
        self.assertNotIn("private-chat-id", str(status))

    def test_send_is_skipped_when_not_configured(self):
        result = telegram.send_telegram_message("test")
        self.assertFalse(result["sent"])
        self.assertEqual(result["reason"], "telegram_not_configured")

    def test_send_is_skipped_when_disabled(self):
        os.environ["CRICKET_GURU_TELEGRAM_BOT_TOKEN"] = "token"
        os.environ["CRICKET_GURU_TELEGRAM_CHAT_ID"] = "chat"
        os.environ["CRICKET_GURU_TELEGRAM_ENABLED"] = "0"
        result = telegram.send_telegram_message("test")
        self.assertEqual(result["reason"], "telegram_disabled")

    def test_send_uses_telegram_api_and_returns_message_id(self):
        os.environ["CRICKET_GURU_TELEGRAM_BOT_TOKEN"] = "test-token"
        os.environ["CRICKET_GURU_TELEGRAM_CHAT_ID"] = "test-chat"
        response = Mock(status_code=200)
        response.json.return_value = {"ok": True, "result": {"message_id": 42}}
        client = Mock()
        client.__enter__ = Mock(return_value=client)
        client.__exit__ = Mock(return_value=False)
        client.post.return_value = response
        with patch("app.telegram.httpx.Client", return_value=client):
            result = telegram.send_telegram_message("safe test")
        self.assertTrue(result["sent"])
        self.assertEqual(result["message_id"], 42)
        args, kwargs = client.post.call_args
        self.assertIn("bottest-token/sendMessage", args[0])
        self.assertEqual(kwargs["json"]["chat_id"], "test-chat")

    def test_message_escapes_untrusted_match_and_source_fields(self):
        message = telegram.build_reliability_alert_message({
            "severity": "critical",
            "title": "<script>alert(1)</script>",
            "match_id": "match<&>",
            "source_id": "src<&>",
            "details": {"message": "bad <html>"},
            "recommendations": [{"label": "backup <1>"}],
        })
        self.assertNotIn("<script>", message)
        self.assertIn("&lt;script&gt;", message)
        self.assertIn("match&lt;&amp;&gt;", message)

    def test_only_one_numeric_telegram_owner_is_accepted(self):
        os.environ["CRICKET_GURU_TELEGRAM_ALLOWED_USER_IDS"] = "12345,67890"
        self.assertEqual(telegram._allowed_user_ids(), set())
        os.environ["CRICKET_GURU_TELEGRAM_OWNER_USER_ID"] = "12345"
        self.assertEqual(telegram._allowed_user_ids(), {"12345"})
        os.environ["CRICKET_GURU_TELEGRAM_OWNER_USER_ID"] = "not-a-number"
        self.assertEqual(telegram._allowed_user_ids(), set())

    def test_commands_are_disabled_without_explicit_user_allowlist(self):
        os.environ["CRICKET_GURU_TELEGRAM_BOT_TOKEN"] = "token"
        os.environ["CRICKET_GURU_TELEGRAM_CHAT_ID"] = "chat"
        status = telegram.telegram_status()
        self.assertFalse(status["commands_enabled"])
        self.assertEqual(status["allowed_users_count"], 0)

    def test_owner_command_is_received_and_replied_to_through_telegram_api(self):
        with tempfile.TemporaryDirectory() as directory:
            os.environ.update({
                "CRICKET_GURU_DB_PATH": os.path.join(directory, "telegram-poll.sqlite3"),
                "CRICKET_GURU_TELEGRAM_BOT_TOKEN": "test-token",
                "CRICKET_GURU_TELEGRAM_CHAT_ID": "-10012345",
                "CRICKET_GURU_TELEGRAM_OWNER_USER_ID": "123456",
                "CRICKET_GURU_TELEGRAM_ENABLED": "1",
            })
            received = Mock(status_code=200)
            received.json.return_value = {
                "ok": True,
                "result": [{
                    "update_id": 9001,
                    "message": {
                        "chat": {"id": -10012345},
                        "from": {"id": 123456},
                        "text": "/status",
                    },
                }],
            }
            replied = Mock(status_code=200)
            replied.json.return_value = {"ok": True, "result": {"message_id": 91}}
            client = Mock()
            client.__aenter__ = AsyncMock(return_value=client)
            client.__aexit__ = AsyncMock(return_value=False)
            client.get = AsyncMock(return_value=received)
            client.post = AsyncMock(return_value=replied)

            async def handle(command_text, user_id):
                self.assertEqual(command_text, "/status")
                self.assertEqual(user_id, "123456")
                return "Cricket Guru is running"

            with patch("app.telegram.httpx.AsyncClient", return_value=client):
                result = asyncio.run(telegram.poll_telegram_commands(handle))

            self.assertTrue(result["polled"])
            self.assertTrue(result["commands_enabled"])
            self.assertEqual(result["commands_processed"], 1)
            client.get.assert_awaited_once()
            client.post.assert_awaited_once()
            reply_args, reply_kwargs = client.post.call_args
            self.assertIn("bottest-token/sendMessage", reply_args[0])
            self.assertEqual(reply_kwargs["json"]["chat_id"], "-10012345")
            self.assertEqual(reply_kwargs["json"]["text"], "Cricket Guru is running")
            with patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": os.path.join(directory, "telegram-poll.sqlite3")}):
                with telegram._telegram_db() as db:
                    update = db.execute(
                        "SELECT update_id FROM telegram_processed_updates WHERE update_id=9001"
                    ).fetchone()
            self.assertIsNotNone(update)

    def test_polling_is_noop_without_allowlisted_admins(self):
        os.environ["CRICKET_GURU_TELEGRAM_BOT_TOKEN"] = "token"
        os.environ["CRICKET_GURU_TELEGRAM_CHAT_ID"] = "chat"
        async def handler(command):
            raise AssertionError("handler must not run without allowlist")
        import asyncio
        result = asyncio.run(telegram.poll_telegram_commands(handler))
        self.assertFalse(result["polled"])
        self.assertFalse(result["commands_enabled"])

    def test_admin_confirmation_is_bound_to_user_and_one_time(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": os.path.join(directory, "telegram.sqlite3")}):
                code = telegram.create_admin_confirmation("12345", "bot_stop")
                self.assertIsNone(telegram.consume_admin_confirmation("99999", code))
                confirmed = telegram.consume_admin_confirmation("12345", code)
                self.assertEqual(confirmed, {"action": "bot_stop", "payload": ""})
                self.assertIsNone(telegram.consume_admin_confirmation("12345", code))

    def test_admin_confirmation_expires(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": os.path.join(directory, "telegram.sqlite3")}):
                code = telegram.create_admin_confirmation("12345", "maintenance_on")
                with patch("app.telegram.time.time", return_value=10**12):
                    self.assertIsNone(telegram.consume_admin_confirmation("12345", code))

    def test_admin_audit_is_persisted_without_secrets(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": os.path.join(directory, "telegram.sqlite3")}):
                telegram.record_admin_audit("12345", "bot_stop", "completed", "automation stopped")
                rows = telegram.recent_admin_audit(5)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["action"], "bot_stop")
                self.assertEqual(rows[0]["result"], "completed")

    def test_telegram_channel_disable_requires_confirmation(self):
        with tempfile.TemporaryDirectory() as directory:
            database = os.path.join(directory, "cricket_guru.sqlite3")
            with patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": database}, clear=True):
                with patch.object(channels, "DB_PATH", database), patch.object(main, "DB_PATH", database):
                    channels.ensure_schema()
                    with channels.db_connect() as db:
                        db.execute("""
                            INSERT INTO channels(
                                channel_id,name,country,category,stream_url,enabled,created_at,updated_at
                            ) VALUES(?,?,?,?,?,?,?,?)
                        """, ("test_channel", "Test Channel", "Bangladesh", "Sports",
                              "https://example.com/live.m3u8", 1, "2026-01-01T00:00:00+00:00",
                              "2026-01-01T00:00:00+00:00"))
                    request = asyncio.run(
                        main.handle_telegram_admin_command("/channel_disable test_channel", "12345")
                    )
                    self.assertIn("CONFIRMATION REQUIRED", request)
                    code = request.split("/confirm ", 1)[1].split()[0]
                    with channels.db_connect() as db:
                        self.assertEqual(db.execute(
                            "SELECT enabled FROM channels WHERE channel_id=?",
                            ("test_channel",),
                        ).fetchone()["enabled"], 1)
                    result = asyncio.run(
                        main.handle_telegram_admin_command(f"/confirm {code}", "12345")
                    )
                    self.assertIn("disabled", result.lower())
                    with channels.db_connect() as db:
                        self.assertEqual(db.execute(
                            "SELECT enabled FROM channels WHERE channel_id=?",
                            ("test_channel",),
                        ).fetchone()["enabled"], 0)

    def test_status_endpoint_requires_admin_authentication(self):
        os.environ["CRICKET_GURU_ADMIN_TOKEN"] = "test-owner-token"
        with self.assertRaises(HTTPException) as raised:
            telegram.get_telegram_status(authorization=None)
        self.assertEqual(raised.exception.status_code, 401)

    def test_test_message_requires_configured_bot(self):
        os.environ["CRICKET_GURU_ADMIN_TOKEN"] = "admin-secret"
        with self.assertRaises(HTTPException) as raised:
            telegram.send_telegram_test(authorization="Bearer admin-secret")
        self.assertEqual(raised.exception.status_code, 409)



    def test_worker_slow_phase_alert_survives_database_reopen_and_dispatches(self):
        from pathlib import Path
        from app import streams
        with tempfile.TemporaryDirectory() as directory:
            dbpath = os.path.join(directory, "persistent-alert.sqlite3")
            with patch.object(main, "DB_PATH", Path(dbpath)), \
                 patch.object(streams, "DB_PATH", dbpath), \
                 patch.dict(os.environ, {
                     "CRICKET_GURU_DB_PATH": dbpath,
                     "CRICKET_GURU_TELEGRAM_BOT_TOKEN": "test-token",
                     "CRICKET_GURU_TELEGRAM_CHAT_ID": "test-chat",
                     "CRICKET_GURU_TELEGRAM_ENABLED": "1",
                 }, clear=True):
                main.initialize_database()
                with streams.db_connect() as db:
                    streams.ensure_feedback_schema(db)
                    db.execute(
                        """INSERT INTO telegram_notification_outbox
                           (alert_id,payload_json,attempts,next_attempt_at,last_error,created_at)
                           VALUES(?,?,?,?,?,?)""",
                        ("restart-alert", __import__("json").dumps({
                            "severity": "warning",
                            "title": "Worker Phase Slow Warning",
                            "match_id": "BACKGROUND_WORKER",
                            "source_id": "provider_sync",
                            "details": {"message": "Phase provider_sync is slow"},
                            "recommendations": [],
                        }), 0, streams.now(), "", streams.now()),
                    )
                # Re-open through normal startup initialization to model process restart.
                main.initialize_database()
                with patch.object(streams, "send_telegram_message",
                                  return_value={"sent": True, "message_id": 77}) as sender:
                    result = streams.dispatch_pending_telegram_notifications(limit=5)
                sender.assert_called_once()
                self.assertEqual(result["telegram_notifications_sent"], 1)
                with streams.db_connect() as db:
                    row = db.execute(
                        "SELECT sent_at,attempts,last_error FROM telegram_notification_outbox WHERE alert_id=?",
                        ("restart-alert",),
                    ).fetchone()
                self.assertIsNotNone(row["sent_at"])
                self.assertEqual(row["attempts"], 0)
                self.assertEqual(row["last_error"], "")

    def test_worker_slow_phase_alert_failure_records_bounded_retry(self):
        from pathlib import Path
        from app import streams
        with tempfile.TemporaryDirectory() as directory:
            dbpath = os.path.join(directory, "retry-alert.sqlite3")
            with patch.object(main, "DB_PATH", Path(dbpath)), \
                 patch.object(streams, "DB_PATH", dbpath), \
                 patch.dict(os.environ, {
                     "CRICKET_GURU_DB_PATH": dbpath,
                     "CRICKET_GURU_TELEGRAM_BOT_TOKEN": "test-token",
                     "CRICKET_GURU_TELEGRAM_CHAT_ID": "test-chat",
                     "CRICKET_GURU_TELEGRAM_ENABLED": "1",
                 }, clear=True):
                main.initialize_database()
                with streams.db_connect() as db:
                    streams.ensure_feedback_schema(db)
                    db.execute(
                        """INSERT INTO telegram_notification_outbox
                           (alert_id,payload_json,attempts,next_attempt_at,last_error,created_at)
                           VALUES(?,?,?,?,?,?)""",
                        ("retry-alert", __import__("json").dumps({
                            "title": "Worker Phase Slow Warning",
                            "source_id": "provider_sync",
                            "details": {"message": "Phase provider_sync is slow"},
                        }), 0, streams.now(), "", streams.now()),
                    )
                with patch.object(streams, "send_telegram_message",
                                  return_value={"sent": False, "reason": "telegram_http_503"}):
                    result = streams.dispatch_pending_telegram_notifications(limit=5)
                self.assertEqual(result["telegram_send_failures"], 1)
                with streams.db_connect() as db:
                    row = db.execute(
                        "SELECT attempts,next_attempt_at,last_error FROM telegram_notification_outbox WHERE alert_id=?",
                        ("retry-alert",),
                    ).fetchone()
                self.assertEqual(row["attempts"], 1)
                self.assertEqual(row["last_error"], "telegram_http_503")
                retry_at = datetime.fromisoformat(row["next_attempt_at"].replace("Z", "+00:00"))
                self.assertGreaterEqual(
                    (retry_at - datetime.now(timezone.utc)).total_seconds(), 59
                )

    def test_worker_slow_phase_alert_recovers_after_telegram_reconnects(self):
        from pathlib import Path
        from app import streams
        with tempfile.TemporaryDirectory() as directory:
            dbpath = os.path.join(directory, "reconnect-alert.sqlite3")
            with patch.object(main, "DB_PATH", Path(dbpath)), \
                 patch.object(streams, "DB_PATH", dbpath), \
                 patch.dict(os.environ, {
                     "CRICKET_GURU_DB_PATH": dbpath,
                     "CRICKET_GURU_TELEGRAM_BOT_TOKEN": "test-token",
                     "CRICKET_GURU_TELEGRAM_CHAT_ID": "test-chat",
                     "CRICKET_GURU_TELEGRAM_ENABLED": "1",
                 }, clear=True):
                main.initialize_database()
                with streams.db_connect() as db:
                    streams.ensure_feedback_schema(db)
                    db.execute(
                        """INSERT INTO telegram_notification_outbox
                           (alert_id,payload_json,attempts,next_attempt_at,last_error,created_at)
                           VALUES(?,?,?,?,?,?)""",
                        ("reconnect-alert", __import__("json").dumps({
                            "title": "Worker Phase Slow Warning",
                            "source_id": "provider_sync",
                            "details": {"message": "Phase provider_sync is slow"},
                        }), 0, streams.now(), "", streams.now()),
                    )
                with patch.object(streams, "send_telegram_message",
                                  return_value={"sent": False, "reason": "telegram_network_or_response_error"}):
                    first = streams.dispatch_pending_telegram_notifications(limit=5)
                self.assertEqual(first["telegram_send_failures"], 1)
                with streams.db_connect() as db:
                    db.execute(
                        "UPDATE telegram_notification_outbox SET next_attempt_at=? WHERE alert_id=?",
                        (streams.now(), "reconnect-alert"),
                    )
                with patch.object(streams, "send_telegram_message",
                                  return_value={"sent": True, "message_id": 88}) as sender:
                    second = streams.dispatch_pending_telegram_notifications(limit=5)
                sender.assert_called_once()
                self.assertEqual(second["telegram_notifications_sent"], 1)
                with streams.db_connect() as db:
                    row = db.execute(
                        "SELECT attempts,sent_at,last_error FROM telegram_notification_outbox WHERE alert_id=?",
                        ("reconnect-alert",),
                    ).fetchone()
                self.assertEqual(row["attempts"], 1)
                self.assertIsNotNone(row["sent_at"])
                self.assertEqual(row["last_error"], "")

    def test_worker_slow_phase_outbox_status_is_owner_scoped_and_sanitized(self):
        from pathlib import Path
        from app import streams
        with tempfile.TemporaryDirectory() as directory:
            dbpath = os.path.join(directory, "worker-outbox.sqlite3")
            with patch.object(main, "DB_PATH", Path(dbpath)), \
                 patch.object(streams, "DB_PATH", dbpath), \
                 patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": dbpath}, clear=True), \
                 patch.object(streams, "admin") as owner_check:
                main.initialize_database()
                with streams.db_connect() as db:
                    streams.ensure_feedback_schema(db)
                    db.execute(
                        """INSERT INTO telegram_notification_outbox
                           (alert_id,payload_json,attempts,next_attempt_at,sent_at,last_error,created_at)
                           VALUES(?,?,?,?,?,?,?)""",
                        ("worker-alert-1", __import__("json").dumps({
                            "title": "Worker Phase Slow Warning",
                            "source_id": "provider_sync",
                            "details": {"message": "Phase provider_sync exceeded threshold"},
                        }), 3, "2026-12-05T10:00:00+00:00", None,
                         "telegram_http_500", "2026-12-05T09:00:00+00:00"),
                    )
                    db.execute(
                        """INSERT INTO telegram_notification_outbox
                           (alert_id,payload_json,attempts,next_attempt_at,sent_at,last_error,created_at)
                           VALUES(?,?,?,?,?,?,?)""",
                        ("stream-alert-1", __import__("json").dumps({
                            "title": "Stream Reliability Alert", "source_id": "stream-1",
                        }), 0, "2026-12-05T10:00:00+00:00", None, "", "2026-12-05T09:00:00+00:00"),
                    )
                    db.execute(
                        """INSERT INTO telegram_notification_outbox
                           (alert_id,payload_json,attempts,next_attempt_at,sent_at,last_error,created_at)
                           VALUES(?,?,?,?,?,?,?)""",
                        ("worker-recovery-1", __import__("json").dumps({
                            "title": "Worker Phase Recovered",
                            "source_id": "database_backup",
                            "details": {"message": "Worker phase database_backup recovered"},
                        }), 0, "2026-12-05T10:00:00+00:00", None, "", "2026-12-05T09:30:00+00:00"),
                    )
                    db.execute(
                        """INSERT INTO telegram_notification_outbox
                           (alert_id,payload_json,attempts,next_attempt_at,sent_at,last_error,created_at)
                           VALUES(?,?,?,?,?,?,?)""",
                        ("worker-failure-1", __import__("json").dumps({
                            "title": "Worker Phase Failed",
                            "source_id": "live_score_sync",
                            "details": {"message": "Worker phase live_score_sync failed with TimeoutError"},
                        }), 2, "2026-12-05T10:00:00+00:00", None, "telegram_http_503", "2026-12-05T09:45:00+00:00"),
                    )
                result = streams.telegram_notification_outbox_status(
                    limit=20, authorization="Bearer owner"
                )
                owner_check.assert_called_once_with("Bearer owner")
        self.assertEqual(result["total_alerts"], 3)
        self.assertEqual(result["alerts_needing_attention"], 1)
        slow_alert = next(item for item in result["alerts"] if item["title"] == "Worker Phase Slow Warning")
        recovery_alert = next(item for item in result["alerts"] if item["title"] == "Worker Phase Recovered")
        failure_alert = next(item for item in result["alerts"] if item["title"] == "Worker Phase Failed")
        self.assertEqual(slow_alert["phase"], "provider_sync")
        self.assertEqual(slow_alert["status"], "needs_attention")
        self.assertEqual(slow_alert["last_error"], "telegram_http_500")
        self.assertEqual(recovery_alert["phase"], "database_backup")
        self.assertEqual(recovery_alert["status"], "pending")
        self.assertEqual(failure_alert["phase"], "live_score_sync")
        self.assertEqual(failure_alert["status"], "pending")
        self.assertEqual(failure_alert["last_error"], "telegram_http_503")
        self.assertNotIn("payload_json", str(result))
        self.assertNotIn("bot_token", str(result).lower())

    def test_worker_slow_phase_outbox_status_rejects_invalid_limit(self):
        from app import streams
        with patch.object(streams, "admin"):
            with self.assertRaises(HTTPException) as raised:
                streams.telegram_notification_outbox_status(
                    limit=101, authorization="Bearer owner"
                )
        self.assertEqual(raised.exception.status_code, 422)

    def test_telegram_server_health_reports_database_and_operational_counts(self):
        from pathlib import Path
        from app import streams
        with tempfile.TemporaryDirectory() as directory:
            dbpath = os.path.join(directory, "health.sqlite3")
            with patch.object(main, "DB_PATH", Path(dbpath)), \
                 patch.object(streams, "DB_PATH", dbpath), \
                 patch.object(channels, "DB_PATH", dbpath), \
                 patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": dbpath}, clear=True):
                main.initialize_database()
                with main.connect() as db:
                    db.execute(
                        "INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                        ("health-live", "Live Match", "Cricket", "live", main.utc_now()),
                    )
                    db.execute(
                        "INSERT INTO stream_sources(match_id,source_id,label,url,priority,approved,enabled,health,updated_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?)",
                        ("health-live", "healthy-1", "Healthy", "https://example.com/a.m3u8", 1, 1, 1, "healthy", main.utc_now()),
                    )
                response = asyncio.run(main.handle_telegram_admin_command("/server_health", "12345"))
        self.assertIn("Database: OK", response)
        self.assertIn("live 1", response)
        self.assertIn("1 total, 1 eligible", response)
        self.assertIn("Pending Owner approvals: 0", response)

    def test_telegram_server_health_fails_closed_on_database_error(self):
        with patch.object(main, "connect", side_effect=sqlite3.OperationalError("database offline")):
            response = asyncio.run(main.handle_telegram_admin_command("/server_health", "12345"))
        self.assertIn("DEGRADED", response)
        self.assertNotIn("database offline", response)

    def test_telegram_approvals_lists_pending_actions_without_confirmation_secrets(self):
        from app import approvals
        with patch.dict(os.environ, {"CRICKET_GURU_OWNER_TOKEN": "server-owner-secret"}):
            with patch.object(approvals, "list_actions", return_value={"actions": [
                {"action_id": "pending-1", "action": "stream_priority_set", "status": "pending",
                 "match_id": "match-01", "source_id": "backup-01", "target_priority": 1,
                 "expires_at": time.time() + 120, "confirmation_hash": "must-not-leak"},
                {"action_id": "done-1", "action": "bot_stop", "status": "executed",
                 "expires_at": time.time() + 120},
            ]}) as listing:
                response = asyncio.run(main.handle_telegram_admin_command("/approvals", "12345"))
        self.assertIn("pending-1", response)
        self.assertIn("match-01", response)
        self.assertIn("backup-01", response)
        self.assertNotIn("done-1", response)
        self.assertNotIn("must-not-leak", response)
        self.assertEqual(listing.call_args.args[0], "Bearer server-owner-secret")

    def test_telegram_approvals_reports_empty_queue(self):
        from app import approvals
        with patch.dict(os.environ, {"CRICKET_GURU_OWNER_TOKEN": "server-owner-secret"}):
            with patch.object(approvals, "list_actions", return_value={"actions": []}):
                response = asyncio.run(main.handle_telegram_admin_command("/approvals", "12345"))
        self.assertIn("No pending", response)

    def test_telegram_help_lists_ai_and_owner_priority_commands(self):
        with patch.dict(os.environ, {"CRICKET_GURU_OWNER_TOKEN": "server-owner-secret"}):
            response = asyncio.run(main.handle_telegram_admin_command("/help", "12345"))
        self.assertIn("/match_ai_analysis", response)
        self.assertIn("/match_priority_propose", response)
        self.assertIn("/match_priority_approve", response)
        self.assertIn("/match_priority_cancel", response)

    def test_telegram_ai_analysis_is_exact_match_scoped(self):
        from app import ai_gateway
        calls = []
        async def fake_analysis(body, authorization):
            calls.append((body.match_id, authorization))
            return {
                "match_id": body.match_id, "candidate_count": 1,
                "viewer_eligible_count": 1,
                "recommendations": [{"source_id": "backup-1", "health": "healthy",
                                     "approved": True, "enabled": True, "priority": 2}],
                "analysis": "Use backup-1 as the leading candidate.",
            }
        with patch.dict(os.environ, {"CRICKET_GURU_OWNER_TOKEN": "server-owner-secret"}):
            with patch.object(ai_gateway, "analyze_match_streams", side_effect=fake_analysis):
                response = asyncio.run(main.handle_telegram_admin_command(
                    "/match_ai_analysis match_exact_01", "12345"))
        self.assertEqual(calls, [("match_exact_01", "Bearer server-owner-secret")])
        self.assertIn("backup-1", response)
        self.assertIn("exact match", response.lower())

    def test_telegram_priority_proposal_and_approval_reuse_owner_approval_service(self):
        from app import approvals
        with patch.dict(os.environ, {"CRICKET_GURU_OWNER_TOKEN": "server-owner-secret"}):
            with patch.object(approvals, "propose_action", return_value={
                "action_id": "action-123", "confirmation": "one-time-code",
                "expires_in_seconds": 300,
            }) as propose:
                response = asyncio.run(main.handle_telegram_admin_command(
                    "/match_priority_propose match-01|backup-01|5", "12345"))
            self.assertIn("OWNER APPROVAL REQUIRED", response)
            self.assertIn("one-time-code", response)
            proposal = propose.call_args.args[0]
            self.assertEqual(proposal.action, "stream_priority_set")
            self.assertEqual(proposal.match_id, "match-01")
            self.assertEqual(proposal.source_id, "backup-01")
            self.assertEqual(proposal.target_priority, 5)
            self.assertEqual(propose.call_args.args[1], "Bearer server-owner-secret")

            with patch.object(approvals, "approve_action", return_value={
                "action_id": "action-123", "status": "executed",
            }) as approve:
                result = asyncio.run(main.handle_telegram_admin_command(
                    "/match_priority_approve action-123|one-time-code", "12345"))
            self.assertIn("CONFIRMED", result)
            self.assertEqual(approve.call_args.args[0], "action-123")
            self.assertEqual(approve.call_args.args[1].confirmation, "one-time-code")

    def test_telegram_priority_proposal_fails_closed_without_server_owner_token(self):
        with patch.dict(os.environ, {}, clear=True):
            response = asyncio.run(main.handle_telegram_admin_command(
                "/match_priority_propose match-01|backup-01|1", "12345"))
        self.assertIn("Owner token is not configured", response)

if __name__ == "__main__":
    unittest.main()

    def test_telegram_channel_add_confirmation_stores_backups(self):
        with tempfile.TemporaryDirectory() as directory:
            database = os.path.join(directory, "cricket_guru.sqlite3")
            with patch.dict(os.environ, {"CRICKET_GURU_DB_PATH":database}, clear=True):
                with patch.object(channels,"DB_PATH",database), patch.object(main,"DB_PATH",database):
                    channels.ensure_schema()
                    with patch.object(channels, "validate_public_url"):
                        cmd="/channel_add sport_one|Sport One|Bangladesh|Sports|https://example.com/live.m3u8|https://example.com/b1.m3u8,https://example.com/b2.m3u8"
                    with patch.object(channels, "validate_public_url"):
                        request=asyncio.run(main.handle_telegram_admin_command(cmd,"12345"))
                    self.assertIn("CONFIRMATION REQUIRED",request)
                    code=request.split("/confirm ",1)[1].split()[0]
                    with channels.db_connect() as db:
                        self.assertIsNone(db.execute("SELECT 1 FROM channels WHERE channel_id='sport_one'").fetchone())
                    with patch.object(channels, "validate_public_url"):
                        result=asyncio.run(main.handle_telegram_admin_command(f"/confirm {code}","12345"))
                    self.assertIn("added",result.lower())
                    with channels.db_connect() as db:
                        row=db.execute("SELECT backup_urls FROM channels WHERE channel_id='sport_one'").fetchone()
                    self.assertEqual(len(__import__("json").loads(row["backup_urls"])),2)

    def test_telegram_channel_edit_backup_confirmation(self):
        with tempfile.TemporaryDirectory() as directory:
            database=os.path.join(directory,"cricket_guru.sqlite3")
            with patch.dict(os.environ,{"CRICKET_GURU_DB_PATH":database},clear=True):
                with patch.object(channels,"DB_PATH",database), patch.object(main,"DB_PATH",database):
                    channels.ensure_schema()
                    with channels.db_connect() as db:
                        db.execute("INSERT INTO channels(channel_id,name,country,category,stream_url,backup_urls,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                                   ("edit_me","Edit Me","Bangladesh","Sports","https://example.com/main.m3u8","[]","2026-01-01","2026-01-01"))
                    with patch.object(channels, "validate_public_url"):
                        req=asyncio.run(main.handle_telegram_admin_command("/channel_edit edit_me|backup_urls|https://example.com/b1.m3u8,https://example.com/b2.m3u8","12345"))
                    code=req.split("/confirm ",1)[1].split()[0]
                    with patch.object(channels, "validate_public_url"):
                        result=asyncio.run(main.handle_telegram_admin_command(f"/confirm {code}","12345"))
                    self.assertIn("updated",result.lower())
                    with channels.db_connect() as db:
                        row=db.execute("SELECT backup_urls,source_headers FROM channels WHERE channel_id='edit_me'").fetchone()
                    self.assertEqual(len(__import__("json").loads(row["backup_urls"])),2)
                    self.assertEqual(row["source_headers"],"{}")

    def test_telegram_match_add_and_status_edit_require_confirmation(self):
        with tempfile.TemporaryDirectory() as directory:
            dbpath=os.path.join(directory,"bot.sqlite3")
            with patch.object(main,"DB_PATH",__import__("pathlib").Path(dbpath)), patch.dict(os.environ,{"CRICKET_GURU_DB_PATH":dbpath},clear=True):
                main.initialize_database()
                req=asyncio.run(main.handle_telegram_admin_command("/match_add game_1|Team A vs Team B|Cricket|upcoming|2026-12-06T15:00:00Z","12345"))
                code=req.split("/confirm ",1)[1].split()[0]
                with main.connect() as db:
                    self.assertIsNone(db.execute("SELECT 1 FROM matches WHERE id='game_1'").fetchone())
                result=asyncio.run(main.handle_telegram_admin_command(f"/confirm {code}","12345"))
                self.assertIn("added",result.lower())
                req=asyncio.run(main.handle_telegram_admin_command("/match_edit game_1|status|live","12345"))
                code=req.split("/confirm ",1)[1].split()[0]
                result=asyncio.run(main.handle_telegram_admin_command(f"/confirm {code}","12345"))
                self.assertIn("updated",result.lower())
                with main.connect() as db:
                    row=db.execute("SELECT status,status_verified FROM matches WHERE id='game_1'").fetchone()
                self.assertEqual(row["status"],"live")
                self.assertEqual(row["status_verified"],0)

    def test_telegram_match_source_is_exact_match_and_unapproved(self):
        with tempfile.TemporaryDirectory() as directory:
            dbpath=os.path.join(directory,"bot.sqlite3")
            with patch.object(main,"DB_PATH",__import__("pathlib").Path(dbpath)), patch.dict(os.environ,{"CRICKET_GURU_DB_PATH":dbpath},clear=True):
                main.initialize_database()
                with main.connect() as db:
                    db.execute("INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",("known","Known Match","Cricket","live","2026-01-01"))
                with patch("app.streams.validate_public_url"):
                    req=asyncio.run(main.handle_telegram_admin_command("/match_source_add known|src1|Primary|https://example.com/live.m3u8|10","12345"))
                code=req.split("/confirm ",1)[1].split()[0]
                with patch("app.streams.validate_public_url"):
                    result=asyncio.run(main.handle_telegram_admin_command(f"/confirm {code}","12345"))
                self.assertIn("UNAPPROVED",result)
                with main.connect() as db:
                    row=db.execute("SELECT approved,health FROM stream_sources WHERE match_id='known' AND source_id='src1'").fetchone()
                self.assertEqual(row["approved"],0)
                self.assertEqual(row["health"],"pending")
                with patch("app.streams.validate_public_url"):
                    missing=asyncio.run(main.handle_telegram_admin_command("/match_source_add wrong|src2|Other|https://example.com/a.m3u8|10","12345"))
                self.assertIn("not found",missing.lower())

    def test_telegram_source_control_is_exact_match_and_requires_confirmation(self):
        with tempfile.TemporaryDirectory() as directory:
            dbpath=os.path.join(directory,"bot.sqlite3")
            with patch.object(main,"DB_PATH",__import__("pathlib").Path(dbpath)), patch.dict(os.environ,{"CRICKET_GURU_DB_PATH":dbpath},clear=True):
                main.initialize_database()
                with main.connect() as db:
                    db.execute("INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",("match_a","Match A","Cricket","live","2026-01-01"))
                    db.execute("INSERT INTO stream_sources(match_id,source_id,label,url,priority,approved,enabled,health,checked_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                               ("match_a","source_a","Backup","https://example.com/a.m3u8",20,0,1,"healthy",datetime.now(timezone.utc).isoformat(),main.utc_now()))
                req=asyncio.run(main.handle_telegram_admin_command("/match_source_control match_a|source_a|approved|1","12345"))
                self.assertIn("CONFIRMATION REQUIRED",req)
                code=req.split("/confirm ",1)[1].split()[0]
                with main.connect() as db:
                    self.assertEqual(db.execute("SELECT approved FROM stream_sources WHERE match_id='match_a' AND source_id='source_a'").fetchone()["approved"],0)
                result=asyncio.run(main.handle_telegram_admin_command(f"/confirm {code}","12345"))
                self.assertIn("approved=1",result)
                with main.connect() as db:
                    self.assertEqual(db.execute("SELECT approved FROM stream_sources WHERE match_id='match_a' AND source_id='source_a'").fetchone()["approved"],1)
                wrong=asyncio.run(main.handle_telegram_admin_command("/match_source_control match_b|source_a|enabled|0","12345"))
                self.assertIn("not found",wrong.lower())

    def test_telegram_source_approval_rejects_stale_health_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            dbpath=os.path.join(directory,"bot.sqlite3")
            with patch.object(main,"DB_PATH",__import__("pathlib").Path(dbpath)), patch.dict(os.environ,{"CRICKET_GURU_DB_PATH":dbpath},clear=True):
                main.initialize_database()
                with main.connect() as db:
                    db.execute("INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",
                               ("match_stale","Stale Match","Cricket","live",main.utc_now()))
                    db.execute("INSERT INTO stream_sources(match_id,source_id,label,url,priority,approved,enabled,health,checked_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                               ("match_stale","source_stale","Old probe","https://example.com/old.m3u8",20,0,1,"healthy",
                                (datetime.now(timezone.utc)-timedelta(minutes=5)).isoformat(),main.utc_now()))
                response=asyncio.run(main.handle_telegram_admin_command(
                    "/match_source_control match_stale|source_stale|approved|1","12345"))
                self.assertIn("older than 180 seconds",response)
                with main.connect() as db:
                    approved=db.execute("SELECT approved FROM stream_sources WHERE match_id=? AND source_id=?",
                                        ("match_stale","source_stale")).fetchone()["approved"]
                self.assertEqual(approved,0)

    def test_telegram_source_approval_requires_healthy_probe(self):
        with tempfile.TemporaryDirectory() as directory:
            dbpath=os.path.join(directory,"bot.sqlite3")
            with patch.object(main,"DB_PATH",__import__("pathlib").Path(dbpath)), patch.dict(os.environ,{"CRICKET_GURU_DB_PATH":dbpath},clear=True):
                main.initialize_database()
                with main.connect() as db:
                    db.execute("INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",("match_b","Match B","Cricket","live","2026-01-01"))
                    db.execute("INSERT INTO stream_sources(match_id,source_id,label,url,priority,approved,enabled,health,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                               ("match_b","source_b","Pending","https://example.com/b.m3u8",20,0,1,"pending","2026-01-01"))
                result=asyncio.run(main.handle_telegram_admin_command("/match_source_control match_b|source_b|approved|1","12345"))
                self.assertIn("Cannot approve",result)

    def test_telegram_match_recovery_report_is_exact_match_scoped(self):
        with tempfile.TemporaryDirectory() as directory:
            dbpath=os.path.join(directory,"bot.sqlite3")
            with patch.object(main,"DB_PATH",__import__("pathlib").Path(dbpath)), patch.object(__import__("app.streams",fromlist=["DB_PATH"]),"DB_PATH",dbpath), patch.dict(os.environ,{"CRICKET_GURU_DB_PATH":dbpath},clear=True):
                from app import streams
                main.initialize_database()
                with streams.db_connect() as db:
                    streams.ensure_feedback_schema(db)
                    db.execute("INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",("report_a","Report A","Cricket","live","2026-01-01"))
                    db.execute("INSERT INTO stream_sources(match_id,source_id,label,url,priority,approved,enabled,health,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",("report_a","src_a","A","https://example.com/a.m3u8",1,1,1,"healthy","2026-01-01"))
                    stamp=datetime.now(timezone.utc).isoformat()
                    db.execute("INSERT INTO playback_runtime_events(match_id,source_id,event,detail_code,duration_ms,created_at) VALUES(?,?,?,?,?,?)",("report_a","src_a","source_switch_start","",120,stamp))
                    db.execute("INSERT INTO playback_runtime_events(match_id,source_id,event,detail_code,duration_ms,created_at) VALUES(?,?,?,?,?,?)",("report_a","src_a","source_switch_success","",120,stamp))
                    db.execute("INSERT INTO playback_feedback(match_id,source_id,event,error_code,duration_ms,created_at,source_host) VALUES(?,?,?,?,?,?,?)",("report_a","src_a","recovered","",120,stamp,"example.com"))
                report=main.handle_telegram_admin_command("/match_recovery report_a 24","12345")
                self.assertIn("1/1 successful",report)
                self.assertIn("recovered 1",report)
                self.assertNotIn("report_b",report)

    def test_telegram_match_history_and_alerts_never_show_source_urls(self):
        with tempfile.TemporaryDirectory() as directory:
            dbpath=os.path.join(directory,"bot.sqlite3")
            from app import streams
            with patch.object(main,"DB_PATH",__import__("pathlib").Path(dbpath)), patch.object(streams,"DB_PATH",dbpath), patch.dict(os.environ,{"CRICKET_GURU_DB_PATH":dbpath},clear=True):
                main.initialize_database()
                with streams.db_connect() as db:
                    streams.ensure_feedback_schema(db)
                    db.execute("INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",("report_c","Report C","Cricket","live","2026-01-01"))
                    db.execute("INSERT INTO stream_sources(match_id,source_id,label,url,priority,approved,enabled,health,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",("report_c","src_c","C","https://secret.example/playlist.m3u8",1,1,1,"healthy","2026-01-01"))
                    stamp=datetime.now(timezone.utc).isoformat()
                    db.execute("INSERT INTO stream_health_events(match_id,source_id,previous_health,current_health,reason,checked_at) VALUES(?,?,?,?,?,?)",("report_c","src_c","degraded","healthy","probe recovered",stamp))
                    db.execute("INSERT INTO stream_reliability_alerts(alert_id,dedupe_key,match_id,source_id,alert_type,severity,title,details_json,recommendations_json,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",("alert_c","dedupe_c","report_c","src_c","probe","warning","Source degraded",'{"reason":"timeout"}','[{"source_id":"backup_c"}]',"open",stamp,stamp))
                history=main.handle_telegram_admin_command("/match_history report_c 10")
                alerts=main.handle_telegram_admin_command("/match_alerts report_c")
                self.assertIn("HEALTH degraded -> healthy",history)
                self.assertIn("WARNING / open",alerts)
                self.assertIn("backup_c",alerts)
                self.assertNotIn("secret.example",history+alerts)

    def test_recovery_notification_message_escapes_fields_and_never_includes_urls(self):
        message=telegram.build_recovery_notification_message({
            "event_type":"player_backup_switch",
            "match_id":"match<&>",
            "match_title":"Team <A>",
            "source_id":"src<&>",
            "source_label":"Backup <One>",
            "title":"Switched <success>",
            "details":"Playback setup succeeded",
            "url":"https://secret.example/private.m3u8",
        })
        self.assertIn("BACKUP SWITCH SUCCESS",message)
        self.assertNotIn("<A>",message)
        self.assertNotIn("secret.example",message)
        self.assertNotIn("private.m3u8",message)

    def test_player_backup_switch_recovery_notice_is_deduplicated(self):
        from app import streams
        from app.streams import PlaybackRuntimeEventInput
        with tempfile.TemporaryDirectory() as directory:
            dbpath=os.path.join(directory,"recovery.sqlite3")
            with patch.object(main,"DB_PATH",__import__("pathlib").Path(dbpath)), patch.object(streams,"DB_PATH",dbpath), patch.dict(os.environ,{"CRICKET_GURU_DB_PATH":dbpath},clear=True):
                main.initialize_database()
                with streams.db_connect() as db:
                    streams.ensure_feedback_schema(db)
                    db.execute("INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",("live_1","Live One","Cricket","live","2026-01-01"))
                    db.execute("INSERT INTO stream_sources(match_id,source_id,label,url,priority,approved,enabled,health,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",("live_1","backup_1","Backup One","https://example.com/live.m3u8",2,1,1,"healthy","2026-01-01"))
                payload=PlaybackRuntimeEventInput(event="source_switch_success",detail_code="ok",duration_ms=350)
                first=streams.playback_runtime_event("live_1","backup_1",payload)
                second=streams.playback_runtime_event("live_1","backup_1",payload)
                self.assertTrue(first["accepted"])
                self.assertFalse(second["accepted"])
                with streams.db_connect() as db:
                    count=db.execute("SELECT COUNT(*) AS n FROM telegram_recovery_outbox WHERE event_type='player_backup_switch'").fetchone()["n"]
                self.assertEqual(count,1)

    def test_daily_recovery_report_is_queued_once_per_utc_date(self):
        from app import streams
        with tempfile.TemporaryDirectory() as directory:
            dbpath=os.path.join(directory,"daily-report.sqlite3")
            with patch.object(main,"DB_PATH",__import__("pathlib").Path(dbpath)), patch.object(streams,"DB_PATH",dbpath), patch.dict(os.environ,{"CRICKET_GURU_DB_PATH":dbpath},clear=True):
                main.initialize_database()
                report_date=datetime.now(timezone.utc).date().isoformat()
                stamp=(datetime.now(timezone.utc)-timedelta(hours=2)).isoformat()
                with streams.db_connect() as db:
                    streams.ensure_feedback_schema(db)
                    db.execute("INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",("daily_match","Daily Match","Cricket","live",stamp))
                    db.execute("INSERT INTO playback_runtime_events(match_id,source_id,event,created_at) VALUES(?,?,?,?)",("daily_match","backup_1","buffering_start",stamp))
                    db.execute("INSERT INTO playback_runtime_events(match_id,source_id,event,created_at) VALUES(?,?,?,?)",("daily_match","backup_1","source_switch_failure",stamp))
                    db.execute("INSERT INTO playback_feedback(match_id,source_id,event,created_at) VALUES(?,?,?,?)",("daily_match","backup_1","failed",stamp))
                    db.execute("INSERT INTO stream_reliability_alerts(alert_id,dedupe_key,match_id,source_id,alert_type,severity,title,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",("a1","d1","daily_match","backup_1","probe","critical","Probe down","open",stamp,stamp))
                first=streams.queue_daily_telegram_recovery_report(report_date)
                second=streams.queue_daily_telegram_recovery_report(report_date)
                self.assertTrue(first["queued"])
                self.assertFalse(second["queued"])
                with streams.db_connect() as db:
                    row=db.execute("SELECT payload_json FROM telegram_daily_reports WHERE report_date=?",(report_date,)).fetchone()
                payload=__import__("json").loads(row["payload_json"])
                self.assertEqual(payload["window_hours"],12)
                self.assertEqual(payload["player"]["buffering_starts"],1)
                self.assertEqual(payload["player"]["switch_failed"],1)
                self.assertEqual(payload["playback_feedback"]["failed"],1)
                self.assertEqual(payload["alerts"]["critical_open"],1)
                self.assertEqual(payload["top_sources"][0]["match_id"],"daily_match")

    def test_daily_recovery_report_formatter_escapes_and_excludes_urls(self):
        message=telegram.build_daily_recovery_report_message({
            "report_date":"2026-01-02",
            "player":{"buffering_starts":2,"switch_started":3,"switch_success":2,"switch_failed":1},
            "playback_feedback":{"started":5,"stalled":1,"failed":1,"recovered":2},
            "alerts":{"open":1,"critical_open":1,"resolved":0},
            "top_sources":[{"match_id":"<match>","source_id":"<src>","label":"<backup>","buffering":2,"switch_failed":1,
                            "url":"https://secret.example/live.m3u8"}],
        })
        self.assertIn("DAILY RECOVERY REPORT",message)
        self.assertNotIn("<match>",message)
        self.assertNotIn("secret.example",message)
        self.assertIn("switch failures 1",message)

    def test_daily_report_status_surfaces_repeated_delivery_failures(self):
        from app import streams
        with tempfile.TemporaryDirectory() as directory:
            dbpath=os.path.join(directory,"daily-status.sqlite3")
            with patch.object(main,"DB_PATH",__import__("pathlib").Path(dbpath)), patch.object(streams,"DB_PATH",dbpath), patch.dict(os.environ,{"CRICKET_GURU_DB_PATH":dbpath},clear=True):
                main.initialize_database()
                with streams.db_connect() as db:
                    streams.ensure_feedback_schema(db)
                    db.execute("INSERT INTO telegram_daily_reports(report_date,payload_json,attempts,next_attempt_at,last_error,created_at) VALUES(?,?,?,?,?,?)",
                               ("2026-01-02","{}",3,"2026-01-03T00:00:00+00:00","telegram_http_500","2026-01-02T00:00:00+00:00"))
                status=streams.daily_telegram_report_status()
                self.assertEqual(status["reports_needing_attention"],1)
                self.assertEqual(status["reports"][0]["status"],"needs_attention")
                self.assertNotIn("bot_token",str(status).lower())

    def test_manual_daily_report_request_is_idempotent_and_resend_is_explicit(self):
        from app import streams
        with tempfile.TemporaryDirectory() as directory:
            dbpath=os.path.join(directory,"daily-request.sqlite3")
            with patch.object(main,"DB_PATH",__import__("pathlib").Path(dbpath)), patch.object(streams,"DB_PATH",dbpath), patch.dict(os.environ,{"CRICKET_GURU_DB_PATH":dbpath},clear=True):
                main.initialize_database()
                with streams.db_connect() as db:
                    streams.ensure_feedback_schema(db)
                report_date=datetime.now(timezone.utc).date().isoformat()
                old_date=(datetime.now(timezone.utc).date()-timedelta(days=1)).isoformat()
                with self.assertRaises(HTTPException) as expired:
                    streams.request_daily_telegram_recovery_report(old_date)
                self.assertEqual(expired.exception.status_code,422)
                with patch.object(streams,"dispatch_pending_telegram_daily_reports",return_value={"telegram_daily_reports_sent":0,"telegram_daily_report_failures":0}):
                    first=streams.request_daily_telegram_recovery_report(report_date)
                    duplicate=streams.request_daily_telegram_recovery_report(report_date)
                    resend=streams.request_daily_telegram_recovery_report(report_date,resend=True)
                self.assertTrue(first["queued"])
                self.assertFalse(duplicate["queued"])
                self.assertTrue(resend["queued"])
                with streams.db_connect() as db:
                    row=db.execute("SELECT attempts,sent_at FROM telegram_daily_reports WHERE report_date=?",(report_date,)).fetchone()
                self.assertEqual(row["attempts"],0)
                self.assertIsNone(row["sent_at"])

    def test_probe_recovery_notice_only_on_degraded_to_healthy_transition(self):
        from app import streams
        async def healthy_probe(_url):
            return True, None
        with tempfile.TemporaryDirectory() as directory:
            dbpath=os.path.join(directory,"probe-recovery.sqlite3")
            with patch.object(main,"DB_PATH",__import__("pathlib").Path(dbpath)), patch.object(streams,"DB_PATH",dbpath), patch.dict(os.environ,{"CRICKET_GURU_DB_PATH":dbpath},clear=True):
                main.initialize_database()
                with streams.db_connect() as db:
                    streams.ensure_feedback_schema(db)
                    db.execute("INSERT INTO matches(id,title,sport,status,updated_at) VALUES(?,?,?,?,?)",("live_2","Live Two","Cricket","live","2026-01-01"))
                    db.execute("INSERT INTO stream_sources(match_id,source_id,label,url,priority,approved,enabled,health,consecutive_failures,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",("live_2","src_2","Source Two","https://example.com/two.m3u8",1,1,1,"unhealthy",3,"2026-01-01"))
                with patch.object(streams,"probe_source",side_effect=healthy_probe):
                    asyncio.run(streams.check_live_sources())
                with streams.db_connect() as db:
                    row=db.execute("SELECT event_type,payload_json FROM telegram_recovery_outbox").fetchone()
                self.assertEqual(row["event_type"],"probe_recovered")
                self.assertIn("Live Two",row["payload_json"])

"""Tests for resilient background worker phase execution."""
import asyncio
import copy
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import main


class WorkerPhaseResilienceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.original_state = copy.deepcopy(main.WORKER_STATE)
        main.WORKER_STATE.update({
            "running": True,
            "cycle_count": 0,
            "last_error": None,
            "heartbeat_at": main.utc_now(),
            "current_phase": None,
            "last_phase": None,
            "last_phase_duration_ms": None,
            "phase_durations_ms": {},
            "phase_errors": {},
        })

    def tearDown(self):
        main.WORKER_STATE.clear()
        main.WORKER_STATE.update(self.original_state)

    def test_slow_phase_alert_uses_existing_persistent_outbox_and_deduplicates(self):
        from app import streams
        with tempfile.TemporaryDirectory() as directory:
            dbpath = os.path.join(directory, "worker-alerts.sqlite3")
            with patch.object(main, "DB_PATH", Path(dbpath)), patch.object(
                streams, "DB_PATH", dbpath
            ), patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": dbpath}, clear=True), patch.object(
                main, "record_event"
            ):
                main.initialize_database()
                phase_started_at = "2026-12-05T10:00:00+00:00"
                first = main.queue_worker_phase_slow_alert("provider_sync", 720, phase_started_at)
                duplicate = main.queue_worker_phase_slow_alert("provider_sync", 720, phase_started_at)
                self.assertEqual(first, duplicate)
                with streams.db_connect() as db:
                    rows = db.execute(
                        "SELECT alert_id,payload_json,attempts,sent_at FROM telegram_notification_outbox"
                    ).fetchall()
                self.assertEqual(len(rows), 1)
                payload = json.loads(rows[0]["payload_json"])
                self.assertEqual(payload["source_id"], "provider_sync")
                self.assertIn("720 seconds", payload["details"]["message"])
                self.assertEqual(rows[0]["attempts"], 0)
                self.assertIsNone(rows[0]["sent_at"])

    def test_worker_phase_failure_alert_uses_shared_outbox_and_deduplicates(self):
        from app import streams
        with tempfile.TemporaryDirectory() as directory:
            dbpath = os.path.join(directory, "worker-failure-alerts.sqlite3")
            with patch.object(main, "DB_PATH", Path(dbpath)), patch.object(
                streams, "DB_PATH", dbpath
            ), patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": dbpath}, clear=True), patch.object(
                main, "record_event"
            ):
                main.initialize_database()
                phase_started_at = "2026-12-05T10:05:00+00:00"
                first = main.queue_worker_phase_failure_alert(
                    "provider_sync", "TimeoutError", phase_started_at
                )
                duplicate = main.queue_worker_phase_failure_alert(
                    "provider_sync", "TimeoutError", phase_started_at
                )
                self.assertEqual(first, duplicate)
                with streams.db_connect() as db:
                    rows = db.execute(
                        "SELECT alert_id,payload_json,attempts,sent_at FROM telegram_notification_outbox"
                    ).fetchall()
                self.assertEqual(len(rows), 1)
                payload = json.loads(rows[0]["payload_json"])
                self.assertEqual(payload["title"], "Worker Phase Failed")
                self.assertEqual(payload["severity"], "error")
                self.assertEqual(payload["source_id"], "provider_sync")
                self.assertIn("TimeoutError", payload["details"]["message"])
                self.assertEqual(rows[0]["attempts"], 0)
                self.assertIsNone(rows[0]["sent_at"])

    async def test_failed_worker_phase_queues_failure_alert(self):
        async def fail():
            raise TimeoutError("sensitive exception details must not be sent")

        with patch.object(main, "record_event"), patch.object(
            main, "queue_worker_phase_failure_alert", return_value="failure-alert"
        ) as queue_alert:
            with self.assertRaises(TimeoutError):
                await main.run_worker_phase("failed_test_phase", fail())

        queue_alert.assert_called_once()
        args = queue_alert.call_args.args
        self.assertEqual(args[0], "failed_test_phase")
        self.assertEqual(args[1], "TimeoutError")
        self.assertTrue(args[2])

    def test_worker_phase_recovery_alert_uses_shared_outbox_and_deduplicates(self):
        from app import streams
        with tempfile.TemporaryDirectory() as directory:
            dbpath = os.path.join(directory, "worker-recovery-alerts.sqlite3")
            with patch.object(main, "DB_PATH", Path(dbpath)), patch.object(
                streams, "DB_PATH", dbpath
            ), patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": dbpath}, clear=True), patch.object(
                main, "record_event"
            ):
                main.initialize_database()
                phase_started_at = "2026-12-05T10:15:00+00:00"
                first = main.queue_worker_phase_recovery_alert(
                    "provider_sync", "TimeoutError", phase_started_at
                )
                duplicate = main.queue_worker_phase_recovery_alert(
                    "provider_sync", "TimeoutError", phase_started_at
                )
                self.assertEqual(first, duplicate)
                with streams.db_connect() as db:
                    rows = db.execute(
                        "SELECT alert_id,payload_json,attempts,sent_at FROM telegram_notification_outbox"
                    ).fetchall()
                self.assertEqual(len(rows), 1)
                payload = json.loads(rows[0]["payload_json"])
                self.assertEqual(payload["title"], "Worker Phase Recovered")
                self.assertEqual(payload["severity"], "info")
                self.assertEqual(payload["source_id"], "provider_sync")
                self.assertIn("TimeoutError", payload["details"]["message"])
                self.assertEqual(rows[0]["attempts"], 0)
                self.assertIsNone(rows[0]["sent_at"])

    async def test_successful_phase_retry_queues_recovery_notice(self):
        main.WORKER_STATE["phase_errors"]["recovered_test_phase"] = "TimeoutError"

        async def succeed():
            return {"ok": True}

        with patch.object(main, "record_event"), patch.object(
            main, "queue_worker_phase_recovery_alert", return_value="recovery-alert"
        ) as queue_alert:
            result = await main.run_worker_phase("recovered_test_phase", succeed())

        self.assertEqual(result, {"ok": True})
        queue_alert.assert_called_once()
        args = queue_alert.call_args.args
        self.assertEqual(args[0], "recovered_test_phase")
        self.assertEqual(args[1], "TimeoutError")
        self.assertTrue(args[2])

    async def test_slow_phase_delivery_reuses_existing_outbox_dispatcher(self):
        expected = {"telegram_notifications_sent": 1}
        with patch.object(
            main, "dispatch_pending_telegram_notifications", return_value=expected
        ) as dispatch:
            result = await main.dispatch_worker_phase_alert_outbox()
        self.assertEqual(result, expected)
        dispatch.assert_called_once_with(limit=5)

    def test_cycle_timing_diagnostic_detects_large_unaccounted_gap(self):
        result = main.worker_cycle_timing_diagnostic(120000, 70000)
        self.assertEqual(result["unaccounted_ms"], 50000)
        self.assertEqual(result["threshold_ms"], 30000)
        self.assertTrue(result["anomaly"])

    def test_cycle_timing_diagnostic_ignores_normal_overhead(self):
        result = main.worker_cycle_timing_diagnostic(120000, 100000)
        self.assertEqual(result["unaccounted_ms"], 20000)
        self.assertFalse(result["anomaly"])

    async def test_phase_duration_accumulates_only_during_active_cycle(self):
        main.WORKER_STATE["cycle_timing_active"] = True
        with patch.object(main, "record_event"):
            await main.run_worker_phase("cycle_phase_test", asyncio.sleep(0))
        self.assertGreaterEqual(main.WORKER_STATE["cycle_phase_duration_ms"], 0)
        accumulated = main.WORKER_STATE["cycle_phase_duration_ms"]
        main.WORKER_STATE["cycle_timing_active"] = False
        with patch.object(main, "record_event"):
            await main.run_worker_phase("outside_cycle_test", asyncio.sleep(0))
        self.assertEqual(main.WORKER_STATE["cycle_phase_duration_ms"], accumulated)

    async def test_failed_phase_returns_fallback_and_records_safe_error(self):
        async def fail():
            raise RuntimeError("private provider detail must not be exposed")

        fallback = {"skipped": True}
        with patch.object(main, "record_event") as record_event:
            result = await main.run_worker_phase_resilient(
                "isolated_test_phase", fail(), fallback
            )

        self.assertEqual(result, fallback)
        self.assertEqual(
            main.WORKER_STATE["phase_errors"]["isolated_test_phase"],
            "RuntimeError",
        )
        self.assertIn(
            ("ERROR", "worker_phase_failed", "phase=isolated_test_phase;error=RuntimeError"),
            [call.args for call in record_event.call_args_list],
        )
        self.assertIsNone(main.WORKER_STATE["current_phase"])

    async def test_database_backup_failure_uses_shared_phase_recovery(self):
        def fail_backup():
            raise OSError("private filesystem detail")

        with patch.object(main, "maybe_create_daily_database_backup", side_effect=fail_backup), patch.object(
            main, "record_event"
        ) as record_event:
            result = await main.run_worker_phase_resilient(
                "database_backup", main.run_database_backup_phase()
            )

        self.assertIsNone(result)
        self.assertEqual(main.WORKER_STATE["phase_errors"]["database_backup"], "OSError")
        self.assertEqual(
            [
                call.args[:2] for call in record_event.call_args_list
                if call.args[1] != "worker_phase_duration"
            ],
            [
                ("ERROR", "database_backup_failed"),
                ("ERROR", "worker_phase_failed"),
            ],
        )
        self.assertNotIn("private filesystem detail", str(record_event.call_args_list))

    async def test_database_backup_recovery_clears_shared_phase_error(self):
        main.WORKER_STATE["phase_errors"]["database_backup"] = "OSError"
        with patch.object(
            main, "maybe_create_daily_database_backup", return_value={"integrity": "ok"}
        ), patch.object(main, "record_event") as record_event:
            result = await main.run_worker_phase_resilient(
                "database_backup", main.run_database_backup_phase()
            )

        self.assertEqual(result, {"integrity": "ok"})
        self.assertNotIn("database_backup", main.WORKER_STATE["phase_errors"])
        self.assertTrue(
            any(call.args[:2] == ("INFO", "worker_phase_recovered")
                for call in record_event.call_args_list)
        )

    async def test_successful_retry_clears_previous_phase_error(self):
        main.WORKER_STATE["phase_errors"]["retry_phase"] = "RuntimeError"

        async def succeed():
            return {"ok": True}

        with patch.object(main, "record_event") as record_event:
            result = await main.run_worker_phase_resilient(
                "retry_phase", succeed(), {}
            )

        self.assertEqual(result, {"ok": True})
        self.assertNotIn("retry_phase", main.WORKER_STATE["phase_errors"])
        self.assertIn(
            ("INFO", "worker_phase_recovered", "phase=retry_phase;previous_error=RuntimeError"),
            [call.args for call in record_event.call_args_list],
        )

    def test_unresolved_phase_errors_restore_from_persistent_event_log(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.execute(
            "CREATE TABLE events (id INTEGER PRIMARY KEY, event TEXT, details TEXT)"
        )
        db.executemany(
            "INSERT INTO events(event,details) VALUES(?,?)",
            [
                ("worker_phase_failed", "phase=channel_health;error=TimeoutError"),
                ("worker_phase_recovered", "phase=channel_health;previous_error=TimeoutError"),
                ("worker_phase_failed", "phase=telegram_poll;error=ConnectionError"),
                ("worker_phase_failed", "phase=telegram_poll;error=OSError"),
            ],
        )

        with patch.object(main, "connect", return_value=db):
            restored = main.restore_worker_phase_errors()

        self.assertEqual(restored, {"telegram_poll": "OSError"})
        self.assertEqual(main.WORKER_STATE["last_error"], "phase_error")
        db.close()

    def test_recent_phase_durations_restore_after_restart(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.execute(
            "CREATE TABLE events (id INTEGER PRIMARY KEY, event TEXT, details TEXT)"
        )
        db.executemany(
            "INSERT INTO events(event,details) VALUES(?,?)",
            [
                ("worker_phase_duration", "phase=provider_sync;duration_ms=1250"),
                ("worker_phase_duration", "phase=telegram_poll;duration_ms=340"),
                ("worker_phase_duration", "phase=provider_sync;duration_ms=900"),
                ("worker_phase_duration", "phase=unsafe;duration_ms=-1"),
            ],
        )
        with patch.object(main, "connect", return_value=db):
            main.restore_worker_phase_errors()
        self.assertEqual(
            main.WORKER_STATE["phase_durations_ms"],
            {"provider_sync": 900, "telegram_poll": 340},
        )
        self.assertEqual(main.WORKER_STATE["last_phase"], "provider_sync")
        self.assertEqual(main.WORKER_STATE["last_phase_duration_ms"], 900)
        db.close()

    def test_unresolved_slow_phase_warning_restores_after_restart(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.execute(
            "CREATE TABLE events (id INTEGER PRIMARY KEY, event TEXT, details TEXT)"
        )
        db.executemany(
            "INSERT INTO events(event,details) VALUES(?,?)",
            [
                ("worker_phase_slow", "phase=provider_sync;elapsed_seconds=720;threshold_seconds=600"),
                ("worker_phase_recovered", "phase=other_phase;previous_error=SlowPhaseWarning"),
                ("worker_phase_slow", "phase=other_phase;elapsed_seconds=650;threshold_seconds=600"),
            ],
        )

        with patch.object(main, "connect", return_value=db):
            restored = main.restore_worker_phase_errors()

        self.assertEqual(
            restored,
            {"other_phase": "SlowPhaseWarning", "provider_sync": "SlowPhaseWarning"},
        )
        self.assertEqual(main.WORKER_STATE["last_error"], "phase_error")
        db.close()

    def test_recovered_slow_phase_is_not_restored(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.execute(
            "CREATE TABLE events (id INTEGER PRIMARY KEY, event TEXT, details TEXT)"
        )
        db.executemany(
            "INSERT INTO events(event,details) VALUES(?,?)",
            [
                ("worker_phase_slow", "phase=provider_sync;elapsed_seconds=720;threshold_seconds=600"),
                ("worker_phase_recovered", "phase=provider_sync;previous_error=SlowPhaseWarning"),
            ],
        )

        with patch.object(main, "connect", return_value=db):
            restored = main.restore_worker_phase_errors()

        self.assertEqual(restored, {})
        db.close()

    def test_empty_persistent_history_clears_stale_process_errors(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.execute(
            "CREATE TABLE events (id INTEGER PRIMARY KEY, event TEXT, details TEXT)"
        )
        main.WORKER_STATE["phase_errors"] = {"old_phase": "RuntimeError"}

        with patch.object(main, "connect", return_value=db):
            restored = main.restore_worker_phase_errors()

        self.assertEqual(restored, {})
        self.assertEqual(main.WORKER_STATE["phase_errors"], {})
        db.close()

    def test_slow_phase_marks_worker_degraded_and_records_warning(self):
        with patch.object(main, "WORKER_PHASE_SLOW_SECONDS", 30), patch.object(
            main, "record_event"
        ) as record_event:
            marked = main.mark_worker_phase_slow("slow_provider_sync", 42)

        self.assertTrue(marked)
        self.assertEqual(
            main.WORKER_STATE["phase_errors"]["slow_provider_sync"],
            "SlowPhaseWarning",
        )
        record_event.assert_called_once_with(
            "WARNING",
            "worker_phase_slow",
            "phase=slow_provider_sync;elapsed_seconds=42;threshold_seconds=30",
        )
        self.assertEqual(main.worker_health_snapshot()["health"], "degraded")

    def test_phase_below_slow_threshold_is_not_flagged(self):
        with patch.object(main, "WORKER_PHASE_SLOW_SECONDS", 60), patch.object(
            main, "record_event"
        ) as record_event:
            marked = main.mark_worker_phase_slow("quick_phase", 59)

        self.assertFalse(marked)
        self.assertNotIn("quick_phase", main.WORKER_STATE["phase_errors"])
        record_event.assert_not_called()


    async def test_supervisor_restart_backoff_doubles_and_caps_at_sixty_seconds(self):
        loop = asyncio.get_running_loop()
        delays = []

        async def worker_returns():
            return None

        async def stop_after_sixth_restart(delay):
            delays.append(delay)
            if len(delays) == 6:
                raise asyncio.CancelledError

        main.WORKER_STATE["restart_count"] = 0
        with patch.object(main, "worker_loop", worker_returns), patch.object(
            main.asyncio, "create_task", side_effect=lambda coro: loop.create_task(coro)
        ), patch.object(main.asyncio, "sleep", side_effect=stop_after_sixth_restart), patch.object(
            main, "record_event"
        ) as record_event:
            with self.assertRaises(asyncio.CancelledError):
                await main.worker_supervisor()

        self.assertEqual(delays, [5, 10, 20, 40, 60, 60])
        self.assertEqual(main.WORKER_STATE["restart_count"], 6)
        self.assertEqual(record_event.call_count, 6)
        self.assertEqual(
            record_event.call_args_list[0].args,
            ("ERROR", "worker_supervisor_restart", "restart=1;backoff_seconds=5"),
        )

    async def test_supervisor_cancellation_stops_active_worker_task(self):
        loop = asyncio.get_running_loop()
        created_tasks = []

        async def worker_waits():
            await asyncio.Event().wait()

        def create_worker_task(coro):
            task = loop.create_task(coro)
            created_tasks.append(task)
            return task

        with patch.object(main, "worker_loop", worker_waits), patch.object(
            main.asyncio, "create_task", side_effect=create_worker_task
        ):
            supervisor = loop.create_task(main.worker_supervisor())
            await asyncio.sleep(0)
            self.assertEqual(len(created_tasks), 1)
            supervisor.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await supervisor

        self.assertTrue(created_tasks[0].cancelled())

    def test_phase_error_keeps_worker_health_degraded(self):
        main.WORKER_STATE["running"] = True
        main.WORKER_STATE["heartbeat_at"] = main.utc_now()
        main.WORKER_STATE["last_error"] = None
        main.WORKER_STATE["phase_errors"] = {"channel_health": "TimeoutError"}

        status = main.worker_health_snapshot()

        self.assertEqual(status["health"], "degraded")
        self.assertEqual(
            status["phase_errors"], {"channel_health": "TimeoutError"}
        )


if __name__ == "__main__":
    unittest.main()

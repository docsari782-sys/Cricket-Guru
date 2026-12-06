"""Tests for worker heartbeat health and in-process task supervision."""
import asyncio
import copy
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app import main


class ServerWorkerSupervisionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_db_path = main.DB_PATH
        self.old_state = copy.deepcopy(main.WORKER_STATE)
        self.old_interval = main.WORKER_INTERVAL
        self.db_path = Path(self.temp.name) / "worker.sqlite3"
        main.DB_PATH = self.db_path
        main.WORKER_INTERVAL = 60
        main.WORKER_STATE.update({
            "running": False, "cycle_count": 0, "cycle_started_at": None,
            "last_cycle_at": None, "last_cycle_duration_ms": None,
            "last_error": None, "heartbeat_at": None, "started_at": None,
            "restart_count": 0, "current_phase": None, "last_phase": None,
            "last_phase_duration_ms": None, "phase_durations_ms": {},
            "phase_errors": {}, "last_cycle_phase_duration_ms": None,
            "last_cycle_unaccounted_ms": None, "last_cycle_timing_anomaly": False,
        })
        main.initialize_database()

    def tearDown(self):
        main.DB_PATH = self.old_db_path
        main.WORKER_INTERVAL = self.old_interval
        main.WORKER_STATE.clear()
        main.WORKER_STATE.update(self.old_state)
        self.temp.cleanup()

    def test_recent_heartbeat_reports_healthy(self):
        main.WORKER_STATE.update({
            "running": True,
            "heartbeat_at": datetime.now(timezone.utc).isoformat(),
            "last_error": None,
        })
        report = main.worker_health_snapshot()
        self.assertEqual(report["health"], "healthy")
        self.assertLessEqual(report["heartbeat_age_seconds"], 1)

    def test_old_heartbeat_reports_stale(self):
        old = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        main.WORKER_STATE.update({"running": True, "heartbeat_at": old})
        self.assertEqual(main.worker_health_snapshot()["health"], "stale")

    def test_stopped_worker_reports_stopped(self):
        main.WORKER_STATE.update({"running": False, "heartbeat_at": None})
        self.assertEqual(main.worker_health_snapshot()["health"], "stopped")

    def test_supervisor_records_unexpected_worker_termination(self):
        async def scenario():
            async def terminated_worker():
                return None

            with patch.object(main, "worker_loop", new=terminated_worker):
                supervisor = asyncio.create_task(main.worker_supervisor())
                await asyncio.sleep(0.02)
                supervisor.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await supervisor

        asyncio.run(scenario())
        self.assertEqual(main.WORKER_STATE["restart_count"], 1)
        with main.connect() as db:
            event = db.execute(
                "SELECT event FROM events WHERE event='worker_supervisor_restart'"
            ).fetchone()
        self.assertIsNotNone(event)


if __name__ == "__main__":
    unittest.main()

"""Tests for resilient background worker phase execution."""
import copy
import unittest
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
        record_event.assert_called_once_with(
            "ERROR",
            "worker_phase_failed",
            "phase=isolated_test_phase;error=RuntimeError",
        )
        self.assertIsNone(main.WORKER_STATE["current_phase"])

    async def test_successful_retry_clears_previous_phase_error(self):
        main.WORKER_STATE["phase_errors"]["retry_phase"] = "RuntimeError"

        async def succeed():
            return {"ok": True}

        result = await main.run_worker_phase_resilient(
            "retry_phase", succeed(), {}
        )

        self.assertEqual(result, {"ok": True})
        self.assertNotIn("retry_phase", main.WORKER_STATE["phase_errors"])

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

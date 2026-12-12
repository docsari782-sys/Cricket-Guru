"""Tests for isolated, approved pre-match preview feeds."""
import asyncio
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app import main
from app import streams


class PreviewStreamTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.temp.name, "preview.sqlite3")
        self.env = patch.dict(os.environ, {"CRICKET_GURU_DB_PATH": self.path}, clear=True)
        self.env.start()
        main.DB_PATH = Path(self.path)
        streams.DB_PATH = self.path
        main.initialize_database()
        self.now = datetime.now(timezone.utc)
        self.checked = self.now.isoformat()
        self.kickoff = (self.now + timedelta(minutes=5)).isoformat()
        with main.connect() as db:
            db.execute(
                "INSERT INTO matches(id,title,sport,status,scheduled_at,updated_at) VALUES(?,?,?,?,?,?)",
                ("preview-1", "A vs B", "Cricket", "upcoming", self.kickoff, self.checked),
            )
            db.execute(
                """INSERT INTO stream_sources
                   (match_id,source_id,label,url,priority,approved,enabled,health,checked_at,updated_at,source_type)
                   VALUES(?,?,?,?,?,1,1,'healthy',?,?, 'preview')""",
                ("preview-1", "preview-a", "Preview A", "https://example.com/preview.m3u8",
                 1, self.checked, self.checked),
            )
            db.execute(
                "INSERT INTO matches(id,title,sport,status,scheduled_at,updated_at) VALUES(?,?,?,?,?,?)",
                ("live-1", "C vs D", "Cricket", "live", self.kickoff, self.checked),
            )
            db.execute(
                """INSERT INTO stream_sources
                   (match_id,source_id,label,url,priority,approved,enabled,health,checked_at,updated_at,source_type)
                   VALUES(?,?,?,?,?,1,1,'healthy',?,?, 'preview')""",
                ("live-1", "preview-live", "Preview", "https://example.com/preview-live.m3u8",
                 1, self.checked, self.checked),
            )

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_upcoming_match_gets_only_approved_healthy_preview(self):
        result = streams.viewer_preview_streams("preview-1")
        self.assertTrue(result["preview_available"])
        self.assertEqual([item["source_id"] for item in result["sources"]], ["preview-a"])

    def test_pending_unapproved_preview_is_not_viewer_eligible(self):
        with main.connect() as db:
            db.execute(
                """INSERT INTO stream_sources
                   (match_id,source_id,label,url,priority,approved,enabled,health,checked_at,updated_at,source_type)
                   VALUES(?,?,?,?,?,0,1,'healthy',?,?, 'preview')""",
                ("preview-1", "pending-preview", "Pending", "https://example.com/pending.m3u8",
                 2, self.checked, self.checked),
            )
        result = streams.viewer_preview_streams("preview-1")
        self.assertEqual([item["source_id"] for item in result["sources"]], ["preview-a"])

    def test_preview_not_available_outside_ten_minute_window(self):
        with main.connect() as db:
            db.execute(
                "UPDATE matches SET scheduled_at=? WHERE id='preview-1'",
                ((self.now + timedelta(minutes=11)).isoformat(),),
            )
        result = streams.viewer_preview_streams("preview-1")
        self.assertFalse(result["preview_available"])
        self.assertEqual(result["sources"], [])

    def test_preview_remains_available_for_delayed_kickoff_grace(self):
        with main.connect() as db:
            db.execute(
                "UPDATE matches SET scheduled_at=? WHERE id='preview-1'",
                ((self.now - timedelta(minutes=5)).isoformat(),),
            )
        result = streams.viewer_preview_streams("preview-1")
        self.assertTrue(result["preview_available"])
        self.assertEqual([item["source_id"] for item in result["sources"]], ["preview-a"])

    def test_preview_expires_after_ten_minute_kickoff_grace(self):
        with main.connect() as db:
            db.execute(
                "UPDATE matches SET scheduled_at=? WHERE id='preview-1'",
                ((self.now - timedelta(minutes=11)).isoformat(),),
            )
        result = streams.viewer_preview_streams("preview-1")
        self.assertFalse(result["preview_available"])
        self.assertEqual(result["sources"], [])

    def test_preview_source_never_leaks_to_live_endpoint(self):
        result = streams.viewer_streams("live-1")
        self.assertEqual(result["sources"], [])

    def test_finished_or_live_match_cannot_use_preview_endpoint(self):
        with main.connect() as db:
            db.execute("UPDATE matches SET status='finished' WHERE id='preview-1'")
        result = streams.viewer_preview_streams("preview-1")
        self.assertFalse(result["preview_available"])
        self.assertEqual(result["sources"], [])

    def test_source_specific_recheck_helper_only_selects_approved_enabled_source(self):
        with main.connect() as db:
            db.execute(
                """INSERT INTO stream_sources
                   (match_id,source_id,label,url,priority,approved,enabled,health,checked_at,updated_at,source_type)
                   VALUES(?,?,?,?,?,0,1,'healthy',?,?, 'preview')""",
                ("preview-1", "unapproved", "Unapproved", "https://example.com/unapproved.m3u8",
                 2, self.checked, self.checked),
            )
            db.execute(
                """INSERT INTO stream_sources
                   (match_id,source_id,label,url,priority,approved,enabled,health,checked_at,updated_at,source_type)
                   VALUES(?,?,?,?,?,1,0,'healthy',?,?, 'preview')""",
                ("preview-1", "disabled", "Disabled", "https://example.com/disabled.m3u8",
                 3, self.checked, self.checked),
            )
        with patch("app.streams.admin"), patch("app.streams.probe_source", new_callable=unittest.mock.AsyncMock) as probe:
            probe.return_value = (True, None)
            result = asyncio.run(streams._check_match_streams_now_unlocked("preview-1", "owner", "preview-a"))
        self.assertEqual(result["checked"], 1)
        self.assertEqual([item["source_id"] for item in result["sources"]], ["preview-a"])
        probe.assert_awaited_once_with("https://example.com/preview.m3u8", unittest.mock.ANY)

    def test_probe_groups_duplicate_urls_per_match_but_keeps_source_ids(self):
        rows = [
            {"match_id": "preview-1", "source_id": "one", "url": "https://same.example/feed.m3u8"},
            {"match_id": "preview-1", "source_id": "two", "url": "https://same.example/feed.m3u8"},
            {"match_id": "live-1", "source_id": "three", "url": "https://same.example/feed.m3u8"},
            {"match_id": "preview-1", "source_id": "four", "url": "https://other.example/feed.m3u8"},
        ]
        groups = streams.group_probe_rows_by_match_url(rows)
        self.assertEqual(len(groups), 3)
        same_match_duplicate = next(
            group for group in groups if group[0]["match_id"] == "preview-1"
            and group[0]["url"] == "https://same.example/feed.m3u8"
        )
        self.assertEqual(
            {item["source_id"] for item in same_match_duplicate},
            {"one", "two"},
        )


    def test_worker_probe_schedule_skips_sources_until_due_and_excludes_unapproved(self):
        with main.connect() as db:
            db.execute(
                """INSERT INTO stream_sources
                   (match_id,source_id,label,url,priority,approved,enabled,health,checked_at,updated_at,source_type)
                   VALUES(?,?,?,?,?,0,1,'pending',?,?, 'preview')""",
                ("preview-1", "unapproved-worker", "Unapproved", "https://example.com/unapproved-worker.m3u8",
                 2, self.checked, self.checked),
            )
            db.execute(
                """INSERT INTO stream_sources
                   (match_id,source_id,label,url,priority,approved,enabled,health,checked_at,updated_at,source_type)
                   VALUES(?,?,?,?,?,1,0,'pending',?,?, 'preview')""",
                ("preview-1", "disabled-worker", "Disabled", "https://example.com/disabled-worker.m3u8",
                 3, self.checked, self.checked),
            )
        with patch("app.streams.probe_source", new_callable=unittest.mock.AsyncMock) as probe:
            probe.return_value = (True, None)
            asyncio.run(streams._check_live_sources_unlocked())
            probe.assert_awaited_once_with("https://example.com/preview.m3u8", unittest.mock.ANY)
        with main.connect() as db:
            schedules = db.execute(
                "SELECT source_id,interval_seconds,last_decision FROM stream_probe_schedules"
            ).fetchall()
            self.assertEqual([row["source_id"] for row in schedules], ["preview-a"])
            self.assertEqual(schedules[0]["interval_seconds"], 900)
            self.assertEqual(schedules[0]["last_decision"], "healthy")
            db.execute(
                "UPDATE stream_probe_schedules SET next_probe_at=? WHERE match_id=? AND source_id=?",
                ((self.now + timedelta(hours=1)).isoformat(), "preview-1", "preview-a"),
            )
        with patch("app.streams.probe_source", new_callable=unittest.mock.AsyncMock) as probe:
            asyncio.run(streams._check_live_sources_unlocked())
            probe.assert_not_awaited()

    def test_worker_probe_schedule_uses_shorter_interval_after_degraded_probe(self):
        with patch("app.streams.probe_source", new_callable=unittest.mock.AsyncMock) as probe:
            probe.return_value = (False, "manifest validation failed")
            asyncio.run(streams._check_live_sources_unlocked())
            probe.assert_awaited_once()
        with main.connect() as db:
            schedule = db.execute(
                "SELECT interval_seconds,last_decision FROM stream_probe_schedules "
                "WHERE match_id='preview-1' AND source_id='preview-a'"
            ).fetchone()
        self.assertEqual(schedule["interval_seconds"], 300)
        self.assertEqual(schedule["last_decision"], "degraded")



    def test_worker_recovery_requires_second_successful_probe(self):
        with main.connect() as db:
            db.execute(
                "UPDATE stream_sources SET health='unhealthy',consecutive_failures=3 "
                "WHERE match_id='preview-1' AND source_id='preview-a'"
            )
        with patch("app.streams.probe_source", new_callable=unittest.mock.AsyncMock) as probe:
            probe.return_value = (True, None)
            asyncio.run(streams._check_live_sources_unlocked())
        with main.connect() as db:
            state = db.execute(
                "SELECT status,successful_probes FROM stream_recovery_verifications "
                "WHERE match_id='preview-1' AND source_id='preview-a'"
            ).fetchone()
            self.assertEqual(state["status"], "pending_verification")
            self.assertEqual(state["successful_probes"], 1)
            db.execute(
                "UPDATE stream_probe_schedules SET next_probe_at=? "
                "WHERE match_id='preview-1' AND source_id='preview-a'",
                ((self.now - timedelta(minutes=1)).isoformat(),),
            )
        with patch("app.streams.probe_source", new_callable=unittest.mock.AsyncMock) as probe:
            probe.return_value = (True, None)
            asyncio.run(streams._check_live_sources_unlocked())
        with main.connect() as db:
            state = db.execute(
                "SELECT status,successful_probes FROM stream_recovery_verifications "
                "WHERE match_id='preview-1' AND source_id='preview-a'"
            ).fetchone()
        self.assertEqual(state["status"], "verified")
        self.assertEqual(state["successful_probes"], 2)

    def test_worker_recovery_verification_fails_if_followup_probe_fails(self):
        with main.connect() as db:
            db.execute(
                "UPDATE stream_sources SET health='degraded',consecutive_failures=1 "
                "WHERE match_id='preview-1' AND source_id='preview-a'"
            )
        with patch("app.streams.probe_source", new_callable=unittest.mock.AsyncMock) as probe:
            probe.return_value = (True, None)
            asyncio.run(streams._check_live_sources_unlocked())
        with main.connect() as db:
            db.execute(
                "UPDATE stream_probe_schedules SET next_probe_at=? "
                "WHERE match_id='preview-1' AND source_id='preview-a'",
                ((self.now - timedelta(minutes=1)).isoformat(),),
            )
        with patch("app.streams.probe_source", new_callable=unittest.mock.AsyncMock) as probe:
            probe.return_value = (False, "manifest validation failed")
            asyncio.run(streams._check_live_sources_unlocked())
        with main.connect() as db:
            state = db.execute(
                "SELECT status,successful_probes FROM stream_recovery_verifications "
                "WHERE match_id='preview-1' AND source_id='preview-a'"
            ).fetchone()
        self.assertEqual(state["status"], "verification_failed")
        self.assertEqual(state["successful_probes"], 0)


    def test_scheduled_auto_live_transitions_only_with_fresh_approved_live_source(self):
        kickoff = datetime.fromisoformat(self.kickoff)
        trigger_at = kickoff - timedelta(seconds=60)
        checked_at = (trigger_at - timedelta(seconds=30)).isoformat()
        with main.connect() as db:
            db.execute(
                """INSERT INTO stream_sources
                   (match_id,source_id,label,url,priority,approved,enabled,health,checked_at,updated_at,source_type)
                   VALUES(?,?,?,?,?,1,1,'healthy',?,?, 'live')""",
                ("preview-1", "live-ready", "Live Ready", "https://example.com/live.m3u8",
                 1, checked_at, checked_at),
            )
            streams.ensure_match_auto_live_schema(db)
            db.execute(
                "INSERT INTO match_auto_live(match_id,enabled,updated_at) VALUES(?,1,?)",
                ("preview-1", checked_at),
            )
        result = streams.run_scheduled_match_live_transitions(current=trigger_at)
        self.assertEqual(result["transitioned"], 1)
        with main.connect() as db:
            match = db.execute("SELECT status,started_at FROM matches WHERE id='preview-1'").fetchone()
            auto = db.execute("SELECT enabled,last_triggered_at FROM match_auto_live WHERE match_id='preview-1'").fetchone()
        self.assertEqual(match["status"], "live")
        self.assertEqual(match["started_at"], trigger_at.isoformat())
        self.assertEqual(auto["enabled"], 0)
        self.assertIsNotNone(auto["last_triggered_at"])

    def test_scheduled_auto_live_waits_when_no_fresh_approved_live_source(self):
        kickoff = datetime.fromisoformat(self.kickoff)
        trigger_at = kickoff - timedelta(seconds=30)
        with main.connect() as db:
            streams.ensure_match_auto_live_schema(db)
            db.execute(
                "INSERT INTO match_auto_live(match_id,enabled,updated_at) VALUES(?,1,?)",
                ("preview-1", self.checked),
            )
        result = streams.run_scheduled_match_live_transitions(current=trigger_at)
        self.assertEqual(result["transitioned"], 0)
        self.assertEqual(result["waiting_for_source"], 1)
        with main.connect() as db:
            match = db.execute("SELECT status FROM matches WHERE id='preview-1'").fetchone()
        self.assertEqual(match["status"], "upcoming")

if __name__ == "__main__":
    unittest.main()


class SourceHealthProbeLockTests(unittest.IsolatedAsyncioTestCase):
    async def test_overlapping_health_checks_are_serialized(self):
        active = 0
        peak_active = 0
        completed = []

        async def operation(label):
            nonlocal active, peak_active
            active += 1
            peak_active = max(peak_active, active)
            await asyncio.sleep(0.01)
            completed.append(label)
            active -= 1
            return label

        first = asyncio.create_task(
            streams.run_exclusive_source_health_check(lambda: operation("worker"))
        )
        second = asyncio.create_task(
            streams.run_exclusive_source_health_check(lambda: operation("manual"))
        )
        self.assertEqual(await asyncio.gather(first, second), ["worker", "manual"])
        self.assertEqual(peak_active, 1)
        self.assertEqual(set(completed), {"worker", "manual"})


class DistributedSourceHealthProbeLockTests(unittest.IsolatedAsyncioTestCase):
    async def test_configured_redis_lock_wraps_health_check(self):
        from unittest.mock import AsyncMock, patch

        class FakeLock:
            def __init__(self):
                self.acquired = False
                self.released = False

            async def acquire(self):
                self.acquired = True
                return True

            async def extend(self, additional_time, replace_ttl=False):
                return self.acquired

            async def release(self):
                self.released = True
                self.acquired = False

        class FakeRedis:
            def __init__(self):
                self.lock_instance = FakeLock()
                self.closed = False

            def lock(self, name, timeout, blocking_timeout):
                self.lock_args = (name, timeout, blocking_timeout)
                return self.lock_instance

            async def aclose(self):
                self.closed = True

        fake_redis = FakeRedis()
        calls = []

        async def operation():
            calls.append("ran")
            return "ok"

        with patch.dict(os.environ, {"CRICKET_GURU_REDIS_URL": "redis://localhost:6379/0"}):
            with patch("redis.asyncio.Redis.from_url", return_value=fake_redis) as factory:
                result = await streams.run_exclusive_source_health_check(operation)

        self.assertEqual(result, "ok")
        self.assertEqual(calls, ["ran"])
        self.assertTrue(fake_redis.lock_instance.acquired is False)
        self.assertTrue(fake_redis.lock_instance.released)
        self.assertTrue(fake_redis.closed)
        self.assertEqual(
            fake_redis.lock_args,
            ("cricket_guru:locks:stream-health-probe", 90, 120),
        )
        factory.assert_called_once()

    async def test_redis_error_fails_closed_without_local_fallback(self):
        from unittest.mock import patch

        calls = []

        async def operation():
            calls.append("ran")
            return "unsafe-local-fallback"

        with patch.dict(os.environ, {"CRICKET_GURU_REDIS_URL": "redis://unavailable:6379/0"}):
            with patch("redis.asyncio.Redis.from_url", side_effect=OSError("unavailable")):
                with self.assertRaises(OSError):
                    await streams.run_exclusive_source_health_check(operation)

        self.assertEqual(calls, [])


    async def test_lost_redis_lease_cancels_active_probe(self):
        from unittest.mock import patch

        started = asyncio.Event()
        cancelled = asyncio.Event()

        class FakeLock:
            def __init__(self):
                self.released = False

            async def acquire(self):
                return True

            async def extend(self, additional_time, replace_ttl=False):
                return False

            async def release(self):
                self.released = True

        class FakeRedis:
            def __init__(self):
                self.lock_instance = FakeLock()
                self.closed = False

            def lock(self, name, timeout, blocking_timeout):
                return self.lock_instance

            async def aclose(self):
                self.closed = True

        fake_redis = FakeRedis()

        async def operation():
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise

        with patch("redis.asyncio.Redis.from_url", return_value=fake_redis):
            with patch.object(streams, "_SOURCE_HEALTH_REDIS_RENEW_SECONDS", 0.001):
                with self.assertRaisesRegex(RuntimeError, "renewal failed"):
                    await streams._run_with_redis_source_health_lock(
                        operation, "redis://localhost:6379/0"
                    )

        self.assertTrue(started.is_set())
        self.assertTrue(cancelled.is_set())
        self.assertTrue(fake_redis.lock_instance.released)
        self.assertTrue(fake_redis.closed)


@unittest.skipUnless(
    os.getenv("CRICKET_GURU_TEST_REDIS_URL"),
    "Set CRICKET_GURU_TEST_REDIS_URL to run real shared-Redis lock contention test",
)
class RedisSourceHealthLockIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_independent_redis_clients_never_run_probes_concurrently(self):
        redis_url = os.environ["CRICKET_GURU_TEST_REDIS_URL"]
        active = 0
        peak_active = 0

        async def operation():
            nonlocal active, peak_active
            active += 1
            peak_active = max(peak_active, active)
            try:
                await asyncio.sleep(0.05)
            finally:
                active -= 1

        await asyncio.gather(
            streams._run_with_redis_source_health_lock(operation, redis_url),
            streams._run_with_redis_source_health_lock(operation, redis_url),
        )
        self.assertEqual(peak_active, 1)

"""Tests for the public broadcast inbox and Owner-authenticated push sending."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from app import notifications, security


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {
            "CRICKET_GURU_DB_PATH": str(Path(self.temp.name) / "notifications.sqlite3"),
            "CRICKET_GURU_OWNER_TOKEN": "owner-secret",
            "CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_JSON": "",
            "CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_PATH": "",
        }, clear=False)
        self.env.start()
        security.set_emergency_lock(False)

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_status_is_owner_only(self):
        result = notifications.notification_status("Bearer owner-secret")
        self.assertFalse(result["configured"])
        self.assertEqual(result["inbox_count"], 0)
        self.assertFalse(result["credentials_stored_on_server"])
        self.assertEqual(result["delivery_mode"], "inbox_only")
        with self.assertRaises(HTTPException) as caught:
            notifications.notification_status("Bearer wrong")
        self.assertEqual(caught.exception.status_code, 401)

    def test_send_persists_broadcast_without_firebase_credentials(self):
        payload = notifications.PushNotificationInput(title=" Match live ", body=" Watch now ")
        result = notifications.send_notification(payload, "Bearer owner-secret")
        self.assertTrue(result["ok"])
        self.assertTrue(result["stored"])
        self.assertEqual(result["push_delivery"], "inbox_only")
        feed = notifications.list_notifications()
        self.assertEqual(feed["notifications"][0]["title"], "Match live")
        self.assertEqual(feed["notifications"][0]["body"], "Watch now")

    def test_send_uses_fcm_topic_and_also_persists(self):
        os.environ["CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_JSON"] = '{"project_id":"test"}'
        payload = notifications.PushNotificationInput(title="Match live", body="Watch now")
        with patch.object(notifications, "send_topic_notification", return_value="projects/test/messages/1") as sender:
            result = notifications.send_notification(payload, "Bearer owner-secret")
        sender.assert_called_once_with("Match live", "Watch now", "cricket_guru_general")
        self.assertEqual(result["push_delivery"], "sent_to_fcm")
        self.assertEqual(result["message_id"], "projects/test/messages/1")
        self.assertEqual(len(notifications.list_notifications()["notifications"]), 1)

    def test_upcoming_to_live_status_alert_is_deduplicated(self):
        first = notifications.publish_match_status_change(
            "match-live", "Bangladesh vs India", "upcoming", "live", "2026-12-05T12:00:00+00:00"
        )
        duplicate = notifications.publish_match_status_change(
            "match-live", "Bangladesh vs India", "upcoming", "live", "2026-12-05T12:00:00+00:00"
        )
        self.assertTrue(first["published"])
        self.assertFalse(duplicate["published"])
        feed = notifications.list_notifications()
        self.assertEqual(len(feed["notifications"]), 1)
        self.assertEqual(feed["notifications"][0]["title"], "MATCH LIVE: Bangladesh vs India")

    def test_live_to_finished_status_alert_and_unsupported_transition(self):
        result = notifications.publish_match_status_change(
            "match-finished", "Bangladesh vs India", "live", "finished", "2026-12-05T13:00:00+00:00"
        )
        ignored = notifications.publish_match_status_change(
            "match-other", "Bangladesh vs India", "upcoming", "finished", "2026-12-05T13:00:00+00:00"
        )
        self.assertTrue(result["published"])
        self.assertEqual(ignored["reason"], "transition_not_notifiable")
        feed = notifications.list_notifications()
        self.assertEqual(len(feed["notifications"]), 1)
        self.assertEqual(feed["notifications"][0]["title"], "MATCH FINISHED: Bangladesh vs India")

    def test_schedule_change_alert_is_deduplicated_and_uses_new_time(self):
        first = notifications.publish_match_schedule_change(
            "match-schedule", "Bangladesh vs India",
            "2026-12-06T10:00:00+00:00", "2026-12-06T11:00:00+00:00",
        )
        duplicate = notifications.publish_match_schedule_change(
            "match-schedule", "Bangladesh vs India",
            "2026-12-06T10:00:00+00:00", "2026-12-06T11:00:00+00:00",
        )
        self.assertTrue(first["published"])
        self.assertFalse(duplicate["published"])
        feed = notifications.list_notifications()
        self.assertEqual(len(feed["notifications"]), 1)
        self.assertIn("11:00:00", feed["notifications"][0]["body"])

    def test_schedule_change_ignores_unchanged_or_missing_time(self):
        unchanged = notifications.publish_match_schedule_change(
            "match-schedule", "Match", "2026-12-06T10:00:00+00:00", "2026-12-06T10:00:00+00:00",
        )
        missing = notifications.publish_match_schedule_change("match-schedule", "Match", "2026-12-06T10:00:00+00:00", "")
        self.assertEqual(unchanged["reason"], "schedule_not_changed_or_new_time_missing")
        self.assertEqual(missing["reason"], "schedule_not_changed_or_new_time_missing")
        self.assertEqual(notifications.list_notifications()["notifications"], [])

    def test_newly_announced_kickoff_time_is_a_schedule_change(self):
        result = notifications.publish_match_schedule_change(
            "match-new-time", "Team A vs Team B", "", "2026-12-06T11:00:00+00:00",
        )
        self.assertTrue(result["published"])
        self.assertIn("Previous kickoff: TBA", notifications.list_notifications()["notifications"][0]["body"])

    def test_kickoff_reminder_publishes_once_only_inside_due_window(self):
        now = notifications.datetime.fromisoformat("2026-12-05T09:59:59+00:00")
        kickoff = "2026-12-05T10:30:00+00:00"
        early = notifications.publish_kickoff_reminder("m1", "Match", kickoff, 30, now=now)
        self.assertEqual(early["reason"], "not_due")
        due = notifications.publish_kickoff_reminder(
            "m1", "Match", kickoff, 30,
            now=notifications.datetime.fromisoformat("2026-12-05T10:00:30+00:00"),
        )
        duplicate = notifications.publish_kickoff_reminder(
            "m1", "Match", kickoff, 30,
            now=notifications.datetime.fromisoformat("2026-12-05T10:00:45+00:00"),
        )
        self.assertTrue(due["published"])
        self.assertFalse(duplicate["published"])
        self.assertEqual(len(notifications.list_notifications()["notifications"]), 1)

    def test_kickoff_reminder_rejects_naive_time_and_unsupported_offset(self):
        naive = notifications.publish_kickoff_reminder(
            "m1", "Match", "2026-12-05T10:30:00", 30,
            now=notifications.datetime.fromisoformat("2026-12-05T10:00:00+00:00"),
        )
        unsupported = notifications.publish_kickoff_reminder(
            "m1", "Match", "2026-12-05T10:30:00+00:00", 10,
            now=notifications.datetime.fromisoformat("2026-12-05T10:20:00+00:00"),
        )
        self.assertEqual(naive["reason"], "schedule_timezone_missing")
        self.assertEqual(unsupported["reason"], "unsupported_reminder_offset")

    def test_score_update_publishes_inbox_and_deduplicates_repeats(self):
        teams = [
            {"team_name": "Bangladesh", "score": "100/2", "overs": "12.0"},
            {"team_name": "India", "score": "99/3", "overs": "11.4"},
        ]
        first = notifications.publish_score_update("match-1", "Bangladesh vs India", teams)
        duplicate = notifications.publish_score_update("match-1", "Bangladesh vs India", teams)
        self.assertTrue(first["published"])
        self.assertEqual(first["push_delivery"], "inbox_only")
        self.assertFalse(duplicate["published"])
        self.assertEqual(duplicate["reason"], "duplicate")
        feed = notifications.list_notifications()
        self.assertEqual(len(feed["notifications"]), 1)
        self.assertIn("Bangladesh: 100/2 (12.0 ov)", feed["notifications"][0]["body"])

    def test_score_update_sends_fcm_when_configured(self):
        os.environ["CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_JSON"] = '{"project_id":"test"}'
        teams = [{"team_name": "Bangladesh", "score": "101/2", "overs": "12.1"}]
        with patch.object(notifications, "send_topic_notification", return_value="projects/test/messages/2") as sender:
            result = notifications.publish_score_update("match-2", "Bangladesh vs India", teams)
        sender.assert_called_once_with(
            "Score Update: Bangladesh vs India", "Bangladesh: 101/2 (12.1 ov)", "cricket_guru_score_updates"
        )
        self.assertEqual(result["push_delivery"], "sent_to_fcm")
        self.assertEqual(len(notifications.list_notifications()["notifications"]), 1)

    def test_status_alert_uses_match_status_topic(self):
        os.environ["CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_JSON"] = '{"project_id":"test"}'
        with patch.object(notifications, "send_topic_notification", return_value="projects/test/messages/3") as sender:
            result = notifications.publish_match_status_change(
                "match-topic", "Team A vs Team B", "upcoming", "live", "2026-12-05T12:00:00+00:00"
            )
        sender.assert_called_once_with(
            "MATCH LIVE: Team A vs Team B",
            "The match has started. Open Cricket Guru to follow the live match.",
            "cricket_guru_match_status",
        )
        self.assertEqual(result["push_delivery"], "sent_to_fcm")

    def test_schedule_and_kickoff_alerts_use_their_own_topics(self):
        os.environ["CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_JSON"] = '{"project_id":"test"}'
        with patch.object(notifications, "send_topic_notification", return_value="message") as sender:
            schedule = notifications.publish_match_schedule_change(
                "m-schedule-topic", "Match", "2026-12-06T10:00:00+00:00", "2026-12-06T11:00:00+00:00"
            )
            kickoff = notifications.publish_kickoff_reminder(
                "m-kickoff-topic", "Match", "2026-12-05T10:30:00+00:00", 30,
                now=notifications.datetime.fromisoformat("2026-12-05T10:00:30+00:00"),
            )
        self.assertTrue(schedule["published"])
        self.assertTrue(kickoff["published"])
        self.assertEqual(sender.call_args_list[0].args[2], "cricket_guru_schedule_changes")
        self.assertEqual(sender.call_args_list[1].args[2], "cricket_guru_kickoff_reminders")

    def test_public_feed_clamps_limit(self):
        for title in ("One", "Two"):
            notifications.send_notification(
                notifications.PushNotificationInput(title=title, body="Message"),
                "Bearer owner-secret",
            )
        self.assertEqual(len(notifications.list_notifications(limit=0)["notifications"]), 1)

    def test_public_feed_is_bounded_and_newest_first(self):
        for title in ("One", "Two", "Three"):
            notifications.send_notification(
                notifications.PushNotificationInput(title=title, body="Message"),
                "Bearer owner-secret",
            )
        result = notifications.list_notifications(limit=2)
        self.assertEqual([item["title"] for item in result["notifications"]], ["Three", "Two"])


if __name__ == "__main__":
    unittest.main()

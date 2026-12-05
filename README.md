# CRICFY TV

Live Sports Streaming Application

Built with Flutter.


## Viewer notification preferences

- The Flutter Notification Center exposes a Notification Settings screen.
- Preferences are stored locally on each device with SharedPreferences; each category is independently enabled by default.
- Firebase Messaging subscribes the device to category topics and unsubscribes disabled categories. The legacy `cricfy_tv_all` topic is unsubscribed during initialization.
- Topic routing: `cricfy_tv_general` (owner broadcast), `cricfy_tv_score_updates`, `cricfy_tv_match_status`, `cricfy_tv_schedule_changes`, and `cricfy_tv_kickoff_reminders`.
- Preferences affect push delivery only. The shared in-app broadcast inbox remains global and may show alerts regardless of push preferences.
- Firebase/Android configuration and notification permission are required for push topic delivery. If Firebase is unavailable, the preference remains saved locally and topic synchronization is retried at the next app initialization.
- These are device-level preferences, not a cross-device account profile.

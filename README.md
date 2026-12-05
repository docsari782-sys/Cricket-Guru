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

## Telegram Owner discovery review commands

- `/discovery_pending [LIMIT]` lists pending candidates for Owner review. It displays match, candidate ID, label, host, quality, and discovery method without echoing the full URL.
- `/discovery_accept DISCOVERY_ID [NOTE]` and `/discovery_reject DISCOVERY_ID [NOTE]` create a user-bound, one-time confirmation request. The Owner must send `/confirm CODE` before the review is applied.
- Accepting a discovery candidate does not register it as a playback source. Use `/discovery_register DISCOVERY_ID` as a separate confirmed action.
- Registration is allowed only for accepted candidates and creates a source with `approved=0` and `health=pending`. It is not viewer-eligible; normal health checks and explicit source approval are still required.
- All requests and confirmed outcomes are recorded in the Telegram Admin Audit log. These commands use the existing configured Telegram Owner identity and server-held Owner token.

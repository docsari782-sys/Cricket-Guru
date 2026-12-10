# Cricket Guru

Live Sports Streaming Application — Cricket Guru

Built with Flutter.


## Worker slow-phase Telegram alert delivery

- Worker Phase Failed alerts, Slow Phase warnings, and Recovery notices are inserted into the existing `telegram_notification_outbox`; no separate queue is created.
- A phase failure alert contains only the phase name and exception type, not raw exception text, credentials, or request payloads. The same outbox deduplication, retry, and retention controls are reused.
- The stable alert ID deduplicates repeated queue attempts for the same phase execution. Existing bounded exponential retry (60 seconds up to one hour) is reused.
- The Worker resumes shared outbox delivery on its normal cycle, including when sports automation is stopped or maintenance mode is enabled. A best-effort background delivery task also retries the specific alert while the process remains running.
- Owner-only `GET /v1/telegram/notification-outbox?limit=50` exposes recent Worker Failure, Slow Phase, and Recovery alert status, attempts, next retry, sent time, and sanitized delivery error. It does not return raw payloads or credentials.
- The main Flutter Admin Panel includes **Worker Alert Delivery History** beside Worker Activity. The view uses the existing 12-hour outbox retention policy; it does not create a separate history store.
- This is repository-level functionality. For Docker Compose deployment, set `CRICKET_GURU_TELEGRAM_ENABLED=1`, `CRICKET_GURU_TELEGRAM_BOT_TOKEN`, `CRICKET_GURU_TELEGRAM_CHAT_ID`, and `CRICKET_GURU_TELEGRAM_OWNER_USER_ID` in the private host-side `.env` file. Compose passes these variables into the API container; `.env.production.example` keeps Telegram disabled and secrets blank by default.
- Never commit the private `.env` file or put Bot Token/Owner identifiers in Flutter or public configuration. Actual delivery still requires a deployed server, valid credentials, and successful Telegram connectivity.

## Viewer notification preferences

- The Flutter Notification Center exposes a Notification Settings screen.
- Preferences are stored locally on each device with SharedPreferences; each category is independently enabled by default.
- Firebase Messaging subscribes the device to category topics and unsubscribes disabled categories. The legacy `cricket_guru_tv_all` topic is unsubscribed during initialization.
- Topic routing: `cricket_guru_tv_general` (owner broadcast), `cricket_guru_tv_score_updates`, `cricket_guru_tv_match_status`, `cricket_guru_tv_schedule_changes`, and `cricket_guru_tv_kickoff_reminders`.
- Preferences affect push delivery only. The shared in-app broadcast inbox remains global and may show alerts regardless of push preferences.
- Firebase/Android configuration and notification permission are required for push topic delivery. If Firebase is unavailable, the preference remains saved locally and topic synchronization is retried at the next app initialization.
- These are device-level preferences, not a cross-device account profile.

## Telegram Owner discovery review commands

- `/match_source_add MATCH_ID|SOURCE_ID|LABEL|URL|PRIORITY|preview` attaches an unapproved preview source; omit the final field for a normal live source. Confirm with `/confirm CODE`; the source remains unapproved until separately reviewed.
- `/discovery_pending [LIMIT]` lists pending candidates for Owner review. It displays match, candidate ID, label, host, quality, and discovery method without echoing the full URL.
- `/discovery_accept DISCOVERY_ID [NOTE]` and `/discovery_reject DISCOVERY_ID [NOTE]` create a user-bound, one-time confirmation request. The Owner must send `/confirm CODE` before the review is applied.
- Accepting a discovery candidate does not register it as a playback source. Use `/discovery_register DISCOVERY_ID` as a separate confirmed action.
- Registration is allowed only for accepted candidates and creates a source with `approved=0` and `health=pending`. It is not viewer-eligible; normal health checks and explicit source approval are still required.
- All requests and confirmed outcomes are recorded in the Telegram Admin Audit log. These commands use the existing configured Telegram Owner identity and server-held Owner token.

## Owner-approved AI operation proposals

- The Owner-only `POST /v1/ai/operations/propose` endpoint and Telegram `/ai_action INSTRUCTION` command translate one natural-language request into a strict allowlisted action proposal.
- The currently supported AI actions are `bot_start`, `bot_stop`, `maintenance_on`, `maintenance_off`, `stream_priority_set`, `stream_source_approve`, `stream_source_enable`, `stream_source_disable`, `match_status_set`, `match_schedule_set`, `discovery_accept`, `discovery_reject`, and `discovery_register`. Every stream action requires exact match and source IDs. Approval/enable additionally require the source to be healthy with fresh health evidence; enable requires prior approval. Match status/schedule actions require an exact match ID and use compare-and-set against the state captured when the proposal was created. Schedule changes require an explicit ISO-8601 timestamp with timezone; no kickoff time is inferred. Discovery review/register actions require the exact candidate ID and expected current review state. Registration always creates a source with `approved=false` and `health=pending`, so it is not viewer-eligible.
- AI never receives tools or direct privileged execution access. Unsupported or ambiguous requests (including live publication, match status changes, schedule edits, discovery and registration) are rejected without creating an approval.
- Every supported proposal remains pending for explicit Owner confirmation. Telegram approval/cancellation commands are `/ai_action_approve ACTION_ID|CODE` and `/ai_action_cancel ACTION_ID`; the existing approval service revalidates exact-match source health before approving/enabling a source or changing its priority.
- The one-time confirmation expires after five minutes. Proposals are audit logged by the existing approval store. AI prompt/response text and provider credentials are not persisted by this proposal flow.


## Trusted automatic match status engine

- The existing background live-score worker also runs the separate trusted match-status poller. It is opt-in and is controlled by the Owner from the main Flutter Admin Panel. It defaults to off and requires the shared encrypted HTTPS Live Score Provider to be configured and enabled.
- The poller reuses the encrypted Owner-configured live-score provider endpoint/token. It queries exact upcoming/live match IDs, with an 8-second timeout, redirects and environment proxies disabled, and a 64 KB response cap.
- Provider response contract: JSON fields `match_id`, `status`, and non-empty `source`; for a finished status, `finished_at` is mandatory ISO-8601 with an explicit timezone. The provider must return the exact requested match ID.
- Only upcoming-to-live and live-to-finished transitions are accepted. Unknown/postponed/abandoned values, wrong IDs, missing/naive finish timestamps, provider failures, and unsupported transitions do not change status. A database compare-and-set prevents overwriting a concurrent Owner edit.
- Finished time is stored from the provider timestamp normalized to UTC; the server never invents it. Existing match-status notifications are published only after a successful database transition.
- The Owner control and sync-health record are stored in the existing server settings table. The Admin Panel shows provider readiness, last attempt, checked/changed/rejected counts, and the latest issue. Provider compatibility, deployment, and live operation have not been verified by this repository change.


## Match preview and automatic live handoff

- Stream sources support `source_type=preview` or `source_type=live`; existing records migrate to `live` by default.
- Preview feeds are returned only for an exact upcoming match from ten minutes before until ten minutes after its timezone-aware scheduled kickoff. This grace period supports delayed kickoffs while trusted status remains Upcoming. Sources must be explicitly approved, enabled, healthy, and probed within the last 180 seconds. Pending/unapproved sources are never returned.
- The background source health worker probes upcoming preview sources from ten minutes before until ten minutes after kickoff, so a delayed start does not leave a preview source unmonitored. Normal live source delivery remains restricted to matches with status `live` and `source_type=live`.
- The existing Main Flutter Admin Panel **Match Stream Source Manager** now includes a `Source Type` selector (`Actual Live Source` / `Pre-match Preview Source`). Its existing Load Sources list displays source type, approval state, health, enabled state, priority, quality variants and recent health changes. The existing source add/update API carries the selected type; no duplicate manager or approval workflow is created.
- The Match Details screen offers **WATCH PREVIEW** only when an eligible preview feed exists. The Player ignores embedded/bundled URLs for upcoming matches and loads only server-approved preview feeds.
- While preview is playing, the Player checks trusted match metadata every ten seconds. Once the server confirms the exact match as live and at least one approved, healthy live source is available, playback switches to the live source. If no live source is ready, the preview continues and the Player retries; no unapproved source is exposed.
- Source creation uses the existing authenticated `POST /v1/matches/{match_id}/streams` API with `source_type=preview` or `source_type=live`. New sources default to `approved=false` and require the existing Owner approval and health workflow.
- Player failover and the 30-second network retry already exist. During a pre-live Preview session, source-list exhaustion and manual/automatic retry now refresh the approved, healthy Preview endpoint instead of the live-only stream endpoint. Once trusted status becomes Live, the existing live-source handoff and live failover path remain in control.
- On app resume, the Player immediately re-checks trusted status for a Preview session or refreshes approved healthy live sources for a Live match, rather than waiting for the next periodic check or a playback failure. Existing foreground watchdog, buffering recovery, channel health refresh, and 30-second retry behavior remain in place.

- The Player now listens for Wi-Fi/mobile-data connectivity transitions with a short debounce. When a usable connection returns, it refreshes the existing approved Preview or Live/Channel source list; it does not interrupt a healthy active stream. If all sources had failed, it invokes the existing retry flow. The listener and pending debounce are disposed with the Player screen. This is client-side recovery assistance, not a guarantee of network or stream availability.

- Playback Watchdog also detects a decoder that silently stops after playback has started, even when no buffering/error event arrives. It waits 12 seconds before recovery and ignores deliberate user pauses; the existing 18-second stalled-position, buffering timeout, quality fallback, and source failover remain in place.

- When all approved playback sources fail, the existing retry loop now uses bounded exponential backoff (30s, 60s, 120s, 240s, then max 300s) instead of retrying the full source list every 30 seconds indefinitely. A 45-second stable playback period resets the backoff. Manual retry remains immediate, and retry is not started concurrently with stall recovery.

- The existing Player failover now deduplicates exact source URLs when loading Preview/Live/Channel candidates, retrying, or refreshing an exhausted list. If multiple provider source IDs point to the same URL, that URL is attempted only once per retry cycle; the first occurrence retains the provider's priority order.


- Server stream health checks now probe an exact duplicate URL once per match in both scheduled worker checks and the Owner's manual recheck. Each registered source ID still receives its own health state, consecutive-failure count, health history and recovery notification; URLs shared across different matches remain separate probe groups.

- Scheduled stream health checks, Telegram `/check`, and Admin manual stream rechecks now share a process-local async lock. Concurrent entry points wait their turn instead of probing the same feed at the same time; exact duplicate URLs are still grouped within each check cycle. This protects one server process and is not a distributed lock across multiple server instances.


## Stream health coordination and multi-instance deployment

Stream health checks share one coordination entry point. A process-local async lock serializes scheduled, Telegram and Admin checks inside one process. If `CRICKET_GURU_REDIS_URL` is configured, the same entry point also acquires the shared Redis lease lock (`cricket_guru:locks:stream-health-probe`, 90-second lease, renewal every 25 seconds) so independent server instances coordinate their health probes. Redis connection, acquisition or renewal failures fail closed rather than silently falling back to a local-only lock. Without Redis, only single-process serialization is available; do not horizontally scale the health-check worker.

The Owner-only `GET /v1/admin/production-readiness` preflight now checks Redis with a bounded PING when `CRICKET_GURU_REDIS_URL` is configured. If Redis is absent, it reports single-process mode as informational; if configured but unreachable, it reports a readiness issue. This is an application-level connectivity check, not proof of failover resilience or cross-host correctness. Use the optional `CRICKET_GURU_TEST_REDIS_URL` test setting with a dedicated non-production Redis database to run the real two-client contention integration test. SQLite WAL databases should remain on storage that supports SQLite locking; do not treat a network-mounted SQLite file as a general multi-host database.

## Production Safety Operations

The production safety runbook documents Owner security, legal stream-source approval, disaster recovery, cost controls, release gates, and known deployment prerequisites: [docs/production-safety-operations.md](docs/production-safety-operations.md).


## Broad web-search match discovery

- The server can optionally search the worldwide web through the Brave Search API for exact upcoming/live match titles.
- Configure `CRICKET_GURU_BRAVE_SEARCH_API_KEY` only in the private server environment/secret manager. The key is never sent to Flutter or stored in the repository.
- Searches run at most once every 15 minutes, recheck each match no more than hourly, cover up to eight matches per scan, and stop at 120 API queries per UTC day.
- Results are stored only in the existing Owner Pending Discovery queue. They are not automatically registered, approved, enabled, or shown to viewers.
- The Main Admin Panel includes **Internet-wide Search Status**. If the key is missing, this feature remains disabled; configured M3U/JSON feed discovery continues independently.
- Only HTTPS direct playlist-manifest URLs ending in .m3u8, .m3u, or .mpd are admitted; credential-bearing URLs and non-manifest pages are rejected. These are still unverified candidates, not proof of playback rights. Owner review and the existing source health/approval workflow remain mandatory.


## Global cricket and football source discovery (read-only preview)

- Owner-only `GET /v1/admin/sports/partner-sources/preview` now checks allowlisted public pages for ICC and FIFA (official source tier), plus ESPNcricinfo, Cricbuzz, and Sofascore cricket/football pages (secondary cross-check tier).
- The preview accepts only structured event records with explicit home/away teams and an absolute, timezone-aware kickoff. It preserves sport, source tier, provider identity, and UTC kickoff.
- Reuters Sports, ESPN, ESPNcricinfo, and Cricbuzz are listed as news research sources. This is a source directory, not a licensed news feed or an automatic article importer.
- The endpoint is Owner-authenticated and read-only: it performs zero database writes and does not change match records or public Viewer responses. It does not bypass paywalls, login, bot challenges, rate limits, or other access controls.
- This is the initial source-discovery foundation, not complete global live-score/fixture/news coverage. Pages that do not expose supported structured event data will return no parsed events. A licensed/authorized live data provider and a separately reviewed ingestion/publication workflow are still required before claiming worldwide completeness or publishing scores/results to viewers.

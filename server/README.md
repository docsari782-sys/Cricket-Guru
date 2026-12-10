# Cricket Guru Automation Service

A small server-side foundation for the Cricket Guru 24/7 automation bot.

## Run locally

Python 3.11+ is recommended.

```bash
cd server
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export CRICKET_GURU_ADMIN_TOKEN="replace-with-a-long-random-secret"
uvicorn app.main:app --host 0.0.0.0 --port 8080
```

On Windows, activate the virtual environment with `.venv\\Scripts\\activate`.

## Required production settings

- `CRICKET_GURU_ADMIN_TOKEN`: long random secret; never commit it or put it in the Flutter app.
- `CRICKET_GURU_DB_PATH`: persistent disk path for SQLite, e.g. `/var/lib/cricket_guru/bot.sqlite3`.
- `CRICKET_GURU_WORKER_INTERVAL_SECONDS`: worker interval (minimum 15 seconds).
- `CRICKET_GURU_VERIFIER_URL`: HTTPS endpoint for a trusted match-verification provider. Leave unset until a provider is selected.
- `CRICKET_GURU_VERIFIER_TOKEN`: optional bearer token for that provider.
- `CRICKET_GURU_VERIFIER_CHECK_INTERVAL_SECONDS`: retry interval for unverified finished matches (minimum 60 seconds; default 300).

Use a process manager/container restart policy (systemd, Docker restart policy, or the host's equivalent) so the service restarts after a crash or server reboot. Use HTTPS via a reverse proxy. Back up the persistent database.

## Initial API

- `GET /health`: public process health.
- `GET /v1/matches`: public, read-only match catalogue for the mobile Home Screen (supports `limit` and optional `status` filters; never returns stream URLs).
- `GET /v1/announcement`: public Home Screen announcement configuration; `PUT /v1/announcement` is Owner-authenticated and controls message visibility and an optional HTTP(S) link.
- `GET /v1/bot/status`: authenticated bot status and recent events.
- `POST /v1/bot/control`: authenticated start/stop/maintenance commands.
- `PUT /v1/matches`: authenticated match upsert.
- `POST /v1/matches/{id}/verification`: authenticated explicit finished-match verification.
- `POST /v1/matches/{id}/verify-now`: ask the configured trusted provider to verify this exact finished match.
- `GET /v1/events`: authenticated audit log.

Send admin requests with `Authorization: Bearer <CRICKET_GURU_ADMIN_TOKEN>`.

## Safety and current scope

The worker runs independently of the mobile app and checks on a schedule. It removes a match marked `finished` once its valid `finished_at` timestamp is at least 12 hours old. Live and upcoming matches are never removed by this policy; finished records without a valid timestamp are retained and logged for review. Match-linked stream sources, playback feedback, runtime events, health transitions, simulation records, proposals, alerts and Telegram outbox items are deleted with the match.

The external match-result verifier adapter is now implemented. Configure `CRICKET_GURU_VERIFIER_URL` only after selecting a trusted provider. The provider must return JSON with the exact `match_id`, `status: "finished"`, `verified: true`, and a non-empty `source` (at least 2 characters). A mismatch, timeout, invalid response, or missing provider is treated as unverified; the match is retained. The adapter sends `match_id`, `title`, and `sport` as query parameters and never accepts a provider URL from an app request.

Firebase synchronization, Telegram integration, ChatGPT API integration, stream checker, and production deployment remain separate next steps. Until a provider and server are configured and deployed, this service does not claim to independently discover or verify real-world match results. A server process must be deployed on an always-on host for true 24/7 operation.


## Global live-source discovery intake (foundation)

The Owner-only discovery review queue accepts candidate URLs from a separately
configured discovery agent. It is an intake/review foundation, not a global
internet crawler and not an automatic source provider.

- `POST /v1/discovery/sources`: authenticated discovery-agent submission.
  Configure `CRICKET_GURU_DISCOVERY_TOKEN` only on the server and on a trusted,
  separately operated agent. Submissions must reference an existing live
  Match ID and pass the same public HTTP(S) URL safety validation used by the
  stream registry.
- `GET /v1/discovery/sources/admin?status=pending&limit=100`: Owner-only
  review queue. Status can be pending, accepted, rejected, or all.
- `POST /v1/discovery/sources/{discovery_id}/review`: Owner-only one-time
  accept/reject decision.

New candidates are always pending and are never returned to viewers. Accepting
a candidate only marks it reviewed; it does not register it in the match stream
registry, mark it healthy, approve it for playback, or change Player behavior.
A separate source registration, health probe, and explicit stream approval
remain required. Duplicate submissions for the same exact Match ID and URL are
idempotent. Evidence is allowlisted and bounded; credentials and request
headers are not stored. Candidate records expire after 12 hours.

This does not discover every URL on the internet. A trusted discovery agent
must be integrated with permitted provider APIs, licensed source catalogs, or
other authorized directories. No broad crawling of private sources, DRM
circumvention, or access-control bypass is performed. The current server
change supplies secure intake and review only; no provider adapter, agent
deployment, regional probe network, or automatic discovery is configured yet.

## Per-match stream registry and monitoring

- `POST /v1/matches/{match_id}/streams` (admin): register or update a source with `source_id`, `label`, `url`, `priority`, and `approved`.
- `GET /v1/matches/{match_id}/streams` (viewer): returns only approved, enabled sources whose latest health state is healthy, ordered by priority (maximum 10).
- `GET /v1/matches/{match_id}/streams/admin` (admin): inspect all sources and their health/failure history.

The worker checks sources attached to live matches on its normal cycle, with a concurrency limit. It uses a short bounded HTTP range request, does not follow redirects, and rejects local/private/reserved network destinations. Three consecutive probe failures mark a source unhealthy; records are retained for audit and can be re-enabled by an admin update. A successful HTTP probe confirms endpoint reachability only, not that a media decoder can play the stream; client playback feedback and real end-to-end playback tests are still needed.

Register only URLs belonging to the exact match ID. A source must be explicitly approved before it can be returned to viewers. The current registry does not automatically discover new provider URLs or integrate with a particular IPTV panel; those require that provider's documented API and credentials configured securely on the server.


## Flutter player source endpoint

Build the Android app with the deployed public API base URL supplied at build time, for example:

```bash
flutter build apk --release --dart-define=CRICKET_GURU_API_BASE_URL=https://YOUR-API-HOST
```

The player requests `GET /v1/matches/{match_id}/streams` and appends returned healthy URLs to that match's local primary/backup list. The API base URL must be the HTTPS origin (or a configured path prefix), without a trailing endpoint path. If it is not configured or the server is unavailable, the player continues with its locally supplied URLs. Do not put the admin token in the app; the viewer endpoint is read-only and exposes only approved healthy sources.


- `PATCH /v1/matches/{match_id}/streams/{source_id}` (admin): enable/disable a source, change approval, or change priority.

The Flutter Admin Panel's **Match Stream Source Manager** uses the API base URL compiled with `--dart-define=CRICKET_GURU_API_BASE_URL=https://YOUR-API-HOST`. It lets an administrator list a match's sources, add/update a source, and disable a source. The admin token is entered at runtime and kept only in the current screen's memory; never compile it into the APK. Viewer requests do not need the admin token.


## Player-side playback recovery

The Flutter player now watches decoded playback position in addition to Better Player buffering/error events. If playback is reported as active but the decoded position does not advance for 18 seconds, it attempts the next match-specific source. A buffering episode lasting 14 seconds also triggers failover. If every known source fails, the player automatically schedules another attempt after 30 seconds: it refreshes the server-approved source list and retries the same match/channel without requiring the viewer to press Retry. If the app is backgrounded, the pending retry is cancelled and is rescheduled on return to the foreground. A successful playback event cancels the retry timer. Only one delayed retry is scheduled at a time; if another recovery operation is busy when it fires, it is deferred rather than run concurrently. The viewer can still use the manual Retry button. After 45 seconds of confirmed, non-buffering playback, the player treats the current source as stable, resets the consecutive failover backoff, and clears prior failed-source attempts except for the active URL. This allows earlier same-match/channel feeds to be reconsidered on a later failure, in case network connectivity or a provider endpoint has recovered. The stability timer is cancelled in the background and restarted on resume only if playback is active.

When no local URL exists, the player waits for the remote source API and starts the first returned healthy source automatically. The viewer endpoint returns sources only for live matches and only when their last bot health check is no older than 180 seconds. This freshness window assumes the server worker runs regularly; stale results are intentionally withheld.

When a source has administrator-supplied direct quality URLs, a prolonged buffering/stall event first attempts a lower rendition from that exact same source (720p, then 480p, 360p, and 240p where available). If the lower rendition cannot be initialized, or no lower rendition remains, the player proceeds to the next approved source for the same match/channel. It remembers attempted lower renditions for the current player session to avoid repeatedly cycling through the same failing quality. Before taking recovery action on a buffering timeout, the player checks the decoder's current buffering state again; if buffering has already cleared, it keeps the current feed. Recovery attempts also have a 12-second cooldown, reset only after a playback event confirms that playback has resumed, to avoid rapid repeated quality/source changes during unstable network conditions. Player session monitoring is lifecycle-aware: when the app moves to the background it cancels buffering, playback-watchdog, and channel-health timers and ignores background player events; on return to the foreground it re-arms monitoring, resets the playback-progress baseline, and rechecks whether buffering is still active before scheduling recovery. For VOD position restoration after a source or quality change, the player tags each data-source setup with a generation number. A delayed seek is applied only if that generation is still current, preventing a stale position restore from seeking into a newer source session; the pending position is cleared only after a successful seek. Player recovery is serialized: only one stall-recovery transaction may run at a time, so simultaneous buffering and playback-watchdog events cannot launch overlapping quality fallbacks or source switches. Remote source-list fetches also use an in-flight guard, and channel health refresh waits while that fetch or a recovery transaction is active. HLS/DASH master manifests continue to use the playback engine's adaptive tracks; direct quality URLs are only used when the administrator has explicitly supplied them. A single-bitrate feed cannot be converted into genuine lower-bitrate variants by the app.

These checks improve recovery but are not proof of uninterrupted playback. Actual stream decoding, adaptive bitrate behavior, and source switching must still be validated on Android devices against the provider's real HLS/DASH streams and weak-network conditions.


## Viewer playback feedback

The player reports source-specific `started`, `stalled`, and `failed` events to:

`POST /v1/matches/{match_id}/streams/{source_id}/playback-feedback`

The endpoint accepts an optional bounded `error_code` and `duration_ms`. Source IDs are returned with the healthy source list and are restricted to URL-safe identifier characters. Feedback is stored in a capped diagnostic table, with a five-second per-match/source/event cooldown. It is not used by itself to mark a source unhealthy or disable it; the server-side health probe remains authoritative. The Flutter player classifies exposed player exception text into bounded diagnostic codes: `network_timeout`, `server_http_error`, `invalid_media`, `decoder_error`, or `unknown_player_error`. These labels are best-effort hints based on platform/player error text, not definitive root-cause diagnosis; platform versions may expose incomplete or different messages. They are telemetry only and do not automatically disable sources or override server health probes. Feedback requests are best-effort and never block playback.



## Stream source health intelligence

The authenticated admin endpoint `GET /v1/streams/health-summary` provides a cross-match overview of live sources. It includes only enabled sources belonging to live matches. The authenticated `GET /v1/bot/status` response also reports background worker process state, completed cycle count, cycle interval, last cycle start/completion, last cycle duration, seconds since the last completed cycle, last error class, match totals, pending finished-match verification, and the latest 20 server events. Worker cycle telemetry is in-memory and resets when the server process restarts. The Admin Panel displays recent events and allows starting/stopping automation through authenticated `POST /v1/bot/control`; this toggles the automation loop, not the API process itself. A running worker process may remain alive while automation is disabled. The main Flutter Admin Dashboard calls the public `GET /health` endpoint for actual service status, worker uptime, and measured API response time, then calls this authenticated summary for healthy and degraded/unhealthy source counts. Admin token entry is required for source-level health and is held only in screen memory. Health refresh runs every 30 seconds after connection while the dashboard remains open. App online and concurrent viewer totals are intentionally not fabricated because the current backend does not provide those metrics. The per-match admin endpoint also includes a rolling 15-minute summary of viewer `started`, `stalled`, `failed`, and `recovered` events, a sample count, an advisory feedback score, and a reliability label. The authenticated `GET /v1/streams/failure-analytics?hours=12` endpoint provides bounded 1–12 hour aggregates: event totals, failure counts by classified error code, the 50 most active match/source pairs, and hourly failed/stalled/recovered counts. It is an admin diagnostic view and does not change source health, approval, or priority. The main Flutter Admin Dashboard includes a **Stream Failure & Recovery Analytics** view. An administrator enters the server admin token and selects a 1, 3, 6, or 12 hour window; the screen displays event totals, failure types, up to ten most affected sources, and recent hourly activity. The token remains in screen memory only and is not stored in the APK or persistent local storage. The report requires the app to be built with the configured `CRICKET_GURU_API_BASE_URL`.

Reliability labels distinguish server probe outcomes (`healthy`, `probe_degraded`, `probe_unhealthy`) from advisory viewer signals (`viewer_reports_weak`). Viewer feedback is anonymous and can be noisy: it never directly changes a source's enabled state or authoritative probe health. A viewer-warning label requires at least five reports and at least four failure/stall reports comprising 60% or more of the sample. Server probes remain the authoritative reachability signal, and the admin should inspect both before changing a source.

Feedback history is bounded to the latest 5,000 events. The score is diagnostic rather than a guarantee of media playback quality; HTTP reachability does not prove that a player can decode the stream. The current probe also does not follow redirects. Use end-to-end device playback checks before treating a source as production-ready.


## Improved player failover

The Android player now applies bounded exponential reconnect delays (500 ms, 1 s, 2 s, then up to 4 s) between backup attempts, refreshes the approved healthy source list when its current candidates are exhausted, and records a recovery event when playback resumes on a backup. For non-live/on-demand playback, it attempts to restore the previous playback position after a source switch when the replacement stream supports seeking. Live streams do not receive a blind seek because independent live playlists can have different timeline offsets.

A source setup exception is tracked during the switch so the player can move on to the next candidate instead of treating a failed setup as success. These are client-side recovery improvements, not a guarantee of gapless switching. Validate with real provider HLS/DASH streams and Android devices; no build or device playback test is implied by this code change.


## Stream quality profiles (240p–1080p)

The stream registration endpoint accepts an optional `quality_urls` object with only these labels: `240p`, `360p`, `480p`, `720p`, and `1080p`. Each value must be a public HTTP(S) URL. Example request body:

```json
{
  "source_id": "match-primary",
  "label": "Primary licensed feed",
  "url": "https://provider.example/live/master.m3u8",
  "priority": 1,
  "approved": true,
  "quality_urls": {
    "240p": "https://provider.example/live/240.m3u8",
    "360p": "https://provider.example/live/360.m3u8",
    "480p": "https://provider.example/live/480.m3u8",
    "720p": "https://provider.example/live/720.m3u8",
    "1080p": "https://provider.example/live/1080.m3u8"
  }
}
```

The player exposes manual quality choices when these direct variant URLs are supplied. For HLS/DASH master manifests, adaptive track selection is enabled and the playback engine can select among renditions advertised by the manifest. Do not invent missing variants: provide only qualities actually published by the provider. A single-bitrate stream cannot be upscaled into genuine HD/Full HD. Every variant must represent the same exact match and source entitlement; a backup source has its own quality map. Existing databases are migrated by adding the optional `quality_urls` column at server startup.


## Country channel directory API

The server-backed channel catalogue is available at:

- `GET /v1/channels` — enabled viewer channels; optional `country`, `category`, and `search` query filters.
- `GET /v1/channels/admin` — full catalogue for authenticated administrators.
- `POST /v1/channels` — add or update one channel.
- `PATCH /v1/channels/{channel_id}` — update channel metadata or enable/disable it.
- `DELETE /v1/channels/{channel_id}` — remove a channel.
- `POST /v1/channels/import` — bulk import up to 500 channel records.

All write and admin-list endpoints require `Authorization: Bearer $CRICKET_GURU_ADMIN_TOKEN`. A channel record contains a stable `channel_id`, name, country, category, optional logo URL, stream URL, up to nine channel-specific backup URLs, optional channel-wide `http_headers`, and optional `source_headers` keyed by the exact primary/backup URL. Both header maps allow only `User-Agent`, `Referer`, `Origin`, and `Accept`. Source-specific values override channel-wide values for that URL. Stream type may be `auto`, `hls`, `dash`, or `mp4`. Header values are returned to the viewer app because media requests are made directly by the device; never place private account credentials or long-lived secrets in these fields. Stream and logo URLs are restricted to public HTTP(S) hosts; embedded credentials and private/reserved network destinations are rejected.

The Android Channel Directory supports country/category filters, text search, local favorites, channel playback, local storage fallback, M3U text import (including group-title, tvg-logo, and tvg-country metadata), optional per-channel User-Agent/Referer/Origin headers, and optional authenticated server save/import/delete. Configure the app's `CRICKET_GURU_API_BASE_URL` build-time value to enable server sync. A directory with 300+ entries is supported by the API/UI, but actual channel records must be imported from the administrator's authorized provider playlist or entered by an administrator; no placeholder stream URLs are seeded.


### Channel primary and backup playback

Each channel may store one primary `stream_url`, up to nine channel-specific `backup_urls`, a channel-wide `http_headers` map, and a `source_headers` map keyed by exact stream URL. Example: `{\"https://backup.example/live.m3u8\": {\"User-Agent\": \"ProviderPlayer/1.0\", \"Referer\": \"https://provider.example/\"}}`. The server rejects unknown URL keys, unsupported header names, newline characters, and oversized values. During failover the player applies the matching URL's source-specific headers over the channel-wide defaults; the channel health checker uses the same merged headers. Backup URLs are returned with the viewer channel record and can be entered in the Android Channel Directory as one URL per line. The Player tries the primary first, then the channel's own backups using its bounded retry/backoff and playback-stall detection. Do not mix URLs from different channels or events. Backups must be valid, publicly reachable HTTP(S) feeds for the same channel and service entitlement. Existing channel databases are migrated automatically with an empty backup list.


### Channel stream health monitoring

The 24/7 worker probes enabled channel primary and backup feeds on each automation cycle. Checks use a short bounded HTTP GET with a byte-range request, an 8-second timeout, no redirects, and concurrency limited to eight requests. The worker rotates through the least-recently-checked feeds in bounded batches (`CRICKET_GURU_CHANNEL_PROBE_BATCH_SIZE`, default 40, maximum 200) so a large directory does not create an unbounded burst of requests.

A first failed probe marks a source `degraded`; two consecutive failures mark it `unhealthy`. A successful probe restores it to `healthy`. This is a reachability check, not proof that a video decoder can play the feed or that the channel content is correct. The player still performs playback-level stall/error detection and same-channel backup failover.

- `GET /v1/channels/health/admin` — authenticated per-channel source-health summary.
- `POST /v1/channels/health/check` — authenticated manual bounded health-check batch.
- `GET /v1/channels/{channel_id}/sources` — public, read-only, live refresh of one enabled channel's usable source list and per-source health/header metadata.
- Viewer channel lists and the per-channel refresh endpoint prioritize `healthy` feeds first, then `pending`, then `degraded`, preserving the original primary/backup order within each state. Sources marked `unhealthy` are excluded; if every checked source is unhealthy, the endpoint returns an empty list.
- The Channel Player refreshes this endpoint on entry, every 30 seconds while a channel is open, and when its current candidates are exhausted. If the server reports a healthy backup ahead of a degraded/unhealthy active source, it promotes that backup and applies its URL-specific headers. It does not bounce away from a source that is still reported healthy. Player error/buffering/stall detection continues to fail over locally between same-channel sources.
- For non-live/VOD content, the player attempts to capture and restore the playback position after a source switch when the replacement stream supports seeking. Live streams are not blindly seeked because their timelines/DVR windows can differ. A short exponential retry delay (500 ms, 1 s, 2 s, then capped at 4 s) avoids hammering failing sources.
- The admin health response now includes each source URL, primary/backup role, current health, consecutive failure count, last check time, and latest failure reason. Each channel also includes its recent status-transition/recovery history.
- The Channel Directory's info icon opens the per-source health detail view; use its Refresh action to reload the server report.
- Status-transition history records only changes (including recovery), not every repeated probe, and is capped to the newest 5,000 events to limit database growth.
- Public `GET /v1/channels` omits sources confirmed unhealthy; when the primary is unhealthy it promotes the first remaining source for that channel. Channels with all known feeds unhealthy are hidden from the public directory until a later successful probe restores a feed.

Health records are retained independently of channel records. A probe timeout or one failed check does not immediately remove a feed; the two-failure threshold reduces false positives during transient network problems.


## Detailed live stream health and recovery diagnostics

The Main Admin Panel's Live Match Stream Sources section now lists up to 12 enabled live sources, prioritizing degraded/unhealthy or viewer-warning entries. Each source card shows its match and source identifiers, reliability label, consecutive server-probe failures, last probe timestamp, and latest probe error. It also displays the rolling 15-minute player telemetry counts for started, stalled, failed, and recovered events, plus the sample count and advisory feedback score when available.

Server probe state and player feedback remain separate signals. The feedback score is diagnostic only; anonymous viewer reports do not automatically disable a source, change approval, or override the authoritative server probe. The dashboard refreshes through the existing authenticated health-summary request. This view is limited to the first 12 rows returned by the API and is not a complete historical event log; use the bounded failure-analytics report for longer-window aggregates.


## Main Admin Panel: isolated stream failure simulation

The per-match stream source dialog includes **Run Failure Simulation (4 Scenarios)**. It calls the authenticated `POST /v1/matches/{match_id}/streams/simulate-failure` endpoint for four deterministic scenarios: `network_timeout`, `http_5xx`, `buffering_timeout`, and `decoder_error`.

This is a dry-run decision test only. It does not open any provider URL, send synthetic playback feedback, change source health/failure counters, change approval/enabled state or priorities, or alter the viewer's source list. It considers only sources for the exact requested match that are approved, enabled, healthy, and freshly probed (within 180 seconds). It records a bounded audit result (newest 500 runs) in `stream_simulation_runs`. A selected backup is a simulated decision, not proof that the backup decodes or is reachable from a viewer's device.

The buffering scenario reports the expected order: try only a lower quality URL already configured by the administrator, then move to the next eligible source. The simulation does not invent rendition URLs. If no eligible backup exists, the result is `no_eligible_backup` and the test fails closed. This tool validates decision logic, not real player event timing, HLS/DASH decoding, device behavior, or network recovery. Those require controlled staging streams and real device tests.

## Exact-match source recovery prediction and viewer failover order

The viewer endpoint `GET /v1/matches/{match_id}/streams` now evaluates the last 12 hours of playback feedback for each enabled, approved, currently healthy and freshly probed source belonging to that exact match ID. The heuristic uses recovered versus failed/stalled events with smoothing, current probe health, and consecutive server-probe failures. It returns a recovery prediction score only after at least five exact-match feedback events; confidence is low (<5), developing (5–19), or strong (20+).

Qualified predictions may order currently eligible sources ahead of lower-scoring eligible sources. When evidence is insufficient, existing Admin priority remains the ordering basis. Sources with an unhealthy probe or at least three consecutive probe failures are excluded from the viewer list until the server probe recovers. The player still performs its own runtime exception, buffering and playback-progress checks and can move to the next returned source.

The authenticated `GET /v1/matches/{match_id}/streams/recommendations` endpoint includes the same recovery prediction and decision for Main Admin review. The Admin Panel's **Analyze Failover Order** view displays the score, confidence and recommended decision. This is a heuristic, not a statistical guarantee or an AI model; it does not alter stored priorities, approvals, enablement, source URLs or match mapping. Feedback is anonymous and may be noisy. Predictions are strictly scoped to the exact match/source IDs; historical hostname signals are not used to infer stream identity.

## Exact-match source quality comparison

The authenticated endpoint `GET /v1/matches/{match_id}/streams/quality-comparison?hours=12` compares registered stream sources only within the exact requested match ID. The window can be set from 1 to 12 hours. It reports per-source Started, Stalled, Failed and Recovered feedback, failure rate, average recovery/failure duration, current server probe health, probe freshness and viewer eligibility.

A numeric quality score is withheld until at least five feedback events exist for that source in the selected match/window. The score combines current probe health (65%) with playback feedback success (35%); confidence is labelled low (<5 samples), developing (5–19), or strong (20+). A source can be ranked only when it is currently approved, enabled, healthy and has a server probe no older than 180 seconds. The comparison never changes stored source priority, approval, enabled state or viewer failover behavior.

This is a diagnostic comparison, not a guarantee of stream quality. Feedback is anonymous and may be sparse or noisy; HTTP media probes do not prove full decoder compatibility. Sources from other matches are never mixed into this exact-match comparison, and hostname history is not used to infer stream identity.

## 12-hour rolling domain reliability

The server now stores a source-host snapshot with each newly accepted player feedback event. Only the hostname is stored (not URL path, query parameters, credentials, or tokens). Existing feedback rows are deliberately left unattributed because the source URL may have changed since those events occurred.

The Main Admin Panel and exact-match recommendation/priority analysis can display a 12-hour rolling domain-level history. It aggregates only feedback recorded against the same hostname on other match IDs; the current match is excluded from its own historical baseline. The historical score is considered only after at least 20 feedback events across at least three distinct other matches. When qualified, it adjusts the current per-match advisory reliability score by at most +/-8 points. It cannot override current server probe health, approval, enabled state, the exact-match eligibility check, or Admin approval.

This is a weak provider-host context, not proof that two URLs are the same channel, source, match, or stream. A shared CDN hostname can serve unrelated content, and anonymous feedback may be noisy or incomplete. The history is capped by the existing 5,000 feedback-record retention limit, and only events recorded after the source-host snapshot migration can contribute. No historical score is used as a substitute for current-match validation or a media probe.

## Admin-approved automatic stream priority proposals

The exact-match failover analyzer can now create a persisted priority proposal for review:

- `POST /v1/matches/{match_id}/streams/priority-proposals` creates a pending proposal only when at least two sources for that exact match are enabled, approved, server-probe healthy, freshly checked (within 180 seconds), and each has at least five feedback samples in the current 15-minute window.
- Candidate ranking uses the existing reliability score and stable failover ordering. The proposal only reassigns the existing priority slots occupied by qualifying sources; excluded, unapproved, unhealthy, stale, or insufficiently sampled sources are not changed.
- `GET /v1/matches/{match_id}/streams/priority-proposals` lists the latest ten proposals.
- `POST /v1/matches/{match_id}/streams/priority-proposals/{proposal_id}/decision` accepts `{"decision":"approve"|"reject","note":"..."}`. Rejection leaves priorities untouched. Approval revalidates every source as still present, enabled, approved, healthy, freshly checked, and unchanged from the proposal snapshot before applying any updates. The update is all-or-nothing.
- Proposals expire after 15 minutes. A stale snapshot or expired proposal must be regenerated; an expired proposal is marked expired without changing priorities.
- The Main Admin Panel includes Generate Priority Proposal, Load Pending Proposal, Approve & Apply Proposal, and Reject Proposal actions. Approval is an explicit Admin action; the background worker never auto-applies a priority proposal.

Feedback is anonymous and can be noisy or incomplete. Five samples are only a minimum evidence threshold, not proof of unique viewers or statistically strong evidence. Server probe health and exact-match eligibility remain mandatory; viewer feedback cannot approve, enable, disable, or independently qualify a source. This workflow changes ordering only after Admin approval and never changes source URLs or match mapping.

## Playback recovery duration feedback loop

The Player now includes a bounded `duration_ms` with `stalled`, `failed`, and `recovered` feedback when a registered source has a known playback start time. The duration is capped at 600,000 ms. A recovery is not reported immediately when the player emits `play`: the replacement source or rendition must remain actively playing through the existing 45-second stability window first. This reduces false-positive recovery reports from a source that starts and immediately stalls again.

The 15-minute source feedback summary now includes total and average playback duration before confirmed recovery, and total and average duration before failure/stall. The Main Admin Panel displays the average durations alongside the event counts and advisory reliability score. These are anonymous, best-effort diagnostics; they are not unique-viewer counts, cannot establish audience size, and do not override authoritative server health or automatically change source approval/priority.

The server continues to apply a per-match/source/event cooldown and a 5,000-record feedback retention cap. Missing client timestamps, app termination, network failure, and telemetry cooldown can cause incomplete duration samples. Duration metrics should therefore be treated as approximate operational signals, not precise playback QoE measurements.

## Exact-match failover candidate analysis

The authenticated endpoint `GET /v1/matches/{match_id}/streams/recommendations` returns an advisory candidate order for one exact match. It never mixes sources between matches and never changes stored source priorities, approval, or enabled state.

The report marks a source viewer-eligible only when it is enabled, approved, has authoritative server health `healthy`, and was checked within the same 180-second freshness window used by the viewer source API. Stale, degraded, unhealthy, or unapproved sources remain visible to the admin with an explicit next-step recommendation, but are not marked viewer-eligible. Among eligible sources, the advisory order uses reliability score and then the existing admin priority as tie-breakers.

The Main Admin Panel's Match Stream Sources dialog includes **Analyze Failover Order**. It displays up to 20 candidate recommendations for the entered match ID. This is an operator diagnostic: it does not apply the suggested order to stored priorities or force a player switch. The Player's existing same-match source failover remains responsible for runtime recovery.

## Stream source recovery intelligence and advisory priority

The live-match worker now records health-state transitions for both degradation and recovery. When a probe changes a source from degraded/unhealthy back to healthy, the transition is recorded with its timestamp and reason in `stream_health_events`. The existing history retention cap keeps the newest 5,000 transitions. Repeated probes that do not change the health state are not logged.

`app/source_intelligence.py` calculates a bounded 0–100 advisory reliability score from the authoritative server probe state and recent player feedback. It also returns a recommendation such as `avoid_until_probe_recovers`, `monitor_and_recheck`, `viewer_reports_weak_monitor`, or `eligible_keep_admin_priority`. The Main Admin Panel displays this score and recommendation alongside the existing source health details.

**Important:** this intelligence is advisory only. It does not automatically reorder stored source priorities, approve, enable, or disable feeds, and anonymous player reports cannot override server probe health. Admins remain responsible for changing source priority or approval. A healthy probe still does not prove continuous decoder playback.

Run the focused scoring tests from the `server` directory:

```bash
python -m unittest discover -s tests -p 'test_source_intelligence.py' -v
```

## Per-match stream source operations and health history

The Main Admin Panel's Match Stream Sources dialog supports an authenticated, exact-match manual recheck through `POST /v1/matches/{match_id}/streams/check-now`. It checks up to 20 enabled sources for only the supplied match ID, with at most four concurrent probes, and returns per-source results plus healthy/degraded/unhealthy totals. It uses the same bounded HLS/DASH-aware media probe as the worker. This is an operator-triggered check, not a guarantee of decoder playback.

The dialog also supports enabling or disabling a specific source. Re-enabling does not immediately make a source visible to viewers: it must still be approved and pass the server's normal health eligibility checks. Disabling prevents it from being returned to viewers. The dialog's Load Sources action shows the latest health status and up to three recent health-state transitions per source.

Health transition history is stored in `stream_health_events`, records changes observed during manual per-match rechecks, and is capped to the newest 5,000 transitions across the server. It is not a full probe-by-probe log; unchanged repeated checks are not recorded. The authenticated admin source-list response includes up to ten recent transitions for each source.

## Main Admin Panel: separate stream and channel health

The main Flutter Admin Panel now loads three independent authenticated monitoring views after the server connection is established:

- **Live Match Stream Sources** uses `GET /v1/streams/health-summary` and shows enabled sources for live matches, reliability state, match/source identifiers, and the latest probe error or failure count. Viewer playback reports marked `viewer_reports_weak` are shown as advisory issues; they do not disable or reclassify a source.
- **Country Channel Monitoring** uses `GET /v1/channels/health/admin` and aggregates the returned per-channel primary/backup source counts into healthy, degraded, and unhealthy totals. It lists channels with degraded or unhealthy feeds.
- **Run Channel Health Check Now** invokes authenticated `POST /v1/channels/health/check`, then refreshes the dashboard data. The check is bounded by the server worker's existing batch/concurrency controls; it is not a media-decoding playback test.

The dashboard refreshes the reports on its existing 30-second health interval. A missing report is displayed as unavailable rather than as zero. The health probes establish bounded HTTP reachability only; they cannot guarantee that a video decodes or that a stream remains playable for a full match.


## Media-aware stream and channel health probes

The live-match and country-channel workers share `app/media_probe.py`:

- Each HTTP probe reads at most 64 KiB, uses a bounded timeout, and does not follow redirects.
- HLS URLs/MIME types are checked for the `#EXTM3U` header and playlist structure. The probe follows one selected variant when the URL is a master playlist, requests one referenced media segment, and checks an `EXT-X-MAP` initialization resource when present. Missing/unavailable referenced resources mark the probe as failed.
- DASH URLs/MIME types are checked for well-formed XML with an `MPD` root element. An explicit `SegmentURL` or initialization `sourceURL` is requested when present. A `SegmentTemplate` media URL is also resolved when its first segment number and required representation/time identifiers are available in the MPD; unresolved dynamic templates remain structural-only rather than being guessed.
- Manifest child URLs are resolved relative to the manifest and checked for public HTTP(S) destinations before requests. Redirects remain disabled.
- Direct media URLs retain a bounded non-empty HTTP response check; their codecs and actual decoder playback are not tested.
- Each probe reads at most 64 KiB for a manifest and 1 KiB for a media segment, with the existing request timeout and bounded worker concurrency.
- Invalid/empty manifests and HTTP/network errors are counted as probe failures and follow the existing consecutive-failure health thresholds.

Run the server unit tests from the `server` directory with:

```bash
python -m unittest discover -s tests -v
```

These checks improve detection of unavailable referenced HLS/DASH media resources, but sample only one media segment (plus an HLS initialization resource when declared). They are not a substitute for exhaustive segment-by-segment validation, device playback tests, or a real decoder.


## Player-to-server recovery integration contract tests

Run the focused API integration checks from the `server` directory:

```bash
python -m unittest discover -s tests -p 'test_player_server_recovery_integration.py' -v
```

The test module creates an isolated SQLite database and exercises the actual playback-feedback and viewer-source route functions. It checks that a Player-style failure report is stored against the exact match/source pair, unknown cross-match source IDs are rejected, exact-match feedback influences only that match's healthy-source ordering, and viewer telemetry does not mutate approval, enablement, stored priority, or probe health.

These are server-side API contract tests. They do not execute Flutter/Dart code, emulate BetterPlayer decoder events, prove that a backup URL plays on a device, or measure a seamless switch. Complete end-to-end validation still requires Flutter tests or a device build plus controlled staging streams and network fault injection.


## Local network fault-injection test harness

The test-only helpers `tests/network_fault_server.py` and `tests/test_network_fault_injection.py` provide a deterministic HTTP server bound only to `127.0.0.1`. It exposes controlled fixtures for normal responses, delayed responses, HTTP 503, dropped connections, a small HLS manifest/segment pair, and a recovery response.

Run from the `server` directory:

```bash
python -m unittest discover -s tests -p 'test_network_fault_injection.py' -v
```

The tests verify client-observable timeout, HTTP status, transport disconnect, and successful retry after a simulated fault. The server shuts down after each test context and does not contact any external provider or production stream. The fixture is deliberately separate from production `probe_http_media`, which rejects loopback/private destinations as an SSRF safeguard.

This validates HTTP client/network fault behavior only. It does not run the Flutter BetterPlayer, trigger Android connectivity changes, measure playback continuity, or prove a seamless live-stream failover. Those require a staging APK and controlled, licensed test streams on a physical device.


## Android Player runtime diagnostics and recovery timeline

The Player now sends best-effort lifecycle events to the exact-match endpoint:

- `POST /v1/matches/{match_id}/streams/{source_id}/runtime-event`
- Supported events: `buffering_start`, `buffering_end`, `source_switch_start`, `source_switch_success`, `source_switch_failure`, `quality_fallback`, `retry_scheduled`, `retry_exhausted`, and `network_recovered`.
- Optional `detail_code` is capped at 80 characters and `duration_ms` at 600,000 ms. A per-match/source/event two-second cooldown limits duplicate reports.
- Events are retained in a bounded table capped at the newest 5,000 records. The runtime event endpoint accepts only a source ID already registered to the exact match. Telemetry does not change source health, approval, enabled state, URL, or priority.

Admins can load `GET /v1/matches/{match_id}/streams/runtime-timeline?limit=100` with Bearer authentication (limit 1–500). The Main Admin Panel's Match Stream Sources dialog includes **View Player Runtime Timeline**, showing timestamps, event type, source ID, optional duration, and detail code for the selected exact match.

The Flutter Player sends these reports asynchronously for registered live-match stream sources; Channel Directory playback is deliberately excluded because it uses a separate channel registry/API. Telemetry errors are swallowed and cannot block playback. Events are best-effort and can be missing when the app is killed, the device is offline, or the source is not registered in the server. The timeline is operational diagnostics, not a complete trace, unique-viewer analytics, or proof that playback recovered. It does not measure decoder frame continuity or guarantee a seamless switch.


## Player Recovery Performance Dashboard

The authenticated endpoint `GET /v1/streams/recovery-performance?hours=12` aggregates Player runtime events and playback feedback for a selectable 1–12 hour window. The Main Admin Panel exposes this as **Player Recovery Performance** beside the existing Stream Analytics action.

The report includes:
- Buffering starts, source-switch attempts/successes/failures, source-switch success percentage, quality fallbacks, scheduled retries, exhausted retries, and reported network recoveries.
- Average source-switch setup duration is measured from the start of a source setup attempt until the BetterPlayer setup call completes (or fails). It is not a first-decoded-frame or end-to-end visual interruption measurement.
- Started/stalled/failed/recovered playback feedback totals.
- Up to 50 match/source rows and up to 12 hourly buckets.

The source-switch success percentage is the ratio of reported successful source-switch setup events to reported switch-start events in the selected window. It is an event ratio, not proof of sustained decoder playback or seamless continuity. Runtime reports are best-effort and can be absent while offline or when the app is terminated, so metrics may undercount. These analytics are diagnostic only and do not change source health, approval, enablement, or priority.


## Match-wise Recovery Quality Report

The authenticated Main Admin Panel action **Generate Match Recovery Quality Report** calls:

`GET /v1/matches/{match_id}/streams/recovery-report?hours=12`

The report is strictly scoped to the supplied match ID. The API accepts a 1–12 hour window; the current Main Admin Panel action requests the last 12 hours. It combines the existing exact-match source quality comparison with Player runtime telemetry and playback feedback. It includes match-level buffering, source-switch attempts/success/failure, switch success event ratio, quality fallback, retry and network-recovery counts; per-source health, confidence-gated quality score, viewer eligibility, buffering/switch counts, feedback counts and average switch setup duration; and hourly recovery activity.

The report does not infer that two sources belong to the same match from their hostnames, does not combine telemetry from other matches, and never changes source health, approval, enablement or stored priority. The success ratio is based on reported switch events and is not proof of uninterrupted playback. Player telemetry is best-effort and may undercount sessions that are offline, terminated, or unable to reach the server. Sources with no sufficient feedback retain an unavailable quality score rather than receiving an invented score.


## Automated Source Reliability Alerts & Admin Recommendations

The server-side automation worker runs `check_stream_reliability_alerts()` after the live-match source probe cycle. It evaluates enabled sources for live matches and creates deduplicated, persistent alerts for:
- server-probe unhealthy or degraded states;
- at least five recent viewer feedback events with at least four failed/stalled events and a failure share of 60% or more;
- at least two Player retry-exhausted events;
- at least four source-switch attempts with at least a 50% setup-failure share;
- at least five buffering-start events.

Viewer/runtime evidence is advisory and never overrides server probe health. The authenticated Main Admin Panel **Source Reliability Alerts & Recommendations** view can run a check immediately, list open alerts, and acknowledge them. Alerts are automatically resolved when the corresponding condition clears or the source is no longer enabled/live.

For each alert, the server may recommend up to five alternative sources from the **same exact match** only. A recommendation must be approved, enabled, healthy, and have a probe timestamp within 180 seconds. Recommendations are informational; the worker does not switch, attach, enable, approve, disable, or reprioritize sources. No cross-match or hostname-based match inference is performed.

Authenticated endpoints:
- `POST /v1/streams/reliability-alerts/check` — run an immediate alert evaluation.
- `GET /v1/streams/reliability-alerts?status=open&limit=100` — list alerts; status may be `open`, `acknowledged`, `resolved`, or `all`.
- `POST /v1/streams/reliability-alerts/{alert_id}/acknowledge` — acknowledge an open alert.

Alerts are deduplicated by exact match, source and alert type. They are persisted in SQLite. Worker automation requires the server process to be deployed and running; stopping the server stops scheduled alert evaluation. Telegram notifications are not connected by this feature.


## Telegram Bot Integration — Server-side Alerts

Telegram notifications are sent directly from the server; the Flutter app never receives or stores the Telegram Bot Token or chat ID. Configure these private environment variables on the deployed server:

- `CRICKET_GURU_TELEGRAM_BOT_TOKEN`: token created for the Cricket Guru Telegram bot.
- `CRICKET_GURU_TELEGRAM_CHAT_ID`: destination group, channel, or private chat ID where the bot is allowed to post.
- `CRICKET_GURU_TELEGRAM_ENABLED=1`: enables delivery; set to `0` to pause sending without removing the credentials.

The Main Admin Panel **Telegram Bot Setup & Test** view checks whether credentials are present and can send a test message. It never displays the token or chat ID. The authenticated endpoints are:

- `GET /v1/telegram/status` — configuration flags only, no secret values.
- `POST /v1/telegram/test` — send an explicit test message.

When a new Critical or Warning Source Reliability Alert is first raised (or re-opened after resolution), the server queues one Telegram message with the exact match ID, source ID, alert details and up to three eligible same-match backup recommendations. Repeated worker cycles update the existing alert but do not send duplicate messages. The SQLite outbox persists pending notifications and retries delivery with bounded exponential backoff (60 seconds up to one hour), dispatching at most five queued messages per worker cycle. If Telegram is not configured or delivery is disabled, the queue is left untouched until it is enabled. The authenticated Bot Status response also exposes safe Telegram configured/enabled flags without returning credentials.

Telegram delivery requires the deployed server to have outbound HTTPS access to the Telegram Bot API and the bot must be added to the destination chat with permission to post. Do not commit credentials to GitHub, put them in APK build arguments, or share them in chat. Telegram notifications are outbound-only in this phase: incoming bot commands, remote IPTV panel control and Telegram-based Admin actions are not implemented here. A failed Telegram send never changes stream health, source approval, enablement or priority.


## Telegram Incoming Admin Commands

The bot also supports limited, read-only operational commands through Telegram long polling. Commands are processed by the server worker; no public webhook is required. Set this additional private environment variable:

- `CRICKET_GURU_TELEGRAM_OWNER_USER_ID`: the single numeric Telegram user ID authorized to issue commands. Shared administrator allowlists are not accepted. An empty or invalid value disables incoming commands.

A command is accepted only when the sender's numeric user ID exactly matches `CRICKET_GURU_TELEGRAM_OWNER_USER_ID` and the message comes from the exact configured `CRICKET_GURU_TELEGRAM_CHAT_ID`. The bot ignores every other user and chat. Cricket Guru uses one Owner/Master Admin identity; do not configure additional administrator IDs. The Admin Panel Telegram status view reports whether commands are enabled and how many IDs are allowlisted; it never returns the IDs.

Available commands:

- `/start` or `/help`: list supported commands.
- `/status`: worker process, automation, maintenance and Telegram readiness.
- `/matches`: live/upcoming counts and a short match list; no stream URLs are returned.
- `/alerts`: open reliability alerts, prioritizing Critical alerts.
- `/channels`: channel directory totals and Healthy/Degraded/Unhealthy channel counts.
- `/channel CHANNEL_ID`: view a channel's name, country, category, enabled state and source health counts. No stream URLs or headers are returned.
- `/channel_enable CHANNEL_ID`, `/channel_disable CHANNEL_ID`: request enable/disable for one existing channel; both require `/confirm CODE`.
- `/channel_check`: run country-channel source health probes and report checked/healthy/degraded/unhealthy source counts.
- `/check`: manually run live-match and country-channel health probes and refresh reliability alerts.
- `/bot_start`, `/bot_stop`: request Automation Bot enable/stop.
- `/maintenance_on`, `/maintenance_off`: request maintenance mode changes.
- `/ack ALERT_ID`: request acknowledgement of an open reliability alert.
- `/confirm CODE`: confirm a pending state-changing action.
- `/audit`: show recent Telegram admin action audit entries.

All state-changing commands require a one-time confirmation code bound to the requesting numeric Telegram user ID. Codes expire after 90 seconds and cannot be reused or confirmed by another allowlisted user. The audit log records requests, successful changes and rejected confirmations; it retains the newest 2,000 entries. Command cooldowns are 3 seconds generally and 120 seconds for `/check`.

Stopping Automation Bot or enabling Maintenance Mode pauses automation, match-source probing and channel health cycles, but it does not stop the server process or Telegram polling. This keeps Telegram control available so an authorized Admin can send `/bot_start` or `/maintenance_off` to resume work. The worker process itself must still be running for Telegram commands to be polled. Telegram commands cannot change stream URLs, source approval, channel metadata, source priorities or credentials. Channel enable/disable is limited to the existing channel record and requires user-bound confirmation and audit logging.


## Telegram channel add/edit and backup source management

- `/channel_add ID|NAME|COUNTRY|CATEGORY|PRIMARY_URL|BACKUP_URL1,BACKUP_URL2` creates a channel with up to nine backups.
- `/channel_edit ID|FIELD|VALUE` edits one field. Allowed fields: `name`, `country`, `category`, `logo_url`, `stream_url`, `backup_urls`, `stream_type`. Backup URLs are comma-separated, maximum nine.
- Both commands validate model fields and public HTTP(S) URLs before issuing a user-bound 90-second confirmation. The database write occurs only after `/confirm CODE`.
- Changing primary or backup URLs clears per-source header overrides because they are bound to exact URL strings.
- Confirmation payloads remain server-side only until expiry. Audit details record channel ID and field/count metadata, not URLs. Bot replies never echo URLs, headers or credentials.
- Avoid long-lived secrets in URL query strings; pending confirmation data includes the URL until the 90-second expiry.
- No channel deletion or source approval/health override is provided by these commands.


## Telegram match management and exact-match source registration

- `/match_add ID|TITLE|SPORT|STATUS|SCHEDULED_AT` adds a match; status must be `upcoming`, `live`, or `finished`. Use an empty final time field when unknown.
- `/match_edit ID|FIELD|VALUE` edits one field: `title`, `sport`, `status`, or `scheduled_at`. Status changes to finished set a finish timestamp and reset prior verification; they do not mark a result verified.
- `/match_source_add MATCH_ID|SOURCE_ID|LABEL|URL|PRIORITY` registers one source only against the exact existing match ID.
- All three operations require the requesting Telegram Admin's one-time 90-second `/confirm CODE`. Match IDs are never inferred from team names.
- A Telegram-added source is inserted as `approved=0`, `health='pending'` and is not eligible for viewers until a separate authorized Admin approval and a successful health probe. Adding a URL does not assert that it belongs to the match or is licensed; an Admin must verify match identity and rights before approval.
- Source URLs remain server-side in the pending confirmation record until it expires; Telegram replies and audit details do not echo URLs or credentials.


## Telegram match source approval and priority controls

- `/match_sources MATCH_ID` lists up to 30 source records for that exact match, showing IDs, labels, priority, approval, enabled state, health and failure count. It never prints stream URLs or HTTP headers.
- `/- Telegram source approval requires a fresh healthy probe (maximum age 180 seconds), rechecked again when the confirmation is consumed.
match_source_control MATCH_ID|SOURCE_ID|FIELD|VALUE` changes one field. Supported fields: `approved`, `enabled`, `priority`. Use `1/0` for approval and enabled; priority is 1–10000.
- Every source change requires a one-time 90-second confirmation from the same allowlisted Telegram user.
- All lookups and writes use the composite exact key `(match_id, source_id)`; a source ID under another match cannot be controlled accidentally.
- Approval is rejected unless the source is currently enabled and the server probe health is `healthy`. A newly registered Telegram source remains unapproved/pending until the server health worker verifies it. This check is repeated at confirmation time.
- These commands do not change source URLs, headers or match identity, and do not bypass the separate Admin Panel review workflow. Health state is controlled by the server probe, not by Telegram commands.


## Telegram match recovery and source history commands

- `/match_recovery MATCH_ID [HOURS]` creates a report scoped to the exact match, with source health counts, Player buffering and source-switch events, setup success ratio, quality fallback, exhausted retry, network recovery, viewer feedback and alert counts. The window is 1–12 hours; default 24.
- `/match_history MATCH_ID [LIMIT]` merges recent source health transitions, Player runtime events and reliability alert changes into one time-ordered timeline. Limit 1–30; default 15.
- `/match_alerts MATCH_ID` shows reliability alerts for that exact match, prioritizes open/critical items and includes same-match backup source IDs when available.
- These commands never expose source URLs, HTTP headers, Telegram secrets or credentials. They are read-only and do not modify source state.
- Reports are based on best-effort Player telemetry and server probe history. Missing Player telemetry does not prove that playback was uninterrupted. Source-switch duration is setup duration, not a measured first-frame or visual interruption time.


## Telegram automatic recovery notifications

- The server queues a recovery notice when a live match source transitions from `degraded` or `unhealthy` to `healthy` after a successful server media probe.
- When Player telemetry reports `source_switch_success` for a live match, a backup-switch notice is queued. It is deduplicated per exact match/source in a 10-minute bucket to avoid viewer-driven message floods.
- Recovery notices use a separate SQLite `telegram_recovery_outbox`, with unique event keys, bounded batches, and exponential retry from 60 seconds up to one hour. They are dispatched by the existing server worker when Telegram is configured and enabled; otherwise they remain queued.
- Messages include only match/source IDs and labels, health transition or Player setup outcome. They never include stream URLs, HTTP headers, credentials or Telegram secrets.
- A server-probe recovery confirms the bounded HTTP media probe passed, not that a full broadcast decodes. A Player switch success confirms setup completion, not first decoded frame or measured visual interruption.
- This feature requires the server worker to be deployed and running, plus valid Telegram token, chat ID and enabled setting. No client APK update is needed for the server-only notification logic.


## Telegram daily Stream Recovery Performance Report

The server worker queues one summary after the configured report hour, covering only the trailing 12 hours. Configure the optional environment variable `CRICKET_GURU_TELEGRAM_DAILY_REPORT_UTC_HOUR` to an integer from 0 to 23; the default is `9` (09:00 UTC). The report key is the current UTC date and is unique in SQLite, so worker restarts or repeated cycles do not create duplicate reports. The payload summarizes the trailing 12 hours only.

The report summarizes Player buffering starts, backup-switch setup attempts/successes/failures, quality fallbacks, scheduled/exhausted retries, reported network recoveries, playback feedback (started/stalled/failed/recovered), server-probe recoveries, and reliability-alert counts. It may include up to five most-affected exact match/source pairs by buffering and switch-failure reports. It never includes stream URLs, request headers, user IDs, Telegram credentials or other secrets.

Reports are stored in a persistent `telegram_daily_reports` outbox and sent in a bounded batch with exponential retry (60 seconds up to one hour). If Telegram is not configured or delivery is disabled, queued reports remain pending. The daily reporting scheduler runs while the server worker is alive, including when the Automation Bot toggle is stopped; stopping the server process stops scheduling and delivery. The report is diagnostic only: it does not modify source health, approval, enablement, priority, match state or viewer source order.

All Player metrics are best-effort and may undercount sessions that are offline or terminated. A successful source-switch event measures completion of the player setup call, not first decoded frame or guaranteed seamless playback. The report is sent only when Telegram token, chat ID and enabled configuration are available.


## Telegram daily report delivery status and manual request

Authenticated Admin API:
- `GET /v1/telegram/daily-reports?limit=20` returns the latest report delivery states and aggregate counts. A report with at least three failed delivery attempts is marked `needs_attention`; this is an Admin-visible delivery warning, not a second Telegram alert (the same Telegram destination may itself be unavailable).
- `POST /v1/telegram/daily-reports/request` accepts JSON `{"report_date":"YYYY-MM-DD","resend":false}`. The date must be the current UTC date. Reports summarize only the trailing 12-hour window; older dates are rejected. A duplicate request is idempotent. Set `resend=true` only when an Admin explicitly wants an already queued/sent report reset and sent again.
- The request attempts immediate delivery and returns the current delivery summary. If Telegram is unavailable, the report remains queued with retry/backoff and its last safe provider error is visible to authenticated Admins.
- Telegram allowlisted Admin commands: `/daily_report [YYYY-MM-DD]` requests a report without forcing a duplicate resend; `/daily_report_status` shows the latest delivery state. These commands do not expose URLs, headers, credentials or provider tokens.
- Delivery status is read from the persistent SQLite outbox. Three or more unsuccessful attempts set `needs_attention`; successful delivery clears the last error and marks the report sent. Admin API requests require the server Bearer token; Telegram commands require the configured user allowlist.


## 12-hour live-sports data retention and cache policy

Cricket Guru is a live-streaming app, not a historical match archive. The server worker runs retention cleanup on every worker cycle, including when the Automation Bot toggle is stopped or maintenance mode is enabled (the server process itself must remain running).

- A match explicitly marked `finished` is deleted 12 hours after its valid `finished_at` timestamp. Live and upcoming matches are retained. A finished match with a missing or invalid finish timestamp is kept and logged rather than deleted using a guessed time.
- Deleting a finished match also removes its stream-source rows, playback feedback, Player runtime timeline, stream-health transitions, simulation history, priority proposals, reliability alerts and related Telegram outbox entries.
- Match-independent operational telemetry, channel-source transition history, and queued Telegram operational reports/outbox records are pruned after 12 hours.
- The channel directory, channel metadata, logos, primary/backup URLs, channel-wide headers, current channel health state, Admin settings, and Bot configuration are persistent and are not removed by match cleanup.
- Telegram recovery reports use a rolling 12-hour window only. The report request API accepts only the current UTC date; prior-day and older report requests are rejected because their underlying event history is intentionally not retained.
- The Flutter app also bounds its in-memory image cache to 80 entries and 32 MiB using Flutter's LRU eviction. This is an image-memory limit, not a disk-cache quota. No video stream is intentionally cached as an offline archive; channel directory data and favorites remain in SharedPreferences.

The cleanup is scoped by exact match ID and does not delete live/upcoming matches, channel definitions, or persistent configuration.

## Automated GitHub Actions server tests

The workflow `.github/workflows/server-tests.yml` runs on every push to `main`, pull requests targeting `main`, and manual dispatch. It uses Ubuntu and Python 3.11, installs only `server/requirements.txt`, compiles the server and tests with `compileall`, then runs the full standard-library test discovery command:

```bash
cd server
python -m compileall -q app tests
python -m unittest discover -s tests -v
```

The workflow has read-only repository permissions, does not require production Admin/Telegram secrets, and cancels older runs for the same Git ref when a newer run starts. A successful workflow verifies the Python server test suite only; it does not deploy the server, run Flutter Analyze, build an APK, or test real IPTV playback.

## Owner-only security and Emergency Lock

Cricket Guru server administration is Owner-only. Set the private server environment variable `CRICKET_GURU_OWNER_TOKEN` to a strong random secret and use it as the single Owner Bearer credential. During migration only, if it is absent, the service falls back to the existing `CRICKET_GURU_ADMIN_TOKEN`; configure `CRICKET_GURU_OWNER_TOKEN` before removing or rotating the legacy token. Never place either credential in the APK, Flutter compile-time defines, GitHub source, Telegram messages, or ChatGPT prompts.

All Main Admin, stream, channel and Telegram Admin API routes use the same Owner authentication and reject privileged operations while Emergency Lock is active. The persistent lock is stored in the server SQLite settings table and survives process restarts. Public viewer endpoints and the basic health endpoint remain available.

Owner-only security endpoints (Bearer Owner token required):
- `GET /v1/security/status` — inspect Owner-only mode and Emergency Lock state.
- `POST /v1/security/emergency-lock` — activate the global privileged-operation lock.
- `POST /v1/security/emergency-unlock` — deactivate the lock. This recovery endpoint checks the Owner credential directly and remains available while the lock is active.

During Emergency Lock, privileged Telegram commands are rejected; only basic status/help commands remain available. Telegram command access is restricted to the one numeric `CRICKET_GURU_TELEGRAM_OWNER_USER_ID`, plus the exact configured chat ID. The old multi-user allowlist is not used.

Emergency Lock blocks Admin APIs and Telegram administration; it does not stop public playback, public channel reads, or the server's 12-hour retention worker. It is not a substitute for rotating compromised credentials. Keep the Owner token in the deployment platform's secret store, restrict who can read deployment settings, and rotate it immediately if exposure is suspected.

## Secure ChatGPT / OpenAI AI Gateway

Cricket Guru exposes a server-side, Owner-authenticated AI advisory gateway using the OpenAI Responses API. The API key is read only from the server environment; it must never be placed in Flutter, the APK, GitHub source, Telegram messages, or client-side configuration.

Required private server environment:
- `OPENAI_API_KEY`: OpenAI API key stored in the deployment platform's secret manager.
- `CRICKET_GURU_OPENAI_MODEL`: optional model name; defaults to `gpt-6.2-astra`. Select a model enabled for the configured OpenAI project.
- `CRICKET_GURU_AI_REQUESTS_PER_MINUTE`: optional Owner request limit, default 10 and clamped to 1–30.

Endpoints (Owner Bearer token required; Emergency Lock blocks both):
- `GET /v1/ai/status` — reports whether the key is configured, selected model, and the fixed read-only mode. It never returns the key.
- `POST /v1/ai/ask` — JSON body `{"message":"..."}`, message length 1–4,000 characters. Returns the AI text and safe request IDs.

Safety boundary in this phase:
- The model receives no tools, function calling, database access, shell, Telegram actions, stream controls, or Admin write APIs.
- AI output is advice only. It cannot approve streams, change channels, edit matches, control the Bot, unlock Emergency Lock, deploy code, or delete records.
- The server prompt explicitly says not to claim actions were performed and to require a separate explicit Owner approval for consequential changes. This is a guardrail, not a substitute for server-side authorization.
- Requests are authenticated, rate-limited, bounded by a timeout and output-token limit, and provider errors are returned without echoing secret response bodies.
- Responses API requests set `store=false`; the gateway stores only request ID, outcome and timestamp for operational diagnostics, not prompt or answer text. Gateway audit metadata is pruned to the same 12-hour window.
- No user-facing ChatGPT/AI panel is connected in Flutter yet. This server endpoint is the secure integration foundation; a future UI must call the backend, never OpenAI directly.

Configure the API key only after the server is deployed with HTTPS and Owner authentication. The gateway is not operational until `OPENAI_API_KEY` is present and the selected model is enabled for that API project.

## Android release APK code protection

The Codemagic release build runs Flutter Dart obfuscation with `--obfuscate` and writes symbol files to `build/obfuscation-symbols` via `--split-debug-info`. The published artifact pattern remains APK-only; symbol files must be retained privately and never uploaded alongside public APKs. They are needed to de-obfuscate production crash stack traces for the exact build.

Obfuscation raises the effort required to understand Dart code; it does not make an APK impossible to reverse engineer. Never embed production Admin tokens, Telegram bot tokens, ChatGPT API keys, signing passwords, or other server secrets in Flutter source, compile-time defines, assets, or the APK. Keep privileged operations on the authenticated server and rotate any credential that may have been exposed.

The current Codemagic workflow has not yet been run after enabling obfuscation. R8/ProGuard shrinking is not enabled by this change because the existing BetterPlayer and WorkManager integration needs a separate compatibility build and runtime test before enabling more aggressive Android shrinking.


## Owner approval and AI action control

The AI advisory gateway remains tool-free and cannot execute privileged actions. A separate Owner-authenticated approval API provides a narrow allowlist for four operational actions: start/stop the Automation Bot and enable/disable Maintenance Mode.

- `POST /v1/ai/actions/propose` creates a pending proposal with a single-use random confirmation code. Creating a proposal never changes a setting.
- `GET /v1/ai/actions` lists recent requests and their states.
- `POST /v1/ai/actions/{action_id}/approve` executes only after the Owner supplies the exact confirmation code. Codes expire after five minutes and cannot be reused.
- `POST /v1/ai/actions/{action_id}/cancel` cancels a pending proposal.

Every endpoint requires the Owner Bearer token and is blocked by Emergency Lock. The server validates the action against a fixed allowlist; arbitrary SQL, shell commands, URLs, credentials, stream changes, channel changes, deployments and data deletion are not accepted. Approval events are audited. Proposal metadata is retained for at most 12 hours. This is a server API foundation; no Flutter approval UI or live deployment is included yet.

### Telegram AI and Owner-approved stream priority controls

The single configured Telegram Owner can use these commands in the configured
private/admin chat:

- `/match_ai_analysis MATCH_ID` — run read-only AI analysis for that exact match.
- `/match_priority_propose MATCH_ID|SOURCE_ID|PRIORITY` — create a five-minute,
  one-time Owner approval proposal.
- `/match_priority_approve ACTION_ID|CODE` — approve and execute the pending proposal.
- `/match_priority_cancel ACTION_ID` — cancel a pending proposal.
- `/approvals` — list pending Owner approvals (without exposing confirmation hashes).
- `/server_health` — read-only operational snapshot: database, worker, match/source counts, open alerts, pending approvals, channels and Telegram readiness.

Telegram calls the same server-side Owner Approval service used by the Admin
Dashboard; it does not maintain a separate priority-change mechanism. The
worker must have `CRICKET_GURU_OWNER_TOKEN` (or the legacy `CRICKET_GURU_ADMIN_TOKEN`)
configured, and Telegram polling requires `CRICKET_GURU_TELEGRAM_BOT_TOKEN`,
`CRICKET_GURU_TELEGRAM_CHAT_ID`, and the numeric `CRICKET_GURU_TELEGRAM_OWNER_USER_ID`.
The Telegram owner ID and chat ID are checked by the polling layer. Emergency
Lock continues to block privileged Telegram commands. No credentials are sent
to Telegram. AI analysis also requires the server-side `OPENAI_API_KEY`.

### Owner-approved stream priority changes

The AI Dashboard can create a pending `stream_priority_set` proposal for a
candidate from the exact analyzed match. The Owner explicitly chooses
`Propose priority 1`, reviews the one-time confirmation code, and submits it
to the approval endpoint. The server revalidates at proposal and execution:
the source must still belong to the same match, be approved, enabled, healthy,
and have a health check no older than 180 seconds. Only then is its priority
updated. A stale, disabled, unapproved, unhealthy, missing, or cross-match
source is rejected. This changes ordering only; it does not replace stream
URLs, approve a source, or cause the Player to switch immediately. Bot and
maintenance actions remain separately allowlisted.

## AI stream failure analysis (read-only)

The Owner-only `POST /v1/ai/stream-analysis` endpoint accepts one exact
`match_id`, then combines the existing server-side failover recommendation
and 12-hour source-quality evidence for that same match. Only sanitized source
IDs, labels, approval/enabled flags, health states, and aggregate diagnostics
are sent to the configured OpenAI Responses API; stream URLs, request headers,
and credentials are excluded.

The AI is instructed to rank only supplied source IDs, explain stale or missing
evidence, and never invent a source or recommend a different match. The endpoint
is advisory: it does not change source approval, enabled state, priority,
match mappings, or player behavior. The existing Player remains responsible
for actual failover. Owner authentication, Emergency Lock, rate limiting,
`store=false`, and 12-hour metadata audit retention apply.

Admin Panel: AI Assistant & Approvals -> AI Stream Failure Analysis -> enter
the exact Match ID -> Analyze Backup Sources. Requires the server deployment,
Owner token, configured OpenAI API key, and app build with the API base URL.



## Configured global public sports feed discovery

The Automation Bot can periodically ingest Owner-configured public M3U/M3U8
playlists and JSON sports-source feeds from different countries. This is a
controlled feed integration, not an unrestricted internet crawler.

Set the following private server environment variables:

- `CRICKET_GURU_DISCOVERY_TOKEN`: strong random Bearer secret shared only with the
  server-side discovery intake.
- `CRICKET_GURU_DISCOVERY_FEEDS_JSON`: JSON array of at most 10 Owner-configured
  feed definitions. Example (replace with feeds you are permitted to use):

```json
[
  {"type":"m3u","url":"https://provider.example/sports.m3u","provider":"Provider A","country":"GB"},
  {"type":"json","url":"https://api.example/v1/live-sports-sources","provider":"Provider B","country":"SG"}
]
```

Feed formats:

- M3U/M3U8 playlist entries must include an explicit `match_id` attribute in
  the `#EXTINF` line, for example:
  `#EXTINF:-1 tvg-name="Match HD" match_id="cric-bd-in-2026",Match HD`.
  Playlist title matching alone is not sufficient to assign a source to a match.
- JSON feeds may return an array, or an object containing a `sources` or
  `items` array. Each accepted item must include exact `match_id` and
  `url` (or `stream_url`), plus optional `label`, `country`, and `quality`. Candidates may target an existing `upcoming` or `live` match.
- Only feeds explicitly configured by the Owner are fetched. The adapter
  disables redirects, ignores proxy environment variables, uses bounded
  timeouts and a 2 MiB response limit, and validates public HTTP(S) URLs.
- Each candidate must map to an existing match whose server status is exactly
  `live`. Unknown, finished, ambiguous, malformed, or unsafe
  candidates are rejected. Upcoming and live matches are eligible for the pending review queue. Duplicate Match ID + URL records are ignored.
- All accepted discoveries enter the 12-hour Pending review queue. They are
  never automatically registered, marked healthy, approved, or sent to viewers.
  Owner review, separate stream registration, health verification, and explicit
  playback approval remain mandatory.

This adapter does not search every website or guarantee discovery of every
working stream. It does not bypass login, payment, DRM, geo/access controls, or
provider restrictions. Public reachability does not itself grant streaming
rights. Provider API authentication secrets should be held in server secret
configuration and must not be embedded in the APK or playlist URLs; this
initial adapter is for public feeds and does not yet implement private API
credential profiles. The worker only performs discovery when the Bot is enabled
and Maintenance Mode is off. A deployed always-on server and real configured
feed URLs are required before discovery runs in production.


### Owner-managed discovery feed controls

The Admin Panel now has a Global Sports Feed Manager backed by these Owner-only
server endpoints:

- `GET /v1/discovery/feeds/admin`: list up to 10 configured feeds.
- `POST /v1/discovery/feeds/admin`: add a public M3U/M3U8 or JSON feed.
- `PATCH /v1/discovery/feeds/admin/{feed_id}`: pause/resume or update feed metadata.
- `DELETE /v1/discovery/feeds/admin/{feed_id}`: remove a feed.

Feed definitions are stored in the persistent server database and survive the
12-hour operational-data cleanup. The Flutter screen keeps the Owner token in
memory only. Feed URLs containing common secret query parameters (API keys,
tokens, passwords, signatures) are rejected. This first UI supports public
feeds only; authenticated private-provider API credential profiles and
provider-specific response adapters are not yet implemented. Do not paste
private API keys into a feed URL.


### Discovered source review and registration

The Admin Panel's **Review Discovered Sources** screen uses Owner-only endpoints:

- `GET /v1/discovery/sources/admin?status=pending|accepted|rejected|all`
- `POST /v1/discovery/sources/{discovery_id}/review` with `accept` or `reject`
- `POST /v1/discovery/sources/{discovery_id}/register`

Accepting a candidate only marks it accepted in the review queue. The separate
Register action copies an accepted candidate into the exact match's
`stream_sources` registry with `approved=0` and `health='pending'`.
Registration is idempotent. The exact match must still be upcoming or live. A registered
source is not returned to viewers until a later health check reports healthy
and an Owner explicitly enables approval. Rejected or still-pending candidates
cannot be registered. Discovery queue records remain subject to the 12-hour
operational retention policy.


### Discovery feed scan history

The Owner-only endpoint `GET /v1/discovery/feeds/admin/history` returns recent
per-feed scan outcomes; optionally pass `feed_id` and a `limit` (maximum 100).
Each run records status (`success`, `partial`, `error`, or `blocked`),
parsed entry count, new submissions, duplicates, rejected entries, a bounded
exception/error code, and timestamps. Feed URLs and credentials are not copied
into scan history. History is retained for 12 hours and is visible from each
feed's **Scan History** action in the Admin Panel. A missing discovery-agent
token is recorded as a blocked scan rather than silently appearing successful.


### Manual discovery feed scan

The Owner can trigger one enabled configured feed immediately with
`POST /v1/discovery/feeds/admin/{feed_id}/scan`. The action uses the same
bounded public-feed parser and Pending discovery intake as the scheduled worker,
and writes its result to the 12-hour scan history. Missing feed IDs return 404;
paused feeds and duplicate in-flight manual requests return 409. A missing
`CRICKET_GURU_DISCOVERY_TOKEN` is recorded as a `blocked` run. Manual scanning does
not approve, register, or expose discovered sources to viewers.


### Per-feed automatic scan schedule and retry policy

Each Owner-managed feed stores a scan interval from 1 to 1,440 minutes and
0–3 network/parser retries. The worker checks feeds on its normal cycle but
fetches only feeds whose interval has elapsed since their last completed scan.
Retry waits are bounded exponential delays (1, 2, then at most 8 seconds),
and retries apply to fetching/parsing before any candidate submission. Manual
Scan Now bypasses the interval but still uses the configured retry limit.
Existing feeds migrate to a five-minute interval and one retry. Paused feeds
remain excluded from scheduled scans.

### Discovery feed health monitoring and automatic pause

Each Owner-managed discovery feed now stores bounded health diagnostics: last scan status/time, last safe error code, and consecutive failed scans. Successful or partially successful scans reset the consecutive-failure counter. A blocked scan caused by missing server discovery configuration is recorded as `blocked` and does not count against the feed.

Automatic pause is enabled by default and uses a default threshold of three consecutive failed scans. The Owner may configure the threshold from 1 to 10 or disable automatic pause. At the threshold, the feed is disabled and its `auto_paused_at` timestamp is recorded; the scheduler then excludes it. The system does not silently re-enable a failed feed. An Owner must explicitly switch it back on; doing so clears the failure counter and auto-pause marker.

The feed list API exposes only bounded diagnostic fields and never includes additional request credentials. The Flutter Feed Manager displays health, last check, failure count, and auto-pause state. Feed scan history and health metadata remain separate: detailed run history continues to expire after 12 hours, while the current feed health summary is retained with the feed definition.

### Five-source match readiness

The Owner-only endpoint `GET /v1/matches/{match_id}/source-readiness?target=5` reports readiness for one exact match. The default target is five (bounded to 1–10). A source counts only when it is approved, enabled, marked healthy, and has a server health probe no older than 180 seconds. The response reports the ready count, missing count, source IDs, and pending/accepted discovery candidates separately. Pending candidates never count toward playback readiness and never become viewer-eligible through this report.

The Flutter Discovered Sports Sources review screen includes an exact Match ID readiness check. This is a readiness report, not an internet crawler or an automatic source approval mechanism. Discovery candidates still enter the existing Owner review process; registration remains unapproved until the separate health and Owner approval steps are completed. A five-source target is a goal, not a guarantee: if fewer than five eligible sources exist, the API reports the deficit rather than promoting unsafe or unreviewed URLs.


### Automated pre-match five-source readiness monitor

When the Automation Bot is enabled and Maintenance Mode is off, the always-on
server worker checks upcoming matches whose scheduled kickoff is within two
minutes (with a short grace window for delayed worker cycles). It counts only
sources attached to that exact match that are approved, enabled, healthy, and
have a health probe no older than 180 seconds. The target is five.

If fewer than five qualify, the worker records a readiness event and queues one
deduplicated Telegram warning per match kickoff. Telegram delivery uses bounded
exponential retry; the message contains the exact Match ID, UTC kickoff, ready
count, and deficit, but never stream URLs. The warning does not approve, register,
or switch any source.

This monitor is a last-minute readiness warning, not a guarantee that five
sources will be available. Existing configured discovery feeds only accept
candidates for matches already marked live, so this pre-match monitor does not
pretend it can discover or approve new sources before kickoff. Feed discovery,
candidate review, registration, health verification, and explicit Owner approval
remain separate steps. Production alerts require an always-on deployed server
and configured Telegram credentials.


### Scheduled trusted verification of finished matches

The trusted-provider verification function is now connected to the existing
24/7 Automation Bot worker. The worker invokes it during enabled automation
cycles; its existing `VERIFIER_CHECK_INTERVAL_SECONDS` and per-match
`verification_checked_at` fields continue to throttle repeat requests.

Only records already marked `finished` are sent to the configured trusted
provider. A response is accepted only when it explicitly confirms the exact
Match ID, a `finished` status, `verified=true`, and a valid provider name.
A missing provider, network error, mismatched Match ID, or unconfirmed status
never marks the match verified. Verification failures are logged and do not
prevent the remaining stream-health and channel monitoring tasks from running.

Configure `CRICKET_GURU_VERIFIER_URL` (and optional `CRICKET_GURU_VERIFIER_TOKEN`) on the
server to enable provider checks. This connects the existing verification
feature to the worker; it does not create a new results provider or infer match
results from the scheduled kickoff time.


## Firebase Cloud Messaging push notifications

Owner-only endpoints:

- `GET /v1/notifications/status`
- `POST /v1/notifications/send` with JSON `{"title":"...","body":"..."}`

Configure Firebase Admin credentials only in the private server environment:

- `CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_JSON` (service-account JSON string), or
- `CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_PATH` (path to a protected service-account file)
- Optional: `CRICKET_GURU_FIREBASE_PROJECT_ID`

Never commit service-account credentials to GitHub or put them in the Android app. Messages are sent to the FCM topic `cricket_guru_tv_all`. Android app installations must be initialized with the matching Firebase project and subscribe to that topic before they can receive these messages. A successful API response confirms Firebase accepted the message; it does not prove that any device received or displayed it. Without server credentials the API returns HTTP 503 and does not report a successful send.


### In-app broadcast Notification Center

Owner sends through the existing Admin Panel notification composer and
`POST /v1/notifications/send`. Each message is first persisted in the server
SQLite database and then optionally delivered to the Firebase topic
`cricket_guru_tv_all` when Firebase Admin credentials are configured. If Firebase
is not configured, the message is still available in the in-app inbox and the
API reports `push_delivery=inbox_only`; an FCM failure does not discard the
stored inbox message.

The public read-only `GET /v1/notifications?limit=50` endpoint returns only
broadcast title, body, ID, and UTC creation timestamp. It exposes no Owner
controls, device identifiers, stream URLs, or private user data. The Android
Notification Center is opened from the Home Screen bell; read IDs are stored
locally with SharedPreferences and are not synchronized between devices.


## Firebase Cloud Messaging app setup

The Flutter app now initializes Firebase Messaging, requests Android notification
permission, subscribes to the public broadcast topic `cricket_guru_tv_all`, handles
foreground messages, and opens the in-app Notification Center when a push is
tapped. Firebase remains optional at build time: without Android Firebase app
configuration, the app still runs and the server-backed inbox remains available.

To enable Android push registration for a Codemagic release:

1. Create or select a Firebase project and register an Android app using the
   exact Android application ID generated for this project (check the Gradle
   `applicationId`; the default generated by this repository is normally
   `com.example.cricket_guru_tv`).
2. Download that Android app's `google-services.json` from Firebase Console.
3. In Codemagic, add the environment variable
   `CRICKET_GURU_GOOGLE_SERVICES_JSON` containing the complete JSON file contents
   (or `CRICKET_GURU_GOOGLE_SERVICES_JSON_BASE64` containing its base64 encoding).
   The build script places it in the generated Android project and configures
   the Google Services Gradle plugin. Do not commit this file to Git.
4. Rebuild and install the new APK. On first launch, allow notifications.
   The app will subscribe to `cricket_guru_tv_all`.

Separately, configure the Firebase Admin service-account JSON on the backend
host as `CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_JSON` (or use the protected file-path
variable `CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_PATH`). Never put the Admin
service-account private key in the APK, Git repository, or Codemagic app config.
The server's Firebase project must match the Android Firebase project. Without
both Android app configuration and backend Admin credentials, push delivery
cannot be considered operational; inbox persistence continues to work.


## Remote app configuration

The mobile app reads the public, read-only `GET /v1/app-config` endpoint at startup. The Owner-only `PUT /v1/app-config` endpoint updates the app name, Home Screen message, and optional maintenance notice in the server settings database. Changes are picked up the next time the Home Screen loads the configuration; no APK reinstall is needed.

The maintenance notice is informational only and does not block app access. When enabled, a non-empty maintenance message is required. The endpoint exposes only these allowlisted display settings and never returns admin credentials or other secrets. The Admin Panel's **Remote App Configuration** editor requires the Owner API token.


## Viewer analytics

The viewer app sends coarse events to `POST /v1/analytics/events`: `app_open`, `match_open`, and `player_open`. The API accepts only those event names, validates match IDs against the catalogue, and stores server timestamps. It does not collect account identifiers, device IDs, IP addresses, stream URLs, or playback credentials. Analytics requests are best-effort and never block navigation or playback.

The Owner-only `GET /v1/analytics/summary?hours=24` endpoint provides total events, event-type counts, the ten most-opened matches, and hourly aggregate counts. The reporting window is bounded to 1–720 hours. The Admin Panel exposes this report under **Viewer Analytics**. These are aggregate event counts, not unique-user or audience estimates.


## Firebase Remote Config mobile fallback

The Android app includes the FlutterFire `firebase_remote_config` SDK. After Firebase Core initializes, the app fetches and activates a small allowlist of fallback keys: `app_name`, `home_message`, `maintenance_enabled`, and `maintenance_message`. Production fetches are throttled to at most once per hour; debug builds use a one-minute interval. Defaults are safe and the app continues if Firebase is not configured or a fetch fails.

The Owner-managed server `GET/PUT /v1/app-config` remains authoritative whenever the CRICKET_GURU API is reachable. Firebase Remote Config is used only if that server request fails; it is not a second Admin Panel write target. To configure the fallback, publish the four keys above in the same Firebase project used by the Android app. Do not put secrets, admin tokens, stream URLs, or credentials in Remote Config. Firebase Android app configuration is injected at build time using `CRICKET_GURU_GOOGLE_SERVICES_JSON` or `CRICKET_GURU_GOOGLE_SERVICES_JSON_BASE64` in Codemagic.


## Crash reporting and app stability

The Flutter app initializes Firebase Crashlytics before `runApp`, installs Flutter and platform error handlers, and records fatal errors with Firebase Crashlytics when the Firebase Android app is configured. The Codemagic Firebase setup injects `google-services.json` only during the build and applies both Google Services and Crashlytics Gradle plugins. Configure the Firebase Android app in the same Firebase project and enable Crashlytics in the Firebase Console.

For a privacy-minimized server signal, the app also posts `app_start`, `flutter_fatal`, and `platform_fatal` event categories to `POST /v1/app-health/events`. The endpoint accepts only fixed event types, a restricted error-code format, and a short app-version string; it does not accept stack traces, exception messages, account/device identifiers, IP values, stream URLs, or credentials. The Owner-only `GET /v1/app-health/summary?hours=24` endpoint reports aggregate event counts, app versions, and recent fatal categories. The Admin Panel exposes this under **App Stability Monitoring**.

Firebase Crashlytics contains the detailed diagnostic stack traces in the Firebase Console. The server dashboard is an aggregate signal only, not a replacement for Crashlytics. If Firebase configuration is missing, the app continues to run and server-side coarse health reporting remains best-effort.

## Server health monitoring and worker recovery

The public `GET /health` endpoint now reports an overall service status and the worker health category. The Owner-only `GET /v1/bot/status` endpoint also reports worker heartbeat age, stale threshold, start time, and automatic in-process restart count; the Admin Panel's Background Worker Activity section displays the health and restart information.

The worker loop updates a heartbeat on each cycle. If the worker coroutine exits unexpectedly, an in-process supervisor starts it again using bounded exponential backoff (5 seconds, doubling up to 60 seconds) and records a server event. Independent phases such as configured-feed discovery, finished-match verification, live-score synchronization, source health, pre-match readiness, reliability alerts, channel health, kickoff reminders, notification delivery and Telegram polling use isolated failure handling: a failed phase records its safe error class and phase name, then later phases can still run. The failed phase is retried on a later worker cycle. A successful retry clears that phase's error. Any unresolved phase error keeps Worker health `degraded` instead of reporting a misleading `healthy` state. The worker resilience tests cover fallback behavior, recovery clearing, degraded health reporting, slow-phase warnings, supervisor restart backoff growth/capping (5, 10, 20, 40, then 60 seconds), and cancellation of an active worker during orderly server shutdown. The Main Flutter Admin Panel's existing **Background Worker Activity** section now also shows the current and last phase plus up to eight unresolved phase errors, using the existing authenticated `/v1/bot/status` response; no duplicate monitoring endpoint or dashboard was added. Worker phase failures and recoveries are also recorded in the existing persistent `events` log. On server startup, unresolved phase errors are reconstructed from the latest failure/recovery event per phase, so a process restart does not silently clear a still-unresolved issue. The event log is operational telemetry and existing retention cleanup deletes records older than 12 hours; this is a 12-hour recovery window, not permanent audit storage. No duplicate phase-history table was added. New tests cover restoration, recovered phases, and stale-state clearing. A phase that remains active for the configurable `CRICKET_GURU_WORKER_PHASE_SLOW_SECONDS` threshold (default 600 seconds, bounded to 30–3600) is now marked `SlowPhaseWarning`, emits a `worker_phase_slow` event, and makes Worker health `degraded`; the existing Admin Panel exposes it through `phase_errors`. If that phase later completes, the existing recovery event clears the warning. The warning deliberately does not cancel the operation: Python thread-backed work cannot be safely force-stopped, and cancelling its awaiter could allow duplicate work on the next cycle. This is detection and alerting, not automatic recovery of a permanently hung task. It does not restart a crashed server process or replace infrastructure-level process supervision. Configure the hosting platform's process restart policy and an external health check against `/health` for full process-level recovery. The health endpoint reports application state; it is not a guarantee that external providers or Telegram are reachable.


## Database backup and disaster recovery

The main SQLite database is backed up using SQLite's online backup API, so a consistent snapshot can be created while the service is running. A daily UTC backup is attempted by the background worker, independently of the Automation Bot enabled/maintenance switches. Each backup is checked with `PRAGMA integrity_check` before it is published. The default directory is `data/backups`; set `CRICKET_GURU_BACKUP_DIR` to a persistent, separately mounted storage directory in production. The latest 14 backups are retained by default (the retention helper is bounded to 1–60).

Owner-only endpoints:
- `GET /v1/admin/database/backups?limit=20` lists backup files and sizes.
- `POST /v1/admin/database/backups` creates and verifies a backup immediately.
- `POST /v1/admin/database/restore` with JSON `{"backup_id":"cricket_guru-...sqlite3"}` restores a selected verified backup. It always creates a verified pre-restore safety backup first and checks the restored database integrity.

The Admin Panel exposes **Database Backup & Recovery** for listing, creating, and restoring backups with a confirmation prompt. Restore is a high-impact operation and requires the Owner token. Backups on the same disk are not protection against disk loss: configure the backup directory on persistent storage and arrange encrypted off-host copies using the hosting/storage provider. Never commit database files or backups to Git. Configure the host's persistent volume and backup directory before relying on daily backups. The application does not automatically restore after corruption; an Owner must select and confirm a verified backup.


## Production deployment readiness audit

The Owner-only `GET /v1/admin/production-readiness` endpoint and Admin Panel **Production Readiness Audit** perform an application-level preflight. Checks include a sufficiently long Owner credential, SQLite integrity, backup-directory write access, a backup no older than 26 hours, worker heartbeat health, and Telegram configuration. The report returns check names/status/details only; it never returns credential values.

Before production, configure `CRICKET_GURU_OWNER_TOKEN` with a cryptographically random secret of at least 32 characters, `CRICKET_GURU_DB_PATH` on persistent storage, and `CRICKET_GURU_BACKUP_DIR` on persistent storage with encrypted off-host copies. Configure Telegram token/chat/Owner user ID as required. Use HTTPS/reverse proxy, restrict inbound ports, configure a process-level restart policy and external health checks, and monitor storage capacity. The audit does not test provider connectivity, validate hosting firewall/TLS settings, or prove off-host backups; those must be verified at the hosting/provider level. A warning or failed check should be resolved before relying on production automation.


## API owner authentication protection

The API now counts failed Owner-authentication responses per client address using a persistent SQLite table. After 8 failed attempts within 15 minutes, requests to versioned API routes from that address receive HTTP 429 for 15 minutes with a `Retry-After` header. A successful Owner-authenticated request clears that address's failure counter. The thresholds can be adjusted with `CRICKET_GURU_OWNER_FAILURE_LIMIT` (3–30), `CRICKET_GURU_OWNER_FAILURE_WINDOW_SECONDS` (60–3600), and `CRICKET_GURU_OWNER_LOCKOUT_SECONDS` (60–3600). Only a SHA-256 digest of the client address is stored; raw addresses and submitted tokens are not written to the rate-limit table.

API responses also include browser-hardening headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, and `Permissions-Policy`). Owner admin/security responses are marked `Cache-Control: no-store`. Put the API behind HTTPS and a trusted reverse proxy/firewall. If the service is behind a proxy, configure the hosting layer to pass a trustworthy client address; do not blindly trust arbitrary forwarded-IP headers. The built-in limiter is per server database/client address and is not a substitute for edge/WAF rate limits or distributed protection across multiple independent server instances.


## API input and database abuse protection

JSON request models for the main administration/configuration endpoints reject unknown fields, trim surrounding whitespace, enforce their declared field lengths/enums, and reject control characters (except normal tab/newline text formatting). Versioned API requests with a declared body larger than 64 KiB are rejected with HTTP 413. Configure the reverse proxy to enforce the same or a smaller body limit, including chunked requests.

Public viewer analytics and app-health ingestion endpoints are independently throttled per client address to 60 requests per minute by default. Set `CRICKET_GURU_PUBLIC_INGESTION_LIMIT_PER_MINUTE` to 10–600 to tune this limit. Only a SHA-256 digest is used as the in-process rate-limit key; raw client addresses are not written to telemetry tables. This in-process throttle resets on restart and is per server instance, so apply edge/WAF rate limits for multi-instance deployments.

Viewer analytics and coarse app-health telemetry are pruned daily, retaining up to 90 days. Cleanup deletes at most 10,000 expired rows per table per pass to keep database work bounded. This retention does not alter match/source data or the existing 12-hour operational sports-data cleanup.


## SQLite query performance indexes

Database initialization now adds idempotent indexes for the high-traffic match catalogue (status plus scheduled/updated time), per-match stream priority ordering, and the due pre-match alert queue. Stream operational schema setup adds composite indexes for playback time-window analytics and per-match reliability-alert history. Event timestamps are indexed for retention cleanup and recent-event reads. Existing indexes for viewer analytics, app health, channels, discovery feeds, playback feedback and health history are retained; this is additive and does not duplicate those definitions.

The server test suite includes SQLite `EXPLAIN QUERY PLAN` regression checks for the intended hot queries. Indexes speed up reads at the cost of additional disk space and write work; avoid adding indexes without a measured query pattern. SQLite chooses plans based on its own statistics and data distribution, so production latency should still be monitored on representative data.


## SQLite connection lifecycle, WAL and worker load

All server SQLite accessors use the shared `app.database.connect_sqlite` policy. Its connection context manager commits on success, rolls back on error, and closes the underlying file handle in either case; this prevents long-lived connections accumulating in the API and background worker. The policy applies a bounded per-connection busy timeout (default 20 seconds; `CRICKET_GURU_SQLITE_BUSY_TIMEOUT_MS` can tune it from 1,000 to 60,000 ms), enables foreign-key enforcement, uses `synchronous=NORMAL`, and configures WAL auto-checkpointing (default 1,000 pages; `CRICKET_GURU_SQLITE_WAL_AUTOCHECKPOINT_PAGES` can tune it from 100 to 10,000).

The primary database enables Write-Ahead Logging during initialization. WAL allows readers to continue while a writer holds a reserved write transaction; it does not permit multiple simultaneous writers, and a busy timeout only bounds waiting rather than removing write contention. Keep the database on a local persistent filesystem that supports SQLite locking; do not place a live WAL database on an unsupported network filesystem. Backups continue to use SQLite's online backup API.

The worker records its current phase, last phase duration, recent phase timings and safe error types in Owner bot status. Its heartbeat is refreshed while a phase is waiting on async/network work. Synchronous maintenance operations such as backup, telemetry aggregation and report queue operations are moved to a worker thread so they do not monopolize the asyncio event loop. These operations remain sequential to avoid increasing SQLite write contention. Phase timings are diagnostics, not a performance guarantee; tune worker batch sizes and hosting resources using production measurements.


## API latency diagnostics and concurrent operation protection

The server adds an `X-Response-Time-Ms` response header to expose per-request server processing time. An Owner-only `GET /v1/admin/api-performance` endpoint reports bounded, process-local request counts, server-error counts, average/max duration and current in-flight work by normalized route. The Admin Panel exposes this report under **API Performance Monitor**. Metrics reset when the process restarts, are not shared across multiple server instances, and are not percentile or end-to-end client latency measurements.

Expensive manual stream rechecks and match-verification requests have bounded in-flight concurrency. Defaults are two simultaneous stream rechecks and three simultaneous manual verifications; excess requests receive HTTP 429 with a short `Retry-After`. Tune with `CRICKET_GURU_API_STREAM_CHECK_CONCURRENCY` (1–8) and `CRICKET_GURU_API_VERIFY_CONCURRENCY` (1–12). These are per-process safeguards, not a substitute for edge rate limits or distributed coordination.

Stream health batches now reuse one bounded HTTPX connection pool per batch rather than creating a new TCP/TLS client for every source. The pool still has explicit timeouts, redirect restrictions, public-URL validation and bounded concurrency. Owner authentication failure counters are checked and updated through worker threads so synchronous SQLite work does not block the asyncio event loop.

For production capacity planning, run representative load tests against the deployed server and monitor CPU, memory, SQLite lock waits, response latency and external provider timeouts. This in-memory monitor is diagnostic only; it does not automatically scale workers or guarantee a particular requests-per-second capacity.


## Match catalogue cache and pagination

The public `GET /v1/matches` endpoint supports bounded `limit` (1–200), `offset` (0–5,000) and optional `status` (`upcoming`, `live`, `finished`) parameters. Responses preserve the existing `matches` array and add pagination metadata (`has_more`, limit and offset). The server fetches one extra row to calculate `has_more`, avoiding an expensive full-table `COUNT(*)` scan on each page. Stream URLs are never included.

The match catalogue uses a process-local, two-second TTL cache with a maximum of 64 query variants. Owner match upserts invalidate it immediately; background status changes naturally expire within the short TTL. The HTTP response also carries a short public cache policy (`Cache-Control: public, max-age=3`). Cache entries contain only public catalogue fields. This is a small read optimization, not a distributed cache: each server instance has its own cache and data changes from another instance may remain visible after at most the TTL.

The Flutter service exposes the same page and status parameters. The Home Screen continues loading its initial catalogue as before; the API/service now support subsequent pages for incremental loading. For multi-instance production deployments, use a shared cache only after choosing and configuring a trusted cache backend, and keep authenticated/admin responses `no-store`.


## Flutter Home Screen infinite scrolling

The Home Screen now requests the public match catalogue in pages of 40. It fetches the next page when the user approaches the bottom of the list, renders catalogue rows with a lazy `ListView.builder`, and supports pull-to-refresh. The existing search, sport/status filters and favorites continue to filter the matches already loaded; scrolling continues fetching further pages. A failed next-page request shows an inline retry action without discarding already loaded matches.

Refresh requests use a generation guard so a slow response from an older page cannot append stale records after a refresh. Match IDs are de-duplicated across page boundaries. The API offset is bounded at 5,000 and reports no further pages at that boundary. This is offset pagination, so concurrent inserts/status changes can shift page boundaries; the client de-duplicates but this is not a strict snapshot cursor.


## Live match catalogue updates

The public `GET /v1/matches/updates?since=<ISO-8601>&limit=200&offset=0` endpoint returns only match records whose `updated_at` is newer than the supplied timezone-aware cursor. Results contain public catalogue fields only; stream URLs and Owner data are excluded. Page size is clamped to 1–200 and offset to 0–5,000, with `has_more` for bounded pagination. The incremental endpoint bypasses the catalogue page cache so updates are not delayed by the normal two-second list cache.

The Flutter Home Screen polls for changes every 30 seconds while the app is foregrounded and checks again when it resumes. It merges updates by match ID, inserts newly discovered matches, and updates changed status/title/schedule fields without clearing the already loaded pages. Poll failures are best-effort and leave the last good catalogue visible. The client overlaps its cursor window to tolerate poll-boundary timing and consumes update pages to avoid truncating bursts. This is periodic near-real-time refresh, not a WebSocket or guaranteed instant push; the interval is a client behavior and requires the API to be reachable.


## Public match details

The public `GET /v1/matches/{match_id}/details` endpoint returns the exact match's safe catalogue metadata: ID, title, sport, status, scheduled time, finished time and last update time. It deliberately excludes stream URLs and all Owner-only fields. The Flutter app opens a dedicated Match Details screen from each Home Screen match card, displays times in the device's local timezone, and refreshes the selected match every 30 seconds while foregrounded (and on resume). A live match can be opened in the player; upcoming and finished matches do not expose a misleading Watch Live action. Scores, venue and team statistics are not fabricated: they require a trusted provider and additional data fields before they can be shown.

 
## Match scorecard data API

The server stores optional public match details in a separate `match_details` table linked to the exact match. Owner-only `PUT /v1/matches/{match_id}/data` accepts a venue, short match summary, up to two team score records (team name, score, overs, wickets), and up to twelve labeled statistics. Public `GET /v1/matches/{match_id}/details` includes these fields while continuing to exclude stream URLs and Owner-only metadata. The Flutter Match Details screen renders only fields actually supplied; empty scorecards remain empty rather than displaying invented scores.

This is a data contract and manual/Owner ingestion foundation, not a live-score provider integration. No external score feed is configured by this change. To automate real scores, select a licensed/trusted provider, configure its server-side credentials and ingestion schedule, and map its verified responses into the Owner-only data endpoint. Never place provider secrets in the APK or public response.


## Trusted live score provider integration

Configure `CRICKET_GURU_LIVE_SCORE_PROVIDER_URL` as a fixed HTTPS JSON endpoint and optionally set `CRICKET_GURU_LIVE_SCORE_PROVIDER_TOKEN` on the server only. Never place this credential in Flutter or commit it to Git. The worker polls up to 20 database records currently marked `live` on each enabled automation cycle (default worker interval: 60 seconds).

For each request, the adapter sends `match_id`, `title`, and `sport` query parameters. The provider must return JSON with the exact same `match_id`, a live status (`live`, `in_progress`, or `ongoing`), and a non-empty `source` label. Optional `venue`, `summary`, up to two `teams` (each with `team_name`, optional `score`, `overs`, `wickets`), and up to twelve labeled `statistics` are validated before storage. Wrong-match, non-live, malformed, oversized, or failed responses are rejected. Unchanged scorecards are not rewritten. Provider source attribution is stored and displayed with the scorecard.

This is a provider-neutral adapter contract, not a subscription or a live provider service. A compatible provider endpoint, valid credentials, deployment, and operational testing are still required before real automatic score updates can occur. The poller runs only while the server worker and Automation Bot are enabled and the service is not in maintenance mode.


## Owner-managed Live Score Provider configuration

The main Flutter Admin Panel includes a **Live Score Provider Configuration** editor backed by Owner-only endpoints:

- `GET /v1/admin/live-score-provider`: returns the endpoint, enabled state, whether a token is stored, and whether encryption is ready. It never returns the token.
- `PUT /v1/admin/live-score-provider`: saves a fixed HTTPS endpoint, optional replacement access token, and enabled state.

Before saving a provider token, configure `CRICKET_GURU_CONFIG_ENCRYPTION_KEY` on the server as a valid Fernet key. Generate one with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Keep this key in the host's secret environment/secret manager, back it up securely, and never commit it or put it in the APK. If the key is lost, previously encrypted provider tokens cannot be recovered; issue a replacement token and save it again. The token is encrypted before it is stored in the existing settings table. It is write-only from the app: the Admin Panel displays only whether a token exists and never reads the secret back.

Only HTTPS fixed endpoints are accepted; embedded credentials, query strings, fragments, localhost and non-public IP literals are rejected. Provider polling disables redirects and environment proxy inheritance and limits response bodies to 256 KB. The Owner endpoint requires the existing Owner bearer credential. Configure the encryption key before opening the editor; without it, the server rejects token saves. The provider must still implement the documented response contract in the Trusted live score provider integration section. Saving settings does not deploy the server or prove the provider is operational.


## Live Score Provider health monitoring

The Owner-only `GET /v1/admin/live-score-provider` response includes `sync_status`: latest attempt time, latest successful provider response time, health state (`healthy`, `degraded`, `error`, `idle`, `disabled`, or `not_configured`), checked/accepted/updated/rejected match counts, and the latest 10 sanitized failure reasons. The main Admin Panel's Live Score Provider Configuration dialog displays these values and can refresh them without exposing the access token. Failure history contains only bounded reason codes and timestamps, never provider response bodies, request headers, URLs with credentials, or tokens. The worker persists status on every polling cycle; the displayed status remains historical until the next worker cycle. A healthy state confirms a valid provider response for at least one current live match, not independent verification of every score.


## Manual Live Score Provider connection test

The main Admin Panel's Live Score Provider dialog includes **Test Provider Connection**. It sends the entered fixed HTTPS endpoint and temporary token to the Owner-only `POST /v1/admin/live-score-provider/test` endpoint. The server tests one currently live match using the same query contract as the worker, checks HTTP success, response size and exact live-match payload schema, then returns a sanitized result with latency and provider source. The test does not save settings, write a scorecard, alter the worker health history, or return credentials/provider response bodies. If the token field is blank and the tested endpoint exactly matches the saved endpoint, the server uses the encrypted saved token. A full contract test requires at least one match currently marked live; otherwise the endpoint returns HTTP 409. Authentication, endpoint validation, and connection failures are reported without exposing secrets.


## Live scorecard accuracy and mismatch detection

Before replacing an existing provider scorecard, the worker compares team identities and monotonic cricket fields against the previously stored score: runs, overs (converted to balls), and wickets. A changed team set or a backward-moving value is treated as a possible provider correction or data mismatch, not automatically assumed to be false. The incoming update is held, the last accepted scorecard remains visible, and a sanitized alert is retained in the Owner-only provider configuration status (up to 20 recent events). The main Admin Panel shows the total alert count and recent match/flag details. The provider sync health becomes `degraded` when these alerts occur.

These are conservative anomaly checks, not proof that a provider is wrong: legitimate corrections, innings transitions, or provider-specific score formats may need Owner review. The monitor does not fabricate values, auto-correct scores, or silently overwrite the previous trusted score when a regression is detected. Initial scorecards and non-comparable fields are accepted under the existing schema validation.


## Automatic live score-change notifications

When the trusted provider supplies a newly accepted scorecard and the team score data differs from the previously stored scorecard, the worker creates a viewer inbox notification and sends it to the `cricket_guru_tv_all` Firebase topic when Firebase Admin credentials are configured. Repeated worker polls of unchanged scores do not create duplicate alerts; an event fingerprint is stored in `viewer_notification_events`. Notifications include the match title, team scores, and overs only. A notification delivery failure does not roll back or interrupt score ingestion. Without Firebase credentials, the alert is still stored in the public in-app notification inbox and push delivery remains `inbox_only`. The Flutter app's existing Firebase Messaging topic subscription and Notification Center handle display/opening; actual push delivery still requires valid Firebase Android configuration and server credentials.


## Automatic match status transition alerts

When an existing match changes from `upcoming` to `live`, the server creates a **MATCH LIVE** viewer inbox notification and sends it to the `cricket_guru_tv_all` Firebase topic when Firebase Admin credentials are configured. When a match changes from `live` to `finished`, it creates a **MATCH FINISHED** alert in the same way. These transitions are detected in both the Owner/Admin match upsert API and confirmed Telegram Owner match-edit commands. New match creation, unchanged status writes, and unsupported transitions do not generate these alerts. A persistent event fingerprint prevents duplicate notifications for the same transition write. Notification delivery failures do not block the match status update. Without Firebase credentials, notifications remain available in the in-app inbox only; actual push delivery requires Firebase Android configuration, server credentials, and a deployed server.


## Distributed stream health probe lock

The scheduled worker, Telegram `/check`, and Admin manual stream rechecks share one health-check entry point. By default, an in-process `asyncio.Lock` serializes these checks within one server process. For a deployment with multiple server processes/instances, configure `CRICKET_GURU_REDIS_URL` to the same private Redis deployment on every instance. The server then acquires the shared Redis lock `cricket_guru:locks:stream-health-probe` with a 90-second lease, renews it every 25 seconds, and releases it using Redis' ownership token. A Redis connection/acquisition/renewal failure fails the health-check operation closed; it does not silently fall back to a local-only lock when Redis was explicitly configured. Without `CRICKET_GURU_REDIS_URL`, only single-process serialization is provided.

Keep Redis private, require authentication/TLS where supported, and store the URL in the hosting platform's secret manager; never commit it or place it in the APK. Every instance must point to the same Redis logical deployment/database. Redis is an optional runtime integration until configured, and adding the client dependency does not provision Redis or enable multi-instance deployment by itself. Validate the Redis service, network policy, failover behavior, and lock contention in the target hosting environment before scaling out. The lock coordinates stream health probes only; it is not a global worker leader election or a lock for unrelated tasks.


The Owner-only `GET /v1/admin/production-readiness` preflight performs a bounded Redis `PING` when `CRICKET_GURU_REDIS_URL` is configured. An absent Redis URL is reported as informational single-process mode; a configured but unreachable Redis service is reported as `needs_attention`. This check does not prove multi-host failover or lease correctness; use the dedicated integration test for real contention testing.

The optional real-Redis contention integration test is `RedisSourceHealthLockIntegrationTests.test_independent_redis_clients_never_run_probes_concurrently` in `server/tests/test_preview_streams.py`. Set `CRICKET_GURU_TEST_REDIS_URL` to a dedicated test Redis database before running the Server Tests workflow/test suite to exercise two independent Redis clients contending for the same lock. Do not point this test at production Redis; it creates and releases the health-probe lock key. Without this variable the integration test is intentionally skipped, while mocked lease-loss/fail-closed tests still run.
 in `server/tests/test_preview_streams.py`. Set `CRICKET_GURU_TEST_REDIS_URL` to a dedicated test Redis database before running the Server Tests workflow/test suite to exercise two independent Redis clients contending for the same lock. Do not point this test at production Redis; it creates and releases the health-probe lock key. Without this variable the integration test is intentionally skipped, while mocked lease-loss/fail-closed tests still run.

## Docker Compose production deployment scaffold

The repository includes a production-oriented Docker image and Compose file:

- Build image: `server/Dockerfile` (Python 3.11, non-root runtime user, HTTP health check).
- Compose: `docker-compose.production.yml` (API + private Redis service, persistent SQLite/backup/Redis volumes, restart policies).
- Environment template: `.env.production.example`. Copy it to `.env` on the host and replace every placeholder. The real `.env` must remain private and must never be committed.
- Generate `CRICKET_GURU_ADMIN_TOKEN` with a cryptographically secure random generator. Generate `CRICKET_GURU_CONFIG_ENCRYPTION_KEY` with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Use a long URL-safe random value for `REDIS_PASSWORD` because it is embedded in the internal Redis URL.
- Start from the repository root with `docker compose --env-file .env config` to validate interpolation, then `docker compose --env-file .env -f docker-compose.production.yml up -d --build`.
- The API port binds to loopback only; put a separately configured HTTPS reverse proxy in front of it. Redis is not published to the host network.
- SQLite, backups, and Redis AOF data use named persistent Docker volumes. Configure encrypted off-host backups separately; local volumes are not disaster recovery.
- Check `docker compose -f docker-compose.production.yml ps`, container logs, `/health`, and the Owner-authenticated `/v1/admin/production-readiness` endpoint after deployment.

This is a deployment scaffold, not proof of deployment. It does not provision a host, domain, TLS certificate, firewall, off-host backup, Telegram/Firebase credentials, or external providers. Validate Compose on the target Docker host and test a real Redis-backed two-instance setup before enabling horizontal scaling. Do not run multiple API replicas against the same SQLite file; SQLite is not a shared multi-host database.

## Container runtime hardening

The production Compose API container runs with a read-only root filesystem, all Linux capabilities dropped, `no-new-privileges`, a bounded PID count, a small `/tmp` tmpfs, and Docker init. SQLite and backup writes remain on their dedicated persistent volumes. Redis also has `no-new-privileges` and a bounded PID count; its data remains on the persistent Redis volume.

These settings reduce container privileges but do not replace host hardening, network firewalling, TLS termination, secret rotation, vulnerability remediation, or runtime monitoring. Validate the Compose file and run an application smoke test on the target Docker host before production use.

The Dockerfile uses a multi-stage build: Python and application dependencies are prepared in the builder stage, then only the merged Python runtime and application are copied into a minimal Debian runtime stage. Build-only `setuptools` files are removed from the final image. CI uses Trivy for OS package HIGH/CRITICAL findings and the existing `pip-audit` job for Python direct/transitive dependencies; these checks are complementary, not duplicate scanners.

## Encrypted off-site database backups

- The existing SQLite backup operation now optionally uploads a client-side Fernet-encrypted copy to an S3-compatible private bucket. The local verified snapshot remains available even if remote upload fails; the result reports `uploaded`, `not_configured`, or `upload_failed`.
- Configure `CRICKET_GURU_OFFSITE_BUCKET`, `CRICKET_GURU_OFFSITE_ACCESS_KEY`, `CRICKET_GURU_OFFSITE_SECRET_KEY`, and a dedicated `CRICKET_GURU_OFFSITE_ENCRYPTION_KEY`. Set `CRICKET_GURU_OFFSITE_REGION` and optionally `CRICKET_GURU_OFFSITE_ENDPOINT` for providers such as Cloudflare R2. Do not reuse the app configuration encryption key.
- Generate the encryption key on a trusted machine with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Store it in the host secret manager separately from object-storage credentials. If the key is lost, remote backup contents cannot be decrypted.
- Objects are written under `cricket_guru-encrypted-backups/` with a `.fernet` suffix. The production readiness report checks that the newest local snapshot has a corresponding remote object. A successful object check does not prove a full restore; schedule a controlled restore drill.
- Remote bucket versioning, private access, lifecycle/retention, cross-region replication, and credential rotation must be configured in the storage provider. No bucket, account, credential, or encryption key is provisioned by this repository change; off-site backups remain inactive until the deployment host is configured.

### Encrypted off-site restore

- Owner-authenticated `GET /v1/admin/database/offsite-backups?limit=50` lists remote encrypted snapshots by their validated backup IDs.
- Owner-authenticated `POST /v1/admin/database/restore-offsite` accepts JSON `{"backup_id":"cricket_guru-....sqlite3"}`. The server downloads only the exact object under the fixed `cricket_guru-encrypted-backups/` prefix, enforces a 512 MiB encrypted-object limit, decrypts/authenticates with the dedicated Fernet key, and verifies SQLite integrity before restore.
- The existing restore path creates a fresh pre-restore local safety snapshot and automatically rolls back if the restore or post-restore integrity check fails. The imported remote snapshot is retained in the local backup directory for audit/recovery.
- Remote restore is destructive to the live database after validation; use it only for an intentional recovery. Test first in a non-production environment. The server does not automatically restore from cloud storage.
- The endpoints require the existing Admin/Owner authorization. A configured private bucket and valid credentials/key are still required; this code change does not provision storage or perform a live cloud restore test.

### Off-site backup integrity verification

Newly uploaded encrypted objects include SHA-256 metadata for both ciphertext and the original SQLite snapshot. Upload is reported successful only after a remote HEAD request confirms the stored object size and required metadata. Production readiness compares the latest local snapshot's SHA-256 with the remote object's plaintext checksum metadata. During remote restore, the server verifies object identity, ciphertext checksum, Fernet authentication/decryption, plaintext checksum, and SQLite integrity before it creates the pre-restore safety snapshot and performs the restore.

Backups uploaded before this checksum metadata was introduced will not pass the new readiness/restore metadata checks; create a fresh backup after deploying this version. SHA-256 metadata verification is an integrity signal, not a substitute for a full recovery drill or independent provider-side immutable retention.

### Bucket versioning and lifecycle retention checks

- Set `CRICKET_GURU_OFFSITE_RETENTION_DAYS` to the minimum number of days the bucket lifecycle must retain encrypted backup objects (default 90; accepted range 1-3650).
- The production readiness report now independently checks S3 bucket versioning and an enabled lifecycle expiration rule applying to the encrypted backup prefix. A missing, disabled, too-short, or unsupported provider policy is reported as a warning/not-ready check.
- Configure bucket versioning and lifecycle rules in the storage provider console before expecting these checks to pass. The application deliberately does not mutate bucket policies or delete remote objects; this avoids requiring broad storage-administration permissions on the runtime credentials.
- For versioned buckets, configure noncurrent-version retention separately in the provider lifecycle policy. Validate provider-specific behavior and perform a restore drill before production.

### Non-destructive off-site recovery drill and Owner alerts

- Owner-authenticated `POST /v1/admin/database/verify-offsite` accepts JSON `{"backup_id":"cricket_guru-....sqlite3"}`.
- The drill downloads the exact encrypted object from the fixed backup prefix, enforces the 512 MiB cap, verifies object identity and ciphertext SHA-256, authenticates/decrypts with Fernet, checks plaintext SHA-256, and runs SQLite `PRAGMA integrity_check` on an isolated temporary file.
- This endpoint does **not** import the snapshot, create a local retained backup, or replace/modify the live database. The response explicitly reports `live_database_changed: false`.
- Failed encrypted uploads, automatic daily snapshot failures, manual snapshot failures, and failed recovery drills enqueue a deduplicated Owner alert through the existing persistent Telegram notification outbox. Delivery still requires Telegram to be configured and enabled; queued alerts are retried by the existing worker.
- A successful drill proves that the selected object can be downloaded, decrypted, and opened as a valid SQLite database at that time. It does not prove that application-level data is semantically correct or that the production service can be restored without a separate controlled restore exercise.


## Cricket fixture discovery sources (read-only)

The Owner-only endpoint GET /v1/admin/sports/fixture-provider/preview?limit=30
and the Admin AI read-only tool inspect_fixture_discovery_sources inspect two
authorized cricket fixture sources without writing to the match database:

- CricketWorld upcoming and live pages are the canonical source because their
  fixture rows include explicit GMT/UTC schedule times and match identities.
- TodayMatchPrediction's dedicated today/tomorrow cricket pages provide
  secondary fixture candidates. Their displayed time zone is not explicit, so
  the backend does not convert a secondary-only candidate into scheduled_at.
- A secondary candidate is marked corroborated only when both team identities,
  day/month, and displayed clock time exactly match a CricketWorld event.
  Unmatched candidates remain non-importable and are returned for further
  verification; prediction/odds content is never imported.
- The preview reports source availability, parsed counts, cross-source matches,
  and bounded fixture/candidate samples. It is strictly read-only
  (database_writes: 0) and requires Owner authentication.
- The existing CRICKET_GURU_FIXTURE_SYNC_ENABLED switch remains disabled by
  default. Do not enable production fixture ingestion until the Owner explicitly
  approves the ingestion policy and validates the source results.

The Viewer and Admin Flutter apps are not modified by this backend-only feature.

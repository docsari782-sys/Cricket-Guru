# Cricket Guru — Autonomous Sports Operations

## Mission

The system exists to make authorized sports matches reliably available as live streams in Cricket Guru Viewer. AI chat is a control and explanation interface, not the product's primary objective.

The policy contract is `config/ai_sports_operations.yaml`. It is deliberately shipped with `system.enabled: false`: a policy file alone does not activate automation. Runtime loading, schema validation, provider adapters, durable jobs, Admin review APIs, and end-to-end playback tests must be implemented before enablement.

## Fixture provider adapter contract

The backend calls the server-configured HTTPS endpoint every five minutes (only when explicitly enabled). It sends `from`, `to`, `sports=cricket,football` and `limit` query parameters. If a provider key is configured it is sent only as a server-side Bearer header; credentials in endpoint URLs are rejected.

Expected response:
```json
{
  "events": [
    {
      "id": "provider-stable-event-id",
      "sport": "cricket",
      "home_team": "Bangladesh",
      "away_team": "India",
      "title": "Bangladesh vs India",
      "competition": "Example Series",
      "status": "upcoming",
      "scheduled_at": "2027-01-10T10:00:00+06:00"
    }
  ]
}
```

Required fields are stable provider event ID, supported sport, both team names, provider status (`upcoming` or `live`) and timezone-aware ISO-8601 kickoff. The adapter converts kickoff to UTC, creates a stable local ID from provider + event ID, and inserts only new events. It never overwrites an existing Admin match. Invalid records and ID collisions are counted as rejected. Finished records are not imported by this adapter; the trusted finished-match verifier handles completion.

Environment:
- `CRICKET_GURU_FIXTURE_SYNC_ENABLED=false` by default; set true only after provider and test validation.
- `CRICKET_GURU_FIXTURE_PROVIDER_URL` — HTTPS endpoint implementing the contract.
- `CRICKET_GURU_FIXTURE_PROVIDER_NAME` — stable provider namespace used for idempotency.
- `CRICKET_GURU_FIXTURE_PROVIDER_KEY` — optional server-side Bearer credential.

Owner-only diagnostics: `GET /v1/admin/sports/fixture-provider/status`. The AI capability endpoint reports runtime readiness separately from whether the adapter code exists.

## Operating model

1. **Fixture intelligence** — ingest cricket and football fixtures from a documented, licensed data provider. Store provider event IDs, teams, competition, venue, UTC kickoff and provider status. Gemini may normalize names or summarize discrepancies; it must never invent a fixture or become the source of truth.
2. **Source research** — collect candidate HLS/M3U8 references and their source-page, ownership/authorization evidence, match association and discovery timestamp. Candidate collection is not permission to publish.
3. **Verification** — safely fetch bounded playlists and at least one media segment. Check event/team identity, redirects, DNS/IP targets, timeouts and response size. HTTP 200 by itself is not proof of playback.
4. **Admin review** — every candidate with unknown rights, uncertain match identity, policy/security flags, or missing authorization evidence is held in the private Admin queue. Admin may approve, reject, defer, request evidence, or submit a source manually. Every decision is audited.
5. **Controlled publishing** — only a preconfigured allowlisted source with documented authorization, verified match identity and passing HLS health checks may be automatically approved under policy. Otherwise explicit Admin approval is required. Admin approval does not create rights that do not exist.
6. **Live operations** — automatically monitor approved primary and backup sources, switch only to an approved healthy backup, record every failover and alert Admin when recovery repeatedly fails.
7. **Lifecycle** — show STARTING_SOON before kickoff; mark LIVE and FINISHED only from a trusted provider's event status. Keep a verified finished match for the configured 12-hour Viewer retention, then expire it while preserving audit history.
8. **Self-healing** — retry transient provider/network failures with bounded exponential backoff, isolate failed jobs, alert on stale workers/provider auth failures, and expose diagnostics to Admin.

## Implemented source research and technical triage

When `CRICKET_GURU_BRAVE_SEARCH_API_KEY` is configured, the supervised worker searches up to 12 exact upcoming/live matches per scan, at a 15-minute scan interval and a 60-minute per-match rescan interval. It runs three distinct search intents per match, up to 20 results per query and a 240-query daily ceiling. It retains direct HTTPS media manifests (`.m3u8`, `.m3u`, `.mpd`) and public HTTPS source/watch pages in the private Pending queue. Credential-bearing URLs and unsafe/private hosts are rejected. Source pages are preserved as research leads and passed through a bounded static HTML/JSON extractor; any extracted manifest is separately queued for Admin review with source-page provenance.

Each web candidate now stores bounded provenance: search result title/description, source host, match title, observation time, candidate kind (`media_manifest` or `source_page`), a conservative team-name overlap hint (`high`/`medium`/`low`), matched-team count, and an explicit conflicting-opponent-pair flag. If a result title explicitly names a different `A vs B` pairing, identity confidence is forced to `low` with reason `conflicting_opponent_pair`, even if one expected team appears elsewhere. Reversed home/away order is accepted as the same pairing. Evidence remains a review hint only: it cannot prove event association or source authorization, and unknown/low-confidence candidates remain Pending for Owner review.

The worker performs a bounded source-page extraction pass (up to four pages per cycle, 128 KiB per page, 12 manifests per page). It reads only public HTTPS HTML/JSON responses through the existing DNS-pinned public-IP transport, does not follow redirects or execute JavaScript, and extracts manifest URLs exposed in standard URL attributes or page text. Relative URLs are resolved against the source page; unsafe hosts, non-HTTPS URLs and credential-bearing query strings are rejected. Extracted manifests are deduplicated and inserted as separate Pending candidates with parent-page provenance and unknown-rights metadata. Page extraction is retried no more than once per six hours unless explicitly forced. The worker then technically probes up to 12 pending direct-media candidates per cycle, checking the manifest and a referenced media resource without following redirects. Healthy candidates remain Pending; this phase never approves rights, registers a source, or makes a candidate Viewer-eligible. This is static HTML/JSON extraction only: pages that build player URLs dynamically with JavaScript are not evaluated.

Owner workflow remains separate: inspect Pending candidate and evidence, accept/reject it, then explicitly register accepted candidates into the stream registry. Registration creates an unapproved source; a separate authenticated source approval and health validation are still required before Viewer playback can use it.

Runtime readiness is reported through the AI capability catalogue. The web search provider remains disabled when its server-side API key is absent. Search provider availability and technical probe success are not proof of licensed rights or production readiness.

## Viewer primary/backup sequence

The existing `GET /v1/matches/{match_id}/streams` response retains its ordered `sources` array for backward compatibility and now additionally exposes `primary_source_id`, `backup_source_ids`, `failover_sequence`, and `failover_candidates_ready`. The sequence is exact-match scoped and includes only approved, enabled, healthy live sources with a probe no older than 180 seconds. Recovery prediction remains advisory. The reliability score now separately accounts for current server probe health, bounded Viewer feedback, qualified cross-match domain history, and a capped consecutive-probe-failure penalty. Its confidence is explicitly low/developing/strong based on actual exact-match feedback sample count; no samples are not presented as strong evidence. The score never changes approval, enabled state, or stored priority. This API publishes the ordered candidate sequence; actual playback switching and success must be performed and confirmed by the Viewer Player. It does not claim that an HTTP manifest probe guarantees playable video.

The Owner-only operations status endpoint also reports per-live-match fresh approved source count and whether at least one backup candidate exists. Pending or unapproved candidates never count toward readiness.

## Grounded operations status for the in-app AI

The Owner-authenticated `GET /v1/admin/sports/operations/status` endpoint returns a timestamped snapshot directly from the configured database: live/upcoming/finished match counts, stream-source totals and health, Pending/accepted/rejected source-review counts, and fixture/search provider readiness. The capability catalogue advertises this as a read-only AI inspection tool. The snapshot explicitly reports that technical candidate triage does not grant broadcast rights or activate unapproved sources. It is an API capability; the existing Admin/Viewer UI has not been changed in this development branch.

## Autonomy boundary

### Runs without routine Admin involvement
- fixture refresh, normalization and deduplication;
- source discovery and technical probing;
- trusted score/status refresh;
- switching between already-approved healthy sources;
- verified lifecycle updates and retention cleanup;
- bounded retries, monitoring, audit events and alerts.

### Requires Admin review
- rights/authorization unknown or unverified;
- ambiguous match association or conflicting provider facts;
- security/policy warnings;
- new manually supplied links until validated;
- replacing an Admin-locked source or making a material change outside the approved policy.

### Never allowed
- bypassing paywalls, authentication, DRM or access controls;
- publishing unlicensed or unknown-rights streams;
- inventing fixtures, scores, kickoff times or LIVE/FINISHED status;
- exposing secrets or deleting a match without verified completion.

## Required services and configuration

| Component | Requirement |
|---|---|
| Sports data | Normalized JSON fixture adapter wired into worker; real provider URL/key, cricket + football coverage, event IDs, UTC kickoff, rate limits and usage rights still need configuration and testing |
| AI | Gemini key stored server-side; normalization/research only; strict structured-output validation |
| Stream sources | Owner-managed allowlist and rights evidence; discovery feeds are untrusted input |
| Database | Durable managed Postgres or verified persistent disk; production SQLite on ephemeral storage is not acceptable |
| Queue/worker | Durable retries, idempotency, dead-letter handling and worker health |
| Scheduler | Managed cron or always-on worker; GitHub Actions heartbeat is not a reliable scheduler |
| Admin | Private review queue, approve/reject/defer/request-evidence, manual source entry, audit trail, emergency stop |
| Viewer | Read-only API data; existing black/orange UI and current release behavior remain unchanged |

## Suggested cadence

- fixture discovery: every 5 minutes;
- live score/status refresh: every 60 seconds, subject to provider limits;
- stream playlist + segment health: every 5 minutes;
- worker heartbeat: every 60 seconds;
- retries: bounded exponential backoff with a dead-letter queue.

Cadence must be tuned to the selected provider's documented rate limits. Do not poll a free API beyond its allowed quota.

## Enablement checklist

Do not set `system.enabled: true` until all readiness checks in the YAML pass. In particular:
- select and test an actual fixture provider implementing the normalized events contract at CRICKET_GURU_FIXTURE_PROVIDER_URL; a live/recent-only endpoint is not enough for global upcoming fixtures; configure CRICKET_GURU_FIXTURE_SYNC_ENABLED=true only after validation;
- confirm API terms, coverage, attribution and commercial-use permission;
- implement the provider adapter and idempotent fixture upsert;
- implement a durable DB/queue and prove recovery after restart;
- implement the Admin review API/UI and owner-only authorization;
- implement SSRF-safe HLS probing and authorized-source policy;
- prove a complete test: provider fixture -> candidate source -> review/auto-approval under allowlist -> playback health -> Viewer -> verified FINISHED -> 12-hour expiry;
- prove emergency stop halts all publication and discovery jobs.

## Current implementation status

The backend includes a supervised worker, configured provider-feed discovery, optional Brave web-search candidate discovery, Owner Pending review APIs, bounded SSRF-aware manifest/media probing, live-score provider polling, AI gateway/conversation/approval modules and event reporting. A provider-neutral fixture ingestion adapter is wired into the worker; it imports normalized trusted-provider events, deduplicates on provider event ID, preserves existing Admin records, and remains disabled until explicitly configured. Search candidates carry conservative match-identity hints and explicit unknown-rights metadata; both direct manifests and public source pages are retained for Admin review. Technical probe results never auto-approve or activate them. A complete verified cricket+football upcoming-fixture provider, durable production queue/database guarantees, Admin UI integration for the complete review workflow, and end-to-end automated source-to-Viewer publishing/failover still require configuration and validation. The GitHub scheduled heartbeat calls only `/health`; it is not an automation scheduler.

No production deploy, release-branch change, Admin/Viewer UI change, or provider/API subscription is performed by this configuration commit.


### Player telemetry in source reliability (advisory)
The exact-match quality comparison now reads bounded Player runtime events per source and match: buffering starts, source-switch attempts, successful switches, failed switches, and quality fallbacks. A switch-success rate is shown only when at least one actual switch attempt exists; it contributes to ranking only after five attempts. With five or more switch attempts, the score combines server probe health and observed Player switch success (and includes Viewer feedback when that evidence also reaches five samples). Below the threshold, Player data is displayed but does not influence ranking. Missing telemetry is never treated as success. Player `buffering_end` events may carry a bounded client-measured `duration_ms`; the match recovery report exposes buffering recovery counts, average and maximum measured duration, and sample confidence. Missing samples remain null and do not produce a guessed recovery time. Successful switch events may also carry a bounded client-measured `duration_ms`; the backend reports the duration sample count, average, and maximum separately. Missing duration samples remain null and are never converted into an estimated recovery time. Duration metrics are diagnostic only and do not change approval, enabled state, stored priority, or Viewer activation. This remains advisory and does not mutate source approval, enabled state, stored priority, or the protected Viewer Player.


### Recurring Player switch-failure intelligence (advisory)
The exact-match playback recovery report now classifies source-switch failure patterns from actual Player switch attempts. Fewer than five attempts are always marked insufficient evidence. With at least five attempts, repeated failures are flagged only when there are at least three failures and the observed failure ratio is at least 40%; a lower watch signal requires at least two failures and a ratio of at least 20%. Confidence is low/developing/strong by actual attempt count. The report provides an Admin probe-recheck recommendation but never disables, deprioritizes, approves, rejects, or replaces a source. Aggregate and per-source assessments are explicitly advisory and expose the underlying attempt/failure counts and ratio.


### Evidence-backed Admin Review Proposal Engine (read-only)
Owner-only endpoint `GET /v1/matches/{match_id}/streams/admin-review-proposals?hours=12` compiles exact-match source state and Player switch telemetry into an ordered review queue. It can propose a rights/source review for unapproved entries, a probe recheck for unhealthy/degraded health, repeated probe failures, stale approved/enabled probe evidence, or recurrent Player switch failures; weaker switch-failure signals are marked for monitoring. Every item includes reason codes, urgency, health/approval/enabled state, probe-failure streak, observed attempt/failure counts, failure ratio and confidence. It returns no stream URLs or credentials. This is a read-only computed report, not a persisted or automatically executed job: no source is approved, enabled, disabled, reordered, or activated, and Owner review remains mandatory.


Admin review proposals now classify probe errors into bounded categories (timeout, DNS/network, TLS/certificate, manifest validation, upstream client/server, other) and expose whether probe evidence is fresh, stale, or missing. Raw error strings, URLs, and possible query-string credentials are never returned in the proposal payload. This is diagnostic metadata only and does not change source state.


### Owner-triggered exact-source recheck

The Owner may request a bounded recheck for one source using `POST /v1/matches/{match_id}/streams/{source_id}/recheck`. The endpoint requires Owner authentication, an existing source belonging to that exact match, and both Admin-approved and enabled state. It probes only that source (maximum one distinct URL), records ordinary health transitions, and returns a sanitized outcome category without raw error text or source URL. It cannot approve, enable, disable, reprioritize, or activate a source. Unapproved or disabled sources are rejected; source rights remain a separate Admin decision.


## Post-probe decision intelligence

The Owner-triggered exact-source recheck response includes a conservative decision
summary derived from the measured health transition, consecutive failure count,
and sanitized error category. A recovered source is monitored and playback
telemetry is collected; degraded or unhealthy sources receive Owner-visible
recheck/review recommendations. Upstream 4xx/5xx outcomes are routed to an
availability and rights review rather than access-control bypass.

This decision is advisory, uses low confidence for a single probe, and never
approves, enables, disables, activates, or reprioritizes a source. Source changes
remain Owner-controlled.


## Persisted AI decision history

Every Owner-triggered approved-source probe recheck stores its sanitized, advisory
decision in `stream_ai_decisions`. The record contains the exact match/source,
decision category, recommended next action, evidence scope, and probe timestamp;
it does not store raw source URLs, credentials, or upstream response bodies.
History is bounded to the newest 5,000 decisions.

Owner-only API:
- `GET /v1/matches/{match_id}/streams/ai-decisions?limit=50`
- Optional exact-source filter: `&source_id={source_id}`
- Limit is constrained to 1–100 records.

The history is diagnostic memory for comparing future decisions. It does not
schedule probes by itself and never approves, enables, disables, activates, or
reprioritizes sources. SQLite persistence remains subject to the deployment
filesystem's durability; ephemeral storage is not a durable long-term ledger.

## AI decision trend intelligence

The Owner-only decision-history API now returns a bounded trend summary alongside
individual records. It groups outcomes by exact source, counts healthy/recovered/
degraded/unhealthy/inconclusive decisions, and compares earlier versus more recent
samples. Fewer than five usable decisions always yields `insufficient_evidence`;
confidence is labelled developing at 5–9 samples and strong at 10 or more. The
comparison requires at least two observations in each half and a failure-rate
movement of at least 20 percentage points before reporting improving or worsening.

The summary may recommend additional evidence collection, bounded monitoring,
recovery monitoring, or Owner review of recurring failures. It is advisory only:
it does not schedule probes, change source state, approve rights, or reprioritize
a stream. Results are limited to the exact match and any requested exact-source
filter, and are computed from the same bounded history returned by the API.

## Automated worker probe decision capture

The existing scheduled live/preview source health worker now feeds its measured
probe outcomes into the existing `stream_ai_decisions` history. Only approved,
enabled sources in the worker's existing live/near-kickoff scope are considered.
A decision is stored immediately when the decision/health/action materially
changes; unchanged outcomes are sampled at most once every 15 minutes per source.
History retention remains bounded to the newest 5,000 records.

Worker-generated records identify their evidence as `automated_worker_probe`,
separately from Owner-requested manual rechecks. Probe decisions remain advisory:
they do not approve, enable, disable, reprioritize, or activate sources. The worker
still runs only when the existing backend worker process is alive and its automation
cycle is enabled; this does not create an always-on uptime guarantee.

## Adaptive source probe scheduling

The existing worker now keeps a per-match/per-source probe schedule for approved,
enabled sources within its existing live and near-kickoff preview scope. Newly
eligible sources are scheduled immediately. Subsequent checks use measured AI
probe outcomes: degraded/recovered sources after 5 minutes, unhealthy/inconclusive
sources after 10 minutes, healthy sources after 15 minutes, and upstream 4xx/5xx
availability or rights-review signals after 30 minutes. The worker checks at most
200 due sources per cycle with its existing concurrency bound; sources not yet due
are skipped rather than re-probed every worker cycle.

Owner-only read-only visibility is available at
`GET /v1/streams/monitoring-schedule?limit=100`. It returns schedule timestamps,
intervals, source health and decision labels without exposing source URLs. This
scheduler only controls when an existing approved source is probed; it does not
approve, enable, disable, activate, or reprioritize sources. It depends on the
existing backend worker process and its configured automation cycle, and is not
an always-on guarantee.

## Two-step recovery verification

When an approved, enabled source changes from degraded/unhealthy to healthy, the
worker records recovery as pending verification. A second consecutive successful
server-side probe is required before the recovery is marked verified. If that
follow-up probe fails, verification is marked failed and the existing health and
adaptive scheduling logic determines the next check. This is measured server
probe evidence only; it does not guarantee Viewer-device playback.

Owner-only status is available at
\`GET /v1/streams/recovery-verifications?limit=100\`. It exposes verification
states and timestamps without stream URLs. Verification does not change source
approval, enabled state, priority, or Viewer behavior.


## Fair source-probe scheduling

Pending media candidates are selected with a round-robin window across match IDs,
rather than allowing one match's older queue to occupy the entire probe batch.
Within each match, higher-confidence match identity is preferred, with direct media
manifest candidates used as a tie-breaker. Public watch/source pages are filtered
out in SQL before the bounded candidate batch is selected; they remain available
for the separate page-extraction and Owner-review flow. The per-cycle probe cap,
15-minute candidate recheck interval, technical-only probe behavior, and no
auto-approval policy remain unchanged.

## Fair match web-research rotation

The web-search discovery scan now evaluates a bounded pool of up to 5,000 eligible
live and next-24-hour upcoming matches, then selects the 12 least-recently-scanned
matches first. Never-scanned matches are first; live fixtures win ties, followed
by scheduled time and stable match ID. A one-hour per-match rescan cooldown and
the existing daily query budget remain in force. This prevents an early block of
fixtures from repeatedly monopolizing the research batch. Status includes the
candidate-pool size, eligible-match count, and selection strategy.

## Due-only candidate batching

The bounded media-probe and source-page extraction SQL queues now exclude candidates
whose last check is still inside its cooldown before applying the batch limit.
Missing or malformed timestamps remain eligible for recheck. This prevents a large
backlog of recently checked older rows from occupying the first 500 media-probe
slots or 200 page-extraction slots and starving unchecked candidates farther down
the queue. Forced runs retain their existing bypass.

# Cricket Guru AI Autonomy Master Plan

Status: implementation plan and capability contract  
Protected baseline: Cricket Guru Viewer/Admin Final Release (no UI or release-branch changes)  
Backend integration target: `setup/cricket-guru-independent-app`

## Product objective

Make the owner-facing AI the primary day-to-day operator of Cricket Guru. The owner should be able to state an outcome in Bengali or English; the agent should inspect current state, research when needed, plan, execute every pre-authorized safe step, verify the result, and report exceptions. Routine manual work should approach zero.

"Zero owner work" is not a safe or technically honest promise for every case. The system must still request owner approval for irreversible, high-impact, legal, financial, privacy-sensitive, public-release, secret, or rights-sensitive actions. The design target is **zero routine work and one-tap approval only for exceptional/high-impact operations**.

## Existing backend capabilities discovered during audit

- Bengali-first AI gateway with provider configuration, Gemini grounded web research relay, live cricket context and optional football provider adapter.
- Read-only tools for app health, match monitoring and match catalogue.
- Owner-approved match create/status and channel enable/disable proposals.
- Separate owner approval API for bot/maintenance controls, stream source approval/enable/disable/priority, match status/schedule changes, and discovered-source accept/reject/register.
- Source discovery from explicitly configured feeds and web search; candidates remain pending and are not player-eligible by default.
- Stream source health checks, recovery analytics, channel health checks, match score sync and a supervised in-process automation worker.
- Local database backups plus optional encrypted S3-compatible offsite backup and readiness checks.
- AI capability registry, developer access grants/scopes, code-change proposals, and owner review workflows.
- Persistent conversation endpoints and SSE delivery endpoint have been added. The current SSE endpoint emits after the provider response is complete; it is not token-by-token streaming.
- Current Admin app client has not yet been wired to the new conversation API. The backend uses SQLite; the current Render service is Free and has no Render Postgres instance, so persistence across host replacement/redeploy is not guaranteed unless durable storage is configured.

## Required agent capabilities

### 1. Conversational intelligence
- Bengali/English natural conversation, context carry-over, message editing/retry, conversation search, summaries and owner-controlled retention.
- True upstream token streaming, reconnect/resume, cancellation and clear tool-progress events.
- Voice input/output with Bengali speech recognition and synthesis, push-to-talk, transcripts and opt-in audio retention.
- Explicitly show when information is live, cached, inferred, unavailable, or unverified.

### 2. Cricket Guru operational awareness
- Read-only tools for matches, match schedules/results, live scores, streams, channels, provider/feed status, bot/maintenance state, worker heartbeat, database integrity, backup readiness, alerts, API metrics and recent audit events.
- External service checks for Render, Firebase, Cloudflare Worker, GitHub and Codemagic where supported and authorized; never imply an external service was checked if no connector/API credential exists.
- Health snapshots with timestamps, evidence, severity, probable cause and recommended remediation.
- Cross-check live match counts and fixture identity against trusted configured providers; do not invent scores, dates, links or stream availability.

### 3. Sports research and match operations
- Search upcoming/live/finished fixtures across Cricket, Football and additional sports only when a trusted provider is configured.
- Normalize provider data into one internal schema, deduplicate fixtures, record source provenance and freshness, and reject conflicting/unverified results.
- Automatically prepare complete match drafts; use owner approval for create/edit/status/schedule changes unless an explicit low-risk policy is later approved.
- Never invent a playable stream. Verify source reachability and freshness; source rights/licensing remain a separate owner responsibility.

### 4. Stream and channel operations
- Inspect channel catalogues, import health, stream health, source failures, playback recovery and match/source associations.
- Research and collect candidates into a quarantined pending queue.
- Probe with DNS/IP pinning, strict redirect policy, timeouts, size limits and safe URL validation.
- Propose source approval/enable/disable/priority and channel changes using exact IDs and current-state revalidation.
- Require owner approval before making a candidate player-eligible unless a future, narrowly scoped, rights-cleared automatic policy is explicitly configured.

### 5. Automation and background work
- Durable job queue with job IDs, schedules, priorities, leases, retries, exponential backoff, idempotency keys, dead-letter queue, cancellation, progress and audit trail.
- Separate always-on worker from the web API process; health/heartbeat and restart supervision.
- Periodic fixture discovery, score sync, stream health checks, channel checks, stale-match cleanup, backup verification and daily owner reports.
- Jobs must survive deploy/restart and avoid duplicate writes. Free hosting sleep/ephemeral storage is not sufficient for a guaranteed 24/7 or multi-day queue.

### 6. Developer/maintenance agent
- Read repository files and diagnostics through scoped tools.
- Create isolated feature branches, make bounded code changes, run tests/security scans, open PRs, summarize diffs and verify deployment health.
- No arbitrary shell, unrestricted SQL, unrestricted filesystem, arbitrary network access, or access to raw secrets.
- No edits to protected Viewer/Admin release branches or Final Release backup.
- Production deploy, release signing, app-store publishing, destructive migrations and rollback remain separately approved actions.

### 7. Reliability, security and governance
- Durable encrypted conversation/task/audit storage; backups with restore drills, object versioning and retention.
- Per-tool permission scopes, least privilege, owner session verification, rate limits, request budgets, model/provider failover only when explicitly configured, and cost ceilings.
- Treat model output, web pages, provider feeds, uploaded playlists and tool output as untrusted data; defend against prompt injection and SSRF.
- Secret values never enter prompts, chat history, logs, source control or capability responses.
- Audit every tool call, proposal, approval, execution, rejection, timeout and post-action verification.
- Idempotency and optimistic concurrency for all writes; rollback or compensating actions where possible.
- Privacy-aware retention and export/delete controls.

## Permission model

| Permission class | Default policy | Examples |
|---|---|---|
| Read-only owner scope | Auto-allowed | Counts, match list, health, logs summaries, provider status, backup status |
| Safe reversible operation | Auto only after policy + tests | Retry health probe, refresh cached data, re-run safe sync, create backup |
| Owner-confirmed operation | Proposal first | Match create/edit/status, schedule, stream source activation, bot/maintenance controls |
| High-impact operation | Explicit confirmation every time | Production deploy, database restore/migration, bulk changes, public announcement, app release |
| Never granted to model | Denied | Read secret values, arbitrary shell/SQL, unrestricted network, disable audit/security, delete backups, bypass approval |

## Work packages and acceptance criteria

### P0 — Correctness and security gate
- Resolve the persistent-conversation API integration with the Admin client without changing its visual design.
- Unify duplicate conversation schemas/routes and test ownership, deletion, retention, concurrency and migration behavior.
- Ensure conversation writes and tool outputs are redacted; cap context and request costs.
- Verify every AI action endpoint is Owner-authenticated and idempotent.

### P1 — Real agent runtime
- Replace the current single-tool-call path with a bounded multi-step tool loop (maximum steps, time budget, tool allow-list, per-step audit).
- Add planning/progress/final-response states and cancellation.
- Wire all available read-only diagnostics and existing approval endpoints as typed tools.
- Verify exact action state after approval and return an execution receipt.

### P2 — True streaming and Admin integration
- Implement provider-native streaming for supported AI providers, SSE framing, disconnect handling, cancellation and reconnect semantics.
- Connect Admin chat to conversation create/list/read/turn/stream APIs; keep existing UI style and protected release behavior unchanged.
- Add message history, retry, progress and tool-result presentation.

### P3 — Durable data and task execution
- Select a durable database/queue architecture and provision storage only after cost/plan approval.
- Migrate conversations, task queue, audit and approval records safely with backups and rollback.
- Run a separate always-on worker; prove job recovery after process restart and deployment.
- Test 48-hour scheduled task survival, duplicate prevention and alert delivery.

### P4 — Full sports operations
- Configure at least one trusted cricket provider and one football provider, then add provider cross-checking and freshness rules.
- Implement fixture discovery, deduplication, automatic draft preparation and safe owner-approved match operations.
- Complete stream candidate lifecycle, source diagnostics, rights/owner review and playback verification.
- Add other sports only with reliable data providers.

### P5 — Voice and developer agent
- Add Bengali voice input/output with user-visible privacy controls.
- Expand repository maintenance agent to isolated code/test/PR workflows and verified deploy proposals.
- Add app-store/release workflows only behind explicit signing/release approval.

### P6 — Production acceptance
- End-to-end tests from Admin chat through AI tools, approvals, database, Viewer catalogue and stream playback.
- Chaos tests for provider outages, timeouts, worker restarts, database locks and duplicate jobs.
- Security review, dependency and OS scans, backup restore drill, alert verification and cost-budget tests.
- Publish an accurate capability matrix; no feature is marked available until tested in the deployed environment.

## External configuration dependencies (owner supplies/approves; AI must never invent)

- Durable database/queue hosting and monthly budget.
- Trusted sports-data API subscriptions/keys if free tiers are insufficient.
- Bengali speech-to-text and text-to-speech provider/key if not available in the selected AI provider.
- Offsite backup bucket, encryption key and retention/versioning policy.
- Render persistent storage/always-on worker plan or an equivalent host.
- GitHub/Render/Firebase/Cloudflare/Codemagic scoped access where external operations are required.
- Stream source rights and any necessary broadcaster authorization.

## Release and deployment rules

- Backend changes start on isolated feature branches and pass Python tests, compile, Docker smoke/auth tests, dependency audit and OS scan.
- Merge only validated backend PRs to `setup/cricket-guru-independent-app`.
- Render currently has auto-deploy disabled; no deploy is assumed from a merge.
- Viewer/Admin Final Release branches, APK signing, app-store release and backup branch remain protected.
- A deployment must be explicitly authorized, followed by health checks, match-sync tests, rollback readiness and a written result.

## Current next engineering priorities

1. Multi-step agent tool loop with strict limits and audit.
2. True provider-native token streaming and Admin client API integration.
3. Durable database + durable job queue + separate worker (blocked on hosting/budget choice).
4. External diagnostics and provider cross-checking.
5. Bengali voice and expanded sports coverage.

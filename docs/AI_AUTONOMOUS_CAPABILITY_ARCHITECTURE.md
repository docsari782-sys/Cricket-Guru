> Preserved design specification from `feature/cricket-guru-ai-capability-registry`. It describes the intended autonomous AI capability registry and governance model; it is a design target, not evidence that every listed integration is implemented or enabled. Current verified status and gaps are tracked in `docs/AI_BRANCH_AUDIT_2026-12-09.md`.

# Cricket Guru Autonomous AI — Capability Registry & App Knowledge Map

Status: Development specification (not a production authorization)
Target: isolated AI Admin test environment
Baseline protection: the verified Cricket Guru Final Release Viewer, Admin, Backend/API, release branch, signing configuration and production services must remain unchanged.

## 1. Product objective

Build an app-aware autonomous agent that can understand the complete Cricket Guru product, identify missing or incomplete capabilities, research solutions, plan work, use approved tools, implement changes in an isolated development environment, run tests, report evidence, and request Owner approval for protected actions.

The AI must not merely describe work. It must be able to execute every operation for which a verified, connected, permissioned capability exists. When a capability is missing, it must identify the missing tool, credential, API, permission, license, or human input and explain how to obtain it.

## 2. App Knowledge Map

The agent maintains a versioned inventory of the product domains and their dependencies:

- Viewer app: navigation, categories, channel catalogue, playback, HLS, backup sources, PiP, quality selection, match display.
- Admin app: authentication, match management, channel management, operations controls, AI assistant, approvals, settings.
- Match operations: create/edit, schedule, publish/live/stop/finish, score and status updates, retention rules.
- Channel operations: add/edit/remove, country/category metadata, playlist imports, Xtream credentials, stream validation, enable/disable, ordering.
- Streaming: source health, recovery, failover, playback diagnostics, source approval and publishing.
- Backend/API: routes, request/response schemas, authentication, authorization, rate limits, background jobs.
- Data: schema, migrations, retention, backups, integrity and audit history.
- Infrastructure: Render services, Cloudflare Worker, Firebase, GitHub Actions, Codemagic and monitoring.
- Security: owner identity, role scopes, secrets, session lifecycle, emergency lock and audit trail.
- Build/release: test package identity, signing, CI, artifacts, release notes and rollback evidence.

Each map entry should include owner, source paths, APIs, data entities, dependencies, health checks, available actions, required permissions, test coverage, known limitations and last verified time. Unknown details must be marked unknown, never guessed.

## 3. Capability Registry

Every capability is a machine-readable record with at least:

- stable capability ID and human-readable name
- domain and description
- operation type: inspect, research, propose, execute, deploy, rollback
- tool/connector and exact operation identifier
- input schema and validation rules
- output schema and success criteria
- required scopes and risk class
- environment allowlist (test, staging, production)
- preconditions and dependencies
- dry-run support
- approval requirement
- timeout, retry and idempotency policy
- audit event name
- automated verification procedure
- availability: ready, degraded, missing, blocked, disabled
- evidence links and last verified timestamp

The registry is the source of truth for what the AI can and cannot do. The model must not invent tool names or treat a capability as available unless the registry and live tool health both confirm it.

## 4. Universal command lifecycle

1. Understand the Owner's natural-language goal and preserve the conversation context.
2. Resolve the target product object (match ID, channel ID, service, file, environment); ask one concise question if a required identifier is missing.
3. Inspect current state and relevant code/configuration/logs.
4. Compare observed state with desired state and identify missing or failed capabilities.
5. Research official documentation and trusted sources where necessary.
6. Produce a dependency-aware plan, including external credentials, licenses, data, or human actions required.
7. Check capability registry, permissions, environment, risk, and emergency lock.
8. Execute safe read-only diagnostics and isolated development tasks.
9. For protected writes, show a precise action preview and obtain explicit Owner approval.
10. Execute through a narrowly scoped tool; never through unrestricted shell, arbitrary SQL, or arbitrary network access.
11. Verify the actual postcondition independently (API read-back, test, UI check, health check).
12. Record an audit event and report completed, failed, skipped, and blocked work separately.
13. If verification fails, stop unsafe retries, preserve evidence, and propose a corrective plan.

## 5. Execution permission model

- Tier 0 — Public research: public web/documentation lookup; no account writes.
- Tier 1 — Read-only diagnostics: inspect allowlisted repository files, service health, logs and product state.
- Tier 2 — Isolated development: create feature branches, edit code, add tests, run CI/builds and create draft pull requests.
- Tier 3 — Owner-approved operational writes: match/channel changes and explicitly allowlisted operational controls, with target IDs, preview, confirmation and audit.
- Tier 4 — Protected production changes: production deploys, database migrations, credential/role/security changes, destructive actions, release publication and rollback. Require explicit per-action Owner approval and verified backup/rollback plan.

A broad "full access" grant must not silently bypass per-action approvals for Tier 3/4. Temporary access must expire, be revocable, and be scoped to the minimum required tools and environment.

## 6. Self-development ("improve its own body")

The AI may inspect its own capability gaps, propose new tools, implement them on an isolated feature branch, add unit/integration tests, and submit a draft PR. It must not grant itself new permissions, read hidden secrets, modify access controls, disable audit logging, remove emergency locks, or deploy its own changes to production.

A new tool is not usable until:
- its input/output schema is defined;
- authorization and scope checks are server-side;
- target resources are allowlisted;
- secrets are server-side and never placed in prompts/logs;
- timeout, rate limit, idempotency and failure handling exist;
- audit events are recorded;
- positive and negative tests pass;
- a human Owner reviews the capability and grants access.

## 7. Match and channel examples

### Make a match live
Resolve exact match ID; inspect current match state; verify live-control capability, permissions and required score/feed source; identify missing dependencies; propose required setup; obtain approval for the state-changing action; execute; read back match state; verify Viewer reflects the new state. Never fabricate score, stream URLs, feed credentials or kickoff times.

### Add or control a channel
Inspect channel catalogue and source configuration; validate playlist/source format and rights/authorization; test source health without exposing private URLs or credentials; propose add/edit/enable/disable action; obtain approval; execute; verify channel appears and playback works. Do not bypass source approval or publish untrusted discovered sources.

## 8. Required tools and integrations

- Research: bounded web search and official documentation retrieval.
- Repository: read, branch, commit, diff, test, draft PR; write access only to allowlisted development branches.
- CI/build: trigger and inspect GitHub Actions/Codemagic workflows and artifacts.
- Runtime: read service health, metrics and logs; controlled restart/deploy only with explicit permission.
- Product APIs: typed match, channel, stream and settings operations.
- Data: schema inspection and approved migration workflow; no arbitrary SQL.
- Observability: structured audit, error tracking, health and post-action verification.
- Memory/task state: durable project map, task plans, decisions, evidence and resumable jobs.

Every connector must be independently health-checked and expose its available operations to the registry.

## 9. Free-first and cost controls

Prefer existing connected tools and free tiers. Track provider quotas, rate limits, request costs and usage. Never switch to a paid model, create paid resources, or incur charges without explicit Owner approval. A free-tier provider may throttle or become unavailable; queue/retry safely and explain limitations rather than promising unlimited operation.

## 10. Initial implementation milestones

1. Inventory the existing backend routes, data models, app screens, workflows and connected services.
2. Implement a read-only App Knowledge Map and Capability Registry endpoint with evidence and health state.
3. Add a diagnostics/research planner that reports capability gaps and required tools.
4. Add safe development tools: isolated branch, bounded file edits, test/build workflow, diff and draft PR.
5. Expand typed product operations for matches, channels and streaming with server-side policy checks.
6. Add approval previews, idempotency, audit trail, emergency lock and rollback workflow.
7. Validate all flows in the isolated Test Admin app before proposing any production integration.

## 11. Acceptance criteria

- The agent can explain the architecture of each product domain with repository/API evidence.
- It distinguishes implemented, incomplete, missing, unavailable and unverified features.
- It identifies which exact capability/tool/permission is missing for a requested task.
- It can complete an isolated code change from request through tests and draft PR.
- It can execute only typed, allowlisted operations within granted scopes.
- Match-live and channel-control actions are verified by read-back and product-level checks.
- Every state-changing action has an Owner-visible audit record.
- Revocation and emergency lock stop subsequent privileged actions.
- No test operation changes the protected Final Release baseline.
- No unsupported capability, external credential, subscription, or successful execution is falsely claimed.

## 12. Current known limitations to resolve

- The current AI conversation path primarily creates match drafts; it is not yet a universal planner/executor.
- Existing AI developer repository access has read-only limits; GitHub write/branch/PR tools are not yet exposed to the in-app agent runtime.
- OAuth/credential handoff for the in-app agent is not complete.
- Current operational actions are a limited allowlist, not universal channel/match control.
- A successful APK build does not prove on-device login, live Gemini response, or execution capabilities.
- The current test APK must be installed and functionally tested before expanding the in-app agent runtime.

This document defines the intended architecture; it does not claim these capabilities are already implemented.

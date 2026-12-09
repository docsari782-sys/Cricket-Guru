> Historical assessment dated 2026-12-08. Some capability statements below are superseded by later backend integrations. For current branch, test, and implementation status, see `docs/AI_BRANCH_AUDIT_2026-12-09.md`.

# Cricket Guru AI — Current Capability Gap Assessment

Assessment branch: feature/cricket-guru-ai-capability-registry
Assessment date: 2026-12-08
Scope: source inspection only; no production runtime changes.

## Confirmed existing product APIs

The inspected backend already contains substantial non-AI product functionality:

- Match catalogue and detail reads: `GET /v1/matches`, `GET /v1/matches/{match_id}/details`, `GET /v1/matches/updates`.
- Admin match data and upsert: `PUT /v1/matches/{match_id}/data`, `PUT /v1/matches`.
- Live-score provider configuration and connection test: `/v1/admin/live-score-provider`.
- Match status automation configuration: `/v1/admin/match-status-automation`.
- Channel catalogue/admin CRUD/import and health: `/v1/channels`, `/v1/channels/admin`, `/v1/channels/import`, `/v1/channels/health/admin`.
- Xtream account/import/test/category/stream routes: `/v1/xtream/*`.
- Match stream sources, recommendations, health, recovery, feedback, priority proposals and reliability alerts: `/v1/matches/{match_id}/streams/*`, `/v1/streams/*`.
- Discovery source and provider-feed administration: `/v1/discovery/*`.
- Telegram status and test: `/v1/telegram/*`.

A route existing in the backend does not mean the AI has permission or a safe tool to call it.

## Confirmed current AI limits

1. `GET /v1/ai/status` reports `tools_enabled=false` and `privileged_actions_enabled=false`.
2. The AI conversation path is advisory and match-draft oriented; it does not provide a general-purpose autonomous planning/execution loop.
3. The AI Developer MCP catalog currently offers read-only repository listing/file reading, advisory findings, match inspection/draft requests, diagnostics and change proposals.
4. The repository review integration uses a public-repository read-only GitHub API path. It cannot commit code, create branches, open PRs, or run tests from the in-app agent.
5. Temporary AI Developer scopes are currently limited to diagnostics_read, change_proposals, matches_read and repository_review.
6. Existing approval actions cover bot start/stop, maintenance on/off, selected stream source operations, match status/schedule and discovery review/registration. They do not cover channel CRUD/import, all live-score provider controls, or all infrastructure operations.
7. Existing channel APIs already provide CRUD/import/health operations for authenticated Admin calls, but they are not currently exposed as typed AI Developer tools.
8. The Admin app's AI screen has a human-facing approval workflow; this is not yet a universal capability-aware executor.

## Highest-priority gaps

| Priority | Gap | Required implementation |
|---|---|---|
| P0 | AI cannot see a complete live capability inventory | Owner-only capability registry and route inventory |
| P0 | AI does not know whether a feature is implemented, healthy, or merely present | App Knowledge Map with live health/evidence and unknown-state handling |
| P0 | AI runtime cannot use typed product tools | Scoped MCP tool catalogue and server-side typed handlers |
| P1 | Channel control is not exposed to AI | Add/list/edit/import/enable/disable/delete proposals with exact channel IDs and owner approval |
| P1 | Live match control is incomplete as an AI tool workflow | Inspect match, validate live prerequisites, propose status transition, execute after approval, verify Viewer read-back |
| P1 | Live score provider configuration is not AI-operated | Readiness diagnostics first; configuration/test proposals with secret-safe handling and Owner approval |
| P1 | In-app AI cannot write to GitHub | Owner-authorized GitHub App/OAuth integration with development-branch-only writes, diff review and PR creation |
| P1 | No controlled code execution/test runner exposed to the agent | Isolated sandbox/CI tool with strict filesystem, network, CPU/time and artifact limits |
| P2 | No universal post-action verification and rollback orchestration | Typed verification contracts, audit records, idempotency and rollback playbooks |
| P2 | No persistent project/task knowledge map | Versioned architecture map, capability evidence, resumable task state and stale-data detection |

## Immediate next implementation sequence

1. Run the full server test suite for the new capability inventory endpoint before integrating it.
2. Verify the Owner-only `GET /v1/ai/capabilities` endpoint in an isolated server test.
3. Add health/evidence metadata and explicit missing/not-wired status to the registry.
4. Expose read-only channel, stream, live-score and match diagnostics through MCP.
5. Add typed write proposals for channel operations and live-match transitions; never expose arbitrary HTTP or SQL.
6. Implement the isolated GitHub development bridge and sandbox/CI tools.
7. Test all capabilities from the isolated Admin APK and only then request production integration approval.

## Safety boundary

This assessment does not authorize production deployment, database mutation, live channel changes, match state changes, GitHub writes from the in-app agent, secret access, paid provider use, or changes to the protected Final Release. The new capability inventory endpoint is read-only and Owner-authenticated. The capability map must clearly distinguish API presence from AI execution readiness.

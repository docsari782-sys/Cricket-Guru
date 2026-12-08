# Cricket Guru AI Agent — Implementation Plan

Status: Development plan only; no production changes.
Target branch: setup/cricket-guru-independent-app
Release protection: Do not modify release branch, signed APK/AAB, production database, or production service configuration as part of this plan.

## Owner goal

The Owner should be able to speak naturally in Bengali or English inside the Cricket Guru Admin App. The AI Agent should understand the request, explain unfamiliar workflows, inspect the relevant Admin capabilities, collect missing information one question at a time, prepare a safe action, ask for confirmation when needed, execute only allowlisted actions through authenticated backend tools, and verify the result.

Example: "একটা ম্যাচ এড করতে হবে, কিন্তু আমি বুঝতে পারছি না।"
Expected behavior: guide the Owner through the match details, validate teams and timezone-aware ISO-8601 schedule, show a complete preview, ask for explicit confirmation, create the match through the existing supported backend operation, then read it back and report the result. Never invent match IDs, teams, dates, or kickoff times.

## Existing baseline found in source audit

- Owner-authenticated AI gateway exists, but its provider integration is OpenAI Responses API only and paid API calls are disabled by default.
- AI status explicitly reports tools_enabled=false and privileged_actions_enabled=false.
- Existing action proposal flow supports a small allowlist (bot, maintenance, stream-source, match status/schedule, discovery review); match creation is not currently in the allowlist.
- Owner approval records are time-limited and one-time; execution is constrained by server-side validation.
- AI Developer session/MCP runtime supports sanitized diagnostics and change proposals, plus optional read-only access to the allowlisted public GitHub repository.
- ChatGPT Free custom MCP connection is not available for this account/product tier; the existing Bearer MCP endpoint is not a ChatGPT OAuth integration.
- The Owner UI currently exposes status, proposals/findings and revoke; it intentionally withholds grant until a secure runtime handoff is ready.
- Therefore, a complete conversational agent and Admin action toolset are not yet implemented.

## Required product behavior

1. Natural conversation: Bengali-first, multilingual, remembers the current task within a conversation, explains steps in plain language.
2. Guided workflows: ask only for missing fields; summarize collected data; validate before acting.
3. Admin awareness: inspect available Admin functions, app/backend health, permissions and current state using read-only tools.
4. Action execution: call only explicit backend tools with typed schemas and server-side validation. Do not use arbitrary shell, SQL, filesystem, or unrestricted HTTP.
5. Confirmation: read-only checks may run directly; consequential writes show exact action and values and require Owner confirmation. High-impact actions (delete, role/security changes, release/deploy, restore, billing) require a separate explicit confirmation and may remain unavailable to autonomous execution.
6. Verification: after execution, fetch the affected record/state and report success only when read-back confirms it.
7. Missing feature: explain the limitation and create a development-only change proposal; do not silently alter production.
8. Safety: separate AI Developer credential, short-lived session, immediate revoke, emergency lock, rate limits, audit log without secrets, idempotency for writes, and fail-closed behavior.

## Implementation phases

### Phase A — Secure runtime and free-provider decision
- Keep paid OpenAI API disabled.
- Select a genuinely available no-cost inference route only after verifying provider terms, current free quota, geographic availability, data handling, and whether a server-side API key is required.
- If the free provider requires a key, the Owner must add it privately to the server secret manager; never ask for it in chat or commit it.
- Do not claim unlimited or permanently free inference. Provide a clear fallback/manual mode if free quota is exhausted.
- Implement a proper authenticated runtime handoff. Do not expose the current Bearer-only MCP endpoint publicly without the required authorization design; implement OAuth 2.1 Authorization Code + PKCE only if the target client supports it and tests pass.
- Keep AI Developer sessions OFF until secure handoff and deployment verification are complete.

### Phase B — Admin conversational experience
- Replace task-specific prompt-only interaction with a conversation UI: message history, loading/error/retry, clear task state, accessible Bengali responses.
- Reuse the existing Admin session securely; never ask the Owner to paste an Owner token into a chat field.
- Show connection mode, free quota/availability where provider supports it, session expiry, and revoke control.
- Do not include secrets or private stream URLs in model context.

### Phase C — Read-only project tools
- Add typed tools for app/API health, matches list/detail, stream health summary, bot/maintenance status, recent audit events, and feature/configuration inspection.
- Sanitize all returned data and enforce Owner authentication on every call.
- Add tests for authorization, data minimization, timeout, rate limit, and prompt injection in tool-returned content.

### Phase D — Guided match workflows and safe actions
- Add a match-draft workflow: collect teams, tournament/series (if supported), scheduled time with explicit timezone, venue and any other required fields from the existing schema.
- Add server-side match-create capability only after inspecting and reusing the existing canonical match creation service/validation. Do not duplicate business logic or write directly to SQLite from the model.
- Show a full preview and require Owner confirmation before creating/updating a match.
- Use idempotency keys to prevent duplicate matches on retries.
- Verify by reading the saved match back and confirming it appears in the Viewer-facing match feed.
- Extend other Admin operations one at a time through typed allowlisted tools; never create a generic unrestricted "execute command" tool.

### Phase E — Development assistance
- Permit read-only review of the allowlisted Development Branch.
- Generate file-specific findings and proposed patches; store proposals for Owner review.
- Apply approved patches only on a dedicated development branch, run tests/build checks, and present the diff.
- Never merge to release, deploy, rotate secrets, change signing, or mutate production without separate explicit approval.

### Phase F — Verification and rollout
- Unit and integration tests for every tool, auth, session expiry/revocation, emergency lock, rate limits, duplicate prevention, and read-after-write verification.
- Test with a staging/test database and non-production deployment first.
- Owner acceptance checklist before any release build.
- Final Release Viewer/Admin/Backend remains unchanged until Owner separately authorizes a release change.

## Acceptance criteria

- Owner can say in Bengali: "একটা ম্যাচ এড করতে হবে, কিন্তু বুঝতে পারছি না" and receive guided one-question-at-a-time help.
- Agent can inspect match-related Admin/backend capability without exposing secrets.
- Agent can prepare a valid match draft, preview it, and obtain confirmation.
- Agent can create a match only through the canonical backend service and only after confirmation.
- Agent verifies the created match by reading it back; no false success messages.
- If the create feature is absent, agent reports this and prepares a development proposal rather than pretending to perform the task.
- Session can be revoked immediately; all privileged tools fail closed after revocation.
- No paid API calls, production deploy, or release-branch edits occur without separate Owner approval.

## Explicit non-goals

- No autonomous arbitrary code execution, shell, SQL, filesystem access, or unrestricted network requests.
- No autonomous delete, production deploy, release publishing, billing, account/role/security changes.
- No guarantee of unlimited free model usage.
- No changes to the verified Cricket Guru Final Release as part of development work.

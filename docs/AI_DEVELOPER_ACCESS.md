# CRICKET_GURU AI Developer Access

## Purpose

Provide an Owner-controlled, temporary AI developer identity for Cricket Guru. Access is OFF by default. The Owner explicitly activates it for a bounded session and can revoke it immediately.

## Existing implementation found during audit

- `server/app/ai_gateway.py` currently provides Owner-authenticated read-only advice, stream analysis, and allowlisted action proposals.
- `server/app/approvals.py` queues a limited set of operations for explicit Owner confirmation; AI proposals do not execute automatically.
- `server/app/security.py` authenticates the Owner and supports an emergency lock.
- `lib/screens/admin_ai_assistant_screen.dart` exposes the existing read-only assistant and proposal UI.
- The temporary AI Developer principal, Owner grant/revoke lifecycle, scoped MCP proposal runtime, and audit trail are now implemented. Direct ChatGPT Free custom-MCP connectivity and production deployment are not available yet.

## Security model

1. Default deny: no AI Developer session exists until the Owner activates one.
2. Separate identity: AI Developer credentials must never reuse the Owner token, Admin token, Telegram token, Firebase credentials, or deployment secrets.
3. Short-lived sessions: each grant has an explicit expiry (maximum 60 minutes in the first release).
4. Immediate revocation: revocation invalidates the active session server-side; every privileged tool call checks the live session record, not only a self-contained JWT expiry. Every call also checks Emergency Lock, so activating the lock blocks already-issued credentials immediately.
5. Unified project access: one Owner grant enables all implemented and configured Cricket Guru project tools, including sanitized diagnostics, bounded change proposals, read-only review of the single allowlisted public repository, and repository findings. Internal tool-level checks remain defense in depth. It does not grant arbitrary shell, SQL, unrelated accounts, raw secrets, or autonomous destructive production actions.
6. Owner confirmation: writes, releases, data restore/delete, role changes, billing, and security changes require a separate Owner confirmation. Destructive/high-impact operations remain unavailable to autonomous execution.
7. Audit trail: record session grant, expiry, revocation, attempted action, result, and actor; never record bearer tokens, passwords, API keys, or raw stream credentials.
8. Emergency lock: AI Developer requests are denied while the existing emergency lock is active.
9. Fail closed: database, clock, or authorization errors deny access.
10. No self-renewal: AI cannot activate, extend, or restore its own access.

## Implemented backend and access lifecycle

- Added `server/app/ai_developer_access.py` and registered its router in `server/app/main.py`.
- Owner-only status, Full Project Access grant, and revoke endpoints are implemented.
- Omitting `scopes` from the grant request enables all currently implemented and configured project tools in one grant. Session duration is 1–60 minutes.
- A high-entropy credential is returned once; only its SHA-256 digest is stored.
- Every privileged request checks the live session, expiry, requested tool capability, and Emergency Lock. Revocation and Emergency Lock therefore invalidate already-issued credentials on the next request.
- A new Owner grant replaces any previous active session.
- Access events are audited without recording credentials; audit retention is bounded.
- Automated tests cover default-off, Owner authentication, one-time token handling, scope enforcement, replacement, expiry, revocation, strict Bearer authentication, and Emergency Lock.

## API contract

- `GET /v1/ai/developer-access/status` — Owner-only; returns active state, scopes, expiry, and audit-safe metadata.
- `POST /v1/ai/developer-access/grant` — Owner-only; send only `duration_minutes` to grant Full Project Access to all currently implemented tools in one action. The API creates a random high-entropy session credential, stores only its SHA-256 hash, returns the credential once, and enforces a maximum 60-minute TTL. Explicit `scopes` remains accepted for backwards compatibility only; new clients should omit it.
- `POST /v1/ai/developer-access/revoke` — Owner-only; revokes the active session immediately.
- AI Developer requests authenticate with a dedicated bearer credential and are checked against the live database session and requested scope on every request.

The grant credential must be delivered only to an explicitly configured AI runtime. It must not be embedded in either APK, returned by ordinary status endpoints, or stored in source control. AI tool endpoints require the exact HTTP `Authorization: Bearer <credential>` scheme; a raw token or another authentication scheme is rejected.

## Delivery phases

1. Access lifecycle and backend tests: grant, status, expiry, revocation, emergency lock, scope enforcement, and token non-disclosure.
2. Owner UI: status, audit, proposal/finding review, and emergency revoke are implemented; the grant action remains withheld until a deployed backend and secure runtime handoff exist.
3. Restricted developer tools: diagnostics, bounded change proposals, read-only public repository inspection, and repository findings are implemented. They do not edit code or execute deployments.
4. Runtime integration: OAuth 2.1 + PKCE and secure client authorization/credential handoff remain unimplemented.
5. Production verification: deployment, external reachability, expiry/revocation tests across the deployed service, and security review remain pending.

## Important limitation

This feature does not make the ChatGPT conversation itself a permanently logged-in account. The application needs a separately configured AI runtime/connector to present the temporary credential. Until that integration exists, this repository can implement the secure permission system and Owner controls, but cannot claim that ChatGPT can independently log into the live app.


## MCP Runtime implementation

The first remote runtime endpoint is implemented in the existing access router:

- MCP Streamable HTTP: `POST /v1/ai/developer-access/mcp`
- Owner proposal queue: `GET /v1/ai/developer-access/proposals`
- Protocol handshake: MCP `2025-03-26`
- Authentication: the dedicated AI Developer credential in the HTTP `Authorization: Bearer` header. The Owner/Admin token is never accepted as an AI runtime credential.
- Every initialize, tool-list, and tool-call request checks the current session against the database. Revocation and expiry therefore block the next request.

### Available MCP tools

- `get_app_diagnostics` (`diagnostics_read`): sanitized worker and database health only; no secrets, stream URLs, or private viewer data.
- `submit_change_proposal` (`change_proposals`): saves a bounded proposal to the Owner review queue. It does not modify app data, edit source code, run commands, or deploy anything.

The runtime does not expose arbitrary shell, SQL, local filesystem, account-management, or deployment tools. Its optional GitHub capability is limited to the single Owner-configured public repository and the read-only file tools documented below.

### Connecting an OpenAI model after deployment

For an application using the OpenAI Responses API, configure the remote MCP tool with the deployed URL `https://YOUR-HOST/v1/ai/developer-access/mcp` and pass the Owner-issued temporary credential in the MCP tool's `authorization` field on every Responses API request. Never put it in the model prompt, source control, or an APK.

### Connecting ChatGPT web

ChatGPT's custom MCP app connection has separate product and authentication requirements. Current ChatGPT documentation lists custom MCP connections for Business and Enterprise/Edu workspaces; Pro access is limited to read/fetch. Authenticated custom apps use OAuth-based setup. This runtime currently accepts a dedicated Bearer credential and does not yet implement the OAuth 2.1 authorization-server flow required for a normal authenticated ChatGPT web app connection. Do not select "no authentication" for this protected endpoint or expose it without authentication.

A ChatGPT web OAuth adapter and the Owner-facing connection workflow are a separate remaining implementation phase. The current account's Free plan also does not provide the documented custom MCP connection capability.

The URL above is a template, not a live endpoint. A deployed public HTTPS host, supported ChatGPT plan/workspace, OAuth adapter (for ChatGPT web), and Owner-issued temporary credential are required before a direct ChatGPT web connection can be completed. Do not configure a guessed URL or store the credential in this repository.


## Zero-Cost Mode (current Owner decision)

Cricket Guru must operate in Zero-Cost Mode unless the Owner explicitly changes this decision.

- ChatGPT Free is used manually for planning, code review, and development guidance; no paid OpenAI API is required for this workflow.
- The server-side OpenAI gateway is now **OFF by default**, even if an `OPENAI_API_KEY` happens to be present.
- Paid provider calls are allowed only when the Owner explicitly sets `CRICKET_GURU_AI_PAID_API_ENABLED=true` in the server environment **and** supplies a valid `OPENAI_API_KEY`. The default is false.
- The Owner-only `GET /v1/ai/status` reports `billing_mode=zero_cost_manual` and `api_calls_enabled=false` while paid API use is off.
- No automatic recharge, paid API provisioning, paid hosting, or paid external AI service is part of this mode.
- The AI Developer grant/revoke and proposal queue are application code, not a paid AI service. The temporary AI session remains OFF until the Owner grants it.
- The MCP endpoint is not a ChatGPT Free connection. It remains a future integration endpoint; do not configure a guessed public URL or assume it is deployed.
- This mode does not promise free always-on model inference. Until a verified free runtime is available, use ChatGPT Free manually and apply code changes through the authorized GitHub workflow.

To preserve the no-cost decision, do not set `CRICKET_GURU_AI_PAID_API_ENABLED=true` without the Owner's separate, explicit approval.


## Admin Panel: Zero-Cost AI Control

The Admin App's main Admin Panel now links to the Owner-only Zero-Cost AI Control screen. It reads the AI gateway status, temporary AI Developer session status, recent access audit events, and the last 50 change proposals. The screen can revoke an active AI Developer session after an explicit confirmation. Proposal entries are read-only in this screen: they are not executed or approved here, and no app changes are made by merely viewing them.

The screen requires a deployed backend, a configured `CRICKET_GURU_API_BASE_URL`, and the authenticated Admin/Owner token already held by the Admin app. If these are missing, it reports that server status is unavailable; it does not fabricate an OFF/healthy status. No paid API, hosting, or external service is enabled by this UI.


## Owner review workflow for runtime change proposals

The Admin App's Zero-Cost AI Control screen can now review runtime change proposals. The Owner may approve a proposal for implementation planning or reject it. Review is Owner-token-only, pending proposals can be reviewed only once, and every decision is recorded in the AI access audit trail. Approval changes the proposal status to `owner_approved_for_implementation`; it does not execute code, deploy a release, modify app data, or grant the AI additional permissions. Actual implementation and any production-impacting action remain separate Owner-controlled steps.


## Unified Full Project Access

The Admin UI no longer presents separate permission checkboxes. The intended Owner experience is one Full Project Access grant for the connected Cricket Guru project, with a bounded expiry and one Emergency Revoke control. A grant request that omits `scopes` enables every capability currently implemented and configured by this backend (diagnostics, change proposals, and—when the configured public repository is available—read-only repository review and finding submission). `GET /status` reports `access_mode` and `full_access`. The older `/permissions` endpoint remains for backwards-compatible maintenance/testing, but it is not exposed as a per-scope user workflow. Internal per-tool authorization checks remain in place as defense in depth. Full Access does not mean access to unrelated accounts, raw credentials, arbitrary shell/SQL, or autonomous destructive production actions. High-impact changes still require a separate Owner confirmation.

The current Admin screen intentionally does not issue a grant yet: no deployed backend URL or connected AI runtime exists, so issuing a one-time credential now would strand it. Once the runtime and backend are actually deployed and connected, the Owner activation flow must be completed end-to-end before the grant button is exposed. This is a known release blocker, not a hidden or completed feature.

## Read-only Public GitHub Repository Review

A bounded read-only GitHub integration is implemented for one explicitly configured public repository.

- The default allowlist is `docsari782-sys/cricfy_tv`, the confirmed public Cricket Guru repository. To change it, set `CRICKET_GURU_AI_GITHUB_PUBLIC_REPOSITORY=owner/repository`; set it to an empty value to disable Repository Review. This is a repository identifier, not a credential.
- No GitHub token, PAT, GitHub App installation, paid API, or write permission is used. The integration uses GitHub's unauthenticated public REST endpoints.
- The backend verifies that the configured repository matches the API response, is public, and is not archived or disabled before reading.
- Only the single configured repository is reachable. The runtime does not accept an owner/repository value from the AI tool arguments.
- `list_repository_files` returns at most 100 directory entries with metadata only.
- `read_repository_file` reads only regular UTF-8 text files up to 64 KiB.
- Path traversal, absolute paths, binary files, oversized files, symlinks, and non-file objects are rejected.
- The tools are read-only: no GitHub write API, commits, branches, pull requests, workflow execution, shell, or deployment actions are exposed.
- `repository_review` is included in Full Project Access when the configured public repository is available; the default allowlist is the Cricket Guru public repository. If repository review is explicitly disabled or unavailable, that capability is omitted from the grantable set.
- GitHub public API rate limits still apply. A 403/rate-limit response fails closed; it is not bypassed with an unconfigured token.

### Owner setup and activation

The Owner must first deploy the backend. The default Cricket Guru public repository is already allowlisted; the Owner may override or disable it through the server environment. Once the backend is deployed, the single Full Project Access grant includes `repository_review` when this repository is configured. The Owner does not need to add this scope separately. Revoking the session or activating Emergency Lock blocks subsequent tool calls immediately.

The initial integration intentionally supports public repositories only. Private repository access would require a separate Owner-configured GitHub App or fine-grained token with read-only Contents/Metadata permissions, secure secret storage, installation/repository allowlisting, token rotation, and additional security review. It is not enabled in this Zero-Cost phase.

## Repository Review Findings and Owner Review

When the temporary session has the `repository_review` scope, the MCP runtime exposes `submit_repository_finding`. The AI may submit an advisory report tied to a normalized file path in the single configured public repository.

Each finding is bounded and validated:
- Severity: `info`, `low`, `medium`, `high`, or `critical`.
- Category: security, bug, reliability, performance, maintainability, or other.
- Title, description, and recommendation have strict length limits.
- Optional line range and Git blob SHA are recorded for context.
- At most 100 pending findings can be queued.
- The report is stored as untrusted AI-generated content; it is not proof that a vulnerability exists.

Owner-only endpoints:
- `GET /v1/ai/developer-access/findings` lists up to 100 findings.
- `POST /v1/ai/developer-access/findings/{finding_id}/review` records one of `acknowledged`, `resolved`, or `dismissed` with an Owner reason.

The Admin Panel displays severity, file path, line range, category, description, recommendation, and review status. Owner actions require confirmation. Findings and review actions are audited. No finding action edits repository content, opens a pull request, executes code, or deploys software. Treat AI findings as leads that require human verification.


## Additional access-control hardening

- Every privileged MCP tool call now requires the exact `Bearer ` authorization scheme; a raw credential without the scheme and a `Basic` credential are rejected.
- Emergency Lock is checked against live server state for every privileged tool call, including credentials issued before the lock was activated.
- Automated tests cover both behaviors.
- These controls do not imply that an OAuth connection, public deployment, or ChatGPT connector is active.


## Free Gemini chat provider (development implementation)

A separate free-tier chat path is available for the Owner's read-only AI assistant. It is opt-in and does not turn on paid OpenAI usage.

Server environment:
- `CRICKET_GURU_AI_PROVIDER=gemini`
- `GEMINI_API_KEY` — create in Google AI Studio and store only as a Render secret/environment variable; never commit it or put it in either APK.
- `CRICKET_GURU_GEMINI_MODEL=gemini-3.8-flash` (optional; defaults to this model).

Safety and behavior:
- The free provider is used only when the provider is explicitly set to `gemini` and the Gemini key is present.
- There is no automatic fallback to OpenAI. `CRICKET_GURU_AI_PAID_API_ENABLED` remains false by default.
- The current free provider supports conversational guidance, exact-match stream reliability analysis using sanitized evidence supplied by the existing backend, and bounded allowlisted action proposals for Owner review. It cannot directly inspect arbitrary database records, add/edit matches, operate Telegram, change settings, approve sources, modify code, or deploy. An action proposal is not an executed action; the Owner must review and separately confirm supported operations.
- The AI status response reports `billing_mode=free_gemini`, provider/model, and that free AI cannot execute actions. Owner review and deterministic Admin approval workflows remain required for every proposed action.
- The gateway applies request rate limits and removes common credential-shaped key/value strings from the submitted message. This is only a safety filter, not a guarantee that all sensitive information is detected. Do not send passwords, API keys, tokens, personal information, private match data, or confidential operational details.
- Google documents that free-tier Gemini prompts/responses may be used to improve its products. Use this free tier only for non-confidential questions; review Google's current terms and quota limits before enabling it.
- Free-tier availability, models, and rate limits may change. A quota error is reported to the Owner; the service does not silently switch to a paid model.

Future paid migration:
- The existing OpenAI provider remains a separate, explicit opt-in path. A paid transition requires the Owner to deliberately configure `OPENAI_API_KEY` and set `CRICKET_GURU_AI_PAID_API_ENABLED=true`. No code path changes that setting automatically.
- The free Gemini chat path and paid OpenAI path are kept separate so the Owner can choose deliberately. This development implementation does not enable either provider in Production by itself.


## Owner-approved AI match creation

The natural-language AI Assistant can prepare an allowlisted `match_create` proposal on the free Gemini provider:
- The Owner describes the teams/title, sport, and exact kickoff date/time with timezone.
- The AI must not invent teams, match details, dates, or kickoff times. If required information is missing or ambiguous, it must return an unsupported response asking the Owner to provide the missing detail.
- The server generates a unique match ID. AI-created matches are restricted to `upcoming`, have an empty stream URL, and require an explicit timezone-aware ISO-8601 kickoff timestamp.
- The proposal is stored as pending for 5 minutes. No match row is inserted when the proposal is created.
- The Owner must review the displayed match ID/details and explicitly submit the one-time confirmation. Only then does the server insert the match. Duplicate IDs and stale/invalid proposals are rejected.
- The action is available through the Admin AI Assistant's natural-language **Prepare Action** button. The ordinary **Ask AI** button remains advisory only.
- This feature is not deployed or active in Production until the draft PR is reviewed, merged, and deliberately deployed. The current Final Release remains unchanged.

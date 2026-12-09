> Preserved reference from the AI complete-platform candidate branch. Treat as design/history, not proof of current runtime capability. Current status is tracked in `docs/AI_BRANCH_AUDIT_2026-12-09.md`.

# Cricket Guru AI — Complete Platform Implementation Plan

## Scope
Deliver the five approved capabilities as one integrated owner-facing AI system:
1. ChatGPT-like chat experience (persistent conversations, streaming, markdown, retry/edit/regenerate/copy).
2. Tool-calling runtime with a strict allow-list, validated schemas, scoped owner authorization, idempotency, audit logs, and execution receipts.
3. Live sports research and live data intelligence across supported sports/providers, with source attribution, freshness, cross-checking, and explicit uncertainty.
4. AI Developer and Operations Center for diagnostics, safe code/change proposals, test execution, monitoring, backups, rollback proposals, and operational actions.
5. Voice input/output with Bengali-first multilingual support and explicit permission boundaries.

## Protected production boundary
- Do not change the existing Cricket Guru Final Release Viewer, Admin, API, release branch, signing, production configuration, or deployed production services as part of this work.
- All implementation occurs on `feature/cricket-guru-ai-complete-platform` and isolated test infrastructure.
- No production deployment, production database write, destructive operation, secret retrieval, paid-provider activation, or public release without a separate explicit owner approval.
- Never expose provider keys, stream credentials, or private operational data to model prompts or client logs.
- Stream sources discovered from the web remain untrusted and pending owner review; do not bypass DRM, authentication, geo-restrictions, or paywalls.

## Workstreams

### A. Chat experience
- Keep the simple chat as the default screen and move operational panels into Tools.
- Add server-backed conversation IDs and durable message history with owner-scoped access.
- Add streaming responses (SSE or equivalent) with cancellation, reconnect, and bounded timeouts.
- Render safe Markdown, tables, code, citations, and structured action cards.
- Add copy, retry, edit-and-resend, regenerate, new chat, rename, and delete controls.
- Preserve draft text on transient failures; prevent duplicate submissions and duplicate tool execution.

### B. Agent tool-calling runtime
- Define a central tool registry with JSON schemas, descriptions, risk class, required scopes, and execution handlers.
- Implement provider-neutral tool-call normalization for Gemini, Groq, and optional OpenAI.
- Validate every tool name and argument server-side; reject unknown tools and malformed/oversized arguments.
- Enforce owner authentication, per-tool scopes, emergency lock, rate limits, idempotency keys, and audit records.
- Return execution results to the model in a bounded second turn; cap tool iterations and total wall time.
- Classify tools: read-only; reversible owner action; high-impact action requiring explicit confirmation.
- Connect approved tools for match creation/status, source review, channel management, monitoring, diagnostics, and change proposals.
- Do not permit arbitrary shell, arbitrary SQL, arbitrary network fetch, or self-granted permissions.

### C. Sports research and live intelligence
- Normalize sport, tournament, team, player, fixture, and match identifiers.
- Build provider adapters with per-provider quotas, timeout/retry policy, caching, freshness metadata, and circuit breakers.
- Research schedules/news with grounded web search; prioritize official governing bodies, leagues, teams, and rights holders.
- Cross-check critical live facts where possible; label one-source results and conflicting data.
- Add live match list, exact-match detail, score/scorecard, event timeline, and scheduled refresh.
- Never invent scores, fixtures, player status, stream URLs, or source permissions.

### D. AI Developer and Operations Center
- Read-only diagnostics for API, database health, worker heartbeat, provider status, channel status, stream recovery, and recent errors.
- Generate code/config change proposals with exact files, rationale, risk, tests, and rollback instructions.
- Run isolated lint, unit, integration, security, and APK build workflows.
- Require owner approval before applying high-impact changes or deploying.
- Add audit timeline, operation receipts, backups, rollback plans, and alert thresholds.
- No autonomous changes to production or release artifacts.

### E. Voice AI
- Add push-to-talk voice input and optional speech output.
- Bengali and English language detection; allow user override.
- Show transcription before executing commands.
- Voice-triggered operational actions use the same tool permissions and confirmation policy as typed commands.
- Handle microphone permission denial, offline state, timeout, and cancellation gracefully.

## Delivery gates
1. Architecture and threat-model review.
2. Unit tests for every tool schema, permission boundary, idempotency path, provider adapter, and chat history access rule.
3. Integration tests with mocked providers and a disposable test database.
4. Security tests: cross-owner access, prompt injection, SSRF, secret leakage, replay, duplicate actions, rate limits, and emergency lock.
5. Flutter analyze/test and isolated Admin APK build/package verification.
6. Manual owner acceptance on the test APK.
7. Only after explicit separate approval may a production rollout plan be prepared.

## Definition of done
- Chat is persistent and streaming, with reliable recovery.
- Model tool calls execute only registered tools under server-enforced scopes and audit.
- Live research answers include source and retrieval/freshness context.
- Operations actions return verified receipts and cannot bypass approval gates.
- Voice commands are transcribed, reviewable, and governed by the same permission model.
- CI is green and the isolated test APK is verified.
- Production Final Release remains unchanged.

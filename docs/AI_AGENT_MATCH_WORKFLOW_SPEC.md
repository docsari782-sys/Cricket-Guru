# Cricket Guru AI Agent — Match Workflow Technical Specification

Status: Development-only specification. No runtime code or production configuration changed by this document.
Branch: setup/cricket-guru-independent-app

## Existing canonical implementation

The Development Branch already has an authenticated match upsert API:
- Method/path: PUT /v1/matches
- Handler: server/app/main.py :: upsert_match
- Request model: MatchInput
- Authentication: require_admin
- Existing Flutter caller: StreamSourceService.upsertMatch in lib/services/stream_source_service.dart
- Existing Admin UI: _showAddMatchDialog in lib/screens/admin_panel.dart

The endpoint persists through the existing matches table, clears the Viewer match catalogue cache, and emits status/schedule notifications when applicable. The AI Agent must reuse this path; it must not write to SQLite directly or create a parallel match persistence route.

## AI tool contract to implement

Expose a narrow, typed backend tool to the authenticated Owner Agent runtime. The model must not receive a generic HTTP, SQL, shell, filesystem, or database tool.

### 1. inspect_match_catalogue (read-only)
Input:
- status: optional enum upcoming | live | finished
- limit: bounded integer, default 100, max 200
- offset: bounded integer, default 0, max 5000

Behavior:
- Reuse viewer_matches internally for safe public metadata.
- Return only id, title, sport, status, scheduled_at, finished_at, updated_at.
- Never return stream_url, credentials, private provider data, or unrelated user data.

### 2. inspect_match (read-only)
Input:
- match_id: required exact string, 1–128 chars.

Behavior:
- Reuse viewer_match_detail for exact-match safe metadata.
- Return 404 as a normal "not found" result; do not fabricate a record.

### 3. prepare_match_draft (no write)
Input:
- title: required, 1–240 chars.
- sport: required/selected from supported values; default Cricket only when the Owner confirms it.
- status: upcoming | live | finished.
- scheduled_at: required for upcoming; timezone-aware ISO-8601.
- optional venue/series/team details only if the canonical product schema supports them.

Behavior:
- Ask the Owner one concise question at a time for missing required fields.
- Do not invent teams, tournament names, venue, date or kickoff time.
- Parse and validate timestamp including explicit timezone; do not silently reinterpret a local time as UTC.
- Present a complete human-readable preview.
- No database writes occur during preparation.

### 4. create_match (privileged write; Owner confirmation required)
Input:
- A validated draft and a single-use confirmation bound to the exact draft hash.
- Server-generated unique match ID; the model must not choose or guess IDs.
- stream_url must always be empty. Stream sources are managed separately through the existing approval workflow.

Server behavior:
1. Verify authenticated Owner/Admin session and emergency lock state.
2. Revalidate all fields server-side using the canonical MatchInput validation.
3. Generate a unique match ID server-side.
4. Show/record the exact title, sport, status and schedule that the Owner confirmed.
5. Before writing, ensure the generated ID does not already exist.
6. Call the existing upsert_match service/logic or a small extracted shared service used by both the existing route and AI tool. Do not duplicate SQL/business logic.
7. Use an idempotency key so a retry cannot create duplicate matches.
8. Return a request ID and generated match ID, not secrets.

Important: PUT /v1/matches is an upsert. The AI tool must not accept an Owner-supplied existing ID for a create operation. Updating an existing match must be a separate tool and confirmation path.

### 5. verify_match_creation (read-only)
- Read back the exact generated match ID using the canonical match detail function.
- Confirm title, sport, status and schedule match the approved draft.
- Confirm it appears in the Viewer catalogue.
- Report success only if the read-back matches. On timeout or mismatch, report "not verified"; never claim success.

## Confirmation UX

Before creation, show:
- "আমি এই ম্যাচটি যোগ করব"
- Match title
- Sport
- Status
- Date/time with timezone
- Any optional fields
- A clear "Confirm Add Match" and "Cancel" action

Confirmation must be a direct Owner interaction. Chat text such as "হ্যাঁ" is accepted only when it unambiguously refers to the currently displayed, unexpired draft. Bind confirmation to the exact draft hash and expire it quickly (e.g. 2 minutes). Any changed field invalidates the previous confirmation.

## Failure behavior

- Missing information: ask one question, then wait.
- Invalid timestamp: explain the required ISO-8601 format with timezone; do not guess.
- Existing match detected: offer inspect/update workflow; do not overwrite.
- Authentication expired: ask the Owner to sign in again through the normal Admin login; never ask them to paste a token into chat.
- API unavailable or timeout: report that the result is unverified and inspect state before any retry.
- Unsupported field/action: explain the limitation and create a development proposal; do not claim it was completed.

## Required tests

- Unauthenticated and non-Owner calls denied.
- Emergency lock and revoked/expired sessions deny writes.
- Missing fields and invalid/naive timestamps rejected.
- Server-generated IDs are unique.
- Existing records are never overwritten by create_match.
- Confirmation is bound to the exact draft and expires.
- Duplicate requests with same idempotency key create only one record.
- Different draft hash cannot reuse confirmation.
- Stream URL is always empty on AI-created match.
- Viewer catalogue cache is invalidated.
- Read-after-write verifies exact fields and Viewer visibility.
- Timeout/retry cannot produce duplicate records.
- Model prompt injection in user text or tool output cannot bypass server validation.

## Rollout order

1. Implement read-only catalogue/detail tools and tests.
2. Implement draft state and confirmation UX.
3. Extract/reuse canonical match service without changing existing Admin behavior.
4. Implement create tool, idempotency and read-back verification.
5. Test with isolated temporary database and staging backend.
6. Only after Owner acceptance, discuss any production deployment separately.

No change to the verified Final Release Viewer/Admin/Backend is authorized by this specification.

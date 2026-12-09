> Preserved reference from the AI complete-platform candidate branch. Treat as design/history, not proof of current runtime capability. Current status is tracked in `docs/AI_BRANCH_AUDIT_2026-12-09.md`.

# Owner-confirmed AI Action Runtime

The Admin AI chat and the scoped MCP runtime can now prepare three operational actions:
- Create a match.
- Change one exact match from upcoming to live, or live to finished.
- Enable or disable one exact channel.

## Safety and approval lifecycle

1. The model may call a `propose_*` tool only. Scoped MCP write tools also only enqueue the same approval request; neither runtime can directly execute a write.
2. The server validates all fields and target state, then stores a 15-minute pending request.
3. The Admin app shows the exact action summary in its AI Action Approval Queue.
4. The Owner reviews the action and confirms in the Admin app. The API requires the Owner bearer session and the request-specific confirmation phrase.
5. The server atomically claims the pending request, rechecks target state, executes the allow-listed operation, verifies the saved result, and stores an audit receipt.
6. Rejected, expired, replayed, stale, or invalid requests do not execute.

## Explicitly not included

- No autonomous match/channel writes.
- No stream URL, source URL, credential or secret changes.
- No delete operations.
- No arbitrary shell, SQL, filesystem, or unrestricted network access.
- No production deploy or app release action.
- No change to the protected Cricket Guru Final Release branch or production service.

## API

- `GET /v1/ai/platform/actions` — Owner-only pending/history list.
- `POST /v1/ai/platform/actions/{action_id}/review` — Owner-only approve/reject; requires decision and exact confirmation phrase.

The list and review endpoints are registered by the isolated development backend. A passing CI run and an isolated Admin APK build are required before considering this feature testable in-app.

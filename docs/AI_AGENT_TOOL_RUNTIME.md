> Preserved reference from the AI complete-platform candidate branch. Treat as design/history, not proof of current runtime capability. Current status is tracked in `docs/AI_BRANCH_AUDIT_2026-12-09.md`.

# AI Agent Tool Runtime

## Implemented in this development branch

The Admin AI conversation route now supports a bounded provider-neutral function-call round trip for read-only operational tools.

Available tools:
- `inspect_match_monitoring`: bounded current match and worker health snapshot.
- `inspect_match_catalogue`: bounded match list with exact IDs and lifecycle metadata.

Provider adapters:
- Gemini and Groq use OpenAI-compatible Chat Completions tool definitions and tool-result messages.
- OpenAI Responses API receives Responses-format function definitions and function-call output items.

Execution constraints:
- One tool call maximum per user turn.
- Only the explicit allow-list above is executable.
- Tool arguments are JSON objects with bounded, validated fields.
- Tool output excludes stream URLs, headers, credentials, and other secrets.
- The model receives the verified tool output and produces the final Bengali-first response.
- The Admin UI displays a read-only execution receipt.
- No arbitrary shell, SQL, filesystem, repository-write, or unrestricted network tool is exposed.
- Match creation/status changes, channel changes, stream-source approvals, code changes, and production deployment are not executed by this loop. Existing owner-confirmation flows remain separate.

## Verification

Unit tests cover provider payload conversion, tool argument bounds, stream URL redaction, unknown tool rejection, and a mocked end-to-end tool-call round trip. GitHub Actions results must pass before this branch is treated as verified.

## Next integration steps

1. Add explicit owner-confirmation tool-call cards for match and channel writes.
2. Add idempotency keys and action receipts for every write operation.
3. Add source review and proposal tools with no auto-activation.
4. Add streaming responses and voice input/output.

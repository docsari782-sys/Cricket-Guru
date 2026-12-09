> Preserved reference from the AI complete-platform candidate branch. Treat as design/history, not proof of current runtime capability. Current status is tracked in `docs/AI_BRANCH_AUDIT_2026-12-09.md`.

# Cricket Guru AI Provider Connections

This document describes the optional server-side AI provider configuration for the isolated
`feature/cricket-guru-ai-operator` development branch. It does not change the production
Final Release configuration.

## Provider selection

The gateway supports:

| Provider | Environment opt-in | Secret | API style |
| --- | --- | --- | --- |
| Gemini | `CRICKET_GURU_AI_FREE_API_ENABLED=true` | `GEMINI_API_KEY` | Gemini OpenAI-compatible endpoint (through the configured relay) |
| Groq | `CRICKET_GURU_AI_GROQ_API_ENABLED=true` | `GROQ_API_KEY` | OpenAI-compatible Chat Completions (account plan and model quotas apply) |
| OpenAI | `CRICKET_GURU_AI_PAID_API_ENABLED=true` | `OPENAI_API_KEY` | OpenAI Responses API |

Secrets must be stored only as server-side environment secrets. Never put them in Flutter,
Git, logs, API responses, or source-control files.

## Provider order

`CRICKET_GURU_AI_PROVIDER_ORDER=gemini,groq,openai`

The first configured and explicitly enabled provider is selected. Providers without both
an opt-in flag and a non-empty key are ignored. The default order is Gemini, Groq, then
OpenAI. OpenAI remains disabled unless the paid opt-in flag is explicitly enabled.
Groq availability and pricing depend on the account plan, selected model and current
rate limits; do not assume every Groq model or account is free.

Model overrides:

- `CRICKET_GURU_GEMINI_MODEL` (default: `gemini-3.1-flash-lite`)
- `CRICKET_GURU_GROQ_MODEL` (default: `openai/gpt-oss-120b`; check the live model catalogue before changing it)
- `CRICKET_GURU_OPENAI_MODEL` (default configured in the gateway)

Groq endpoint base can be overridden with `CRICKET_GURU_GROQ_BASE_URL`.
Gemini relay base remains `CRICKET_GURU_GEMINI_PROXY_URL`.

## Failover policy

- `CRICKET_GURU_AI_PROVIDER_FAILOVER_ENABLED=true` permits fallback between explicitly
  enabled non-paid providers when the active provider returns a retryable HTTP status.
- Paid OpenAI fallback additionally requires both
  `CRICKET_GURU_AI_PAID_API_ENABLED=true` and
  `CRICKET_GURU_AI_PAID_API_FALLBACK_ENABLED=true`.
- No paid provider is enabled implicitly. No provider key is generated or copied by this code.
- Provider fallback does not mean data-source fallback. Google Search grounding remains a
  Gemini-specific capability and is used whenever Gemini is configured for a web-research task.

## Owner diagnostics

Authenticated Owner endpoints:

- `GET /v1/ai/providers` — reports configured providers, models, API styles, and capability
  metadata without returning secrets.
- `POST /v1/ai/providers/health-check` — makes one small request to the currently selected
  provider and reports connectivity, status, and latency. This is an explicit on-demand
  check, not a background polling job.
- `GET /v1/ai/status` — legacy summary plus provider availability.

## Rollout checklist

1. Add a provider key to the server secret store, never to the app.
2. Enable only the intended provider flag.
3. Set provider order and model explicitly if the defaults are not desired.
4. Call the Owner diagnostics endpoint and inspect the returned provider/model/status.
5. Run server tests and an isolated Admin test build.
6. Do not deploy this development branch to the protected Final Release services without
   a separate deployment approval.

## Current boundaries

Provider connectivity is separate from agent tool execution. A provider's API may support
function calling, but the application must still register allow-listed tools, validate
arguments, enforce Owner scopes, execute tools server-side, and return tool results to the
model. This rollout adds provider routing and health diagnostics; it does not claim that
every backend operation is already exposed as a model-callable tool.

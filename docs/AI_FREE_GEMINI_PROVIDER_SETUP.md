# Cricket Guru AI — Free Gemini Provider Setup

## Purpose

The AI gateway now has an optional Google Gemini Developer API adapter for the free tier. It is an alternative to the existing OpenAI Responses API adapter; it does not change the default billing mode or turn AI on automatically.

## Default-off safety

The Gemini provider is unavailable unless both conditions are met:

- `CRICKET_GURU_AI_FREE_API_ENABLED=true`
- `GEMINI_API_KEY` is present in the server environment

The default model is `gemini-3.1-flash-lite`, configurable through `CRICKET_GURU_GEMINI_MODEL`.

Keep `CRICKET_GURU_AI_PAID_API_ENABLED=false`. The Gemini adapter does not fall back to OpenAI or any paid provider when Gemini is unavailable or rate-limited.

## Setup when the Owner is ready

1. Create a Gemini API key in Google AI Studio using a Google project that has no billing account attached if the intent is to remain on Google's free tier.
2. Do not send the key in chat, screenshots, source code, GitHub, APK assets, or Flutter build variables.
3. Add the key only as a secret environment variable on the backend: `GEMINI_API_KEY`.
4. Keep `CRICKET_GURU_AI_FREE_API_ENABLED=false` until the Owner deliberately authorizes enabling it.
5. When explicitly approved, set `CRICKET_GURU_AI_FREE_API_ENABLED=true` and optionally `CRICKET_GURU_GEMINI_MODEL=gemini-3.1-flash-lite`.
6. Check `GET /v1/ai/status` using Owner authentication. It reports the selected provider and a privacy notice, but never returns the key.

No environment changes or deployment are performed by this implementation commit.

## Privacy and limits

Google's Gemini API pricing documentation currently lists a free tier for Gemini 3.1 Flash-Lite, but free-tier requests may be used by Google to improve its products. Free-tier quotas and model availability can change and requests can be rate-limited. Do not send passwords, API keys, stream credentials, personal data, or other secrets to this provider. The AI gateway records operational request outcomes only and does not persist prompt/response text in its own audit table.

The free tier is not an unlimited or guaranteed production SLA. If the quota is exhausted, the request fails safely; no paid fallback is attempted.

## API compatibility

Gemini's OpenAI-compatible endpoint supports Chat Completions, not the OpenAI Responses API used by the existing provider. The adapter translates the gateway's simple system/user request into Chat Completions and normalizes the returned assistant text. It does not expose model-side tools or direct privileged actions. Existing server-side allowlists and separate Owner approval remain mandatory.

## Release protection

All code and tests for this adapter belong on `setup/cricket-guru-independent-app`. Do not merge to `release/cricket-guru-v1.0.0-build1`, change Render environment variables, or deploy without separate explicit Owner approval.

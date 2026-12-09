# Cricket Guru sports automation configuration

## Current repository integration findings

The backend already has:
- SQLite-backed match, stream-source, provider-feed, and discovery registries.
- Owner-authenticated discovery feed configuration and bounded feed scans.
- Candidate stream intake that deliberately does **not** make unreviewed sources viewer-eligible.
- Existing match lifecycle/worker infrastructure and health reporting.

It does **not** currently provide a verified end-to-end public fixture ingestion pipeline for both cricket and football, nor a safe basis for automatically promoting arbitrary playlist URLs into viewer playback. Do not treat Gemini-generated fixture data as authoritative.

## Required external configuration

Set secrets in Render (never commit values):

| Variable | Purpose |
|---|---|
| `GEMINI_API_KEY` | Server-side Gemini key for normalization/enrichment only; not a fixture source of truth |
| `CRICKET_GURU_CRON_TOKEN` | Dedicated secret for authenticating a future scheduler-trigger endpoint |
| `SPORTS_DATA_API_KEY` | API key from a licensed fixture/score provider, if required by the selected provider |
| `SPORTS_DATA_BASE_URL` | Provider API base URL; must be explicitly supported by an adapter |
| `CRICKET_GURU_DB_PATH` | Persistent database path; current default is local SQLite and is not durable on ephemeral hosting |
| `CRICKET_GURU_OFFSITE_BUCKET` | Optional encrypted backup bucket |
| `CRICKET_GURU_OFFSITE_REGION` | Optional backup region |
| `CRICKET_GURU_OFFSITE_ACCESS_KEY` | Optional backup credential |
| `CRICKET_GURU_OFFSITE_SECRET_KEY` | Optional backup credential |
| `CRICKET_GURU_OFFSITE_ENCRYPTION_KEY` | Optional Fernet encryption key |

Master M3U/M3U8 playlist URLs should be registered through the existing Owner-authenticated discovery feed API, not committed to Git or embedded in workflow YAML. Treat playlist URLs as confidential if they contain signed tokens; the current feed registration rejects credential-bearing query parameters.

## GitHub Actions secret

Add repository secret `CRICKET_GURU_BACKEND_URL` with value:

`https://cricket-guru-api-tdsc.onrender.com`

The workflow `.github/workflows/cron.yml` calls only the public `/health` endpoint every 10 minutes. It is a heartbeat, not a guaranteed uptime bypass and not an automation trigger. GitHub scheduled workflows can be delayed or dropped, and Render Free can cold-start or sleep.

## Safety and correctness requirements before enabling full automation

1. Select and configure a licensed, documented cricket + football fixtures provider. Verify its coverage, timezone semantics, event IDs, logo rights, rate limits, and score/final-status fields.
2. Store provider event IDs and use idempotent upserts; never create fixtures from model-generated guesses.
3. Parse M3U safely with byte, line, URL, and entry limits. Validate public URLs and defend against SSRF, DNS rebinding, redirects to private IPs, and oversized responses.
4. Probe HLS with bounded timeouts and verify playlist syntax plus at least one media segment. HTTP 200 alone is insufficient.
5. Keep discovered streams pending until match identity and rights/source policy are verified. Automatically publishing arbitrary IPTV playlist entries is not safe or authorized by this code.
6. Change UPCOMING to LIVE only from a trusted provider's live state. A five-minute pre-start marker may be a separate scheduled state, but must not claim the event is live before it begins.
7. Finish matches from trusted provider status first. Duration fallbacks must be sport/format-specific, configurable, and conservative; cricket formats cannot share one fixed duration.
8. Use durable storage (managed Postgres or a properly mounted persistent disk) and a durable queue/worker for reliable retries. SQLite on ephemeral filesystem is not durable.
9. Make scheduler endpoints authenticated, idempotent, rate-limited, observable, and safe against duplicate GitHub workflow runs.
10. Run staging end-to-end tests before production deployment. Do not alter the protected Viewer/Admin release branches.

## Current limitation

This change adds only a monitored health heartbeat and configuration documentation. It does not claim to deliver automatic fixture discovery, stream attachment, live/finished transitions, or guaranteed 24/7 execution. Those require a concrete sports-data provider and explicit product/source policy plus a new tested backend integration.

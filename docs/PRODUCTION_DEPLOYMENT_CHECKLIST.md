# Cricket Guru Production Deployment Checklist

This runbook is for the first production deployment of the shared API used by the
separate Viewer and Admin Android apps. It does not assume a hosting provider.
Choose an always-on host with persistent storage before following the deployment
commands.

## 1. Host requirements

- Docker Engine and the Docker Compose plugin.
- A persistent disk for the Compose volumes `cricket_guru_database`,
  `cricket_guru_backups`, and `cricket_guru_redis_data`.
- A public HTTPS hostname and a reverse proxy / ingress that terminates TLS.
- Outbound HTTPS access for configured providers, Firebase, Telegram, and
  optional S3-compatible backup storage.
- A restart policy at both Docker Compose and host/service-manager level.

The API container is deliberately bound to `127.0.0.1` on the host. Do not
publish port 8080 directly to the public internet. Expose it only through the
HTTPS reverse proxy.

## 2. Prepare private environment

Copy `.env.production.example` to `.env` on the host. Keep `.env` outside
Git and never paste its contents into chat, tickets, or screenshots.

Generate independent secrets on the host:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Use the first random value for `CRICKET_GURU_ADMIN_TOKEN`, the Fernet value for
`CRICKET_GURU_CONFIG_ENCRYPTION_KEY`, and the last URL-safe random value for
`REDIS_PASSWORD`. Optionally set a separate `CRICKET_GURU_OWNER_TOKEN`; if left
blank, the Admin token is the compatibility fallback. Store a copy of the
encryption key in a separate secure password manager. Losing it makes encrypted
provider credentials unrecoverable.

Do not reuse the Xtream provider password, Telegram bot token, Redis password,
Owner token, or Fernet encryption key for another purpose.

## 3. Optional integrations

Only set these when the real service and credentials are available:

- Telegram: enable `CRICKET_GURU_TELEGRAM_ENABLED=1` and supply the bot token,
  Owner chat ID, and exact Owner user ID.
- Encrypted off-site backups: supply bucket, access key, secret key, and a
  dedicated `CRICKET_GURU_OFFSITE_ENCRYPTION_KEY`; configure bucket versioning and
  lifecycle retention to at least `CRICKET_GURU_OFFSITE_RETENTION_DAYS`.
- Finished-match verifier: use a trusted HTTPS provider URL and its token.
- Discovery intake: set a strong server-only discovery token and valid feed
  definitions only after the permitted provider feeds are selected.
- Web search: optional; set `CRICKET_GURU_SERPER_API_KEY` for the primary Serper provider, `CRICKET_GURU_BRAVE_SEARCH_API_KEY` for the second-choice Brave provider, and `CRICKET_GURU_TAVILY_API_KEY` for the third-choice Tavily fallback. Search runs with whichever keys are configured, in that order. Tavily searches prioritize ESPNcricinfo, Cricbuzz, ESPN, Goal, Sky Sports and Prothom Alo.

The Compose file passes these optional settings to the API container. Blank
optional values keep the corresponding integrations disabled.

## 4. Validate and start

From the repository directory on the host:

```bash
docker compose --env-file .env -f docker-compose.production.yml config --quiet
docker compose --env-file .env -f docker-compose.production.yml up -d --build
docker compose --env-file .env -f docker-compose.production.yml ps
docker compose --env-file .env -f docker-compose.production.yml logs --tail=200 api
curl -fsS http://127.0.0.1:8080/health
```

Configure the HTTPS reverse proxy to forward to `http://127.0.0.1:8080`.
Verify the public HTTPS health endpoint after TLS is configured.

## 5. Production readiness and backup drill

Use the Owner/Admin credential from the private host environment to call:

First load the private environment into the current shell without printing it:

```bash
set -a
. ./.env
set +a
```

```bash
curl -fsS -H "Authorization: Bearer $CRICKET_GURU_ADMIN_TOKEN" \
  https://YOUR-API-HOST/v1/admin/production-readiness
```

Resolve critical checks before inviting viewers. Warnings about recent backups,
filesystem separation, Telegram, or off-site backup are expected until those
services have actually been configured and verified. Create a database backup,
verify its SQLite integrity, and perform a restore drill against a disposable
copy or staging instance before relying on backups for production recovery.

The readiness endpoint is an application preflight, not proof that every
external provider, stream, Firebase notification, or Telegram command works.
Run those end-to-end checks separately.

## 6. Build Android release APKs

Only after the API is deployed and reachable over HTTPS:

- Set `CRICKET_GURU_API_BASE_URL` in the matching Codemagic workflow to the HTTPS
  API origin (no endpoint path and no trailing slash).
- Configure Firebase Android files separately for the Viewer and Admin app
  only if push notifications are being enabled.
- Keep the new Cricket Guru Viewer and Admin signing identities separate from each other and from previous app.
- Build both workflows and install/test each APK on a real Android device.

The Viewer application ID remains `com.cricketguru.tv`; the Admin
application ID remains `com.cricketguru.tv.admin`. Cricket Guru uses new package IDs and new signing identities, so it installs as the active app as the only installed app.

## 7. Go-live acceptance

Do not mark Cricket Guru production-ready until all of the following are verified:

- Public API is reachable only through HTTPS and the host survives a restart.
- Worker heartbeat remains healthy after restart.
- Owner/Admin authentication works and unauthorized requests are rejected.
- Viewer and Admin APKs install and connect to the deployed API.
- Match, channel, announcement, and stream content can be changed remotely
  without rebuilding the APK.
- Real permitted provider streams play on Android, including failover/retry.
- Firebase push and Telegram commands are verified if enabled.
- Local and off-site backup integrity and restore procedures are tested.
- Monitoring and a rollback procedure are available.

No production host, public API URL, Telegram credentials, Firebase project,
or off-site backup account is assumed to exist until explicitly provisioned.

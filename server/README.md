# CRICFY TV Automation Service

A small server-side foundation for the CRICFY TV 24/7 automation bot.

## Run locally

Python 3.11+ is recommended.

```bash
cd server
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export CRICFY_ADMIN_TOKEN="replace-with-a-long-random-secret"
uvicorn app.main:app --host 0.0.0.0 --port 8080
```

On Windows, activate the virtual environment with `.venv\\Scripts\\activate`.

## Required production settings

- `CRICFY_ADMIN_TOKEN`: long random secret; never commit it or put it in the Flutter app.
- `CRICFY_DB_PATH`: persistent disk path for SQLite, e.g. `/var/lib/cricfy/bot.sqlite3`.
- `CRICFY_WORKER_INTERVAL_SECONDS`: worker interval (minimum 15 seconds).

Use a process manager/container restart policy (systemd, Docker restart policy, or the host's equivalent) so the service restarts after a crash or server reboot. Use HTTPS via a reverse proxy. Back up the persistent database.

## Initial API

- `GET /health`: public process health.
- `GET /v1/bot/status`: authenticated bot status and recent events.
- `POST /v1/bot/control`: authenticated start/stop/maintenance commands.
- `PUT /v1/matches`: authenticated match upsert.
- `POST /v1/matches/{id}/verification`: authenticated explicit finished-match verification.
- `GET /v1/events`: authenticated audit log.

Send admin requests with `Authorization: Bearer <CRICFY_ADMIN_TOKEN>`.

## Safety and current scope

The worker runs independently of the mobile app and checks on a schedule. It only removes a finished match when all conditions hold: it is older than 24 hours, has an explicit verified flag, has a verification source, and that verification is no older than six hours. Unverified or ambiguous matches are retained and logged.

The external match-result verifier, Firebase synchronization, Telegram integration, ChatGPT API integration, stream checker, and production deployment are intentionally separate next steps. Until those are connected and configured, this service does not claim to independently discover or verify real-world match results. A server process must be deployed on an always-on host for true 24/7 operation.

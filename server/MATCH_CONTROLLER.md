# Cricket Guru Match Controller

The Match Controller is integrated with the existing Cricket Guru Admin Telegram bot.
It does not create a second bot, poll Telegram updates, or use a second token.

## Responsibilities

- Reuse the existing Admin bot token, configured chat, and Owner allowlist.
- Keep the existing Admin bot as the only Telegram update poller. This prevents competing
  getUpdates consumers from stealing or skipping each other's commands.
- Reuse the existing encrypted trusted Live Score Provider configuration.
- Reuse `app.match_status.sync_match_statuses` as the single authoritative status engine.
- Keep the Admin setting `match_status_automation_enabled` as the opt-in safety gate.
- On a successful Upcoming → Live or Live → Finished compare-and-set, persist one event in
  `match_controller_outbox` in the same SQLite transaction.
- Send Live/Finished notifications to the existing Admin bot's configured chat using its
  existing token.
- Existing `/status` and `/matches` commands remain in the original bot and are not duplicated.
- Player source URLs remain served by the existing `GET /v1/matches/{match_id}/streams`
  endpoint. It exposes only approved, enabled, healthy, recently checked live sources after
  the match is Live. The controller does not copy or duplicate stream URLs.

## Environment

- `CRICKET_GURU_MATCH_CONTROLLER_ENABLED=1` enables the status worker.
- Telegram authentication is read from the existing `CRICKET_GURU_TELEGRAM_BOT_TOKEN`,
  `CRICKET_GURU_TELEGRAM_CHAT_ID`, `CRICKET_GURU_TELEGRAM_OWNER_USER_ID`, and
  `CRICKET_GURU_TELEGRAM_ENABLED` settings.
- `CRICKET_GURU_MATCH_CONTROLLER_POLL_SECONDS` optionally adjusts worker cadence
  (15–300 seconds; default 60).

No new Telegram token or BotFather bot is required. Keep the existing token in the deployment
secret manager; never commit it or paste it into source.

## Runtime and storage

The API lifespan supervises the controller as an independent task. The module also supports
`python -m app.match_controller` for a dedicated process. Do not run two controller processes
against different copies of the SQLite database: status changes, the event outbox, and the
lease must share the same database. A future separate worker must not be attached to the
current single-service SQLite deployment unless shared storage is first provided. On a future
paid host, run the API and controller as separate supervised processes against the same
persistent database, or migrate both to a shared database before separating services.

## Safety and delivery

- The existing Provider API remains the sole authority for match status.
- Conditional status updates prevent the controller and Admin from overwriting each other.
- Unique outbox event keys and a database lease prevent concurrent duplicate processing.
- Telegram delivery is retryable; Telegram does not provide an idempotency key for sendMessage,
  so a network timeout after Telegram accepted a message can still result in a duplicate notice.
- No change is made to Viewer or Admin app source code.

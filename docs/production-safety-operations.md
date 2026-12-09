# Cricket Guru Production Safety Operations

This runbook records the production safety controls that exist in the repository, the controls that still require deployment/provider configuration, and the mandatory gates for operating CRICKET_GURU TV safely.

## 1. Security: Owner authentication, encryption, rate limits, access control

### Existing repository controls
- Privileged API routes use Owner/Admin authentication through the shared security dependency.
- Owner credential comparison uses a constant-time comparison. `CRICKET_GURU_OWNER_TOKEN` is preferred; `CRICKET_GURU_ADMIN_TOKEN` remains a migration fallback.
- Repeated failed Owner authentication attempts are tracked using a one-way client-key digest and temporary lockout.
- Emergency Lock blocks privileged operations.
- HTTP middleware applies security headers, request-body limits, expensive-operation concurrency caps, and public-ingestion rate limits.
- Provider credentials are encrypted at rest with Fernet using `CRICKET_GURU_CONFIG_ENCRYPTION_KEY`. The key must remain in the host secret manager/environment and must never be committed or shipped in the APK.
- Production Compose runs the API as a non-root, read-only container, drops Linux capabilities, and keeps Redis on an internal network with password authentication.

### Mandatory deployment rules
- Configure long, unique Owner and encryption secrets in the hosting provider's secret manager. Never put real values in GitHub files, APK assets, logs, or chat.
- Keep the legacy admin-token fallback only during a planned migration; rotate credentials after deployment.
- Expose the API only through a TLS reverse proxy/load balancer. Compose intentionally binds the API to loopback.
- Restrict access to host, database, backup storage, Redis, and deployment controls to the Owner/operator role.
- Treat Emergency Lock as an incident response control, not as a substitute for normal authentication.

## 2. Stream Rights: publication gate

### Existing repository controls
- Newly registered stream sources default to `approved=false`; sources also have an enable/disable control.
- Viewer-facing stream selection is designed around approved and enabled sources; pending discoveries are not automatically published.
- Live and Preview source types are stored separately.

### Required approval procedure
Before an Owner changes a source to approved/enabled, verify and record outside the app:
1. The provider/source identity and the exact match/event covered.
2. A valid licence, written permission, or other documented legal basis for public playback.
3. Territory, platform, time-window, and redistribution restrictions.
4. Evidence location, reviewer, and review date.
5. Expiry/revocation conditions and a named person responsible for re-checking.

Reject or keep disabled any source with unclear, expired, disputed, or unverifiable rights. A working URL or successful health probe is not proof of playback rights. Do not publish discovery candidates automatically.

**Known gap:** the current source approval flag is an operational gate, not a legal evidence-management system. It does not itself validate licences or store independently verified rights documents. Until a rights-evidence workflow is implemented, the Owner must maintain the evidence register and approve manually.

## 2A. Broad web-search discovery

- Optional worldwide match discovery uses the Brave Search API endpoint `https://api.search.brave.com/res/v1/web/search`.
- Store `CRICKET_GURU_BRAVE_SEARCH_API_KEY` only in the private server secret manager/environment. Never put it in the APK, GitHub, logs, or chat.
- The worker checks at most eight upcoming/live matches per scan, enforces a 15-minute global interval and a one-hour per-match interval, and stops at 120 API queries per UTC day.
- Search results enter the existing Pending Discovery queue only. No candidate is registered, approved, enabled, or exposed to viewers automatically.
- Only HTTPS direct playlist-manifest URLs ending in .m3u8, .m3u, or .mpd are admitted; credential-bearing URLs and ordinary web pages are rejected. A manifest URL is still an unverified candidate, not evidence of legal playback permission. Owner review and source-health checks remain required.
- This feature remains inactive until a valid API key is provisioned. API plan limits, quota, and charges are controlled by the Brave account.

## 3. Disaster Recovery: backups and restoration

### Existing repository controls
- SQLite backups use SQLite's backup API and run an integrity check.
- Daily backup creation and bounded local retention are implemented.
- Restore accepts only a valid backup identifier, checks integrity, creates a pre-restore safety backup, restores, and verifies the resulting database.
- Automated tests cover backup integrity, restore, path-traversal rejection, retention listing, and once-per-UTC-day backup behavior.
- Production Compose mounts database and backup data in persistent volumes.

### Production requirements not yet satisfied by repository code alone
- Local Docker volumes are not off-host disaster recovery. Configure encrypted off-host/object-storage copies with restricted access and retention.
- Back up the database and the encryption key separately but securely. A database backup without its matching encryption key may make encrypted provider credentials unrecoverable.
- Keep at least one copy outside the primary host/account/region.
- Alert on backup failure, stale backup age, low storage, and failed restore verification.
- Run a restore drill in an isolated staging environment before production launch and periodically thereafter. Never test restore by overwriting the live database.
- Record measured Recovery Point Objective (RPO) and Recovery Time Objective (RTO); do not advertise targets until a restore drill demonstrates them.

## 4. Cost control: usage and spend limits

### Existing visibility
- The API records bounded in-process request/latency/error metrics and has concurrency limits for expensive operations.
- Worker health and phase timing, Redis readiness, backup status, and production-readiness checks provide operational signals.

### Known gap
- In-process metrics are not a durable billing ledger and do not report actual cloud-provider, Redis, Firebase, Telegram, or external API charges.
- No hosting provider/billing account is configured in this repository, so actual spend, budget alerts, and hard provider-side caps cannot be enabled here.

### Required controls before production
- Set monthly budget alerts and hard usage caps in the selected hosting provider.
- Set Redis memory/instance limits and monitor memory, connections, persistence, and egress.
- Monitor Firebase messaging/reads/writes and external provider/API request quotas.
- Add daily and monthly cost review, per-service owner, alert thresholds, and a documented shutdown/escalation action.
- Keep secrets out of telemetry; aggregate usage counts and cost metadata only.

## 5. Release safety: APK and server changes

### Existing repository controls
- GitHub Actions run the server test suite, dependency audit, Docker build/Compose validation, container smoke/authentication tests, and Flutter dependency/static analysis.
- Codemagic builds the Android APK with Dart obfuscation and emits the APK artifact.
- Database restore preserves a pre-restore snapshot.

### Mandatory release gates
1. Confirm the exact commit and review the change list.
2. Require all relevant GitHub Actions checks to pass; do not release from a failed, cancelled, or still-running workflow.
3. For server releases, create and verify a database backup before deployment.
4. Deploy to staging first; check `/health`, Owner authentication, worker heartbeat, Telegram connectivity (if enabled), Redis, and critical public/admin API paths.
5. Promote only after smoke tests pass. Keep the previous known-good server image/tag and deployment configuration available.
6. If health checks or smoke tests fail, stop promotion and roll back to the previous image/configuration. Preserve logs and the pre-release database backup.
7. For APK releases, retain the previous signed APK and signing-key backup securely. Do not assume a server rollback can undo an APK rollout.
8. Do not automatically restore an older database just because an application rollback is needed; use a database restore only after assessing schema compatibility and taking a safety snapshot.

### Deployment limitation
No production host, automated deployment target, off-host backup destination, or provider billing account is configured in this repository. Therefore automated production rollback, real-world recovery timing, off-host disaster recovery, and live cost alerts are not yet active. The release workflows currently validate/build; they do not deploy to an unconfigured host.

## Go-live checklist
- [ ] Owner token and encryption key stored in host secret manager and rotated.
- [ ] TLS reverse proxy and network access restrictions verified.
- [ ] Rights evidence reviewed and retained for every published stream source.
- [ ] Off-host encrypted backups configured and a staging restore drill passed.
- [ ] Hosting, Redis, Firebase, and external API budgets/alerts configured.
- [ ] Staging release smoke test passed.
- [ ] Previous server image/config and previous signed APK available for rollback.
- [ ] Owner knows the incident lock, backup, restore, and rollback procedures.


## Cricket Guru verification addendum — 2026-12-09

### Active Viewer session counting (verified in the protected Final Release source)
- The Player client creates a random per-process session identifier and sends it to `POST /v1/analytics/sessions/heartbeat`.
- Player playback sends an initial heartbeat and repeats every 30 seconds while the Player screen is active.
- The API stores only SHA-256(session_id), optional match_id and last_seen_at; it does not store the raw session identifier in the session table.
- An active session is counted only when its last heartbeat is within 90 seconds. The API reports `active_window_seconds: 90`; stale rows older than one day are cleaned during count calculation.
- `POST /v1/analytics/sessions/end` deletes the hashed session. Client end notification is best-effort; abrupt process termination is handled by the 90-second active window.
- Counts represent active playback sessions, not installs or unique people. Temporary network loss can cause undercount until a heartbeat succeeds.
- Verified source locations: `server/app/main.py` (`_active_viewer_counts`, `viewer_session_heartbeat`, `viewer_session_end`), `lib/screens/player_screen.dart`, and `lib/services/stream_source_service.dart`.

### Emergency Lock recovery (verified in the protected Final Release source)
- Ordinary privileged operations call `require_owner_access`; when Emergency Lock is active, those operations return HTTP 423.
- The Owner can still authenticate and inspect `GET /v1/security/status` during Emergency Lock.
- Owner-authenticated `POST /v1/security/emergency-unlock` remains available while locked, allowing recovery without disabling authentication.
- The Admin Panel exposes the Security & Emergency Lock controls. Emergency unlock is not a general bypass for other privileged operations.
- Verified source locations: `server/app/security.py`, `server/app/main.py`, `lib/services/stream_source_service.dart`, and `lib/screens/admin_panel.dart`.

These are source-code observations from the protected Final Release branch, not a claim that a live production session or Emergency Lock operation was executed during this branch audit.

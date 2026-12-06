# Cricket Guru — Zero-Cost Backend Hosting Assessment

Status: assessment only. No hosting account, VM, DNS record, TLS certificate, or production service has been created.

## Requirements from the current deployment

The current production Compose stack expects:
- A continuously available Python API and background worker.
- Persistent storage for the SQLite database and backups.
- Redis with persistent data.
- A stable public HTTPS origin for any future OAuth/MCP connection.
- Private environment variables and secrets supplied only on the host.
- A deployment path that does not require paid AI APIs or paid hosting.

A free service that sleeps, loses its local filesystem, or expires its database is not suitable for the production database.

## Provider assessment (checked 2026-12-06)

### Oracle Cloud Infrastructure Always Free — conditional candidate

Oracle documents Always Free compute resources, including up to 2 OCPUs and 12 GB memory equivalent on Ampere A1, plus block storage and outbound transfer. A self-managed Linux VM can run the existing Docker Compose stack with persistent block storage.

Constraints:
- Account signup requires a supported credit/debit card for identity verification; Oracle says it may place a temporary authorization hold. The card is not supposed to be charged for Always Free usage.
- Always Free capacity may be unavailable in the selected home region.
- Oracle may reclaim idle Always Free compute instances under its published utilization criteria.
- Owner must manage OS updates, firewall, Docker, TLS, backups, monitoring, and recovery.
- Only resources explicitly marked Always Free may be provisioned. Do not upgrade to Pay As You Go or create paid resources under the Zero-Cost decision.

Official references:
- https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm
- https://www.oracle.com/cloud/free/faq/

### Render Free — not suitable for production persistence

Render Free web services sleep after 15 minutes idle and lose local filesystem changes on restart, redeploy, or spin-down. Free persistent disks are not available; Free Postgres expires after 30 days. This can be useful for a temporary API demo, but not for the current SQLite + Redis production Compose stack.

Official reference:
- https://render.com/docs/free

### Northflank Developer Sandbox — not selected

Northflank documents a free Sandbox with a capped monthly resource allowance, but requires a payment method for resource creation and states that its free tier is for exploration/testing rather than production. Its usage and persistent storage limits must be verified in the account before considering it.

Official references:
- https://northflank.com/pricing
- https://northflank.com/docs/v1/application/billing/pricing-on-northflank

## Current recommendation

The only assessed path that can plausibly host the existing persistent Docker Compose stack at $0 is an Oracle Always Free VM, subject to account eligibility, home-region capacity, card verification, and idle-reclamation constraints. This is not a guarantee of uninterrupted production availability.

Do not deploy until the Owner confirms:
1. They can create/use an Oracle Free Tier account and accept the identity-verification card requirement.
2. The selected region offers an Always Free eligible VM.
3. They will use only Always Free resources and will not enable paid upgrades.
4. They accept self-managed server maintenance and the risk of idle-instance reclamation.

If any condition fails, keep the backend undeployed rather than silently switching to a paid service or an ephemeral free host.

## Deployment gates after an Owner-approved VM exists

- Create only an Always Free eligible VM and attach persistent block storage.
- Configure SSH access with a dedicated key; do not send private keys in chat or commit them.
- Restrict inbound firewall ports; expose only HTTPS publicly and SSH only from a trusted source where possible.
- Install Docker Engine and Compose from official sources; patch the OS.
- Generate unique random Admin/Owner, Redis, and Fernet encryption secrets on the host.
- Store the private `.env` file only on the host with restrictive permissions.
- Set `CRICKET_GURU_PUBLIC_BASE_URL` only after a real DNS name and valid HTTPS endpoint exist.
- Configure TLS termination and trusted proxy behavior before enabling any OAuth flow.
- Verify persistent database/backup volumes, restore procedure, monitoring, and external health checks.
- Keep AI Developer access OFF until OAuth/client handoff and production security tests are complete.

The deployment must not use guessed hostnames, placeholder secrets, paid APIs, auto-recharge, or a paid hosting fallback.

# Cricket Guru — OAuth 2.1 / MCP Connection Readiness

Status: design and deployment prerequisites only. OAuth endpoints are **not implemented or advertised** by the current server.

## Why implementation is gated

The current MCP endpoint accepts a dedicated, Owner-issued static Bearer credential. That is suitable for the present controlled test runtime, but it is not a complete OAuth 2.1 authorization server and must not be presented as one.

There is no deployed public HTTPS backend, no verified canonical API origin, and no ChatGPT custom MCP client registration/connection in this project. Do not create a guessed base URL, enable a public OAuth endpoint on an unknown host, or issue a credential that cannot be securely delivered to a connected client.

## Target flow

1. Owner opens the Cricket Guru Admin App and explicitly starts **Full Project Access** for a connected AI client.
2. The client starts an OAuth Authorization Code flow with PKCE S256 and a cryptographically random `state`.
3. The authorization server validates the exact registered `redirect_uri`, client, response type, PKCE challenge/method, and requested MCP resource. Wildcard redirects and plain PKCE are prohibited.
4. The Owner authenticates through a dedicated HTTPS authorization/consent page and explicitly approves the temporary project session and its expiry (maximum 60 minutes). The flow must not silently inherit an Admin token or approve access merely because the Owner is signed in.
5. The server issues a short-lived, single-use authorization code bound to client ID, exact redirect URI, PKCE challenge, resource, Owner-approved session, and expiry. Code lifetime target: 60 seconds.
6. The client exchanges the code at the token endpoint using the original verifier. The server atomically consumes the code and returns a short-lived opaque access token. No refresh token in the initial release; reauthorization requires a new Owner approval.
7. MCP requests use the OAuth access token. Every request resolves it to the live Owner-approved AI session and checks expiry, Emergency Lock, resource audience, and tool capability. Revoking the Owner session invalidates every OAuth token derived from it immediately.
8. Owner can revoke from Admin App or Emergency Lock. All grants, approvals, code/token exchanges, failures, and revocations are audited without logging credentials, codes, verifiers, or tokens.

## Required protocol surface

- OAuth Authorization Server Metadata (RFC 8414) at the issuer's well-known metadata path.
- Protected Resource Metadata (RFC 9728) for the MCP resource, advertising the correct authorization server.
- Authorization Code grant with PKCE S256 (RFC 7636); no implicit grant and no password grant.
- Resource/audience binding (RFC 8707) so an access token minted for CRICKET_GURU MCP cannot be replayed at another API.
- Token endpoint with strict client, redirect URI, code, verifier, expiry, and single-use checks.
- MCP endpoint accepts only the OAuth token once OAuth is enabled; do not leave a weaker static-token fallback on the public production endpoint.
- HTTPS only; exact configured issuer/origin; no forwarded-host trust unless the trusted proxy chain is explicitly configured.
- Rate limits on Owner authentication, authorization attempts, and token exchanges; generic external errors; security event audit.

## Storage and security requirements

- Store only hashes of opaque authorization codes and access tokens.
- Bind each code/token to a client, redirect URI (code), PKCE challenge (code), resource audience, Owner-approved AI session, scopes, creation time, and expiry.
- Consume authorization codes atomically to prevent replay.
- Use constant-time comparisons where secrets are compared.
- Never place credentials in URLs, logs, analytics, crash reports, or Admin UI status responses.
- OAuth consent must create or attach to the same bounded Full Project Access session; it must not grant unrelated account access, shell/SQL, arbitrary repository writes, or autonomous destructive production actions.
- Do not expose dynamic client registration until its validation, redirect URI policy, abuse controls, and lifecycle are implemented. If the client requires DCR, implement and test that standard explicitly rather than accepting arbitrary client metadata.
- Emergency Lock and Owner revoke must be checked live on every MCP request, not only at token issuance.

## Deployment gates before enabling OAuth

- Owner supplies/chooses a real production host and deploys the backend behind valid TLS.
- Set and validate a canonical `CRICKET_GURU_PUBLIC_BASE_URL`; reject non-HTTPS values and host/path ambiguity in production.
- Configure trusted proxy behavior, persistent database storage, backups, and monitoring.
- Confirm the actual ChatGPT plan/client supports custom MCP connections and the required OAuth flow. Do not assume ChatGPT Free mobile supports custom MCP.
- Complete protocol conformance tests, replay/PKCE/redirect/audience tests, revoke/expiry/Emergency Lock tests, rate-limit tests, and an external security review.
- Only then publish discovery metadata and enable OAuth routes.

## Current implementation boundary

The current server remains in the Zero-Cost manual-development phase. Its existing Owner-controlled AI session and MCP bearer runtime are not an OAuth 2.1 integration. No production URL, TLS host, OAuth issuer, OAuth client, or deploy action is configured. This document is a build specification, not a claim that OAuth is live.


## Owner-only readiness endpoint

The Admin App/backend may read `GET /v1/ai/developer-access/oauth-readiness` with Owner authorization. It reports whether `CRICKET_GURU_PUBLIC_BASE_URL` is present and syntactically HTTPS, plus explicit implementation/deployment blockers. It always reports OAuth as not implemented, disabled, and not ready in the current release. This endpoint is a status report only: it does not create OAuth metadata, authorization, token, or discovery endpoints and never advertises a connection URL.


## End-to-end completion boundary (2026-12-06)

The repository-side readiness work is complete for the current deployment-independent phase:

- Owner-authenticated readiness API: `GET /v1/ai/developer-access/oauth-readiness`.
- The API fails closed as a status report: it never claims OAuth is implemented, enabled, or ready.
- It checks only whether `CRICKET_GURU_PUBLIC_BASE_URL` is configured as an HTTPS URL; syntactic validity is not proof of DNS, TLS, or public reachability.
- Admin Panel displays the status and blockers. The readiness request is optional so an older deployed backend without this endpoint does not prevent the rest of the Admin screen from loading.
- Server tests cover Owner authorization, absent base URL, and non-HTTPS base URL.
- Existing static AI Developer Bearer sessions remain a separate development runtime and must not be advertised as OAuth.

### Explicitly not completed / cannot be completed from repository access alone

The following require real Owner-controlled infrastructure or client details and must not be fabricated:

1. A real public HTTPS origin, DNS, valid TLS certificate, and reachable backend deployment.
2. A decision on the supported OAuth client integration. If the target ChatGPT client requires Dynamic Client Registration, its exact protocol and policy must be implemented; arbitrary client registration is not safe.
3. The exact registered client/redirect URI(s), resource identifier, and issuer configuration.
4. A secure Owner authentication/consent handoff for browser-based OAuth. The current Admin bearer token must never be placed in a URL or exposed to the browser redirect.
5. Persistent production database, backup/restore, monitoring, rate limits, trusted proxy configuration, and security review.
6. External OAuth/MCP interoperability testing against the actual client and plan.

### Release acceptance checklist

Do not set `oauth_enabled=true`, publish OAuth discovery metadata, or expose a Connect URL until all are true:

- [ ] Public HTTPS origin is supplied by the Owner and verified from outside the deployment.
- [ ] Authorization Server Metadata and Protected Resource Metadata return correct issuer/resource values.
- [ ] Authorization Code + PKCE S256 is implemented; exact redirect URI, state, audience/resource, code expiry and one-time consumption are enforced.
- [ ] Owner explicitly approves the temporary Full Project Access session; maximum lifetime is 60 minutes.
- [ ] Access tokens are opaque, stored hashed, audience-bound, short-lived, and checked against live session status on every MCP request.
- [ ] No refresh token is issued unless rotation, replay detection, and revocation are implemented and tested.
- [ ] Owner revoke and Emergency Lock invalidate existing OAuth tokens immediately.
- [ ] Rate limits, audit redaction, error handling, and protocol conformance tests pass.
- [ ] Actual ChatGPT/client compatibility and external security review are confirmed.
- [ ] Production deploy and rollback are verified by the Owner.

Until those external prerequisites are supplied, the correct safe state remains **OAuth NOT IMPLEMENTED / NOT ENABLED / NOT READY**. This is an intentional fail-closed state, not a partially working login.

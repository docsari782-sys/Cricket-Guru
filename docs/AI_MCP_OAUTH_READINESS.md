# CRICFY TV — OAuth 2.1 / MCP Connection Readiness

Status: design and deployment prerequisites only. OAuth endpoints are **not implemented or advertised** by the current server.

## Why implementation is gated

The current MCP endpoint accepts a dedicated, Owner-issued static Bearer credential. That is suitable for the present controlled test runtime, but it is not a complete OAuth 2.1 authorization server and must not be presented as one.

There is no deployed public HTTPS backend, no verified canonical API origin, and no ChatGPT custom MCP client registration/connection in this project. Do not create a guessed base URL, enable a public OAuth endpoint on an unknown host, or issue a credential that cannot be securely delivered to a connected client.

## Target flow

1. Owner opens the CRICFY TV Admin App and explicitly starts **Full Project Access** for a connected AI client.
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
- Resource/audience binding (RFC 8707) so an access token minted for CRICFY MCP cannot be replayed at another API.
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
- Set and validate a canonical `CRICFY_PUBLIC_BASE_URL`; reject non-HTTPS values and host/path ambiguity in production.
- Configure trusted proxy behavior, persistent database storage, backups, and monitoring.
- Confirm the actual ChatGPT plan/client supports custom MCP connections and the required OAuth flow. Do not assume ChatGPT Free mobile supports custom MCP.
- Complete protocol conformance tests, replay/PKCE/redirect/audience tests, revoke/expiry/Emergency Lock tests, rate-limit tests, and an external security review.
- Only then publish discovery metadata and enable OAuth routes.

## Current implementation boundary

The current server remains in the Zero-Cost manual-development phase. Its existing Owner-controlled AI session and MCP bearer runtime are not an OAuth 2.1 integration. No production URL, TLS host, OAuth issuer, OAuth client, or deploy action is configured. This document is a build specification, not a claim that OAuth is live.


## Owner-only readiness endpoint

The Admin App/backend may read `GET /v1/ai/developer-access/oauth-readiness` with Owner authorization. It reports whether `CRICFY_PUBLIC_BASE_URL` is present and syntactically HTTPS, plus explicit implementation/deployment blockers. It always reports OAuth as not implemented, disabled, and not ready in the current release. This endpoint is a status report only: it does not create OAuth metadata, authorization, token, or discovery endpoints and never advertises a connection URL.

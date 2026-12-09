> Preserved reference from the AI complete-platform candidate branch. Treat as design/history, not proof of current runtime capability. Current status is tracked in `docs/AI_BRANCH_AUDIT_2026-12-09.md`.

# Sports Stream Source Intake and Review

## Available in the isolated AI development branch

- Owner can paste an M3U playlist into Admin AI Tools.
- Server parses up to 500 entries from a supplied playlist (maximum 2 MB).
- Only HTTP(S) links with syntactically valid public hostnames are queued.
- Private, loopback, link-local, reserved IPs and local/internal hostnames are rejected.
- Duplicate URLs are deduplicated.
- Queue entries show source type, sport, match reference, review status, and rights status.
- The static status `syntax_valid_not_fetched` means URL syntax was checked only. No network request was made to the source.
- Owner can mark a candidate reviewed or rejected. Review approval is not a rights license.

## Deliberate limitations

- No arbitrary URL fetching, redirect following, DNS probing, or stream playback from this intake endpoint.
- No DRM, login, paywall, geo-block, or access-control bypass.
- No source is activated or published by import or review.
- Broadcast authorization remains `unknown` until a separate rights-verification process is implemented.
- M3U parsing alone does not validate whether an HLS stream is currently reachable or playable.

## Endpoint

- `POST /v1/ai/agent/source-playlist-import` accepts owner-supplied M3U text and stores parsed entries in the pending review queue.
- `POST /v1/ai/agent/source-probe` accepts a `source_id` and performs the bounded HLS probe for that candidate.

The import response reports `network_fetch_performed=false`; the probe response reports `redirect_followed=false`, `response_body_returned=false`, `rights_verified=false`, and `activation_performed=false`.

## Manual HLS health probe

For an owner-selected `.m3u8` candidate, Admin AI Tools can request a bounded health probe:

- Resolves DNS and rejects the request if any returned address is not globally routable.
- Pins the TCP connection to a validated IP address while retaining the original hostname for HTTPS SNI and certificate validation.
- Sends one HTTP GET with a small byte range; reads at most 64 KiB.
- Uses a short connection timeout.
- Never follows redirects; redirect responses are marked `redirect_manual_review`.
- Checks whether a successful response begins with the `#EXTM3U` playlist signature.
- Stores only a compact technical status; it does not store or return the response body.
- Enforces a per-source 30-second cooldown.

Possible results include `reachable_hls_playlist`, `http_403`, `http_404`, `redirect_manual_review`, `blocked_non_public_dns`, `dns_error`, `connection_error`, and `http_2xx_not_hls_playlist`.

A successful probe means the endpoint returned an HLS playlist at probe time. It does not prove playback works in every player, that the stream will remain online, or that broadcast rights are held. It never activates a source. The probe is an explicit owner action, not an automatic background scan.
# Cricket Guru dependency and workflow audit — 2026-12-09

Scope: review of open Dependabot PRs #1–#11 and operational PRs #13, #19, #20.
Target branch for this record: ai/cricket-guru-autonomous-sports-operations.
Protected Final Release was not modified. No PR was merged or closed during this audit. No branch was deleted.

## Dependency PR findings

| PR | Proposed change | Observed CI | Decision |
|---|---|---|---|
| #1 | Docker Python 3.11-slim -> 3.15-slim | Server tests: success; Flutter analysis: success | Hold: CI green, but runtime baseline changes substantially; require explicit Python 3.15 compatibility review before adoption. |
| #2 | actions/setup-python v5 -> v7 | Python/server tests: success; Docker image/Compose validation: failure at HIGH/CRITICAL vulnerability scan | Hold: do not merge until image scan failure is explained and cleared. |
| #3 | actions/checkout v4 -> v7 | Python/server tests: success; Docker image/Compose validation: failure at HIGH/CRITICAL vulnerability scan | Hold: same image-scan blocker. |
| #4 | firebase-admin >=7.8,<8 | Server tests: success; Flutter analysis: success | Candidate only; verify Firebase Admin API/credential compatibility and lockfile resolution on current Testing branch. |
| #5 | cryptography >=51,<52 | Server tests: success; Flutter analysis: success | Candidate only; verify wheel/runtime/OpenSSL compatibility and encryption/decryption regression tests. |
| #6 | httpx >=0.29,<1 | Server tests: success; Flutter analysis: success | Candidate only; verify async client, timeout, redirect, and transport behavior. |
| #7 | redis >=8.2,<9 | Server tests: success; Flutter analysis: success | Hold: major-version jump from redis 5.x; inspect API/connection-pool compatibility and Redis integration tests. |
| #8 | uvicorn >=0.55,<1 | Server tests: success; Flutter analysis: success | Candidate only; verify supported Python versions, worker lifecycle, and production startup. |
| #9 | actions/setup-go v5 -> v7 | Python/server tests: success; Docker image/Compose validation: failure at HIGH/CRITICAL vulnerability scan | Hold: CI blocker is in Docker vulnerability scan; review scanner output before accepting workflow update. |
| #10 | flutter_lints ^5 -> ^6 | Python/server tests: success; Flutter analysis: success | Candidate only; run Flutter analyze on current Testing branch and review lint changes. |
| #11 | connectivity_plus ^6 -> ^7 | Python/server tests: success; Flutter analysis: success | Hold: major Flutter plugin update; check Android minimum SDK/platform API and stream connectivity behavior on device. |

Important: these CI results belong to the individual PR head commits, not to the current Testing branch head. They are not evidence that these proposals have been integrated or validated against the current Cricket Guru Testing branch.

## Operational PRs

### PR #13 — production safety operations
- Changed file: docs/production-safety-operations.md only.
- The Testing branch already contains a Cricket Guru production safety runbook and a 2026-12-09 addendum covering active viewer session semantics and Emergency Lock recovery, based on protected Release source inspection.
- The Testing runbook uses Cricket Guru environment-variable names. The PR diff is from a legacy CRICFY-named lineage.
- Decision: no code promotion required. Keep PR open until a final documentation diff review confirms whether any unique wording is still useful; do not merge legacy text blindly.

### PR #19 — Viewer cold-start optimization
- Changed file: lib/main.dart.
- Moves runApp() before optional Crash Reporting and Push initialization.
- This changes first-render/startup behavior in the protected Viewer app.
- Decision: keep isolated; no promotion or Release modification without explicit owner approval and device-level cold-start/crash/push validation.

### PR #20 — Viewer APK size/startup testing
- Changed file: .github/workflows/build-android-apks.yml.
- Workflow still uses the legacy CRICFY Render API URL and legacy application/signing assumptions, despite test-only signing notes.
- Decision: do not run or merge unchanged. Migrate the test intent to Cricket Guru identities and a non-production endpoint before use.

## Branch consolidation decision
- Do not bulk merge Dependabot PRs into Testing or Release.
- Do not delete their branches while PRs remain open.
- Resolve Docker vulnerability-scan failures before considering #2, #3, #9.
- Treat #1, #4, #5, #6, #7, #8, #10, #11 as individually gated candidates, not approved upgrades.
- Preserve #19 and #20 until the owner explicitly chooses to port or retire their unique intent.
- No production deployment, release branch update, or app/backend behavior change was performed during this audit.


## Follow-up: current Testing baseline Docker validation — 2026-12-09

A fresh push-triggered workflow run was inspected on the current Testing branch head after the audit commit:
- Commit: `81018d6b50a3091d3def5bb9acb7872559c09ebe`.
- Workflow run: [48322253307](https://github.com/docsari782-sys/cricfy_tv/actions/runs/48322253307) — all three jobs succeeded: Python dependency vulnerability audit, Python 3.11 server test suite, and Docker image/production Compose validation.
- Docker build upgraded the builder's setuptools from 79.0.1 to 84.2.1; the final runtime stage removes setuptools files. The final image scan reported: **No HIGH or CRITICAL vulnerabilities found.**
- Container smoke checks passed: startup, public health, Firebase-required admin authentication (unauthenticated and bearer-only requests rejected), and background worker health.
- The old PR-run scan finding was `setuptools 70.3.0`, CVE-2025-47273 (HIGH; fixed version 78.1.1). That finding is not present in the current Testing baseline image.

### Updated interpretation
The Docker scan blocker is cleared on the current Testing branch baseline. This does **not** automatically validate or merge Dependabot PRs #2, #3, or #9: their own head commits still need rebasing/retesting against the current branch and workflow compatibility review. PRs remain open and unchanged. No dependency proposal was merged; no Release or production resource was touched.

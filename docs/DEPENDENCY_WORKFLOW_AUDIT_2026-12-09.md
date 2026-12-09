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

## Follow-up: Flutter Lints 6 APK artifact and signing audit — 2026-12-09

Candidate branch: `test/dependency-flutter-lints-6`  
Candidate commit: `1d3c941fb5ac85343fa5a472ff5b2df0e0abc59c`  
Draft PR: [#30](https://github.com/docsari782-sys/cricfy_tv/pull/30)

### CI results
- Flutter Analyze Validation run [48338080472](https://github.com/docsari782-sys/cricfy_tv/actions/runs/48338080472): success with `flutter analyze --no-pub --no-fatal-infos`; 64 info-level findings remain. This is not a zero-info result.
- Debug APK run [48338080426](https://github.com/docsari782-sys/cricfy_tv/actions/runs/48338080426): success; Viewer and Admin debug APKs uploaded as artifact ID `16302419516`.
- Release Test APK run [48338080713](https://github.com/docsari782-sys/cricfy_tv/actions/runs/48338080713): success; six split-ABI APKs uploaded as artifact ID `16302114928`.
- Workflow package-ID verification passed for all six APKs:
  - Viewer: `com.cricketguru.tv` (arm64-v8a, armeabi-v7a, x86_64).
  - Admin: `com.cricketguru.tv.admin` (arm64-v8a, armeabi-v7a, x86_64).
- Native library inspection confirmed each APK contains only its corresponding ABI.

### Direct APK signature inspection
The six Release Test APKs were downloaded from artifact `16302114928` and inspected directly:
- All six contain an APK Signature Scheme v2 signing block.
- All six are signed by the same certificate with subject `C=US, O=Android, CN=Android Debug`.
- SHA-256 certificate fingerprint: `077b4e6ce1e0336131e38106dae30501566d603ea0d510f16da89dd8651ccf8f`.
- Certificate validity shown in the APK: 2026-12-09 through 2056-12-01.
- Therefore these are validly signed **test APKs**, but they are **not signed with the dedicated Codemagic Viewer/Admin release identities** and must not be treated as production-signed deliverables. Do not install over the protected Final Release apps or publish these test APKs.

### Protected Codemagic release-path review
- The Testing branch and protected Release branch `codemagic.yaml` files were compared. They are identical except for one Viewer signing-fingerprint log message.
- The protected Release configuration references separate signing identities: `cricket_guru_viewer_release_keystore` and `cricket_guru_admin_release_keystore`.
- The configuration includes explicit Gradle release signing from Codemagic keystore environment variables, fingerprint reporting, Viewer APK/AAB builds, and a dedicated Admin APK build.
- This is a source/configuration review only. No Codemagic build was triggered, no keystore or secret was read, and no production signing result was verified in this audit.

### Decision / next gate
- Keep PR #30 Draft; do not merge or promote Flutter Lints 6 yet.
- Next safe gate is a separately authorized Codemagic test build from the Testing branch using the intended dedicated test/release identities, with certificate fingerprints compared to the expected owner-held fingerprints. If no separate test identity exists, do not use the production keystores for this experiment.
- Then perform installation and runtime checks on a spare/test device only: Viewer cold start, Admin launch/login, API connectivity, and basic navigation. Do not overwrite either protected Final Release installation.
- No Release branch, production backend, Firebase configuration, Codemagic identity, or production app was changed.

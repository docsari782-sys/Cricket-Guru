# Cricket Guru Release Branch Consolidation Audit — 2026-12-09

## Protected target
- Target branch: `release/cricket-guru-v1.0.0-build1`
- Audited Release baseline before this PR: `228c9c5b318c2773454470f055953de04cac8772`
- 39 repository branches were listed; the other 38 were compared with the Release baseline.
- This document records the disposition of unique branch changes before obsolete branches are removed.

## Product/runtime features already present in Release

The current Release contains the newer Cricket Guru implementations of:
- AI Gateway, bounded multi-step tool loop, normalized provider tool histories and provider health/status.
- 14 typed AI operational tools covering match monitoring/catalogue, app health, stream/source inspection, discovery, and Owner-approved match/channel/automation proposals.
- Owner action approval queue with expiring requests, current-state revalidation, execution verification and audit receipts.
- AI Developer access, persistent conversations, AI platform/capability policy.
- Sports live providers and source registry.
- Gemini free-provider opt-in, server-side API key handling, request redaction, and paid-provider controls.
- Grounded Gemini relay routes and relay security tests.
- 12-hour match/data retention tests and current Viewer/Admin build workflows.

The corresponding older feature branches often contain earlier or narrower versions of these files. In particular, the Release versions of `server/app/ai_gateway.py`, `server/app/ai_agent_tools.py`, `server/app/ai_platform.py`, `server/app/ai_developer_access.py`, `lib/screens/admin_ai_assistant_screen.dart`, and the associated tests are newer or more complete than their branch counterparts. Do not merge those older files over Release.

## Unique branch changes and disposition

| Branch / group | Unique change found | Disposition |
|---|---|---|
| `feature/cricket-guru-ai-complete-platform`, `feature/cricket-guru-ai-operator`, `feature/cricket-guru-ai-operations-tooling`, `feature/cricket-guru-ai-capability-registry`, `feature/cricket-guru-ai-persistent-conversations` | Earlier AI platform, operator, tools, registry, conversation and documentation versions | Current Release implementations already contain the evolved functionality. Do not bulk-merge old snapshots. |
| `ai-agent-zero-cost-dev-2026-12-08` | Earlier read-only Gemini gateway, old `match_create` approval action, provider and match-approval tests, small Admin UI changes | Release already has Gemini opt-in and secret-safe provider tests in `test_ai_gateway.py`, plus current create-match approval implementation/tests in `ai_action_approvals.py` and `test_ai_action_approvals.py`. Old gateway, approval module and Admin screen are superseded. |
| `integration/cricket-guru-ai-grounded-relay-candidate` | Grounded Gemini relay test | `server/tests/test_ai_relay.py` is already identical in Release; relay route is present. |
| `test/cricket-guru-ai-admin-isolated` | Earlier isolated Admin test APK workflow and older Admin AI screen | Release already has the newer `build-ai-admin-operator-test.yml` isolated test workflow. PR #33 changes its push trigger to Release and keeps the test API base URL blank. Do not merge the older workflow that points to production Render. |
| `fix/viewer-fast-startup` | Render Viewer home before optional Firebase/Crashlytics/push initialization | Ported against the current `CricketGuruApp` in PR #33; pending automated CI and physical-device verification. |
| `test/viewer-release-size-startup` / PR #20 | Split-ABI test APK workflow | Old workflow uses legacy CRICFY endpoint/signing assumptions. Do not merge unchanged. Dedicated Codemagic release signing must remain separate from unsigned/debug test artifacts. |
| `test/dependency-flutter-lints-6` / PR #30 | Flutter lints 6 validation and dependency/workflow audit | Dev dependency change is not a product feature and remains unapproved. Keep separate until current Release lint output and plugin compatibility are reviewed. |
| `fix/viewer-12h-match-cleanup-sync` | Older Viewer/Backend 12-hour cleanup variant | Release already has current Cricket Guru retention implementation and tests; old CRICFY files are superseded. |
| `validation/active-viewers-security-discovery`, `validation/final-admin-viewer-discovery` | Earlier safety runbook edits | Release already has the current Cricket Guru production safety runbook; retain only any separately verified wording, not the old CRICFY snapshot. |
| `automation/cricket-guru-sports-cron-foundation`, `ai/cricket-guru-autonomous-sports-operations` | Older commits and earlier feature snapshots | No wholesale merge; current runtime modules and workflows are in Release. |
| `admin-firebase-build-guard`, `setup/android-apk-build-workflow`, `setup/cricket-guru-independent-app`, `main`, branding and backup branches | Older setup, branding, build or backup lineage | Release contains the current Cricket Guru configuration. Preserve a separate final backup snapshot before deleting backup branches. |
| Dependabot branches | Individual dependency and GitHub Action upgrades | Not app features. Review and merge each independently only after current Release CI and compatibility checks. |

## Release-only CI consolidation in PR #33

PR #33:
- Changes Viewer startup to render first, then initializes Crashlytics/Remote Config and push notifications asynchronously in sequence.
- Limits Server/Docker tests and Viewer/Admin debug APK CI to the protected Release branch.
- Keeps the isolated Admin AI test APK workflow available on Release, with a separate test package ID and blank API base URL.
- Adds Flutter static analysis for pull requests targeting Release.

## Merge and branch-deletion gates

Do not delete source branches or close remaining validation PRs until:
1. PR #33 automated checks complete successfully.
2. Viewer cold-start, Crashlytics error reporting, push notifications and isolated Admin test build are verified on a test device/build.
3. Any still-open PR with unique, unreviewed content is explicitly resolved.
4. The final Release source and owner-held production signing identities are backed up independently of Git branches.

No production backend, Firebase configuration, Codemagic signing identity, or Play Store release is changed by this audit.

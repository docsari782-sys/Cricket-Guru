# Cricket Guru AI Branch Audit — 2026-12-09

## Audit status

This is an initial repository-wide branch topology and source-capability audit. It is not a claim that every branch's CI has been rerun or every feature has passed end-to-end acceptance. The audit deliberately separates code presence, test evidence, runtime configuration, and production readiness.

Protected Viewer/Admin Final Release, release branch, backup branches, production configuration, and deployed services were not modified. All corrective work remains on `ai/cricket-guru-autonomous-sports-operations`.

## Branch inventory

The following 19 relevant branches were found. Ahead/behind values below compare each branch with `setup/cricket-guru-independent-app`; they are topology indicators, not quality scores.

| Branch | Ahead | Behind | Initial classification |
|---|---:|---:|---|
| `ai/cricket-guru-autonomous-sports-operations` | 172 | 0 | Active sports-operations integration branch |
| `ai-agent-zero-cost-dev-2026-12-08` | 19 | 52 | Free Gemini path already in active gateway; credential redaction safety ported; alternate UI not wired |
| `automation/cricket-guru-sports-cron-foundation` | 2 | 0 | Scheduled health heartbeat and setup docs |
| `backup/cricket-guru-final-2026-12-07` | 0 | 52 | Historical protected backup |
| `backup/cricket-guru-final-2026-12-08` | 3 | 52 | Protected final-release backup/manifest |
| `branding/cricket-guru-name-only` | 0 | 230 | Historical branding branch |
| `feature/cricket-guru-ai-capability-registry` | 12 | 21 | Capability registry and gap assessment |
| `feature/cricket-guru-ai-complete-platform` | 180 | 5 | Diverged candidate; unique Admin AI screen/docs selectively integrated; no wholesale merge |
| `feature/cricket-guru-ai-operations-tooling` | 19 | 0 | Eight additional tools selectively integrated into Testing; source branch no longer needed for active development |
| `feature/cricket-guru-ai-operator` | 95 | 5 | Older provider/MCP candidate; direct-write path intentionally not imported |
| `feature/cricket-guru-ai-persistent-conversations` | 5 | 1 | Conversation/SSE candidate; PR #26 has since merged |
| `fix/cricket-guru-ai-reliability` | 14 | 21 | Older AI gateway/UI candidate superseded by active implementation |
| `integration/cricket-guru-ai-grounded-relay-candidate` | 3 | 2 | Grounded Gemini relay candidate; overlaps merged PR #25 |
| `integration/cricket-guru-ai-prod-candidate` | 19 | 4 | Overlapping provider/action code; active Testing branch contains the current implementation |
| `integration/cricket-guru-ai-registry-prod-candidate` | 2 | 3 | Older registry tests superseded by current typed-tool registry |
| `main` | 1 | 247 | Historical base; not a safe integration target |
| `release/cricket-guru-v1.0.0-build1` | 1 | 52 | Protected release branch |
| `setup/cricket-guru-independent-app` | 0 | 0 | Backend integration base |
| `test/cricket-guru-ai-admin-isolated` | 12 | 21 | Older isolated Admin UI candidate superseded by the richer Testing-branch Admin AI screen |

Do not merge all branches together. Several are divergent snapshots, and some contain overlapping implementations of the same AI gateway, conversation, provider, and Admin-screen code.

## Feature inventory and evidence

### Present in the active AI development line (code-level)

- Owner-authenticated AI gateway with explicitly enabled providers.
- Gemini secure relay support in the integrated backend history.
- Bounded provider tool-call round trip. The current gateway allows at most one tool call per user turn; this is not a multi-step autonomous planning loop.
- Current tool set: 14 typed tools, including match monitoring, app health, match/channel catalogue inspection, exact-match stream-source inspection, discovery-candidate inspection, aggregate stream-health inspection, and Owner-approved proposals for match creation/status/schedule, channel state, stream-source operations, bot/maintenance controls, and discovery review.
- Owner-confirmed action proposals and capability inventory.
- Generic fixture-provider adapter for Cricket/Football, disabled by default and requiring an explicitly configured HTTPS provider.
- Optional Brave web research, Pending-only candidate intake, match-identity evidence, source-page extraction, safe media manifest probing, source reliability/recovery intelligence, and Admin review proposals.
- Fair match research rotation and fair source-probe scheduling.
- Player runtime metrics are accepted by backend analytics when clients submit the corresponding events; actual Viewer-side telemetry and automatic Player source switching have not been verified in this audit.

### Important additional capabilities found on separate branches

- `feature/cricket-guru-ai-operations-tooling` was selectively integrated into the Testing branch. The eight added tools are listed in the consolidation-status section below.
  - channel catalogue inspection;
  - exact-match stream-source inspection;
  - discovery-candidate inspection;
  - aggregate stream-health inspection;
  - Owner-approved stream-source actions;
  - Owner-approved match schedule changes;
  - Owner-approved bot/maintenance controls;
  - Owner-approved discovery review actions.
- `feature/cricket-guru-ai-complete-platform` contains additional action-approval, provider, source-registry, developer-access, Admin-client, and test code. It is 180 commits ahead and 5 behind the setup base and must not be wholesale merged.
- `ai-agent-zero-cost-dev-2026-12-08` contains free-tier provider and match-creation work plus Flutter Admin changes. Treat the UI changes as isolated-test-only until separately authorized.
- `feature/cricket-guru-ai-persistent-conversations` contains an alternate persistent-conversation implementation. PR #26 is already merged, so compare and consolidate rather than re-adding it.
- `feature/cricket-guru-ai-operator` and `integration/cricket-guru-ai-prod-candidate` contain overlapping provider/MCP/action-approval implementations; review for unique code and tests before selective integration.

## Confirmed gaps / release blockers

1. **Tool coverage:** the 14-tool set is integrated and has automated coverage. Additional typed tools may still be needed for remaining channel CRUD/import, live-score provider configuration, and infrastructure diagnostics; these must be added with Owner approval and tests.
2. **Autonomy depth:** the current gateway executes a single bounded tool call per turn. It is not yet a multi-step plan → inspect → act/propose → verify → report loop.
3. **Conversation integration:** persistent backend history exists and the richer Admin AI client is integrated into Testing. True provider-native token streaming is not implemented; the current SSE delivery waits for the provider response. The isolated Admin APK build is still being validated; no production client rollout has occurred.
4. **Conversation schema/API consolidation:** multiple branches contain overlapping conversation schemas/routes. Select one canonical API and migrate/test it before adding more UI work.
5. **Durable state and worker:** current deployment assumptions include SQLite on Render Free. Durable conversation/task/audit state and a separately supervised always-on worker are not proven. GitHub cron heartbeat calls only `/health`; it is not a sports-operations scheduler or a 24/7 guarantee.
6. **Trusted fixtures:** the generic provider adapter is opt-in and no real licensed global Cricket + Football fixture provider was verified as configured. Gemini must not be used as fixture/score truth.
7. **Live sports breadth:** a separate branch contains an API-Football live adapter, but that does not establish a configured provider, global upcoming fixtures, or broad multi-sport coverage.
8. **Stream authorization:** web discovery and technical probing do not prove broadcast rights. Unknown-rights candidates must remain Pending for Owner review; no DRM, paywall, login, or geo-restriction bypass.
9. **Playback verification/failover:** backend source ranking and primary/backup metadata do not prove that the Viewer Player actually tries sources, switches to backups, and reports measured recovery. Do not change the protected Viewer app without separate authorization.
10. **Voice:** Bengali voice input/output is not implemented/configured in the active capability report.
11. **Developer operations:** repository review and proposal workflows are not equivalent to a fully tested isolated code-execution/sandbox agent. No arbitrary shell, SQL, unrestricted filesystem, or unrestricted network tools should be granted.
12. **External service diagnostics:** GitHub, Render, Firebase, Cloudflare Worker, and Codemagic status must be checked through authorized integrations before the AI claims they are healthy.
13. **Observability and recovery:** validate durable audit history, alert delivery, backup restore drills, idempotency, cancellation, dead-letter handling, and recovery after worker restart/deploy.
14. **Capability truthfulness:** capability endpoints must distinguish implemented, configured, reachable, tested, deployed, and end-to-end verified. API route existence alone is not runtime readiness.

## CI findings during this audit

- Fair Source Probe Scheduling run `48311239534`: Python tests, Docker/Compose validation, and dependency audit all succeeded.
- Due-Only Queue Scheduling run `48311474495`: Python tests failed because a research-rotation test expected a match inside the new one-hour rescan cooldown to be scanned again. Docker and dependency audit succeeded.
- The test was updated on the active AI branch to use a 90-minute-old timestamp for the rotation test and to add a separate assertion that a 20-minute-old match is skipped. The first follow-up run exposed a syntax error in the newly added test context manager; the final correction is commit `3922ecc4bdbb2b5e8b04b112eeec18ec13e51de6`.
- The corrected Due-Only scheduling code was included in subsequent full server CI runs. The latest follow-up runs for the new 14-tool integration must still be checked separately; see the selective-consolidation CI status below.

## Safe consolidation sequence

1. Keep Viewer/Admin Final Release, release branch, backup branches, signing, production config, and deployed services untouched.
2. Finish the active branch CI repair and rerun all server, Docker, dependency, and OS security checks.
3. Selectively integrate the eight missing operational tools from PR #27's feature branch into the active AI development line; retain exact Owner confirmation, secret redaction, and exact-ID validation.
4. Consolidate conversation APIs and schemas around the already merged persistent-conversation implementation; add true upstream token streaming and reconnect/cancel semantics before claiming streaming.
5. Selectively review provider/MCP/action-approval code from the operator and integration candidates. Do not merge the divergent complete-platform branch wholesale.
6. Add trusted provider adapters only after a documented provider contract, quota/cost approval, and real test credentials are available.
7. Complete stream-source lifecycle evidence: match identity, HLS manifest plus referenced segment, rights review, Admin decision, approved Primary/Backup selection, and verified Player telemetry/failover.
8. Build durable task queue and durable storage with explicit hosting/cost approval; prove restart/deploy recovery and alert delivery.
9. Add Bengali voice and developer sandbox workflows as separate, permission-scoped work packages.
10. Run isolated Admin acceptance and full end-to-end tests. Only a separate explicit approval may authorize production rollout.

## Current decision

The repository contains many useful AI features, but they are distributed across divergent branches and several are only code-level or proposal-level. The correct path is selective consolidation and evidence-based verification—not merging every branch or claiming the platform is already fully autonomous.


## Complete repository branch inventory (38 branches)

The initial table above focuses on AI and protected-product branches. The remaining 19 repository branches were also enumerated and compared with `setup/cricket-guru-independent-app`:

| Branch | Ahead | Behind | Classification |
|---|---:|---:|---|
| `admin-firebase-build-guard` | 2 | 250 | Historical Codemagic/Firebase build guard |
| `dependabot/docker/server/python-3.15-slim` | 1 | 602 | Dependency automation; Docker base image |
| `dependabot/github_actions/actions/checkout-7` | 1 | 615 | Dependency automation; GitHub workflow action |
| `dependabot/github_actions/actions/setup-go-7` | 1 | 609 | Dependency automation; GitHub workflow action |
| `dependabot/github_actions/actions/setup-python-7` | 1 | 615 | Dependency automation; GitHub workflow action |
| `dependabot/pip/server/cryptography-gte-51.0.0-and-lt-52` | 1 | 363 | Dependency automation; Python package |
| `dependabot/pip/server/firebase-admin-gte-7.8.0-and-lt-8` | 1 | 363 | Dependency automation; Python package |
| `dependabot/pip/server/httpx-gte-0.29.0-and-lt-1.0` | 1 | 363 | Dependency automation; Python package |
| `dependabot/pip/server/redis-gte-8.2.0-and-lt-9.0` | 1 | 445 | Dependency automation; Python package |
| `dependabot/pip/server/uvicorn-gte-0.55.0-and-lt-1.0` | 1 | 363 | Dependency automation; Python package |
| `dependabot/pub/connectivity_plus-7.3.2` | 1 | 612 | Dependency automation; Flutter package |
| `dependabot/pub/flutter_lints-6.0.0` | 1 | 612 | Dependency automation; Flutter package |
| `fix/android-sdk-setup` | 2 | 247 | Historical Android build workflow fix |
| `fix/viewer-12h-match-cleanup-sync` | 9 | 249 | Historical Viewer/backend sync fix |
| `fix/viewer-fast-startup` | 1 | 230 | Historical Viewer startup fix |
| `setup/android-apk-build-workflow` | 4 | 248 | Historical APK workflow setup |
| `test/viewer-release-size-startup` | 2 | 230 | Historical Viewer build/startup test |
| `validation/active-viewers-security-discovery` | 1 | 493 | Historical production safety documentation |
| `validation/final-admin-viewer-discovery` | 1 | 492 | Historical production safety documentation |

Together with the 19 branches in the first table, this is the complete 38-branch inventory returned by the repository branch search at audit time. These remaining branches are not AI feature sources; their changes are limited to build workflows, dependency updates, Viewer/backend historical fixes, and safety documentation. Their large behind counts mean they must not be merged directly into the current integration base.

## Audit coverage boundary

All 38 branch names were enumerated and compared against the setup integration base. AI-bearing branches were additionally compared against the active AI development branch and their key source/docs were inspected. This pass did **not** execute every historical branch's own CI matrix or device tests. Historical/dependency branches require their own targeted validation only if a unique change is selected for reuse; they are not to be merged merely because they exist.


## User-approved target branch model (2026-12-09)

The intended steady state is exactly two active branches:

1. **Testing / AI development:** `ai/cricket-guru-autonomous-sports-operations` — the single integration branch for all new backend AI, sports operations, test automation, and isolated Admin/backend validation. All feature work must be consolidated here; no parallel feature branches should be created for routine work.
2. **Final release:** `release/cricket-guru-v1.0.0-build1` — protected production-candidate branch. Only tested, reviewed, explicitly approved changes are promoted here. No experimental commits or direct development.

The existing Viewer/Admin final release and backup references remain protected during consolidation. They are preservation references, not additional active development branches.

### Cleanup order

- First capture every non-canonical branch's head SHA and its unique commits/files in the audit record.
- Selectively port useful, non-duplicated code and tests into the testing branch.
- Resolve, close, or merge open PRs only after their unique value is accounted for; do not merge every PR.
- Run full CI and isolated acceptance on the testing branch.
- Promote only approved commits to the final-release branch.
- Then remove obsolete feature, fix, integration, automation, and historical test branches. Keep the canonical two active branches.

No branch deletion has been performed in this audit pass. The available GitHub integration currently exposes branch creation and PR operations but no branch-delete operation, so branch deletion must be done through GitHub's branch settings/UI after the code/PR inventory is reconciled. Do not delete a branch that contains unported unique work.


## Selective consolidation status — 2026-12-09

### PR #27 operational tools — ported to the single Testing branch

The eight additional operational tools from `feature/cricket-guru-ai-operations-tooling` have been selectively ported into `ai/cricket-guru-autonomous-sports-operations`:

- `inspect_channel_catalogue`
- `inspect_match_stream_sources`
- `inspect_discovery_candidates`
- `inspect_stream_health`
- `propose_stream_source_action`
- `propose_match_schedule_change`
- `propose_automation_control`
- `propose_discovery_action`

The original six tools remain. The tool registry now contains 14 unique definitions, and the Owner capability catalog reports seven read-only tools. Tool write operations create expiring Owner approval requests; they do not directly change stream, match, bot, maintenance, or discovery state.

The PR #27 source implementation initially allowed a mocked/extra `url` field to pass through the stream-source inspection result. This was corrected by strict field whitelisting in `server/app/ai_agent_tools.py`; the output no longer copies unknown row fields. The test suite now asserts all eight added tools are present and expects seven read-only tools.

Relevant Testing-branch commits:
- `4762781b0ed2450e48f0cc2e8d343b0980cf7246` — operational tools module and tests
- `6fe7de21030bbc2f6b62d1b8a84421f103ab6cf7` — authenticated tool dispatch and capability registry
- `e9b3decca41311a9d4ad94d7f17d2e1b6b60d9ae` — capability catalog integration
- `bb2ebcafc96c1bd76487f2825f05c49542bdcdb4` — stream-source response redaction
- `806ee2f570dd1cf60692e8e8f8fd3565d81b8e10` — capability-count test correction
- `b92995f4dbd25e1642d7fc14bd5ef8d525cc6fc4` — complete 14-tool registry assertion

### Isolated Admin AI screen

The richer Admin AI Assistant screen from `feature/cricket-guru-ai-complete-platform` was copied to the Testing branch only (`7114805b467bd5892a2cb3f56d82926a28d8f94d`). It adds persistent conversation history, pending Owner-action review, provider status/health inspection, source-queue operations, playlist import, source probing/review, and clearer AI tool receipts. It does not modify the protected Final Release branch.

An isolated test APK workflow was added at `.github/workflows/build-ai-admin-operator-test.yml` (`ca889fe2599a96a1b423c2e1aebfc650d8d7c2cb`). It builds a distinct test package `com.cricketguru.tv.admin.operator.test` and deliberately sets the API base URL to empty, preventing the test APK from contacting the protected production API or an unverified staging API.

### Other candidate branches reviewed

- `feature/cricket-guru-ai-complete-platform`: its action-approval, sports-provider, source-registry, developer-access and related test files match the active Testing branch or are older versions. Its richer Admin AI screen was the notable UI delta and is now on Testing. Do not wholesale merge the branch.
- `feature/cricket-guru-ai-operator`: provider code/tests match the active branch; source-registry code is older/smaller. Its developer-access implementation contains direct match/channel write paths. Those direct-write paths were not imported because the active implementation requires explicit Owner-approved proposals.
- `ai-agent-zero-cost-dev-2026-12-08`: the active gateway already supports explicitly opted-in free Gemini and Groq providers, and current gateway tests cover free-provider opt-in, server-side keys, and paid-fallback policy. The alternate `match_create` action implementation is superseded by the existing typed `create_match` Owner-action proposal flow. Its separate zero-cost control screen is not wired into the Admin navigation and is not copied as an unnecessary extra panel.
- `feature/cricket-guru-ai-capability-registry` and `integration/cricket-guru-ai-registry-prod-candidate`: older capability-registry work is superseded by the current Owner-authenticated route/tool registry. The historical capability-gap assessment is preserved in `docs/AI_CAPABILITY_GAP_ASSESSMENT.md` with a note that later work supersedes some statements.
- `integration/cricket-guru-ai-prod-candidate`: action approvals, typed tools, provider adapters, and source registry are already present in the active Testing branch; no wholesale merge is needed.
- `feature/cricket-guru-ai-persistent-conversations`: PR #26 already merged; its conversation/SSE work is retained through the merged implementation.
- `automation/cricket-guru-sports-cron-foundation`: its health-heartbeat workflow is already represented in the active autonomous-operations line; it is not a separate sports-discovery worker and must not be described as a 24/7 guarantee.

### CI status and required re-check

- CI run `48314784118` for the first 14-tool integration passed Docker and dependency audit but failed two Python assertions: stream-source output leaked an unexpected `url` field from a mocked row, and the capability test still expected three read-only tools.
- The code and tests were corrected in `bb2ebcafc96c1bd76487f2825f05c49542bdcdb4` and `806ee2f570dd1cf60692e8e8f8fd3565d81b8e10`.
- Latest full server CI run `48316352605` completed successfully: 529 Python tests passed (1 skipped), Docker image build and production Compose validation passed, container smoke/authentication tests passed, OS package vulnerability scan passed, and Python dependency audit passed.
- Isolated Admin AI test APK run `48315337464` completed successfully. The APK package ID `com.cricketguru.tv.admin.operator.test` was verified and the artifact was uploaded. Its API base URL was deliberately empty, so the test APK could not contact Production or an unverified staging backend.
- Credential-shaped text redaction from the zero-cost Gemini candidate was selectively ported to the active provider adapter (`a17277b761d9034127eae9c5e7b436a987452fb6`) and covered by a new test. This is best-effort pattern redaction, not a guarantee that all secrets can be detected; users must still avoid sending confidential data to free-tier providers.

### Release protection

No commit, merge, deployment, APK signing, or configuration change has been made to `release/cricket-guru-v1.0.0-build1`, `backup/cricket-guru-final-2026-12-08`, the protected Viewer/Admin release, or the deployed production backend. The successful Final Release remains the reference baseline.

Branch deletion remains deferred until every unique change has been classified and the latest CI/build checks pass. The current GitHub connector exposes no branch-delete operation; do not claim old branches have been deleted.


### Historical Viewer/build/validation branches compared with the successful Final Release

These branches were compared against `release/cricket-guru-v1.0.0-build1`; no Viewer/Admin release files were changed during this audit:

- `fix/viewer-12h-match-cleanup-sync`: the 12-hour finished-match cleanup in `server/app/main.py` and Viewer finished-match handling in `lib/screens/home_screen.dart` match the Final Release behavior. The release branch already contains the 12-hour policy; no port is required.
- `fix/viewer-fast-startup`: its older CRICFY `lib/main.dart` starts the app before optional push initialization. The Final Release already starts the Cricket Guru app before the unawaited push initialization. The remaining differences are branding/identifiers; no port is required.
- `admin-firebase-build-guard`: its Codemagic workflow is an older CRICFY-namespaced version. The Final Release Codemagic configuration already uses Cricket Guru environment names, Viewer/Admin application IDs, separate signing identities, obfuscation, APK and Viewer AAB outputs, and Firebase configuration checks.
- `fix/android-sdk-setup` and `setup/android-apk-build-workflow`: their CRICFY-era Android SDK/debug APK workflows are superseded by the Cricket Guru-specific build workflow on the Final Release branch.
- `test/viewer-release-size-startup`: historical build/startup test workflow; no new Viewer feature was identified that is absent from the successful Final Release.
- `validation/active-viewers-security-discovery` and `validation/final-admin-viewer-discovery`: historical CRICFY-branded safety documentation. The current Cricket Guru production safety runbook is on the Final Release branch; these old docs are not production code.
- `branding/cricket-guru-name-only`, `main`, and `setup/cricket-guru-independent-app`: historical bases/snapshots; not suitable integration targets for current AI development.

The dependency-update branches are individual Dependabot proposals, not feature branches. They must not be bulk-merged into the successful release or AI Testing branch without current compatibility/security review. They can be closed/removed as obsolete only after checking whether a specific package update is still needed.

### Branch deletion readiness

The code and documentation consolidation described above is on the Testing branch, while the successful Final Release remains unchanged. Branch deletion itself has not been performed. Do not remove any remaining branch until the latest server CI, isolated Admin APK build, and final per-branch unique-change inventory are complete. The GitHub connector available in this session has no branch-delete operation; branch removal must be done from GitHub after this audit is finalized.

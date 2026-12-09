# Cricket Guru — Two-Branch Governance

Status: governance baseline for the two intended long-lived branches. This document does not authorize a production deployment, app/UI change, or release promotion.

## The only two long-lived branches

| Branch | Purpose | Rule |
|---|---|---|
| `ai/cricket-guru-autonomous-sports-operations` | The sole active development and testing line for AI/backend/operations work. | All new development and automated tests happen here. |
| `release/cricket-guru-v1.0.0-build1` | The verified Cricket Guru Final Release baseline. | Treat as protected and immutable except for explicitly approved, tested release promotions. |

Do not develop on `main`, old feature branches, backup branches, or directly on the release branch. The backup branch and manifest remain historical recovery references until the owner explicitly authorizes archival cleanup.

## Promotion direction

`Testing → Release` only. Never merge Release into Testing by overwriting either branch, and never promote Testing wholesale merely because its CI is green.

A promotion must:
1. Identify the exact commit(s) and file paths being promoted.
2. Confirm the changes are necessary and not already present in Release.
3. Confirm all relevant server tests, security checks, and build checks pass on the exact candidate commit.
4. Review the complete diff against Release, including package IDs, signing, API endpoints, Firebase configuration, Codemagic workflows, and deployment settings.
5. Exclude Viewer/Admin UI or runtime changes unless the owner explicitly approves those exact changes.
6. Require explicit owner approval before any Release write, merge, tag, or production deployment.
7. Record the promoted commit SHA, test run IDs, reviewer/approval, and rollback reference.

For now, use selective, minimal promotion of independently verified commits only. Do not create a broad Testing-to-Release merge while the branch histories contain unrelated changes.

## Current topology — checked 2026-12-09

- Testing head: `dc15418e382d9bae13b8f6e4e36c9430970ee7e2` (governance + PR checklist commits included).
- Release head: `8946c4c8aa6393ca72915ddb665af0f0916fbd64`.
- Common ancestor: `0bf4a3ba61e580a34ad6a0e0d559e7b331597827`.
- GitHub compare on 2026-12-09 reports Testing is 265 commits ahead and 1 commit behind Release (diverged).
- Therefore, the two branches are related by ancestry but are NOT currently in a clean fast-forward relationship. A whole-branch merge is not approved.
- The Testing Codemagic Viewer APK/AAB workflow block was aligned to the Release configuration in Testing commit `5c94ae1b938d8c8487a97a25b8cbaccc3f91deec`; this was a configuration edit, not proof that a new Codemagic APK/AAB build passed.
- The repository default branch is still `main`; changing the default branch to Testing is a separate repository-admin setting and has not been done.
- Both intended branches currently report `protected: false` in the branch inventory. The connected GitHub integration cannot read or configure branch-protection rules (403). An owner/admin must enable the rules in GitHub settings.

## Mandatory protection settings

For `release/cricket-guru-v1.0.0-build1`:
- Require pull requests for changes; disallow direct pushes and force pushes.
- Require the relevant successful CI checks before merge.
- Require owner review/approval for every promotion.
- Require branches to be up to date where compatible with the selected promotion workflow.
- Do not enable auto-merge.
- Restrict deletion and force-pushes.

For `ai/cricket-guru-autonomous-sports-operations`:
- Require CI checks on pull requests and pushes.
- No production deployment credentials or production deploy workflow should be triggered by Testing.
- Use isolated test package IDs and a non-production/empty API base for test Admin builds.
- Do not use production signing credentials for test artifacts.

## Open PRs and unresolved work

Do not delete a branch while an open PR references it. As checked 2026-12-09, open PRs include:
- #19 Viewer cold-start optimization — unique Viewer startup behavior; owner decision required; do not merge without explicit approval.
- #20 Viewer APK size/startup testing — draft, test signing only, obsolete CRICFY API URL; do not use as a production build.
- Closed as superseded after consolidation review: #18 branding, #21 independent app identities, #22 zero-cost AI, #27 AI operations tooling, #28 scheduled heartbeat, and #29 autonomous sports operations PR to the obsolete setup base. Closure did not delete source branches, merge code, or modify Release.
- Still open: #19 Viewer cold-start optimization (unique Viewer behavior; owner decision required), #20 Viewer APK size/startup testing (draft, test signing only, obsolete CRICFY API URL), and #13 Viewer/Admin security and discovery validation (review its exact diff before closing).
- Dependabot PRs #1–#11 — review compatibility and CI individually; do not bulk merge or delete.

The full inventory and feature consolidation record is maintained in `docs/AI_BRANCH_AUDIT_2026-12-09.md`.

## Deletion gate

A non-target branch may be removed only after all of the following are true:
- Its unique code, tests, workflows, docs, and configuration have been compared against Testing and Release.
- Any unique useful work has been selectively preserved and validated.
- No open PR, draft PR, workflow, release, deployment, or automation depends on it.
- It is not the protected backup/recovery reference.
- The owner has approved the cleanup.

Do not delete the two target branches, the Final Release backup branch, or any unresolved branch listed above. The current GitHub connection exposes no branch-delete or repository-admin/default-branch/branch-protection write action. Therefore no branch has been deleted and no protection/default-branch setting has been changed. The repository currently has 38 branches; only the two named above are the intended long-lived branches. An owner/admin must complete branch protection, default-branch selection, and deletion of individually cleared branches in GitHub Settings/Branches.

## Non-negotiable product safety

The verified Viewer App, Admin App, Backend/API, production configuration, signing identity, and deployed services remain unchanged by this governance setup. AI/source-discovery candidates remain Pending until rights and owner review are satisfied. No paid provider, new infrastructure cost, production deploy, or app/UI modification is authorized by this document.

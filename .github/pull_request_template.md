## Target branch
- [ ] This PR targets the intended branch and has a clear reason.

## Scope
- [ ] Exact files and commits are listed.
- [ ] No unrelated or duplicate implementation is included.
- [ ] No Viewer/Admin UI or runtime changes are included unless explicitly approved.

## Validation
- [ ] Relevant automated tests pass on this exact head commit.
- [ ] APK/AAB builds are identified as test or production artifacts.
- [ ] API endpoint, package IDs, Firebase, signing, and secrets were checked.
- [ ] Production deployment is not triggered by this PR.

## Release safety (required when targeting release)
- [ ] Exact diff against `release/cricket-guru-v1.0.0-build1` was reviewed.
- [ ] Only the approved, minimal change set is included; no whole-branch merge of the AI Testing line.
- [ ] Test run URLs/IDs and commit SHA are recorded.
- [ ] Explicit owner approval has been obtained for this exact promotion.
- [ ] Rollback commit/reference is recorded.

## Evidence and notes
Describe the change, tests, risks, and rollback plan here.

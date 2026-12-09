> Archived copy of the Final Release backup record from `backup/cricket-guru-final-2026-12-08`. The protected release branch and original backup branch remain unchanged. This document is evidence/reference only; it does not replace the actual source snapshot or signed build artifacts.

# Cricket Guru — Final Release Backup Manifest

Backup date: 2026-12-08

## Source snapshot
- Repository: https://github.com/docsari782-sys/cricfy_tv
- Backup branch: `backup/cricket-guru-final-2026-12-08`
- Release branch: `release/cricket-guru-v1.0.0-build1`
- Source commit: `8946c4c8aa6393ca72915ddb665af0f0916fbd64`
- The backup branch was verified identical to the release branch at the time of backup.

## Build artifacts

### Viewer
- Codemagic build: `6b17bdb8519fdb66d5c59c0f`
- APK: https://api.codemagic.io/artifacts/c643a1b0-32da-4882-9a9c-19fcf23bc24d/73aad5f7-992d-4195-a345-6580b1f489bb/app-release.apk
- AAB: https://api.codemagic.io/artifacts/ecbfd30f-359f-4ddf-b8b8-8bd24b638748/b13be4b7-2b39-4fa9-7a32-15ae604156cb/app-release.aab

### Admin
- Codemagic build: `6b16bf52519fdb66d5c536d7`
- Obfuscated APK: https://api.codemagic.io/artifacts/00c9be13-c5d0-4452-9fec-ffe71bb50eac/e5a9e712-cfaf-43a8-bc8d-9172fd5ef4f5/admin-obfuscated.apk
- Diagnostic APK: https://api.codemagic.io/artifacts/3ab85384-00a7-4a4f-b14b-239b3534871d/2c079f23-2448-4ce2-81d1-172e5fc64f0f/cricket-guru-admin-diagnostic.apk
- Additional APK: https://api.codemagic.io/artifacts/bf2228da-f6a7-4701-95c4-378dd93a4746/47914060-5bcb-446b-9f21-eee6ba96b7d3/app-release.apk

## Operational status
- Viewer, Admin, and Backend/API were confirmed working by the project owner.
- Admin login and Admin → Backend → Viewer match synchronization were tested successfully.
- This manifest is metadata only. It does not contain APK/AAB binaries or signing secrets.
- Binary files still need to be downloaded from the artifact links and stored in a separate secure backup location. An automated download attempt failed because the artifact host could not be resolved from the execution environment.
- Keep the existing Codemagic signing keystores intact. Do not put keystore files, passwords, API tokens, or other secrets in this repository.
- Google Play publication status has not been verified here; do not treat this backup manifest as a Play Store release.

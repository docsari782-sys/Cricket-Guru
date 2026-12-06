# Cricket Guru app separation

Cricket Guru is a new, independent product identity built by preserving the existing CRICKET_GURU Viewer and Admin app behavior and UI. The source code is reused as the baseline; the Android identities, Firebase project configuration, backend origin, database, and signing identities are separate.

## Viewer application

- Entry point: `lib/main.dart`
- Android application ID: `com.cricketguru.tv`
- Launcher label: Cricket Guru
- Opens directly to Home; no Viewer sign-in, sign-up, registration, or password screen.
- Codemagic keystore reference: `cricket_guru_viewer_release_keystore`
- Firebase config variable: `CRICKET_GURU_VIEWER_GOOGLE_SERVICES_JSON` or `CRICKET_GURU_VIEWER_GOOGLE_SERVICES_JSON_BASE64`

## Admin application

- Entry point: `lib/main_admin.dart`
- Android application ID: `com.cricketguru.tv.admin`
- Launcher label: Cricket Guru Admin
- Starts at the existing Admin authentication screen.
- Codemagic keystore reference: `cricket_guru_admin_release_keystore`
- Firebase config variable: `CRICKET_GURU_ADMIN_GOOGLE_SERVICES_JSON` or `CRICKET_GURU_ADMIN_GOOGLE_SERVICES_JSON_BASE64`

## Independent services

Both apps connect to the Cricket Guru backend, not the previous app production backend. Configure `CRICKET_GURU_API_BASE_URL` in Codemagic for both workflows and use a dedicated Cricket Guru deployment with its own database and server secrets. Do not point this variable at the old CRICKET_GURU API.

Create a separate Firebase project for Cricket Guru and register both Android package IDs in that project. Supply the matching Android `google-services.json` for each app separately. Do not reuse the old CRICKET_GURU Firebase configuration.

## Signing and installation safety

Generate two new Android release keystores, one for Viewer and one for Admin. Upload them to Codemagic under the exact references above and keep encrypted offline backups of each keystore, alias, and passwords. Never commit signing material to Git or paste passwords into chat.

These new package IDs and signing certificates identify new Android apps. They install separately from previous app and do not replace or update it. Do not uninstall the old app to install Cricket Guru.

## Content and behavior preservation

Keep the legacy app's UI, navigation, player/streaming behavior, matches, channels, categories, favorites, announcements, and Admin capabilities unchanged unless a compatibility fix is required and explicitly reviewed. Viewer access remains login-free; only the separate Admin app uses authorized authentication.

## Deployment instructions

See [docs/CRICKET_GURU_DEPLOYMENT.md](CRICKET_GURU_DEPLOYMENT.md) for the separate Docker backend/database, Firebase, Codemagic signing, and production validation runbook.

## Go-live gates

Do not publish or distribute a production build until:
- The dedicated Cricket Guru backend is deployed over HTTPS with a separate database and secrets.
- A separate Firebase project has both package IDs registered and both app configs validated.
- Both new release keystores are configured and their SHA-256 fingerprints recorded privately.
- Viewer and Admin release builds pass CI and install alongside the previous apps.
- Remote content updates work without reinstalling the APK.
- Cold-start, playback, notifications (if enabled), and Admin authentication are tested on real devices.

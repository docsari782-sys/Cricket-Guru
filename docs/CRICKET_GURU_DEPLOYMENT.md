# Cricket Guru deployment runbook

This runbook provisions a separate Cricket Guru deployment from this repository. It must not reuse the legacy CRICKET_GURU Render service, database, Redis volume, Firebase project, Android signing keys, or secrets.

## 1. Backend and database

The backend source is the existing `server/` application, deployed as a separate instance. The production Compose file now has the project name `cricket-guru`, dedicated named volumes (`cricket_guru_database`, `cricket_guru_backups`, `cricket_guru_redis_data`), and a separate SQLite database at `/data/cricket_guru.sqlite3`.

On a dedicated Linux Docker host:

```bash
git clone https://github.com/docsari782-sys/cricket_guru_tv.git
cd cricket_guru_tv
git checkout setup/cricket-guru-independent-app
cp .env.cricket-guru.example .env
```

Edit the private `.env` file on the host. Generate unique secrets for this deployment; never reuse CRICKET_GURU values:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"   # admin token
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
python3 -c "import secrets; print(secrets.token_urlsafe(48))"   # Redis password
```

Set at minimum `CRICKET_GURU_ADMIN_TOKEN`, `CRICKET_GURU_CONFIG_ENCRYPTION_KEY`, `REDIS_PASSWORD`, and `CRICKET_GURU_PUBLIC_BASE_URL` to the new Cricket Guru HTTPS origin. Keep Telegram, discovery and off-site backup integrations disabled until separately configured. Protect `.env` with owner-only permissions:

```bash
chmod 600 .env
docker compose -f docker-compose.production.yml up -d --build
docker compose -f docker-compose.production.yml ps
```

Place a TLS reverse proxy (for example, Caddy or Nginx) in front of the API and expose only HTTPS publicly. The Compose API port binds to localhost by default. Verify `https://YOUR-CRICKET-GURU-DOMAIN/health` before configuring the apps. Keep the host, Docker volumes and backups dedicated to Cricket Guru. Do not deploy this Compose project in the old CRICKET_GURU host/project directory.

The backend currently retains `CRICKET_GURU_*` environment variable names internally for compatibility. This does not mean it should share CRICKET_GURU secrets or data. The independent Compose project, database file, Redis and backup volumes isolate this deployment.

## 2. Firebase

Create a new Firebase project named Cricket Guru. In that project register both Android apps:

- Viewer: `com.cricketguru.tv`
- Admin: `com.cricketguru.tv.admin`

Download the matching `google-services.json` for each registered Android app. Configure Codemagic environment group `cricket_guru_firebase` with:

- `CRICKET_GURU_VIEWER_GOOGLE_SERVICES_JSON` (Viewer file contents) or `CRICKET_GURU_VIEWER_GOOGLE_SERVICES_JSON_BASE64`
- `CRICKET_GURU_ADMIN_GOOGLE_SERVICES_JSON` (Admin file contents) or `CRICKET_GURU_ADMIN_GOOGLE_SERVICES_JSON_BASE64`

Use the correct file for each app. Never upload legacy CRICKET_GURU Firebase configuration. Enable Firebase Authentication providers required by the existing Admin login flow, and configure FCM only if push notifications are to be used.

### Firebase Admin verification secrets

The Admin API verifies Firebase ID tokens against the single owner UID. On the dedicated Cricket Guru backend, set:

- `CRICKET_GURU_OWNER_FIREBASE_UID`: the Firebase Authentication UID of the authorized owner account.
- Exactly one of `CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_JSON` (the complete service-account JSON) or `CRICKET_GURU_FIREBASE_SERVICE_ACCOUNT_JSON_BASE64` (base64 of that JSON).

Store these as private backend environment secrets, never in Git, Codemagic app variables, Flutter assets, or client APKs. The backend accepts either secret format and constructs Firebase Admin credentials in memory without writing the JSON to disk. Managed runtimes with Application Default Credentials may omit both service-account variables. Also set a unique `CRICKET_GURU_OWNER_TOKEN` (or the required `CRICKET_GURU_ADMIN_TOKEN` fallback); the Admin app's existing flow uses Firebase authentication plus this separate server owner credential. Never put the server owner token in the Viewer app.

## 3. Codemagic signing and API configuration

Create two new Android release keystores. Keep them separate and back them up securely. Upload them to Codemagic Code Signing identities with these exact names:

- Viewer: `cricket_guru_viewer_release_keystore`
- Admin: `cricket_guru_admin_release_keystore`

Configure `CRICKET_GURU_API_BASE_URL` in the `cricket_guru_firebase` environment group to the independent HTTPS backend origin. Codemagic passes this value to the existing Dart API client at build time. Do not put the Admin token in the app; Admin authentication remains Firebase-based and server authorization must validate Firebase ID tokens.

## 4. Release and validation gates

- Confirm `/health` responds from the independent HTTPS origin.
- Confirm the database and Redis volumes have Cricket Guru names and contain no legacy CRICKET_GURU data.
- Build Viewer and Admin release APKs in Codemagic with the two new keystores.
- Verify APK package IDs using Android build output or `aapt dump badging`.
- Install both alongside the legacy CRICKET_GURU apps; do not uninstall CRICKET_GURU.
- Confirm Viewer opens directly to Home without login and Admin starts at its existing authorized login screen.
- Test matches, channels, player/stream playback, favorites, announcements, remote config, notifications, Admin operations, and content updates.
- Measure cold start on a physical Android device using release APKs. A debug build is not a valid startup benchmark.
- Do not publish until UI parity, backend isolation, Firebase registration, signing fingerprints, and all device tests pass.

## Current automation limits

GitHub Actions builds debug APKs and per-ABI Release test APKs with non-production test signing, and verifies the package IDs before publishing the Release test artifacts. The test workflows deliberately leave the Cricket Guru API origin empty so test APKs cannot accidentally contact the legacy CRICKET_GURU backend. Production release signing and Firebase configuration are handled by Codemagic after the owner configures the external accounts and secrets.

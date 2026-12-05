# CRICFY TV app separation

The repository builds two Android applications from the same Flutter codebase and uses the same CRICFY backend.

## Viewer application

- Entry point: `lib/main.dart`
- Codemagic workflow: `cricfy-tv-android`
- Verified existing Android application ID from the previously built Viewer APK: `com.example.cricfy_tv`. Although it uses the generic `com.example` prefix, preserve it exactly for upgrade compatibility; do not rename it.
- The public Player screen does not expose the Owner login entry point.

## Owner administration application

- Entry point: `lib/main_admin.dart`
- Codemagic workflow: `cricfy-tv-admin-android`
- Android application ID: `com.cricfy.tv.admin`
- Starts at the Owner Login screen and opens the existing Main Admin Panel after server-side Owner authentication.

## Shared architecture

Both APKs use the same API base URL and backend services. Match, channel, stream-source, automation, and analytics data remain server-side and shared. The Admin APK does not create a second backend or database.

## Build and configuration notes

- Select the required workflow in Codemagic; the Admin workflow builds with `-t lib/main_admin.dart`.
- Set `CRICFY_API_BASE_URL` in the Codemagic environment for both workflows. The build now fails early if it is missing; configure the production HTTPS API base URL before starting a build.
- The Admin app uses a distinct Android application ID so it can be installed alongside the Viewer app.
- The Viewer Codemagic workflow now sets `CRICFY_USER_APPLICATION_ID=com.example.cricfy_tv` from the APK identity already inspected. The workflow applies and validates this exact value and refuses to reuse the Admin ID. Despite the generic-looking prefix, do not replace it with a cleaner ID: Android upgrade compatibility depends on preserving the original application ID.
- Firebase Android configuration for the Admin package must be registered separately before enabling Firebase services in that APK. Do not reuse the Viewer `google-services.json`. Supply the Admin package's JSON using `CRICFY_ADMIN_GOOGLE_SERVICES_JSON` or `CRICFY_ADMIN_GOOGLE_SERVICES_JSON_BASE64`; the Viewer workflow uses `CRICFY_GOOGLE_SERVICES_JSON` or `CRICFY_GOOGLE_SERVICES_JSON_BASE64`.
- Each workflow now expects a separate Codemagic Android keystore reference: `cricfy_tv_user_release_keystore` for Viewer and `cricfy_tv_admin_release_keystore` for Admin. Upload each keystore under Codemagic Team settings → codemagic.yaml settings → Code signing identities → Android keystores, and use the exact reference name.
- Codemagic injects the keystore values as `CM_KEYSTORE_PATH`, `CM_KEYSTORE_PASSWORD`, `CM_KEY_ALIAS`, and `CM_KEY_PASSWORD`; the workflow connects them to the generated Gradle release signing configuration and stops if any value is missing.
- Use the previously used Viewer release keystore for `cricfy_tv_user_release_keystore`; do not generate a replacement Viewer key until its certificate is proven compatible with the old APK. A separate new keystore is appropriate for the new Admin app. Keep encrypted offline backups of keystores and their passwords/aliases. Never commit keystores, passwords, or key properties to Git.
- The keystore upload and reference creation are account-owner actions in Codemagic; they cannot be completed from this repository. The Viewer workflow now prints the configured keystore certificate SHA-256 fingerprint and blocks release unless `CRICFY_EXPECTED_VIEWER_CERT_SHA256` is set to the old APK's verified fingerprint and matches exactly. The Admin workflow prints its certificate fingerprint for record-keeping.
- No production APK is claimed until Codemagic successfully builds each workflow and both APKs are installed and tested on Android.


## Existing Viewer signing-key compatibility

The Viewer application ID has been identified, but this alone does not prove that a new APK can update the installed app. Android also requires the new APK to be signed with a compatible signing certificate. The Viewer build now fails closed unless `CRICFY_EXPECTED_VIEWER_CERT_SHA256` contains the exact SHA-256 certificate fingerprint extracted from the old APK and it matches the configured Codemagic Viewer keystore. The workflow prints the configured fingerprint in its build log without printing passwords. Do not set the expected fingerprint based on guesswork. If the old APK fingerprint is not available, do not release the Viewer APK.

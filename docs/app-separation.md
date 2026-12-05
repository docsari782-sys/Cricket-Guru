# CRICFY TV app separation

The repository builds two Android applications from the same Flutter codebase and uses the same CRICFY backend.

## Viewer application

- Entry point: `lib/main.dart`
- Codemagic workflow: `cricfy-tv-android`
- Existing Android application ID is intentionally left unchanged to avoid breaking existing installations and upgrade compatibility.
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
- Before a Viewer release build, set `CRICFY_USER_APPLICATION_ID` in the Viewer Codemagic workflow to the exact application ID used by the existing Viewer app. The workflow applies and validates this value; it refuses the generic `com.example` identity and refuses to reuse the Admin ID. Do not guess or change an already-published app ID, because Android upgrade compatibility depends on it.
- Firebase Android configuration for the Admin package must be registered separately before enabling Firebase services in that APK. Do not reuse the Viewer `google-services.json`. Supply the Admin package's JSON using `CRICFY_ADMIN_GOOGLE_SERVICES_JSON` or `CRICFY_ADMIN_GOOGLE_SERVICES_JSON_BASE64`; the Viewer workflow uses `CRICFY_GOOGLE_SERVICES_JSON` or `CRICFY_GOOGLE_SERVICES_JSON_BASE64`.
- Each workflow now expects a separate Codemagic Android keystore reference: `cricfy_tv_user_release_keystore` for Viewer and `cricfy_tv_admin_release_keystore` for Admin. Upload each keystore under Codemagic Team settings → codemagic.yaml settings → Code signing identities → Android keystores, and use the exact reference name.
- Codemagic injects the keystore values as `CM_KEYSTORE_PATH`, `CM_KEYSTORE_PASSWORD`, `CM_KEY_ALIAS`, and `CM_KEY_PASSWORD`; the workflow connects them to the generated Gradle release signing configuration and stops if any value is missing.
- Generate and upload a separate release keystore for each app. Keep an encrypted offline backup of each original keystore and its passwords/alias. Losing a signing key can prevent future updates from being installed over the existing app. Never commit keystores, passwords, or key properties to Git.
- The keystore upload and reference creation are account-owner actions in Codemagic; they cannot be completed from this repository.
- No production APK is claimed until Codemagic successfully builds each workflow and both APKs are installed and tested on Android.

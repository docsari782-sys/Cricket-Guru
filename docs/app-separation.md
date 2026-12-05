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
- The Viewer signing identity is intentionally being reset. In Codemagic, replace the keystore currently attached to the exact reference `cricfy_tv_user_release_keystore` with a newly generated Android release keystore; keep the reference name unchanged so the workflow continues to resolve it. Do not reuse the previous Viewer keystore or its fingerprint. The Admin keystore reference `cricfy_tv_admin_release_keystore` remains separate and is not changed by this reset.
- This new Viewer certificate cannot update an app installed with the previous signing certificate. Before installing the first APK built with the new key, uninstall the old Viewer app; this removes its local app data, so back up anything important first. Keep the application ID `com.example.cricfy_tv` unchanged. The workflow reports the new certificate SHA-256 fingerprint for secure record-keeping and no longer checks the old APK fingerprint or requires `CRICFY_EXPECTED_VIEWER_CERT_SHA256`.
- Keystore replacement and reference management are account-owner actions in Codemagic and cannot be completed from this repository. Keep encrypted offline backups of the new keystore and its passwords/alias. Never commit keystores, passwords, or key properties to Git.
- The Admin workflow prints its certificate fingerprint for record-keeping.
- No production APK is claimed until Codemagic successfully builds each workflow and both APKs are installed and tested on Android.


## Existing Viewer signing-key compatibility

The Viewer application ID remains `com.example.cricfy_tv`, but the release signing certificate is deliberately being replaced. Android will reject the new APK as an in-place update over an installation signed with the old key. Uninstall the old Viewer app before installing the new release, accepting that local app data will be erased. Codemagic must have the new keystore attached to `cricfy_tv_user_release_keystore`; the workflow reports its SHA-256 fingerprint but does not compare it with the old certificate.

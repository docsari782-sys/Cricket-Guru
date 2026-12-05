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
- Set `CRICFY_API_BASE_URL` in the Codemagic environment for both workflows. Without it, the build may succeed but server-backed screens cannot connect to the production API.
- The Admin app uses a distinct Android application ID so it can be installed alongside the Viewer app.
- Firebase Android configuration for the Admin package must be registered separately before enabling Firebase services in that APK. Do not reuse a Viewer `google-services.json` if its package name does not match `com.cricfy.tv.admin`.
- No production APK is claimed until Codemagic successfully builds each workflow and both APKs are installed and tested on Android.

# OpenRailsNSW Android

The Android client is a native Kotlin app built with Android Views and MapLibre Native. It does not embed the website in a WebView and does not request phone location.

## Features

- Interactive OpenStreetMap-based map with line-coloured, run-number train markers.
- Live Sydney Trains positions loaded from the OpenRailsNSW `/api/vehicles` endpoint.
- Native train list with search across run number, route, destination, stop, set and vehicle ID.
- Tap a marker or list item to see service details and centre the map on that train.
- Manual refresh, automatic refresh every 15 seconds, and a collapsible train list.
- OSM Standard, Light, Dark and Railway infrastructure map styles, with toggleable depot, freight route, crossing, station and railfan-spot layers.
- Freight filtering, speed and stale-timeout details, estimated station/depot passes, and a seven-day train-history playback slider.
- Long-press to submit a community railfan viewpoint; tap stations for arrivals, accessibility, amenities and trackwork alerts.
- Favourite-set banner and optional local notifications while the app is active; opt-in token sync for favourites, bookmarks, spots and theme settings.
- Retrofit and Moshi handle the vehicle API; coroutine polling is cancelled in the background and resumes with the map.
- Configurable HTTPS API server, with no TfNSW credential embedded in the APK.
- OpenStreetMap attribution is visible in the app.

**Application ID / Kotlin namespace:** `com.opencityrail`.

## Build and run

1. Install Android Studio with JDK 17 and Android SDK Platform 36.
2. Open the `OpenRailsNSW` directory in Android Studio and allow Gradle sync to finish.
3. Run the `app` configuration on an emulator or Android phone.

From a terminal, build a debug APK with `./gradlew :app:assembleDebug` (Windows: `gradlew.bat :app:assembleDebug`). The APK is written to `app/build/outputs/apk/debug/`.

## Automated Android releases

The **Android release** GitHub Actions workflow publishes a signed APK to GitHub Releases after every commit to `main`. It can also be started manually from the Actions tab with **Run workflow**.

To publish APKs that can update an existing installation, configure all four repository Actions secrets using one persistent Android signing keystore:

- `ANDROID_KEYSTORE_BASE64`: the keystore file encoded as base64.
- `ANDROID_KEYSTORE_PASSWORD`: the keystore password.
- `ANDROID_KEY_ALIAS`: the signing key alias.
- `ANDROID_KEY_PASSWORD`: the signing key password.

Keep the keystore and passwords safe; every future APK must use the same signing key to install as an update over a prior release. The first signed release cannot update an existing debug-signed APK, so uninstall the debug build before installing that release. Each automated release gets a higher Android version code and a unique GitHub release tag.

If none of the signing secrets are configured, the workflow still creates a release with a debug-signed APK. This APK can be installed, but Android may require uninstalling an existing build before installing it. A partially configured set of signing secrets causes the workflow to fail rather than silently switching signatures. Manual runs support optional release notes.

For example, create a signing key with `keytool -genkeypair -v -keystore android-release-key.jks -alias android-release -keyalg RSA -keysize 2048 -validity 10000`, then encode the keystore for the `ANDROID_KEYSTORE_BASE64` secret with `base64 -w 0 android-release-key.jks`. Add all four values under the repository's **Settings → Secrets and variables → Actions**. Do not commit the keystore or passwords.

The app's default API server is the project website. If that server is not reachable from your device (for example, it is only available on a private network), open the gear menu in the app and enter another OpenRailsNSW server URL. The server must use HTTPS and expose `/api/vehicles`.

To set a server for local builds instead, add this property to the Android project's existing `local.properties` file without removing its `sdk.dir` entry:

```properties
OPENRAILS_API_BASE_URL=https://your-openrails-server.example
```

`local.properties` is excluded from version control. The API server must be reachable over the device's network. The app does not ship a TfNSW API key or make direct authenticated TfNSW requests.

## Map and data usage

The Android app consumes the same enriched vehicle endpoint as the website; see the top-level [`API.md`](../API.md) for the response schema. Position and route details depend on the server's GTFS-Realtime and timetable feeds.

The app also uses `/api/corridors`, `/api/stations`, `/api/history/train/<run>`, `/api/spots` and `/api/sync`. Deploy the updated Flask backend to enable these features. Crossing markers require an operator-supplied GeoJSON inventory; the sample depot polygons and freight route are approximate. Favourite notifications are local and only evaluated while the app is active.

The base map uses OpenStreetMap's public raster tiles. Attribution remains visible in-app. Do not bulk-download or prefetch tiles; select a suitable tile provider or host tiles for a widely distributed release and follow its terms.

## Troubleshooting

- **Cannot connect to server:** check device connectivity, open the gear menu, and verify the HTTPS server URL.
- **HTTP error:** check that the server is online and `/api/vehicles` is available.
- **No train markers:** confirm the endpoint returns vehicle positions and inspect Android Studio Logcat.
- **Blank map:** check network access and MapLibre errors in Logcat.

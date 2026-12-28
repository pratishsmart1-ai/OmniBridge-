# DroidDesk

> Your phone and Windows PC, connected over USB or a local Wi-Fi network.

DroidDesk is a Windows desktop app for connecting to Android over USB, ADB
Wireless Debugging, or the native Android companion app. Companion connections
use a TLS WebSocket listener bound to an active private IPv4 interface.

## Features

- USB and Wi-Fi connection modes
- Native Kotlin Android companion app with local network discovery and manual IP entry
- Pinned TLS WebSocket connection, short-lived pairing codes, and saved auth tokens
- Local ADB TLS service discovery, secure pairing, and manual private IPv4 entry
- Android screen mirroring and Windows-to-Android screen sharing
- Two-way file transfer and opt-in clipboard synchronization
- Optional remote input in both directions; Android Accessibility is required for
  Windows-to-Android control
- Connection state, Wi-Fi address, latency, transfer speed, and reconnect controls
- Device details, screenshots, settings, and activity log

ADB Wi-Fi features require Android 11 or later with Wireless Debugging available.
The companion app supports Android 8.0 (API 26) and later.

## Security and network requirements

- Keep both devices on the same trusted private network.
- The companion listener binds to a private IPv4 interface and rejects peers
  outside that interface's subnet; it never binds to all interfaces or a public
  address. Windows Firewall may ask to allow DroidDesk on a private network.
- The Android app pins the desktop's self-signed TLS certificate. Compare the
  full SHA-256 fingerprint in both apps before pairing; do not accept a mismatch.
- Pairing codes expire after five minutes and are not saved. The persistent
  desktop certificate and token hashes live in the per-user DroidDesk data
  directory; Android stores the paired token encrypted with Android Keystore.
- Android-to-Windows files are saved under the per-user `DroidDesk\Received`
  folder. Files sent to Android are kept in its private app storage and can be
  opened or shared from **View received files**.
- Clipboard sync, PC screen sharing, and each remote-control direction require
  explicit consent in their respective apps. Windows-to-Android control also
  requires the user to enable DroidDesk in Android Accessibility settings.
- ADB and scrcpy remain available and do not use the companion server.

USB remains available in **USB Connection** mode and does not require Wi-Fi
pairing.

## Dependencies

- Python 3.12+
- `PySide6>=6.7.0`
- `cryptography>=44.0.0`
- `pytest>=8.0.0` (for tests)
- Android Platform Tools (`adb.exe`)
- `scrcpy` (for screen mirroring and remote input)

## Install

```powershell
python -m pip install -r requirements.txt
winget install Google.PlatformTools
winget install Genymobile.scrcpy
```

If ADB or scrcpy is not on `PATH`, set the executable paths in DroidDesk
**Settings**.

## Build the Android app

Open the `android` directory in Android Studio, allow Gradle to sync, and build
or install the `app` configuration. The project targets Android SDK 35 and
requires JDK 17.

## Run

```powershell
python main.py
```

## Connect with the Android companion app

1. Connect the PC and Android phone to the same private Wi-Fi network.
2. In DroidDesk **Home**, select **Wi-Fi Connection** and start the
   **DroidDesk Android Companion** server.
3. Install and open the Android app. Select **Discover Windows PC** or enter the
   Windows private IP and port shown by DroidDesk.
4. Copy the desktop's full TLS SHA-256 fingerprint into the Android app.
   Verify it matches exactly, then select **Connect / Reconnect**.
5. Enter the six-digit code displayed by DroidDesk within five minutes and select
   **Pair this phone**. The token is stored by Android Keystore for reconnects.
6. Use the app's file, clipboard, screen-sharing, and remote-control actions.
   Screen capture prompts for Android's system permission; PC control prompts
   for Android Accessibility permission. Permissions default to off.

## Connect with ADB Wireless Debugging

1. On Android, open **Developer options → Wireless debugging**.
2. In DroidDesk **Home**, use the **ADB Wireless Debugging** panel and select
   **Discover**.
3. Pair with the Android-displayed pairing endpoint/code, then discover and
   connect to Android's current connection endpoint.
4. Use **Desktop** for scrcpy and **File Transfer** for ADB transfers.

Pairing and connection use separate Android-assigned ports. Pairing does not
automatically connect the device. Use the current connection port shown by
Wireless Debugging; do not use the legacy `adb tcpip 5555` mode.

## Tests

```powershell
python -m pytest -v
```

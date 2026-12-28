# DroidDesk

> Your phone and Windows PC, connected over USB or a local Wi-Fi network.

DroidDesk is a Windows desktop app for working with a real Android device. USB
connections use ADB. Wi-Fi connections use Android Wireless Debugging and ADB's
TLS pairing; DroidDesk does not start a public-facing control server.

## Features

- USB and Android Wireless Debugging connection modes
- Local ADB TLS service discovery, secure pairing, and manual private IPv4 entry
- Android screen mirroring and Windows-to-Android control through scrcpy
- Two-way file transfer through ADB
- Clipboard synchronization through scrcpy
- Connection state, Wi-Fi address, ADB round-trip latency, transfer progress/speed,
  and reconnect controls
- Device details, screenshots, settings, and activity log

Wi-Fi features require Android 11 or later with Wireless Debugging available.
Pairing and connection ports are assigned by Android and can change; do not
assume they are both `5555`.

### Not included

This repository has no Android companion app. As a result, Windows-screen sharing
to Android and Android-to-Windows remote input are not supported by this
ADB-based implementation. A Kotlin companion app and a separate authenticated
communication protocol would be needed for those directions. DroidDesk does not
show controls for those unavailable features.

## Security and network requirements

- Keep the Windows PC and phone on the same trusted local network.
- Enter only a private IPv4 address. Public, loopback, multicast, and invalid
  addresses are rejected.
- On Android, enable **Developer options → Wireless debugging** and approve
  pairing on the phone. ADB Wireless Debugging supplies TLS transport and pairing;
  DroidDesk does not save the pairing code.
- Disabling Wireless Debugging or changing networks may disconnect the phone.
  Switch to Wi-Fi mode and choose **Connect / Reconnect** to reconnect.
- ADB and scrcpy run on the Windows PC. The app does not create a listening
  WebSocket or file-transfer server.

USB remains available in **USB Connection** mode and does not require Wi-Fi
pairing.

## Dependencies

- Python 3.12+
- `PySide6>=6.7.0`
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

## Run

```powershell
python main.py
```

## Connect over Wi-Fi

1. Connect the phone and PC to the same private Wi-Fi network.
2. On Android, open **Developer options → Wireless debugging**.
3. In DroidDesk **Home**, choose **Wi-Fi Connection** and select **Discover**.
4. On Android, choose **Pair device with pairing code**. Select the discovered
   **Pairing** endpoint (or enter its private IP and pairing port), enter the
   displayed six-digit code in DroidDesk, and select **Pair**. Approve any
   confirmation shown by Android.
5. Discover again if needed, select the **Connect** endpoint to fill in Android's
   current connection port, and select **Connect / Reconnect**. You can also enter
   the private IP and connection port manually.
6. Once connected, use **Desktop** for scrcpy and **File Transfer** for uploads
   and downloads. Clipboard sync is provided by scrcpy while mirroring.

Pairing and connection use separate Android-assigned ports. Pairing does not
automatically connect the device. Use the current connection port shown by
Wireless Debugging; do not use the legacy `adb tcpip 5555` mode.

## Tests

```powershell
python -m pytest -v
```

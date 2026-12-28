<<<<<<< HEAD
# DroidDesk

> **Your Phone. Your Laptop. One Computer.**

DroidDesk is a Windows desktop dashboard for using your Android phone from your laptop over a USB cable. It uses your real phone — it is **not** an emulator.

## Current Status: Phase 1 (Foundation)

Implemented in Phase 1:
- PySide6 dark-themed dashboard (Home and Settings pages)
- Automatic ADB and scrcpy detection (system `PATH`, common Windows folders, and custom paths)
- Background `QThread` device monitoring (never blocks the UI thread)
- Multi-device selector when more than one phone is attached
- Clear connection states: `No device`, `Device detected`, `Authorization required`, `Connecting`, `Connected`, `Disconnected`, `Error` (`Streaming` state reserved for Phase 2)
- Real device details from ADB: model, manufacturer, Android version, API level, battery level and charging state
- Live Recent Activity log and rotating log file in `%APPDATA%\DroidDesk\logs\droiddesk.log`
- Persistent settings in `%APPDATA%\DroidDesk\settings.json` with Restore Defaults

Not yet built (hidden from the UI until implemented):
- Phase 2: scrcpy screen streaming, audio, fullscreen, reconnect
- Phase 3: input controls, clipboard, screenshot, rotation
- Phase 4: file manager and app launcher
- Phase 5+: gaming mode, touch mapping, tethering guide, virtual display

## Dependencies

- Python 3.12+
- `PySide6>=6.7.0`
- `pytest>=8.0.0` (for tests)
- Android Platform Tools (`adb.exe`)
- `scrcpy` (needed starting in Phase 2)

## Install

```powershell
# 1. Install Python dependencies
python -m pip install -r requirements.txt

# 2. Install ADB (Android Platform Tools) and scrcpy via winget (recommended on Windows 11)
winget install Google.PlatformTools
winget install Genymobile.scrcpy
```

If you prefer not to add them to `PATH`, download the official zips, extract them, and set the full paths to `adb.exe` and `scrcpy.exe` inside DroidDesk **Settings**.

## Run

```powershell
python main.py
```

## Run Automated Tests

```powershell
python -m pytest -v
```
=======
# OmniBridge-
Connect your Android phone to Windows with USB and Wi-Fi. Features include screen mirroring, remote control, file transfer, and seamless device integration.
>>>>>>> origin/main

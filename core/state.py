"""Pure connection-state resolution helpers (no Qt dependency)."""

from __future__ import annotations

from core.models import ConnectionState, DeviceRecord, ToolStatus


def select_device(
    devices: list[DeviceRecord],
    preferred_serial: str | None,
) -> DeviceRecord | None:
    """Pick the preferred device if present, otherwise prefer an authorized device or first."""
    if not devices:
        return None
    if preferred_serial:
        for dev in devices:
            if dev.serial == preferred_serial:
                return dev
    for dev in devices:
        if dev.adb_state == "device":
            return dev
    return devices[0]


def build_state_copy(
    adb_status: ToolStatus,
    scrcpy_status: ToolStatus,
    devices: list[DeviceRecord],
    selected: DeviceRecord | None,
    was_connected: bool,
    adb_error: str | None = None,
    connection_mode: str = "usb",
) -> tuple[ConnectionState, str, str, str, str | None]:
    """Derive (state, headline, message, next_step, error_code) from current probe results."""
    mode_label = "Wi-Fi" if connection_mode == "wifi" else "USB"
    if not adb_status.found:
        return (
            ConnectionState.ERROR,
            "ADB not found",
            adb_status.error or "Android Platform Tools (ADB) is required to detect your phone.",
            "Install Android Platform Tools and add it to PATH, or set a custom adb.exe path in Settings.",
            "adb_missing",
        )

    if adb_error:
        return (
            ConnectionState.ERROR,
            "Could not query ADB",
            adb_error,
            f"Check the {mode_label} connection and verify ADB is working, then click Refresh.",
            "adb_query_failed",
        )

    if not devices:
        if was_connected:
            return (
                ConnectionState.DISCONNECTED,
                "Phone disconnected",
                f"The {mode_label} connection to your phone was lost.",
                (
                    "Reconnect the phone to the same network, then use Reconnect."
                    if connection_mode == "wifi"
                    else "Reconnect your phone with a USB data cable. DroidDesk will detect it automatically."
                ),
                "disconnected",
            )
        return (
            ConnectionState.NO_DEVICE,
            "No phone detected",
            (
                "No paired Android phone is connected through Wireless Debugging."
                if connection_mode == "wifi"
                else "Connect your Android phone to this laptop with a USB cable that supports data transfer."
            ),
            (
                "Pair the phone in Developer options > Wireless debugging, or enter its private IP and ports."
                if connection_mode == "wifi"
                else "Enable Developer options and USB debugging on your phone, then plug it in."
            ),
            "no_device",
        )

    assert selected is not None
    adb_state = selected.adb_state

    if adb_state == "unauthorized":
        return (
            ConnectionState.AUTHORIZATION_REQUIRED,
            "Authorization required",
            f"Your phone ({selected.display_name}) is detected, but ADB access is not authorized yet.",
            (
                "Complete the Wireless Debugging pairing prompt on Android."
                if connection_mode == "wifi"
                else "Unlock your phone and tap Allow on the 'Allow USB debugging?' prompt (check 'Always allow from this computer')."
            ),
            "unauthorized",
        )

    if adb_state == "offline":
        return (
            ConnectionState.ERROR,
            "Device is offline",
            f"ADB sees {selected.display_name}, but the connection is offline.",
            (
                "Reconnect the phone to the same network, then use Reconnect."
                if connection_mode == "wifi"
                else "Unplug and reconnect the USB cable, try a different USB port, or toggle USB debugging off and back on."
            ),
            "device_offline",
        )

    if adb_state == "device":
        if not scrcpy_status.found:
            return (
                ConnectionState.CONNECTED,
                f"Connected to {selected.display_name}",
                "ADB connection is ready and phone details are available. scrcpy is not installed yet.",
                "Install scrcpy or set its path in Settings before starting Desktop Mode.",
                "scrcpy_missing",
            )
        return (
            ConnectionState.CONNECTED,
            f"Connected to {selected.display_name}",
            "Your phone is connected and ready.",
            f"Open the Desktop page to start mirroring your phone over {mode_label}.",
            None,
        )

    return (
        ConnectionState.DEVICE_DETECTED,
        f"Device detected ({adb_state})",
        f"ADB detected {selected.serial} in '{adb_state}' mode.",
        "Boot your phone into normal Android mode with USB debugging enabled.",
        f"adb_state_{adb_state}",
    )

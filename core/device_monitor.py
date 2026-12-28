"""Background device monitoring thread using QThread."""

from __future__ import annotations

import logging
import threading
import time

from PySide6.QtCore import QThread, Signal

from core.adb import (
    detect_adb,
    detect_scrcpy,
    fetch_battery,
    fetch_device_details,
    list_devices,
)
from core.models import (
    ActivityEvent,
    ConnectionState,
    DeviceRecord,
    MonitorSnapshot,
    ToolStatus,
)
from core.state import build_state_copy, select_device
from core.wifi_adb import is_wifi_adb_serial, measure_adb_latency_ms

logger = logging.getLogger(__name__)

BATTERY_REFRESH_S = 30.0
LATENCY_REFRESH_S = 5.0


class DeviceMonitor(QThread):
    """Continuously monitors ADB, scrcpy, and connected Android devices off the UI thread."""

    snapshot_updated = Signal(object)  # MonitorSnapshot
    activity_logged = Signal(object)  # ActivityEvent

    def __init__(
        self,
        adb_path: str | None = None,
        scrcpy_path: str | None = None,
        poll_interval_ms: int = 2000,
        preferred_serial: str | None = None,
        parent=None,
        connection_mode: str = "usb",
    ) -> None:
        super().__init__(parent)
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()

        self._adb_path = adb_path
        self._scrcpy_path = scrcpy_path
        self._poll_interval_s = max(1.0, poll_interval_ms / 1000.0)
        self._preferred_serial = preferred_serial
        self._connection_mode = connection_mode if connection_mode in {"usb", "wifi"} else "usb"

        self._last_state: ConnectionState | None = None
        self._last_error_code: str | None = None
        self._last_device_serial: str | None = None
        self._had_connected_device = False
        self._force_tool_recheck = True

        # Details of the connected phone, so fixed properties are read only once.
        self._details: DeviceRecord | None = None
        self._battery_read_at = 0.0
        self._latency_read_at = 0.0
        self._latency_ms: float | None = None
        self._latency_serial: str | None = None

        self._cached_adb: ToolStatus = ToolStatus(name="adb", found=False, source="missing")
        self._cached_scrcpy: ToolStatus = ToolStatus(name="scrcpy", found=False, source="missing")

    def update_config(
        self,
        adb_path: str | None,
        scrcpy_path: str | None,
        poll_interval_ms: int,
        connection_mode: str | None = None,
    ) -> None:
        """Apply updated settings and trigger an immediate tool re-check."""
        with self._lock:
            self._adb_path = adb_path
            self._scrcpy_path = scrcpy_path
            self._poll_interval_s = max(1.0, poll_interval_ms / 1000.0)
            if connection_mode in {"usb", "wifi"} and connection_mode != self._connection_mode:
                self._connection_mode = connection_mode
                self._details = None
                self._had_connected_device = False
                self._last_state = None
                self._latency_ms = None
                self._latency_read_at = 0.0
                self._latency_serial = None
            self._force_tool_recheck = True
        self._wake_event.set()

    def set_preferred_serial(self, serial: str | None) -> None:
        """Select a specific device when multiple phones are connected."""
        with self._lock:
            self._preferred_serial = serial
        self._wake_event.set()

    def request_refresh(self) -> None:
        """Trigger an immediate poll including tool re-detection."""
        with self._lock:
            self._force_tool_recheck = True
        self._wake_event.set()

    def stop(self) -> None:
        """Request graceful termination of the monitor thread."""
        self._stop_event.set()
        self._wake_event.set()

    def _emit_activity(self, level: str, message: str) -> None:
        event = ActivityEvent.now(level, message)
        logger.log(
            logging.ERROR if level == "error" else logging.WARNING if level == "warning" else logging.INFO,
            "activity: %s",
            message,
        )
        self.activity_logged.emit(event)

    def _log_transitions(self, snapshot: MonitorSnapshot) -> None:
        prev_state = self._last_state
        prev_err = self._last_error_code
        prev_serial = self._last_device_serial

        cur_serial = snapshot.selected_device.serial if snapshot.selected_device else None

        if prev_state is None:
            if snapshot.adb_status.found:
                self._emit_activity(
                    "success",
                    f"ADB detected ({snapshot.adb_status.version or 'version unknown'})",
                )
            else:
                self._emit_activity("error", "ADB not found. Set a path in Settings or install Platform Tools.")
            if snapshot.scrcpy_status.found:
                self._emit_activity(
                    "success",
                    f"scrcpy detected ({snapshot.scrcpy_status.version or 'version unknown'})",
                )
            else:
                self._emit_activity("warning", "scrcpy not found. It is needed for screen mirroring.")
        elif snapshot.state != prev_state or snapshot.error_code != prev_err or cur_serial != prev_serial:
            level = "info"
            if snapshot.state == ConnectionState.CONNECTED:
                level = "success"
            elif snapshot.state in {ConnectionState.AUTHORIZATION_REQUIRED, ConnectionState.DISCONNECTED}:
                level = "warning"
            elif snapshot.state == ConnectionState.ERROR:
                level = "error"
            self._emit_activity(level, snapshot.headline)

        self._last_state = snapshot.state
        self._last_error_code = snapshot.error_code
        self._last_device_serial = cur_serial

    def _device_details(self, adb_path: str, record: DeviceRecord) -> DeviceRecord:
        """Return full details, reading fixed properties once and battery periodically."""
        cached = self._details
        if cached is None or cached.serial != record.serial:
            details = fetch_device_details(adb_path, record, self._stop_event.is_set)
            # Retry on the next poll if the phone did not answer yet.
            self._details = details if details.android_version else None
            self._battery_read_at = time.monotonic()
            return details

        if time.monotonic() - self._battery_read_at >= BATTERY_REFRESH_S:
            self._details = fetch_battery(adb_path, cached)
            self._battery_read_at = time.monotonic()
        return self._details

    def _poll_once(self) -> None:
        with self._lock:
            adb_custom = self._adb_path
            scrcpy_custom = self._scrcpy_path
            preferred = self._preferred_serial
            connection_mode = self._connection_mode
            recheck_tools = self._force_tool_recheck
            self._force_tool_recheck = False

        if recheck_tools or not self._cached_adb.found:
            self._cached_adb = detect_adb(adb_custom)
            self._cached_scrcpy = detect_scrcpy(scrcpy_custom)
        if recheck_tools:
            self._details = None  # Refresh re-reads everything.
        if self._stop_event.is_set():
            return

        adb_status = self._cached_adb
        scrcpy_status = self._cached_scrcpy

        devices: list[DeviceRecord] = []
        adb_error: str | None = None
        if adb_status.found and adb_status.path:
            devices, adb_error = list_devices(adb_status.path)
            devices = [
                device
                for device in devices
                if is_wifi_adb_serial(device.serial) == (connection_mode == "wifi")
            ]

        if self._stop_event.is_set():
            return

        # Forget cached details once that phone is gone or no longer ready.
        if self._details is not None and not any(
            d.serial == self._details.serial and d.adb_state == "device" for d in devices
        ):
            self._details = None

        selected = select_device(devices, preferred)

        # Emit an intermediate CONNECTING snapshot when transitioning to a ready device.
        if (
            selected is not None
            and selected.adb_state == "device"
            and adb_status.path
            and (not self._had_connected_device or self._last_device_serial != selected.serial)
        ):
            connecting_snapshot = MonitorSnapshot(
                adb_status=adb_status,
                scrcpy_status=scrcpy_status,
                state=ConnectionState.CONNECTING,
                devices=devices,
                selected_device=selected,
                headline=f"Connecting to {selected.display_name}",
                message="Reading device model, Android version, and battery level...",
                next_step=(
                    "Keep the phone connected to the same Wi-Fi network."
                    if connection_mode == "wifi"
                    else "Keep the USB cable connected for a moment."
                ),
                error_code=None,
                connection_mode=connection_mode,
            )
            self.snapshot_updated.emit(connecting_snapshot)

        # Enrich connected device details.
        if selected is not None and selected.adb_state == "device" and adb_status.path:
            enriched = self._device_details(adb_status.path, selected)
            if self._stop_event.is_set():
                return
            devices = [enriched if d.serial == enriched.serial else d for d in devices]
            selected = enriched
            if connection_mode == "wifi":
                if self._latency_serial != selected.serial:
                    self._latency_ms = None
                    self._latency_read_at = 0.0
                    self._latency_serial = selected.serial
                if time.monotonic() - self._latency_read_at >= LATENCY_REFRESH_S:
                    self._latency_ms = measure_adb_latency_ms(adb_status.path, selected.serial)
                    self._latency_read_at = time.monotonic()
        else:
            self._latency_ms = None
            self._latency_read_at = 0.0
            self._latency_serial = None

        state, headline, message, next_step, error_code = build_state_copy(
            adb_status=adb_status,
            scrcpy_status=scrcpy_status,
            devices=devices,
            selected=selected,
            was_connected=self._had_connected_device,
            adb_error=adb_error,
            connection_mode=connection_mode,
        )

        # Keep remembering a lost phone while nothing is plugged in.
        if devices:
            self._had_connected_device = state == ConnectionState.CONNECTED

        snapshot = MonitorSnapshot(
            adb_status=adb_status,
            scrcpy_status=scrcpy_status,
            state=state,
            devices=devices,
            selected_device=selected,
            headline=headline,
            message=message,
            next_step=next_step,
            error_code=error_code,
            connection_mode=connection_mode,
            latency_ms=self._latency_ms if state == ConnectionState.CONNECTED else None,
        )
        self._log_transitions(snapshot)
        self.snapshot_updated.emit(snapshot)

    def run(self) -> None:
        """Main polling loop."""
        logger.info("DeviceMonitor started.")
        while not self._stop_event.is_set():
            try:
                self._poll_once()
            except Exception:
                logger.exception("Unexpected error during device poll.")
            with self._lock:
                wait_s = self._poll_interval_s
            self._wake_event.wait(timeout=wait_s)
            self._wake_event.clear()
        logger.info("DeviceMonitor stopped.")

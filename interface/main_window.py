"""Main application window wiring sidebar, pages, and background device monitor."""

from __future__ import annotations

import logging

from dataclasses import replace

from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QCloseEvent, QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QStackedWidget, QWidget

from config import APP_NAME, AppConfig, reset_config, save_config
from core.adb import send_keyevent, take_screenshot
from core.device_monitor import DeviceMonitor
from core.models import ActivityEvent, ConnectionState, MonitorSnapshot
from core.profiles import StreamSettings
from core.scrcpy_manager import SCRCPY_EXIT_DISCONNECTED, ScrcpyManager
from core.system_info import LaptopSpecs, read_laptop_specs
from core.wifi_adb import (
    connect_adb_device,
    discover_adb_services,
    disconnect_adb_device,
    is_wifi_adb_serial,
    pair_adb_device,
    validate_private_address,
)
from interface.desktop_page import DesktopPage
from interface.file_transfer_page import FileTransferPage
from interface.home_page import HomePage
from interface.settings_page import SettingsPage
from interface.sidebar import Sidebar

logger = logging.getLogger(__name__)


def _qt_screen_resolution() -> str | None:
    """Read primary display resolution from Qt (physical pixels), or None."""
    screen = QGuiApplication.primaryScreen()
    if screen is None:
        return None
    size = screen.size()
    dpr = screen.devicePixelRatio()
    width = round(size.width() * dpr)
    height = round(size.height() * dpr)
    if width <= 0 or height <= 0:
        return None
    return f"{width} × {height}"


class _LaptopSpecsWorker(QThread):
    """Reads host laptop specs off the UI thread."""

    specs_ready = Signal(object)  # LaptopSpecs

    def __init__(self, screen_resolution: str | None, parent=None) -> None:
        super().__init__(parent)
        self._screen_resolution = screen_resolution

    def run(self) -> None:
        self.specs_ready.emit(read_laptop_specs(self._screen_resolution))


class _ScreenshotWorker(QThread):
    """Captures a phone screenshot off the UI thread."""

    finished_result = Signal(bool, object, object)  # ok, Path | None, error | None

    def __init__(self, adb_path: str, serial: str, output_dir: Path, parent=None) -> None:
        super().__init__(parent)
        self._adb_path = adb_path
        self._serial = serial
        self._output_dir = output_dir

    def run(self) -> None:
        ok, path, err = take_screenshot(self._adb_path, self._serial, self._output_dir)
        self.finished_result.emit(ok, path, err)


class _KeyeventWorker(QThread):
    """Sends an ADB navigation keyevent off the UI thread."""

    finished_result = Signal(bool, object)  # ok, error | None

    def __init__(self, adb_path: str, serial: str, keycode: str, parent=None) -> None:
        super().__init__(parent)
        self._adb_path = adb_path
        self._serial = serial
        self._keycode = keycode

    def run(self) -> None:
        ok, err = send_keyevent(self._adb_path, self._serial, self._keycode)
        self.finished_result.emit(ok, err)


class _WifiActionWorker(QThread):
    """Runs ADB Wireless Debugging operations away from the UI thread."""

    completed = Signal(str, object)

    def __init__(self, adb_path: str, action: str, arguments: tuple, parent=None) -> None:
        super().__init__(parent)
        self._adb_path = adb_path
        self._action = action
        self._arguments = arguments

    def run(self) -> None:
        if self._action == "discover":
            result = discover_adb_services(self._adb_path)
        elif self._action == "pair":
            result = pair_adb_device(self._adb_path, *self._arguments)
        elif self._action == "connect":
            result = connect_adb_device(self._adb_path, *self._arguments)
        elif self._action == "disconnect":
            result = disconnect_adb_device(self._adb_path, *self._arguments)
        else:
            raise ValueError(f"Unsupported Wi-Fi ADB action: {self._action}")
        self.completed.emit(self._action, result)


class MainWindow(QMainWindow):
    """Top-level DroidDesk window."""

    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self._config = config
        self._last_snapshot: MonitorSnapshot | None = None
        self._reconnect_serial: str | None = None
        self._wifi_worker: _WifiActionWorker | None = None
        self._transfer_bytes_per_second: float | None = None

        self.setWindowTitle(APP_NAME)
        self.resize(1040, 680)
        self.setMinimumSize(820, 540)

        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self._sidebar = Sidebar()
        root_layout.addWidget(self._sidebar)

        self._stack = QStackedWidget()
        self._home_page = HomePage(
            connection_mode=config.connection_mode,
            wifi_host=config.wifi_host,
            wifi_port=config.wifi_port,
        )
        self._desktop_page = DesktopPage(screenshot_dir=config.screenshot_dir)
        self._file_page = FileTransferPage()
        self._settings_page = SettingsPage(config)
        self._pages = {
            "home": self._home_page,
            "desktop": self._desktop_page,
            "files": self._file_page,
            "settings": self._settings_page,
        }
        self._stack.addWidget(self._home_page)
        self._stack.addWidget(self._desktop_page)
        self._stack.addWidget(self._file_page)
        self._stack.addWidget(self._settings_page)
        root_layout.addWidget(self._stack, 1)

        # Background monitor (never blocks UI thread)
        self._monitor = DeviceMonitor(
            adb_path=config.adb_path,
            scrcpy_path=config.scrcpy_path,
            poll_interval_ms=config.poll_interval_ms,
            preferred_serial=config.preferred_serial,
            connection_mode=config.connection_mode,
            parent=self,
        )

        # Non-blocking scrcpy process manager
        self._scrcpy = ScrcpyManager(parent=self)

        # Wire signals
        self._sidebar.page_selected.connect(self._switch_page)
        self._home_page.refresh_requested.connect(self._monitor.request_refresh)
        self._home_page.open_settings_requested.connect(lambda: self._switch_page("settings"))
        self._home_page.device_selected.connect(self._on_device_selected)
        self._home_page.connection_mode_changed.connect(self._on_connection_mode_changed)
        self._home_page.wifi_discover_requested.connect(self._on_wifi_discover_requested)
        self._home_page.wifi_pair_requested.connect(self._on_wifi_pair_requested)
        self._home_page.wifi_connect_requested.connect(self._on_wifi_connect_requested)
        self._home_page.wifi_disconnect_requested.connect(self._on_wifi_disconnect_requested)
        self._desktop_page.start_requested.connect(self._on_start_stream)
        self._desktop_page.stop_requested.connect(self._on_stop_stream)
        self._desktop_page.settings_changed.connect(self._on_stream_settings_changed)
        self._desktop_page.screenshot_requested.connect(self._on_screenshot_requested)
        self._desktop_page.screenshot_folder_changed.connect(self._on_screenshot_folder_changed)
        self._desktop_page.keyevent_requested.connect(self._on_keyevent_requested)
        self._file_page.transfer_rate_changed.connect(self._on_transfer_rate_changed)
        self._settings_page.config_saved.connect(self._on_config_saved)
        self._settings_page.restore_defaults_requested.connect(self._on_restore_defaults)

        self._active_workers: list[QThread] = []

        self._monitor.snapshot_updated.connect(self._on_snapshot_updated)
        self._monitor.activity_logged.connect(self._on_activity_logged)

        self._scrcpy.started.connect(self._on_scrcpy_started)
        self._scrcpy.stopped.connect(self._on_scrcpy_stopped)
        self._scrcpy.error_occurred.connect(self._on_scrcpy_error)

        # Read laptop specs off the UI thread (screen resolution comes from Qt on the UI thread).
        self._specs_worker = _LaptopSpecsWorker(_qt_screen_resolution(), parent=self)
        self._specs_worker.specs_ready.connect(self._on_laptop_specs_ready)
        self._specs_worker.start()

        self._monitor.start()

    def _on_laptop_specs_ready(self, specs: LaptopSpecs) -> None:
        self._home_page.set_laptop_specs(specs)
        self._desktop_page.set_laptop_ram(specs.installed_ram_mb, specs.usable_ram_mb)

    def _switch_page(self, key: str) -> None:
        page = self._pages.get(key)
        if page is not None:
            self._stack.setCurrentWidget(page)
            self._sidebar.set_active_page(key)
            if key == "files":
                self._file_page.refresh_android()

    def _display_snapshot(self, snapshot: MonitorSnapshot) -> MonitorSnapshot:
        """Overlay STREAMING state while scrcpy is actively mirroring the selected phone."""
        if (
            self._scrcpy.is_running
            and snapshot.selected_device is not None
            and self._scrcpy.active_serial == snapshot.selected_device.serial
            and snapshot.state == ConnectionState.CONNECTED
        ):
            return replace(
                snapshot,
                state=ConnectionState.STREAMING,
                headline=f"Streaming {snapshot.selected_device.display_name}",
                message="Mirroring is active in the scrcpy window.",
                next_step="Use the Desktop page to stop mirroring or adjust settings for the next session.",
            )
        return snapshot

    def _on_snapshot_updated(self, snapshot: MonitorSnapshot) -> None:
        if snapshot.connection_mode != self._config.connection_mode:
            return
        self._last_snapshot = snapshot
        shown = self._display_snapshot(snapshot)
        self._sidebar.set_connection_state(shown.state)
        self._home_page.update_snapshot(shown)
        self._home_page.set_connection_mode(snapshot.connection_mode)
        wifi_host = None
        if snapshot.selected_device is not None and is_wifi_adb_serial(snapshot.selected_device.serial):
            wifi_host = snapshot.selected_device.serial.rsplit(":", 1)[0]
        elif snapshot.connection_mode == "wifi":
            wifi_host = self._config.wifi_host
        self._home_page.set_wifi_metrics(
            wifi_host,
            snapshot.latency_ms,
            self._transfer_bytes_per_second,
        )

        device = snapshot.selected_device
        if device is not None:
            stream_settings = self._config.get_device_settings(device.serial)
        else:
            stream_settings = StreamSettings()

        self._desktop_page.set_context(
            device=device,
            adb_status=snapshot.adb_status,
            scrcpy_status=snapshot.scrcpy_status,
            settings=stream_settings,
            streaming=self._scrcpy.is_running,
            waiting_reconnect=self._reconnect_serial is not None,
        )
        self._file_page.set_context(device=device, adb_status=snapshot.adb_status)

        # Auto-restart streaming if the phone that was streaming disconnected and came back.
        if (
            self._reconnect_serial is not None
            and not self._scrcpy.is_running
            and device is not None
            and device.serial == self._reconnect_serial
            and device.adb_state == "device"
            and snapshot.adb_status.found
            and snapshot.scrcpy_status.found
        ):
            self._home_page.append_activity(
                ActivityEvent.now("info", f"Phone reconnected ({device.display_name}). Restarting mirroring...")
            )
            self._reconnect_serial = None
            self._on_start_stream()

    def _on_activity_logged(self, event: ActivityEvent) -> None:
        self._home_page.append_activity(event)

    def _on_transfer_rate_changed(self, rate: object) -> None:
        self._transfer_bytes_per_second = rate if isinstance(rate, (int, float)) else None
        snapshot = self._last_snapshot
        host = None
        if snapshot is not None:
            if snapshot.selected_device is not None and is_wifi_adb_serial(snapshot.selected_device.serial):
                host = snapshot.selected_device.serial.rsplit(":", 1)[0]
            elif snapshot.connection_mode == "wifi":
                host = self._config.wifi_host
            self._home_page.set_wifi_metrics(host, snapshot.latency_ms, self._transfer_bytes_per_second)

    def _on_device_selected(self, serial: str) -> None:
        self._config.preferred_serial = serial
        save_config(self._config)
        self._monitor.set_preferred_serial(serial)

    def _on_connection_mode_changed(self, mode: str) -> None:
        if mode not in {"usb", "wifi"}:
            return
        self._config.connection_mode = mode
        save_config(self._config)
        self._monitor.update_config(
            adb_path=self._config.adb_path,
            scrcpy_path=self._config.scrcpy_path,
            poll_interval_ms=self._config.poll_interval_ms,
            connection_mode=mode,
        )

    def _adb_path_for_wifi(self) -> str | None:
        snapshot = self._last_snapshot
        if snapshot is not None and snapshot.adb_status.found:
            return snapshot.adb_status.path
        return None

    def _start_wifi_action(self, action: str, arguments: tuple = ()) -> None:
        if self._wifi_worker is not None and self._wifi_worker.isRunning():
            self._home_page.set_wifi_status("A Wi-Fi ADB operation is already running.", is_error=True)
            return
        adb_path = self._adb_path_for_wifi()
        if not adb_path:
            self._home_page.set_wifi_status("ADB is unavailable. Configure or install ADB first.", is_error=True)
            return
        worker = _WifiActionWorker(adb_path, action, arguments, parent=self)
        self._wifi_worker = worker
        worker.completed.connect(self._on_wifi_action_completed)
        worker.finished.connect(self._on_wifi_worker_finished)
        self._home_page.set_wifi_busy(True)
        self._track_worker(worker)

    def _on_wifi_discover_requested(self) -> None:
        self._home_page.set_wifi_status("Searching local ADB TLS services...")
        self._start_wifi_action("discover")

    def _on_wifi_pair_requested(self, host: str, port: int, code: str) -> None:
        self._home_page.set_wifi_status("Pairing with Android Wireless Debugging...")
        self._start_wifi_action("pair", (host, port, code))

    def _on_wifi_connect_requested(self, host: str, port: int) -> None:
        try:
            normalized_host = validate_private_address(host)
            if not 1 <= port <= 65535:
                raise ValueError("Enter a valid port number between 1 and 65535.")
        except ValueError as exc:
            self._home_page.set_wifi_status(str(exc), is_error=True)
            return

        self._config.connection_mode = "wifi"
        self._config.wifi_host = normalized_host
        self._config.wifi_port = port
        self._home_page.set_connection_mode("wifi")
        self._home_page.set_wifi_values(normalized_host, port)
        save_config(self._config)
        self._monitor.update_config(
            adb_path=self._config.adb_path,
            scrcpy_path=self._config.scrcpy_path,
            poll_interval_ms=self._config.poll_interval_ms,
            connection_mode="wifi",
        )
        self._home_page.set_wifi_status("Connecting to the paired Android device...")
        self._start_wifi_action("connect", (normalized_host, port))

    def _on_wifi_disconnect_requested(self, host: str, port: int) -> None:
        self._home_page.set_wifi_status("Disconnecting the selected Wi-Fi ADB endpoint...")
        self._start_wifi_action("disconnect", (host, port))

    def _on_wifi_action_completed(self, action: str, result: object) -> None:
        if action == "discover":
            services, error = result
            if error:
                self._home_page.set_wifi_status(str(error), is_error=True, services=[])
            elif services:
                self._home_page.set_wifi_status(
                    f"Found {len(services)} local ADB TLS service(s). Select a pairing or connection port.",
                    services=services,
                )
            else:
                self._home_page.set_wifi_status(
                    "No local ADB TLS services found. Enable Wireless Debugging and try Discover again.",
                    services=[],
                )
            return

        ok, message = result
        self._home_page.set_wifi_status(str(message), is_error=not ok)
        level = "success" if ok else "error"
        self._home_page.append_activity(ActivityEvent.now(level, str(message)))
        if action in {"connect", "disconnect"}:
            self._monitor.request_refresh()

    def _on_wifi_worker_finished(self) -> None:
        self._wifi_worker = None
        self._home_page.set_wifi_busy(False)

    def _on_stream_settings_changed(self, serial: str, settings: StreamSettings) -> None:
        self._config.set_device_settings(serial, settings)
        save_config(self._config)

    def _on_screenshot_folder_changed(self, folder: str) -> None:
        self._config.screenshot_dir = folder
        save_config(self._config)

    def _track_worker(self, worker: QThread) -> None:
        self._active_workers.append(worker)

        def _cleanup() -> None:
            if worker in self._active_workers:
                self._active_workers.remove(worker)
            worker.deleteLater()

        worker.finished.connect(_cleanup)
        worker.start()

    def _on_screenshot_requested(self) -> None:
        snapshot = self._last_snapshot
        if (
            snapshot is None
            or snapshot.selected_device is None
            or snapshot.selected_device.adb_state != "device"
            or not snapshot.adb_status.path
        ):
            return
        folder = Path(self._config.screenshot_dir or (Path.home() / "Pictures" / "DroidDesk"))
        self._desktop_page.set_screenshot_busy(True)
        self._desktop_page.set_action_feedback("Taking screenshot...")
        worker = _ScreenshotWorker(
            snapshot.adb_status.path,
            snapshot.selected_device.serial,
            folder,
            parent=self,
        )
        worker.finished_result.connect(self._on_screenshot_finished)
        self._track_worker(worker)

    def _on_screenshot_finished(self, ok: bool, path: object, err: object) -> None:
        self._desktop_page.set_screenshot_busy(False)
        if ok and path is not None:
            msg = f"Screenshot saved: {path}"
            self._desktop_page.set_action_feedback(msg, is_error=False)
            self._home_page.append_activity(ActivityEvent.now("success", msg))
        else:
            msg = str(err or "Screenshot failed.")
            self._desktop_page.set_action_feedback(msg, is_error=True)
            self._home_page.append_activity(ActivityEvent.now("error", msg))

    def _on_keyevent_requested(self, keycode: str) -> None:
        snapshot = self._last_snapshot
        if (
            snapshot is None
            or snapshot.selected_device is None
            or snapshot.selected_device.adb_state != "device"
            or not snapshot.adb_status.path
        ):
            return
        worker = _KeyeventWorker(
            snapshot.adb_status.path,
            snapshot.selected_device.serial,
            keycode,
            parent=self,
        )
        worker.finished_result.connect(self._on_keyevent_finished)
        self._track_worker(worker)

    def _on_keyevent_finished(self, ok: bool, err: object) -> None:
        if not ok:
            msg = str(err or "Button press failed.")
            self._desktop_page.set_action_feedback(msg, is_error=True)
            self._home_page.append_activity(ActivityEvent.now("error", msg))

    def _on_start_stream(self) -> None:
        snapshot = self._last_snapshot
        if snapshot is None or snapshot.selected_device is None:
            return
        device = snapshot.selected_device
        if device.adb_state != "device":
            return
        if not snapshot.adb_status.path or not snapshot.scrcpy_status.path:
            return

        effective = self._desktop_page.effective_params()
        launched = self._scrcpy.start(
            scrcpy_path=snapshot.scrcpy_status.path,
            adb_path=snapshot.adb_status.path,
            serial=device.serial,
            effective=effective,
            window_title=f"{APP_NAME} - {device.display_name}",
        )
        if launched:
            self._home_page.append_activity(
                ActivityEvent.now("info", f"Starting scrcpy for {device.display_name}...")
            )

    def _on_stop_stream(self) -> None:
        self._reconnect_serial = None
        if self._scrcpy.is_running:
            self._scrcpy.stop()
        else:
            self._desktop_page.set_streaming_state(False, waiting_reconnect=False)
            self._home_page.append_activity(ActivityEvent.now("info", "Auto-reconnect cancelled."))

    def _on_scrcpy_started(self, serial: str) -> None:
        self._reconnect_serial = None
        self._desktop_page.set_streaming_state(True, waiting_reconnect=False)
        if self._last_snapshot is not None:
            shown = self._display_snapshot(self._last_snapshot)
            self._sidebar.set_connection_state(shown.state)
            self._home_page.update_snapshot(shown)
        self._home_page.append_activity(ActivityEvent.now("success", f"Streaming started ({serial})."))

    def _on_scrcpy_stopped(self, serial: str, exit_code: int, reason: str) -> None:
        # Remember to restart automatically if the phone unplugged while mirroring.
        if exit_code == SCRCPY_EXIT_DISCONNECTED and serial:
            self._reconnect_serial = serial
            self._home_page.append_activity(
                ActivityEvent.now("warning", f"{reason} Waiting to reconnect and restart...")
            )
        elif exit_code != 0:
            self._home_page.append_activity(ActivityEvent.now("error", reason))
        else:
            self._home_page.append_activity(ActivityEvent.now("info", reason))

        self._desktop_page.set_streaming_state(False, waiting_reconnect=self._reconnect_serial is not None)
        if self._last_snapshot is not None:
            shown = self._display_snapshot(self._last_snapshot)
            self._sidebar.set_connection_state(shown.state)
            self._home_page.update_snapshot(shown)

    def _on_scrcpy_error(self, message: str) -> None:
        self._home_page.append_activity(ActivityEvent.now("error", message))

    def _on_config_saved(self, new_config: AppConfig) -> None:
        self._config = new_config
        save_config(self._config)
        self._monitor.update_config(
            adb_path=self._config.adb_path,
            scrcpy_path=self._config.scrcpy_path,
            poll_interval_ms=self._config.poll_interval_ms,
            connection_mode=self._config.connection_mode,
        )

    def _on_restore_defaults(self) -> None:
        defaults = reset_config()
        self._config = defaults
        self._settings_page.load_config(defaults)
        self._monitor.update_config(
            adb_path=defaults.adb_path,
            scrcpy_path=defaults.scrcpy_path,
            poll_interval_ms=defaults.poll_interval_ms,
            connection_mode=defaults.connection_mode,
        )
        self._home_page.set_connection_mode(defaults.connection_mode)
        self._home_page.set_wifi_values(defaults.wifi_host, defaults.wifi_port)

    def closeEvent(self, event: QCloseEvent) -> None:
        """Stop scrcpy and the background monitor cleanly before exiting."""
        logger.info("Shutting down DroidDesk...")
        self.hide()
        self._reconnect_serial = None
        self._scrcpy.stop()
        self._monitor.stop()
        # Wait fully: destroying a running QThread aborts the process. Every ADB
        # call has a timeout and the monitor stops after the current one.
        self._specs_worker.wait()
        for worker in list(self._active_workers):
            worker.wait()
        self._file_page.wait_for_workers()
        self._monitor.wait()
        super().closeEvent(event)

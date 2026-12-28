"""Tests for device monitoring, caching, shutdown and the phone selector."""

from __future__ import annotations

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import core.device_monitor as dm
from core.models import ConnectionState, DeviceRecord, ToolStatus

PHONE = DeviceRecord(serial="A1", adb_state="device", model="SM-A146B")


@pytest.fixture
def fake(monkeypatch):
    """A monitor with ADB replaced by controllable fakes."""
    data = {"devices": [PHONE], "details": 0, "battery": 0}
    tool = ToolStatus(name="adb", found=True, path="adb", source="path")

    def details(_path, record, _should_stop):
        data["details"] += 1
        return DeviceRecord(serial=record.serial, adb_state="device", android_version="14")

    def battery(_path, record):
        data["battery"] += 1
        return record

    monkeypatch.setattr(dm, "detect_adb", lambda _p: tool)
    monkeypatch.setattr(dm, "detect_scrcpy", lambda _p: tool)
    monkeypatch.setattr(dm, "list_devices", lambda _p: (list(data["devices"]), None))
    monkeypatch.setattr(dm, "fetch_device_details", details)
    monkeypatch.setattr(dm, "fetch_battery", battery)

    monitor = dm.DeviceMonitor()
    states: list[ConnectionState] = []
    monitor.snapshot_updated.connect(lambda s: states.append(s.state))
    return monitor, data, states


def test_disconnected_stays_until_a_phone_returns(fake) -> None:
    monitor, data, states = fake
    monitor._poll_once()
    data["devices"] = []
    for _ in range(3):
        monitor._poll_once()
        assert states[-1] == ConnectionState.DISCONNECTED
    data["devices"] = [PHONE]
    monitor._poll_once()
    assert states[-1] == ConnectionState.CONNECTED


def test_details_read_once_and_battery_periodically(fake) -> None:
    monitor, data, _ = fake
    for _ in range(5):
        monitor._poll_once()
    assert (data["details"], data["battery"]) == (1, 0)

    monitor._battery_read_at = time.monotonic() - dm.BATTERY_REFRESH_S
    monitor._poll_once()
    assert (data["details"], data["battery"]) == (1, 1)


def test_refresh_and_reconnect_reread_details(fake) -> None:
    monitor, data, _ = fake
    monitor._poll_once()
    monitor.request_refresh()
    monitor._poll_once()
    assert data["details"] == 2

    data["devices"] = []
    monitor._poll_once()
    data["devices"] = [PHONE]
    monitor._poll_once()
    assert data["details"] == 3


def test_close_during_slow_adb_waits_for_thread(monkeypatch, fake) -> None:
    app = QApplication.instance() or QApplication([])
    from config import AppConfig
    from interface.main_window import MainWindow

    def slow(_path):
        time.sleep(4)
        return [], None

    monkeypatch.setattr(dm, "list_devices", slow)
    window = MainWindow(AppConfig())
    time.sleep(0.3)
    window.close()
    assert not window._monitor.isRunning()
    app.processEvents()


def test_phone_selector_not_rebuilt_when_unchanged() -> None:
    _app = QApplication.instance() or QApplication([])
    from interface.home_page import HomePage

    page = HomePage()
    other = DeviceRecord(serial="B2", adb_state="device", model="Pixel")
    page._update_device_selector([PHONE, other], PHONE)

    resets: list[int] = []
    page._device_combo.model().rowsRemoved.connect(lambda *_: resets.append(1))
    page._update_device_selector([PHONE, other], other)
    assert not resets
    assert page._device_combo.currentData() == "B2"


def test_monitor_filters_usb_and_wifi_devices_by_connection_mode(fake, monkeypatch) -> None:
    monitor, data, _ = fake
    wireless = DeviceRecord(serial="192.168.1.20:45678", adb_state="device")
    data["devices"] = [PHONE, wireless]
    snapshots = []
    monitor.snapshot_updated.connect(snapshots.append)
    monkeypatch.setattr(dm, "measure_adb_latency_ms", lambda *_args: 14.5)

    monitor.update_config(None, None, 2000, connection_mode="wifi")
    monitor._poll_once()

    assert snapshots[-1].connection_mode == "wifi"
    assert [device.serial for device in snapshots[-1].devices] == [wireless.serial]
    assert snapshots[-1].latency_ms == 14.5

    monitor.update_config(None, None, 2000, connection_mode="usb")
    monitor._poll_once()
    assert snapshots[-1].connection_mode == "usb"
    assert [device.serial for device in snapshots[-1].devices] == [PHONE.serial]
    assert snapshots[-1].latency_ms is None

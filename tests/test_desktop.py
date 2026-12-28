"""Tests for Desktop page, ScrcpyManager, Streaming state, and auto-reconnect."""

from __future__ import annotations

import os
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import QApplication

import core.device_monitor as dm
from config import AppConfig
from core.models import ConnectionState, DeviceRecord, MonitorSnapshot, ToolStatus
from core.profiles import StreamSettings
from core.scrcpy_manager import SCRCPY_EXIT_DISCONNECTED, ScrcpyManager
from interface.desktop_page import DesktopPage
from interface.main_window import MainWindow


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def _tools():
    return (
        ToolStatus(name="adb", found=True, path=r"C:\adb\adb.exe", version="1.0.41", source="path"),
        ToolStatus(name="scrcpy", found=True, path=r"C:\scrcpy\scrcpy.exe", version="5.1", source="path"),
    )


def test_desktop_page_hides_sound_below_android_11(qapp) -> None:
    adb, scrcpy = _tools()
    page = DesktopPage()

    android_10 = DeviceRecord(
        serial="A10",
        adb_state="device",
        model="OldPhone",
        android_version="10",
        sdk_version="29",
        total_ram_mb=3800,
        screen_width=720,
        screen_height=1600,
    )
    page.set_context(
        device=android_10,
        adb_status=adb,
        scrcpy_status=scrcpy,
        settings=StreamSettings(),
        streaming=False,
    )
    assert page._audio_check.isHidden() is True
    assert page._audio_note.isHidden() is False

    android_14 = DeviceRecord(
        serial="A14",
        adb_state="device",
        model="NewPhone",
        android_version="14",
        sdk_version="34",
        total_ram_mb=7600,
        screen_width=1080,
        screen_height=2400,
    )
    page.set_context(
        device=android_14,
        adb_status=adb,
        scrcpy_status=scrcpy,
        settings=StreamSettings(),
        streaming=False,
    )
    assert page._audio_check.isHidden() is False


def test_desktop_page_disables_qualities_above_screen_and_low_end(qapp) -> None:
    adb, scrcpy = _tools()
    page = DesktopPage()
    phone = DeviceRecord(
        serial="P1",
        adb_state="device",
        android_version="14",
        sdk_version="34",
        total_ram_mb=7600,
        screen_width=1080,
        screen_height=2400,
    )
    page.set_context(
        device=phone,
        adb_status=adb,
        scrcpy_status=scrcpy,
        settings=StreamSettings(low_end_laptop=False),
        streaming=False,
    )
    model = page._quality_combo.model()
    assert isinstance(model, QStandardItemModel)
    # 480p, 720p, 1080p enabled; 2K (1440p) and 4K (2160p) disabled
    assert model.item(0).isEnabled() is True
    assert model.item(1).isEnabled() is True
    assert model.item(2).isEnabled() is True
    assert model.item(3).isEnabled() is False
    assert model.item(4).isEnabled() is False
    assert page._quality_reason.isHidden() is False

    # Turning on Low-end laptop also disables 1080p
    page.set_context(
        device=phone,
        adb_status=adb,
        scrcpy_status=scrcpy,
        settings=StreamSettings(low_end_laptop=True),
        streaming=False,
    )
    assert model.item(0).isEnabled() is True
    assert model.item(1).isEnabled() is True
    assert model.item(2).isEnabled() is False


def test_scrcpy_manager_sets_adb_env_var(qapp, monkeypatch) -> None:
    from core.profiles import resolve_effective_stream_params

    captured = {}

    from PySide6.QtCore import QProcess as RealQProcess

    class FakeProc:
        ProcessChannelMode = RealQProcess.ProcessChannelMode
        ProcessState = RealQProcess.ProcessState

        def __init__(self, parent=None):
            self.started = MagicMock()
            self.finished = MagicMock()
            self.errorOccurred = MagicMock()
            self.readyReadStandardOutput = MagicMock()
            self.readyReadStandardError = MagicMock()

        def setProcessEnvironment(self, env):
            captured["ADB"] = env.value("ADB")

        def setProcessChannelMode(self, _mode):
            pass

        def start(self, program, args):
            captured["program"] = program
            captured["args"] = args

        def state(self):
            return RealQProcess.ProcessState.Running

        def terminate(self):
            captured["terminated"] = True

        def waitForFinished(self, _ms):
            return True

        def deleteLater(self):
            pass

    monkeypatch.setattr("core.scrcpy_manager.QProcess", FakeProc)

    mgr = ScrcpyManager()
    eff = resolve_effective_stream_params(
        StreamSettings(ram_profile="6gb"),
        screen_width=1080,
        screen_height=2400,
    )
    assert mgr.start(
        scrcpy_path=r"C:\scrcpy\scrcpy.exe",
        adb_path=r"C:\adb\adb.exe",
        serial="SER1",
        effective=eff,
    )
    assert captured["ADB"] == r"C:\adb\adb.exe"
    assert captured["program"] == r"C:\scrcpy\scrcpy.exe"
    assert "-s" in captured["args"] and "SER1" in captured["args"]
    mgr.stop()
    assert captured.get("terminated") is True


def test_laptop_ram_detection_and_4gb_sound_default(qapp) -> None:
    from core.system_info import get_laptop_ram_mb

    ram_mb = get_laptop_ram_mb()
    assert ram_mb is not None and ram_mb > 512

    adb, scrcpy = _tools()
    page = DesktopPage(laptop_ram_mb=3900)
    phone = DeviceRecord(
        serial="P1",
        adb_state="device",
        android_version="14",
        sdk_version="34",
        total_ram_mb=12000,  # Phone RAM is ignored for profile selection
        screen_width=1080,
        screen_height=2400,
    )
    page.set_context(
        device=phone,
        adb_status=adb,
        scrcpy_status=scrcpy,
        settings=StreamSettings(ram_profile="auto"),
        streaming=False,
    )
    eff = page.effective_params()
    assert eff.ram_profile == "4gb"
    assert eff.audio_enabled is False
    assert page._audio_check.isChecked() is False
    assert "laptop RAM:" in page._ram_hint.text()


def test_main_window_streaming_state_and_auto_reconnect(qapp, monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    adb, scrcpy = _tools()
    monkeypatch.setattr(dm, "detect_adb", lambda _p: adb)
    monkeypatch.setattr(dm, "detect_scrcpy", lambda _p: scrcpy)
    monkeypatch.setattr(dm, "list_devices", lambda _p: ([], None))

    window = MainWindow(AppConfig())
    try:
        # Mock scrcpy start/stop without spawning a real process
        starts: list[str] = []
        running = {"flag": False, "serial": None}

        def fake_start(*, scrcpy_path, adb_path, serial, effective, window_title=None):
            starts.append(serial)
            running["flag"] = True
            running["serial"] = serial
            window._on_scrcpy_started(serial)
            return True

        def fake_stop():
            running["flag"] = False
            running["serial"] = None

        monkeypatch.setattr(type(window._scrcpy), "is_running", property(lambda _self: running["flag"]))
        monkeypatch.setattr(type(window._scrcpy), "active_serial", property(lambda _self: running["serial"]))
        monkeypatch.setattr(window._scrcpy, "start", fake_start)
        monkeypatch.setattr(window._scrcpy, "stop", fake_stop)

        phone = DeviceRecord(
            serial="REAL1",
            adb_state="device",
            model="Pixel",
            android_version="14",
            sdk_version="34",
            total_ram_mb=7600,
            screen_width=1080,
            screen_height=2400,
        )
        connected_snap = MonitorSnapshot(
            adb_status=adb,
            scrcpy_status=scrcpy,
            state=ConnectionState.CONNECTED,
            devices=[phone],
            selected_device=phone,
            headline="Connected",
        )
        window._on_snapshot_updated(connected_snap)
        assert window._sidebar._state_label.text() == "Connected"

        # Start streaming -> Home badge and Sidebar show Streaming
        window._on_start_stream()
        assert starts == ["REAL1"]
        assert window._sidebar._state_label.text() == "Streaming"
        assert window._home_page._state_badge.text() == "Streaming"

        # Simulate phone unplug (exit code 2)
        running["flag"] = False
        running["serial"] = None
        window._on_scrcpy_stopped("REAL1", SCRCPY_EXIT_DISCONNECTED, "Phone disconnected while mirroring.")
        assert window._reconnect_serial == "REAL1"

        # Phone reconnects -> scrcpy auto-restarts
        window._on_snapshot_updated(connected_snap)
        assert starts == ["REAL1", "REAL1"]
        assert window._sidebar._state_label.text() == "Streaming"
    finally:
        window.close()

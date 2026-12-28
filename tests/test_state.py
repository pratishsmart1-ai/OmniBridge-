"""Tests for connection-state resolution and multi-device selection."""

from __future__ import annotations

from core.models import ConnectionState, DeviceRecord, ToolStatus
from core.state import build_state_copy, select_device


def _adb_ok() -> ToolStatus:
    return ToolStatus(name="adb", found=True, path=r"C:\platform-tools\adb.exe", version="1.0.41", source="path")


def _adb_missing() -> ToolStatus:
    return ToolStatus(name="adb", found=False, source="missing", error="adb not found")


def _scrcpy_ok() -> ToolStatus:
    return ToolStatus(name="scrcpy", found=True, path=r"C:\scrcpy\scrcpy.exe", version="3.1", source="path")


def _scrcpy_missing() -> ToolStatus:
    return ToolStatus(name="scrcpy", found=False, source="missing", error="scrcpy not found")


def test_state_adb_missing() -> None:
    state, headline, _, _, code = build_state_copy(_adb_missing(), _scrcpy_missing(), [], None, False)
    assert state == ConnectionState.ERROR
    assert code == "adb_missing"
    assert "ADB" in headline


def test_state_no_device_vs_disconnected() -> None:
    state, _, _, _, code = build_state_copy(_adb_ok(), _scrcpy_ok(), [], None, was_connected=False)
    assert state == ConnectionState.NO_DEVICE
    assert code == "no_device"

    state, _, _, _, code = build_state_copy(_adb_ok(), _scrcpy_ok(), [], None, was_connected=True)
    assert state == ConnectionState.DISCONNECTED
    assert code == "disconnected"


def test_state_unauthorized() -> None:
    dev = DeviceRecord(serial="SER1", adb_state="unauthorized")
    state, _, _, next_step, code = build_state_copy(_adb_ok(), _scrcpy_ok(), [dev], dev, False)
    assert state == ConnectionState.AUTHORIZATION_REQUIRED
    assert code == "unauthorized"
    assert "Allow" in next_step


def test_state_offline() -> None:
    dev = DeviceRecord(serial="SER1", adb_state="offline")
    state, _, _, _, code = build_state_copy(_adb_ok(), _scrcpy_ok(), [dev], dev, False)
    assert state == ConnectionState.ERROR
    assert code == "device_offline"


def test_state_connected_with_and_without_scrcpy() -> None:
    dev = DeviceRecord(serial="SER1", adb_state="device", manufacturer="Samsung", model="SM-A146B")

    state, headline, _, _, code = build_state_copy(_adb_ok(), _scrcpy_missing(), [dev], dev, False)
    assert state == ConnectionState.CONNECTED
    assert code == "scrcpy_missing"
    assert "Samsung SM-A146B" in headline

    state, _, _, _, code = build_state_copy(_adb_ok(), _scrcpy_ok(), [dev], dev, False)
    assert state == ConnectionState.CONNECTED
    assert code is None


def test_select_device_prefers_saved_then_ready() -> None:
    unauth = DeviceRecord(serial="A", adb_state="unauthorized")
    ready = DeviceRecord(serial="B", adb_state="device")

    assert select_device([unauth, ready], None) == ready
    assert select_device([unauth, ready], "A") == unauth
    assert select_device([unauth, ready], "MISSING") == ready
    assert select_device([], "A") is None

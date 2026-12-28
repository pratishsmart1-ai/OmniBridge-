"""Tests for Phase 3 input controls, screenshots, navigation keyevents, and UI states."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from config import AppConfig, load_config, save_config
from core.adb import (
    KEYEVENT_APP_SWITCH,
    KEYEVENT_BACK,
    KEYEVENT_HOME,
    build_unique_screenshot_path,
    send_keyevent,
    take_screenshot,
)
from core.models import DeviceRecord, ToolStatus
from core.profiles import (
    StreamSettings,
    build_scrcpy_args,
    resolve_effective_stream_params,
)
from interface.desktop_page import DesktopPage

_FAKE_PNG = b"\x89PNG\r\n\x1a\nfake-image-bytes"


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def test_build_scrcpy_args_input_modes_and_clipboard() -> None:
    # Physical keyboard (UHID) + mouse on
    eff_uhid = resolve_effective_stream_params(
        StreamSettings(keyboard_mode="uhid", mouse_enabled=True, view_only=False),
        laptop_ram_mb=8192,
        screen_width=1080,
        screen_height=2400,
    )
    args = build_scrcpy_args("scrcpy.exe", "SER1", eff_uhid)
    assert "--keyboard=uhid" in args
    assert "--mouse=disabled" not in args
    assert "--no-control" not in args
    assert "--no-clipboard-autosync" not in args

    # Standard keyboard + mouse disabled
    eff_nomouse = resolve_effective_stream_params(
        StreamSettings(keyboard_mode="sdk", mouse_enabled=False, view_only=False),
        laptop_ram_mb=8192,
        screen_width=1080,
        screen_height=2400,
    )
    args2 = build_scrcpy_args("scrcpy.exe", "SER1", eff_nomouse)
    assert "--keyboard=uhid" not in args2
    assert "--mouse=disabled" in args2
    assert "--no-control" not in args2

    # View-only uses --no-control and omits keyboard/mouse flags
    eff_view = resolve_effective_stream_params(
        StreamSettings(keyboard_mode="uhid", mouse_enabled=False, view_only=True),
        laptop_ram_mb=8192,
        screen_width=1080,
        screen_height=2400,
    )
    args3 = build_scrcpy_args("scrcpy.exe", "SER1", eff_view)
    assert "--no-control" in args3
    assert "--keyboard=uhid" not in args3
    assert "--mouse=disabled" not in args3


def test_phase3_config_persistence(tmp_path: Path) -> None:
    cfg_path = tmp_path / "settings.json"
    cfg = AppConfig(screenshot_dir=str(tmp_path / "shots"))
    cfg.set_device_settings(
        "SER1",
        StreamSettings(keyboard_mode="uhid", mouse_enabled=False, view_only=False),
    )
    assert save_config(cfg, cfg_path) is True
    loaded = load_config(cfg_path)
    assert loaded.screenshot_dir == str(tmp_path / "shots")
    s = loaded.get_device_settings("SER1")
    assert s.keyboard_mode == "uhid"
    assert s.mouse_enabled is False
    assert s.view_only is False


def test_build_unique_screenshot_path_never_overwrites(tmp_path: Path) -> None:
    now = datetime(2026, 12, 26, 18, 45, 0)
    first = build_unique_screenshot_path(tmp_path, now=now)
    assert first.name == "droiddesk_screenshot_20261226_184500.png"
    first.write_bytes(_FAKE_PNG)

    second = build_unique_screenshot_path(tmp_path, now=now)
    assert second.name == "droiddesk_screenshot_20261226_184500_2.png"
    second.write_bytes(_FAKE_PNG)

    third = build_unique_screenshot_path(tmp_path, now=now)
    assert third.name == "droiddesk_screenshot_20261226_184500_3.png"


def test_take_screenshot_binary_and_rejects_bad_png(tmp_path: Path) -> None:
    mock_ok = MagicMock(returncode=0, stdout=_FAKE_PNG, stderr=b"")
    with patch("core.adb.subprocess.run", return_value=mock_ok) as mock_run:
        ok, path, err = take_screenshot("adb.exe", "SER1", tmp_path)
    assert ok is True
    assert err is None
    assert path is not None and path.read_bytes() == _FAKE_PNG
    called_args, called_kwargs = mock_run.call_args
    assert called_args[0] == ["adb.exe", "-s", "SER1", "exec-out", "screencap", "-p"]
    assert called_kwargs["shell"] is False
    assert called_kwargs["text"] is False

    # Reject non-PNG stdout
    mock_bad = MagicMock(returncode=0, stdout=b"not a png", stderr=b"")
    with patch("core.adb.subprocess.run", return_value=mock_bad):
        ok, path, err = take_screenshot("adb.exe", "SER1", tmp_path)
    assert ok is False
    assert path is None
    assert err is not None and "PNG" in err


def test_send_keyevent_allows_only_safe_nav_codes() -> None:
    mock_ok = MagicMock(returncode=0, stdout="", stderr="")
    with patch("core.adb.run_adb", return_value=mock_ok) as mock_run:
        assert send_keyevent("adb.exe", "SER1", KEYEVENT_BACK) == (True, None)
        assert send_keyevent("adb.exe", "SER1", KEYEVENT_HOME) == (True, None)
        assert send_keyevent("adb.exe", "SER1", KEYEVENT_APP_SWITCH) == (True, None)
        assert mock_run.call_count == 3

    with patch("core.adb.run_adb") as mock_run:
        ok, err = send_keyevent("adb.exe", "SER1", "999")
        assert ok is False and err is not None
        ok2, err2 = send_keyevent("adb.exe", "bad;serial", KEYEVENT_BACK)
        assert ok2 is False and err2 is not None
        mock_run.assert_not_called()


def test_desktop_page_disables_buttons_without_phone_and_view_only(qapp) -> None:
    adb = ToolStatus(name="adb", found=True, path="adb", source="path")
    scrcpy = ToolStatus(name="scrcpy", found=True, path="scrcpy", source="path")
    page = DesktopPage(laptop_ram_mb=8192)

    # No phone -> navigation and screenshot buttons disabled
    page.set_context(
        device=None,
        adb_status=adb,
        scrcpy_status=scrcpy,
        settings=StreamSettings(),
        streaming=False,
    )
    assert page._back_btn.isEnabled() is False
    assert page._home_btn.isEnabled() is False
    assert page._recents_btn.isEnabled() is False
    assert page._screenshot_btn.isEnabled() is False

    # Authorized phone -> buttons enabled
    phone = DeviceRecord(
        serial="SER1",
        adb_state="device",
        android_version="15",
        sdk_version="35",
        screen_width=1080,
        screen_height=2400,
    )
    page.set_context(
        device=phone,
        adb_status=adb,
        scrcpy_status=scrcpy,
        settings=StreamSettings(keyboard_mode="uhid", view_only=False),
        streaming=False,
    )
    assert page._back_btn.isEnabled() is True
    assert page._home_btn.isEnabled() is True
    assert page._recents_btn.isEnabled() is True
    assert page._screenshot_btn.isEnabled() is True
    assert "Tamil" in page._keyboard_desc.text()

    # View-only disables keyboard and mouse controls
    page.set_context(
        device=phone,
        adb_status=adb,
        scrcpy_status=scrcpy,
        settings=StreamSettings(view_only=True),
        streaming=False,
    )
    assert page._keyboard_combo.isEnabled() is False
    assert page._mouse_check.isEnabled() is False

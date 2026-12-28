"""Tests for permission-gated Windows remote input validation."""

from __future__ import annotations

import ctypes
from types import SimpleNamespace
from unittest.mock import MagicMock

from core import windows_input
from core.windows_input import dispatch_remote_input


def test_remote_mouse_coordinates_are_normalized_and_bounded(monkeypatch) -> None:
    user32 = MagicMock()
    user32.GetSystemMetrics.side_effect = [1920, 1080]
    user32.SetCursorPos.return_value = 1
    monkeypatch.setattr(windows_input.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)

    ok, error = dispatch_remote_input({"action": "move", "x": 1.0, "y": 0.5})
    assert ok and error is None
    user32.SetCursorPos.assert_called_once_with(1919, 540)

    ok, error = dispatch_remote_input({"action": "move", "x": 2.0, "y": 0.5})
    assert not ok and error
    user32.SetCursorPos.assert_called_once()


def test_remote_click_and_key_events_accept_only_supported_values(monkeypatch) -> None:
    user32 = MagicMock()
    monkeypatch.setattr(windows_input.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)

    assert dispatch_remote_input({"action": "click", "button": "left"}) == (True, None)
    user32.mouse_event.assert_any_call(0x0002, 0, 0, 0, 0)
    user32.mouse_event.assert_any_call(0x0004, 0, 0, 0, 0)

    assert dispatch_remote_input(
        {"action": "key", "key": 0x0D, "pressed": True}
    ) == (True, None)
    user32.keybd_event.assert_called_once_with(0x0D, 0, 0, 0)

    ok, error = dispatch_remote_input(
        {"action": "key", "key": 0x1000, "pressed": True}
    )
    assert not ok and error
    user32.keybd_event.assert_called_once()

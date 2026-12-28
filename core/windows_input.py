"""Validated Windows input injection for explicitly enabled companion control."""

from __future__ import annotations

import sys
from typing import Any


def dispatch_remote_input(event: dict[str, Any]) -> tuple[bool, str | None]:
    """Inject one bounded mouse or keyboard event on Windows."""
    if sys.platform != "win32":
        return False, "Remote Windows input is available only on Windows."

    import ctypes

    user32 = ctypes.windll.user32
    action = event.get("action")
    if action == "move":
        x = event.get("x")
        y = event.get("y")
        if (
            isinstance(x, bool)
            or isinstance(y, bool)
            or not isinstance(x, (int, float))
            or not isinstance(y, (int, float))
            or not 0.0 <= x <= 1.0
            or not 0.0 <= y <= 1.0
        ):
            return False, "Invalid remote mouse coordinates."
        width = user32.GetSystemMetrics(0)
        height = user32.GetSystemMetrics(1)
        if width <= 0 or height <= 0:
            return False, "Could not read the Windows screen dimensions."
        if not user32.SetCursorPos(round(x * (width - 1)), round(y * (height - 1))):
            return False, "Windows rejected the remote mouse movement."
        return True, None

    if action == "click":
        button = event.get("button")
        flags = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010)}
        if button not in flags:
            return False, "Unsupported remote mouse button."
        down, up = flags[button]
        user32.mouse_event(down, 0, 0, 0, 0)
        user32.mouse_event(up, 0, 0, 0, 0)
        return True, None

    if action == "key":
        virtual_key = event.get("key")
        pressed = event.get("pressed")
        if (
            isinstance(virtual_key, bool)
            or not isinstance(virtual_key, int)
            or not 0x08 <= virtual_key <= 0xFE
            or not isinstance(pressed, bool)
        ):
            return False, "Invalid remote keyboard event."
        user32.keybd_event(virtual_key, 0, 0 if pressed else 0x0002, 0)
        return True, None

    return False, "Unsupported remote input action."

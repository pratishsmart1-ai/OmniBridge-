"""Input and path validation helpers."""

from __future__ import annotations

import os
import re
from pathlib import Path

_SERIAL_PATTERN = re.compile(r"^[A-Za-z0-9._:-]+$")


def validate_serial(serial: str) -> bool:
    """Return True if an ADB device serial contains only safe characters."""
    if not serial or not isinstance(serial, str):
        return False
    return bool(_SERIAL_PATTERN.fullmatch(serial.strip()))


def validate_executable_path(path_str: str | None) -> tuple[bool, str]:
    """Validate that a user-provided executable path exists and points to a file."""
    if not path_str or not path_str.strip():
        return False, "Path is empty."
    candidate = Path(path_str.strip()).expanduser()
    if not candidate.exists():
        return False, f"File not found: {candidate}"
    if not candidate.is_file():
        return False, f"Path is not a file: {candidate}"
    if os.name == "nt":
        if candidate.suffix.lower() not in {".exe", ".cmd", ".bat"}:
            return False, "Expected a Windows executable (.exe)."
    else:
        if not os.access(candidate, os.X_OK):
            return False, f"File is not executable: {candidate}"
    return True, str(candidate)


def sanitize_message(text: str, max_length: int = 240) -> str:
    """Normalize whitespace and cap message length for safe UI display."""
    cleaned = " ".join((text or "").split())
    if len(cleaned) <= max_length:
        return cleaned
    return cleaned[: max_length - 3].rstrip() + "..."

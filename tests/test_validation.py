"""Tests for input and executable path validation."""

from __future__ import annotations

from pathlib import Path

from utils.validation import sanitize_message, validate_executable_path, validate_serial


def test_validate_serial_accepts_typical_serials() -> None:
    assert validate_serial("R5CW12345AB") is True
    assert validate_serial("emulator-5554") is True
    assert validate_serial("192.168.1.10:5555") is True


def test_validate_serial_rejects_unsafe_strings() -> None:
    assert validate_serial("") is False
    assert validate_serial("   ") is False
    assert validate_serial("abc; rm -rf /") is False
    assert validate_serial("abc && whoami") is False
    assert validate_serial("abc\ndef") is False


def test_validate_executable_path_missing_and_dir(tmp_path: Path) -> None:
    ok, msg = validate_executable_path("")
    assert ok is False
    assert "empty" in msg.lower()

    ok, msg = validate_executable_path(str(tmp_path / "nope.exe"))
    assert ok is False
    assert "not found" in msg.lower()

    ok, msg = validate_executable_path(str(tmp_path))
    assert ok is False
    assert "not a file" in msg.lower()


def test_validate_executable_path_checks_windows_suffix(tmp_path: Path) -> None:
    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("hello", encoding="utf-8")
    ok, _ = validate_executable_path(str(txt_file))
    assert ok is False

    exe_file = tmp_path / "adb.exe"
    exe_file.write_bytes(b"")
    ok, resolved = validate_executable_path(str(exe_file))
    assert ok is True
    assert resolved == str(exe_file)


def test_sanitize_message_normalizes_and_truncates() -> None:
    assert sanitize_message("  hello   \n  world\t") == "hello world"
    long_msg = "x" * 300
    cleaned = sanitize_message(long_msg, max_length=50)
    assert len(cleaned) == 50
    assert cleaned.endswith("...")

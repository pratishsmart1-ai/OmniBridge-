"""Tests for ADB output parsing, tool detection, and device detail enrichment."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from core.adb import (
    detect_adb,
    detect_scrcpy,
    fetch_device_details,
    parse_adb_devices,
    parse_battery_info,
    parse_meminfo_total_mb,
    parse_wm_size,
)
from core.models import DeviceRecord


def test_parse_adb_devices_handles_empty_and_daemon_lines() -> None:
    output = (
        "* daemon not running; starting now at tcp:5037\r\n"
        "* daemon started successfully\r\n"
        "List of devices attached\r\n"
        "\r\n"
    )
    assert parse_adb_devices(output) == []


def test_parse_adb_devices_multiple_states() -> None:
    output = (
        "List of devices attached\n"
        "R5CW12345AB\tdevice product:a14xnsxx model:SM_A146B device:a14x transport_id:1\n"
        "ZX998877\tunauthorized transport_id:2\n"
        "OFF1234\toffline transport_id:3\n"
    )
    devices = parse_adb_devices(output)
    assert len(devices) == 3

    first = devices[0]
    assert first.serial == "R5CW12345AB"
    assert first.adb_state == "device"
    assert first.model == "SM A146B"
    assert first.transport_id == "1"
    assert first.device_code == "a14x"

    assert devices[1].serial == "ZX998877"
    assert devices[1].adb_state == "unauthorized"

    assert devices[2].serial == "OFF1234"
    assert devices[2].adb_state == "offline"


def test_parse_battery_info() -> None:
    output = """
Current Battery Service state:
  AC powered: false
  USB powered: true
  Wireless powered: false
  level: 78
  scale: 100
"""
    level, charging = parse_battery_info(output)
    assert level == 78
    assert charging is True


def test_parse_battery_info_not_charging() -> None:
    output = """
  AC powered: false
  USB powered: false
  Wireless powered: false
  level: 42
"""
    level, charging = parse_battery_info(output)
    assert level == 42
    assert charging is False


def test_parse_battery_info_missing_values() -> None:
    assert parse_battery_info("no battery data") == (None, None)


def test_detect_adb_missing_custom_path(tmp_path) -> None:
    missing = tmp_path / "adb.exe"
    status = detect_adb(str(missing))
    assert status.found is False
    assert status.source == "custom"
    assert status.error is not None


def test_detect_adb_valid_custom_path(tmp_path) -> None:
    fake_adb = tmp_path / "adb.exe"
    fake_adb.write_bytes(b"")

    mock_proc = MagicMock(
        returncode=0,
        stdout="Android Debug Bridge version 1.0.41\nVersion 35.0.2-12147458\n",
        stderr="",
    )
    with patch("core.adb.run_process", return_value=mock_proc):
        status = detect_adb(str(fake_adb))

    assert status.found is True
    assert status.version == "1.0.41"
    assert status.source == "custom"
    assert status.path == str(fake_adb)


def test_detect_scrcpy_missing_everywhere() -> None:
    with patch("core.adb.shutil.which", return_value=None), patch(
        "core.adb._common_scrcpy_candidates", return_value=[]
    ):
        status = detect_scrcpy(None)
    assert status.found is False
    assert status.source == "missing"


def test_fetch_device_details_reads_props_and_battery() -> None:
    record = DeviceRecord(serial="R5CW12345AB", adb_state="device")

    responses = {
        "ro.product.model": "SM-A146B\n",
        "ro.product.manufacturer": "samsung\n",
        "ro.build.version.release": "14\n",
        "ro.build.version.sdk": "34\n",
    }

    def fake_run_adb(_adb_path, args, timeout=5.0):
        if "getprop" in args:
            prop = args[-1].strip("'")
            return MagicMock(returncode=0, stdout=responses.get(prop, ""), stderr="")
        if "battery" in args:
            return MagicMock(
                returncode=0,
                stdout="  USB powered: true\n  level: 85\n",
                stderr="",
            )
        if "/proc/meminfo" in args:
            return MagicMock(
                returncode=0,
                stdout="MemTotal:        7812500 kB\nMemFree:         2000000 kB\n",
                stderr="",
            )
        if "wm" in args and "size" in args:
            return MagicMock(
                returncode=0,
                stdout="Physical size: 1080x2400\n",
                stderr="",
            )
        return MagicMock(returncode=1, stdout="", stderr="unknown")

    with patch("core.adb.run_adb", side_effect=fake_run_adb):
        enriched = fetch_device_details("adb", record)

    assert enriched.model == "SM-A146B"
    assert enriched.manufacturer == "Samsung"
    assert enriched.android_version == "14"
    assert enriched.sdk_version == "34"
    assert enriched.total_ram_mb == 7629
    assert enriched.screen_width == 1080
    assert enriched.screen_height == 2400
    assert enriched.battery_level == 85
    assert enriched.battery_charging is True


def test_parse_meminfo_total_mb() -> None:
    assert parse_meminfo_total_mb("MemTotal:        3812352 kB\n") == 3723
    assert parse_meminfo_total_mb("MemTotal:       11900000 kB\n") == 11621
    assert parse_meminfo_total_mb("no meminfo") is None
    assert parse_meminfo_total_mb("MemTotal: 0 kB\n") is None


def test_parse_wm_size_physical_and_override() -> None:
    assert parse_wm_size("Physical size: 1080x2400\n") == (1080, 2400)
    assert parse_wm_size("Physical size: 1440x3200\nOverride size: 1080x2400\n") == (1080, 2400)
    assert parse_wm_size("no size here") == (None, None)


def test_fetch_device_details_skips_unauthorized() -> None:
    record = DeviceRecord(serial="R5CW12345AB", adb_state="unauthorized")
    with patch("core.adb.run_adb") as mock_run:
        result = fetch_device_details("adb", record)
    mock_run.assert_not_called()
    assert result == record

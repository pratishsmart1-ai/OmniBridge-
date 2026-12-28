"""Tests for secure local-network ADB discovery and pairing."""

from __future__ import annotations

import subprocess
from unittest.mock import MagicMock, patch

from core.wifi_adb import (
    connect_adb_device,
    disconnect_adb_device,
    is_wifi_adb_serial,
    pair_adb_device,
    parse_mdns_services,
    validate_private_address,
)


def test_validate_private_address_rejects_public_and_non_ipv4_hosts() -> None:
    assert validate_private_address("192.168.1.8") == "192.168.1.8"
    assert validate_private_address("10.0.0.2") == "10.0.0.2"

    for host in (
        "8.8.8.8",
        "100.64.0.1",
        "localhost",
        "127.0.0.1",
        "224.0.0.1",
        "2001:db8::1",
    ):
        try:
            validate_private_address(host)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected {host!r} to be rejected.")


def test_wifi_serial_detection_does_not_confuse_usb_serials() -> None:
    assert is_wifi_adb_serial("192.168.1.8:5555")
    assert not is_wifi_adb_serial("SERIAL:REVISION")
    assert not is_wifi_adb_serial("8.8.8.8:5555")


def test_parse_mdns_services_keeps_local_tls_endpoints_only() -> None:
    services = parse_mdns_services(
        "List of discovered mdns services\n"
        "adb-device _adb-tls-pairing._tcp 192.168.1.8:37123\n"
        "adb-device _adb-tls-connect._tcp. 192.168.1.8:45678\n"
        "adb-public _adb-tls-connect._tcp 8.8.8.8:45678\n"
        "not-an-adb-service _adb._tcp 192.168.1.9:5555\n"
        "bad-port _adb-tls-connect._tcp 192.168.1.9:70000\n"
    )
    assert [(service.service_type, service.endpoint) for service in services] == [
        ("pairing", "192.168.1.8:37123"),
        ("connect", "192.168.1.8:45678"),
    ]
    assert services[0].is_pairing
    assert not services[1].is_pairing


def test_pairing_requires_six_digit_code_before_running_adb() -> None:
    with patch("core.wifi_adb.run_process") as run:
        ok, message = pair_adb_device("adb.exe", "8.8.8.8", 37123, "123456")
    assert not ok and "private" in message.lower()
    run.assert_not_called()

    with patch("core.wifi_adb.run_process") as run:
        ok, message = pair_adb_device("adb.exe", "192.168.1.8", 37123, "12345")
    assert not ok and "six-digit" in message
    run.assert_not_called()


def test_pair_and_connect_use_argument_lists_and_surface_adb_errors() -> None:
    success = MagicMock(returncode=0, stdout="Successfully paired to 192.168.1.8:37123\n", stderr="")
    with patch("core.wifi_adb.run_process", return_value=success) as run:
        ok, message = pair_adb_device("adb.exe", "192.168.1.8", 37123, "123456")
    assert ok and "Successfully paired" in message
    assert run.call_args.args[0] == ["adb.exe", "pair", "192.168.1.8:37123", "123456"]
    assert run.call_args.kwargs["timeout"] == 30.0

    failure = MagicMock(returncode=1, stdout="", stderr="failed to connect")
    with patch("core.wifi_adb.run_process", return_value=failure) as run:
        ok, message = connect_adb_device("adb.exe", "192.168.1.8", 45678)
    assert not ok and "failed to connect" in message
    assert run.call_args.args[0] == ["adb.exe", "connect", "192.168.1.8:45678"]


def test_disconnect_targets_only_the_requested_endpoint() -> None:
    success = MagicMock(returncode=0, stdout="disconnected 192.168.1.8:45678", stderr="")
    with patch("core.wifi_adb.run_process", return_value=success) as run:
        ok, _ = disconnect_adb_device("adb.exe", "192.168.1.8", 45678)
    assert ok
    assert run.call_args.args[0] == ["adb.exe", "disconnect", "192.168.1.8:45678"]


def test_pairing_timeout_is_reported() -> None:
    with patch(
        "core.wifi_adb.run_process",
        side_effect=subprocess.TimeoutExpired(["adb.exe"], timeout=30.0),
    ):
        ok, message = pair_adb_device("adb.exe", "192.168.1.8", 37123, "123456")
    assert not ok
    assert "timed out" in message.lower()

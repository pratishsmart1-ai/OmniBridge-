"""Secure local-network Android connections through ADB Wireless Debugging."""

from __future__ import annotations

import ipaddress
import re
import subprocess
import time
from dataclasses import dataclass

from core.adb import run_adb, run_process
from utils.validation import sanitize_message, validate_serial

_MDNS_LINE_RE = re.compile(
    r"^(?P<name>\S+)\s+"
    r"(?P<service>_adb-tls-(?:connect|pairing)\._tcp\.?)\s+"
    r"(?P<endpoint>\S+)$"
)
_PRIVATE_IPV4_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)


@dataclass(frozen=True)
class WifiAdbService:
    """An ADB TLS pairing or connection endpoint advertised with local mDNS."""

    name: str
    service_type: str
    host: str
    port: int

    @property
    def is_pairing(self) -> bool:
        return self.service_type == "pairing"

    @property
    def endpoint(self) -> str:
        return f"{self.host}:{self.port}"


def validate_private_address(host: str) -> str:
    """Return a normalized private IPv4 address or raise ValueError."""
    if not isinstance(host, str) or not host.strip():
        raise ValueError("Enter a valid private IPv4 address on the same local network.")
    try:
        address = ipaddress.ip_address(host.strip())
    except ValueError as exc:
        raise ValueError("Enter a valid private IPv4 address on the same local network.") from exc
    if (
        not isinstance(address, ipaddress.IPv4Address)
        or not any(address in network for network in _PRIVATE_IPV4_NETWORKS)
        or address.is_loopback
        or address.is_multicast
        or address.is_unspecified
        or address.is_reserved
    ):
        raise ValueError("Wi-Fi ADB only accepts private IPv4 addresses on the local network.")
    return str(address)


def _validate_port(port: int) -> int:
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("Enter a valid port number between 1 and 65535.")
    return port


def is_wifi_adb_serial(serial: str) -> bool:
    """Recognize an ADB TCP serial that points at a private IPv4 endpoint."""
    host, separator, raw_port = serial.rpartition(":")
    if not separator or not raw_port.isdecimal():
        return False
    try:
        validate_private_address(host)
        _validate_port(int(raw_port))
    except ValueError:
        return False
    return True


def parse_mdns_services(output: str) -> list[WifiAdbService]:
    """Parse ADB's TLS mDNS services, ignoring non-local or malformed endpoints."""
    services: list[WifiAdbService] = []
    for line in (output or "").splitlines():
        match = _MDNS_LINE_RE.fullmatch(line.strip())
        if match is None:
            continue

        host, separator, raw_port = match.group("endpoint").rpartition(":")
        if not separator or not raw_port.isdecimal():
            continue
        try:
            address = validate_private_address(host)
            port = _validate_port(int(raw_port))
        except ValueError:
            continue

        service = match.group("service").rstrip(".").rsplit("-", 1)[-1].split(".", 1)[0]
        services.append(
            WifiAdbService(
                name=match.group("name"),
                service_type=service,
                host=address,
                port=port,
            )
        )
    return services


def discover_adb_services(
    adb_path: str,
    timeout: float = 8.0,
) -> tuple[list[WifiAdbService], str | None]:
    """Discover Android Wireless Debugging endpoints advertised on the local network."""
    try:
        process = run_process([adb_path, "mdns", "services"], timeout=timeout)
    except FileNotFoundError:
        return [], f"ADB executable not found: {adb_path}"
    except subprocess.TimeoutExpired:
        return [], "ADB timed out while discovering Wi-Fi devices."
    except OSError as exc:
        return [], sanitize_message(str(exc))

    if process.returncode != 0:
        error = sanitize_message((process.stderr or process.stdout or "").strip())
        return [], error or f"ADB mDNS discovery exited with code {process.returncode}."
    return parse_mdns_services(process.stdout or ""), None


def pair_adb_device(
    adb_path: str,
    host: str,
    pairing_port: int,
    pairing_code: str,
    timeout: float = 30.0,
) -> tuple[bool, str]:
    """Pair with Android's user-approved six-digit Wireless Debugging code."""
    try:
        address = validate_private_address(host)
        port = _validate_port(pairing_port)
    except ValueError as exc:
        return False, str(exc)
    if not isinstance(pairing_code, str) or not re.fullmatch(r"\d{6}", pairing_code):
        return False, "Enter the six-digit pairing code shown by Android Wireless Debugging."

    try:
        process = run_process(
            [adb_path, "pair", f"{address}:{port}", pairing_code],
            timeout=timeout,
        )
    except FileNotFoundError:
        return False, f"ADB executable not found: {adb_path}"
    except subprocess.TimeoutExpired:
        return False, "ADB pairing timed out. Check the code and pairing port on the phone."
    except OSError as exc:
        return False, sanitize_message(str(exc))

    result = sanitize_message((process.stdout or process.stderr or "").strip())
    if process.returncode != 0:
        return False, result or f"ADB pairing failed with code {process.returncode}."
    return True, result or "Paired with Android Wireless Debugging."


def connect_adb_device(
    adb_path: str,
    host: str,
    connection_port: int,
    timeout: float = 10.0,
) -> tuple[bool, str]:
    """Connect ADB to a paired Android Wireless Debugging endpoint."""
    try:
        address = validate_private_address(host)
        port = _validate_port(connection_port)
    except ValueError as exc:
        return False, str(exc)

    try:
        process = run_process(
            [adb_path, "connect", f"{address}:{port}"],
            timeout=timeout,
        )
    except FileNotFoundError:
        return False, f"ADB executable not found: {adb_path}"
    except subprocess.TimeoutExpired:
        return False, "ADB connection timed out. Check the phone's Wireless Debugging port."
    except OSError as exc:
        return False, sanitize_message(str(exc))

    result = sanitize_message((process.stdout or process.stderr or "").strip())
    if process.returncode != 0:
        return False, result or f"ADB connection failed with code {process.returncode}."
    return True, result or f"Connected to {address}:{port}."


def disconnect_adb_device(
    adb_path: str,
    host: str,
    connection_port: int,
    timeout: float = 8.0,
) -> tuple[bool, str]:
    """Disconnect only the selected Wi-Fi ADB endpoint."""
    try:
        address = validate_private_address(host)
        port = _validate_port(connection_port)
    except ValueError as exc:
        return False, str(exc)

    try:
        process = run_process(
            [adb_path, "disconnect", f"{address}:{port}"],
            timeout=timeout,
        )
    except FileNotFoundError:
        return False, f"ADB executable not found: {adb_path}"
    except subprocess.TimeoutExpired:
        return False, "ADB timed out while disconnecting the Wi-Fi device."
    except OSError as exc:
        return False, sanitize_message(str(exc))

    result = sanitize_message((process.stdout or process.stderr or "").strip())
    if process.returncode != 0:
        return False, result or f"ADB disconnect failed with code {process.returncode}."
    return True, result or f"Disconnected from {address}:{port}."


def measure_adb_latency_ms(adb_path: str, serial: str, timeout: float = 3.0) -> float | None:
    """Measure an ADB round trip to an authorized device; return None when unreachable."""
    if not validate_serial(serial):
        return None
    started = time.monotonic()
    try:
        process = run_adb(adb_path, ["-s", serial, "shell", "true"], timeout=timeout)
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None
    if process.returncode != 0:
        return None
    return round((time.monotonic() - started) * 1000, 1)

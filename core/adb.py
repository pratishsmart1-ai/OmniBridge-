"""Safe ADB and scrcpy CLI detection, parsing, and device queries."""

from __future__ import annotations

import logging
import os
import re
import shlex
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from core.models import DeviceRecord, ToolStatus
from utils.validation import sanitize_message, validate_executable_path, validate_serial

logger = logging.getLogger(__name__)

_BATTERY_LEVEL_RE = re.compile(r"^\s*level:\s*(\d+)\s*$", re.MULTILINE)
_POWERED_RE = re.compile(r"^\s*(AC|USB|Wireless)\s+powered:\s*(true|false)\s*$", re.MULTILINE | re.IGNORECASE)
_MEM_TOTAL_RE = re.compile(r"^\s*MemTotal:\s*(\d+)\s*kB\s*$", re.MULTILINE | re.IGNORECASE)
_WM_OVERRIDE_RE = re.compile(r"Override size:\s*(\d+)\s*x\s*(\d+)", re.IGNORECASE)
_WM_PHYSICAL_RE = re.compile(r"Physical size:\s*(\d+)\s*x\s*(\d+)", re.IGNORECASE)
_ADB_VERSION_RE = re.compile(r"Android Debug Bridge version\s+([^\r\n]+)", re.IGNORECASE)
_SCRCPY_VERSION_RE = re.compile(r"scrcpy\s+([0-9][^\s\r\n]*)", re.IGNORECASE)


def _subprocess_kwargs(timeout: float) -> dict:
    """Common subprocess options: no shell window on Windows, safe UTF-8 decoding."""
    kwargs: dict = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "shell": False,
    }
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if creationflags:
            kwargs["creationflags"] = creationflags
    return kwargs


def _winget_package_candidates(package_prefix: str, exe_name: str) -> list[Path]:
    """Search %LOCALAPPDATA%\\Microsoft\\WinGet\\Packages for a portable package executable."""
    local_app = os.environ.get("LOCALAPPDATA", "")
    if not local_app:
        return []
    packages_dir = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
    if not packages_dir.is_dir():
        return []
    found: list[Path] = []
    try:
        for pkg in sorted(packages_dir.iterdir()):
            if not pkg.is_dir() or not pkg.name.lower().startswith(package_prefix.lower()):
                continue
            for match in sorted(pkg.rglob(exe_name)):
                if match.is_file():
                    found.append(match)
    except OSError:
        return []
    return found


def _common_adb_candidates() -> list[Path]:
    """Return common Windows/POSIX installation locations for adb."""
    candidates: list[Path] = []
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "")
        user_profile = os.environ.get("USERPROFILE", "")
        if local_app:
            candidates.append(Path(local_app) / "Android" / "Sdk" / "platform-tools" / "adb.exe")
            candidates.append(Path(local_app) / "Microsoft" / "WinGet" / "Links" / "adb.exe")
            candidates.extend(_winget_package_candidates("Google.PlatformTools", "adb.exe"))
        if user_profile:
            candidates.append(Path(user_profile) / "scoop" / "shims" / "adb.exe")
        candidates.extend(
            [
                Path(r"C:\platform-tools\adb.exe"),
                Path(r"C:\adb\adb.exe"),
                Path(r"C:\Program Files\platform-tools\adb.exe"),
                Path(r"C:\ProgramData\chocolatey\bin\adb.exe"),
            ]
        )
    return candidates


def _common_scrcpy_candidates() -> list[Path]:
    """Return common Windows/POSIX installation locations for scrcpy."""
    candidates: list[Path] = []
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "")
        user_profile = os.environ.get("USERPROFILE", "")
        if local_app:
            candidates.append(Path(local_app) / "Microsoft" / "WinGet" / "Links" / "scrcpy.exe")
            candidates.extend(_winget_package_candidates("Genymobile.scrcpy", "scrcpy.exe"))
        if user_profile:
            candidates.append(Path(user_profile) / "scoop" / "shims" / "scrcpy.exe")
        candidates.extend(
            [
                Path(r"C:\scrcpy\scrcpy.exe"),
                Path(r"C:\Program Files\scrcpy\scrcpy.exe"),
                Path(r"C:\ProgramData\chocolatey\bin\scrcpy.exe"),
            ]
        )
    return candidates


def run_process(args: list[str], timeout: float = 5.0) -> subprocess.CompletedProcess[str]:
    """Execute a program with an argument list (never shell=True)."""
    if not args:
        raise ValueError("Argument list must not be empty.")
    return subprocess.run(args, **_subprocess_kwargs(timeout))


def run_adb(adb_path: str, args: list[str], timeout: float = 5.0) -> subprocess.CompletedProcess[str]:
    """Run an adb subcommand with list arguments."""
    return run_process([adb_path, *args], timeout=timeout)


def _probe_version(
    executable: str,
    version_args: list[str],
    pattern: re.Pattern[str],
) -> tuple[bool, str | None, str | None]:
    """Run a tool's version command to confirm it executes and extract its version."""
    try:
        proc = run_process([executable, *version_args], timeout=5.0)
    except FileNotFoundError:
        return False, None, f"Executable not found: {executable}"
    except subprocess.TimeoutExpired:
        return False, None, "Timed out while checking tool version."
    except OSError as exc:
        return False, None, sanitize_message(str(exc))

    combined = f"{proc.stdout or ''}\n{proc.stderr or ''}".strip()
    if proc.returncode != 0 and not combined:
        return False, None, f"Exited with code {proc.returncode}."

    match = pattern.search(combined)
    if match:
        return True, match.group(1).strip(), None

    first_line = combined.splitlines()[0].strip() if combined else None
    if proc.returncode == 0:
        return True, first_line, None
    return False, None, sanitize_message(first_line or f"Exited with code {proc.returncode}.")


def _detect_tool(
    name: str,
    custom_path: str | None,
    common_candidates: list[Path],
    version_args: list[str],
    version_pattern: re.Pattern[str],
) -> ToolStatus:
    """Locate and verify an external CLI tool using custom path, PATH, then common folders."""
    if custom_path and custom_path.strip():
        ok, resolved_or_err = validate_executable_path(custom_path)
        if not ok:
            return ToolStatus(
                name=name,
                found=False,
                path=custom_path.strip(),
                source="custom",
                error=resolved_or_err,
            )
        verified, version, err = _probe_version(resolved_or_err, version_args, version_pattern)
        if not verified:
            return ToolStatus(
                name=name,
                found=False,
                path=resolved_or_err,
                source="custom",
                error=err or f"Unable to run {name}.",
            )
        return ToolStatus(
            name=name,
            found=True,
            path=resolved_or_err,
            version=version,
            source="custom",
        )

    on_path = shutil.which(name)
    if on_path:
        verified, version, err = _probe_version(on_path, version_args, version_pattern)
        if verified:
            return ToolStatus(
                name=name,
                found=True,
                path=on_path,
                version=version,
                source="path",
            )
        logger.warning("Found %s on PATH (%s) but failed to execute: %s", name, on_path, err)

    for candidate in common_candidates:
        if candidate.is_file():
            verified, version, err = _probe_version(str(candidate), version_args, version_pattern)
            if verified:
                return ToolStatus(
                    name=name,
                    found=True,
                    path=str(candidate),
                    version=version,
                    source="common",
                )
            logger.warning("Found %s at %s but failed to execute: %s", name, candidate, err)

    return ToolStatus(
        name=name,
        found=False,
        source="missing",
        error=f"{name} was not found on PATH or in common install locations.",
    )


def detect_adb(custom_path: str | None = None) -> ToolStatus:
    """Detect ADB and read its version."""
    return _detect_tool(
        name="adb",
        custom_path=custom_path,
        common_candidates=_common_adb_candidates(),
        version_args=["version"],
        version_pattern=_ADB_VERSION_RE,
    )


def detect_scrcpy(custom_path: str | None = None) -> ToolStatus:
    """Detect scrcpy and read its version."""
    return _detect_tool(
        name="scrcpy",
        custom_path=custom_path,
        common_candidates=_common_scrcpy_candidates(),
        version_args=["--version"],
        version_pattern=_SCRCPY_VERSION_RE,
    )


def parse_adb_devices(output: str) -> list[DeviceRecord]:
    """Parse output from `adb devices -l` into DeviceRecord entries."""
    devices: list[DeviceRecord] = []
    for raw_line in (output or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("List of devices attached"):
            continue
        if line.startswith("*"):
            # Daemon startup/info messages such as "* daemon not running; starting now at tcp:5037"
            continue

        parts = line.split()
        if len(parts) < 2:
            continue

        serial = parts[0]
        adb_state = parts[1].lower()
        extras: dict[str, str] = {}
        for token in parts[2:]:
            if ":" in token:
                key, value = token.split(":", 1)
                extras[key] = value

        model = extras.get("model")
        if model:
            model = model.replace("_", " ")

        devices.append(
            DeviceRecord(
                serial=serial,
                adb_state=adb_state,
                model=model,
                transport_id=extras.get("transport_id"),
                product=extras.get("product"),
                device_code=extras.get("device"),
            )
        )
    return devices


def parse_battery_info(output: str) -> tuple[int | None, bool | None]:
    """Parse battery percentage and charging status from `adb shell dumpsys battery`."""
    level: int | None = None
    match = _BATTERY_LEVEL_RE.search(output or "")
    if match:
        parsed = int(match.group(1))
        if 0 <= parsed <= 100:
            level = parsed

    powered_flags = _POWERED_RE.findall(output or "")
    charging: bool | None = None
    if powered_flags:
        charging = any(value.lower() == "true" for _, value in powered_flags)

    return level, charging


def parse_meminfo_total_mb(output: str) -> int | None:
    """Parse total RAM in MiB from `adb shell cat /proc/meminfo`."""
    match = _MEM_TOTAL_RE.search(output or "")
    if not match:
        return None
    kb = int(match.group(1))
    if kb <= 0:
        return None
    return max(1, round(kb / 1024))


def parse_wm_size(output: str) -> tuple[int | None, int | None]:
    """Parse screen width and height from `adb shell wm size`.

    Prefers Override size when present, otherwise uses Physical size.
    """
    text = output or ""
    match = _WM_OVERRIDE_RE.search(text) or _WM_PHYSICAL_RE.search(text)
    if not match:
        return None, None
    width, height = int(match.group(1)), int(match.group(2))
    if width <= 0 or height <= 0:
        return None, None
    return width, height


def fetch_ram_mb(adb_path: str, serial: str) -> int | None:
    """Read total phone RAM in MiB via `adb -s <serial> shell cat /proc/meminfo`."""
    if not validate_serial(serial):
        return None
    try:
        proc = run_adb(adb_path, ["-s", serial, "shell", "cat", "/proc/meminfo"], timeout=4.0)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode != 0:
        return None
    return parse_meminfo_total_mb(proc.stdout or "")


def fetch_screen_size(adb_path: str, serial: str) -> tuple[int | None, int | None]:
    """Read phone screen size via `adb -s <serial> shell wm size`."""
    if not validate_serial(serial):
        return None, None
    try:
        proc = run_adb(adb_path, ["-s", serial, "shell", "wm", "size"], timeout=4.0)
    except (subprocess.TimeoutExpired, OSError):
        return None, None
    if proc.returncode != 0:
        return None, None
    return parse_wm_size(proc.stdout or "")


def list_devices(adb_path: str) -> tuple[list[DeviceRecord], str | None]:
    """Query `adb devices -l`. Returns (devices, error_message)."""
    try:
        proc = run_adb(adb_path, ["devices", "-l"], timeout=6.0)
    except FileNotFoundError:
        return [], f"ADB executable not found: {adb_path}"
    except subprocess.TimeoutExpired:
        return [], "ADB timed out while checking connected devices."
    except OSError as exc:
        return [], sanitize_message(str(exc))

    if proc.returncode != 0:
        err = sanitize_message((proc.stderr or proc.stdout or "").strip())
        return [], err or f"ADB exited with code {proc.returncode}."

    return parse_adb_devices(proc.stdout or ""), None


def _adb_shell_prop(adb_path: str, serial: str, prop_name: str) -> str | None:
    """Safely read an Android system property via `adb -s <serial> shell getprop <prop>`."""
    if not validate_serial(serial):
        return None
    quoted_prop = shlex.quote(prop_name)
    try:
        proc = run_adb(adb_path, ["-s", serial, "shell", "getprop", quoted_prop], timeout=4.0)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode != 0:
        return None
    value = (proc.stdout or "").strip()
    return value if value else None


def fetch_battery(adb_path: str, record: DeviceRecord) -> DeviceRecord:
    """Return the record with a fresh battery reading, or unchanged if the query fails."""
    if record.adb_state != "device" or not validate_serial(record.serial):
        return record
    try:
        proc = run_adb(adb_path, ["-s", record.serial, "shell", "dumpsys", "battery"], timeout=5.0)
    except (subprocess.TimeoutExpired, OSError):
        return record
    if proc.returncode != 0:
        return record
    level, charging = parse_battery_info(proc.stdout or "")
    return replace(record, battery_level=level, battery_charging=charging)


def fetch_device_details(
    adb_path: str,
    record: DeviceRecord,
    should_stop: Callable[[], bool] = lambda: False,
) -> DeviceRecord:
    """Enrich a connected DeviceRecord with model, manufacturer, Android version, and battery.

    ``should_stop`` is checked between ADB calls so the app can close promptly.
    """
    if record.adb_state != "device" or not validate_serial(record.serial):
        return record

    props: dict[str, str | None] = {}
    for name in (
        "ro.product.model",
        "ro.product.manufacturer",
        "ro.build.version.release",
        "ro.build.version.sdk",
    ):
        if should_stop():
            return record
        props[name] = _adb_shell_prop(adb_path, record.serial, name)

    manufacturer = props["ro.product.manufacturer"]
    if manufacturer and manufacturer.islower():
        manufacturer = manufacturer.title()

    enriched = replace(
        record,
        model=props["ro.product.model"] or record.model,
        manufacturer=manufacturer,
        android_version=props["ro.build.version.release"],
        sdk_version=props["ro.build.version.sdk"],
    )
    if should_stop():
        return enriched

    total_ram_mb = fetch_ram_mb(adb_path, record.serial)
    if should_stop():
        return replace(enriched, total_ram_mb=total_ram_mb)

    screen_width, screen_height = fetch_screen_size(adb_path, record.serial)
    enriched = replace(
        enriched,
        total_ram_mb=total_ram_mb,
        screen_width=screen_width,
        screen_height=screen_height,
    )
    return enriched if should_stop() else fetch_battery(adb_path, enriched)


# Safe Android navigation keycodes for `adb shell input keyevent`.
KEYEVENT_HOME = "3"
KEYEVENT_BACK = "4"
KEYEVENT_APP_SWITCH = "187"
_ALLOWED_KEYEVENTS = frozenset({KEYEVENT_HOME, KEYEVENT_BACK, KEYEVENT_APP_SWITCH})
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def build_unique_screenshot_path(
    folder: Path,
    prefix: str = "droiddesk_screenshot",
    now: datetime | None = None,
) -> Path:
    """Generate a screenshot PNG path inside folder without overwriting existing files."""
    stamp = (now or datetime.now()).strftime("%Y%m%d_%H%M%S")
    candidate = folder / f"{prefix}_{stamp}.png"
    counter = 2
    while candidate.exists():
        candidate = folder / f"{prefix}_{stamp}_{counter}.png"
        counter += 1
    return candidate


def take_screenshot(
    adb_path: str,
    serial: str,
    output_dir: Path,
    timeout: float = 12.0,
) -> tuple[bool, Path | None, str | None]:
    """Capture a PNG screenshot via `adb -s <serial> exec-out screencap -p` (never shell=True)."""
    if not validate_serial(serial):
        return False, None, "Invalid device serial number."

    kwargs: dict = {
        "capture_output": True,
        "text": False,
        "timeout": timeout,
        "shell": False,
    }
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if creationflags:
            kwargs["creationflags"] = creationflags

    try:
        proc = subprocess.run([adb_path, "-s", serial, "exec-out", "screencap", "-p"], **kwargs)
    except FileNotFoundError:
        return False, None, f"ADB executable not found: {adb_path}"
    except subprocess.TimeoutExpired:
        return False, None, "Timed out while taking screenshot."
    except OSError as exc:
        return False, None, sanitize_message(str(exc))

    if proc.returncode != 0:
        err_text = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
        return False, None, sanitize_message(err_text or f"screencap exited with code {proc.returncode}.")

    data = proc.stdout or b""
    if not data.startswith(_PNG_SIGNATURE):
        return False, None, "Phone did not return a valid PNG image (some screens block capture)."

    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        target = build_unique_screenshot_path(output_dir)
        # Exclusive create ensures we never overwrite an existing file.
        with open(target, "xb") as fh:
            fh.write(data)
    except OSError as exc:
        return False, None, sanitize_message(str(exc))

    return True, target, None


def send_keyevent(
    adb_path: str,
    serial: str,
    keycode: str,
    timeout: float = 5.0,
) -> tuple[bool, str | None]:
    """Send an allowed navigation keyevent via `adb -s <serial> shell input keyevent`."""
    if not validate_serial(serial):
        return False, "Invalid device serial number."
    if keycode not in _ALLOWED_KEYEVENTS:
        return False, "Unsupported keyevent."
    try:
        proc = run_adb(adb_path, ["-s", serial, "shell", "input", "keyevent", keycode], timeout=timeout)
    except FileNotFoundError:
        return False, f"ADB executable not found: {adb_path}"
    except subprocess.TimeoutExpired:
        return False, "Timed out sending button press."
    except OSError as exc:
        return False, sanitize_message(str(exc))

    if proc.returncode != 0:
        err = sanitize_message((proc.stderr or proc.stdout or "").strip())
        return False, err or f"Keyevent failed with code {proc.returncode}."
    return True, None

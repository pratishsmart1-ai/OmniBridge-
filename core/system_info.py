"""Zero-dependency host laptop hardware info helpers (stdlib only)."""

from __future__ import annotations

import ctypes
import logging
import os
import platform
from dataclasses import dataclass

logger = logging.getLogger(__name__)


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


@dataclass(frozen=True)
class LaptopSpecs:
    """Host laptop hardware and OS specs. Unknown values are None (never guessed)."""

    processor: str | None = None
    installed_ram_mb: int | None = None
    usable_ram_mb: int | None = None
    graphics: str | None = None
    windows_version: str | None = None
    screen_resolution: str | None = None


def format_ram_gb(mb: int | None) -> str:
    """Format a RAM size in MiB as GB, or 'Unknown' when unavailable."""
    if mb is None or mb <= 0:
        return "Unknown"
    return f"{mb / 1024:.1f} GB"


def get_installed_ram_mb() -> int | None:
    """Return physically installed RAM in MiB via Windows SMBIOS API, or None."""
    if os.name == "nt":
        try:
            kb = ctypes.c_ulonglong(0)
            if ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(kb)):
                if kb.value > 0:
                    return max(1, round(kb.value / 1024))
        except (AttributeError, OSError, ValueError) as exc:
            logger.warning("Failed to query installed RAM: %s", exc)
    return None


def get_usable_ram_mb() -> int | None:
    """Return OS-usable physical RAM in MiB, or None on failure."""
    if os.name == "nt":
        try:
            stat = _MemoryStatusEx()
            stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                if stat.ullTotalPhys > 0:
                    return max(1, round(stat.ullTotalPhys / (1024 * 1024)))
        except (AttributeError, OSError, ValueError) as exc:
            logger.warning("Failed to query usable RAM via GlobalMemoryStatusEx: %s", exc)
        return None

    # POSIX fallback for non-Windows environments.
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        return max(1, round(int(parts[1]) / 1024))
    except OSError as exc:
        logger.warning("Failed to read /proc/meminfo: %s", exc)
    return None


def get_laptop_ram_mb() -> int | None:
    """Return installed RAM in MiB if readable, otherwise usable RAM, else None."""
    installed = get_installed_ram_mb()
    if installed is not None:
        return installed
    return get_usable_ram_mb()


def get_processor_name() -> str | None:
    """Read processor name from the Windows registry or platform module."""
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            ) as key:
                value, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                cleaned = " ".join(str(value).split())
                if cleaned:
                    return cleaned
        except OSError as exc:
            logger.warning("Failed to read processor name from registry: %s", exc)
    proc = " ".join(platform.processor().split())
    return proc or None


def get_graphics_name() -> str | None:
    """Read display adapter name(s) from the Windows registry."""
    if os.name != "nt":
        return None
    names: list[str] = []
    try:
        import winreg

        base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root:
            idx = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(root, idx)
                    idx += 1
                except OSError:
                    break
                if not sub_name.isdigit():
                    continue
                try:
                    with winreg.OpenKey(root, sub_name) as sub:
                        desc, _ = winreg.QueryValueEx(sub, "DriverDesc")
                        cleaned = " ".join(str(desc).split())
                        if cleaned and cleaned not in names:
                            names.append(cleaned)
                except OSError:
                    continue
    except OSError as exc:
        logger.warning("Failed to read graphics name from registry: %s", exc)
    return ", ".join(names) if names else None


def get_windows_version() -> str | None:
    """Read Windows version string via stdlib platform."""
    system = platform.system().strip()
    release = platform.release().strip()
    version = platform.version().strip()
    if not system and not release and not version:
        return None
    if system == "Windows" and release:
        build = version.split(".")[-1] if version else ""
        if build.isdigit():
            return f"Windows {release} (Build {build})"
        return f"Windows {release}"
    parts = [p for p in (system, release, version) if p]
    return " ".join(parts) if parts else None


def read_laptop_specs(screen_resolution: str | None = None) -> LaptopSpecs:
    """Collect host laptop specs using only Python stdlib (caller supplies Qt screen resolution)."""
    return LaptopSpecs(
        processor=get_processor_name(),
        installed_ram_mb=get_installed_ram_mb(),
        usable_ram_mb=get_usable_ram_mb(),
        graphics=get_graphics_name(),
        windows_version=get_windows_version(),
        screen_resolution=screen_resolution,
    )

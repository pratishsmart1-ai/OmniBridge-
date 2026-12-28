"""Data models for device detection and connection state."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class ConnectionState(Enum):
    """High-level connection state displayed across DroidDesk."""

    NO_DEVICE = "no_device"
    DEVICE_DETECTED = "device_detected"
    AUTHORIZATION_REQUIRED = "authorization_required"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    STREAMING = "streaming"
    DISCONNECTED = "disconnected"
    ERROR = "error"

    @property
    def label(self) -> str:
        return {
            ConnectionState.NO_DEVICE: "No device",
            ConnectionState.DEVICE_DETECTED: "Device detected",
            ConnectionState.AUTHORIZATION_REQUIRED: "Authorization required",
            ConnectionState.CONNECTING: "Connecting",
            ConnectionState.CONNECTED: "Connected",
            ConnectionState.STREAMING: "Streaming",
            ConnectionState.DISCONNECTED: "Disconnected",
            ConnectionState.ERROR: "Error",
        }[self]


@dataclass(frozen=True)
class ToolStatus:
    """Availability and version details for an external CLI tool (ADB or scrcpy)."""

    name: str
    found: bool
    path: str | None = None
    version: str | None = None
    source: str = "missing"  # "custom", "path", "common", "missing"
    error: str | None = None


@dataclass(frozen=True)
class DeviceRecord:
    """Information about a single Android device reported by ADB."""

    serial: str
    adb_state: str  # "device", "unauthorized", "offline", etc.
    model: str | None = None
    manufacturer: str | None = None
    android_version: str | None = None
    sdk_version: str | None = None
    battery_level: int | None = None
    battery_charging: bool | None = None
    total_ram_mb: int | None = None
    screen_width: int | None = None
    screen_height: int | None = None
    transport_id: str | None = None
    product: str | None = None
    device_code: str | None = None

    @property
    def display_name(self) -> str:
        """Human-friendly name for selectors and headers."""
        if self.manufacturer and self.model:
            if self.model.lower().startswith(self.manufacturer.lower()):
                return self.model
            return f"{self.manufacturer} {self.model}"
        if self.model:
            return self.model
        return self.serial

    @property
    def ram_display(self) -> str:
        """Human-friendly total RAM string (e.g., '7.6 GB')."""
        if self.total_ram_mb is None or self.total_ram_mb <= 0:
            return "—"
        return f"{self.total_ram_mb / 1024:.1f} GB"

    @property
    def screen_size_display(self) -> str:
        """Human-friendly screen resolution string (e.g., '1080 × 2400')."""
        if not self.screen_width or not self.screen_height:
            return "—"
        return f"{self.screen_width} × {self.screen_height}"

    @property
    def screen_short_side(self) -> int | None:
        """Return the shorter screen dimension in pixels, if known."""
        if not self.screen_width or not self.screen_height:
            return None
        return min(self.screen_width, self.screen_height)

    @property
    def supports_audio(self) -> bool:
        """Return False only when the phone is known to be below Android 11 (API 30)."""
        if self.sdk_version:
            try:
                return int(self.sdk_version.strip()) >= 30
            except ValueError:
                pass
        if self.android_version:
            major = self.android_version.strip().split(".", 1)[0]
            try:
                return int(major) >= 11
            except ValueError:
                pass
        return True


@dataclass(frozen=True)
class ActivityEvent:
    """Single recent activity entry shown on the dashboard."""

    timestamp: str
    level: str  # "info", "warning", "error", "success"
    message: str

    @classmethod
    def now(cls, level: str, message: str) -> ActivityEvent:
        return cls(
            timestamp=datetime.now().strftime("%H:%M:%S"),
            level=level,
            message=message,
        )


@dataclass(frozen=True)
class MonitorSnapshot:
    """Immutable snapshot emitted by DeviceMonitor to the UI."""

    adb_status: ToolStatus
    scrcpy_status: ToolStatus
    state: ConnectionState
    devices: list[DeviceRecord] = field(default_factory=list)
    selected_device: DeviceRecord | None = None
    headline: str = ""
    message: str = ""
    next_step: str = ""
    error_code: str | None = None
    connection_mode: str = "usb"
    latency_ms: float | None = None

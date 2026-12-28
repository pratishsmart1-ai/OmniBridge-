"""DroidDesk configuration and persistent settings management."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

APP_NAME = "DroidDesk"
APP_TAGLINE = "Your Phone. Your Laptop. One Computer."
APP_VERSION = "0.3.0"

DEFAULT_POLL_INTERVAL_MS = 2000
MIN_POLL_INTERVAL_MS = 1000
MAX_POLL_INTERVAL_MS = 10000

logger = logging.getLogger(__name__)


def get_app_data_dir() -> Path:
    """Return the writable per-user application data directory."""
    appdata = os.environ.get("APPDATA")
    if appdata:
        base = Path(appdata) / APP_NAME
    else:
        base = Path.home() / f".{APP_NAME.lower()}"
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_log_dir() -> Path:
    """Return the directory for rotating application logs."""
    log_dir = get_app_data_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir


def get_settings_path() -> Path:
    """Return the path to the persistent JSON settings file."""
    return get_app_data_dir() / "settings.json"


@dataclass
class AppConfig:
    """User-configurable settings persisted across sessions."""

    adb_path: str | None = None
    scrcpy_path: str | None = None
    poll_interval_ms: int = DEFAULT_POLL_INTERVAL_MS
    preferred_serial: str | None = None
    log_level: str = "INFO"
    screenshot_dir: str | None = None
    device_profiles: dict[str, dict[str, Any]] = field(default_factory=dict)
    connection_mode: str = "usb"
    wifi_host: str | None = None
    wifi_port: int = 0

    def get_device_settings(self, serial: str) -> Any:
        """Return StreamSettings for the given device serial (defaults if unseen)."""
        from core.profiles import StreamSettings

        raw = self.device_profiles.get(serial) if isinstance(self.device_profiles, dict) else None
        return StreamSettings.from_dict(raw)

    def set_device_settings(self, serial: str, settings: Any) -> None:
        """Save normalized StreamSettings for the given device serial."""
        if not isinstance(self.device_profiles, dict):
            self.device_profiles = {}
        self.device_profiles[serial] = settings.to_dict()

    def normalized(self) -> AppConfig:
        """Clamp and normalize values to safe bounds."""
        from core.profiles import StreamSettings

        adb = self.adb_path.strip() if isinstance(self.adb_path, str) and self.adb_path.strip() else None
        scrcpy = (
            self.scrcpy_path.strip()
            if isinstance(self.scrcpy_path, str) and self.scrcpy_path.strip()
            else None
        )
        serial = (
            self.preferred_serial.strip()
            if isinstance(self.preferred_serial, str) and self.preferred_serial.strip()
            else None
        )
        try:
            interval = int(self.poll_interval_ms)
        except (TypeError, ValueError):
            interval = DEFAULT_POLL_INTERVAL_MS
        interval = max(MIN_POLL_INTERVAL_MS, min(MAX_POLL_INTERVAL_MS, interval))

        level = self.log_level.upper() if isinstance(self.log_level, str) else "INFO"
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
            level = "INFO"

        clean_profiles: dict[str, dict[str, Any]] = {}
        if isinstance(self.device_profiles, dict):
            for key, value in self.device_profiles.items():
                if isinstance(key, str) and key.strip() and isinstance(value, dict):
                    clean_profiles[key.strip()] = StreamSettings.from_dict(value).to_dict()

        screenshot_dir = (
            self.screenshot_dir.strip()
            if isinstance(self.screenshot_dir, str) and self.screenshot_dir.strip()
            else None
        )
        mode = self.connection_mode.strip().lower() if isinstance(self.connection_mode, str) else "usb"
        if mode not in {"usb", "wifi"}:
            mode = "usb"
        wifi_host: str | None = None
        if isinstance(self.wifi_host, str) and self.wifi_host.strip():
            try:
                from core.wifi_adb import validate_private_address

                wifi_host = validate_private_address(self.wifi_host)
            except ValueError:
                logger.warning("Ignoring invalid Wi-Fi ADB address in settings.")
        try:
            if isinstance(self.wifi_port, bool):
                raise ValueError
            wifi_port = int(self.wifi_port)
        except (TypeError, ValueError):
            wifi_port = 0
        if not 0 <= wifi_port <= 65535:
            wifi_port = 0

        return AppConfig(
            adb_path=adb,
            scrcpy_path=scrcpy,
            poll_interval_ms=interval,
            preferred_serial=serial,
            log_level=level,
            screenshot_dir=screenshot_dir,
            device_profiles=clean_profiles,
            connection_mode=mode,
            wifi_host=wifi_host,
            wifi_port=wifi_port,
        )


def load_config(path: Path | None = None) -> AppConfig:
    """Load configuration from disk, returning defaults if missing or invalid."""
    cfg_path = path or get_settings_path()
    if not cfg_path.exists():
        return AppConfig()
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            logger.warning("Settings file is not a JSON object; using defaults.")
            return AppConfig()
        allowed = {
            "adb_path": raw.get("adb_path"),
            "scrcpy_path": raw.get("scrcpy_path"),
            "poll_interval_ms": raw.get("poll_interval_ms", DEFAULT_POLL_INTERVAL_MS),
            "preferred_serial": raw.get("preferred_serial"),
            "log_level": raw.get("log_level", "INFO"),
            "screenshot_dir": raw.get("screenshot_dir"),
            "device_profiles": raw.get("device_profiles") if isinstance(raw.get("device_profiles"), dict) else {},
            "connection_mode": raw.get("connection_mode", "usb"),
            "wifi_host": raw.get("wifi_host"),
            "wifi_port": raw.get("wifi_port", 5555),
        }
        return AppConfig(**allowed).normalized()
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        logger.warning("Failed to load settings from %s: %s", cfg_path, exc)
        return AppConfig()


def save_config(config: AppConfig, path: Path | None = None) -> bool:
    """Persist configuration atomically to disk. Returns True on success."""
    cfg_path = path or get_settings_path()
    normalized = config.normalized()
    try:
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = cfg_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(asdict(normalized), indent=2), encoding="utf-8")
        tmp_path.replace(cfg_path)
        return True
    except OSError as exc:
        logger.error("Failed to save settings to %s: %s", cfg_path, exc)
        return False


def reset_config(path: Path | None = None) -> AppConfig:
    """Reset settings to defaults and persist them."""
    defaults = AppConfig()
    save_config(defaults, path=path)
    return defaults

"""Tests for config loading, normalization, saving, and resetting."""

from __future__ import annotations

import json
from pathlib import Path

from config import (
    DEFAULT_POLL_INTERVAL_MS,
    MAX_POLL_INTERVAL_MS,
    MIN_POLL_INTERVAL_MS,
    AppConfig,
    load_config,
    reset_config,
    save_config,
)


def test_load_missing_returns_defaults(tmp_path: Path) -> None:
    cfg = load_config(tmp_path / "missing.json")
    assert cfg == AppConfig()


def test_save_and_load_roundtrip(tmp_path: Path) -> None:
    cfg_path = tmp_path / "settings.json"
    original = AppConfig(
        adb_path=r"C:\platform-tools\adb.exe",
        scrcpy_path=r"C:\scrcpy\scrcpy.exe",
        poll_interval_ms=3000,
        preferred_serial="R5CW123ABC",
        log_level="debug",
    )
    assert save_config(original, cfg_path) is True
    loaded = load_config(cfg_path)
    assert loaded.adb_path == r"C:\platform-tools\adb.exe"
    assert loaded.scrcpy_path == r"C:\scrcpy\scrcpy.exe"
    assert loaded.poll_interval_ms == 3000
    assert loaded.preferred_serial == "R5CW123ABC"
    assert loaded.log_level == "DEBUG"


def test_load_corrupt_json_returns_defaults(tmp_path: Path) -> None:
    cfg_path = tmp_path / "settings.json"
    cfg_path.write_text("{not valid json", encoding="utf-8")
    assert load_config(cfg_path) == AppConfig()


def test_load_non_object_json_returns_defaults(tmp_path: Path) -> None:
    cfg_path = tmp_path / "settings.json"
    cfg_path.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
    assert load_config(cfg_path) == AppConfig()


def test_normalization_clamps_bounds() -> None:
    too_low = AppConfig(poll_interval_ms=50, log_level="TRACE").normalized()
    assert too_low.poll_interval_ms == MIN_POLL_INTERVAL_MS
    assert too_low.log_level == "INFO"

    too_high = AppConfig(poll_interval_ms=99999).normalized()
    assert too_high.poll_interval_ms == MAX_POLL_INTERVAL_MS

    bad_interval = AppConfig(poll_interval_ms="bad").normalized()  # type: ignore[arg-type]
    assert bad_interval.poll_interval_ms == DEFAULT_POLL_INTERVAL_MS


def test_reset_config_overwrites_with_defaults(tmp_path: Path) -> None:
    cfg_path = tmp_path / "settings.json"
    save_config(AppConfig(adb_path=r"C:\custom\adb.exe", poll_interval_ms=5000), cfg_path)
    reset = reset_config(cfg_path)
    assert reset == AppConfig()
    assert load_config(cfg_path) == AppConfig()


def test_per_phone_stream_settings_roundtrip(tmp_path: Path) -> None:
    from core.profiles import StreamSettings

    cfg_path = tmp_path / "settings.json"
    cfg = AppConfig()
    cfg.set_device_settings(
        "PHONE_A",
        StreamSettings(
            ram_profile="8gb",
            quality="1080p",
            low_end_laptop=False,
            audio_enabled=True,
            fullscreen=True,
            video_decoding="software",
            render_driver="opengl",
        ),
    )
    cfg.set_device_settings(
        "PHONE_B",
        StreamSettings(
            ram_profile="custom",
            quality="480p",
            custom_fps=25,
            custom_bitrate_mbps=2,
            low_end_laptop=True,
            audio_enabled=False,
        ),
    )
    assert save_config(cfg, cfg_path) is True
    loaded = load_config(cfg_path)

    a = loaded.get_device_settings("PHONE_A")
    assert a.ram_profile == "8gb"
    assert a.quality == "1080p"
    assert a.fullscreen is True
    assert a.video_decoding == "software"
    assert a.render_driver == "opengl"

    b = loaded.get_device_settings("PHONE_B")
    assert b.ram_profile == "custom"
    assert b.custom_fps == 25
    assert b.custom_bitrate_mbps == 2
    assert b.low_end_laptop is True
    assert b.audio_enabled is False

    # Unseen phone gets defaults
    c = loaded.get_device_settings("UNKNOWN_PHONE")
    assert c == StreamSettings()


def test_wifi_connection_settings_roundtrip_and_normalization(tmp_path: Path) -> None:
    cfg_path = tmp_path / "settings.json"
    cfg = AppConfig(connection_mode="wifi", wifi_host=" 192.168.1.8 ", wifi_port=45678)
    assert save_config(cfg, cfg_path)

    loaded = load_config(cfg_path)
    assert loaded.connection_mode == "wifi"
    assert loaded.wifi_host == "192.168.1.8"
    assert loaded.wifi_port == 45678

    assert AppConfig(connection_mode="other", wifi_host="8.8.8.8", wifi_port=0).normalized() == AppConfig()

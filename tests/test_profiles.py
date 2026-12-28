"""Tests for RAM profiles, quality math, low-end mode, and scrcpy CLI args."""

from __future__ import annotations

from core.profiles import (
    StreamSettings,
    build_scrcpy_args,
    compute_max_size,
    nearest_ram_profile,
    quality_availability,
    resolve_effective_stream_params,
)


def test_nearest_ram_profile_accounts_for_reported_ram() -> None:
    # Real phones report slightly less than advertised RAM.
    assert nearest_ram_profile(3600) == "4gb"
    assert nearest_ram_profile(4096) == "4gb"
    assert nearest_ram_profile(5500) == "6gb"
    assert nearest_ram_profile(6144) == "6gb"
    assert nearest_ram_profile(7400) == "8gb"
    assert nearest_ram_profile(8192) == "8gb"
    assert nearest_ram_profile(11200) == "12gb"
    assert nearest_ram_profile(15500) == "12gb"
    assert nearest_ram_profile(None) == "6gb"


def test_compute_max_size_preserves_aspect_ratio() -> None:
    # 1080x2400 phone (shorter side 1080, aspect 20:9)
    assert compute_max_size("480p", 1080, 2400) == 1067
    assert compute_max_size("720p", 1080, 2400) == 1600
    assert compute_max_size("1080p", 1080, 2400) == 2400
    # Landscape input produces the same result
    assert compute_max_size("720p", 2400, 1080) == 1600
    # Unknown screen size returns None
    assert compute_max_size("720p", None, None) is None


def test_quality_availability_screen_and_low_end_limits() -> None:
    ok, reason = quality_availability("1440p", 1080, 2400, low_end_laptop=False)
    assert ok is False
    assert reason and "1080" in reason

    ok, reason = quality_availability("1080p", 1080, 2400, low_end_laptop=False)
    assert ok is True
    assert reason is None

    ok, reason = quality_availability("1080p", 1440, 3200, low_end_laptop=True)
    assert ok is False
    assert reason and "Low-end" in reason

    ok, _ = quality_availability("720p", 1440, 3200, low_end_laptop=True)
    assert ok is True


def test_resolve_ram_profiles_and_overrides() -> None:
    # Auto picks nearest laptop RAM profile (7400 MB -> 8gb: 720p, 60 fps, 8 Mbps, sound on)
    eff = resolve_effective_stream_params(
        StreamSettings(ram_profile="auto"),
        laptop_ram_mb=7400,
        screen_width=1080,
        screen_height=2400,
        supports_audio=True,
    )
    assert eff.ram_profile == "8gb"
    assert eff.quality_key == "720p"
    assert eff.max_size == 1600
    assert eff.fps == 60
    assert eff.bitrate_mbps == 8
    assert eff.audio_enabled is True

    # 4 GB laptop profile defaults to sound OFF
    eff_4gb = resolve_effective_stream_params(
        StreamSettings(ram_profile="auto"),
        laptop_ram_mb=3800,
        screen_width=1080,
        screen_height=2400,
        supports_audio=True,
    )
    assert eff_4gb.ram_profile == "4gb"
    assert eff_4gb.quality_key == "480p"
    assert eff_4gb.fps == 30
    assert eff_4gb.bitrate_mbps == 2
    assert eff_4gb.audio_enabled is False

    # User can override sound on for 4 GB
    eff_4gb_audio = resolve_effective_stream_params(
        StreamSettings(ram_profile="4gb", audio_enabled=True),
        laptop_ram_mb=3800,
        screen_width=1080,
        screen_height=2400,
        supports_audio=True,
    )
    assert eff_4gb_audio.audio_enabled is True

    # Quality overrides profile quality
    eff_q = resolve_effective_stream_params(
        StreamSettings(ram_profile="8gb", quality="1080p"),
        laptop_ram_mb=7400,
        screen_width=1080,
        screen_height=2400,
    )
    assert eff_q.quality_key == "1080p"
    assert eff_q.max_size == 2400
    assert eff_q.fps == 60
    assert eff_q.bitrate_mbps == 8

    # Low-end laptop overrides profile AND quality AND custom values
    eff_low = resolve_effective_stream_params(
        StreamSettings(
            ram_profile="custom",
            quality="1080p",
            custom_fps=60,
            custom_bitrate_mbps=12,
            low_end_laptop=True,
        ),
        laptop_ram_mb=12000,
        screen_width=1440,
        screen_height=3200,
    )
    assert eff_low.quality_key == "720p"
    assert eff_low.fps == 30
    assert eff_low.bitrate_mbps == 2
    assert len(eff_low.notes) >= 2


def test_resolve_disables_audio_below_android_11() -> None:
    eff = resolve_effective_stream_params(
        StreamSettings(audio_enabled=True),
        laptop_ram_mb=8000,
        screen_width=720,
        screen_height=1600,
        supports_audio=False,
    )
    assert eff.audio_enabled is False


def test_build_scrcpy_args_uses_verified_flags() -> None:
    eff = resolve_effective_stream_params(
        StreamSettings(
            ram_profile="12gb",
            audio_enabled=False,
            fullscreen=True,
            video_decoding="software",
            render_driver="opengl",
        ),
        laptop_ram_mb=12000,
        screen_width=1080,
        screen_height=2400,
    )
    args = build_scrcpy_args("scrcpy.exe", "SER123", eff, window_title="DroidDesk - Phone")
    assert args == [
        "scrcpy.exe",
        "-s",
        "SER123",
        "--max-size=2400",
        "--max-fps=60",
        "--video-bit-rate=12M",
        "--no-audio",
        "--fullscreen",
        "--hwdec=disabled",
        "--render-driver=opengl",
        "--window-title=DroidDesk - Phone",
    ]

"""RAM profiles, video quality math, and verified scrcpy 5.1 argument builder (no Qt)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Exact Laptop RAM profiles:
#   4 GB:          480p, 30 fps, 2 Mbps, sound off
#   6 GB:          720p, 30 fps, 4 Mbps, sound on
#   8 GB:          720p, 60 fps, 8 Mbps, sound on
#   12 GB or more: 1080p, 60 fps, 12 Mbps, sound on
#   Custom:        user chooses every value
RAM_PROFILES: dict[str, tuple[str, str | None, int | None, int | None, bool | None]] = {
    "4gb": ("4 GB", "480p", 30, 2, False),
    "6gb": ("6 GB", "720p", 30, 4, True),
    "8gb": ("8 GB", "720p", 60, 8, True),
    "12gb": ("12 GB or more", "1080p", 60, 12, True),
    "custom": ("Custom", None, None, None, None),
}

# Quality key -> (label, shorter side in pixels)
QUALITY_OPTIONS: tuple[tuple[str, str, int], ...] = (
    ("480p", "480p", 480),
    ("720p", "720p", 720),
    ("1080p", "1080p", 1080),
    ("1440p", "2K (1440p)", 1440),
    ("2160p", "4K (2160p)", 2160),
)

QUALITY_SHORT_SIDES: dict[str, int] = {key: px for key, _, px in QUALITY_OPTIONS}
QUALITY_LABELS: dict[str, str] = {key: label for key, label, _ in QUALITY_OPTIONS}

LOW_END_MAX_SHORT_SIDE = 720
LOW_END_MAX_FPS = 30
LOW_END_MAX_BITRATE_MBPS = 2

MIN_FPS = 15
MAX_FPS = 120
MIN_BITRATE_MBPS = 1
MAX_BITRATE_MBPS = 50

# Verified against `scrcpy --help` (scrcpy 5.1):
#   --hwdec=auto | disabled
VIDEO_DECODING_OPTIONS: tuple[tuple[str, str], ...] = (
    ("auto", "Auto"),
    ("software", "Software"),
)

# Verified against `scrcpy --help` (scrcpy 5.1):
#   --render-driver=direct3d|opengl|opengles2|opengles|metal|software
RENDER_DRIVER_OPTIONS: tuple[tuple[str, str], ...] = (
    ("auto", "Auto (scrcpy default)"),
    ("opengl", "OpenGL"),
    ("direct3d", "Direct3D"),
    ("opengles2", "OpenGL ES 2"),
    ("software", "Software"),
)

# Verified against `scrcpy --help` (scrcpy 5.1):
#   --keyboard=sdk | uhid
KEYBOARD_MODE_OPTIONS: tuple[tuple[str, str, str], ...] = (
    (
        "sdk",
        "Standard (SDK)",
        "Uses Android's built-in input API. Works immediately for basic typing.",
    ),
    (
        "uhid",
        "Physical keyboard (UHID)",
        "Simulates a physical USB/HID keyboard. Supports layouts like Tamil after "
        "setup on the phone (press MOD+k or go to Settings → System → Languages "
        "and input → Physical keyboard).",
    ),
)

_VALID_PROFILES = set(RAM_PROFILES.keys())
_VALID_QUALITIES = set(QUALITY_SHORT_SIDES.keys())
_VALID_DECODING = {k for k, _ in VIDEO_DECODING_OPTIONS}
_VALID_DRIVERS = {k for k, _ in RENDER_DRIVER_OPTIONS}
_VALID_KEYBOARD_MODES = {k for k, _, _ in KEYBOARD_MODE_OPTIONS}


@dataclass
class StreamSettings:
    """User-chosen streaming settings persisted per device serial."""

    ram_profile: str = "auto"  # "auto" (pick nearest from RAM), "4gb", "6gb", "8gb", "12gb", "custom"
    quality: str | None = None  # None = use profile default, else one of QUALITY_SHORT_SIDES keys
    custom_fps: int = 30
    custom_bitrate_mbps: int = 4
    low_end_laptop: bool = False
    audio_enabled: bool | None = None  # None = use profile default
    fullscreen: bool = False
    video_decoding: str = "auto"  # "auto" or "software"
    render_driver: str = "auto"  # "auto", "opengl", "direct3d", "opengles2", "software"
    keyboard_mode: str = "sdk"  # "sdk" or "uhid"
    mouse_enabled: bool = True
    view_only: bool = False

    def normalized(self) -> StreamSettings:
        profile = self.ram_profile.lower() if isinstance(self.ram_profile, str) else "auto"
        if profile != "auto" and profile not in _VALID_PROFILES:
            profile = "auto"

        quality = self.quality.lower() if isinstance(self.quality, str) and self.quality.strip() else None
        if quality is not None and quality not in _VALID_QUALITIES:
            quality = None

        try:
            fps = int(self.custom_fps)
        except (TypeError, ValueError):
            fps = 30
        fps = max(MIN_FPS, min(MAX_FPS, fps))

        try:
            bitrate = int(self.custom_bitrate_mbps)
        except (TypeError, ValueError):
            bitrate = 4
        bitrate = max(MIN_BITRATE_MBPS, min(MAX_BITRATE_MBPS, bitrate))

        decoding = self.video_decoding.lower() if isinstance(self.video_decoding, str) else "auto"
        if decoding not in _VALID_DECODING:
            decoding = "auto"

        driver = self.render_driver.lower() if isinstance(self.render_driver, str) else "auto"
        if driver not in _VALID_DRIVERS:
            driver = "auto"

        kb_mode = self.keyboard_mode.lower() if isinstance(self.keyboard_mode, str) else "sdk"
        if kb_mode not in _VALID_KEYBOARD_MODES:
            kb_mode = "sdk"

        audio: bool | None
        if self.audio_enabled is None:
            audio = None
        else:
            audio = bool(self.audio_enabled)

        return StreamSettings(
            ram_profile=profile,
            quality=quality,
            custom_fps=fps,
            custom_bitrate_mbps=bitrate,
            low_end_laptop=bool(self.low_end_laptop),
            audio_enabled=audio,
            fullscreen=bool(self.fullscreen),
            video_decoding=decoding,
            render_driver=driver,
            keyboard_mode=kb_mode,
            mouse_enabled=bool(self.mouse_enabled),
            view_only=bool(self.view_only),
        )

    def to_dict(self) -> dict[str, Any]:
        n = self.normalized()
        return {
            "ram_profile": n.ram_profile,
            "quality": n.quality,
            "custom_fps": n.custom_fps,
            "custom_bitrate_mbps": n.custom_bitrate_mbps,
            "low_end_laptop": n.low_end_laptop,
            "audio_enabled": n.audio_enabled,
            "fullscreen": n.fullscreen,
            "video_decoding": n.video_decoding,
            "render_driver": n.render_driver,
            "keyboard_mode": n.keyboard_mode,
            "mouse_enabled": n.mouse_enabled,
            "view_only": n.view_only,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> StreamSettings:
        if not isinstance(raw, dict):
            return cls()
        return cls(
            ram_profile=raw.get("ram_profile", "auto"),
            quality=raw.get("quality"),
            custom_fps=raw.get("custom_fps", 30),
            custom_bitrate_mbps=raw.get("custom_bitrate_mbps", 4),
            low_end_laptop=raw.get("low_end_laptop", False),
            audio_enabled=raw.get("audio_enabled", None),
            fullscreen=raw.get("fullscreen", False),
            video_decoding=raw.get("video_decoding", "auto"),
            render_driver=raw.get("render_driver", "auto"),
            keyboard_mode=raw.get("keyboard_mode", "sdk"),
            mouse_enabled=raw.get("mouse_enabled", True),
            view_only=raw.get("view_only", False),
        ).normalized()


@dataclass(frozen=True)
class EffectiveStreamParams:
    """Final validated scrcpy parameters after applying profile, screen size, and caps."""

    ram_profile: str
    quality_key: str
    max_size: int | None
    fps: int
    bitrate_mbps: int
    audio_enabled: bool
    fullscreen: bool
    video_decoding: str
    render_driver: str
    keyboard_mode: str = "sdk"
    mouse_enabled: bool = True
    view_only: bool = False
    notes: tuple[str, ...] = ()


def nearest_ram_profile(total_ram_mb: int | None) -> str:
    """Pick the nearest RAM profile, accounting for phones reporting less than advertised RAM."""
    if total_ram_mb is None or total_ram_mb <= 0:
        return "6gb"
    gb = total_ram_mb / 1024.0
    if gb < 4.8:
        return "4gb"
    if gb < 6.8:
        return "6gb"
    if gb < 10.0:
        return "8gb"
    return "12gb"


def quality_availability(
    quality_key: str,
    screen_width: int | None,
    screen_height: int | None,
    low_end_laptop: bool,
) -> tuple[bool, str | None]:
    """Return (is_enabled, disabled_reason) for a quality option."""
    target = QUALITY_SHORT_SIDES[quality_key]
    if low_end_laptop and target > LOW_END_MAX_SHORT_SIDE:
        return (
            False,
            "Disabled by Low-end laptop mode (only 480p and 720p allowed).",
        )
    if screen_width and screen_height and screen_width > 0 and screen_height > 0:
        short_side = min(screen_width, screen_height)
        if target > short_side:
            return (
                False,
                f"Higher than phone screen ({short_side}p shorter side).",
            )
    return True, None


def compute_max_size(
    quality_key: str,
    screen_width: int | None,
    screen_height: int | None,
) -> int | None:
    """Compute scrcpy --max-size so the shorter side matches quality while keeping aspect ratio."""
    target = QUALITY_SHORT_SIDES[quality_key]
    if not screen_width or not screen_height or screen_width <= 0 or screen_height <= 0:
        return None
    short_side = min(screen_width, screen_height)
    long_side = max(screen_width, screen_height)
    if target >= short_side:
        return long_side
    return max(target, round(target * long_side / short_side))


def highest_available_quality(
    preferred_key: str,
    screen_width: int | None,
    screen_height: int | None,
    low_end_laptop: bool,
) -> str:
    """Return preferred_key if allowed, otherwise the highest allowed option below it."""
    target = QUALITY_SHORT_SIDES[preferred_key]
    ok, _ = quality_availability(preferred_key, screen_width, screen_height, low_end_laptop)
    if ok:
        return preferred_key

    candidates = [
        (key, px)
        for key, _, px in QUALITY_OPTIONS
        if px <= target and quality_availability(key, screen_width, screen_height, low_end_laptop)[0]
    ]
    if candidates:
        return max(candidates, key=lambda item: item[1])[0]
    return "480p"


def resolve_effective_stream_params(
    settings: StreamSettings,
    *,
    laptop_ram_mb: int | None = None,
    screen_width: int | None = None,
    screen_height: int | None = None,
    supports_audio: bool = True,
) -> EffectiveStreamParams:
    """Resolve user settings + laptop RAM & phone screen capabilities into scrcpy params."""
    s = settings.normalized()
    notes: list[str] = []

    profile_key = nearest_ram_profile(laptop_ram_mb) if s.ram_profile == "auto" else s.ram_profile
    _, prof_quality, prof_fps, prof_bitrate, prof_audio = RAM_PROFILES[profile_key]

    if profile_key == "custom":
        base_quality = s.quality or "720p"
        fps = s.custom_fps
        bitrate = s.custom_bitrate_mbps
        desired_audio = True if s.audio_enabled is None else s.audio_enabled
    else:
        assert (
            prof_quality is not None
            and prof_fps is not None
            and prof_bitrate is not None
            and prof_audio is not None
        )
        base_quality = s.quality or prof_quality
        fps = prof_fps
        bitrate = prof_bitrate
        desired_audio = prof_audio if s.audio_enabled is None else s.audio_enabled

    # Apply Low-end laptop and phone screen caps to quality.
    effective_quality = highest_available_quality(
        base_quality,
        screen_width,
        screen_height,
        s.low_end_laptop,
    )
    if effective_quality != base_quality:
        _, reason = quality_availability(base_quality, screen_width, screen_height, s.low_end_laptop)
        notes.append(
            f"Quality capped from {QUALITY_LABELS[base_quality]} to {QUALITY_LABELS[effective_quality]}"
            + (f" ({reason})" if reason else ".")
        )

    # Low-end laptop limits FPS and bitrate (overrides profile and custom values).
    if s.low_end_laptop:
        if fps > LOW_END_MAX_FPS:
            notes.append(f"FPS limited to {LOW_END_MAX_FPS} (Low-end laptop mode).")
            fps = LOW_END_MAX_FPS
        if bitrate > LOW_END_MAX_BITRATE_MBPS:
            notes.append(f"Bitrate limited to {LOW_END_MAX_BITRATE_MBPS} Mbps (Low-end laptop mode).")
            bitrate = LOW_END_MAX_BITRATE_MBPS

    max_size = compute_max_size(effective_quality, screen_width, screen_height)
    if max_size is None:
        notes.append("Phone screen size unavailable; --max-size will not be set.")

    audio_enabled = desired_audio and supports_audio
    if not supports_audio and desired_audio:
        notes.append("Audio disabled (requires Android 11 or newer).")

    return EffectiveStreamParams(
        ram_profile=profile_key,
        quality_key=effective_quality,
        max_size=max_size,
        fps=fps,
        bitrate_mbps=bitrate,
        audio_enabled=audio_enabled,
        fullscreen=s.fullscreen,
        video_decoding=s.video_decoding,
        render_driver=s.render_driver,
        keyboard_mode=s.keyboard_mode,
        mouse_enabled=s.mouse_enabled,
        view_only=s.view_only,
        notes=tuple(notes),
    )


def build_scrcpy_args(
    scrcpy_path: str,
    serial: str,
    effective: EffectiveStreamParams,
    window_title: str | None = None,
) -> list[str]:
    """Build a safe argument list for scrcpy 5.1 (never shell=True).

    Every option below is verified against `scrcpy --help` (v5.1).
    """
    args = [scrcpy_path, "-s", serial]
    if effective.max_size is not None:
        args.append(f"--max-size={effective.max_size}")
    args.append(f"--max-fps={effective.fps}")
    args.append(f"--video-bit-rate={effective.bitrate_mbps}M")
    if not effective.audio_enabled:
        args.append("--no-audio")
    if effective.fullscreen:
        args.append("--fullscreen")
    if effective.view_only:
        args.append("--no-control")
    else:
        if effective.keyboard_mode == "uhid":
            args.append("--keyboard=uhid")
        if not effective.mouse_enabled:
            args.append("--mouse=disabled")
    args.append("--hwdec=disabled" if effective.video_decoding == "software" else "--hwdec=auto")
    if effective.render_driver != "auto":
        args.append(f"--render-driver={effective.render_driver}")
    if window_title:
        args.append(f"--window-title={window_title}")
    return args

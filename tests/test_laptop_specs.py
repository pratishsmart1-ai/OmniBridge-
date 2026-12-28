"""Tests for Laptop Specs reading, formatting, Home page card, and RAM profile selection."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.models import ToolStatus
from core.profiles import StreamSettings, nearest_ram_profile
from core.system_info import LaptopSpecs, format_ram_gb, get_laptop_ram_mb
from interface.desktop_page import DesktopPage
from interface.home_page import HomePage


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def test_format_ram_gb_and_unknown_fallback() -> None:
    assert format_ram_gb(8192) == "8.0 GB"
    assert format_ram_gb(7380) == "7.2 GB"
    assert format_ram_gb(None) == "Unknown"
    assert format_ram_gb(0) == "Unknown"


def test_get_laptop_ram_mb_prefers_installed_over_usable(monkeypatch) -> None:
    monkeypatch.setattr("core.system_info.get_installed_ram_mb", lambda: 8192)
    monkeypatch.setattr("core.system_info.get_usable_ram_mb", lambda: 7380)
    assert get_laptop_ram_mb() == 8192

    # Falls back to usable when installed RAM cannot be read
    monkeypatch.setattr("core.system_info.get_installed_ram_mb", lambda: None)
    assert get_laptop_ram_mb() == 7380


def test_8gb_installed_and_7_2gb_usable_select_8gb_profile() -> None:
    assert nearest_ram_profile(8192) == "8gb"
    assert nearest_ram_profile(7380) == "8gb"


def test_manual_profile_choice_kept_when_laptop_ram_updates(qapp) -> None:
    adb = ToolStatus(name="adb", found=True, path="adb", source="path")
    scrcpy = ToolStatus(name="scrcpy", found=True, path="scrcpy", source="path")

    page = DesktopPage(laptop_ram_mb=7380)
    # User explicitly picked 6gb
    page.set_context(
        device=None,
        adb_status=adb,
        scrcpy_status=scrcpy,
        settings=StreamSettings(ram_profile="6gb"),
        streaming=False,
    )
    assert page.effective_params().ram_profile == "6gb"

    # Laptop specs arrive with 8 GB installed -> manual choice stays 6gb
    page.set_laptop_ram(8192, 7380)
    assert page.effective_params().ram_profile == "6gb"
    assert page.current_settings().ram_profile == "6gb"
    assert "Installed laptop RAM: 8.0 GB" in page._ram_hint.text()


def test_home_page_laptop_specs_card_shows_values_and_unknown(qapp) -> None:
    page = HomePage()
    page.set_laptop_specs(
        LaptopSpecs(
            processor="AMD Ryzen 3 7320U with Radeon Graphics",
            installed_ram_mb=8192,
            usable_ram_mb=7380,
            graphics="AMD Radeon(TM) Graphics",
            windows_version="Windows 11 (Build 26300)",
            screen_resolution="1920 × 1080",
        )
    )
    assert page._laptop_cpu_val.text() == "AMD Ryzen 3 7320U with Radeon Graphics"
    assert page._laptop_installed_ram_val.text() == "8.0 GB"
    assert page._laptop_usable_ram_val.text() == "7.2 GB"
    assert page._laptop_gpu_val.text() == "AMD Radeon(TM) Graphics"
    assert page._laptop_win_val.text() == "Windows 11 (Build 26300)"
    assert page._laptop_res_val.text() == "1920 × 1080"

    # Unreadable values must show "Unknown", never guessed
    page.set_laptop_specs(LaptopSpecs())
    assert page._laptop_cpu_val.text() == "Unknown"
    assert page._laptop_installed_ram_val.text() == "Unknown"
    assert page._laptop_usable_ram_val.text() == "Unknown"
    assert page._laptop_gpu_val.text() == "Unknown"
    assert page._laptop_win_val.text() == "Unknown"
    assert page._laptop_res_val.text() == "Unknown"

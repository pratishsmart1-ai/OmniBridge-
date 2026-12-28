"""Tests for the connection selector and Wi-Fi pairing controls."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.wifi_adb import WifiAdbService
from interface.home_page import HomePage


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def test_home_page_switches_modes_and_emits_pair_details(qapp) -> None:
    page = HomePage()
    modes = []
    pair_requests = []
    connect_requests = []
    page.connection_mode_changed.connect(modes.append)
    page.wifi_pair_requested.connect(lambda *values: pair_requests.append(values))
    page.wifi_connect_requested.connect(lambda *values: connect_requests.append(values))

    page._mode_combo.setCurrentIndex(page._mode_combo.findData("wifi"))
    assert modes == ["wifi"]
    assert not page._wifi_card.isHidden()

    service = WifiAdbService("adb-phone", "pairing", "192.168.1.20", 37123)
    page.set_wifi_status("Found service", services=[service])
    page._wifi_services_combo.setCurrentIndex(1)
    page._wifi_code_edit.setText("123456")
    page._wifi_pair_btn.click()

    assert pair_requests == [("192.168.1.20", 37123, "123456")]
    assert page._wifi_code_edit.text() == ""
    page._wifi_connect_port_edit.setText("45678")
    page._wifi_connect_btn.click()
    assert connect_requests == [("192.168.1.20", 45678)]


def test_wifi_metrics_format_ip_latency_and_transfer_rate(qapp) -> None:
    page = HomePage(connection_mode="wifi")
    page.set_wifi_metrics("192.168.1.20", 14.5, 2048)
    assert "192.168.1.20" in page._wifi_metrics_label.text()
    assert "14 ms" in page._wifi_metrics_label.text()
    assert "2.0 KB/s" in page._wifi_metrics_label.text()

"""Sidebar navigation and live connection status indicator."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from config import APP_NAME, APP_TAGLINE, APP_VERSION
from core.models import ConnectionState

_STATE_DOT_COLORS = {
    ConnectionState.NO_DEVICE: "#6e7a8d",
    ConnectionState.DEVICE_DETECTED: "#f0b44c",
    ConnectionState.AUTHORIZATION_REQUIRED: "#f0b44c",
    ConnectionState.CONNECTING: "#5a96ff",
    ConnectionState.CONNECTED: "#4ad295",
    ConnectionState.STREAMING: "#4ad295",
    ConnectionState.DISCONNECTED: "#e69c4c",
    ConnectionState.ERROR: "#f27474",
}


class Sidebar(QFrame):
    """Left navigation rail showing only implemented pages plus live connection status."""

    page_selected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setMinimumWidth(220)
        self.setMaximumWidth(260)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 22, 16, 18)
        layout.setSpacing(6)

        brand = QLabel(APP_NAME)
        brand.setObjectName("brandTitle")
        layout.addWidget(brand)

        tagline = QLabel(APP_TAGLINE)
        tagline.setObjectName("brandTagline")
        tagline.setWordWrap(True)
        layout.addWidget(tagline)

        layout.addSpacing(18)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self._buttons: dict[str, QPushButton] = {}

        for key, label in (
            ("home", "Home"),
            ("desktop", "Desktop"),
            ("files", "File Transfer"),
            ("settings", "Settings"),
        ):
            btn = QPushButton(label)
            btn.setObjectName("navButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked, k=key: self.page_selected.emit(k))
            self._nav_group.addButton(btn)
            self._buttons[key] = btn
            layout.addWidget(btn)

        layout.addStretch(1)

        pill = QFrame()
        pill.setObjectName("connectionPill")
        pill_layout = QHBoxLayout(pill)
        pill_layout.setContentsMargins(12, 10, 12, 10)
        pill_layout.setSpacing(10)

        self._dot = QLabel()
        self._dot.setFixedSize(10, 10)
        self._dot.setStyleSheet("background-color: #6e7a8d; border-radius: 5px;")
        pill_layout.addWidget(self._dot, 0, Qt.AlignmentFlag.AlignVCenter)

        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        pill_title = QLabel("Connection")
        pill_title.setObjectName("connectionPillTitle")
        self._state_label = QLabel("Checking...")
        self._state_label.setObjectName("connectionPillState")
        text_col.addWidget(pill_title)
        text_col.addWidget(self._state_label)
        pill_layout.addLayout(text_col, 1)

        layout.addWidget(pill)

        version_label = QLabel(f"v{APP_VERSION} · USB + Wi-Fi")
        version_label.setObjectName("mutedText")
        version_label.setContentsMargins(4, 6, 4, 0)
        layout.addWidget(version_label)

        self.set_active_page("home")

    def set_active_page(self, key: str) -> None:
        btn = self._buttons.get(key)
        if btn is not None:
            btn.setChecked(True)

    def set_connection_state(self, state: ConnectionState) -> None:
        color = _STATE_DOT_COLORS.get(state, "#6e7a8d")
        self._dot.setStyleSheet(f"background-color: {color}; border-radius: 5px;")
        self._state_label.setText(state.label)

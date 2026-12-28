"""Settings page for tool paths, connection polling, and restore defaults."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from config import (
    APP_NAME,
    APP_VERSION,
    AppConfig,
    MAX_POLL_INTERVAL_MS,
    MIN_POLL_INTERVAL_MS,
    get_log_dir,
)
from utils.validation import validate_executable_path


class SettingsPage(QWidget):
    """Real Phase 1 settings: custom ADB/scrcpy paths, poll interval, and Restore Defaults."""

    config_saved = Signal(object)  # AppConfig
    restore_defaults_requested = Signal()

    def __init__(self, config: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._config = config

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(18)
        scroll.setWidget(container)

        title = QLabel("Settings")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Configure tool paths and connection monitoring.")
        subtitle.setObjectName("pageSubtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        # Tool paths card
        paths_card = QFrame()
        paths_card.setObjectName("card")
        paths_layout = QVBoxLayout(paths_card)
        paths_layout.setContentsMargins(22, 20, 22, 20)
        paths_layout.setSpacing(14)

        paths_title = QLabel("External Tool Paths")
        paths_title.setObjectName("cardTitle")
        paths_layout.addWidget(paths_title)

        paths_desc = QLabel(
            "Leave a field blank to auto-detect from system PATH and common install folders."
        )
        paths_desc.setObjectName("mutedText")
        paths_desc.setWordWrap(True)
        paths_layout.addWidget(paths_desc)

        self._adb_edit = self._add_path_picker(
            paths_layout,
            "ADB executable (adb.exe)",
            "Auto-detect adb.exe",
            self._browse_adb,
        )
        self._scrcpy_edit = self._add_path_picker(
            paths_layout,
            "scrcpy executable (scrcpy.exe)",
            "Auto-detect scrcpy.exe",
            self._browse_scrcpy,
        )

        self._feedback_label = QLabel("")
        self._feedback_label.setObjectName("mutedText")
        self._feedback_label.setWordWrap(True)
        paths_layout.addWidget(self._feedback_label)
        layout.addWidget(paths_card)

        # Connection card
        conn_card = QFrame()
        conn_card.setObjectName("card")
        conn_layout = QVBoxLayout(conn_card)
        conn_layout.setContentsMargins(22, 20, 22, 20)
        conn_layout.setSpacing(10)

        conn_title = QLabel("Connection Monitoring")
        conn_title.setObjectName("cardTitle")
        conn_layout.addWidget(conn_title)

        poll_row = QHBoxLayout()
        poll_label = QLabel("Check for connected phones every")
        poll_label.setObjectName("fieldValue")
        self._poll_spin = QSpinBox()
        self._poll_spin.setRange(MIN_POLL_INTERVAL_MS // 1000, MAX_POLL_INTERVAL_MS // 1000)
        self._poll_spin.setSuffix(" s")
        self._poll_spin.setMinimumWidth(84)
        poll_row.addWidget(poll_label)
        poll_row.addSpacing(8)
        poll_row.addWidget(self._poll_spin)
        poll_row.addStretch(1)
        conn_layout.addLayout(poll_row)
        layout.addWidget(conn_card)

        # Action row
        actions = QHBoxLayout()
        actions.setSpacing(10)
        save_btn = QPushButton("Save & Apply")
        save_btn.setObjectName("primaryButton")
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self._on_save)

        reset_btn = QPushButton("Restore Defaults")
        reset_btn.setObjectName("secondaryButton")
        reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_btn.clicked.connect(self._on_restore_defaults)

        actions.addWidget(save_btn)
        actions.addWidget(reset_btn)
        actions.addStretch(1)
        layout.addLayout(actions)

        # About card
        about_card = QFrame()
        about_card.setObjectName("card")
        about_layout = QVBoxLayout(about_card)
        about_layout.setContentsMargins(22, 18, 22, 18)
        about_layout.setSpacing(6)
        about_title = QLabel(f"About {APP_NAME}")
        about_title.setObjectName("cardTitle")
        about_text = QLabel(
            f"{APP_NAME} v{APP_VERSION} (USB and Wi-Fi device connections).\n"
            f"Logs folder: {get_log_dir()}\n"
            "DroidDesk uses your real Android phone, does not run an emulator, and never saves Wi-Fi pairing codes."
        )
        about_text.setObjectName("mutedText")
        about_text.setWordWrap(True)
        about_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        about_layout.addWidget(about_title)
        about_layout.addWidget(about_text)
        layout.addWidget(about_card)

        layout.addStretch(1)
        self.load_config(config)

    def _add_path_picker(
        self,
        parent_layout: QVBoxLayout,
        label_text: str,
        placeholder: str,
        browse_handler,
    ) -> QLineEdit:
        lbl = QLabel(label_text)
        lbl.setObjectName("fieldLabel")
        parent_layout.addWidget(lbl)

        row = QHBoxLayout()
        row.setSpacing(8)
        edit = QLineEdit()
        edit.setPlaceholderText(placeholder)

        browse_btn = QPushButton("Browse...")
        browse_btn.setObjectName("secondaryButton")
        browse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        browse_btn.clicked.connect(browse_handler)

        clear_btn = QPushButton("Clear")
        clear_btn.setObjectName("secondaryButton")
        clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_btn.clicked.connect(edit.clear)

        row.addWidget(edit, 1)
        row.addWidget(browse_btn)
        row.addWidget(clear_btn)
        parent_layout.addLayout(row)
        return edit

    def _browse_adb(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select ADB executable",
            "",
            "Executables (*.exe);;All files (*)",
        )
        if path:
            self._adb_edit.setText(path)

    def _browse_scrcpy(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select scrcpy executable",
            "",
            "Executables (*.exe);;All files (*)",
        )
        if path:
            self._scrcpy_edit.setText(path)

    def load_config(self, config: AppConfig) -> None:
        self._config = config
        self._adb_edit.setText(config.adb_path or "")
        self._scrcpy_edit.setText(config.scrcpy_path or "")
        self._poll_spin.setValue(max(1, config.poll_interval_ms // 1000))

    def _on_save(self) -> None:
        adb_raw = self._adb_edit.text().strip() or None
        scrcpy_raw = self._scrcpy_edit.text().strip() or None

        errors: list[str] = []
        if adb_raw:
            ok, msg = validate_executable_path(adb_raw)
            if not ok:
                errors.append(f"ADB path invalid: {msg}")
        if scrcpy_raw:
            ok, msg = validate_executable_path(scrcpy_raw)
            if not ok:
                errors.append(f"scrcpy path invalid: {msg}")

        if errors:
            self._feedback_label.setStyleSheet("color: #f27474;")
            self._feedback_label.setText("\n".join(errors))
            return

        updated = AppConfig(
            adb_path=adb_raw,
            scrcpy_path=scrcpy_raw,
            poll_interval_ms=self._poll_spin.value() * 1000,
            preferred_serial=self._config.preferred_serial,
            log_level=self._config.log_level,
            screenshot_dir=self._config.screenshot_dir,
            device_profiles=dict(self._config.device_profiles),
            connection_mode=self._config.connection_mode,
            wifi_host=self._config.wifi_host,
            wifi_port=self._config.wifi_port,
        ).normalized()
        self._config = updated
        self._feedback_label.setStyleSheet("color: #4ad295;")
        self._feedback_label.setText("Settings saved and applied. Re-checking tools now.")
        self.config_saved.emit(updated)

    def _on_restore_defaults(self) -> None:
        reply = QMessageBox.question(
            self,
            "Restore Defaults",
            "Reset all DroidDesk settings to their default values?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._feedback_label.setStyleSheet("color: #4ad295;")
            self._feedback_label.setText("Default settings restored.")
            self.restore_defaults_requested.emit()

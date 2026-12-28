"""Home dashboard page for USB and Wi-Fi connections, device status, and activity."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QMouseEvent, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.models import (
    ActivityEvent,
    ConnectionState,
    DeviceRecord,
    MonitorSnapshot,
    ToolStatus,
)
from core.system_info import LaptopSpecs, format_ram_gb
from core.wifi_adb import WifiAdbService

_MAX_ACTIVITY_ITEMS = 40


class _ScreenPreview(QLabel):
    clicked = Signal(float, float)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        pixmap = self.pixmap()
        if event.button() == Qt.MouseButton.LeftButton and pixmap is not None and not pixmap.isNull():
            content = self.contentsRect()
            scale = min(content.width() / pixmap.width(), content.height() / pixmap.height())
            shown_width = pixmap.width() * scale
            shown_height = pixmap.height() * scale
            left = content.x() + (content.width() - shown_width) / 2
            top = content.y() + (content.height() - shown_height) / 2
            point = event.position()
            x = (point.x() - left) / shown_width
            y = (point.y() - top) / shown_height
            if 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0:
                self.clicked.emit(x, y)
                event.accept()
                return
        super().mousePressEvent(event)

_BADGE_STYLES = {
    ConnectionState.NO_DEVICE: ("#1e232c", "#a3afc2", "#323b4a"),
    ConnectionState.DEVICE_DETECTED: ("#2f2512", "#f0b44c", "#57411c"),
    ConnectionState.AUTHORIZATION_REQUIRED: ("#2f2512", "#f0b44c", "#57411c"),
    ConnectionState.CONNECTING: ("#17263f", "#6ca4ff", "#2a497a"),
    ConnectionState.CONNECTED: ("#132c21", "#4ad295", "#1e4d38"),
    ConnectionState.STREAMING: ("#132c21", "#4ad295", "#1e4d38"),
    ConnectionState.DISCONNECTED: ("#302216", "#f0a254", "#593b21"),
    ConnectionState.ERROR: ("#31171a", "#f27474", "#5b252b"),
}


class HomePage(QWidget):
    """Main dashboard view for USB and Wi-Fi connections and device diagnostics."""

    refresh_requested = Signal()
    open_settings_requested = Signal()
    device_selected = Signal(str)
    connection_mode_changed = Signal(str)
    wifi_discover_requested = Signal()
    wifi_pair_requested = Signal(str, int, str)
    wifi_connect_requested = Signal(str, int)
    wifi_disconnect_requested = Signal(str, int)
    companion_server_toggle_requested = Signal(bool)
    companion_permissions_changed = Signal(bool, bool, bool)
    companion_send_file_requested = Signal()
    companion_forget_requested = Signal()
    companion_screen_share_changed = Signal(bool)
    companion_android_input_requested = Signal(object)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        connection_mode: str = "usb",
        wifi_host: str | None = None,
        wifi_port: int = 5555,
    ) -> None:
        super().__init__(parent)
        self._suppress_device_combo = False
        self._suppress_mode_combo = False
        self._companion_peer_connected = False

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

        # Header row
        header = QHBoxLayout()
        header.setSpacing(12)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("Home")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Manage USB and Wi-Fi phone connections, device details, and tool status.")
        subtitle.setObjectName("pageSubtitle")
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        header.addLayout(title_col, 1)

        self._device_combo = QComboBox()
        self._device_combo.setMinimumWidth(200)
        self._device_combo.setVisible(False)
        self._device_combo.currentIndexChanged.connect(self._on_device_combo_changed)
        header.addWidget(self._device_combo, 0, Qt.AlignmentFlag.AlignVCenter)

        mode_label = QLabel("Connection")
        mode_label.setObjectName("fieldLabel")
        header.addWidget(mode_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self._mode_combo = QComboBox()
        self._mode_combo.addItem("USB Connection", "usb")
        self._mode_combo.addItem("Wi-Fi Connection", "wifi")
        self._mode_combo.setCurrentIndex(
            max(0, self._mode_combo.findData(connection_mode))
        )
        self._mode_combo.currentIndexChanged.connect(self._on_mode_combo_changed)
        header.addWidget(self._mode_combo, 0, Qt.AlignmentFlag.AlignVCenter)

        self._refresh_btn = QPushButton("Refresh")
        self._refresh_btn.setObjectName("secondaryButton")
        self._refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._refresh_btn.clicked.connect(self.refresh_requested.emit)
        header.addWidget(self._refresh_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        layout.addLayout(header)
        self._wifi_card = self._build_wifi_card(wifi_host, wifi_port)
        self._wifi_card.setVisible(connection_mode == "wifi")
        layout.addWidget(self._wifi_card)
        self._companion_card = self._build_companion_card()
        self._companion_card.setVisible(connection_mode == "wifi")
        layout.addWidget(self._companion_card)

        # Hero connection card
        hero = QFrame()
        hero.setObjectName("heroCard")
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(22, 20, 22, 20)
        hero_layout.setSpacing(10)

        badge_row = QHBoxLayout()
        self._state_badge = QLabel("Checking")
        self._state_badge.setObjectName("stateBadge")
        badge_row.addWidget(self._state_badge, 0, Qt.AlignmentFlag.AlignLeft)
        badge_row.addStretch(1)
        hero_layout.addLayout(badge_row)

        self._hero_headline = QLabel("Checking ADB and connected devices...")
        self._hero_headline.setObjectName("heroHeadline")
        self._hero_headline.setWordWrap(True)
        hero_layout.addWidget(self._hero_headline)

        self._hero_message = QLabel("Looking for Android Platform Tools and connected phones.")
        self._hero_message.setObjectName("heroMessage")
        self._hero_message.setWordWrap(True)
        hero_layout.addWidget(self._hero_message)

        next_box = QFrame()
        next_box.setObjectName("nextStepBox")
        next_layout = QVBoxLayout(next_box)
        next_layout.setContentsMargins(14, 10, 14, 10)
        next_layout.setSpacing(3)
        next_title = QLabel("NEXT STEP")
        next_title.setObjectName("nextStepLabel")
        self._next_step_text = QLabel("Wait for the initial check to finish.")
        self._next_step_text.setObjectName("nextStepText")
        self._next_step_text.setWordWrap(True)
        next_layout.addWidget(next_title)
        next_layout.addWidget(self._next_step_text)
        hero_layout.addWidget(next_box)

        layout.addWidget(hero)

        # Two-column info cards
        grid = QGridLayout()
        grid.setSpacing(16)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        grid.addWidget(self._build_device_card(), 0, 0)
        grid.addWidget(self._build_tools_card(), 0, 1)
        layout.addLayout(grid)

        # Laptop Specs card
        layout.addWidget(self._build_laptop_specs_card())

        # Recent activity card
        layout.addWidget(self._build_activity_card())
        layout.addStretch(1)

        self._apply_badge_style(ConnectionState.CONNECTING)

    def _build_wifi_card(self, host: str | None, port: int) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        title = QLabel("Android Wireless Debugging")
        title.setObjectName("cardTitle")
        layout.addWidget(title)

        instructions = QLabel(
            "Connect both devices to the same private network. On Android, open "
            "Developer options → Wireless debugging → Pair device with pairing code. "
            "ADB uses Android's TLS pairing; DroidDesk does not save the pairing code."
        )
        instructions.setObjectName("mutedText")
        instructions.setWordWrap(True)
        layout.addWidget(instructions)

        self._wifi_services_combo = QComboBox()
        self._wifi_services_combo.addItem("Discovered ADB TLS endpoints")
        self._wifi_services_combo.currentIndexChanged.connect(self._on_wifi_service_selected)
        layout.addWidget(self._wifi_services_combo)

        form = QGridLayout()
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)

        self._wifi_host_edit = QLineEdit(host or "")
        self._wifi_host_edit.setPlaceholderText("Phone private IPv4 address (e.g. 192.168.1.20)")
        form.addWidget(QLabel("Phone IP"), 0, 0)
        form.addWidget(self._wifi_host_edit, 0, 1)

        self._wifi_pair_port_edit = QLineEdit()
        self._wifi_pair_port_edit.setPlaceholderText("Pairing port")
        form.addWidget(QLabel("Pairing port"), 1, 0)
        form.addWidget(self._wifi_pair_port_edit, 1, 1)

        self._wifi_code_edit = QLineEdit()
        self._wifi_code_edit.setPlaceholderText("Six-digit code from Android")
        self._wifi_code_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addWidget(QLabel("Pairing code"), 2, 0)
        form.addWidget(self._wifi_code_edit, 2, 1)

        self._wifi_connect_port_edit = QLineEdit(str(port) if port else "")
        self._wifi_connect_port_edit.setPlaceholderText("Wireless debugging port")
        form.addWidget(QLabel("Connection port"), 3, 0)
        form.addWidget(self._wifi_connect_port_edit, 3, 1)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        self._wifi_discover_btn = QPushButton("Discover")
        self._wifi_discover_btn.setObjectName("secondaryButton")
        self._wifi_discover_btn.clicked.connect(self.wifi_discover_requested.emit)
        buttons.addWidget(self._wifi_discover_btn)

        self._wifi_pair_btn = QPushButton("Pair")
        self._wifi_pair_btn.setObjectName("secondaryButton")
        self._wifi_pair_btn.clicked.connect(self._on_wifi_pair_clicked)
        buttons.addWidget(self._wifi_pair_btn)

        self._wifi_connect_btn = QPushButton("Connect / Reconnect")
        self._wifi_connect_btn.setObjectName("primaryButton")
        self._wifi_connect_btn.clicked.connect(self._on_wifi_connect_clicked)
        buttons.addWidget(self._wifi_connect_btn)

        self._wifi_disconnect_btn = QPushButton("Disconnect")
        self._wifi_disconnect_btn.setObjectName("secondaryButton")
        self._wifi_disconnect_btn.clicked.connect(self._on_wifi_disconnect_clicked)
        buttons.addWidget(self._wifi_disconnect_btn)
        layout.addLayout(buttons)

        self._wifi_metrics_label = QLabel("Wi-Fi address: —   ·   Latency: —   ·   Transfer: —")
        self._wifi_metrics_label.setObjectName("fieldValue")
        self._wifi_metrics_label.setWordWrap(True)
        layout.addWidget(self._wifi_metrics_label)

        self._wifi_status_label = QLabel("")
        self._wifi_status_label.setObjectName("mutedText")
        self._wifi_status_label.setWordWrap(True)
        layout.addWidget(self._wifi_status_label)

        limits = QLabel(
            "Use the ADB panel for Android Wireless Debugging, or start the companion "
            "server below to pair the native Android app. The companion server is "
            "separate from ADB and binds only to a private network address."
        )
        limits.setObjectName("mutedText")
        limits.setWordWrap(True)
        layout.addWidget(limits)
        return card

    def _build_companion_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        title = QLabel("DroidDesk Android Companion")
        title.setObjectName("cardTitle")
        layout.addWidget(title)

        instructions = QLabel(
            "Start the private-network TLS server, then connect from the Android app. "
            "Compare the SHA-256 certificate fingerprint shown here with the app "
            "before pairing. The listener binds only to an active private IPv4 interface."
        )
        instructions.setObjectName("mutedText")
        instructions.setWordWrap(True)
        layout.addWidget(instructions)

        self._companion_status_label = QLabel("Server stopped.")
        self._companion_status_label.setObjectName("mutedText")
        self._companion_status_label.setWordWrap(True)
        layout.addWidget(self._companion_status_label)

        self._companion_endpoint_label = QLabel("Address: —")
        self._companion_endpoint_label.setObjectName("fieldValue")
        self._companion_endpoint_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self._companion_endpoint_label)

        self._companion_pairing_label = QLabel("Pairing code: —")
        self._companion_pairing_label.setObjectName("fieldValue")
        self._companion_pairing_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self._companion_pairing_label)

        self._companion_fingerprint_label = QLabel("TLS SHA-256 fingerprint: —")
        self._companion_fingerprint_label.setObjectName("fieldValue")
        self._companion_fingerprint_label.setWordWrap(True)
        self._companion_fingerprint_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self._companion_fingerprint_label)

        self._companion_peer_label = QLabel("Android app: not connected")
        self._companion_peer_label.setObjectName("mutedText")
        layout.addWidget(self._companion_peer_label)

        self._companion_metrics_label = QLabel(
            "Companion address: —   ·   Latency: —   ·   Transfer: —"
        )
        self._companion_metrics_label.setObjectName("fieldValue")
        self._companion_metrics_label.setWordWrap(True)
        layout.addWidget(self._companion_metrics_label)

        controls = QHBoxLayout()
        self._companion_server_button = QPushButton("Start companion server")
        self._companion_server_button.setObjectName("primaryButton")
        self._companion_server_button.clicked.connect(self._toggle_companion_server)
        controls.addWidget(self._companion_server_button)

        self._companion_send_file_button = QPushButton("Send file to Android")
        self._companion_send_file_button.setObjectName("secondaryButton")
        self._companion_send_file_button.setEnabled(False)
        self._companion_send_file_button.clicked.connect(
            self.companion_send_file_requested.emit
        )
        controls.addWidget(self._companion_send_file_button)
        forget_button = QPushButton("Forget paired phones")
        forget_button.setObjectName("secondaryButton")
        forget_button.clicked.connect(self.companion_forget_requested.emit)
        controls.addWidget(forget_button)
        layout.addLayout(controls)

        self._clipboard_sync_checkbox = QCheckBox("Allow clipboard synchronization")
        self._clipboard_sync_checkbox.toggled.connect(
            lambda: self._emit_companion_permissions()
        )
        layout.addWidget(self._clipboard_sync_checkbox)

        self._remote_control_checkbox = QCheckBox(
            "Allow the paired Android app to control this PC"
        )
        self._remote_control_checkbox.toggled.connect(
            lambda: self._emit_companion_permissions()
        )
        layout.addWidget(self._remote_control_checkbox)

        self._share_pc_screen_checkbox = QCheckBox(
            "Share this PC screen with the Android app"
        )
        self._share_pc_screen_checkbox.toggled.connect(
            self.companion_screen_share_changed.emit
        )
        layout.addWidget(self._share_pc_screen_checkbox)

        self._companion_remote_phone_checkbox = QCheckBox(
            "Allow this PC to control the Android phone (enable Accessibility on Android too)"
        )
        self._companion_remote_phone_checkbox.toggled.connect(
            lambda: self._emit_companion_permissions()
        )
        layout.addWidget(self._companion_remote_phone_checkbox)

        self._companion_remote_text_edit = QLineEdit()
        self._companion_remote_text_edit.setPlaceholderText(
            "Text to type on the Android phone"
        )
        remote_text_row = QHBoxLayout()
        remote_text_row.addWidget(self._companion_remote_text_edit, 1)
        send_text_button = QPushButton("Send text")
        send_text_button.setObjectName("secondaryButton")
        send_text_button.clicked.connect(self._send_android_text)
        remote_text_row.addWidget(send_text_button)
        layout.addLayout(remote_text_row)

        self._companion_screen_preview = _ScreenPreview(
            "Phone screen preview appears here when shared."
        )
        self._companion_screen_preview.setObjectName("mutedText")
        self._companion_screen_preview.setMinimumSize(320, 180)
        self._companion_screen_preview.setMaximumHeight(360)
        self._companion_screen_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._companion_screen_preview.clicked.connect(
            self._on_companion_screen_clicked
        )
        layout.addWidget(self._companion_screen_preview)
        return card

    def _toggle_companion_server(self) -> None:
        self.companion_server_toggle_requested.emit(
            self._companion_server_button.text() == "Start companion server"
        )

    def _emit_companion_permissions(self) -> None:
        self.companion_permissions_changed.emit(
            self._clipboard_sync_checkbox.isChecked(),
            self._remote_control_checkbox.isChecked(),
            self._companion_remote_phone_checkbox.isChecked(),
        )

    def _on_companion_screen_clicked(self, x: float, y: float) -> None:
        if not self._companion_remote_phone_checkbox.isChecked():
            self.set_companion_status(
                "Enable Windows-to-Android control and Android Accessibility first.",
                is_error=True,
            )
            return
        self.companion_android_input_requested.emit({"action": "tap", "x": x, "y": y})

    def _send_android_text(self) -> None:
        text = self._companion_remote_text_edit.text()
        if not text:
            return
        if not self._companion_remote_phone_checkbox.isChecked():
            self.set_companion_status(
                "Enable Windows-to-Android control and Android Accessibility first.",
                is_error=True,
            )
            return
        self.companion_android_input_requested.emit({"action": "text", "text": text})
        self._companion_remote_text_edit.clear()

    def _on_mode_combo_changed(self, index: int) -> None:
        if self._suppress_mode_combo or index < 0:
            return
        mode = self._mode_combo.itemData(index)
        if mode in {"usb", "wifi"}:
            self._wifi_card.setVisible(mode == "wifi")
            self._companion_card.setVisible(mode == "wifi")
            self.connection_mode_changed.emit(mode)

    def _on_wifi_service_selected(self, index: int) -> None:
        if index <= 0:
            return
        service = self._wifi_services_combo.itemData(index)
        if not isinstance(service, WifiAdbService):
            return
        self._wifi_host_edit.setText(service.host)
        port_edit = self._wifi_pair_port_edit if service.is_pairing else self._wifi_connect_port_edit
        port_edit.setText(str(service.port))

    def _read_wifi_endpoint(self, port_edit: QLineEdit) -> tuple[str, int] | None:
        host = self._wifi_host_edit.text().strip()
        try:
            port = int(port_edit.text().strip())
        except ValueError:
            self.set_wifi_status("Enter a valid port number.", is_error=True)
            return None
        return host, port

    def _on_wifi_pair_clicked(self) -> None:
        endpoint = self._read_wifi_endpoint(self._wifi_pair_port_edit)
        if endpoint is None:
            return
        code = self._wifi_code_edit.text()
        self._wifi_code_edit.clear()
        self.wifi_pair_requested.emit(endpoint[0], endpoint[1], code)

    def _on_wifi_connect_clicked(self) -> None:
        endpoint = self._read_wifi_endpoint(self._wifi_connect_port_edit)
        if endpoint is not None:
            self.wifi_connect_requested.emit(*endpoint)

    def _on_wifi_disconnect_clicked(self) -> None:
        endpoint = self._read_wifi_endpoint(self._wifi_connect_port_edit)
        if endpoint is not None:
            self.wifi_disconnect_requested.emit(*endpoint)

    def set_connection_mode(self, mode: str) -> None:
        index = self._mode_combo.findData(mode)
        if index >= 0 and self._mode_combo.currentIndex() != index:
            self._suppress_mode_combo = True
            try:
                self._mode_combo.setCurrentIndex(index)
            finally:
                self._suppress_mode_combo = False
        self._wifi_card.setVisible(mode == "wifi")
        self._companion_card.setVisible(mode == "wifi")

    def set_companion_server(
        self,
        running: bool,
        host: str | None = None,
        port: int = 0,
        pairing_code: str = "",
        fingerprint: str = "",
    ) -> None:
        self._companion_server_button.setText(
            "Stop companion server" if running else "Start companion server"
        )
        self._companion_send_file_button.setEnabled(
            running and self._companion_peer_connected
        )
        self._companion_endpoint_label.setText(
            f"Address: {host}:{port}" if running and host else "Address: —"
        )
        self._companion_pairing_label.setText(
            f"Pairing code: {pairing_code}"
            if running and pairing_code
            else "Pairing code: —"
        )
        self._companion_fingerprint_label.setText(
            f"TLS SHA-256 fingerprint: {fingerprint}"
            if running and fingerprint
            else "TLS SHA-256 fingerprint: —"
        )
        if not running:
            self._companion_peer_connected = False
            self._companion_peer_label.setText("Android app: not connected")
            self.set_companion_metrics(None, None, None)

    def set_companion_status(self, message: str, *, is_error: bool = False) -> None:
        self._companion_status_label.setStyleSheet(
            "color: #f27474;" if is_error else "color: #4ad295;"
        )
        self._companion_status_label.setText(message)

    def set_companion_peer(self, name: str, connected: bool) -> None:
        self._companion_peer_connected = connected
        state = "connected" if connected else "disconnected"
        self._companion_peer_label.setText(f"Android app: {name} ({state})")
        self._companion_send_file_button.setEnabled(
            connected and self._companion_server_button.text() == "Stop companion server"
        )

    def set_companion_metrics(
        self,
        host: str | None,
        latency_ms: float | None,
        transfer_bytes_per_second: float | None,
    ) -> None:
        host_text = host or "—"
        latency_text = f"{latency_ms:.0f} ms" if latency_ms is not None else "—"
        speed_text = self._format_transfer_rate(transfer_bytes_per_second)
        self._companion_metrics_label.setText(
            f"Companion address: {host_text}   ·   Latency: {latency_text}   ·   "
            f"Transfer: {speed_text}"
        )

    def set_companion_screen_frame(self, frame: bytes) -> None:
        image = QImage.fromData(frame)
        if image.isNull():
            self.set_companion_status(
                "Received an invalid phone screen frame.", is_error=True
            )
            return
        self._companion_screen_preview.setPixmap(
            QPixmap.fromImage(image).scaled(
                self._companion_screen_preview.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def set_wifi_values(self, host: str | None, port: int) -> None:
        self._wifi_host_edit.setText(host or "")
        self._wifi_connect_port_edit.setText(str(port) if port else "")

    def set_wifi_busy(self, busy: bool) -> None:
        for button in (
            self._wifi_discover_btn,
            self._wifi_pair_btn,
            self._wifi_connect_btn,
            self._wifi_disconnect_btn,
        ):
            button.setEnabled(not busy)

    def set_wifi_status(
        self,
        message: str,
        *,
        is_error: bool = False,
        services: list[WifiAdbService] | None = None,
    ) -> None:
        self._wifi_status_label.setStyleSheet("color: #f27474;" if is_error else "color: #4ad295;")
        self._wifi_status_label.setText(message)
        if services is None:
            return
        self._wifi_services_combo.clear()
        self._wifi_services_combo.addItem("Discovered ADB TLS endpoints")
        for service in services:
            kind = "Pairing" if service.is_pairing else "Connect"
            self._wifi_services_combo.addItem(
                f"{service.name} · {kind} · {service.endpoint}",
                service,
            )

    def set_wifi_metrics(
        self,
        host: str | None,
        latency_ms: float | None,
        transfer_bytes_per_second: float | None = None,
    ) -> None:
        ip_text = host or "—"
        latency_text = f"{latency_ms:.0f} ms" if latency_ms is not None else "—"
        speed_text = self._format_transfer_rate(transfer_bytes_per_second)
        self._wifi_metrics_label.setText(
            f"Wi-Fi address: {ip_text}   ·   Latency: {latency_text}   ·   Transfer: {speed_text}"
        )

    @staticmethod
    def _format_transfer_rate(rate: float | None) -> str:
        if rate is None or rate <= 0:
            return "—"
        if rate >= 1024 * 1024:
            return f"{rate / (1024 * 1024):.1f} MB/s"
        if rate >= 1024:
            return f"{rate / 1024:.1f} KB/s"
        return f"{rate:.0f} B/s"

    def _build_device_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        vbox = QVBoxLayout(card)
        vbox.setContentsMargins(20, 18, 20, 18)
        vbox.setSpacing(12)

        title = QLabel("Phone Information")
        title.setObjectName("cardTitle")
        vbox.addWidget(title)

        form = QGridLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setColumnStretch(1, 1)

        self._model_val = self._add_field_row(form, 0, "Model")
        self._manufacturer_val = self._add_field_row(form, 1, "Manufacturer")
        self._android_val = self._add_field_row(form, 2, "Android version")
        self._ram_val = self._add_field_row(form, 3, "Total RAM")
        self._screen_val = self._add_field_row(form, 4, "Screen size")
        self._serial_val = self._add_field_row(form, 5, "Device serial")

        bat_lbl = QLabel("Battery")
        bat_lbl.setObjectName("fieldLabel")
        self._battery_bar = QProgressBar()
        self._battery_bar.setObjectName("batteryBar")
        self._battery_bar.setRange(0, 100)
        self._battery_bar.setValue(0)
        self._battery_bar.setFormat("—")
        form.addWidget(bat_lbl, 6, 0, Qt.AlignmentFlag.AlignVCenter)
        form.addWidget(self._battery_bar, 6, 1, Qt.AlignmentFlag.AlignVCenter)

        vbox.addLayout(form)
        vbox.addStretch(1)
        return card

    def _build_tools_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        vbox = QVBoxLayout(card)
        vbox.setContentsMargins(20, 18, 20, 18)
        vbox.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("Tool Status")
        title.setObjectName("cardTitle")
        header.addWidget(title, 1)

        cfg_btn = QPushButton("Configure paths")
        cfg_btn.setObjectName("secondaryButton")
        cfg_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cfg_btn.clicked.connect(self.open_settings_requested.emit)
        header.addWidget(cfg_btn)
        vbox.addLayout(header)

        self._adb_tag, self._adb_detail = self._add_tool_row(vbox, "ADB (Android Platform Tools)")
        self._scrcpy_tag, self._scrcpy_detail = self._add_tool_row(vbox, "scrcpy (screen mirroring)")

        note = QLabel(
            "DroidDesk mirrors your real phone over USB or Wi-Fi — it is not an emulator. "
            "Some apps block screen capture and may appear black."
        )
        note.setObjectName("mutedText")
        note.setWordWrap(True)
        vbox.addWidget(note)
        vbox.addStretch(1)
        return card

    def _build_laptop_specs_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        vbox = QVBoxLayout(card)
        vbox.setContentsMargins(20, 18, 20, 18)
        vbox.setSpacing(12)

        title = QLabel("Laptop Specs")
        title.setObjectName("cardTitle")
        vbox.addWidget(title)

        form = QGridLayout()
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(8)
        form.setColumnStretch(1, 1)
        form.setColumnStretch(3, 1)

        self._laptop_cpu_val = self._add_field_pair(form, 0, 0, "Processor")
        self._laptop_installed_ram_val = self._add_field_pair(form, 1, 0, "Installed RAM")
        self._laptop_usable_ram_val = self._add_field_pair(form, 2, 0, "Usable RAM")
        self._laptop_gpu_val = self._add_field_pair(form, 0, 2, "Graphics")
        self._laptop_win_val = self._add_field_pair(form, 1, 2, "Windows version")
        self._laptop_res_val = self._add_field_pair(form, 2, 2, "Screen resolution")

        vbox.addLayout(form)
        return card

    def _add_field_pair(self, grid: QGridLayout, row: int, col: int, label_text: str) -> QLabel:
        lbl = QLabel(label_text)
        lbl.setObjectName("fieldLabel")
        val = QLabel("Unknown")
        val.setObjectName("fieldValue")
        val.setWordWrap(True)
        val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        grid.addWidget(lbl, row, col)
        grid.addWidget(val, row, col + 1)
        return val

    def set_laptop_specs(self, specs: LaptopSpecs) -> None:
        """Populate the Laptop Specs card, showing 'Unknown' for any unreadable value."""
        self._laptop_cpu_val.setText(specs.processor or "Unknown")
        self._laptop_installed_ram_val.setText(format_ram_gb(specs.installed_ram_mb))
        self._laptop_usable_ram_val.setText(format_ram_gb(specs.usable_ram_mb))
        self._laptop_gpu_val.setText(specs.graphics or "Unknown")
        self._laptop_win_val.setText(specs.windows_version or "Unknown")
        self._laptop_res_val.setText(specs.screen_resolution or "Unknown")

    def _build_activity_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        vbox = QVBoxLayout(card)
        vbox.setContentsMargins(20, 18, 20, 18)
        vbox.setSpacing(10)

        title = QLabel("Recent Activity")
        title.setObjectName("cardTitle")
        vbox.addWidget(title)

        self._activity_list = QListWidget()
        self._activity_list.setObjectName("activityList")
        self._activity_list.setMinimumHeight(140)
        self._activity_list.setMaximumHeight(220)
        vbox.addWidget(self._activity_list)
        return card

    def _add_field_row(self, grid: QGridLayout, row: int, label_text: str) -> QLabel:
        lbl = QLabel(label_text)
        lbl.setObjectName("fieldLabel")
        val = QLabel("—")
        val.setObjectName("fieldValue")
        val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        grid.addWidget(lbl, row, 0)
        grid.addWidget(val, row, 1)
        return val

    def _add_tool_row(self, parent_layout: QVBoxLayout, name: str) -> tuple[QLabel, QLabel]:
        row = QVBoxLayout()
        row.setSpacing(3)
        top = QHBoxLayout()
        lbl = QLabel(name)
        lbl.setObjectName("fieldValue")
        tag = QLabel("Checking")
        tag.setObjectName("statusTagWarn")
        top.addWidget(lbl, 1)
        top.addWidget(tag)
        row.addLayout(top)

        detail = QLabel("—")
        detail.setObjectName("mutedText")
        detail.setWordWrap(True)
        detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(detail)
        parent_layout.addLayout(row)
        return tag, detail

    def _apply_badge_style(self, state: ConnectionState) -> None:
        bg, fg, border = _BADGE_STYLES.get(state, ("#1e232c", "#a3afc2", "#323b4a"))
        self._state_badge.setText(state.label)
        self._state_badge.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border: 1px solid {border}; "
            "border-radius: 10px; padding: 4px 10px; font-size: 11px; font-weight: 700;"
        )

    def _update_tool_display(
        self,
        tag: QLabel,
        detail: QLabel,
        status: ToolStatus,
        missing_is_error: bool,
    ) -> None:
        if status.found:
            tag.setText("Found")
            tag.setObjectName("statusTagOk")
            version_part = f"Version {status.version}" if status.version else "Version unknown"
            source_map = {"custom": "custom path", "path": "system PATH", "common": "default location"}
            source_part = source_map.get(status.source, status.source)
            detail.setText(f"{version_part} · {source_part}\n{status.path or ''}")
        else:
            tag.setText("Missing")
            tag.setObjectName("statusTagErr" if missing_is_error else "statusTagWarn")
            detail.setText(status.error or "Not installed or path not configured.")
        # Re-polish so QSS updates after objectName change.
        tag.style().unpolish(tag)
        tag.style().polish(tag)

    def _update_device_details(self, device: DeviceRecord | None) -> None:
        if device is None:
            self._model_val.setText("—")
            self._manufacturer_val.setText("—")
            self._android_val.setText("—")
            self._ram_val.setText("—")
            self._screen_val.setText("—")
            self._serial_val.setText("—")
            self._battery_bar.setValue(0)
            self._battery_bar.setFormat("—")
            return

        self._model_val.setText(device.model or "—")
        self._manufacturer_val.setText(device.manufacturer or "—")
        if device.android_version:
            sdk = f" (API {device.sdk_version})" if device.sdk_version else ""
            self._android_val.setText(f"Android {device.android_version}{sdk}")
        else:
            self._android_val.setText("—")
        self._ram_val.setText(device.ram_display)
        self._screen_val.setText(device.screen_size_display)
        self._serial_val.setText(device.serial)

        if device.battery_level is not None:
            self._battery_bar.setValue(device.battery_level)
            suffix = " · Charging" if device.battery_charging else ""
            self._battery_bar.setFormat(f"{device.battery_level}%{suffix}")
        else:
            self._battery_bar.setValue(0)
            self._battery_bar.setFormat("—")

    def _update_device_selector(
        self,
        devices: list[DeviceRecord],
        selected: DeviceRecord | None,
    ) -> None:
        show_selector = len(devices) > 1
        self._device_combo.setVisible(show_selector)
        if not show_selector:
            return

        items = [(f"{dev.display_name} ({dev.adb_state})", dev.serial) for dev in devices]
        selected_index = next(
            (i for i, dev in enumerate(devices) if selected and dev.serial == selected.serial),
            0,
        )
        combo = self._device_combo
        current = [(combo.itemText(i), combo.itemData(i)) for i in range(combo.count())]

        self._suppress_device_combo = True
        try:
            # Rebuild only on a real change, so an open list is left alone.
            if items != current:
                combo.clear()
                for label, serial in items:
                    combo.addItem(label, serial)
            if combo.currentIndex() != selected_index:
                combo.setCurrentIndex(selected_index)
        finally:
            self._suppress_device_combo = False

    def _on_device_combo_changed(self, index: int) -> None:
        if self._suppress_device_combo or index < 0:
            return
        serial = self._device_combo.itemData(index)
        if isinstance(serial, str) and serial:
            self.device_selected.emit(serial)

    def update_snapshot(self, snapshot: MonitorSnapshot) -> None:
        self._apply_badge_style(snapshot.state)
        self._hero_headline.setText(snapshot.headline)
        self._hero_message.setText(snapshot.message)
        self._next_step_text.setText(snapshot.next_step)

        self._update_device_details(snapshot.selected_device)
        self._update_device_selector(snapshot.devices, snapshot.selected_device)
        self._update_tool_display(self._adb_tag, self._adb_detail, snapshot.adb_status, missing_is_error=True)
        self._update_tool_display(
            self._scrcpy_tag,
            self._scrcpy_detail,
            snapshot.scrcpy_status,
            missing_is_error=False,
        )

    def append_activity(self, event: ActivityEvent) -> None:
        item = QListWidgetItem(f"{event.timestamp}   {event.message}")
        self._activity_list.insertItem(0, item)
        while self._activity_list.count() > _MAX_ACTIVITY_ITEMS:
            self._activity_list.takeItem(self._activity_list.count() - 1)

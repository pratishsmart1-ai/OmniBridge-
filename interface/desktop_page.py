"""Desktop Mode page for configuring and running scrcpy over ADB."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.adb import KEYEVENT_APP_SWITCH, KEYEVENT_BACK, KEYEVENT_HOME
from core.models import DeviceRecord, ToolStatus
from core.profiles import (
    KEYBOARD_MODE_OPTIONS,
    LOW_END_MAX_BITRATE_MBPS,
    LOW_END_MAX_FPS,
    MAX_BITRATE_MBPS,
    MAX_FPS,
    MIN_BITRATE_MBPS,
    MIN_FPS,
    QUALITY_LABELS,
    QUALITY_OPTIONS,
    RAM_PROFILES,
    RENDER_DRIVER_OPTIONS,
    VIDEO_DECODING_OPTIONS,
    EffectiveStreamParams,
    StreamSettings,
    nearest_ram_profile,
    quality_availability,
    resolve_effective_stream_params,
)


from core.system_info import get_installed_ram_mb, get_laptop_ram_mb


class DesktopPage(QWidget):
    """Desktop Mode controls: scrcpy stream, Laptop RAM profiles, quality, decoding, and Phase 3 input."""

    start_requested = Signal()
    stop_requested = Signal()
    settings_changed = Signal(str, object)  # serial, StreamSettings
    screenshot_requested = Signal()
    screenshot_folder_changed = Signal(str)
    keyevent_requested = Signal(str)  # keycode

    def __init__(
        self,
        parent: QWidget | None = None,
        laptop_ram_mb: int | None = None,
        screenshot_dir: str | None = None,
    ) -> None:
        super().__init__(parent)
        self._device: DeviceRecord | None = None
        self._installed_ram_mb = get_installed_ram_mb() if laptop_ram_mb is None else None
        self._laptop_ram_mb = get_laptop_ram_mb() if laptop_ram_mb is None else laptop_ram_mb
        self._screenshot_dir = screenshot_dir
        self._screenshot_busy = False
        self._adb_status: ToolStatus = ToolStatus(name="adb", found=False)
        self._scrcpy_status: ToolStatus = ToolStatus(name="scrcpy", found=False)
        self._settings = StreamSettings()
        self._streaming = False
        self._waiting_reconnect = False
        self._suppress_signals = False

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

        # Header
        title = QLabel("Desktop")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Mirror and control your Android phone over the selected USB or Wi-Fi connection.")
        subtitle.setObjectName("pageSubtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        # Control bar card
        ctrl_card = QFrame()
        ctrl_card.setObjectName("heroCard")
        ctrl_layout = QVBoxLayout(ctrl_card)
        ctrl_layout.setContentsMargins(22, 18, 22, 18)
        ctrl_layout.setSpacing(12)

        top_row = QHBoxLayout()
        top_row.setSpacing(12)
        status_col = QVBoxLayout()
        status_col.setSpacing(2)
        self._status_headline = QLabel("No phone connected")
        self._status_headline.setObjectName("heroHeadline")
        self._status_detail = QLabel("Connect an authorized Android phone to start mirroring.")
        self._status_detail.setObjectName("mutedText")
        self._status_detail.setWordWrap(True)
        status_col.addWidget(self._status_headline)
        status_col.addWidget(self._status_detail)
        top_row.addLayout(status_col, 1)

        self._start_btn = QPushButton("Start")
        self._start_btn.setObjectName("primaryButton")
        self._start_btn.setMinimumWidth(96)
        self._start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._start_btn.clicked.connect(self.start_requested.emit)

        self._stop_btn = QPushButton("Stop")
        self._stop_btn.setObjectName("secondaryButton")
        self._stop_btn.setMinimumWidth(96)
        self._stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._stop_btn.clicked.connect(self.stop_requested.emit)

        top_row.addWidget(self._start_btn)
        top_row.addWidget(self._stop_btn)
        ctrl_layout.addLayout(top_row)

        opts_row = QHBoxLayout()
        opts_row.setSpacing(20)
        self._audio_check = QCheckBox("Sound")
        self._audio_check.setChecked(True)
        self._audio_check.toggled.connect(self._on_control_changed)
        opts_row.addWidget(self._audio_check)

        self._fullscreen_check = QCheckBox("Fullscreen")
        self._fullscreen_check.toggled.connect(self._on_control_changed)
        opts_row.addWidget(self._fullscreen_check)

        self._low_end_check = QCheckBox("Low-end laptop")
        self._low_end_check.setToolTip(
            "Allows only 480p and 720p, and limits FPS to 30 and bitrate to 2 Mbps."
        )
        self._low_end_check.toggled.connect(self._on_control_changed)
        opts_row.addWidget(self._low_end_check)

        opts_row.addStretch(1)
        ctrl_layout.addLayout(opts_row)

        self._audio_note = QLabel("")
        self._audio_note.setObjectName("mutedText")
        self._audio_note.setWordWrap(True)
        self._audio_note.setVisible(False)
        ctrl_layout.addWidget(self._audio_note)

        layout.addWidget(ctrl_card)

        # Profile & quality grid
        grid = QGridLayout()
        grid.setSpacing(16)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.addWidget(self._build_profile_card(), 0, 0)
        grid.addWidget(self._build_decoding_card(), 0, 1)
        layout.addLayout(grid)

        # Phase 3 Input Controls & Quick Actions grid
        input_grid = QGridLayout()
        input_grid.setSpacing(16)
        input_grid.setColumnStretch(0, 1)
        input_grid.setColumnStretch(1, 1)
        input_grid.addWidget(self._build_input_card(), 0, 0)
        input_grid.addWidget(self._build_actions_card(), 0, 1)
        layout.addLayout(input_grid)

        # Summary card
        summary_card = QFrame()
        summary_card.setObjectName("card")
        summary_layout = QVBoxLayout(summary_card)
        summary_layout.setContentsMargins(20, 16, 20, 16)
        summary_layout.setSpacing(6)
        summary_title = QLabel("Effective Launch Settings")
        summary_title.setObjectName("cardTitle")
        summary_layout.addWidget(summary_title)

        self._summary_label = QLabel("—")
        self._summary_label.setObjectName("fieldValue")
        self._summary_label.setWordWrap(True)
        summary_layout.addWidget(self._summary_label)

        self._notes_label = QLabel("")
        self._notes_label.setObjectName("mutedText")
        self._notes_label.setWordWrap(True)
        summary_layout.addWidget(self._notes_label)
        layout.addWidget(summary_card)

        # Shortcuts Help card (from scrcpy 5.1 --help)
        layout.addWidget(self._build_shortcuts_card())

        layout.addStretch(1)
        self._refresh_ui()

    def _build_profile_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        vbox = QVBoxLayout(card)
        vbox.setContentsMargins(20, 18, 20, 18)
        vbox.setSpacing(12)

        title = QLabel("Laptop RAM & Video Quality")
        title.setObjectName("cardTitle")
        vbox.addWidget(title)

        form = QGridLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setColumnStretch(1, 1)

        # Laptop RAM selector
        ram_lbl = QLabel("Laptop RAM")
        ram_lbl.setObjectName("fieldLabel")
        self._ram_combo = QComboBox()
        for key in ("4gb", "6gb", "8gb", "12gb", "custom"):
            label, q, fps, br, audio = RAM_PROFILES[key]
            if q is not None:
                audio_txt = "sound on" if audio else "sound off"
                text = f"{label} ({q}, {fps} fps, {br} Mbps, {audio_txt})"
            else:
                text = label
            self._ram_combo.addItem(text, key)
        self._ram_combo.currentIndexChanged.connect(self._on_ram_profile_changed)
        form.addWidget(ram_lbl, 0, 0)
        form.addWidget(self._ram_combo, 0, 1)

        # Detected laptop RAM hint
        self._ram_hint = QLabel("Laptop RAM: —")
        self._ram_hint.setObjectName("mutedText")
        self._ram_hint.setWordWrap(True)
        form.addWidget(self._ram_hint, 1, 0, 1, 2)

        # Quality selector
        qual_lbl = QLabel("Quality")
        qual_lbl.setObjectName("fieldLabel")
        self._quality_combo = QComboBox()
        for key, label, _px in QUALITY_OPTIONS:
            self._quality_combo.addItem(label, key)
        self._quality_combo.currentIndexChanged.connect(self._on_quality_changed)
        form.addWidget(qual_lbl, 2, 0)
        form.addWidget(self._quality_combo, 2, 1)

        self._quality_reason = QLabel("")
        self._quality_reason.setObjectName("mutedText")
        self._quality_reason.setWordWrap(True)
        self._quality_reason.setVisible(False)
        form.addWidget(self._quality_reason, 3, 0, 1, 2)

        # Custom FPS & Bitrate
        fps_lbl = QLabel("FPS")
        fps_lbl.setObjectName("fieldLabel")
        self._fps_spin = QSpinBox()
        self._fps_spin.setRange(MIN_FPS, MAX_FPS)
        self._fps_spin.setSuffix(" fps")
        self._fps_spin.valueChanged.connect(self._on_control_changed)
        form.addWidget(fps_lbl, 4, 0)
        form.addWidget(self._fps_spin, 4, 1)

        br_lbl = QLabel("Bitrate")
        br_lbl.setObjectName("fieldLabel")
        self._bitrate_spin = QSpinBox()
        self._bitrate_spin.setRange(MIN_BITRATE_MBPS, MAX_BITRATE_MBPS)
        self._bitrate_spin.setSuffix(" Mbps")
        self._bitrate_spin.valueChanged.connect(self._on_control_changed)
        form.addWidget(br_lbl, 5, 0)
        form.addWidget(self._bitrate_spin, 5, 1)

        vbox.addLayout(form)
        vbox.addStretch(1)
        return card

    def _build_input_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        vbox = QVBoxLayout(card)
        vbox.setContentsMargins(20, 18, 20, 18)
        vbox.setSpacing(12)

        title = QLabel("Input Controls")
        title.setObjectName("cardTitle")
        vbox.addWidget(title)

        form = QGridLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setColumnStretch(1, 1)

        kb_lbl = QLabel("Keyboard mode")
        kb_lbl.setObjectName("fieldLabel")
        self._keyboard_combo = QComboBox()
        for key, label, _desc in KEYBOARD_MODE_OPTIONS:
            self._keyboard_combo.addItem(label, key)
        self._keyboard_combo.currentIndexChanged.connect(self._on_control_changed)
        form.addWidget(kb_lbl, 0, 0)
        form.addWidget(self._keyboard_combo, 0, 1)
        vbox.addLayout(form)

        self._keyboard_desc = QLabel("")
        self._keyboard_desc.setObjectName("mutedText")
        self._keyboard_desc.setWordWrap(True)
        vbox.addWidget(self._keyboard_desc)

        flags_row = QHBoxLayout()
        flags_row.setSpacing(18)
        self._mouse_check = QCheckBox("Mouse forwarding")
        self._mouse_check.setChecked(True)
        self._mouse_check.toggled.connect(self._on_control_changed)
        flags_row.addWidget(self._mouse_check)

        self._view_only_check = QCheckBox("View-only (--no-control)")
        self._view_only_check.setToolTip("Mirror the screen without sending keyboard or mouse input.")
        self._view_only_check.toggled.connect(self._on_control_changed)
        flags_row.addWidget(self._view_only_check)
        flags_row.addStretch(1)
        vbox.addLayout(flags_row)

        clipboard_note = QLabel(
            "Clipboard: Two-way copy and paste uses scrcpy's built-in sync (MOD+c / MOD+v). "
            "DroidDesk never logs typed text or clipboard contents."
        )
        clipboard_note.setObjectName("mutedText")
        clipboard_note.setWordWrap(True)
        vbox.addWidget(clipboard_note)

        vbox.addStretch(1)
        return card

    def _build_actions_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        vbox = QVBoxLayout(card)
        vbox.setContentsMargins(20, 18, 20, 18)
        vbox.setSpacing(12)

        title = QLabel("Phone Buttons & Screenshot")
        title.setObjectName("cardTitle")
        vbox.addWidget(title)

        nav_row = QHBoxLayout()
        nav_row.setSpacing(8)
        self._back_btn = QPushButton("Back")
        self._back_btn.setObjectName("secondaryButton")
        self._back_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._back_btn.clicked.connect(lambda: self.keyevent_requested.emit(KEYEVENT_BACK))

        self._home_btn = QPushButton("Home")
        self._home_btn.setObjectName("secondaryButton")
        self._home_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._home_btn.clicked.connect(lambda: self.keyevent_requested.emit(KEYEVENT_HOME))

        self._recents_btn = QPushButton("Recent apps")
        self._recents_btn.setObjectName("secondaryButton")
        self._recents_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._recents_btn.clicked.connect(lambda: self.keyevent_requested.emit(KEYEVENT_APP_SWITCH))

        nav_row.addWidget(self._back_btn)
        nav_row.addWidget(self._home_btn)
        nav_row.addWidget(self._recents_btn)
        nav_row.addStretch(1)
        vbox.addLayout(nav_row)

        shot_row = QHBoxLayout()
        shot_row.setSpacing(8)
        self._screenshot_btn = QPushButton("Screenshot")
        self._screenshot_btn.setObjectName("primaryButton")
        self._screenshot_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._screenshot_btn.clicked.connect(self.screenshot_requested.emit)

        self._folder_btn = QPushButton("Choose folder...")
        self._folder_btn.setObjectName("secondaryButton")
        self._folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._folder_btn.clicked.connect(self._on_choose_screenshot_folder)

        shot_row.addWidget(self._screenshot_btn)
        shot_row.addWidget(self._folder_btn)
        shot_row.addStretch(1)
        vbox.addLayout(shot_row)

        self._screenshot_folder_label = QLabel(self._format_screenshot_dir())
        self._screenshot_folder_label.setObjectName("mutedText")
        self._screenshot_folder_label.setWordWrap(True)
        self._screenshot_folder_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        vbox.addWidget(self._screenshot_folder_label)

        self._action_feedback = QLabel("")
        self._action_feedback.setObjectName("mutedText")
        self._action_feedback.setWordWrap(True)
        self._action_feedback.setVisible(False)
        vbox.addWidget(self._action_feedback)

        rot_note = QLabel(
            "Rotation: The scrcpy window follows your phone's orientation automatically. "
            "Shortcuts: MOD+r (rotate device), MOD+Left / MOD+Right (rotate display view)."
        )
        rot_note.setObjectName("mutedText")
        rot_note.setWordWrap(True)
        vbox.addWidget(rot_note)

        vbox.addStretch(1)
        return card

    def _build_shortcuts_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        vbox = QVBoxLayout(card)
        vbox.setContentsMargins(20, 16, 20, 16)
        vbox.setSpacing(10)

        title = QLabel("scrcpy 5.1 Shortcuts Help")
        title.setObjectName("cardTitle")
        vbox.addWidget(title)

        intro = QLabel("Default MOD key on Windows is Left Alt or Left Super (Windows key).")
        intro.setObjectName("mutedText")
        vbox.addWidget(intro)

        shortcuts: tuple[tuple[str, str], ...] = (
            ("MOD+f / F11", "Switch fullscreen mode"),
            ("MOD+r", "Rotate device screen"),
            ("MOD+Left / MOD+Right", "Rotate display view left / right"),
            ("MOD+Shift+Left / Right", "Flip display horizontally"),
            ("MOD+Shift+Up / Down", "Flip display vertically"),
            ("MOD+h / Middle-click", "Click on HOME"),
            ("MOD+b / Backspace / Right-click", "Click on BACK (when screen is on)"),
            ("MOD+s / 4th-click", "Click on APP_SWITCH (Recent apps)"),
            ("MOD+n / 5th-click", "Expand notification panel (MOD+Shift+n to collapse)"),
            ("MOD+c / MOD+x / MOD+v", "Copy / Cut / Paste with device clipboard (Android 7+)"),
            ("MOD+Shift+v", "Type computer clipboard text as key events"),
            ("MOD+k", "Open Physical keyboard settings on phone (UHID mode)"),
            ("MOD+o / MOD+Shift+o", "Turn phone screen off / on while mirroring"),
            ("MOD+g / MOD+w", "Resize window 1:1 / remove black borders"),
            ("MOD+i", "Toggle FPS counter in logs"),
            ("MOD+q", "Quit scrcpy window"),
        )

        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(5)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)

        half = (len(shortcuts) + 1) // 2
        for idx, (keys, desc) in enumerate(shortcuts):
            col = 0 if idx < half else 2
            row = idx if idx < half else idx - half
            k_lbl = QLabel(keys)
            k_lbl.setObjectName("fieldValue")
            d_lbl = QLabel(desc)
            d_lbl.setObjectName("mutedText")
            d_lbl.setWordWrap(True)
            grid.addWidget(k_lbl, row, col)
            grid.addWidget(d_lbl, row, col + 1)

        vbox.addLayout(grid)
        return card

    def _format_screenshot_dir(self) -> str:
        folder = self._screenshot_dir or str(Path.home() / "Pictures" / "DroidDesk")
        return f"Save to: {folder}"

    def _on_choose_screenshot_folder(self) -> None:
        start_dir = self._screenshot_dir or str(Path.home() / "Pictures")
        chosen = QFileDialog.getExistingDirectory(self, "Choose Screenshot Folder", start_dir)
        if chosen:
            self._screenshot_dir = chosen
            self._screenshot_folder_label.setText(self._format_screenshot_dir())
            self.screenshot_folder_changed.emit(chosen)

    def set_screenshot_dir(self, folder: str | None) -> None:
        self._screenshot_dir = folder
        self._screenshot_folder_label.setText(self._format_screenshot_dir())

    def set_screenshot_busy(self, busy: bool) -> None:
        self._screenshot_busy = busy
        self._refresh_ui()

    def set_action_feedback(self, message: str, is_error: bool = False) -> None:
        if not message:
            self._action_feedback.setVisible(False)
            self._action_feedback.setText("")
            return
        color = "#f27474" if is_error else "#4ad295"
        self._action_feedback.setStyleSheet(f"color: {color};")
        self._action_feedback.setText(message)
        self._action_feedback.setVisible(True)

    def _build_decoding_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        vbox = QVBoxLayout(card)
        vbox.setContentsMargins(20, 18, 20, 18)
        vbox.setSpacing(12)

        title = QLabel("Decoding & Rendering")
        title.setObjectName("cardTitle")
        vbox.addWidget(title)

        form = QGridLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setColumnStretch(1, 1)

        dec_lbl = QLabel("Video decoding")
        dec_lbl.setObjectName("fieldLabel")
        self._decoding_combo = QComboBox()
        for key, label in VIDEO_DECODING_OPTIONS:
            self._decoding_combo.addItem(label, key)
        self._decoding_combo.currentIndexChanged.connect(self._on_control_changed)
        form.addWidget(dec_lbl, 0, 0)
        form.addWidget(self._decoding_combo, 0, 1)

        drv_lbl = QLabel("Render driver")
        drv_lbl.setObjectName("fieldLabel")
        self._driver_combo = QComboBox()
        for key, label in RENDER_DRIVER_OPTIONS:
            self._driver_combo.addItem(label, key)
        self._driver_combo.currentIndexChanged.connect(self._on_control_changed)
        form.addWidget(drv_lbl, 1, 0)
        form.addWidget(self._driver_combo, 1, 1)

        vbox.addLayout(form)

        hint = QLabel(
            "Software decoding uses the CPU instead of GPU hardware acceleration "
            "(--hwdec=disabled). OpenGL is available as a render driver if the "
            "default renderer has display issues."
        )
        hint.setObjectName("mutedText")
        hint.setWordWrap(True)
        vbox.addWidget(hint)
        vbox.addStretch(1)
        return card

    def set_laptop_ram(self, installed_ram_mb: int | None, usable_ram_mb: int | None) -> None:
        """Update detected laptop RAM without overwriting a user's manual profile choice."""
        self._installed_ram_mb = installed_ram_mb
        self._laptop_ram_mb = installed_ram_mb if installed_ram_mb is not None else usable_ram_mb
        self._sync_widgets_from_settings()
        self._refresh_ui()

    def set_context(
        self,
        *,
        device: DeviceRecord | None,
        adb_status: ToolStatus,
        scrcpy_status: ToolStatus,
        settings: StreamSettings,
        streaming: bool,
        waiting_reconnect: bool = False,
    ) -> None:
        """Update device, tool availability, streaming state, and loaded per-phone settings."""
        self._device = device
        self._adb_status = adb_status
        self._scrcpy_status = scrcpy_status
        self._settings = settings.normalized()
        self._streaming = streaming
        self._waiting_reconnect = waiting_reconnect
        self._sync_widgets_from_settings()
        self._refresh_ui()

    def set_streaming_state(self, streaming: bool, waiting_reconnect: bool = False) -> None:
        self._streaming = streaming
        self._waiting_reconnect = waiting_reconnect
        self._refresh_ui()

    def current_settings(self) -> StreamSettings:
        return self._settings.normalized()

    def effective_params(self) -> EffectiveStreamParams:
        dev = self._device
        return resolve_effective_stream_params(
            self._settings,
            laptop_ram_mb=self._laptop_ram_mb,
            screen_width=dev.screen_width if dev else None,
            screen_height=dev.screen_height if dev else None,
            supports_audio=dev.supports_audio if dev else True,
        )

    def _effective_ram_profile_key(self) -> str:
        if self._settings.ram_profile == "auto":
            return nearest_ram_profile(self._laptop_ram_mb)
        return self._settings.ram_profile

    def _sync_widgets_from_settings(self) -> None:
        self._suppress_signals = True
        try:
            profile_key = self._effective_ram_profile_key()
            idx = self._ram_combo.findData(profile_key)
            if idx >= 0:
                self._ram_combo.setCurrentIndex(idx)

            eff = self.effective_params()
            q_idx = self._quality_combo.findData(eff.quality_key)
            if q_idx >= 0:
                self._quality_combo.setCurrentIndex(q_idx)

            is_custom = profile_key == "custom"
            self._fps_spin.setValue(self._settings.custom_fps if is_custom else eff.fps)
            self._bitrate_spin.setValue(
                self._settings.custom_bitrate_mbps if is_custom else eff.bitrate_mbps
            )
            self._fps_spin.setEnabled(is_custom)
            self._bitrate_spin.setEnabled(is_custom)

            self._audio_check.setChecked(eff.audio_enabled if (self._device is None or self._device.supports_audio) else False)
            self._fullscreen_check.setChecked(self._settings.fullscreen)
            self._low_end_check.setChecked(self._settings.low_end_laptop)

            dec_idx = self._decoding_combo.findData(self._settings.video_decoding)
            if dec_idx >= 0:
                self._decoding_combo.setCurrentIndex(dec_idx)

            drv_idx = self._driver_combo.findData(self._settings.render_driver)
            if drv_idx >= 0:
                self._driver_combo.setCurrentIndex(drv_idx)

            kb_idx = self._keyboard_combo.findData(self._settings.keyboard_mode)
            if kb_idx >= 0:
                self._keyboard_combo.setCurrentIndex(kb_idx)
            self._mouse_check.setChecked(self._settings.mouse_enabled)
            self._view_only_check.setChecked(self._settings.view_only)
            self._keyboard_combo.setEnabled(not self._settings.view_only)
            self._mouse_check.setEnabled(not self._settings.view_only)
            kb_desc = next(
                (desc for key, _lbl, desc in KEYBOARD_MODE_OPTIONS if key == self._settings.keyboard_mode),
                "",
            )
            self._keyboard_desc.setText(kb_desc)
        finally:
            self._suppress_signals = False

    def _collect_input_fields(self) -> tuple[str, bool, bool]:
        return (
            str(self._keyboard_combo.currentData() or "sdk"),
            self._mouse_check.isChecked(),
            self._view_only_check.isChecked(),
        )

    def _on_ram_profile_changed(self, _index: int) -> None:
        if self._suppress_signals:
            return
        profile_key = self._ram_combo.currentData()
        if not isinstance(profile_key, str):
            return
        kb_mode, mouse_on, view_only = self._collect_input_fields()
        # Changing Laptop RAM resets quality & sound overrides so the profile's defaults apply.
        if profile_key == "custom":
            self._settings = StreamSettings(
                ram_profile="custom",
                quality=self._settings.quality,
                custom_fps=self._fps_spin.value(),
                custom_bitrate_mbps=self._bitrate_spin.value(),
                low_end_laptop=self._low_end_check.isChecked(),
                audio_enabled=self._audio_check.isChecked(),
                fullscreen=self._fullscreen_check.isChecked(),
                video_decoding=str(self._decoding_combo.currentData() or "auto"),
                render_driver=str(self._driver_combo.currentData() or "auto"),
                keyboard_mode=kb_mode,
                mouse_enabled=mouse_on,
                view_only=view_only,
            ).normalized()
        else:
            self._settings = StreamSettings(
                ram_profile=profile_key,
                quality=None,
                custom_fps=self._fps_spin.value(),
                custom_bitrate_mbps=self._bitrate_spin.value(),
                low_end_laptop=self._low_end_check.isChecked(),
                audio_enabled=None,
                fullscreen=self._fullscreen_check.isChecked(),
                video_decoding=str(self._decoding_combo.currentData() or "auto"),
                render_driver=str(self._driver_combo.currentData() or "auto"),
                keyboard_mode=kb_mode,
                mouse_enabled=mouse_on,
                view_only=view_only,
            ).normalized()
        self._sync_widgets_from_settings()
        self._refresh_ui()
        self._emit_settings_changed()

    def _on_quality_changed(self, _index: int) -> None:
        if self._suppress_signals:
            return
        q_key = self._quality_combo.currentData()
        if not isinstance(q_key, str):
            return
        kb_mode, mouse_on, view_only = self._collect_input_fields()
        self._settings = StreamSettings(
            ram_profile=self._effective_ram_profile_key(),
            quality=q_key,
            custom_fps=self._fps_spin.value(),
            custom_bitrate_mbps=self._bitrate_spin.value(),
            low_end_laptop=self._low_end_check.isChecked(),
            audio_enabled=self._audio_check.isChecked(),
            fullscreen=self._fullscreen_check.isChecked(),
            video_decoding=str(self._decoding_combo.currentData() or "auto"),
            render_driver=str(self._driver_combo.currentData() or "auto"),
            keyboard_mode=kb_mode,
            mouse_enabled=mouse_on,
            view_only=view_only,
        ).normalized()
        self._sync_widgets_from_settings()
        self._refresh_ui()
        self._emit_settings_changed()

    def _on_control_changed(self, *_args) -> None:
        if self._suppress_signals:
            return
        profile_key = self._effective_ram_profile_key()
        kb_mode, mouse_on, view_only = self._collect_input_fields()
        self._settings = StreamSettings(
            ram_profile=profile_key,
            quality=self._settings.quality,
            custom_fps=self._fps_spin.value(),
            custom_bitrate_mbps=self._bitrate_spin.value(),
            low_end_laptop=self._low_end_check.isChecked(),
            audio_enabled=self._audio_check.isChecked(),
            fullscreen=self._fullscreen_check.isChecked(),
            video_decoding=str(self._decoding_combo.currentData() or "auto"),
            render_driver=str(self._driver_combo.currentData() or "auto"),
            keyboard_mode=kb_mode,
            mouse_enabled=mouse_on,
            view_only=view_only,
        ).normalized()
        self._sync_widgets_from_settings()
        self._refresh_ui()
        self._emit_settings_changed()

    def _emit_settings_changed(self) -> None:
        if self._device is not None and self._device.serial:
            self.settings_changed.emit(self._device.serial, self._settings.normalized())

    def _refresh_quality_item_states(self) -> None:
        dev = self._device
        sw = dev.screen_width if dev else None
        sh = dev.screen_height if dev else None
        low_end = self._settings.low_end_laptop

        model = self._quality_combo.model()
        disabled_reasons: list[str] = []
        if isinstance(model, QStandardItemModel):
            for i in range(self._quality_combo.count()):
                q_key = self._quality_combo.itemData(i)
                label = QUALITY_LABELS.get(q_key, str(q_key))
                ok, reason = quality_availability(q_key, sw, sh, low_end)
                item = model.item(i)
                if item is not None:
                    item.setEnabled(ok)
                    item.setToolTip(reason or "")
                if not ok and reason:
                    disabled_reasons.append(f"{label}: {reason}")

        if disabled_reasons:
            self._quality_reason.setText("Unavailable — " + disabled_reasons[0])
            self._quality_reason.setVisible(True)
        else:
            self._quality_reason.setText("")
            self._quality_reason.setVisible(False)

    def _refresh_ui(self) -> None:
        dev = self._device
        ready = (
            dev is not None
            and dev.adb_state == "device"
            and self._adb_status.found
            and self._scrcpy_status.found
        )

        # Phone action buttons enabled only when an authorized phone is connected via ADB
        adb_ready = dev is not None and dev.adb_state == "device" and self._adb_status.found
        self._back_btn.setEnabled(adb_ready)
        self._home_btn.setEnabled(adb_ready)
        self._recents_btn.setEnabled(adb_ready)
        self._screenshot_btn.setEnabled(adb_ready and not self._screenshot_busy)

        # Hide Sound option if phone is below Android 11
        supports_audio = dev.supports_audio if dev else True
        self._audio_check.setVisible(supports_audio)
        if not supports_audio:
            self._audio_note.setText(
                f"Sound is hidden because {dev.display_name} runs Android {dev.android_version or 'below 11'} "
                "(scrcpy audio requires Android 11+)."
            )
            self._audio_note.setVisible(True)
        else:
            self._audio_note.setText("")
            self._audio_note.setVisible(False)

        # Start / Stop button states
        if self._streaming:
            self._status_headline.setText(f"Streaming {dev.display_name if dev else 'phone'}")
            self._status_detail.setText("scrcpy is running in its own window. Click Stop to end mirroring.")
            self._start_btn.setEnabled(False)
            self._stop_btn.setEnabled(True)
        elif self._waiting_reconnect:
            self._status_headline.setText("Waiting for phone to reconnect...")
            self._status_detail.setText(
                "Mirroring will restart automatically when your phone reconnects. Click Stop to cancel."
            )
            self._start_btn.setEnabled(False)
            self._stop_btn.setEnabled(True)
        elif not self._scrcpy_status.found:
            self._status_headline.setText("scrcpy not found")
            self._status_detail.setText("Install scrcpy or set its path in Settings to enable Desktop Mode.")
            self._start_btn.setEnabled(False)
            self._stop_btn.setEnabled(False)
        elif not self._adb_status.found:
            self._status_headline.setText("ADB not found")
            self._status_detail.setText("Install Android Platform Tools or set adb.exe in Settings.")
            self._start_btn.setEnabled(False)
            self._stop_btn.setEnabled(False)
        elif dev is None or dev.adb_state != "device":
            self._status_headline.setText("No authorized phone connected")
            self._status_detail.setText(
                "Connect over USB with debugging authorized, or pair the phone using Wi-Fi Wireless Debugging."
            )
            self._start_btn.setEnabled(False)
            self._stop_btn.setEnabled(False)
        else:
            self._status_headline.setText(f"Ready to mirror {dev.display_name}")
            self._status_detail.setText("Click Start to open scrcpy in its own window.")
            self._start_btn.setEnabled(True)
            self._stop_btn.setEnabled(False)

        # Detected laptop RAM hint (prefers installed RAM, falls back to usable RAM)
        screen_part = dev.screen_size_display if dev else "—"
        if self._laptop_ram_mb:
            nearest = nearest_ram_profile(self._laptop_ram_mb)
            nearest_lbl = RAM_PROFILES[nearest][0]
            laptop_gb = self._laptop_ram_mb / 1024
            kind = "Installed" if self._installed_ram_mb else "Usable"
            self._ram_hint.setText(
                f"{kind} laptop RAM: {laptop_gb:.1f} GB · Nearest profile: {nearest_lbl} · Phone screen: {screen_part}"
            )
        else:
            self._ram_hint.setText(f"Laptop RAM: Unknown · Phone screen: {screen_part}")

        self._refresh_quality_item_states()

        # Summary of effective launch params
        eff = self.effective_params()
        size_part = f"--max-size={eff.max_size}" if eff.max_size else "native size"
        audio_part = "Sound on" if eff.audio_enabled else "Sound off"
        fs_part = "Fullscreen" if eff.fullscreen else "Windowed"
        dec_part = "Software decoding" if eff.video_decoding == "software" else "Auto decoding"
        drv_part = f"Driver: {eff.render_driver}" if eff.render_driver != "auto" else "Driver: auto"
        if eff.view_only:
            input_part = "View-only"
        else:
            kb_part = "UHID keyboard" if eff.keyboard_mode == "uhid" else "SDK keyboard"
            mouse_part = "Mouse on" if eff.mouse_enabled else "Mouse off"
            input_part = f"{kb_part}, {mouse_part}"
        self._summary_label.setText(
            f"{QUALITY_LABELS[eff.quality_key]} ({size_part})  ·  {eff.fps} fps  ·  "
            f"{eff.bitrate_mbps} Mbps  ·  {audio_part}  ·  {fs_part}  ·  {dec_part}  ·  "
            f"{drv_part}  ·  {input_part}"
        )

        notes = list(eff.notes)
        if self._settings.low_end_laptop:
            notes.append(
                f"Low-end laptop mode active (max 720p, {LOW_END_MAX_FPS} fps, {LOW_END_MAX_BITRATE_MBPS} Mbps)."
            )
        self._notes_label.setText(" ".join(notes))
        self._notes_label.setVisible(bool(notes))

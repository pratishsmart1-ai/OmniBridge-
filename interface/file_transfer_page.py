"""Two-panel Android <-> Laptop file manager page for DroidDesk."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QProgressBar,
    QScrollArea,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.file_transfer import (
    AndroidFileItem,
    FileTransferQueue,
    TransferProgress,
    delete_android_path,
    list_android_directory,
    make_android_directory,
)
from core.models import DeviceRecord, ToolStatus


def _format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    if size_bytes < 1024 * 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MB"
    return f"{size_bytes / (1024 * 1024 * 1024):.2f} GB"


def _file_icon(is_dir: bool) -> str:
    return "\U0001F4C1" if is_dir else "\U0001F4C4"


class _AndroidDirectoryWorker(QThread):
    """Lists one Android directory without blocking the interface."""

    result_ready = Signal(str, str, object, object)

    def __init__(self, adb_path: str, serial: str, remote_path: str, parent=None) -> None:
        super().__init__(parent)
        self._adb_path = adb_path
        self._serial = serial
        self._remote_path = remote_path

    def run(self) -> None:
        items, error = list_android_directory(
            self._adb_path,
            self._serial,
            self._remote_path,
        )
        self.result_ready.emit(self._serial, self._remote_path, items, error)


class _FileTreeWidget(QTreeWidget):
    """Tree widget showing files/folders with checkboxes for selection."""

    item_activated_custom = Signal(object)

    def __init__(self, is_android: bool, parent=None) -> None:
        super().__init__(parent)
        self._is_android = is_android
        self.setHeaderLabels(["Name", "Size", "Type"])
        self.setColumnWidth(0, 260)
        self.setColumnWidth(1, 100)
        self.setColumnWidth(2, 80)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setAlternatingRowColors(True)
        self.setRootIsDecorated(True)
        self.itemDoubleClicked.connect(self._on_double_clicked)

    def _on_double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if data is None:
            return
        if self._is_android and isinstance(data, AndroidFileItem):
            if data.is_dir:
                self.item_activated_custom.emit(data)
        elif not self._is_android and isinstance(data, Path):
            if data.is_dir():
                self.item_activated_custom.emit(data)

    def add_item(self, name: str, size: int, is_dir: bool, data_obj) -> None:
        item = QTreeWidgetItem([
            f"{_file_icon(is_dir)}  {name}",
            "" if is_dir else _format_size(size),
            "Folder" if is_dir else "File",
        ])
        item.setData(0, Qt.ItemDataRole.UserRole, data_obj)
        item.setCheckState(0, Qt.CheckState.Unchecked)
        item.setFlags(
            item.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
        )
        self.addTopLevelItem(item)

    def clear_items(self) -> None:
        self.clear()
        self.setHeaderLabels(["Name", "Size", "Type"])

    def get_checked_items(self) -> list:
        results = []
        for i in range(self.topLevelItemCount()):
            item = self.topLevelItem(i)
            if item.checkState(0) == Qt.CheckState.Checked:
                results.append(item.data(0, Qt.ItemDataRole.UserRole))
        return results

    def select_all(self) -> None:
        for i in range(self.topLevelItemCount()):
            self.topLevelItem(i).setCheckState(0, Qt.CheckState.Checked)

    def select_none(self) -> None:
        for i in range(self.topLevelItemCount()):
            self.topLevelItem(i).setCheckState(0, Qt.CheckState.Unchecked)


class FileTransferPage(QWidget):
    """Two-panel file transfer page."""

    transfer_rate_changed = Signal(object)  # bytes per second | None

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._device: DeviceRecord | None = None
        self._adb_status: ToolStatus = ToolStatus(name="adb", found=False)
        self._current_android_path = "/sdcard"
        self._current_local_path = str(Path.home())
        self._transfer_queue: QThread | None = None
        self._directory_worker: _AndroidDirectoryWorker | None = None
        self._pending_android_refresh = False
        self._build_ui()
        self._refresh_android()
        self._refresh_local()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(18)
        scroll.setWidget(container)
        title = QLabel("File Transfer")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Copy files between your Android phone and laptop over USB or Wi-Fi.")
        subtitle.setObjectName("pageSubtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)
        self._splitter = QSplitter(Qt.Orientation.Horizontal)
        self._splitter.setChildrenCollapsible(False)
        layout.addWidget(self._splitter, 1)
        android_panel = QFrame()
        android_panel.setObjectName("card")
        android_layout = QVBoxLayout(android_panel)
        android_layout.setContentsMargins(20, 18, 20, 18)
        android_layout.setSpacing(10)
        a_title = QLabel("Android Files")
        a_title.setObjectName("cardTitle")
        android_layout.addWidget(a_title)
        a_path_row = QHBoxLayout()
        self._android_path_edit = QLineEdit()
        self._android_path_edit.setReadOnly(True)
        self._android_path_edit.setText("/sdcard")
        self._android_path_edit.setObjectName("fieldValue")
        a_path_row.addWidget(self._android_path_edit, 1)
        self._android_up_btn = QPushButton("Up")
        self._android_up_btn.setObjectName("secondaryButton")
        self._android_up_btn.setMaximumWidth(60)
        self._android_up_btn.clicked.connect(self._android_go_up)
        a_path_row.addWidget(self._android_up_btn)
        self._android_refresh_btn = QPushButton("Refresh")
        self._android_refresh_btn.setObjectName("secondaryButton")
        self._android_refresh_btn.setMaximumWidth(80)
        self._android_refresh_btn.clicked.connect(self._refresh_android)
        a_path_row.addWidget(self._android_refresh_btn)
        android_layout.addLayout(a_path_row)
        self._android_tree = _FileTreeWidget(is_android=True)
        self._android_tree.item_activated_custom.connect(self._android_enter_folder)
        android_layout.addWidget(self._android_tree, 1)
        a_btn_row = QHBoxLayout()
        self._android_mkdir_btn = QPushButton("New Folder")
        self._android_mkdir_btn.setObjectName("secondaryButton")
        self._android_mkdir_btn.clicked.connect(self._android_make_folder)
        a_btn_row.addWidget(self._android_mkdir_btn)
        self._android_delete_btn = QPushButton("Delete")
        self._android_delete_btn.setObjectName("secondaryButton")
        self._android_delete_btn.clicked.connect(self._android_delete_selected)
        a_btn_row.addWidget(self._android_delete_btn)
        a_btn_row.addStretch(1)
        android_layout.addLayout(a_btn_row)
        self._splitter.addWidget(android_panel)
        laptop_panel = QFrame()
        laptop_panel.setObjectName("card")
        laptop_layout = QVBoxLayout(laptop_panel)
        laptop_layout.setContentsMargins(20, 18, 20, 18)
        laptop_layout.setSpacing(10)
        l_title = QLabel("Laptop Files")
        l_title.setObjectName("cardTitle")
        laptop_layout.addWidget(l_title)
        l_path_row = QHBoxLayout()
        self._laptop_path_edit = QLineEdit()
        self._laptop_path_edit.setReadOnly(True)
        self._laptop_path_edit.setText(str(Path.home()))
        self._laptop_path_edit.setObjectName("fieldValue")
        l_path_row.addWidget(self._laptop_path_edit, 1)
        self._laptop_browse_btn = QPushButton("Browse…")
        self._laptop_browse_btn.setObjectName("secondaryButton")
        self._laptop_browse_btn.setMaximumWidth(90)
        self._laptop_browse_btn.clicked.connect(self._laptop_browse_folder)
        l_path_row.addWidget(self._laptop_browse_btn)
        self._laptop_refresh_btn = QPushButton("Refresh")
        self._laptop_refresh_btn.setObjectName("secondaryButton")
        self._laptop_refresh_btn.setMaximumWidth(80)
        self._laptop_refresh_btn.clicked.connect(self._refresh_local)
        l_path_row.addWidget(self._laptop_refresh_btn)
        laptop_layout.addLayout(l_path_row)
        self._laptop_tree = _FileTreeWidget(is_android=False)
        self._laptop_tree.item_activated_custom.connect(self._laptop_enter_folder)
        laptop_layout.addWidget(self._laptop_tree, 1)
        l_btn_row = QHBoxLayout()
        self._laptop_select_all_btn = QPushButton("Select All")
        self._laptop_select_all_btn.setObjectName("secondaryButton")
        self._laptop_select_all_btn.setMaximumWidth(80)
        self._laptop_select_all_btn.clicked.connect(self._laptop_tree.select_all)
        l_btn_row.addWidget(self._laptop_select_all_btn)
        self._laptop_select_none_btn = QPushButton("Select None")
        self._laptop_select_none_btn.setObjectName("secondaryButton")
        self._laptop_select_none_btn.setMaximumWidth(80)
        self._laptop_select_none_btn.clicked.connect(self._laptop_tree.select_none)
        l_btn_row.addWidget(self._laptop_select_none_btn)
        l_btn_row.addStretch(1)
        laptop_layout.addLayout(l_btn_row)
        self._splitter.addWidget(laptop_panel)
        self._splitter.setStretchFactor(0, 1)
        self._splitter.setStretchFactor(1, 1)
        ctrl_card = QFrame()
        ctrl_card.setObjectName("heroCard")
        ctrl_layout = QVBoxLayout(ctrl_card)
        ctrl_layout.setContentsMargins(22, 18, 22, 18)
        ctrl_layout.setSpacing(12)
        sel_row = QHBoxLayout()
        self._android_select_all_btn = QPushButton("Select All")
        self._android_select_all_btn.setObjectName("secondaryButton")
        self._android_select_all_btn.setMaximumWidth(80)
        self._android_select_all_btn.clicked.connect(self._android_tree.select_all)
        sel_row.addWidget(self._android_select_all_btn)
        self._android_select_none_btn = QPushButton("Select None")
        self._android_select_none_btn.setObjectName("secondaryButton")
        self._android_select_none_btn.setMaximumWidth(80)
        self._android_select_none_btn.clicked.connect(self._android_tree.select_none)
        sel_row.addWidget(self._android_select_none_btn)
        sel_row.addStretch(1)
        self._dest_btn = QPushButton("Choose Android Dest…")
        self._dest_btn.setObjectName("secondaryButton")
        self._dest_btn.setMaximumWidth(130)
        self._dest_btn.clicked.connect(self._choose_android_dest)
        sel_row.addWidget(self._dest_btn)
        ctrl_layout.addLayout(sel_row)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self._download_btn = QPushButton("Download Selected")
        self._download_btn.setObjectName("primaryButton")
        self._download_btn.setMinimumWidth(120)
        self._download_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._download_btn.clicked.connect(self._download_selected)
        btn_row.addWidget(self._download_btn)
        self._upload_btn = QPushButton("Upload Selected")
        self._upload_btn.setObjectName("primaryButton")
        self._upload_btn.setMinimumWidth(120)
        self._upload_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._upload_btn.clicked.connect(self._upload_selected)
        btn_row.addWidget(self._upload_btn)
        self._cancel_btn = QPushButton("Cancel Transfer")
        self._cancel_btn.setObjectName("secondaryButton")
        self._cancel_btn.setMinimumWidth(110)
        self._cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cancel_btn.clicked.connect(self._cancel_transfer)
        self._cancel_btn.setEnabled(False)
        btn_row.addWidget(self._cancel_btn)
        btn_row.addStretch(1)
        ctrl_layout.addLayout(btn_row)
        prog_row = QHBoxLayout()
        self._progress_bar = QProgressBar()
        self._progress_bar.setRange(0, 100)
        self._progress_bar.setValue(0)
        self._progress_bar.setTextVisible(True)
        prog_row.addWidget(self._progress_bar, 1)
        self._status_label = QLabel("Idle")
        self._status_label.setObjectName("mutedText")
        prog_row.addWidget(self._status_label)
        ctrl_layout.addLayout(prog_row)
        layout.addWidget(ctrl_card)
        layout.addStretch(1)
    def set_context(
        self,
        *,
        device: DeviceRecord | None,
        adb_status: ToolStatus,
    ) -> None:
        old_serial = self._device.serial if self._device is not None else None
        self._device = device
        self._adb_status = adb_status
        ready = (
            device is not None
            and device.adb_state == "device"
            and adb_status.found
            and adb_status.path is not None
        )
        busy = self._transfer_queue is not None and self._transfer_queue.isRunning()
        if busy and (not ready or device.serial != old_serial):
            self._transfer_queue.cancel()
            self._status_label.setText("Device changed or disconnected; cancelling transfer...")
        self._download_btn.setEnabled(ready and not busy)
        self._upload_btn.setEnabled(ready and not busy)
        self._android_mkdir_btn.setEnabled(ready and not busy)
        self._android_delete_btn.setEnabled(ready and not busy)
        self._android_refresh_btn.setEnabled(ready and not busy)
        self._cancel_btn.setEnabled(busy)
        if not ready:
            self._android_tree.clear_items()
            self._android_path_edit.setText("No device connected")
        elif device.serial != old_serial and self.isVisible():
            self._refresh_android()

    def _refresh_android(self) -> None:
        if self._device is None or self._device.adb_state != "device":
            return
        if not self._adb_status.found or not self._adb_status.path:
            return
        if self._directory_worker is not None and self._directory_worker.isRunning():
            self._pending_android_refresh = True
            return
        self._android_tree.clear_items()
        path = self._current_android_path
        self._android_path_edit.setText(path)
        self._status_label.setText("Loading Android files...")
        self._status_label.setStyleSheet("")
        worker = _AndroidDirectoryWorker(
            self._adb_status.path,
            self._device.serial,
            path,
            parent=self,
        )
        self._directory_worker = worker
        worker.result_ready.connect(self._on_android_directory_ready)
        worker.finished.connect(self._on_android_directory_worker_finished)
        worker.start()

    def refresh_android(self) -> None:
        self._refresh_android()

    def _on_android_directory_ready(
        self,
        serial: str,
        path: str,
        items: object,
        err: object,
    ) -> None:
        if self._device is None or self._device.serial != serial or self._current_android_path != path:
            return
        if err:
            self._status_label.setText(f"Error: {err}")
            self._status_label.setStyleSheet("color: #f27474;")
            return
        self._status_label.setText("")
        self._status_label.setStyleSheet("")
        if path != "/":
            item = QTreeWidgetItem(["\U0001F519  ..", "", "Parent"])
            item.setData(0, Qt.ItemDataRole.UserRole, "__parent__")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEnabled)
            self._android_tree.addTopLevelItem(item)
        for it in items:
            self._android_tree.add_item(it.name, it.size, it.is_dir, it)

    def _on_android_directory_worker_finished(self) -> None:
        worker = self._directory_worker
        self._directory_worker = None
        if worker is not None:
            worker.deleteLater()
        if self._pending_android_refresh:
            self._pending_android_refresh = False
            self._refresh_android()

    def _android_go_up(self) -> None:
        path = self._current_android_path.rstrip("/")
        if "/" in path:
            self._current_android_path = path.rsplit("/", 1)[0] or "/"
        else:
            self._current_android_path = "/"
        self._refresh_android()

    def _android_enter_folder(self, item) -> None:
        if isinstance(item, AndroidFileItem):
            self._current_android_path = item.path
            self._refresh_android()
        elif item == "__parent__":
            self._android_go_up()

    def _android_make_folder(self) -> None:
        from PySide6.QtWidgets import QInputDialog

        name, ok = QInputDialog.getText(
            self, "New Folder", "Folder name:"
        )
        if not ok or not name.strip():
            return
        new_path = f"{self._current_android_path.rstrip('/')}/{name.strip()}"
        success, err = make_android_directory(
            self._adb_status.path,
            self._device.serial,
            new_path,
        )
        if success:
            self._refresh_android()
        else:
            self._status_label.setText(f"Error: {err}")
            self._status_label.setStyleSheet("color: #f27474;")

    def _android_delete_selected(self) -> None:
        checked = self._android_tree.get_checked_items()
        items = [it for it in checked if isinstance(it, AndroidFileItem)]
        if not items:
            QMessageBox.information(self, "Delete", "Select at least one file or folder.")
            return
        names = ", ".join(it.name for it in items[:5])
        if len(items) > 5:
            names += f" (+{len(items) - 5} more)"
        reply = QMessageBox.question(
            self,
            "Delete",
            f"Delete {len(items)} selected item(s): {names}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        for it in items:
            success, err = delete_android_path(
                self._adb_status.path,
                self._device.serial,
                it.path,
            )
            if not success:
                self._status_label.setText(f"Error deleting {it.name}: {err}")
                self._status_label.setStyleSheet("color: #f27474;")
                return
        self._refresh_android()
    def _refresh_local(self) -> None:
        self._laptop_tree.clear_items()
        path = Path(self._current_local_path)
        self._laptop_path_edit.setText(str(path))
        try:
            entries = sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except (PermissionError, OSError) as exc:
            self._status_label.setText(f"Error reading folder: {exc}")
            self._status_label.setStyleSheet("color: #f27474;")
            return
        if path.parent != path:
            item = QTreeWidgetItem(["\U0001F519  ..", "", "Parent"])
            item.setData(0, Qt.ItemDataRole.UserRole, "__parent__")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEnabled)
            self._laptop_tree.addTopLevelItem(item)
        for entry in entries:
            try:
                is_dir = entry.is_dir()
                size = entry.stat().st_size if not is_dir else 0
            except OSError:
                is_dir = False
                size = 0
            self._laptop_tree.add_item(entry.name, size, is_dir, entry)
        self._status_label.setText("")
        self._status_label.setStyleSheet("")

    def _laptop_browse_folder(self) -> None:
        start = self._current_local_path
        chosen = QFileDialog.getExistingDirectory(self, "Choose Laptop Folder", start)
        if chosen:
            self._current_local_path = chosen
            self._refresh_local()

    def _laptop_enter_folder(self, item) -> None:
        if item == "__parent__":
            path = Path(self._current_local_path)
            if path.parent != path:
                self._current_local_path = str(path.parent)
                self._refresh_local()
        elif isinstance(item, Path) and item.is_dir():
            self._current_local_path = str(item)
            self._refresh_local()

    def _choose_android_dest(self) -> None:
        from PySide6.QtWidgets import QInputDialog

        dest, ok = QInputDialog.getText(
            self,
            "Android Destination",
            "Destination folder on Android:",
            text=self._current_android_path,
        )
        if ok and dest.strip():
            self._android_dest = dest.strip()
    def _download_selected(self) -> None:
        if self._device is None or not self._adb_status.path:
            return
        checked = self._android_tree.get_checked_items()
        files = [it for it in checked if isinstance(it, AndroidFileItem) and not it.is_dir]
        if not files:
            QMessageBox.information(self, "Download", "Select at least one file to download.")
            return
        dest_folder = getattr(self, "_android_dest", None) or str(Path.home() / "Downloads")
        Path(dest_folder).mkdir(parents=True, exist_ok=True)
        transfers = []
        for f in files:
            transfers.append({
                "source": f.path,
                "destination": dest_folder,
                "direction": "pull",
            })
        self._start_transfer_queue(transfers, "download")

    def _upload_selected(self) -> None:
        if self._device is None or not self._adb_status.path:
            return
        checked = self._laptop_tree.get_checked_items()
        files = [it for it in checked if isinstance(it, Path) and it.is_file()]
        if not files:
            QMessageBox.information(self, "Upload", "Select at least one file to upload.")
            return
        dest_folder = getattr(self, "_android_dest", None) or self._current_android_path
        transfers = []
        for f in files:
            transfers.append({
                "source": str(f),
                "destination": dest_folder,
                "direction": "push",
            })
        self._start_transfer_queue(transfers, "upload")

    def _start_transfer_queue(self, transfers: list[dict], direction_label: str) -> None:
        if self._transfer_queue is not None and self._transfer_queue.isRunning():
            QMessageBox.warning(self, "Busy", "A transfer is already in progress.")
            return

        self._transfer_queue = FileTransferQueue(
            self._adb_status.path,
            self._device.serial,
            transfers,
            parent=self,
        )
        self._transfer_queue.progress.connect(self._on_transfer_progress)
        self._transfer_queue.file_finished.connect(self._on_transfer_file_finished)
        self._transfer_queue.all_finished.connect(self._on_transfer_all_finished)
        self._transfer_queue.finished.connect(self._transfer_queue.deleteLater)
        self._cancel_btn.setEnabled(True)
        self._download_btn.setEnabled(False)
        self._upload_btn.setEnabled(False)
        self._progress_bar.setValue(0)
        self._status_label.setText(f"Starting {direction_label}...")
        self._status_label.setStyleSheet("")
        self._transfer_queue.start()

    def _cancel_transfer(self) -> None:
        if self._transfer_queue is not None:
            self._transfer_queue.cancel()
            self._status_label.setText("Cancelling...")

    def _on_transfer_progress(self, p: TransferProgress) -> None:
        self._progress_bar.setValue(int(p.percentage))
        self._status_label.setText(
            f"{p.filename}: {p.percentage:.0f}% · {_format_size(int(p.bytes_per_second))}/s"
        )
        self.transfer_rate_changed.emit(p.bytes_per_second)

    def _on_transfer_file_finished(self, ok: bool, msg: str) -> None:
        if ok:
            self._status_label.setText(msg)
            self._status_label.setStyleSheet("color: #4ad295;")
        else:
            self._status_label.setText(msg)
            self._status_label.setStyleSheet("color: #f27474;")

    def _on_transfer_all_finished(self, ok: bool, msg: str) -> None:
        self._cancel_btn.setEnabled(False)
        self._download_btn.setEnabled(True)
        self._upload_btn.setEnabled(True)
        self._transfer_queue = None
        self._status_label.setText(msg)
        self._status_label.setStyleSheet("color: #4ad295;" if ok else "color: #f27474;")
        self.transfer_rate_changed.emit(None)
        self._refresh_android()
        self._refresh_local()

    def wait_for_workers(self) -> None:
        if self._transfer_queue is not None and self._transfer_queue.isRunning():
            self._transfer_queue.cancel()
            self._transfer_queue.wait()
        if self._directory_worker is not None and self._directory_worker.isRunning():
            self._directory_worker.wait()
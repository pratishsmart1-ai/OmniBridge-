"""ADB-based Android <-> Laptop file transfer using QThread workers."""

from __future__ import annotations

import logging
import re
import shlex
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from core.adb import run_adb
from utils.validation import sanitize_message, validate_serial

logger = logging.getLogger(__name__)


@dataclass
class AndroidFileItem:
    """Represents a file or directory on the Android device."""

    name: str
    path: str
    is_dir: bool
    size: int
    modified: str | None = None
    permissions: str | None = None


@dataclass
class TransferProgress:
    """Progress information for an ongoing transfer."""

    total_bytes: int
    transferred_bytes: int
    percentage: float
    filename: str
    status: str  # "transferring", "completed", "error", "cancelled"
    bytes_per_second: float = 0.0


# Regex to parse `ls -la` output on Android (busybox/toybox compatible).
_LS_LA_RE = re.compile(
    r"^(?P<perms>[drwxst-]{10})\s+"
    r"(?P<links>\d+)\s+"
    r"(?P<owner>\S+)\s+"
    r"(?P<group>\S+)\s+"
    r"(?P<size>\d+)\s+"
    r"(?P<date>\S+\s+\S+\s+\S+)\s+"
    r"(?P<name>.+)$"
)


class FileTransferWorker(QThread):
    """Background worker for a single ADB pull/push transfer with real progress."""

    progress = Signal(object)
    transfer_finished = Signal(bool, str)

    def __init__(
        self,
        adb_path: str,
        serial: str,
        source: str,
        destination: str,
        direction: str,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._adb_path = adb_path
        self._serial = serial
        self._source = source
        self._destination = destination
        self._direction = direction
        self._cancel = threading.Event()
        self._total_size = 0
        self._transferred = 0
        self._last_progress_at = time.monotonic()
        self._last_progress_bytes = 0
        self._bytes_per_second = 0.0
        self._remote_progress_path: str | None = None

    def cancel(self) -> None:
        self._cancel.set()

    def _get_remote_size(self, remote_path: str) -> int:
        try:
            quoted = shlex.quote(remote_path)
            proc = run_adb(
                self._adb_path,
                ["-s", self._serial, "shell", "stat", "-c", "%s", quoted],
                timeout=5.0,
            )
            if proc.returncode == 0:
                return int((proc.stdout or "").strip())
        except (ValueError, subprocess.TimeoutExpired, OSError):
            pass
        return 0

    def _get_local_size(self, local_path: str) -> int:
        try:
            p = Path(local_path)
            if p.is_file():
                return p.stat().st_size
        except OSError:
            pass
        return 0

    def run(self) -> None:
        if not validate_serial(self._serial):
            self.transfer_finished.emit(False, "Invalid device serial.")
            return

        if self._direction == "pull":
            self._total_size = self._get_remote_size(self._source)
        else:
            self._total_size = self._get_local_size(self._source)

        filename = Path(self._source).name
        if self._direction != "pull":
            base = self._destination.rstrip("/")
            self._remote_progress_path = f"{base}/{filename}" if base else f"/{filename}"

        try:
            if self._direction == "pull":
                self._pull(filename)
            else:
                self._push(filename)
        except Exception as exc:
            logger.exception("File transfer failed")
            self.transfer_finished.emit(False, sanitize_message(str(exc)))

    def _emit_progress(self, filename: str, status: str) -> None:
        now = time.monotonic()
        elapsed = now - self._last_progress_at
        if elapsed > 0:
            self._bytes_per_second = max(
                0.0,
                (self._transferred - self._last_progress_bytes) / elapsed,
            )
        self._last_progress_at = now
        self._last_progress_bytes = self._transferred
        if self._total_size > 0:
            pct = min(100.0, self._transferred / self._total_size * 100.0)
        else:
            pct = 0.0
        self.progress.emit(
            TransferProgress(
                total_bytes=self._total_size,
                transferred_bytes=self._transferred,
                percentage=pct,
                filename=filename,
                status=status,
                bytes_per_second=self._bytes_per_second,
            )
        )

    def _pull(self, filename: str) -> None:
        dest = Path(self._destination)
        if dest.is_dir():
            dest = dest / filename
        dest.parent.mkdir(parents=True, exist_ok=True)

        self._transferred = 0
        self._emit_progress(filename, "transferring")

        proc = subprocess.Popen(
            [
                self._adb_path,
                "-s",
                self._serial,
                "pull",
                self._source,
                str(dest),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

        while proc.poll() is None:
            if self._cancel.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                try:
                    if dest.is_file():
                        dest.unlink()
                except OSError:
                    pass
                self.transfer_finished.emit(False, "Transfer cancelled.")
                return

            self._transferred = self._get_local_size(str(dest))
            self._emit_progress(filename, "transferring")
            self.msleep(200)

        self._transferred = self._get_local_size(str(dest))
        _, stderr = proc.communicate()

        if proc.returncode != 0:
            err = sanitize_message(
                (stderr or "").strip() or f"adb pull exited with code {proc.returncode}."
            )
            self._emit_progress(filename, "error")
            self.transfer_finished.emit(False, err)
            return

        self._emit_progress(filename, "completed")
        self.transfer_finished.emit(True, f"Downloaded {filename} to {dest}")

    def _push(self, filename: str) -> None:
        self._transferred = 0
        self._emit_progress(filename, "transferring")

        proc = subprocess.Popen(
            [
                self._adb_path,
                "-s",
                self._serial,
                "push",
                self._source,
                self._destination,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

        while proc.poll() is None:
            if self._cancel.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                self.transfer_finished.emit(False, "Transfer cancelled.")
                return

            self._transferred = self._get_remote_size(
                self._remote_progress_path or self._destination
            )
            self._emit_progress(filename, "transferring")
            self.msleep(200)

        self._transferred = self._get_remote_size(
            self._remote_progress_path or self._destination
        )
        _, stderr = proc.communicate()

        if proc.returncode != 0:
            err = sanitize_message(
                (stderr or "").strip() or f"adb push exited with code {proc.returncode}."
            )
            self._emit_progress(filename, "error")
            self.transfer_finished.emit(False, err)
            return

        self._emit_progress(filename, "completed")
        self.transfer_finished.emit(True, f"Uploaded {filename} to {self._destination}")


class FileTransferQueue(QThread):
    """Sequential queue of file transfers. Runs one worker at a time."""

    progress = Signal(object)
    file_finished = Signal(bool, str)
    all_finished = Signal(bool, str)

    def __init__(
        self,
        adb_path: str,
        serial: str,
        transfers: list[dict],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._adb_path = adb_path
        self._serial = serial
        self._transfers = transfers
        self._cancel = threading.Event()
        self._worker: FileTransferWorker | None = None

    def cancel(self) -> None:
        self._cancel.set()
        if self._worker is not None:
            self._worker.cancel()

    def run(self) -> None:
        if not self._transfers:
            self.all_finished.emit(True, "Nothing to transfer.")
            return

        completed = 0
        failed = 0

        for transfer in self._transfers:
            if self._cancel.is_set():
                break

            source = transfer["source"]
            destination = transfer["destination"]
            direction = transfer["direction"]

            worker = FileTransferWorker(
                self._adb_path,
                self._serial,
                source,
                destination,
                direction,
            )
            self._worker = worker

            result = [None]

            def on_progress(p: TransferProgress) -> None:
                self.progress.emit(p)

            def on_finished(ok: bool, msg: str) -> None:
                result[0] = (ok, msg)

            worker.progress.connect(on_progress)
            worker.transfer_finished.connect(on_finished)

            worker.run()

            if result[0] is not None:
                ok, msg = result[0]
                if ok:
                    completed += 1
                else:
                    failed += 1
                self.file_finished.emit(ok, msg)
            self._worker = None

            if self._cancel.is_set():
                break

        if self._cancel.is_set():
            self.all_finished.emit(
                False,
                f"Cancelled. {completed} completed, {failed} failed.",
            )
        else:
            self.all_finished.emit(
                True,
                f"All transfers complete. {completed} succeeded, {failed} failed.",
            )


def list_android_directory(
    adb_path: str,
    serial: str,
    remote_path: str,
) -> tuple[list[AndroidFileItem], str | None]:
    """List files in an Android directory via ``adb shell ls -la``.

    Returns (items, error_message).
    """
    if not validate_serial(serial):
        return [], "Invalid device serial."

    try:
        quoted = shlex.quote(remote_path)
        proc = run_adb(
            adb_path,
            ["-s", serial, "shell", "ls", "-la", quoted],
            timeout=8.0,
        )
    except FileNotFoundError:
        return [], f"ADB executable not found: {adb_path}"
    except subprocess.TimeoutExpired:
        return [], "ADB timed out while listing directory."
    except OSError as exc:
        return [], sanitize_message(str(exc))

    if proc.returncode != 0:
        err = sanitize_message((proc.stderr or proc.stdout or "").strip())
        return [], err or f"ADB exited with code {proc.returncode}."

    items: list[AndroidFileItem] = []
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line or line.startswith("total"):
            continue
        match = _LS_LA_RE.match(line)
        if not match:
            continue

        perms = match.group("perms")
        is_dir = perms.startswith("d")
        try:
            size = int(match.group("size"))
        except ValueError:
            size = 0
        name = match.group("name").strip()
        if name in (".", ".."):
            continue

        base = remote_path.rstrip("/")
        full_path = f"{base}/{name}" if base else f"/{name}" if remote_path.startswith("/") else name
        items.append(
            AndroidFileItem(
                name=name,
                path=full_path,
                is_dir=is_dir,
                size=size,
                modified=match.group("date"),
                permissions=perms,
            )
        )

    items.sort(key=lambda item: (not item.is_dir, item.name.lower()))
    return items, None


def make_android_directory(
    adb_path: str,
    serial: str,
    remote_path: str,
) -> tuple[bool, str | None]:
    """Create a directory on the Android device."""
    if not validate_serial(serial):
        return False, "Invalid device serial."
    try:
        quoted = shlex.quote(remote_path)
        proc = run_adb(
            adb_path,
            ["-s", serial, "shell", "mkdir", "-p", quoted],
            timeout=5.0,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return False, sanitize_message(str(exc))
    if proc.returncode != 0:
        err = sanitize_message((proc.stderr or proc.stdout or "").strip())
        return False, err or f"mkdir failed with code {proc.returncode}."
    return True, None


def delete_android_path(
    adb_path: str,
    serial: str,
    remote_path: str,
) -> tuple[bool, str | None]:
    """Delete a file or directory on the Android device."""
    if not validate_serial(serial):
        return False, "Invalid device serial."
    try:
        quoted = shlex.quote(remote_path)
        proc = run_adb(
            adb_path,
            ["-s", serial, "shell", "rm", "-rf", quoted],
            timeout=5.0,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return False, sanitize_message(str(exc))
    if proc.returncode != 0:
        err = sanitize_message((proc.stderr or proc.stdout or "").strip())
        return False, err or f"rm failed with code {proc.returncode}."
    return True, None
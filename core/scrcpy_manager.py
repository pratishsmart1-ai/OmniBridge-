"""Non-blocking scrcpy process manager using QProcess."""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal

from core.profiles import EffectiveStreamParams, build_scrcpy_args
from utils.validation import sanitize_message, validate_serial

logger = logging.getLogger(__name__)

# scrcpy exit codes verified from `scrcpy --help`:
#   0 = normal termination
#   1 = start failure
#   2 = device disconnected while running
SCRCPY_EXIT_NORMAL = 0
SCRCPY_EXIT_START_FAILURE = 1
SCRCPY_EXIT_DISCONNECTED = 2


class ScrcpyManager(QObject):
    """Starts, monitors, and stops scrcpy in its own window without blocking the UI."""

    started = Signal(str)  # device serial
    stopped = Signal(str, int, str)  # serial, exit_code, reason_message
    error_occurred = Signal(str)
    output_received = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._process: QProcess | None = None
        self._active_serial: str | None = None
        self._user_stopped = False
        self._stderr_tail: list[str] = []

    @property
    def is_running(self) -> bool:
        return (
            self._process is not None
            and self._process.state() != QProcess.ProcessState.NotRunning
        )

    @property
    def active_serial(self) -> str | None:
        return self._active_serial if self.is_running else None

    def start(
        self,
        *,
        scrcpy_path: str,
        adb_path: str,
        serial: str,
        effective: EffectiveStreamParams,
        window_title: str | None = None,
    ) -> bool:
        """Launch scrcpy for the given device serial. Returns True if launch began."""
        if not scrcpy_path:
            self.error_occurred.emit("scrcpy is not installed or configured.")
            return False
        if not adb_path:
            self.error_occurred.emit("ADB is not installed or configured.")
            return False
        if not validate_serial(serial):
            self.error_occurred.emit("Invalid device serial number.")
            return False

        if self.is_running:
            self.stop()

        args = build_scrcpy_args(
            scrcpy_path=scrcpy_path,
            serial=serial,
            effective=effective,
            window_title=window_title,
        )
        program, cli_args = args[0], args[1:]

        proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("ADB", adb_path)
        proc.setProcessEnvironment(env)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)

        proc.readyReadStandardOutput.connect(self._on_stdout)
        proc.readyReadStandardError.connect(self._on_stderr)
        proc.started.connect(self._on_started)
        proc.finished.connect(self._on_finished)
        proc.errorOccurred.connect(self._on_process_error)

        self._process = proc
        self._active_serial = serial
        self._user_stopped = False
        self._stderr_tail = []

        logger.info("Launching scrcpy (ADB=%s): %s %s", adb_path, program, " ".join(cli_args))
        proc.start(program, cli_args)
        return True

    def stop(self, timeout_ms: int = 2500) -> None:
        """Gracefully terminate scrcpy, killing it if it does not exit in time."""
        proc = self._process
        if proc is None:
            return
        self._user_stopped = True
        if proc.state() == QProcess.ProcessState.NotRunning:
            self._cleanup()
            return
        logger.info("Stopping scrcpy for serial=%s", self._active_serial)
        proc.terminate()
        if not proc.waitForFinished(timeout_ms):
            logger.warning("scrcpy did not exit after terminate(); killing process.")
            proc.kill()
            proc.waitForFinished(1000)

    def _on_started(self) -> None:
        serial = self._active_serial or ""
        logger.info("scrcpy started for %s", serial)
        self.started.emit(serial)

    def _on_stdout(self) -> None:
        if self._process is None:
            return
        text = bytes(self._process.readAllStandardOutput()).decode("utf-8", errors="replace").strip()
        if text:
            for line in text.splitlines():
                line = line.strip()
                if line:
                    self.output_received.emit(sanitize_message(line))

    def _on_stderr(self) -> None:
        if self._process is None:
            return
        text = bytes(self._process.readAllStandardError()).decode("utf-8", errors="replace").strip()
        if text:
            for line in text.splitlines():
                cleaned = sanitize_message(line)
                if cleaned:
                    self._stderr_tail.append(cleaned)
                    self._stderr_tail = self._stderr_tail[-6:]
                    self.output_received.emit(cleaned)

    def _on_process_error(self, error: QProcess.ProcessError) -> None:
        if self._user_stopped:
            return
        if error == QProcess.ProcessError.FailedToStart:
            msg = "Failed to start scrcpy executable. Check its path in Settings."
            logger.error(msg)
            self.error_occurred.emit(msg)
            serial = self._active_serial or ""
            self._cleanup()
            self.stopped.emit(serial, SCRCPY_EXIT_START_FAILURE, msg)

    def _on_finished(self, exit_code: int, _exit_status: QProcess.ExitStatus) -> None:
        serial = self._active_serial or ""
        tail = " | ".join(self._stderr_tail[-2:]) if self._stderr_tail else ""
        if self._user_stopped:
            reason = "Mirroring stopped."
        elif exit_code == SCRCPY_EXIT_NORMAL:
            reason = "scrcpy window closed."
        elif exit_code == SCRCPY_EXIT_DISCONNECTED:
            reason = "Phone disconnected while mirroring."
        else:
            reason = f"scrcpy exited with code {exit_code}." + (f" {tail}" if tail else "")
        logger.info("scrcpy finished (serial=%s, code=%d): %s", serial, exit_code, reason)
        self._cleanup()
        self.stopped.emit(serial, exit_code, reason)

    def _cleanup(self) -> None:
        proc = self._process
        self._process = None
        self._active_serial = None
        if proc is not None:
            proc.deleteLater()

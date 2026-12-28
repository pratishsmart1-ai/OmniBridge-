"""Tests for ADB file browsing and transfer progress."""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

from core.file_transfer import FileTransferWorker, list_android_directory


def test_list_android_directory_parses_and_sorts_entries() -> None:
    output = (
        "total 8\n"
        "drwxr-xr-x 2 shell shell 4096 Dec 28 12:00 Pictures\n"
        "-rw-r--r-- 1 shell shell 123 Dec 28 12:01 photo one.jpg\n"
    )
    with patch(
        "core.file_transfer.run_adb",
        return_value=MagicMock(returncode=0, stdout=output, stderr=""),
    ):
        items, error = list_android_directory("adb.exe", "192.168.1.8:45678", "/sdcard")

    assert error is None
    assert [(item.name, item.path, item.is_dir, item.size) for item in items] == [
        ("Pictures", "/sdcard/Pictures", True, 4096),
        ("photo one.jpg", "/sdcard/photo one.jpg", False, 123),
    ]


def test_list_android_directory_rejects_invalid_serial_without_adb() -> None:
    with patch("core.file_transfer.run_adb") as run:
        items, error = list_android_directory("adb.exe", "unsafe;serial", "/sdcard")
    assert items == []
    assert error == "Invalid device serial."
    run.assert_not_called()


def test_transfer_progress_reports_measured_rate() -> None:
    worker = FileTransferWorker("adb.exe", "SER1", "source", "destination", "push")
    progress = []
    worker.progress.connect(progress.append)
    worker._last_progress_at = time.monotonic() - 1.0
    worker._last_progress_bytes = 0
    worker._transferred = 4096

    worker._emit_progress("file.bin", "transferring")

    assert progress[0].transferred_bytes == 4096
    assert progress[0].bytes_per_second >= 4096


def test_push_worker_reports_completion_for_adb_transfer(tmp_path) -> None:
    source = tmp_path / "payload.bin"
    source.write_bytes(b"data")
    process = MagicMock(returncode=0)
    process.poll.return_value = 0
    process.communicate.return_value = ("", "")
    adb_result = MagicMock(returncode=0, stdout="4", stderr="")
    finished = []

    with (
        patch("core.file_transfer.subprocess.Popen", return_value=process) as popen,
        patch("core.file_transfer.run_adb", return_value=adb_result) as run_adb,
    ):
        worker = FileTransferWorker(
            "adb.exe",
            "192.168.1.8:45678",
            str(source),
            "/sdcard",
            "push",
        )
        worker.transfer_finished.connect(lambda *values: finished.append(values))
        worker.run()

    assert finished == [(True, "Uploaded payload.bin to /sdcard")]
    assert popen.call_args.args[0] == [
        "adb.exe",
        "-s",
        "192.168.1.8:45678",
        "push",
        str(source),
        "/sdcard",
    ]
    assert run_adb.call_args.args[1][-1] == "/sdcard/payload.bin"

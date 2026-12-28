"""Tests for the native-app TLS companion protocol."""

from __future__ import annotations

import hashlib
import json
import base64
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from PySide6.QtWidgets import QApplication

from core.wifi_companion import (
    PAIRING_ATTEMPT_LIMIT,
    WifiCompanionServer,
    _certificate_material,
)


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def test_tls_certificate_is_persisted_and_fingerprint_is_der_sha256(
    tmp_path: Path,
) -> None:
    cert_pem, key_pem, fingerprint = _certificate_material("192.168.1.8", tmp_path)
    cert_again, key_again, fingerprint_again = _certificate_material(
        "192.168.1.8", tmp_path
    )
    certificate = x509.load_pem_x509_certificate(cert_pem)

    assert fingerprint == hashlib.sha256(
        certificate.public_bytes(serialization.Encoding.DER)
    ).hexdigest()
    assert cert_again == cert_pem
    assert key_again == key_pem
    assert fingerprint_again == fingerprint


def test_pairing_authenticates_only_with_current_code_and_persists_token(
    tmp_path: Path,
    qapp,
) -> None:
    server = WifiCompanionServer()
    server._pairings_path = tmp_path / "paired_devices.json"
    server._pairing_code = "123456"
    server._pairing_deadline = 10**12
    server._pairing_attempts_remaining = PAIRING_ATTEMPT_LIMIT
    socket = MagicMock()
    session = MagicMock(authenticated=False, failed_pair_attempts=0)
    server._sessions[socket] = session

    server._handle_message(
        socket,
        json.dumps({"type": "pair", "code": "000000", "device_name": "Phone"}),
    )
    assert not session.authenticated
    assert server._pairing_attempts_remaining == PAIRING_ATTEMPT_LIMIT - 1

    server._handle_message(
        socket,
        json.dumps({"type": "pair", "code": "123456", "device_name": "Phone"}),
    )
    response = json.loads(socket.sendTextMessage.call_args.args[0])
    assert response["type"] == "paired"
    assert session.authenticated

    stored = json.loads(server._pairings_path.read_text(encoding="utf-8"))
    assert response["device_id"] in stored
    assert stored[response["device_id"]]["token_hash"] == hashlib.sha256(
        response["token"].encode("utf-8")
    ).hexdigest()
    assert response["token"] not in stored[response["device_id"]]["token_hash"]


def test_transfer_filename_and_size_are_validated(qapp, tmp_path: Path) -> None:
    server = WifiCompanionServer()
    server._received_dir = tmp_path
    socket = MagicMock()
    session = MagicMock(authenticated=True, incoming_file=None)
    server._sessions[socket] = session

    for name in ("../secret.txt", "x" * 256):
        server._handle_message(
            socket,
            json.dumps(
                {"type": "file_start", "id": "t1", "name": name, "size": 1}
            ),
        )
    assert session.incoming_file is None
    assert not list(tmp_path.iterdir())


def test_authenticated_phone_file_transfer_is_written_without_path_traversal(
    qapp,
    tmp_path: Path,
) -> None:
    server = WifiCompanionServer()
    server._received_dir = tmp_path
    socket = MagicMock()
    session = MagicMock(authenticated=True, incoming_file=None)
    server._sessions[socket] = session
    received = []
    server.file_received.connect(lambda path, size: received.append((path, size)))

    server._handle_message(
        socket,
        json.dumps({"type": "file_start", "id": "transfer-1", "name": "note.txt", "size": 3}),
    )
    server._handle_message(
        socket,
        json.dumps(
            {
                "type": "file_chunk",
                "id": "transfer-1",
                "data": base64.b64encode(b"hi!").decode("ascii"),
            }
        ),
    )
    server._handle_message(
        socket,
        json.dumps({"type": "file_end", "id": "transfer-1"}),
    )

    assert len(received) == 1
    path = Path(received[0][0])
    assert path.parent == tmp_path
    assert path.read_bytes() == b"hi!"
    assert received[0][1] == 3

"""TLS WebSocket host for the native DroidDesk Android companion."""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from PySide6.QtCore import QByteArray, QObject, QTimer, Signal
from PySide6.QtNetwork import (
    QAbstractSocket,
    QHostAddress,
    QNetworkInterface,
    QSsl,
    QSslCertificate,
    QSslConfiguration,
    QSslKey,
    QSslSocket,
    QUdpSocket,
)
from PySide6.QtWebSockets import QWebSocket, QWebSocketServer

from config import get_app_data_dir
from core.wifi_adb import validate_private_address

logger = logging.getLogger(__name__)

COMPANION_PORT = 38973
DISCOVERY_PORT = 38974
DISCOVERY_REQUEST = b"DROIDDESK_DISCOVER_V1"
MAX_TEXT_MESSAGE_CHARS = 128 * 1024
MAX_FILE_SIZE = 2 * 1024 * 1024 * 1024
MAX_FILENAME_BYTES = 200
FILE_CHUNK_BYTES = 24 * 1024
PAIRING_WINDOW_SECONDS = 300
PAIRING_ATTEMPT_LIMIT = 5


@dataclass
class _IncomingFile:
    transfer_id: str
    filename: str
    expected_size: int
    path: Path
    handle: Any
    received_size: int = 0
    started_at: float = 0.0


@dataclass
class _ClientSession:
    authenticated: bool = False
    failed_pair_attempts: int = 0
    incoming_file: _IncomingFile | None = None
    name: str = "Android companion"
    ping_sent_at: float | None = None
    last_screen_frame_at: float = 0.0
    auth_timer: QTimer | None = None


@dataclass
class _OutgoingFile:
    transfer_id: str
    filename: str
    expected_size: int
    handle: Any
    started_at: float
    sent_size: int = 0


def _certificate_material(host: str, directory: Path) -> tuple[bytes, bytes, str]:
    """Load or create a persistent self-signed certificate for certificate pinning."""
    directory.mkdir(parents=True, exist_ok=True)
    cert_path = directory / "companion-cert.pem"
    key_path = directory / "companion-key.pem"
    if cert_path.is_file() and key_path.is_file():
        try:
            cert_pem = cert_path.read_bytes()
            key_pem = key_path.read_bytes()
            certificate = x509.load_pem_x509_certificate(cert_pem)
            private_key = serialization.load_pem_private_key(key_pem, password=None)
            subject_alternative_names = certificate.extensions.get_extension_for_class(
                x509.SubjectAlternativeName
            ).value
            if (
                ipaddress.ip_address(host)
                in subject_alternative_names.get_values_for_type(x509.IPAddress)
                and certificate.public_key().public_numbers()
                == private_key.public_key().public_numbers()
                and certificate.not_valid_after_utc > datetime.now(timezone.utc)
            ):
                fingerprint = hashlib.sha256(
                    certificate.public_bytes(serialization.Encoding.DER)
                ).hexdigest()
                return cert_pem, key_pem, fingerprint
        except (OSError, TypeError, ValueError, x509.ExtensionNotFound):
            logger.warning("Regenerating the invalid DroidDesk TLS certificate.")

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(timezone.utc)
    subject = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, "DroidDesk Companion")]
    )
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=730))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address(host)), x509.DNSName("localhost")]
            ),
            critical=False,
        )
        .sign(private_key, hashes.SHA256())
    )
    cert_pem = certificate.public_bytes(serialization.Encoding.PEM)
    key_pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    cert_temp = cert_path.with_suffix(".pem.tmp")
    key_temp = key_path.with_suffix(".pem.tmp")
    cert_temp.write_bytes(cert_pem)
    key_temp.write_bytes(key_pem)
    key_temp.replace(key_path)
    cert_temp.replace(cert_path)
    fingerprint = hashlib.sha256(
        certificate.public_bytes(serialization.Encoding.DER)
    ).hexdigest()
    return cert_pem, key_pem, fingerprint


def _private_network_interfaces() -> list[tuple[str, int]]:
    interfaces: list[tuple[str, int]] = []
    for network_interface in QNetworkInterface.allInterfaces():
        flags = network_interface.flags()
        if not flags & QNetworkInterface.InterfaceFlag.IsUp:
            continue
        if not flags & QNetworkInterface.InterfaceFlag.IsRunning:
            continue
        if flags & QNetworkInterface.InterfaceFlag.IsLoopBack:
            continue
        for entry in network_interface.addressEntries():
            if entry.ip().protocol() != QAbstractSocket.NetworkLayerProtocol.IPv4Protocol:
                continue
            address = entry.ip().toString()
            try:
                validate_private_address(address)
            except ValueError:
                continue
            prefix = entry.prefixLength()
            if 1 <= prefix <= 32:
                interfaces.append((address, prefix))
    return interfaces


def _utf8_size(value: str) -> int | None:
    try:
        return len(value.encode("utf-8"))
    except UnicodeEncodeError:
        return None


class WifiCompanionServer(QObject):
    """Private-interface TLS server with one-time pairing and authenticated messages."""

    status_changed = Signal(str, bool)
    server_started = Signal(str, int, str, str)
    server_stopped = Signal()
    peer_changed = Signal(str, bool)
    clipboard_received = Signal(str)
    file_received = Signal(str, int)
    remote_input_received = Signal(dict)
    screen_frame_received = Signal(bytes)
    latency_updated = Signal(float)
    transfer_rate_updated = Signal(float)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._server: QWebSocketServer | None = None
        self._discovery_socket: QUdpSocket | None = None
        self._host = ""
        self._network: ipaddress.IPv4Network | None = None
        self._fingerprint = ""
        self._pairing_code = ""
        self._pairing_deadline = 0.0
        self._pairing_attempts_remaining = PAIRING_ATTEMPT_LIMIT
        self._sessions: dict[QWebSocket, _ClientSession] = {}
        self._pairings_path = get_app_data_dir() / "paired_devices.json"
        self._pairings = self._load_pairings()
        self._received_dir = get_app_data_dir() / "Received"
        self._control_enabled = False
        self._android_control_enabled = False
        self._clipboard_enabled = False
        self._latency_timer = QTimer(self)
        self._latency_timer.setInterval(5000)
        self._latency_timer.timeout.connect(self._ping_clients)
        self._outgoing_timer = QTimer(self)
        self._outgoing_timer.setInterval(1)
        self._outgoing_timer.timeout.connect(self._send_next_file_chunk)
        self._outgoing_file: _OutgoingFile | None = None

    @property
    def is_running(self) -> bool:
        return self._server is not None and self._server.isListening()

    @property
    def host(self) -> str:
        return self._host

    @property
    def port(self) -> int:
        return COMPANION_PORT

    @property
    def fingerprint(self) -> str:
        return self._fingerprint

    @property
    def pairing_code(self) -> str:
        return self._pairing_code

    @property
    def peer_count(self) -> int:
        return sum(session.authenticated for session in self._sessions.values())

    def set_permissions(
        self,
        *,
        clipboard: bool,
        remote_control: bool,
        android_control: bool = False,
    ) -> None:
        self._clipboard_enabled = clipboard
        self._control_enabled = remote_control
        self._android_control_enabled = android_control

    def forget_paired_devices(self) -> tuple[bool, str]:
        previous = self._pairings
        self._pairings = {}
        try:
            self._save_pairings()
        except OSError as exc:
            self._pairings = previous
            logger.exception("Could not revoke companion pairings")
            return False, f"Could not revoke saved pairings: {exc}"
        for socket in list(self._sessions):
            self._discard_socket(socket)
        return True, "All saved Android companion pairings have been revoked."

    def start(self) -> tuple[bool, str]:
        if self.is_running:
            return True, "DroidDesk companion server is already running."

        interfaces = _private_network_interfaces()
        if not interfaces:
            return False, "No active private IPv4 network interface was found."
        self._host, prefix = interfaces[0]
        self._network = ipaddress.ip_network(f"{self._host}/{prefix}", strict=False)

        if not QSslSocket.supportsSsl():
            return False, "Qt TLS support is unavailable; secure companion mode cannot start."

        try:
            cert_pem, key_pem, self._fingerprint = _certificate_material(
                self._host, get_app_data_dir() / "companion-tls"
            )
            certificate = QSslCertificate(QByteArray(cert_pem), QSsl.EncodingFormat.Pem)
            private_key = QSslKey(
                QByteArray(key_pem),
                QSsl.KeyAlgorithm.Rsa,
                QSsl.EncodingFormat.Pem,
                QSsl.KeyType.PrivateKey,
            )
            if certificate.isNull() or private_key.isNull():
                return False, "The local TLS certificate or private key could not be loaded."

            configuration = QSslConfiguration.defaultConfiguration()
            configuration.setProtocol(QSsl.SslProtocol.TlsV1_2OrLater)
            configuration.setPeerVerifyMode(QSslSocket.PeerVerifyMode.VerifyNone)
            configuration.setLocalCertificate(certificate)
            configuration.setPrivateKey(private_key)

            server = QWebSocketServer(
                "DroidDesk Companion",
                QWebSocketServer.SslMode.SecureMode,
                self,
            )
            server.setSslConfiguration(configuration)
            server.setMaxPendingConnections(4)
            server.setHandshakeTimeout(10000)
            server.newConnection.connect(self._accept_connections)
            server.sslErrors.connect(self._on_ssl_errors)
            if not server.listen(QHostAddress(self._host), COMPANION_PORT):
                return False, f"Could not listen on {self._host}:{COMPANION_PORT}: {server.errorString()}"
            self._server = server

            discovery = QUdpSocket(self)
            if not discovery.bind(QHostAddress(self._host), DISCOVERY_PORT):
                server.close()
                self._server = None
                return False, (
                    f"Could not start local discovery on {self._host}:{DISCOVERY_PORT}: "
                    f"{discovery.errorString()}"
                )
            discovery.readyRead.connect(self._handle_discovery)
            self._discovery_socket = discovery
            self._latency_timer.start()

            self._pairing_code = f"{secrets.randbelow(900000) + 100000}"
            self._pairing_deadline = time.monotonic() + PAIRING_WINDOW_SECONDS
            self._pairing_attempts_remaining = PAIRING_ATTEMPT_LIMIT
        except (OSError, ValueError) as exc:
            return False, f"Could not initialize secure companion mode: {exc}"

        self.server_started.emit(
            self._host,
            COMPANION_PORT,
            self._pairing_code,
            self._fingerprint,
        )
        self.status_changed.emit("Secure companion server is listening on this private network.", False)
        return True, "Secure companion server started."

    def stop(self) -> None:
        self._latency_timer.stop()
        self._outgoing_timer.stop()
        self._close_outgoing_file()
        if self._discovery_socket is not None:
            self._discovery_socket.close()
            self._discovery_socket.deleteLater()
            self._discovery_socket = None
        for socket in list(self._sessions):
            self._discard_socket(socket)
        if self._server is not None:
            self._server.close()
            self._server.deleteLater()
            self._server = None
        self._pairing_code = ""
        self._host = ""
        self._network = None
        self.server_stopped.emit()

    def send_clipboard(self, text: str) -> None:
        if not self._clipboard_enabled:
            return
        encoded_size = _utf8_size(text)
        if encoded_size is None or encoded_size > 65536:
            self.status_changed.emit(
                "Clipboard text exceeds the 64 KiB companion limit and was not synchronized.",
                True,
            )
            return
        self._broadcast({"type": "clipboard", "text": text})

    def send_android_control(self, event: dict[str, Any]) -> tuple[bool, str | None]:
        if not self._android_control_enabled:
            return False, "Enable Windows-to-Android control on the Windows app first."
        if self.peer_count == 0:
            return False, "Connect an authenticated Android companion first."
        self._broadcast({"type": "android_input", "event": event})
        return True, None

    def send_file(self, path: Path) -> tuple[bool, str]:
        if not self.is_running or self.peer_count == 0:
            return False, "Connect an authenticated Android companion first."
        if self._outgoing_file is not None:
            return False, "A companion file transfer is already running."
        try:
            size = path.stat().st_size
            if not path.is_file() or size > MAX_FILE_SIZE:
                return False, "Choose a file smaller than 2 GiB."
            if len(path.name.encode("utf-8")) > MAX_FILENAME_BYTES:
                return False, "The selected filename exceeds the 200-byte limit."
            stream = path.open("rb")
        except OSError as exc:
            return False, f"Could not open the selected file: {exc}"

        transfer_id = uuid.uuid4().hex
        self._broadcast(
            {
                "type": "file_start",
                "id": transfer_id,
                "name": path.name,
                "size": size,
            }
        )
        self._outgoing_file = _OutgoingFile(
            transfer_id,
            path.name,
            size,
            stream,
            time.monotonic(),
        )
        self._outgoing_timer.start()
        return True, f"Sending {path.name} to the connected Android companion."

    def _load_pairings(self) -> dict[str, dict[str, str]]:
        try:
            raw = json.loads(self._pairings_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Could not read companion pairings: %s", exc)
            return {}
        if not isinstance(raw, dict):
            return {}
        clean: dict[str, dict[str, str]] = {}
        for device_id, record in raw.items():
            if (
                isinstance(device_id, str)
                and isinstance(record, dict)
                and isinstance(record.get("token_hash"), str)
                and isinstance(record.get("name"), str)
            ):
                clean[device_id] = {
                    "token_hash": record["token_hash"],
                    "name": record["name"][:80],
                }
        return clean

    def _save_pairings(self) -> None:
        self._pairings_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self._pairings_path.with_suffix(".json.tmp")
        temp_path.write_text(json.dumps(self._pairings, indent=2), encoding="utf-8")
        temp_path.replace(self._pairings_path)

    def _handle_discovery(self) -> None:
        discovery = self._discovery_socket
        if discovery is None:
            return
        while discovery.hasPendingDatagrams():
            datagram = discovery.receiveDatagram()
            peer_ip = datagram.senderAddress().toString()
            if peer_ip.startswith("::ffff:"):
                peer_ip = peer_ip[7:]
            try:
                peer_address = ipaddress.ip_address(peer_ip)
                if (
                    datagram.data().data() != DISCOVERY_REQUEST
                    or self._network is None
                    or peer_address not in self._network
                ):
                    continue
            except ValueError:
                continue
            response = json.dumps(
                {
                    "name": "DroidDesk",
                    "host": self._host,
                    "port": COMPANION_PORT,
                    "fingerprint": self._fingerprint,
                }
            ).encode("utf-8")
            discovery.writeDatagram(
                QByteArray(response),
                datagram.senderAddress(),
                datagram.senderPort(),
            )

    def _accept_connections(self) -> None:
        server = self._server
        if server is None:
            return
        while server.hasPendingConnections():
            socket = server.nextPendingConnection()
            if self._sessions:
                socket.close()
                socket.deleteLater()
                continue
            peer_ip = socket.peerAddress().toString()
            if peer_ip.startswith("::ffff:"):
                peer_ip = peer_ip[7:]
            try:
                peer_address = ipaddress.ip_address(peer_ip)
            except ValueError:
                socket.close()
                socket.deleteLater()
                continue
            if (
                self._network is None
                or not isinstance(peer_address, ipaddress.IPv4Address)
                or peer_address not in self._network
            ):
                socket.close()
                socket.deleteLater()
                continue

            session = _ClientSession()
            auth_timer = QTimer(self)
            auth_timer.setSingleShot(True)
            auth_timer.timeout.connect(
                lambda client=socket: self._expire_unauthenticated_client(client)
            )
            auth_timer.start(10000)
            session.auth_timer = auth_timer
            self._sessions[socket] = session
            socket.textMessageReceived.connect(
                lambda message, client=socket: self._handle_message(client, message)
            )
            socket.binaryMessageReceived.connect(
                lambda frame, client=socket: self._handle_binary_message(client, frame)
            )
            socket.disconnected.connect(
                lambda client=socket: self._on_disconnected(client)
            )

    def _handle_message(self, socket: QWebSocket, raw_message: str) -> None:
        session = self._sessions.get(socket)
        if session is None:
            return
        if len(raw_message) > MAX_TEXT_MESSAGE_CHARS:
            self._reject(socket, "Message exceeds the protocol limit.")
            return
        try:
            message = json.loads(raw_message)
        except json.JSONDecodeError:
            self._reject(socket, "Malformed protocol message.")
            return
        if not isinstance(message, dict) or not isinstance(message.get("type"), str):
            self._reject(socket, "Malformed protocol message.")
            return

        message_type = message["type"]
        if not session.authenticated:
            if message_type == "pair":
                self._pair_client(socket, session, message)
            elif message_type == "auth":
                self._authenticate_client(socket, session, message)
            else:
                self._reject(socket, "Pair or authenticate before sending data.")
            return

        if message_type == "ping":
            self._send(socket, {"type": "pong", "sent_at": message.get("sent_at")})
        elif message_type == "pong":
            if session.ping_sent_at is not None:
                latency = max(0.0, (time.monotonic() - session.ping_sent_at) * 1000)
                session.ping_sent_at = None
                self.latency_updated.emit(round(latency, 1))
        elif message_type == "clipboard":
            text = message.get("text")
            if not self._clipboard_enabled:
                self._send(socket, {"type": "error", "message": "Clipboard sync is disabled on Windows."})
            elif not isinstance(text, str):
                self._reject(socket, "Invalid clipboard payload.")
            else:
                text_size = _utf8_size(text)
                if text_size is None:
                    self._reject(socket, "Invalid clipboard payload.")
                elif text_size > 65536:
                    self._send(socket, {"type": "error", "message": "Clipboard text exceeds 64 KiB."})
                else:
                    self.clipboard_received.emit(text)
                    self._send(socket, {"type": "clipboard_received"})
        elif message_type == "file_start":
            self._start_incoming_file(socket, session, message)
        elif message_type == "file_chunk":
            self._write_incoming_chunk(socket, session, message)
        elif message_type == "file_end":
            self._finish_incoming_file(socket, session, message)
        elif message_type == "remote_input":
            if not self._control_enabled:
                self._send(socket, {"type": "error", "message": "Remote control is disabled on Windows."})
            elif isinstance(message.get("event"), dict):
                self.remote_input_received.emit(message["event"])
            else:
                self._reject(socket, "Invalid remote-input payload.")
        else:
            self._reject(socket, "Unsupported protocol message.")

    def _handle_binary_message(self, socket: QWebSocket, frame: bytes) -> None:
        session = self._sessions.get(socket)
        if session is None or not session.authenticated:
            self._reject(socket, "Authenticate before sharing screen frames.")
            return
        if len(frame) > 2 * 1024 * 1024:
            self._reject(socket, "Screen frame exceeds the protocol limit.")
            return
        now = time.monotonic()
        if now - session.last_screen_frame_at < 0.2:
            return
        session.last_screen_frame_at = now
        self.screen_frame_received.emit(bytes(frame))

    def _pair_client(
        self,
        socket: QWebSocket,
        session: _ClientSession,
        message: dict[str, Any],
    ) -> None:
        code = message.get("code")
        if (
            time.monotonic() >= self._pairing_deadline
            or self._pairing_attempts_remaining <= 0
            or not isinstance(code, str)
            or not code.isascii()
            or not code.isdigit()
            or not hmac.compare_digest(code, self._pairing_code)
        ):
            self._pairing_attempts_remaining = max(0, self._pairing_attempts_remaining - 1)
            session.failed_pair_attempts += 1
            self._send(socket, {"type": "error", "message": "Pairing code is invalid or expired."})
            if session.failed_pair_attempts >= 3:
                socket.close()
            return

        token = secrets.token_urlsafe(32)
        device_id = uuid.uuid4().hex
        self._pairings[device_id] = {
            "token_hash": hashlib.sha256(token.encode("utf-8")).hexdigest(),
            "name": str(message.get("device_name", "Android device"))[:80],
        }
        try:
            self._save_pairings()
        except OSError as exc:
            self._pairings.pop(device_id, None)
            logger.exception("Could not save companion pairing")
            self._send(socket, {"type": "error", "message": f"Could not save pairing: {exc}"})
            return

        session.authenticated = True
        session.name = self._pairings[device_id]["name"]
        self._stop_auth_timer(session)
        self._send(
            socket,
            {"type": "paired", "token": token, "device_id": device_id},
        )
        self.peer_changed.emit(self._pairings[device_id]["name"], True)

    def _authenticate_client(
        self,
        socket: QWebSocket,
        session: _ClientSession,
        message: dict[str, Any],
    ) -> None:
        token = message.get("token")
        if not isinstance(token, str) or len(token) > 256 or not token.isascii():
            self._reject(socket, "Invalid authentication token.")
            return
        supplied_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        for record in self._pairings.values():
            if hmac.compare_digest(supplied_hash, record["token_hash"]):
                session.authenticated = True
                session.name = record["name"]
                self._stop_auth_timer(session)
                self._send(socket, {"type": "authenticated"})
                self.peer_changed.emit(record["name"], True)
                return
        self._reject(socket, "Authentication failed. Pair this device again.")

    def _start_incoming_file(
        self,
        socket: QWebSocket,
        session: _ClientSession,
        message: dict[str, Any],
    ) -> None:
        transfer_id = message.get("id")
        name = message.get("name")
        size = message.get("size")
        if not isinstance(name, str):
            self._reject(socket, "Invalid file-transfer filename.")
            return
        name_size = _utf8_size(name)
        if (
            session.incoming_file is not None
            or not isinstance(transfer_id, str)
            or len(transfer_id) > 64
            or not isinstance(name, str)
            or not name.strip()
            or Path(name).name != name
            or name in {".", ".."}
            or "\x00" in name
            or name_size is None
            or name_size > MAX_FILENAME_BYTES
            or isinstance(size, bool)
            or not isinstance(size, int)
            or not 0 <= size <= MAX_FILE_SIZE
        ):
            self._reject(socket, "Invalid file-transfer request.")
            return

        try:
            self._received_dir.mkdir(parents=True, exist_ok=True)
            path = self._received_dir / f"{uuid.uuid4().hex}_{name}"
            handle = path.open("xb")
        except OSError as exc:
            self._send(socket, {"type": "error", "message": f"Could not create received file: {exc}"})
            return
        session.incoming_file = _IncomingFile(
            transfer_id,
            name,
            size,
            path,
            handle,
            started_at=time.monotonic(),
        )
        self._send(socket, {"type": "file_ready", "id": transfer_id})

    def _write_incoming_chunk(
        self,
        socket: QWebSocket,
        session: _ClientSession,
        message: dict[str, Any],
    ) -> None:
        incoming = session.incoming_file
        encoded = message.get("data")
        if (
            incoming is None
            or message.get("id") != incoming.transfer_id
            or not isinstance(encoded, str)
            or len(encoded) > FILE_CHUNK_BYTES * 2
        ):
            self._reject(socket, "Unexpected file-transfer chunk.")
            return
        try:
            chunk = base64.b64decode(encoded, validate=True)
        except (ValueError, base64.binascii.Error):
            self._reject(socket, "Invalid file-transfer chunk encoding.")
            return
        if incoming.received_size + len(chunk) > incoming.expected_size:
            self._reject(socket, "File-transfer data exceeds the declared file size.")
            return
        try:
            incoming.handle.write(chunk)
        except OSError as exc:
            self._abort_incoming_file(session)
            self._send(socket, {"type": "error", "message": f"Could not write received file: {exc}"})
            return
        incoming.received_size += len(chunk)

    def _finish_incoming_file(
        self,
        socket: QWebSocket,
        session: _ClientSession,
        message: dict[str, Any],
    ) -> None:
        incoming = session.incoming_file
        if incoming is None or message.get("id") != incoming.transfer_id:
            self._reject(socket, "Unexpected file-transfer completion.")
            return
        if incoming.received_size != incoming.expected_size:
            self._abort_incoming_file(session)
            self._send(socket, {"type": "error", "message": "File transfer ended before all bytes arrived."})
            return
        incoming.handle.close()
        session.incoming_file = None
        self.file_received.emit(str(incoming.path), incoming.received_size)
        elapsed = time.monotonic() - incoming.started_at
        if elapsed > 0:
            self.transfer_rate_updated.emit(incoming.received_size / elapsed)
        self._send(
            socket,
            {"type": "transfer_complete", "id": incoming.transfer_id, "path": str(incoming.path)},
        )

    def _abort_incoming_file(self, session: _ClientSession) -> None:
        incoming = session.incoming_file
        session.incoming_file = None
        if incoming is None:
            return
        try:
            incoming.handle.close()
        finally:
            try:
                incoming.path.unlink(missing_ok=True)
            except OSError:
                logger.exception("Could not remove an incomplete companion transfer")

    def _discard_socket(self, socket: QWebSocket) -> None:
        session = self._sessions.pop(socket, None)
        if session is not None:
            self._stop_auth_timer(session)
            self._abort_incoming_file(session)
            if session.authenticated:
                self.peer_changed.emit(session.name, False)
        try:
            socket.disconnected.disconnect()
        except RuntimeError:
            pass
        socket.close()
        socket.deleteLater()

    def _on_disconnected(self, socket: QWebSocket) -> None:
        session = self._sessions.pop(socket, None)
        if session is None:
            return
        self._stop_auth_timer(session)
        self._abort_incoming_file(session)
        if session.authenticated:
            self.peer_changed.emit(session.name, False)
        socket.deleteLater()

    def _reject(self, socket: QWebSocket, message: str) -> None:
        self._send(socket, {"type": "error", "message": message})
        socket.close()

    def _expire_unauthenticated_client(self, socket: QWebSocket) -> None:
        session = self._sessions.get(socket)
        if session is not None and not session.authenticated:
            self._reject(socket, "Pair or authenticate within 10 seconds.")

    @staticmethod
    def _stop_auth_timer(session: _ClientSession) -> None:
        if session.auth_timer is not None:
            session.auth_timer.stop()
            session.auth_timer.deleteLater()
            session.auth_timer = None

    @staticmethod
    def _send(socket: QWebSocket, message: dict[str, Any]) -> None:
        socket.sendTextMessage(json.dumps(message, separators=(",", ":")))

    def _broadcast(self, message: dict[str, Any]) -> None:
        text = json.dumps(message, separators=(",", ":"))
        for socket, session in list(self._sessions.items()):
            if session.authenticated:
                socket.sendTextMessage(text)

    def _ping_clients(self) -> None:
        sent_at = time.monotonic()
        for socket, session in list(self._sessions.items()):
            if session.authenticated:
                session.ping_sent_at = sent_at
                self._send(socket, {"type": "ping"})

    def _send_next_file_chunk(self) -> None:
        outgoing = self._outgoing_file
        if outgoing is None:
            self._outgoing_timer.stop()
            return
        socket = next(
            (
                candidate
                for candidate, session in self._sessions.items()
                if session.authenticated
            ),
            None,
        )
        if socket is None:
            self._close_outgoing_file()
            self.status_changed.emit("File transfer stopped because Android disconnected.", True)
            return
        if socket.bytesToWrite() > 1024 * 1024:
            return
        try:
            chunk = outgoing.handle.read(FILE_CHUNK_BYTES)
        except OSError as exc:
            self._close_outgoing_file()
            self.status_changed.emit(f"File transfer failed: {exc}", True)
            return
        if chunk:
            encoded = base64.b64encode(chunk).decode("ascii")
            self._send(
                socket,
                {
                    "type": "file_chunk",
                    "id": outgoing.transfer_id,
                    "data": encoded,
                },
            )
            outgoing.sent_size += len(chunk)
            return
        self._send(
            socket,
            {"type": "file_end", "id": outgoing.transfer_id},
        )
        elapsed = time.monotonic() - outgoing.started_at
        if elapsed > 0:
            self.transfer_rate_updated.emit(outgoing.sent_size / elapsed)
        filename = outgoing.filename
        self._close_outgoing_file()
        self.status_changed.emit(f"Sent {filename} to the Android companion.", False)

    def _close_outgoing_file(self) -> None:
        self._outgoing_timer.stop()
        outgoing = self._outgoing_file
        self._outgoing_file = None
        if outgoing is not None:
            try:
                outgoing.handle.close()
            except OSError:
                logger.exception("Could not close companion file-transfer source")

    def broadcast_screen_frame(self, frame: bytes) -> None:
        if len(frame) > 2 * 1024 * 1024:
            return
        for socket, session in list(self._sessions.items()):
            if session.authenticated:
                socket.sendBinaryMessage(QByteArray(frame))

    def _on_ssl_errors(self, errors: list[object]) -> None:
        logger.warning(
            "TLS error on DroidDesk companion listener: %s",
            "; ".join(str(error) for error in errors),
        )

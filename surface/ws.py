"""A minimal WebSocket (RFC 6455) client and server, standard library only.

Enough for Eclectic's event feed (ws://127.0.0.1:17525/events) and for the stand-in Eclectic in
mock_eclectic.py: text frames, ping/pong, close. No extensions, no compression.
"""

import base64
import hashlib
import json
import os
import socket
import struct
import threading

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

TEXT, CLOSE, PING, PONG, CONT = 0x1, 0x8, 0x9, 0xA, 0x0


class Closed(Exception):
    pass


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()


def encode(payload: bytes, opcode: int = TEXT, mask: bool = False) -> bytes:
    head = bytes([0x80 | opcode])
    n = len(payload)
    mbit = 0x80 if mask else 0
    if n < 126:
        head += bytes([mbit | n])
    elif n < 65536:
        head += bytes([mbit | 126]) + struct.pack(">H", n)
    else:
        head += bytes([mbit | 127]) + struct.pack(">Q", n)
    if not mask:
        return head + payload
    key = os.urandom(4)
    return head + key + bytes(b ^ key[i % 4] for i, b in enumerate(payload))


def _read_exact(sock, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise Closed("connection closed")
        buf += chunk
    return buf


def read_frame(sock) -> tuple[int, bool, bytes]:
    """One frame: (opcode, fin, payload), unmasked."""
    b0, b1 = _read_exact(sock, 2)
    fin, opcode = bool(b0 & 0x80), b0 & 0x0F
    masked, n = bool(b1 & 0x80), b1 & 0x7F
    if n == 126:
        n = struct.unpack(">H", _read_exact(sock, 2))[0]
    elif n == 127:
        n = struct.unpack(">Q", _read_exact(sock, 8))[0]
    key = _read_exact(sock, 4) if masked else None
    data = _read_exact(sock, n) if n else b""
    if key:
        data = bytes(b ^ key[i % 4] for i, b in enumerate(data))
    return opcode, fin, data


class _Buffered:
    """recv() that first hands out bytes already read past the handshake."""

    def __init__(self, sock, leftover: bytes = b""):
        self.sock = sock
        self.left = leftover

    def recv(self, n: int) -> bytes:
        if self.left:
            out, self.left = self.left[:n], self.left[n:]
            return out
        return self.sock.recv(n)


class Connection:
    """One open WebSocket. client=True masks what it sends, as the protocol requires."""

    def __init__(self, sock, client: bool, leftover: bytes = b""):
        self.sock = sock
        self.client = client
        self._reader = _Buffered(sock, leftover)
        self._send_lock = threading.Lock()

    def send_text(self, text: str):
        self._send(encode(text.encode(), TEXT, self.client))

    def send_json(self, obj):
        self.send_text(json.dumps(obj))

    def _send(self, frame: bytes):
        with self._send_lock:
            self.sock.sendall(frame)

    def recv_text(self) -> str:
        """The next text message; answers pings, raises Closed on close or a dead socket."""
        parts = []
        while True:
            opcode, fin, data = read_frame(self._reader)
            if opcode == PING:
                self._send(encode(data, PONG, self.client))
            elif opcode == PONG:
                continue
            elif opcode == CLOSE:
                try:
                    self._send(encode(data[:2], CLOSE, self.client))
                except OSError:
                    pass
                raise Closed("closed by peer")
            elif opcode in (TEXT, CONT):
                parts.append(data)
                if fin:
                    return b"".join(parts).decode("utf-8", "replace")
            # binary frames are ignored

    def close(self):
        try:
            self._send(encode(b"\x03\xe8", CLOSE, self.client))
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def connect(host: str, port: int, path: str = "/", timeout: float = 5.0) -> Connection:
    """Open a client connection (plain ws://)."""
    sock = socket.create_connection((host, port), timeout=timeout)
    key = base64.b64encode(os.urandom(16)).decode()
    sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
                  f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                  f"Sec-WebSocket-Version: 13\r\n\r\n").encode())
    head = b""
    while b"\r\n\r\n" not in head:
        chunk = sock.recv(1024)
        if not chunk:
            sock.close()
            raise Closed("no handshake answer")
        head += chunk
        if len(head) > 16384:
            sock.close()
            raise Closed("handshake answer too long")
    head, _, leftover = head.partition(b"\r\n\r\n")
    status, _, rest = head.partition(b"\r\n")
    if b" 101 " not in status + b" ":
        sock.close()
        raise Closed(f"handshake refused: {status.decode(errors='replace')}")
    headers = {k.strip().lower(): v.strip() for k, _, v in
               (line.partition(":") for line in rest.decode(errors="replace").split("\r\n") if ":" in line)}
    if headers.get("sec-websocket-accept") != accept_key(key):
        sock.close()
        raise Closed("bad handshake answer")
    sock.settimeout(None)
    return Connection(sock, client=True, leftover=leftover)


def server_handshake(handler) -> Connection | None:
    """Turn an http.server request handler's connection into a server-side WebSocket."""
    key = handler.headers.get("Sec-WebSocket-Key")
    if not key or "websocket" not in (handler.headers.get("Upgrade") or "").lower():
        return None
    handler.send_response(101, "Switching Protocols")
    handler.send_header("Upgrade", "websocket")
    handler.send_header("Connection", "Upgrade")
    handler.send_header("Sec-WebSocket-Accept", accept_key(key))
    handler.end_headers()
    handler.wfile.flush()
    handler.close_connection = True
    return Connection(handler.connection, client=False)

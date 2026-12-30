"""Minimalny klient WebSocket Home Assistant (biblioteka standardowa, bez dodatkowych pakietów).

Służy WYŁĄCZNIE do odczytu rejestru encji i urządzeń (config/entity_registry/list, config/device_registry/list):
z niego eManager wie, z jakiej integracji jest encja i jaki ma stały klucz – niezależnie od języka HA i nazw.
Nic tu nie steruje urządzeniami.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import ssl
import struct
import urllib.parse


class WSError(RuntimeError):
    pass


def _send(sock, text: str) -> None:
    data = text.encode()
    head = bytearray([0x81])                       # FIN + ramka tekstowa
    n = len(data)
    if n < 126:
        head.append(0x80 | n)
    elif n < 65536:
        head += bytes([0x80 | 126]) + struct.pack(">H", n)
    else:
        head += bytes([0x80 | 127]) + struct.pack(">Q", n)
    mask = os.urandom(4)                           # klient zawsze maskuje (RFC 6455)
    sock.sendall(bytes(head) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))


class _Conn:
    """Gniazdo z buforem: bajty, które przyszły razem z nagłówkami HTTP (np. od razu „auth_required”), nie giną."""

    def __init__(self, sock, extra: bytes = b""):
        self.sock, self.buf = sock, extra

    def recv(self, n: int) -> bytes:
        if self.buf:
            out, self.buf = self.buf[:n], self.buf[n:]
            return out
        return self.sock.recv(n)

    def sendall(self, data: bytes) -> None:
        self.sock.sendall(data)


def _read(sock, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(min(65536, n - len(buf)))
        if not chunk:
            raise WSError("połączenie zamknięte")
        buf += chunk
    return buf


def _recv(sock) -> str:
    """Jedna wiadomość tekstowa (z obsługą ramek kontynuacji, ping/pong i zamknięcia)."""
    parts = []
    while True:
        b0, b1 = _read(sock, 2)
        op, n = b0 & 0x0F, b1 & 0x7F
        if n == 126:
            n = struct.unpack(">H", _read(sock, 2))[0]
        elif n == 127:
            n = struct.unpack(">Q", _read(sock, 8))[0]
        mask = _read(sock, 4) if b1 & 0x80 else None
        data = _read(sock, n)
        if mask:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        if op == 0x8:
            raise WSError("serwer zamknął połączenie")
        if op == 0x9:                              # ping → pong
            sock.sendall(bytes([0x8A, 0x80 | len(data)]) + b"\0\0\0\0" + data)
            continue
        if op in (0x1, 0x0, 0x2):
            parts.append(data)
            if b0 & 0x80:
                return b"".join(parts).decode("utf-8", "replace")


def ws_calls(url: str, token: str, commands: list[str | dict], timeout: float = 20.0) -> list:
    """Łączy się, uwierzytelnia i wykonuje kolejno polecenia (nazwa albo {"type": …, parametry}); zwraca listę wyników."""
    u = urllib.parse.urlparse(url)
    port = u.port or (443 if u.scheme == "wss" else 80)
    raw = socket.create_connection((u.hostname, port), timeout=timeout)
    sock = ssl.create_default_context().wrap_socket(raw, server_hostname=u.hostname) if u.scheme == "wss" else raw
    try:
        key = base64.b64encode(os.urandom(16)).decode()
        path = u.path or "/"
        sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {u.hostname}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            c = sock.recv(1024)
            if not c:
                raise WSError("brak odpowiedzi na połączenie WebSocket")
            head += c
        head, extra = head.split(b"\r\n\r\n", 1)
        status = head.split(b"\r\n", 1)[0]
        if b" 101 " not in status + b" ":
            raise WSError(f"WebSocket odrzucony: {status[:80]!r}")
        conn = _Conn(sock, extra)
        if json.loads(_recv(conn)).get("type") != "auth_required":
            raise WSError("nieoczekiwane powitanie WebSocket")
        _send(conn, json.dumps({"type": "auth", "access_token": token}))
        if json.loads(_recv(conn)).get("type") != "auth_ok":
            raise WSError("WebSocket: uwierzytelnienie nieudane")
        out = []
        for i, cmd in enumerate(commands, start=1):
            _send(conn, json.dumps({**(cmd if isinstance(cmd, dict) else {"type": cmd}), "id": i}))
            while True:
                msg = json.loads(_recv(conn))
                if msg.get("id") == i and msg.get("type") == "result":
                    if not msg.get("success"):
                        raise WSError(f"WebSocket {cmd['type'] if isinstance(cmd, dict) else cmd}: {msg.get('error')}")
                    out.append(msg.get("result"))
                    break
        return out
    finally:
        try:
            sock.close()
        except OSError:
            pass

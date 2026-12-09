"""Cliente WebSocket mínimo (RFC 6455), só o que o feed público precisa."""

from __future__ import annotations

import base64
import os
import socket
import ssl


def encode_client_text(text: str, mask: bytes | None = None) -> bytes:
    payload = text.encode("utf-8")
    key = mask or os.urandom(4)
    if len(key) != 4:
        raise ValueError("máscara de 4 bytes")
    n = len(payload)
    header = bytearray([0x81])
    if n < 126:
        header.append(0x80 | n)
    elif n < 65536:
        header.append(0x80 | 126)
        header.extend(n.to_bytes(2, "big"))
    else:
        header.append(0x80 | 127)
        header.extend(n.to_bytes(8, "big"))
    header.extend(key)
    masked = bytes(byte ^ key[i % 4] for i, byte in enumerate(payload))
    return bytes(header) + masked


def decode_server_frames(buffer: bytes) -> tuple[list[tuple[int, bytes]], bytes]:
    """Devolve frames completos (opcode, payload) e o resto incompleto."""
    frames = []
    data = buffer
    while len(data) >= 2:
        opcode = data[0] & 0x0F
        masked = bool(data[1] & 0x80)
        length = data[1] & 0x7F
        offset = 2
        if length == 126:
            if len(data) < 4:
                break
            length = int.from_bytes(data[2:4], "big")
            offset = 4
        elif length == 127:
            if len(data) < 10:
                break
            length = int.from_bytes(data[2:10], "big")
            offset = 10
        if length > 65536:
            raise ValueError("frame grande demais")
        extra = 4 if masked else 0
        if len(data) < offset + extra + length:
            break
        if masked:
            key = data[offset:offset + 4]
            raw = data[offset + 4:offset + 4 + length]
            payload = bytes(byte ^ key[i % 4] for i, byte in enumerate(raw))
            offset += 4 + length
        else:
            payload = data[offset:offset + length]
            offset += length
        frames.append((opcode, payload))
        data = data[offset:]
    return frames, data


def open_websocket(url: str, timeout: float = 8.0):
    if not url.startswith("wss://"):
        raise ValueError("só wss")
    rest = url[len("wss://"):]
    hostport, _, path = rest.partition("/")
    path = "/" + path
    host, _, port_s = hostport.partition(":")
    port = int(port_s or 443)
    raw = socket.create_connection((host, port), timeout=timeout)
    context = ssl.create_default_context()
    sock = context.wrap_socket(raw, server_hostname=host)
    sock.settimeout(timeout)
    key = base64.b64encode(os.urandom(16)).decode()
    request = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {host}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        "\r\n"
    )
    sock.sendall(request.encode("ascii"))
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            sock.close()
            raise ConnectionError("handshake vazio")
        data += chunk
        if len(data) > 16384:
            sock.close()
            raise ConnectionError("handshake grande")
    head = data.split(b"\r\n", 1)[0].decode("ascii", "replace")
    if " 101 " not in head:
        sock.close()
        raise ConnectionError("websocket recusado")
    leftover = data.split(b"\r\n\r\n", 1)[1]
    return sock, leftover

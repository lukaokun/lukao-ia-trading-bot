"""Feed público da pump.fun: um websocket, ou polling se a ligação cair."""

from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict

PUMP_WS = "wss://pumpportal.fun/api/data"
PUMP_POLL = "https://frontend-api-v3.pump.fun/coins/latest?offset=0&limit=20"


class PumpFeed:
    def __init__(self, client=None, log=None, enabled=True):
        self.client = client
        self.log = log
        self.enabled = enabled
        self.status = "off"
        self.new = OrderedDict()
        self.migrations = OrderedDict()
        self._stop = False
        self._thread = None
        self._lock = threading.Lock()

    def start(self) -> None:
        if not self.enabled or self._thread:
            return
        self._thread = threading.Thread(target=self._run, name="pump-feed", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop = True

    def has_new(self, mint: str, now: float, window: float = 900.0) -> bool:
        return self._fresh(self.new, mint, now, window)

    def has_migration(self, mint: str, now: float, window: float = 6 * 3600.0) -> bool:
        return self._fresh(self.migrations, mint, now, window)

    def _fresh(self, box, mint, now, window) -> bool:
        with self._lock:
            ts = box.get(mint)
        return ts is not None and now - ts <= window

    def note(self, kind: str, mint: str, now: float | None = None) -> None:
        if not mint or len(mint) < 32:
            return
        box = self.migrations if kind == "migration" else self.new
        with self._lock:
            box[mint] = now if now is not None else time.time()
            box.move_to_end(mint)
            while len(box) > 40:
                box.popitem(last=False)

    def _run(self) -> None:
        from .ws import decode_server_frames, encode_client_text, open_websocket
        fails = 0
        while not self._stop:
            try:
                sock, leftover = open_websocket(PUMP_WS, timeout=8)
                self.status = "ws"
                fails = 0
                sock.sendall(encode_client_text('{"method":"subscribeNewToken"}'))
                sock.sendall(encode_client_text('{"method":"subscribeMigration"}'))
                buf = leftover
                sock.settimeout(25)
                while not self._stop:
                    try:
                        chunk = sock.recv(8192)
                    except TimeoutError:
                        sock.sendall(_ping())
                        continue
                    except OSError:
                        break
                    if not chunk:
                        break
                    buf += chunk
                    if len(buf) > 200_000:
                        buf = buf[-100_000:]
                    frames, buf = decode_server_frames(buf)
                    for opcode, payload in frames:
                        if opcode == 0x9:
                            sock.sendall(_pong(payload))
                        elif opcode == 0x8:
                            raise ConnectionError("fechado")
                        elif opcode == 0x1:
                            self._on_text(payload)
                sock.close()
            except Exception as exc:
                fails += 1
                self.status = "poll" if fails >= 2 else "ws"
                if self.log:
                    self.log.warning("pump feed: %s", type(exc).__name__)
                if fails >= 2:
                    self._poll()
                time.sleep(min(30, 2 * fails))

    def _on_text(self, payload: bytes) -> None:
        try:
            data = json.loads(payload.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            return
        if not isinstance(data, dict):
            return
        mint = str(data.get("mint") or data.get("tokenAddress") or "")
        text = json.dumps({k: data.get(k) for k in ("txType", "pool", "message") if k in data}).lower()
        kind = "migration" if "migrat" in text or data.get("txType") == "migrate" else "new"
        self.note(kind, mint)

    def _poll(self) -> None:
        if self.client is None:
            return
        try:
            data = self.client.get_json(PUMP_POLL, max_bytes=80_000, fail_fast=True, timeout=4)
        except Exception:
            return
        rows = data if isinstance(data, list) else (data.get("coins") or data.get("data") or []) if isinstance(data, dict) else []
        if not isinstance(rows, list):
            return
        now = time.time()
        for row in rows[:20]:
            if isinstance(row, dict):
                self.note("new", str(row.get("mint") or ""), now)


def _ping() -> bytes:
    from .ws import encode_client_text
    # opcode ping, não texto. Frame pequeno mascarado.
    mask = b"\x11\x22\x33\x44"
    return bytes([0x89, 0x80]) + mask


def _pong(payload: bytes) -> bytes:
    mask = b"\x11\x22\x33\x44"
    n = min(len(payload), 125)
    body = payload[:n]
    masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(body))
    return bytes([0x8A, 0x80 | n]) + mask + masked

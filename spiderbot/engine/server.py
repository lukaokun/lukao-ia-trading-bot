"""Painel HTTP + WebSocket no mesmo processo. A senha vem só do ambiente."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from urllib.parse import unquote

from .backtest import run_backtest
from .sample import build_sample_bars

HTML_PATH = os.path.join(os.path.dirname(__file__), "dashboard.html")
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
COOKIE = "spider_session"
MAX_WS = 4


class App:
    def __init__(self, settings, runner, ring, log):
        self.settings = settings
        self.runner = runner
        self.ring = ring
        self.log = log
        self.secret = _session_secret(settings.data_dir)
        self.html = _load_html()
        self.backtest = {"running": False, "error": "", "result": None}
        self.backtest_lock = threading.Lock()
        self.failures: dict[str, list] = {}
        self.sockets = set()

    def estado(self) -> dict:
        data = self.runner.estado()
        data["demo"] = False
        return data

    def public(self) -> dict:
        data = self.runner.snapshot()
        data["logs"] = self.ring.snapshot()[-40:]
        with self.backtest_lock:
            result = self.backtest["result"]
            data["backtest"] = {
                "running": self.backtest["running"],
                "error": self.backtest["error"],
                "summary": None if not result else result.get("summary"),
                "trades": None if not result else result.get("trades", [])[-20:],
                "equity": None if not result else result.get("equity", [])[-200:],
            }
        return data

    def note_socket(self, conn, present: bool) -> None:
        if present:
            if len(self.sockets) >= MAX_WS:
                raise RuntimeError("muitos painéis")
            self.sockets.add(conn)
        else:
            self.sockets.discard(conn)
        self.runner.ws_clients = len(self.sockets)

    def control(self, op: str) -> tuple[bool, str]:
        if op == "pause":
            self.runner.request_pause(True)
            return True, "pausado"
        if op == "resume":
            self.runner.request_pause(False)
            return True, "em execução"
        if op == "kill":
            self.runner.request_kill()
            return True, "trava ligada"
        if op == "rearmar":
            self.runner.request_rearm()
            return True, "trava desligada"
        if op == "backtest":
            return self.start_backtest()
        return False, "ação desconhecida"

    def start_backtest(self) -> tuple[bool, str]:
        with self.backtest_lock:
            if self.backtest["running"]:
                return False, "backtest já está rodando"
            self.backtest["running"] = True
            self.backtest["error"] = ""
        thread = threading.Thread(target=self._run_backtest, name="backtest", daemon=True)
        thread.start()
        return True, "backtest iniciado"

    def _run_backtest(self) -> None:
        try:
            result = run_backtest(build_sample_bars(), self.settings)
            with self.backtest_lock:
                self.backtest["result"] = result
                self.backtest["error"] = ""
            result["summary"]["warning"] = (
                "Amostra sintética de dois tokens, sem rede e sem dinheiro real. "
                "O Sharpe anualizado desta série curta não estima o mercado."
            )
            self.log.info(
                "backtest amostra: pnl %.4f US$, trades %s",
                result["summary"].get("net_pnl_usd") or 0,
                result["summary"].get("trades"),
            )
        except Exception as exc:
            with self.backtest_lock:
                self.backtest["error"] = type(exc).__name__
            self.log.warning("backtest falhou: %s", type(exc).__name__)
        finally:
            with self.backtest_lock:
                self.backtest["running"] = False

    def login(self, password: str, ip: str) -> str | None:
        if not self.settings.dashboard_password:
            return None
        if self._locked(ip):
            return None
        if not _password_ok(self.settings.dashboard_password, password):
            self._fail(ip)
            return None
        self.failures.pop(ip, None)
        return _token(self.secret)

    def authorized(self, headers: dict) -> bool:
        if not self.settings.dashboard_password:
            return False
        token = _cookies(headers.get("cookie", "")).get(COOKIE, "")
        return _token_ok(self.secret, token)

    def _locked(self, ip: str) -> bool:
        now = time.time()
        recent = [stamp for stamp in self.failures.get(ip, []) if now - stamp < 300]
        self.failures[ip] = recent
        return len(recent) >= 8

    def _fail(self, ip: str) -> None:
        self.failures.setdefault(ip, []).append(time.time())
        if len(self.failures) > 200:
            for key in list(self.failures)[:50]:
                self.failures.pop(key, None)


def _load_html() -> bytes:
    with open(HTML_PATH, "rb") as handle:
        return handle.read()


def _session_secret(data_dir: str) -> bytes:
    os.makedirs(data_dir, exist_ok=True)
    path = os.path.join(data_dir, "session.key")
    if os.path.exists(path):
        with open(path, "rb") as handle:
            raw = handle.read()
        if len(raw) >= 32:
            return raw
    raw = secrets.token_bytes(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(raw)
    return raw


def _password_ok(expected: str, given: str) -> bool:
    if not expected or not isinstance(given, str):
        return False
    left = hashlib.sha256(expected.encode("utf-8")).digest()
    right = hashlib.sha256(given.encode("utf-8")).digest()
    return hmac.compare_digest(left, right)


def _token(secret: bytes, ttl: int = 7 * 24 * 3600) -> str:
    exp = int(time.time()) + ttl
    nonce = secrets.token_hex(8)
    mac = hmac.new(secret, f"{exp}.{nonce}".encode(), hashlib.sha256).hexdigest()
    return f"{exp}.{nonce}.{mac}"


def _token_ok(secret: bytes, token: str) -> bool:
    try:
        exp, nonce, mac = token.split(".")
        good = hmac.new(secret, f"{exp}.{nonce}".encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(good, mac):
            return False
        return int(exp) > time.time()
    except (ValueError, TypeError):
        return False


def _cookies(header: str) -> dict:
    found = {}
    for part in header.split(";"):
        if "=" in part:
            key, value = part.split("=", 1)
            found[key.strip()] = unquote(value.strip())
    return found


def _client_ip(writer, headers, trust_proxy: bool) -> str:
    if trust_proxy:
        forwarded = headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()[:64] or "proxy"
    peer = writer.get_extra_info("peername")
    if isinstance(peer, tuple) and peer:
        return str(peer[0])
    return "local"


async def serve(app: App, host: str, port: int, start_loop: bool = True):
    if start_loop:
        app.runner_task = asyncio.create_task(asyncio.to_thread(app.runner.loop_blocking))
        app.push_task = asyncio.create_task(_push(app))
    server = await asyncio.start_server(lambda r, w: handle(r, w, app), host, port)
    return server


async def _push(app: App):
    while not app.runner.stop:
        await asyncio.sleep(2.0)
        if not app.sockets:
            continue
        try:
            payload = json.dumps({"type": "state", "data": app.public()}, ensure_ascii=False, separators=(",", ":")).encode()
        except Exception:
            continue
        for conn in list(app.sockets):
            try:
                await conn.send(payload)
            except Exception:
                app.note_socket(conn, False)


async def handle(reader, writer, app: App):
    try:
        request = await _read_request(reader)
        if request is None:
            return
        method, path, headers, body = request
        if path.startswith("/ws"):
            await _websocket(reader, writer, app, headers)
            return
        await _http(writer, app, method, path.split("?", 1)[0], headers, body)
    except (asyncio.TimeoutError, ConnectionError, asyncio.IncompleteReadError):
        pass
    except Exception as exc:
        app.log.warning("pedido falhou: %s", type(exc).__name__)
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass


async def _read_request(reader):
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = await asyncio.wait_for(reader.read(1024), timeout=15)
        if not chunk:
            return None
        data += chunk
        if len(data) > 16_384:
            return None
    head, rest = data.split(b"\r\n\r\n", 1)
    lines = head.decode("iso-8859-1", "replace").split("\r\n")
    if not lines or " " not in lines[0]:
        return None
    method, path, _proto = lines[0].split(" ", 2)
    headers = {}
    for line in lines[1:]:
        if ":" in line:
            key, value = line.split(":", 1)
            headers[key.strip().lower()] = value.strip()
    length = int(headers.get("content-length") or 0)
    if length < 0 or length > 32_768:
        return None
    while len(rest) < length:
        chunk = await asyncio.wait_for(reader.read(length - len(rest)), timeout=10)
        if not chunk:
            break
        rest += chunk
    return method.upper(), path, headers, rest[:length]


async def _http(writer, app: App, method, path, headers, body):
    if path == "/health" and method == "GET":
        await _send(writer, 200, {"status": "ok", "mode": "paper", "paused": app.runner.state.paused})
        return
    if path == "/" and method == "GET":
        await _send(writer, 200, app.html, "text/html; charset=utf-8")
        return
    if path == "/api/login" and method == "POST":
        await _login(writer, app, headers, body)
        return
    if path == "/api/logout" and method == "POST":
        await _send(writer, 200, {"ok": True}, extra=[_clear_cookie(app)])
        return
    if not app.authorized(headers):
        code = 503 if not app.settings.dashboard_password else 401
        msg = "defina SPIDERBOT_DASHBOARD_PASSWORD" if code == 503 else "não autorizado"
        await _send(writer, code, {"erro": msg})
        return
    if path == "/api/state" and method == "GET":
        await _send(writer, 200, _with_csrf(app, headers, app.public()))
        return
    if path == "/api/estado" and method == "GET":
        await _send(writer, 200, _with_csrf(app, headers, app.estado()))
        return
    if path == "/api/paper" and method == "POST":
        await _paper(writer, app, headers, body)
        return
    if path == "/api/control" and method == "POST":
        if not _same_origin(headers):
            await _send(writer, 403, {"erro": "origem recusada"})
            return
        try:
            payload = json.loads(body.decode("utf-8") or "{}")
        except (UnicodeError, json.JSONDecodeError):
            await _send(writer, 400, {"erro": "json inválido"})
            return
        ok, message = app.control(str(payload.get("op") or ""))
        await _send(writer, 200 if ok else 409, {"ok": ok, "mensagem": message})
        return
    await _send(writer, 404, {"erro": "não encontrado"})


async def _login(writer, app, headers, body):
    ip = _client_ip(writer, headers, app.settings.trust_proxy)
    if app._locked(ip):
        await _send(writer, 429, {"erro": "muitas tentativas, espere um pouco"})
        return
    try:
        payload = json.loads(body.decode("utf-8") or "{}")
        password = payload.get("password")
    except (UnicodeError, json.JSONDecodeError):
        await _send(writer, 400, {"erro": "json inválido"})
        return
    if not isinstance(password, str):
        password = ""
    token = app.login(password, ip)
    if not token:
        app.log.info("login recusado")
        code = 503 if not app.settings.dashboard_password else 401
        msg = "defina SPIDERBOT_DASHBOARD_PASSWORD" if code == 503 else "senha incorreta"
        await _send(writer, code, {"erro": msg})
        return
    secure = "; Secure" if app.settings.cookie_secure else ""
    cookie = f"{COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=604800{secure}"
    await _send(writer, 200, {"ok": True}, extra=[f"Set-Cookie: {cookie}"])


def _csrf_token(secret: bytes, session: str) -> str:
    return hmac.new(secret, b"csrf1." + session.encode(), hashlib.sha256).hexdigest()[:32]


def _session_token(headers) -> str:
    return _cookies(headers.get("cookie", "")).get(COOKIE, "")


def _with_csrf(app, headers, data: dict) -> dict:
    out = dict(data)
    out["csrf"] = _csrf_token(app.secret, _session_token(headers))
    return out


def _csrf_ok(app, headers) -> bool:
    given = headers.get("x-csrf") or ""
    expect = _csrf_token(app.secret, _session_token(headers))
    if len(given) != len(expect):
        return False
    return hmac.compare_digest(expect, given)


async def _paper(writer, app, headers, body):
    if not _same_origin(headers):
        await _send(writer, 403, {"erro": "origem recusada"})
        return
    if not _csrf_ok(app, headers):
        await _send(writer, 403, {"erro": "csrf"})
        return
    try:
        payload = json.loads(body.decode("utf-8") or "{}")
    except (UnicodeError, json.JSONDecodeError):
        await _send(writer, 400, {"erro": "json inválido"})
        return
    if payload.get("confirm") is not True:
        await _send(writer, 400, {"erro": "confirme a ação de paper"})
        return
    mint = str(payload.get("mint") or "")
    ok, message = app.runner.request_paper(str(payload.get("op") or ""), mint)
    await _send(writer, 200 if ok else 409, {"ok": ok, "mensagem": message})


def _same_origin(headers) -> bool:
    origin = headers.get("origin")
    host = headers.get("host")
    if not origin:
        return True
    if not host:
        return False
    return origin.endswith("://" + host)


def _clear_cookie(app) -> str:
    secure = "; Secure" if app.settings.cookie_secure else ""
    return f"Set-Cookie: {COOKIE}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0{secure}"


async def _send(writer, status, body, content_type="application/json; charset=utf-8", extra=None):
    if isinstance(body, (dict, list)):
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    elif isinstance(body, str):
        raw = body.encode()
    else:
        raw = body
    reason = {
        200: "OK", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden",
        404: "Not Found", 409: "Conflict", 429: "Too Many Requests", 503: "Unavailable",
    }.get(status, "OK")
    lines = [
        f"HTTP/1.1 {status} {reason}",
        f"Content-Type: {content_type}",
        f"Content-Length: {len(raw)}",
        "Connection: close",
        "X-Content-Type-Options: nosniff",
        "X-Frame-Options: DENY",
        "Referrer-Policy: no-referrer",
        "Cache-Control: no-store",
        "Content-Security-Policy: default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'",
    ]
    for item in extra or []:
        lines.append(item)
    writer.write("\r\n".join(lines).encode("ascii", "replace") + b"\r\n\r\n" + raw)
    await writer.drain()


async def _websocket(reader, writer, app, headers):
    if not app.authorized(headers):
        await _send(writer, 401, {"erro": "não autorizado"})
        return
    key = headers.get("sec-websocket-key", "")
    if headers.get("upgrade", "").lower() != "websocket" or not key:
        await _send(writer, 400, {"erro": "websocket inválido"})
        return
    accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
    writer.write(
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept}\r\n\r\n".encode()
    )
    await writer.drain()
    conn = _Ws(reader, writer)
    try:
        app.note_socket(conn, True)
    except RuntimeError:
        await conn.send(b'{"type":"error","data":"limite de paineis"}', opcode=1)
        await conn.close()
        return
    try:
        await conn.send(json.dumps({"type": "state", "data": app.public()}, ensure_ascii=False).encode())
        while True:
            opcode, data = await asyncio.wait_for(conn.recv(), timeout=60)
            if opcode == 8:
                break
            if opcode == 9:
                await conn.send(data, opcode=10)
                continue
            if opcode != 1:
                continue
            try:
                msg = json.loads(data.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError):
                continue
            op = str(msg.get("op") or "")
            if op:
                app.control(op)
    except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError, RuntimeError):
        pass
    finally:
        app.note_socket(conn, False)
        try:
            await conn.close()
        except Exception:
            pass


class _Ws:
    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer
        self.lock = asyncio.Lock()

    async def recv(self):
        header = await self.reader.readexactly(2)
        opcode = header[0] & 0x0F
        masked = header[1] & 0x80
        length = header[1] & 0x7F
        if length == 126:
            length = int.from_bytes(await self.reader.readexactly(2), "big")
        elif length == 127:
            length = int.from_bytes(await self.reader.readexactly(8), "big")
        if length > 65_536:
            raise RuntimeError("frame grande")
        mask = await self.reader.readexactly(4) if masked else b""
        data = await self.reader.readexactly(length) if length else b""
        if masked:
            data = bytes(byte ^ mask[i % 4] for i, byte in enumerate(data))
        return opcode, data

    async def send(self, data: bytes, opcode: int = 1):
        frame = bytearray([0x80 | opcode])
        n = len(data)
        if n < 126:
            frame.append(n)
        elif n < 65536:
            frame.append(126)
            frame.extend(n.to_bytes(2, "big"))
        else:
            frame.append(127)
            frame.extend(n.to_bytes(8, "big"))
        frame.extend(data)
        async with self.lock:
            self.writer.write(frame)
            await self.writer.drain()

    async def close(self):
        try:
            await self.send(b"", opcode=8)
        except Exception:
            pass

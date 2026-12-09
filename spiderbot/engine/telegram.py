"""Avisos no Telegram via urllib. Falha de rede não sai desta fila.

O token nunca entra em log, mensagem de erro ou exceção relançada.
"""

from __future__ import annotations

import json
import math
import queue
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

_DISABLED_LOGGED = False
_QUEUE_MAX = 16


def load_telegram_config(env=None):
    env = env if env is not None else __import__("os").environ
    token = str(env.get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = str(env.get("TELEGRAM_CHAT_ID") or "").strip()
    raw_interval = str(env.get("TELEGRAM_SUMMARY_INTERVAL_MINUTES") or "").strip()
    if not raw_interval:
        minutes = 60.0
    else:
        try:
            minutes = float(raw_interval)
        except (TypeError, ValueError):
            minutes = 60.0
        if not math.isfinite(minutes) or minutes < 0:
            minutes = 60.0
    raw_alerts = env.get("TELEGRAM_TRADE_ALERTS")
    if raw_alerts is None or str(raw_alerts).strip() == "":
        trade_alerts = True
    else:
        trade_alerts = str(raw_alerts).strip().lower() in {"1", "true", "yes", "on", "sim"}
    return TelegramConfig(token, chat_id, minutes, trade_alerts)


class TelegramConfig:
    def __init__(self, token: str, chat_id: str, summary_interval_minutes: float, trade_alerts: bool):
        self.token = token
        self.chat_id = chat_id
        self.summary_interval_minutes = float(summary_interval_minutes)
        self.trade_alerts = bool(trade_alerts)

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)

    def __repr__(self) -> str:
        return (
            f"TelegramConfig(enabled={self.enabled}, interval={self.summary_interval_minutes}, "
            f"alerts={self.trade_alerts})"
        )


class LevelCount:
    """Conta erros e avisos do período. Não guarda texto."""

    def __init__(self):
        import logging
        self._handler = logging.Handler()
        self._handler.emit = self._emit
        self.errors = 0
        self.warnings = 0
        self._lock = threading.Lock()

    def handler(self):
        return self._handler

    def _emit(self, record) -> None:
        import logging
        with self._lock:
            if record.levelno >= logging.ERROR:
                self.errors += 1
            elif record.levelno >= logging.WARNING:
                self.warnings += 1

    def take(self) -> tuple[int, int]:
        with self._lock:
            found = (self.errors, self.warnings)
            self.errors = 0
            self.warnings = 0
            return found


class TelegramNotifier:
    def __init__(self, config: TelegramConfig, post=None, sleep=None, log=None, start=True):
        self.config = config
        self.post = post or default_post
        self.sleep = sleep or time.sleep
        self.log = log
        self.period_start = None
        self._queue = queue.Queue(maxsize=_QUEUE_MAX)
        self._stop = False
        self._thread = None
        self._dropped = 0
        if not config.enabled:
            _log_disabled_once(log)
            return
        if start:
            self._thread = threading.Thread(target=self._loop, name="telegram", daemon=True)
            self._thread.start()

    def enqueue(self, text: str) -> None:
        if not self.config.enabled or not text:
            return
        try:
            self._queue.put_nowait(text)
            return
        except queue.Full:
            self._dropped += 1
        try:
            self._queue.get_nowait()
            self._queue.task_done()
        except queue.Empty:
            return
        try:
            self._queue.put_nowait(text)
        except queue.Full:
            pass

    def deliver(self, text: str) -> bool:
        """Envia com retentativa. Nunca relança."""
        if not self.config.enabled:
            return False
        delay = 0.4
        for _attempt in range(3):
            try:
                status, retry_after = self.post(self.config.token, self.config.chat_id, text[:3500])
            except Exception as exc:
                self._warn(type(exc).__name__)
                self.sleep(delay)
                delay = min(8.0, delay * 2)
                continue
            if status == 200:
                return True
            if status == 429:
                pause = retry_after if retry_after and retry_after > 0 else delay
                self.sleep(min(60.0, max(0.1, float(pause))))
                delay = min(8.0, delay * 2)
                continue
            self._warn(f"http {status}")
            if status >= 500:
                self.sleep(delay)
                delay = min(8.0, delay * 2)
                continue
            return False
        return False

    def summary_due(self, now: float) -> bool:
        if not self.config.enabled or self.config.summary_interval_minutes <= 0:
            return False
        if self.period_start is None:
            self.period_start = now
            return False
        return now - self.period_start >= self.config.summary_interval_minutes * 60.0

    def mark_summary_sent(self, now: float) -> None:
        self.period_start = now

    def flush(self, timeout: float = 3.0) -> None:
        if not self.config.enabled:
            return
        if self._thread is None:
            while True:
                try:
                    text = self._queue.get_nowait()
                except queue.Empty:
                    return
                try:
                    self.deliver(text)
                finally:
                    self._queue.task_done()
        deadline = time.monotonic() + max(0.0, timeout)
        while not self._queue.empty() and time.monotonic() < deadline:
            time.sleep(0.05)

    def startup(self, restarted: bool, equity: float, initial: float, now: float) -> None:
        self.enqueue(format_startup(restarted, equity, initial, now))

    def crash(self, error_type: str) -> None:
        self.enqueue(format_crash(error_type))
        self.flush(2.0)

    def kill(self, reason: str, equity: float, now: float) -> None:
        self.enqueue(format_kill(reason, equity, now))

    def trade(self, trade: dict) -> None:
        if not self.config.trade_alerts:
            return
        if trade.get("side") == "sell":
            self.enqueue(format_sell(trade))
        else:
            self.enqueue(format_buy(trade))

    def _loop(self) -> None:
        while not self._stop:
            try:
                text = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self.deliver(text)
            except Exception as exc:
                self._warn(type(exc).__name__)
            finally:
                self._queue.task_done()

    def _warn(self, reason: str) -> None:
        if self.log is None:
            return
        try:
            self.log.warning("telegram falhou: %s", str(reason)[:40])
        except Exception:
            pass


def default_post(token: str, chat_id: str, text: str, timeout: float = 8.0):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": "spiderbot-paper/2"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            response.read(8192)
            return int(response.status), 0.0
    except urllib.error.HTTPError as exc:
        retry = 0.0
        try:
            raw = exc.read(2048)
            data = json.loads(raw.decode("utf-8", "replace") or "{}")
            retry = float((data.get("parameters") or {}).get("retry_after") or 0)
        except Exception:
            retry = 0.0
        return int(exc.code), retry


def _log_disabled_once(log) -> None:
    global _DISABLED_LOGGED
    if _DISABLED_LOGGED:
        return
    _DISABLED_LOGGED = True
    if log is None:
        return
    try:
        log.info("telegram desligado")
    except Exception:
        pass


def reset_disabled_log() -> None:
    global _DISABLED_LOGGED
    _DISABLED_LOGGED = False


def esc(value) -> str:
    text = str(value if value is not None else "")
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _comma(number: float, digits: int) -> str:
    return f"{abs(number):,.{digits}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def dollar(value, signed=False) -> str:
    """$1.234,56 no padrão do resumo. Negativo usa o sinal −."""
    number = float(value)
    body = _comma(number, 2)
    if not signed or number == 0:
        return f"${body}"
    if number > 0:
        return f"+${body}"
    return f"−${body}"


def pct(value, digits=1) -> str:
    number = float(value)
    text = _comma(number, digits)
    if number > 0:
        return f"+{text}%"
    if number < 0:
        return f"−{text}%"
    return f"{text}%"


def price(value) -> str:
    number = abs(float(value))
    if number >= 1:
        text = f"{number:.4f}"
    elif number >= 0.01:
        text = f"{number:.6f}".rstrip("0").rstrip(".")
    else:
        text = f"{number:.8f}".rstrip("0").rstrip(".")
    if text in {"", "-"}:
        text = "0"
    return text.replace(".", ",")


def uptime_text(seconds: float) -> str:
    total = max(0, int(seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if days:
        return f"{days}d{hours}h"
    if hours:
        return f"{hours}h{minutes:02d}"
    return f"{minutes}min"


def lisbon_datetime(epoch: float) -> datetime:
    moment = datetime.fromtimestamp(float(epoch), timezone.utc)
    return moment + lisbon_offset(moment)


def lisbon_offset(moment: datetime) -> timedelta:
    """Portugal continental: UTC no inverno e UTC+1 no horário de verão da UE."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    moment = moment.astimezone(timezone.utc)
    start = _last_sunday(moment.year, 3).replace(hour=1, minute=0, second=0, microsecond=0, tzinfo=timezone.utc)
    end = _last_sunday(moment.year, 10).replace(hour=1, minute=0, second=0, microsecond=0, tzinfo=timezone.utc)
    if start <= moment < end:
        return timedelta(hours=1)
    return timedelta(0)


def _last_sunday(year: int, month: int) -> datetime:
    if month == 12:
        cursor = datetime(year + 1, 1, 1)
    else:
        cursor = datetime(year, month + 1, 1)
    last = cursor - timedelta(days=1)
    return last - timedelta(days=(last.weekday() + 1) % 7)


def lisbon_label(epoch: float) -> str:
    local = lisbon_datetime(epoch)
    return local.strftime("%d/%m %H:%M")


def period_label(start: float, end: float) -> str:
    begin = lisbon_datetime(start)
    finish = lisbon_datetime(end)
    if begin.date() == finish.date():
        return f"{begin.strftime('%d/%m')} · {begin.strftime('%H:%M')}–{finish.strftime('%H:%M')} (Lisboa)"
    return f"{begin.strftime('%d/%m %H:%M')}–{finish.strftime('%d/%m %H:%M')} (Lisboa)"


def reason_label(reason: str) -> str:
    labels = {
        "entrada": "entrada",
        "stop_loss": "stop",
        "take_profit": "alvo",
        "trailing_stop": "trailing",
        "tempo_maximo": "tempo máximo",
        "rug_liquidez": "liquidez",
        "drawdown_maximo": "trava de drawdown",
        "kill_switch": "trava",
        "kill_switch_manual": "manual",
        "manual": "manual",
        "fim_dados": "fim dos dados",
    }
    return labels.get(str(reason or ""), str(reason or "paper"))


def trade_pnl_pct(trade: dict):
    if trade.get("pnl_pct") is not None:
        try:
            return float(trade["pnl_pct"])
        except (TypeError, ValueError):
            return None
    pnl = trade.get("pnl_usd")
    if pnl is None:
        return None
    try:
        proceeds = float(trade.get("notional_usd") or 0)
        cost = proceeds - float(pnl)
    except (TypeError, ValueError):
        return None
    if cost <= 0:
        return None
    return float(pnl) / cost * 100.0


def format_startup(restarted: bool, equity: float, initial: float, now: float) -> str:
    title = "SpiderBot reiniciou" if restarted else "SpiderBot iniciado"
    lines = [f"🕷 <b>{title}</b>", f"💰 {dollar(equity)} · modo simulado"]
    if restarted and abs(float(equity) - float(initial)) >= 0.005:
        change = (float(equity) / float(initial) - 1.0) * 100.0 if float(initial) else 0.0
        lines[1] = f"💰 {dollar(equity)} <code>{pct(change, 2)}</code> · modo simulado"
    lines.append(lisbon_label(now) + " (Lisboa)")
    return "\n".join(lines)


def format_crash(error_type: str) -> str:
    safe = esc(error_type or "erro")[:40]
    return "\n".join([
        "⚠️ <b>SpiderBot parou com erro</b>",
        f"Tipo: {safe}",
        "O processo pode reiniciar sozinho.",
    ])


def format_kill(reason: str, equity: float, now: float) -> str:
    return "\n".join([
        "🛑 <b>Trava de emergência</b>",
        f"Motivo: {esc(reason_label(reason))}",
        f"💰 {dollar(equity)}",
        "Novas entradas bloqueadas.",
        lisbon_label(now) + " (Lisboa)",
    ])


def format_buy(trade: dict) -> str:
    symbol = esc(trade.get("symbol") or "?")
    return "\n".join([
        f"🟢 <b>Compra · {symbol}</b>",
        f"{dollar_price(trade.get('price') or 0)} · {dollar(trade.get('notional_usd') or 0)} · simulado",
    ])


def format_sell(trade: dict) -> str:
    symbol = esc(trade.get("symbol") or "?")
    pnl = trade.get("pnl_usd")
    win = pnl is not None and float(pnl) > 0
    mark = "🟢" if win else "🔴"
    change = trade_pnl_pct(trade)
    reason = esc(reason_label(trade.get("reason") or ""))
    head = f"{mark} <b>Venda · {symbol}</b>"
    if change is not None:
        head += f" {pct(change, 1)} ({reason})"
    elif reason:
        head += f" ({reason})"
    lines = [head]
    if pnl is not None:
        lines.append(f"Resultado: {dollar(pnl, signed=True)}")
    return "\n".join(lines)


def dollar_price(value) -> str:
    return f"${price(value)}"


_SYM_W = 8
_PCT_W = 7


def _hour_span(start: float, end: float) -> str:
    begin = lisbon_datetime(start)
    finish = lisbon_datetime(end)
    return f"{begin.strftime('%H')}h–{finish.strftime('%H')}h"


def _pad(raw: str, width: int) -> str:
    text = str(raw or "?")
    if len(text) > width:
        text = text[:width]
    return esc(text) + (" " * (width - len(text)))


def _pre_line(symbol: str, percent: str, reason: str = "") -> str:
    left = _pad(symbol, _SYM_W)
    mid = percent + (" " * max(0, _PCT_W - len(percent)))
    if reason:
        return f"{left} {mid} {esc(reason)}"
    return f"{left} {mid}".rstrip()


def format_summary(data: dict) -> str:
    initial = float(data.get("initial") or 0)
    equity = float(data.get("equity") or 0)
    change = (equity / initial - 1.0) * 100.0 if initial else 0.0
    mark = "🟢" if change > 0 else ("🔴" if change < 0 else "")
    total = f"{mark} <b>{pct(change, 2)}</b> total".strip()
    lines = [
        f"🕷 <b>SPIDERBOT</b>  ·  <i>resumo {_hour_span(data['period_start'], data['period_end'])}</i>",
        "<i>modo simulado</i>",
        "",
        f"<b>💰 {dollar(equity)}</b>   {total}",
        f"<i>nesta hora:</i> <b>{dollar(data.get('pnl_period') or 0, signed=True)}</b>",
        "",
    ]
    board = data.get("tournament") or []
    if board:
        lines.append("<b>🏆 Torneio</b>")
        for row in board[:3]:
            lines.append(f"{row.get('rank')}. {esc(row.get('label') or row.get('name') or '?')} {pct(row.get('pnl_pct') or 0, 1)}")
        if data.get("tournament_winner"):
            lines.append(f"Vencedor: <b>{esc(data['tournament_winner'])}</b>")
        lines.append("")
    closed = list(data.get("closed_trades") or [])
    if not closed:
        lines.append("<b>🔄 Operações</b>")
        lines.append("Nenhuma operação nesta hora")
    else:
        wins = sum(1 for item in closed if float(item.get("pnl_usd") or 0) > 0)
        losses = sum(1 for item in closed if float(item.get("pnl_usd") or 0) < 0)
        decided = wins + losses
        rate = f"{round(100.0 * wins / decided)}%" if decided else "—"
        lines.append(f"<b>🔄 Operações</b>  ·  {wins} ✅  {losses} ❌  ·  {rate}")
        shown = closed[:8]
        rows = [
            _pre_line(item.get("symbol") or "?", pct(item.get("pnl_pct") or 0, 1), reason_label(item.get("reason") or ""))
            for item in shown
        ]
        lines.append("<pre>" + "\n".join(rows) + "</pre>")
        extra = len(closed) - len(shown)
        if extra > 0:
            lines.append(f"+{extra} outras")
    positions = list(data.get("positions") or [])
    lines.append("")
    if not positions:
        lines.append("<b>📂 Abertas</b>")
        lines.append("Nenhuma posição aberta")
    else:
        lines.append(f"<b>📂 Abertas</b>  ·  {len(positions)}")
        shown = positions[:8]
        rows = [
            _pre_line(pos.get("symbol") or "?", pct(pos.get("pnl_pct") or 0, 1))
            for pos in shown
        ]
        lines.append("<pre>" + "\n".join(rows) + "</pre>")
        extra = len(positions) - len(shown)
        if extra > 0:
            lines.append(f"+{extra} outras")
    errors = int(data.get("errors") or 0)
    warnings = int(data.get("warnings") or 0)
    erro = "erro" if errors == 1 else "erros"
    footer = f"⚙️ online {uptime_text(data.get('uptime_sec') or 0)}  ·  {errors} {erro}"
    if warnings:
        aviso = "aviso" if warnings == 1 else "avisos"
        footer += f"  ·  {warnings} {aviso}"
    risk = "⛔ trava ativada" if data.get("kill") else "risco ok"
    drop = pct(data.get("drawdown_pct") or 0, 1).lstrip("+")
    lines.extend([
        f"🛡 {risk}  ·  queda máx {drop}",
        footer,
    ])
    return "\n".join(lines)

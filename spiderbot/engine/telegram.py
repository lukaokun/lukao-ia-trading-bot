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


def usd(value, signed=False) -> str:
    number = float(value)
    sign = ""
    if signed:
        sign = "+" if number > 0 else ("-" if number < 0 else "")
    body = f"{abs(number):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{sign}{body} US$"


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
        return f"{days} d {hours} h"
    if hours:
        return f"{hours} h {minutes} min"
    return f"{minutes} min"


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
        "kill_switch_manual": "trava manual",
        "manual": "trava manual",
        "fim_dados": "fim dos dados",
    }
    return labels.get(str(reason or ""), str(reason or "paper"))


def format_startup(restarted: bool, equity: float, initial: float, now: float) -> str:
    title = "SpiderBot reiniciou" if restarted else "SpiderBot iniciado"
    lines = [f"<b>{title}</b>", "Modo: paper"]
    if restarted and abs(float(equity) - float(initial)) >= 0.005:
        lines.append(f"Capital: {usd(equity)} (início {usd(initial)})")
    else:
        lines.append(f"Capital: {usd(equity)}")
    lines.append(f"{lisbon_label(now)} (Lisboa)")
    return "\n".join(lines)


def format_crash(error_type: str) -> str:
    safe = esc(error_type or "erro")[:40]
    return "\n".join([
        "<b>SpiderBot parou com erro</b>",
        f"Tipo: {safe}",
        "O processo pode reiniciar sozinho.",
    ])


def format_kill(reason: str, equity: float, now: float) -> str:
    return "\n".join([
        "<b>Trava de emergência</b>",
        f"Motivo: {esc(reason_label(reason))}",
        f"Capital: {usd(equity)}",
        "Novas entradas bloqueadas.",
        f"{lisbon_label(now)} (Lisboa)",
    ])


def format_buy(trade: dict) -> str:
    symbol = esc(trade.get("symbol") or "?")
    return "\n".join([
        f"<b>Compra paper</b> · {symbol}",
        f"Preço: {price(trade.get('price') or 0)}",
        f"Tamanho: {usd(trade.get('notional_usd') or 0)}",
        f"Motivo: {esc(reason_label(trade.get('reason') or 'entrada'))}",
    ])


def format_sell(trade: dict) -> str:
    symbol = esc(trade.get("symbol") or "?")
    pnl = trade.get("pnl_usd")
    lines = [
        f"<b>Venda paper</b> · {symbol}",
        f"Preço: {price(trade.get('price') or 0)}",
        f"Tamanho: {usd(trade.get('notional_usd') or 0)}",
        f"Motivo: {esc(reason_label(trade.get('reason') or ''))}",
    ]
    if pnl is not None:
        lines.append(f"PnL: {usd(pnl, signed=True)}")
    return "\n".join(lines)


def format_summary(data: dict) -> str:
    start = lisbon_label(data["period_start"])
    end = lisbon_label(data["period_end"])
    lines = [
        "<b>SpiderBot · resumo</b>",
        "Modo: paper",
        f"Período: {start} – {end} (Lisboa)",
        f"Abertas: {int(data['opened'])} · Fechadas: {int(data['closed'])}",
        f"Vitórias: {int(data['wins'])} · Derrotas: {int(data['losses'])}",
        f"PnL do período: {usd(data['pnl_period'], signed=True)}",
        f"PnL realizado total: {usd(data['pnl_total'], signed=True)}",
        f"Capital: {usd(data['equity'])} / início {usd(data['initial'])}",
        f"Drawdown: {float(data['drawdown_pct']):.1f}%".replace(".", ","),
    ]
    positions = list(data.get("positions") or [])
    if not positions:
        lines.append("Posições: nenhuma")
    else:
        lines.append("Posições:")
        for pos in positions[:5]:
            lines.append(
                f"• {esc(pos['symbol'])} entrada {price(pos['entry'])} "
                f"agora {price(pos['last'])} ({usd(pos['pnl_usd'], signed=True)})"
            )
    lines.append(f"Erros: {int(data['errors'])} · Avisos: {int(data['warnings'])}")
    lines.append(f"No ar: {uptime_text(data['uptime_sec'])}")
    return "\n".join(lines)

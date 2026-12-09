"""Ciclo de paper: varredura lenta, saídas, trava de drawdown. Sem ordens reais."""

from __future__ import annotations

import threading
import time

from .broker import PaperBroker
from .config import paper_only
from .risk import RiskEngine
from .state import save_state
from .strategy import MemecoinMomentum


class Runner:
    def __init__(self, settings, state, market, log, strategy=None, risk=None, broker=None, clock=None,
                 telegram=None, level_count=None):
        self.settings = settings
        self.state = state
        self.market = market
        self.log = log
        self.strategy = strategy or MemecoinMomentum()
        self.risk = risk or RiskEngine()
        self.broker = broker or PaperBroker()
        self.clock = clock or time.time
        self.telegram = telegram
        self.level_count = level_count
        self.booted_at = self.clock()
        self.lock = threading.Lock()
        self.stop = False
        self.ws_clients = 0
        self.status = "iniciando"
        self.last_error = ""
        self.last_scan = 0.0
        self.last_risk = 0.0
        self.scans = 0
        self._last_save = 0.0

    def loop_blocking(self, sleep=None) -> None:
        """Roda numa thread. Acorda em fatias curtas para o processo parar rápido."""
        try:
            while not self.stop:
                try:
                    self.tick()
                    self.last_error = ""
                except Exception as exc:
                    self.status = "erro_rede"
                    self.last_error = type(exc).__name__
                    self.log.warning("ciclo falhou: %s", type(exc).__name__)
                    self._nap(5.0)
                    continue
                self._nap(self._wait())
        except Exception as exc:
            self.log.error("loop parou: %s", type(exc).__name__)
            self._safe_telegram(lambda: self.telegram.crash(type(exc).__name__) if self.telegram else None)
            raise

    def _nap(self, seconds: float) -> None:
        end = time.monotonic() + max(0.0, seconds)
        while not self.stop and time.monotonic() < end:
            time.sleep(min(0.4, end - time.monotonic()))

    def tick(self) -> None:
        paper_only(self.settings)
        now = self.clock()
        mono = time.monotonic()
        with self.lock:
            paused = self.state.paused
            kill = self.state.kill
            mints = list(self.state.positions)
            scan_due = (
                self.settings.enable_scan
                and not paused
                and not kill
                and mono - self.last_scan >= self.settings.scan_interval_sec
            )
            risk_due = bool(mints) and mono - self.last_risk >= self._risk_interval()
        quotes = {}
        scanned = []
        if risk_due and mints:
            quotes = self.market.quotes(mints) or {}
        if scan_due:
            scanned = self.market.scan() or []
        with self.lock:
            if risk_due:
                self._apply_quotes(quotes, now)
                self.last_risk = mono
            if self.state.kill:
                self._flatten(now, self.state.kill_reason or "kill_switch")
            if scan_due:
                self._apply_scan(scanned, now)
                self.last_scan = mono
                self.scans += 1
                self.log.info(
                    "varredura %d: %d tokens, http ok %d err %d",
                    self.scans, len(scanned),
                    getattr(self.market.client, "ok", 0),
                    getattr(self.market.client, "err", 0),
                )
            self._mark(now)
            if not self.state.kill and self.risk.kill_triggered(
                    self._equity_locked(), self.state.peak_equity, self.settings):
                self.state.kill = True
                self.state.kill_reason = "drawdown_maximo"
                self._flatten(now, "drawdown_maximo")
                self.log.warning("trava de drawdown: posições de paper fechadas")
                self._notify_kill("drawdown_maximo", now)
            self._maybe_summary(now)
            self.status = "kill_switch" if self.state.kill else "pausado" if self.state.paused else "rodando"
            if mono - self._last_save > 30 or scan_due or risk_due:
                save_state(self.settings.data_dir, self.state)
                self._last_save = mono

    def request_pause(self, paused: bool) -> None:
        with self.lock:
            self.state.paused = bool(paused)
            self.status = "pausado" if paused else ("kill_switch" if self.state.kill else "rodando")
            save_state(self.settings.data_dir, self.state)
            self.log.info("paper %s", "pausado" if paused else "em execução")

    def request_kill(self) -> None:
        with self.lock:
            already = self.state.kill
            now = self.clock()
            self.state.kill = True
            self.state.kill_reason = "manual"
            self._flatten(now, "kill_switch_manual")
            save_state(self.settings.data_dir, self.state)
            self.log.warning("kill switch manual: novas entradas bloqueadas")
            if not already:
                self._notify_kill("kill_switch_manual", now)

    def request_rearm(self) -> None:
        with self.lock:
            self.state.kill = False
            self.state.kill_reason = ""
            self.status = "pausado" if self.state.paused else "rodando"
            save_state(self.settings.data_dir, self.state)
            self.log.info("trava de emergência desligada")

    def snapshot(self) -> dict:
        with self.lock:
            return self._public()

    def _risk_interval(self) -> float:
        if self.ws_clients and self.state.positions:
            return self.settings.fast_interval_sec
        return self.settings.risk_interval_sec

    def _wait(self) -> float:
        with self.lock:
            if self.state.positions:
                return self._risk_interval()
            if self.state.paused or self.state.kill or not self.settings.enable_scan:
                return 5.0
            return min(self.settings.scan_interval_sec, 30.0)

    def _equity_locked(self) -> float:
        total = self.state.cash
        for pos in self.state.positions.values():
            total += self.broker.mark_value(pos, pos.last_price, pos.liquidity_entry, self.settings)
        return total

    def _mark(self, now: float) -> None:
        equity = self._equity_locked()
        self.state.add_equity(now, equity)

    def _apply_quotes(self, quotes: dict, now: float) -> None:
        for mint, pos in list(self.state.positions.items()):
            snap = quotes.get(mint)
            if snap is None:
                pos.misses += 1
                if pos.misses == 6:
                    self.log.info("sem cotação para %s; a posição de paper continua aberta", pos.symbol)
                continue
            pos.misses = 0
            if snap.price > pos.peak_price:
                pos.peak_price = snap.price
            pos.last_price = snap.price
            self.state.add_price(mint, now, snap.price)
            reason, trailing = self.risk.exit_reason(pos, snap.price, snap.liquidity_usd, now, self.settings)
            pos.trailing_on = trailing
            if reason:
                self._close(pos, snap.price, snap.liquidity_usd, reason, now)

    def _apply_scan(self, scanned, now: float) -> None:
        for snap, deferred in scanned:
            if deferred:
                self.state.add_signal({
                    "ts": now, "mint": snap.mint, "symbol": snap.symbol,
                    "score": 0, "approved": False, "reason": deferred,
                })
                continue
            signal = self.strategy.evaluate(snap, self.settings)
            self.state.add_signal({
                "ts": now, "mint": signal.mint, "symbol": signal.symbol,
                "score": signal.score, "approved": signal.approved, "reason": signal.reason,
            })
            self.state.add_price(snap.mint, now, snap.price)
            if not signal.approved or self.state.paused or self.state.kill:
                continue
            if snap.mint in self.state.positions:
                continue
            if now < self.state.cooldowns.get(snap.mint, 0):
                continue
            equity = self._equity_locked()
            size, why = self.risk.size_usd(
                equity, self.state.cash, snap.liquidity_usd,
                len(self.state.positions), self.state.exposure(), self.settings,
            )
            if size <= 0:
                self.log.info("entrada ignorada %s: %s", snap.symbol, why)
                continue
            snap.ts = now
            pos, trade = self.broker.open(snap, size, self.settings)
            self.state.cash -= trade["notional_usd"]
            self.state.positions[pos.mint] = pos
            stored = _round_trade(trade)
            self.state.add_trade(stored)
            self.state.add_price(pos.mint, now, snap.price)
            self.log.info("paper compra %s por %.2f US$", pos.symbol, trade["notional_usd"])
            self._notify_trade(stored)

    def _flatten(self, now: float, reason: str) -> None:
        for pos in list(self.state.positions.values()):
            self._close(pos, pos.last_price, pos.liquidity_entry, reason, now)

    def _close(self, pos, price, liquidity, reason, now) -> None:
        trade, proceeds = self.broker.close(pos, price, liquidity, reason, now, self.settings)
        self.state.cash += proceeds
        self.state.positions.pop(pos.mint, None)
        self.state.cooldowns[pos.mint] = now + self.settings.cooldown_sec
        if len(self.state.cooldowns) > 100:
            for key in list(self.state.cooldowns)[:-100]:
                self.state.cooldowns.pop(key, None)
        stored = _round_trade(trade)
        self.state.add_trade(stored)
        self.state.add_price(pos.mint, now, price)
        pnl = trade.get("pnl_usd") or 0
        self.log.info("paper venda %s %s pnl %.2f US$", pos.symbol, reason, pnl)
        self._notify_trade(stored)

    def _public(self) -> dict:
        now = self.clock()
        equity = self._equity_locked()
        initial = self.state.initial_cash or equity or 1
        pnl = equity - initial
        drawdown = self.risk.drawdown_pct(equity, self.state.peak_equity)
        focus = self._focus()
        points = self.state.prices.get(focus, []) if focus else []
        markers = []
        symbol = ""
        for trade in self.state.trades:
            if trade.get("mint") == focus:
                markers.append({
                    "t": trade.get("ts"), "price": trade.get("price"), "side": trade.get("side"),
                })
                symbol = trade.get("symbol") or symbol
        if focus in self.state.positions:
            symbol = self.state.positions[focus].symbol
        positions = []
        for pos in self.state.positions.values():
            change = (pos.last_price / pos.entry_price - 1) * 100 if pos.entry_price else 0
            mark = self.broker.mark_value(pos, pos.last_price, pos.liquidity_entry, self.settings)
            positions.append({
                "symbol": pos.symbol, "mint": pos.mint, "qty": round(pos.qty, 6),
                "entry_price": pos.entry_price, "last_price": pos.last_price,
                "pnl_usd": round(mark - pos.cost_usd, 4), "pnl_pct": round(change, 2),
                "age_min": round(max(0.0, (now - pos.entry_ts) / 60), 1),
            })
        return {
            "mode": "paper",
            "running": not self.stop,
            "paused": self.state.paused,
            "kill": self.state.kill,
            "status": self.status,
            "last_error": self.last_error,
            "scans": self.scans,
            "desk": self.state.desk_public(),
            "updated_at": now,
            "account": {
                "cash": round(self.state.cash, 4),
                "equity": round(equity, 4),
                "initial": round(initial, 4),
                "pnl": round(pnl, 4),
                "pnl_pct": round(100 * pnl / initial, 2) if initial else 0,
                "peak": round(self.state.peak_equity, 4),
                "drawdown_pct": round(drawdown, 2),
            },
            "risk": {
                "max_drawdown_pct": self.settings.max_drawdown_pct,
                "drawdown_pct": round(drawdown, 2),
                "kill_switch": self.state.kill,
                "kill_reason": self.state.kill_reason,
                "exposure_usd": round(self.state.exposure(), 4),
                "exposure_pct": round(100 * self.state.exposure() / equity, 2) if equity else 0,
                "open_positions": len(self.state.positions),
                "max_positions": self.settings.max_positions,
                "max_position_usd": self.settings.max_position_usd,
                "stop_loss_pct": self.settings.stop_loss_pct,
                "take_profit_pct": self.settings.take_profit_pct,
            },
            "positions": positions,
            "signals": list(reversed(self.state.signals[-36:])),
            "trades": list(reversed(self.state.trades[-20:])),
            "equity": self.state.equity[-300:],
            "chart": {"symbol": symbol, "mint": focus or "", "points": points[-240:], "markers": markers[-30:]},
        }

    def _safe_telegram(self, action) -> None:
        try:
            action()
        except Exception:
            try:
                self.log.warning("telegram ignorado")
            except Exception:
                pass

    def _notify_trade(self, trade: dict) -> None:
        telegram = self.telegram
        if telegram is None:
            return
        self._safe_telegram(lambda: telegram.trade(trade))

    def _notify_kill(self, reason: str, now: float) -> None:
        telegram = self.telegram
        if telegram is None:
            return
        equity = self._equity_locked()
        self._safe_telegram(lambda: telegram.kill(reason, equity, now))

    def _maybe_summary(self, now: float) -> None:
        telegram = self.telegram
        if telegram is None or not telegram.summary_due(now):
            return
        errors, warnings = (0, 0)
        if self.level_count is not None:
            errors, warnings = self.level_count.take()
        pnl_period = 0.0
        pnl_total = 0.0
        closed_trades = []
        start = telegram.period_start or now
        for trade in self.state.trades:
            pnl = trade.get("pnl_usd")
            if trade.get("side") == "sell" and pnl is not None:
                pnl_total += float(pnl)
            if float(trade.get("ts") or 0) < start or trade.get("side") != "sell":
                continue
            value = float(pnl or 0)
            proceeds = float(trade.get("notional_usd") or 0)
            cost = proceeds - value
            closed_trades.append({
                "symbol": trade.get("symbol"),
                "pnl_usd": value,
                "pnl_pct": (value / cost * 100.0) if cost > 0 else 0.0,
                "reason": trade.get("reason"),
            })
            pnl_period += value
        positions = []
        for pos in self.state.positions.values():
            mark = self.broker.mark_value(pos, pos.last_price, pos.liquidity_entry, self.settings)
            change = (pos.last_price / pos.entry_price - 1) * 100 if pos.entry_price else 0
            positions.append({
                "symbol": pos.symbol,
                "entry": pos.entry_price,
                "last": pos.last_price,
                "pnl_usd": mark - pos.cost_usd,
                "pnl_pct": change,
            })
        from .telegram import format_summary
        text = format_summary({
            "period_start": start,
            "period_end": now,
            "closed_trades": closed_trades,
            "pnl_period": pnl_period,
            "pnl_total": pnl_total,
            "equity": self._equity_locked(),
            "initial": self.state.initial_cash,
            "drawdown_pct": self.risk.drawdown_pct(self._equity_locked(), self.state.peak_equity),
            "positions": positions,
            "errors": errors,
            "warnings": warnings,
            "kill": self.state.kill,
            "uptime_sec": max(0.0, now - self.booted_at),
        })
        telegram.mark_summary_sent(now)
        self._safe_telegram(lambda: telegram.enqueue(text))

    def _focus(self) -> str | None:
        if self.state.positions:
            return max(self.state.positions.values(), key=lambda pos: pos.cost_usd).mint
        if self.state.signals:
            return self.state.signals[-1].get("mint")
        if self.state.trades:
            return self.state.trades[-1].get("mint")
        return None


def _round_trade(trade: dict) -> dict:
    out = dict(trade)
    for key in ("price", "qty", "notional_usd", "fee_usd"):
        out[key] = round(float(out[key]), 8)
    if out.get("pnl_usd") is not None:
        out["pnl_usd"] = round(float(out["pnl_usd"]), 6)
    return out

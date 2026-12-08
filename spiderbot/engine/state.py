"""Estado de paper em disco, com listas limitadas e gravação atômica."""

from __future__ import annotations

import json
import os
import time

from .models import Position


class BotState:
    def __init__(self, cash: float):
        self.cash = float(cash)
        self.initial_cash = float(cash)
        self.positions: dict[str, Position] = {}
        self.trades: list[dict] = []
        self.signals: list[dict] = []
        self.equity: list[dict] = []
        self.prices: dict[str, list] = {}
        self.cooldowns: dict[str, float] = {}
        self.paused = False
        self.kill = False
        self.kill_reason = ""
        self.peak_equity = float(cash)
        self.started_at = time.time()

    def add_trade(self, trade: dict) -> None:
        self.trades.append(trade)
        del self.trades[:-100]

    def add_signal(self, signal: dict) -> None:
        self.signals.append(signal)
        del self.signals[:-40]

    def add_equity(self, ts: float, equity: float) -> None:
        point = {"t": round(ts, 3), "equity": round(equity, 4)}
        if self.equity and ts - self.equity[-1]["t"] < 60:
            self.equity[-1] = point
        else:
            self.equity.append(point)
        del self.equity[:-1440]
        if equity > self.peak_equity:
            self.peak_equity = equity

    def add_price(self, mint: str, ts: float, price: float) -> None:
        series = self.prices.setdefault(mint, [])
        point = {"t": round(ts, 3), "price": price}
        if series and ts - series[-1]["t"] < 5:
            series[-1] = point
        else:
            series.append(point)
        del series[:-360]
        if len(self.prices) > 8:
            keep = set(self.positions) | {mint}
            for key in list(self.prices):
                if key not in keep:
                    self.prices.pop(key, None)

    def exposure(self) -> float:
        return sum(pos.cost_usd for pos in self.positions.values())

    def to_dict(self) -> dict:
        return {
            "cash": self.cash,
            "initial_cash": self.initial_cash,
            "positions": {mint: pos.to_dict() for mint, pos in self.positions.items()},
            "trades": self.trades[-100:],
            "signals": self.signals[-40:],
            "equity": self.equity[-1440:],
            "prices": {mint: rows[-360:] for mint, rows in list(self.prices.items())[:8]},
            "cooldowns": dict(list(self.cooldowns.items())[-100:]),
            "paused": self.paused,
            "kill": self.kill,
            "kill_reason": self.kill_reason,
            "peak_equity": self.peak_equity,
            "started_at": self.started_at,
        }

    @classmethod
    def from_dict(cls, data: dict, fallback_cash: float) -> "BotState":
        state = cls(float(data.get("initial_cash") or fallback_cash))
        state.cash = float(data.get("cash") if data.get("cash") is not None else state.cash)
        state.initial_cash = float(data.get("initial_cash") or fallback_cash)
        positions = data.get("positions") or {}
        if isinstance(positions, dict):
            for mint, raw in list(positions.items())[:3]:
                try:
                    state.positions[str(mint)] = Position.from_dict(raw)
                except (KeyError, TypeError, ValueError):
                    continue
        state.trades = [item for item in (data.get("trades") or []) if isinstance(item, dict)][-100:]
        state.signals = [item for item in (data.get("signals") or []) if isinstance(item, dict)][-40:]
        state.equity = [item for item in (data.get("equity") or []) if isinstance(item, dict)][-1440:]
        prices = data.get("prices") or {}
        if isinstance(prices, dict):
            for mint, rows in list(prices.items())[:8]:
                if isinstance(rows, list):
                    state.prices[str(mint)] = [row for row in rows if isinstance(row, dict)][-360:]
        cooldowns = data.get("cooldowns") or {}
        if isinstance(cooldowns, dict):
            state.cooldowns = {str(k): float(v) for k, v in list(cooldowns.items())[-100:]}
        state.paused = bool(data.get("paused"))
        state.kill = bool(data.get("kill"))
        state.kill_reason = str(data.get("kill_reason") or "")[:120]
        state.peak_equity = float(data.get("peak_equity") or state.cash)
        state.started_at = float(data.get("started_at") or time.time())
        return state


def state_path(data_dir: str) -> str:
    return os.path.join(data_dir, "state.json")


def load_state(data_dir: str, initial_cash: float, log=None) -> BotState:
    os.makedirs(data_dir, exist_ok=True)
    path = state_path(data_dir)
    if not os.path.exists(path):
        state = BotState(initial_cash)
        state.add_equity(time.time(), initial_cash)
        return state
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            raise ValueError("estado inválido")
        return BotState.from_dict(data, initial_cash)
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
        if log:
            log.warning("estado ilegível, começando paper novo: %s", type(exc).__name__)
        backup = path + ".bak"
        try:
            os.replace(path, backup)
        except OSError:
            pass
        state = BotState(initial_cash)
        state.add_equity(time.time(), initial_cash)
        return state


def save_state(data_dir: str, state: BotState) -> None:
    os.makedirs(data_dir, exist_ok=True)
    path = state_path(data_dir)
    tmp = path + ".tmp"
    payload = json.dumps(state.to_dict(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with open(tmp, "wb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)

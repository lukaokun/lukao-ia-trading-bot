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
        self.desk = {"seen": 0, "fills": 0, "kills": 0, "wins": 0, "losses": 0, "reasons": {}}
        self.tournament = None
        self.agents = {}
        self.chains = []
        self.chain_n = 0

    def add_trade(self, trade: dict) -> None:
        self.trades.append(trade)
        del self.trades[:-100]
        self._count_trade(trade)

    def add_signal(self, signal: dict) -> None:
        self.signals.append(signal)
        del self.signals[:-40]
        self._count_signal(signal)

    def _count_signal(self, signal: dict) -> None:
        self.desk["seen"] = int(self.desk.get("seen") or 0) + 1
        if signal.get("approved") is False:
            self.desk["kills"] = int(self.desk.get("kills") or 0) + 1
            self._count_reason(signal.get("reason"))

    def _count_trade(self, trade: dict) -> None:
        side = trade.get("side")
        if side == "buy":
            self.desk["fills"] = int(self.desk.get("fills") or 0) + 1
            return
        if side != "sell":
            return
        pnl = trade.get("pnl_usd")
        try:
            value = float(pnl)
        except (TypeError, ValueError):
            return
        if value > 0:
            self.desk["wins"] = int(self.desk.get("wins") or 0) + 1
        elif value < 0:
            self.desk["losses"] = int(self.desk.get("losses") or 0) + 1

    def _count_reason(self, reason) -> None:
        label = _reason_bucket(reason)
        reasons = self.desk.setdefault("reasons", {})
        if label not in reasons and len(reasons) >= 12:
            label = "outro"
        reasons[label] = int(reasons.get(label) or 0) + 1

    def desk_public(self) -> dict:
        reasons = self.desk.get("reasons") or {}
        ranked = sorted(reasons.items(), key=lambda item: (-int(item[1]), item[0]))[:8]
        return {
            "seen": int(self.desk.get("seen") or 0),
            "fills": int(self.desk.get("fills") or 0),
            "kills": int(self.desk.get("kills") or 0),
            "wins": int(self.desk.get("wins") or 0),
            "losses": int(self.desk.get("losses") or 0),
            "reasons": [{"name": name, "n": int(count)} for name, count in ranked],
        }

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
        from .desktrace import export_agents, export_chains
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
            "tournament": _export_tournament(self.tournament),
            "desk": {
                "seen": int(self.desk.get("seen") or 0),
                "fills": int(self.desk.get("fills") or 0),
                "kills": int(self.desk.get("kills") or 0),
                "wins": int(self.desk.get("wins") or 0),
                "losses": int(self.desk.get("losses") or 0),
                "reasons": {str(k)[:16]: int(v) for k, v in list((self.desk.get("reasons") or {}).items())[:12]},
            },
            "agents": export_agents(self.agents),
            "chains": export_chains(self.chains),
            "chain_n": int(getattr(self, "chain_n", 0) or 0),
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
        raw = data.get("desk")
        if isinstance(raw, dict):
            reasons = raw.get("reasons") if isinstance(raw.get("reasons"), dict) else {}
            state.desk = {
                "seen": int(raw.get("seen") or 0),
                "fills": int(raw.get("fills") or 0),
                "kills": int(raw.get("kills") or 0),
                "wins": int(raw.get("wins") or 0),
                "losses": int(raw.get("losses") or 0),
                "reasons": {str(k)[:16]: int(v) for k, v in list(reasons.items())[:12]},
            }
        else:
            state.desk = {"seen": 0, "fills": 0, "kills": 0, "wins": 0, "losses": 0, "reasons": {}}
            for signal in state.signals:
                state._count_signal(signal)
            for trade in state.trades:
                state._count_trade(trade)
        from .desktrace import ensure_agents, export_agents, export_chains
        state.agents = export_agents(data.get("agents"))
        state.chains = export_chains(data.get("chains"))
        state.chain_n = int(data.get("chain_n") or 0)
        ensure_agents(state)
        from .tournament import attach_tournament
        attach_tournament(state, data.get("tournament"), fallback_cash)
        return state


def _export_tournament(raw):
    if not isinstance(raw, dict):
        return None
    books = []
    for book in list((raw.get("books") or []))[:7]:
        if not isinstance(book, dict):
            continue
        item = dict(book)
        positions = item.get("positions") or []
        item["positions"] = [pos.to_dict() if hasattr(pos, "to_dict") else pos for pos in list(positions)[:3]]
        item["trades"] = [t for t in (item.get("trades") or []) if isinstance(t, dict)][-40:]
        item["equity"] = [p for p in (item.get("equity") or []) if isinstance(p, dict)][-160:]
        item["tunings"] = [t for t in (item.get("tunings") or []) if isinstance(t, dict)][-8:]
        books.append(item)
    return {
        "started_at": raw.get("started_at"),
        "days": raw.get("days"),
        "winner": raw.get("winner") or "",
        "frozen": bool(raw.get("frozen")),
        "announced": bool(raw.get("announced")),
        "leader": raw.get("leader") or "",
        "last_daily": raw.get("last_daily") or "",
        "helius": raw.get("helius") or "",
        "pump": raw.get("pump") or "",
        "discovered": [str(w) for w in (raw.get("discovered") or [])][:8],
        "seen_price": dict(list((raw.get("seen_price") or {}).items())[:80]),
        "books": books,
    }


def _reason_bucket(reason) -> str:
    text = str(reason or "").lower()
    for key, label in (
        ("sell test", "sell"), ("lp lock", "lp"), ("insider", "cluster"),
        ("cluster", "cluster"), ("criador", "dev"), ("creator", "dev"),
        ("freeze", "freeze"), ("mint authority", "mint"), ("transfer fee", "taxa"),
        ("delegate", "extensão"), ("não transfer", "extensão"), ("nao transfer", "extensão"),
        ("goplus", "goplus"), ("rugged", "rugged"),
        ("liquidez", "liquidez"), ("rug", "rugcheck"), ("volume", "volume"),
        ("subiu", "momentum"), ("caindo", "momentum"), ("idade", "idade"),
        ("novo", "idade"), ("antigo", "idade"), ("market", "mcap"),
        ("transac", "fluxo"), ("pontua", "pontuação"), ("preç", "preço"), ("preco", "preço"),
    ):
        if key in text:
            return label
    if not text:
        return "outro"
    return text[:16]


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

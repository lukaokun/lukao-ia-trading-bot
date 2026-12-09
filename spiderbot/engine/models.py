"""Dados de mercado, sinais e posições. Só números finitos."""

from __future__ import annotations

import math
from dataclasses import dataclass, field


def finite(value, default=None):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return number


@dataclass
class Snapshot:
    mint: str
    symbol: str
    price: float
    liquidity_usd: float | None
    fdv_usd: float | None
    volume_h1: float | None
    volume_m5: float | None
    buys_h1: int | None
    sells_h1: int | None
    buys_m5: int | None
    sells_m5: int | None
    change_m5: float | None
    change_h1: float | None
    age_min: float | None
    rugcheck_score: float | None = None
    rugcheck_danger: bool | None = None
    pair_address: str = ""
    dex_id: str = ""
    ts: float = 0.0
    pump_new: bool = False
    pump_migrated: bool = False
    smart_hit: bool = False
    goplus_ok: bool | None = None
    goplus_reason: str = ""
    # Preenchido só depois dos filtros baratos. checked=False = varredura antiga ou backtest.
    checked: bool = False
    lp_locked_pct: float | None = None
    report_ok: bool = False
    report_reason: str = ""
    freeze: bool = False
    mint_auth: bool = False
    transfer_fee: bool = False
    permanent_delegate: bool = False
    non_transferable: bool = False
    rugged: bool = False
    insiders: int | None = None
    creator_rugged: bool = False
    decimals: int | None = None
    sell_ok: bool = False
    sell_reason: str = ""


@dataclass
class Signal:
    mint: str
    symbol: str
    approved: bool
    score: float
    reason: str
    ts: float = 0.0
    components: dict = field(default_factory=dict)


@dataclass
class Position:
    mint: str
    symbol: str
    qty: float
    entry_price: float
    entry_ts: float
    cost_usd: float
    liquidity_entry: float
    peak_price: float
    last_price: float
    trailing_on: bool = False
    misses: int = 0

    def to_dict(self) -> dict:
        return {
            "mint": self.mint,
            "symbol": self.symbol,
            "qty": self.qty,
            "entry_price": self.entry_price,
            "entry_ts": self.entry_ts,
            "cost_usd": self.cost_usd,
            "liquidity_entry": self.liquidity_entry,
            "peak_price": self.peak_price,
            "last_price": self.last_price,
            "trailing_on": self.trailing_on,
            "misses": self.misses,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Position":
        return cls(
            mint=str(data["mint"]),
            symbol=str(data.get("symbol") or "?")[:16],
            qty=float(data["qty"]),
            entry_price=float(data["entry_price"]),
            entry_ts=float(data["entry_ts"]),
            cost_usd=float(data["cost_usd"]),
            liquidity_entry=float(data.get("liquidity_entry") or 0),
            peak_price=float(data.get("peak_price") or data["entry_price"]),
            last_price=float(data.get("last_price") or data["entry_price"]),
            trailing_on=bool(data.get("trailing_on")),
            misses=int(data.get("misses") or 0),
        )

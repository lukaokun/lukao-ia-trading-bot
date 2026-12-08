"""Corretora de paper. Não existe adaptador que assine transações."""

from __future__ import annotations

from .config import paper_only
from .models import Position, Snapshot


class LiveTradingBlocked(RuntimeError):
    pass


class PaperBroker:
    def open(self, snap: Snapshot, size_usd: float, settings) -> tuple[Position, dict]:
        paper_only(settings)
        if size_usd <= 0 or snap.price <= 0:
            raise ValueError("ordem inválida")
        slip = self.slippage(size_usd, snap.liquidity_usd, settings)
        fill = snap.price * (1 + slip)
        fee = size_usd * settings.fee_pct / 100.0
        net = size_usd - fee
        if fill <= 0 or net <= 0:
            raise ValueError("custo inviável")
        qty = net / fill
        liquidity = snap.liquidity_usd or 0.0
        pos = Position(
            mint=snap.mint, symbol=snap.symbol, qty=qty, entry_price=fill,
            entry_ts=snap.ts, cost_usd=size_usd, liquidity_entry=liquidity,
            peak_price=fill, last_price=snap.price,
        )
        trade = {
            "mint": snap.mint, "symbol": snap.symbol, "side": "buy", "ts": snap.ts,
            "price": fill, "qty": qty, "notional_usd": size_usd, "fee_usd": fee,
            "pnl_usd": None, "reason": "entrada",
        }
        return pos, trade

    def close(self, pos: Position, price: float, liquidity, reason: str, ts: float, settings) -> tuple[dict, float]:
        paper_only(settings)
        notional = max(0.0, pos.qty * max(price, 0.0))
        slip = self.slippage(notional, liquidity, settings)
        fill = max(0.0, price * (1 - slip))
        gross = pos.qty * fill
        fee = gross * settings.fee_pct / 100.0
        proceeds = max(0.0, gross - fee)
        pnl = proceeds - pos.cost_usd
        trade = {
            "mint": pos.mint, "symbol": pos.symbol, "side": "sell", "ts": ts,
            "price": fill, "qty": pos.qty, "notional_usd": proceeds, "fee_usd": fee,
            "pnl_usd": pnl, "reason": reason,
        }
        return trade, proceeds

    def mark_value(self, pos: Position, price: float, liquidity, settings) -> float:
        notional = max(0.0, pos.qty * max(price, 0.0))
        slip = self.slippage(notional, liquidity, settings)
        fill = max(0.0, price * (1 - slip))
        gross = pos.qty * fill
        fee = gross * settings.fee_pct / 100.0
        return max(0.0, gross - fee)

    @staticmethod
    def slippage(notional: float, liquidity, settings) -> float:
        base = settings.slippage_pct / 100.0
        if liquidity is not None and liquidity > 0:
            impact = max(0.0, notional) / liquidity
        else:
            impact = 0.05
        return min(0.30, base + impact)

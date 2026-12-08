"""Tamanho da posição, saídas e trava por drawdown. Não envia ordens."""

from __future__ import annotations

from .models import Position


class RiskEngine:
    def size_usd(self, equity, cash, liquidity, open_count, exposure_usd, settings) -> tuple[float, str]:
        if open_count >= settings.max_positions:
            return 0.0, "máximo de posições"
        if equity <= 0 or cash <= 0:
            return 0.0, "sem saldo"
        if liquidity is None or liquidity <= 0:
            return 0.0, "sem liquidez para dimensionar"
        budget = equity * (settings.position_pct / 100.0)
        by_impact = liquidity * (settings.max_impact_pct / 100.0)
        room = equity * (settings.max_exposure_pct / 100.0) - exposure_usd
        size = min(budget, settings.max_position_usd, cash * 0.98, by_impact, room)
        if size < settings.min_position_usd:
            return 0.0, "abaixo do mínimo ou da exposição"
        return round(size, 4), "ok"

    def exit_reason(self, pos: Position, price: float, liquidity, now: float, settings) -> tuple[str | None, bool]:
        trailing = bool(pos.trailing_on)
        if price <= 0 or pos.entry_price <= 0:
            return None, trailing
        if pos.liquidity_entry > 0 and liquidity is not None and liquidity >= 0:
            floor = pos.liquidity_entry * (1 - settings.rug_liquidity_drop_pct / 100.0)
            if liquidity < floor or liquidity < settings.rug_liquidity_floor_usd:
                return "rug_liquidez", trailing
        change = (price / pos.entry_price - 1.0) * 100.0
        if change <= -settings.stop_loss_pct:
            return "stop_loss", trailing
        if settings.take_profit_pct > 0 and change >= settings.take_profit_pct:
            return "take_profit", trailing
        peak = max(pos.peak_price, price)
        gain_peak = (peak / pos.entry_price - 1.0) * 100.0
        if settings.trailing_activate_pct > 0 and (trailing or gain_peak >= settings.trailing_activate_pct):
            trailing = True
            if peak > 0 and price <= peak * (1 - settings.trailing_distance_pct / 100.0):
                return "trailing_stop", trailing
        held_min = (now - pos.entry_ts) / 60.0
        if held_min >= settings.max_hold_minutes:
            return "tempo_maximo", trailing
        return None, trailing

    @staticmethod
    def drawdown_pct(equity: float, peak: float) -> float:
        if peak <= 0:
            return 0.0
        return max(0.0, (peak - equity) / peak * 100.0)

    def kill_triggered(self, equity: float, peak: float, settings) -> bool:
        if settings.max_drawdown_pct <= 0:
            return False
        return self.drawdown_pct(equity, peak) >= settings.max_drawdown_pct

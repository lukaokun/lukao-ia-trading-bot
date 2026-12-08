"""Métricas de backtest. Sharpe com rf=0, a partir da curva de capital."""

from __future__ import annotations

import math


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def summarize(equity, trades, initial_cash: float) -> dict:
    sells = [item for item in trades if item.get("side") == "sell"]
    pnls = [float(item["pnl_usd"]) for item in sells if item.get("pnl_usd") is not None]
    wins = [value for value in pnls if value > 0]
    losses = [value for value in pnls if value < 0]
    net = sum(pnls)
    gross_win = sum(wins)
    gross_loss = -sum(losses)
    peak = None
    max_dd = 0.0
    for point in equity:
        value = float(point["equity"])
        peak = value if peak is None else max(peak, value)
        if peak > 0:
            max_dd = max(max_dd, (peak - value) / peak * 100.0)
    per_bar, annual, bar_sec = _sharpe(equity)
    final = float(equity[-1]["equity"]) if equity else initial_cash
    return {
        "mode": "paper_backtest",
        "trades": len(sells),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": round(100.0 * len(wins) / len(sells), 2) if sells else None,
        "net_pnl_usd": round(net, 6),
        "final_equity_usd": round(final, 6),
        "return_pct": round(100.0 * (final - initial_cash) / initial_cash, 4) if initial_cash else None,
        "max_drawdown_pct": round(max_dd, 4),
        "profit_factor": round(gross_win / gross_loss, 4) if gross_loss > 0 else None,
        "expectancy_usd": round(sum(pnls) / len(pnls), 6) if pnls else None,
        "sharpe_per_bar": None if per_bar is None else round(per_bar, 4),
        "sharpe_annualized": None if annual is None else round(annual, 4),
        "bar_seconds": None if bar_sec is None else round(bar_sec, 3),
        "initial_cash_usd": round(initial_cash, 4),
        "fees_and_slippage_included": True,
    }


def _sharpe(equity):
    if len(equity) < 3:
        return None, None, None
    returns = []
    gaps = []
    for left, right in zip(equity, equity[1:]):
        base = float(left["equity"])
        nxt = float(right["equity"])
        gap = float(right["t"]) - float(left["t"])
        if base <= 0 or not math.isfinite(base) or not math.isfinite(nxt) or gap <= 0:
            continue
        returns.append(nxt / base - 1.0)
        gaps.append(gap)
    if len(returns) < 2:
        return None, None, None
    mean = sum(returns) / len(returns)
    var = sum((item - mean) ** 2 for item in returns) / (len(returns) - 1)
    std = math.sqrt(var)
    bar = _median(gaps)
    if std == 0 or not math.isfinite(std):
        return None, None, bar
    per_bar = mean / std
    periods = (365.25 * 24 * 3600) / bar
    annual = per_bar * math.sqrt(periods)
    if not math.isfinite(annual):
        return per_bar, None, bar
    return per_bar, annual, bar

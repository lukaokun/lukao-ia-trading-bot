"""Backtest sem olhar o futuro: o sinal sai numa barra e o fill na seguinte."""

from __future__ import annotations

import csv
import math
from datetime import datetime, timezone

from .broker import PaperBroker
from .config import Settings, paper_only
from .metrics import summarize
from .models import Snapshot, finite
from .risk import RiskEngine
from .strategy import MemecoinMomentum


def run_backtest(bars: list[Snapshot], settings: Settings | None = None, strategy=None) -> dict:
    settings = settings or Settings()
    paper_only(settings)
    if not math.isfinite(settings.initial_cash_usd) or settings.initial_cash_usd <= 0:
        raise ValueError("capital inválido")
    strategy = strategy or MemecoinMomentum()
    risk = RiskEngine()
    broker = PaperBroker()
    ordered = sorted(bars, key=lambda bar: (bar.ts, bar.mint))
    cash = float(settings.initial_cash_usd)
    positions = {}
    pending = {}
    done = set()
    trades = []
    equity = [{"t": ordered[0].ts, "equity": round(cash, 6)}] if ordered else []

    def exposure():
        return sum(pos.cost_usd for pos in positions.values())

    def marked(price_of):
        total = cash
        for pos in positions.values():
            price, liq = price_of(pos)
            total += broker.mark_value(pos, price, liq, settings)
        return total

    groups: list[tuple[float, list[Snapshot]]] = []
    for bar in ordered:
        if not groups or groups[-1][0] != bar.ts:
            groups.append((bar.ts, [bar]))
        else:
            groups[-1][1].append(bar)

    for ts, group in groups:
        by_mint = {bar.mint: bar for bar in group}

        for mint, decision in list(pending.items()):
            bar = by_mint.get(mint)
            pending.pop(mint, None)
            if bar is None or mint in positions or mint in done:
                continue
            eq = marked(lambda pos, book=by_mint: (
                book[pos.mint].price if pos.mint in book else pos.last_price,
                book[pos.mint].liquidity_usd if pos.mint in book else pos.liquidity_entry,
            ))
            size, _why = risk.size_usd(eq, cash, bar.liquidity_usd, len(positions), exposure(), settings)
            if size <= 0:
                continue
            fill = Snapshot(**{**decision.__dict__, "price": bar.price, "liquidity_usd": bar.liquidity_usd, "ts": bar.ts})
            pos, trade = broker.open(fill, size, settings)
            cash -= trade["notional_usd"]
            positions[mint] = pos
            done.add(mint)
            trades.append(trade)

        for mint, pos in list(positions.items()):
            bar = by_mint.get(mint)
            if bar is None:
                continue
            if bar.price > pos.peak_price:
                pos.peak_price = bar.price
            pos.last_price = bar.price
            reason, trailing = risk.exit_reason(pos, bar.price, bar.liquidity_usd, ts, settings)
            pos.trailing_on = trailing
            if not reason:
                continue
            trade, proceeds = broker.close(pos, bar.price, bar.liquidity_usd, reason, ts, settings)
            cash += proceeds
            trades.append(trade)
            del positions[mint]

        for bar in group:
            if bar.mint in positions or bar.mint in done or bar.mint in pending:
                continue
            signal = strategy.evaluate(bar, settings)
            if signal.approved:
                pending[bar.mint] = bar

        def price_of(pos, book=by_mint):
            if pos.mint in book:
                return book[pos.mint].price, book[pos.mint].liquidity_usd
            return pos.last_price, pos.liquidity_entry

        equity.append({"t": ts, "equity": round(marked(price_of), 6)})

    if positions and ordered:
        last = ordered[-1].ts
        for mint, pos in list(positions.items()):
            trade, proceeds = broker.close(pos, pos.last_price, pos.liquidity_entry, "fim_dados", last, settings)
            cash += proceeds
            trades.append(trade)
            del positions[mint]
        equity.append({"t": last, "equity": round(cash, 6)})

    summary = summarize(equity, trades, settings.initial_cash_usd)
    summary["warning"] = (
        "Backtest de paper com taxa e slippage. "
        "Sharpe anualizado numa série curta não estima resultado futuro."
    )
    return {
        "mode": "paper_backtest",
        "summary": summary,
        "equity": equity[-400:],
        "trades": [_public_trade(item) for item in trades],
    }


def _public_trade(item: dict) -> dict:
    out = dict(item)
    for key in ("price", "qty", "notional_usd", "fee_usd", "pnl_usd"):
        if out.get(key) is not None:
            out[key] = round(float(out[key]), 6)
    return out


def load_csv(path: str) -> list[Snapshot]:
    bars = []
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        fields = set(reader.fieldnames or [])
        missing = {"timestamp", "mint", "price_usd"} - fields
        if missing:
            raise ValueError("CSV sem colunas: " + ", ".join(sorted(missing)))
        for line, row in enumerate(reader, start=2):
            bars.append(_row(row, line))
    return bars


def _stamp(value, line):
    text = (value or "").strip()
    try:
        number = float(text)
    except ValueError:
        number = None
    if number is not None:
        if not math_ok(number) or number < 0:
            raise ValueError(f"linha {line}: timestamp inválido")
        return number
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except Exception as exc:
        raise ValueError(f"linha {line}: timestamp inválido") from exc


def math_ok(number: float) -> bool:
    return number == number and number not in (float("inf"), float("-inf"))


def _opt_float(row, name):
    raw = row.get(name)
    if raw is None or str(raw).strip() == "":
        return None
    number = finite(raw)
    if number is None:
        raise ValueError(f"coluna {name} inválida")
    return number


def _opt_int(row, name):
    raw = row.get(name)
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return int(float(raw))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"coluna {name} inválida") from exc


def _row(row, line) -> Snapshot:
    price = finite(row.get("price_usd"))
    if price is None or price <= 0:
        raise ValueError(f"linha {line}: price_usd inválido")
    mint = (row.get("mint") or "").strip()
    if not mint:
        raise ValueError(f"linha {line}: mint vazio")
    danger = row.get("rugcheck_danger")
    if danger is None or str(danger).strip() == "":
        danger_value = None
    else:
        danger_value = str(danger).strip().lower() in {"1", "true", "yes", "sim"}
    return Snapshot(
        mint=mint,
        symbol=((row.get("symbol") or mint[:6]).strip() or "?")[:16],
        price=price,
        liquidity_usd=_opt_float(row, "liquidity_usd"),
        fdv_usd=_opt_float(row, "fdv_usd"),
        volume_h1=_opt_float(row, "volume_h1"),
        volume_m5=_opt_float(row, "volume_m5"),
        buys_h1=_opt_int(row, "buys_h1"),
        sells_h1=_opt_int(row, "sells_h1"),
        buys_m5=_opt_int(row, "buys_m5"),
        sells_m5=_opt_int(row, "sells_m5"),
        change_m5=_opt_float(row, "change_m5"),
        change_h1=_opt_float(row, "change_h1"),
        age_min=_opt_float(row, "age_min"),
        rugcheck_score=_opt_float(row, "rugcheck_score"),
        rugcheck_danger=danger_value,
        ts=_stamp(row.get("timestamp"), line),
    )

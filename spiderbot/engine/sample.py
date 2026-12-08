"""Série sintética para o backtest funcionar sem rede.

Não é histórico de mercado. Serve para exercitar a estratégia, os custos e as métricas.
"""

from __future__ import annotations

from .models import Snapshot

T0 = 1_700_000_000.0
STEP = 300.0


def good_snapshot(**overrides) -> Snapshot:
    data = dict(
        mint="PumpMint111111111111111111111111111111111",
        symbol="PUMP",
        price=1.0,
        liquidity_usd=50_000.0,
        fdv_usd=200_000.0,
        volume_h1=25_000.0,
        volume_m5=2_000.0,
        buys_h1=90,
        sells_h1=40,
        buys_m5=30,
        sells_m5=12,
        change_m5=4.0,
        change_h1=15.0,
        age_min=40.0,
        rugcheck_score=12.0,
        rugcheck_danger=False,
        pair_address="pair-pump",
        ts=T0,
    )
    data.update(overrides)
    return Snapshot(**data)


def build_sample_bars() -> list[Snapshot]:
    """Dois tokens que passam o filtro: um sobe até o alvo, outro cai até o stop."""
    pump_prices = [1.00, 1.08, 1.16, 1.28, 1.40, 1.55]
    dump_prices = [1.00, 1.00, 0.97, 0.90, 0.80]
    bars = []
    for index, price in enumerate(pump_prices):
        bars.append(good_snapshot(
            price=price,
            ts=T0 + index * STEP,
            age_min=40 + index * 5,
            change_m5=3.0,
            change_h1=min(40.0, 8.0 + index * 4),
        ))
    for index, price in enumerate(dump_prices):
        bars.append(good_snapshot(
            mint="DumpMint111111111111111111111111111111111",
            symbol="DUMP",
            pair_address="pair-dump",
            price=price,
            ts=T0 + index * STEP,
            age_min=50 + index * 5,
            change_m5=-2.0 if index else 2.0,
            change_h1=6.0,
        ))
    return bars

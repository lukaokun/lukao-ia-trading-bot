"""Interface de estratégia e o filtro de momentum para memecoins.

O RugCheck é uma trava, não um bônus. Score bruto sem ``score_normalised``
não é convertido (o bot antigo dividia por 100 e podia deixar passar risco alto).
"""

from __future__ import annotations

from .models import Signal, Snapshot


def _scale(value: float, low: float, high: float) -> float:
    if high <= low:
        return 0.0
    return max(0.0, min(1.0, (value - low) / (high - low)))


class MemecoinMomentum:
    name = "momentum_memecoin"

    def evaluate(self, snap: Snapshot, settings) -> Signal:
        reason = self.hard_fail(snap, settings)
        score = self.score(snap, settings) if reason is None else 0.0
        if reason:
            return self._signal(snap, False, score, reason)
        if settings.require_rugcheck:
            if snap.rugcheck_danger is True:
                return self._signal(snap, False, score, "rugcheck reportou perigo")
            if snap.rugcheck_score is None or snap.rugcheck_danger is None:
                return self._signal(snap, False, score, "rugcheck ausente ou incompleto")
            if snap.rugcheck_score > settings.rugcheck_max_score:
                return self._signal(
                    snap, False, score,
                    f"rugcheck {snap.rugcheck_score:.0f} acima de {settings.rugcheck_max_score:.0f}",
                )
        if snap.checked:
            why = self.safety_fail(snap, settings)
            if why:
                return self._signal(snap, False, score, why)
        approved = score >= settings.min_score
        text = (
            f"aprovado {score:.0f}/100" if approved
            else f"pontuação {score:.0f} abaixo de {settings.min_score:.0f}"
        )
        return self._signal(snap, approved, score, text)

    def hard_fail(self, snap: Snapshot, settings) -> str | None:
        if snap.price is None or snap.price <= 0:
            return "preço ausente"
        if snap.liquidity_usd is None:
            return "liquidez ausente"
        if snap.liquidity_usd < settings.min_liquidity_usd:
            return "liquidez baixa"
        if snap.age_min is None:
            return "idade ausente"
        if snap.age_min < settings.min_age_min:
            return "par demasiado novo"
        if snap.age_min > settings.max_age_hours * 60:
            return "par demasiado antigo"
        if snap.fdv_usd is None:
            return "market cap ausente"
        if snap.fdv_usd < settings.min_fdv_usd or snap.fdv_usd > settings.max_fdv_usd:
            return "market cap fora da faixa"
        if snap.volume_h1 is None or snap.volume_h1 < settings.min_volume_h1_usd:
            return "volume 1h baixo"
        buys = snap.buys_h1 if snap.buys_h1 is not None else 0
        sells = snap.sells_h1 if snap.sells_h1 is not None else 0
        if snap.buys_h1 is None or snap.sells_h1 is None or buys + sells < settings.min_txns_h1:
            return "poucas transações 1h"
        if snap.change_m5 is None or snap.change_h1 is None:
            return "variação ausente"
        if snap.change_m5 > settings.max_pump_m5_pct:
            return "já subiu demais em 5 min"
        if snap.change_h1 > settings.max_pump_h1_pct:
            return "já subiu demais em 1 h"
        if snap.change_m5 < settings.max_dump_m5_pct:
            return "caindo forte em 5 min"
        return None

    def safety_fail(self, snap: Snapshot, settings) -> str | None:
        if settings.min_lp_locked_pct > 0:
            if snap.lp_locked_pct is None:
                return "lp lock ausente"
            if snap.lp_locked_pct < settings.min_lp_locked_pct:
                return f"lp lock {snap.lp_locked_pct:.0f}% abaixo de {settings.min_lp_locked_pct:.0f}%"
        if not snap.report_ok:
            return snap.report_reason or "relatório rugcheck indisponível"
        if snap.freeze:
            return "freeze authority ativa"
        if snap.mint_auth:
            return "mint authority ativa"
        if snap.transfer_fee:
            return "transfer fee ativa"
        if snap.permanent_delegate:
            return "permanent delegate"
        if snap.non_transferable:
            return "token não transferível"
        if snap.rugged:
            return "token marcado rugged"
        if snap.insiders is None:
            return "cluster indisponível"
        if snap.insiders > settings.max_insiders:
            return f"cluster de insiders {snap.insiders} acima de {settings.max_insiders}"
        if snap.creator_rugged:
            return "histórico do criador com rugs"
        if getattr(settings, "goplus_enabled", False) and snap.goplus_ok is not True:
            return snap.goplus_reason or "goplus indisponível"
        if settings.sell_test_enabled and snap.sell_ok is not True:
            return snap.sell_reason or "sell test falhou"
        return None

    def score(self, snap: Snapshot, settings) -> float:
        liquidity = snap.liquidity_usd or 0.0
        fdv = snap.fdv_usd or 0.0
        liq_pts = 20 * _scale(liquidity, settings.min_liquidity_usd, 80_000)
        ratio = fdv / liquidity if liquidity > 0 else 999
        if 3 <= ratio <= 12:
            ratio_pts = 15
        elif 1.5 <= ratio < 3 or 12 < ratio <= 25:
            ratio_pts = 8
        else:
            ratio_pts = 2
        vol_ratio = (snap.volume_h1 or 0) / liquidity if liquidity > 0 else 0
        vol_pts = 15 * _scale(vol_ratio, 0.2, 1.5)
        total_h1 = (snap.buys_h1 or 0) + (snap.sells_h1 or 0)
        total_m5 = (snap.buys_m5 or 0) + (snap.sells_m5 or 0)
        ratio_h1 = (snap.buys_h1 or 0) / total_h1 if total_h1 else 0.5
        ratio_m5 = (snap.buys_m5 or 0) / total_m5 if total_m5 else 0.5
        flow = 10 * _scale(ratio_h1, 0.48, 0.70)
        flow += 10 * _scale(ratio_m5, 0.48, 0.70) if total_m5 >= 8 else 3
        change_m5 = snap.change_m5 or 0
        change_h1 = snap.change_h1 or 0
        if 0 <= change_m5 <= 12 and 0 <= change_h1 <= 45:
            momentum = 15
        elif -5 <= change_m5 <= 20 and -10 <= change_h1 <= 80:
            momentum = 8
        else:
            momentum = 2
        age = snap.age_min or 0
        age_pts = 15 if 15 <= age <= 360 else 8 if 8 <= age <= 720 else 3
        total = liq_pts + ratio_pts + vol_pts + flow + momentum + age_pts
        return round(max(0.0, min(100.0, total)), 1)

    def _signal(self, snap: Snapshot, approved: bool, score: float, reason: str) -> Signal:
        return Signal(
            mint=snap.mint, symbol=snap.symbol, approved=approved,
            score=round(score, 1), reason=reason, ts=snap.ts,
        )

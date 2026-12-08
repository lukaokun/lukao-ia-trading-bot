"""Leitura pública da DexScreener e do RugCheck. Poucas chamadas por ciclo."""

from __future__ import annotations

import re
import time
from collections import OrderedDict

from .http_client import HttpStatus
from .models import Snapshot, finite

PROFILES = "https://api.dexscreener.com/token-profiles/latest/v1"
TOKENS = "https://api.dexscreener.com/tokens/v1/solana/{}"
RUGCHECK = "https://api.rugcheck.xyz/v1/tokens/{}/report/summary"

BASE_MINTS = {
    "So11111111111111111111111111111111111111112",
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
}
MINT_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


class Market:
    def __init__(self, client, settings, now=None, log=None):
        self.client = client
        self.settings = settings
        self.now = now or time.time
        self.log = log
        self.seen = OrderedDict()

    def scan(self) -> list[tuple[Snapshot, str | None]]:
        """Devolve (snapshot, motivo_adiado). motivo None significa snapshot completo."""
        raw = self._get(PROFILES)
        mints = []
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            if str(item.get("chainId", "")).lower() != "solana":
                continue
            mint = item.get("tokenAddress")
            if not isinstance(mint, str) or not MINT_RE.fullmatch(mint) or mint in BASE_MINTS:
                continue
            if mint in mints or self._seen(mint):
                continue
            mints.append(mint)
            if len(mints) >= self.settings.max_candidates_per_scan:
                break
        if not mints:
            return []
        payload = self._get(TOKENS.format(",".join(mints)))
        pairs = payload if isinstance(payload, list) else []
        if isinstance(payload, dict):
            pairs = payload.get("pairs") or payload.get("data") or []
        best: dict[str, dict] = {}
        if isinstance(pairs, list):
            for pair in pairs:
                if not isinstance(pair, dict):
                    continue
                base = pair.get("baseToken") or {}
                mint = base.get("address") if isinstance(base, dict) else None
                if mint not in mints:
                    continue
                price = finite((pair.get("priceUsd")))
                if price is None or price <= 0:
                    continue
                liq = _liquidity(pair)
                current = best.get(mint)
                if current is None or (liq or -1) > (_liquidity(current) or -1):
                    best[mint] = pair
        ready = []
        deferred = []
        now = self.now()
        for mint in mints:
            pair = best.get(mint)
            if pair is None:
                self._remember(mint, 600)
                continue
            snap = parse_pair(pair, now)
            if snap is None:
                self._remember(mint, 600)
                continue
            from .strategy import MemecoinMomentum
            # Import local para o market não exigir a estratégia nos testes de parse.
            if MemecoinMomentum().hard_fail(snap, self.settings):
                ready.append((snap, None))
                self._remember(mint, 900)
                continue
            deferred.append(snap)
        checked = []
        for index, snap in enumerate(deferred):
            if index >= self.settings.max_rugchecks_per_scan:
                checked.append((snap, "adiado: limite de consultas ao RugCheck"))
                self._remember(snap.mint, 50)
                continue
            score, danger = self.rugcheck(snap.mint)
            snap.rugcheck_score = score
            snap.rugcheck_danger = danger
            checked.append((snap, None))
            self._remember(snap.mint, 180 if score is None else 900)
        return ready + checked

    def quotes(self, mints: list[str]) -> dict[str, Snapshot]:
        wanted = [mint for mint in mints if MINT_RE.fullmatch(mint or "")]
        if not wanted:
            return {}
        payload = self._get(TOKENS.format(",".join(wanted[:30])))
        pairs = payload if isinstance(payload, list) else []
        if isinstance(payload, dict):
            pairs = payload.get("pairs") or []
        best: dict[str, dict] = {}
        now = self.now()
        out = {}
        if not isinstance(pairs, list):
            return out
        for pair in pairs:
            if not isinstance(pair, dict):
                continue
            base = pair.get("baseToken") or {}
            mint = base.get("address") if isinstance(base, dict) else None
            if mint not in wanted:
                continue
            price = finite(pair.get("priceUsd"))
            if price is None or price <= 0:
                continue
            liq = _liquidity(pair)
            current = best.get(mint)
            if current is None or (liq or -1) > (_liquidity(current) or -1):
                best[mint] = pair
        for mint, pair in best.items():
            snap = parse_pair(pair, now)
            if snap is not None:
                out[mint] = snap
        return out

    def rugcheck(self, mint: str) -> tuple[float | None, bool | None]:
        data = self._get(RUGCHECK.format(mint))
        return parse_rugcheck(data)

    def _get(self, url):
        try:
            return self.client.get_json(url)
        except HttpStatus as exc:
            if self.log:
                self.log.warning("consulta falhou: %s", exc.detail or exc)
            return None
        except Exception as exc:
            if self.log:
                self.log.warning("consulta falhou: %s", type(exc).__name__)
            return None

    def _seen(self, mint: str) -> bool:
        expiry = self.seen.get(mint)
        if expiry is None:
            return False
        if expiry < self.now():
            self.seen.pop(mint, None)
            return False
        return True

    def _remember(self, mint: str, seconds: float) -> None:
        self.seen[mint] = self.now() + seconds
        self.seen.move_to_end(mint)
        while len(self.seen) > 400:
            self.seen.popitem(last=False)


def _liquidity(pair: dict):
    liq = pair.get("liquidity")
    if not isinstance(liq, dict):
        return None
    return finite(liq.get("usd"))


def parse_pair(pair: dict, now: float) -> Snapshot | None:
    if not isinstance(pair, dict):
        return None
    base = pair.get("baseToken") or {}
    if not isinstance(base, dict):
        return None
    mint = base.get("address")
    if not isinstance(mint, str) or not MINT_RE.fullmatch(mint):
        return None
    price = finite(pair.get("priceUsd"))
    if price is None or price <= 0:
        return None
    symbol = str(base.get("symbol") or mint[:4])
    symbol = "".join(ch for ch in symbol if ch.isprintable())[:16] or "?"
    created = finite(pair.get("pairCreatedAt"))
    age = None
    if created and created > 0:
        age = (now - created / 1000.0) / 60.0
    fdv = finite(pair.get("marketCap"))
    if fdv is None:
        fdv = finite(pair.get("fdv"))
    volume = pair.get("volume") if isinstance(pair.get("volume"), dict) else {}
    txns = pair.get("txns") if isinstance(pair.get("txns"), dict) else {}
    h1 = txns.get("h1") if isinstance(txns.get("h1"), dict) else {}
    m5 = txns.get("m5") if isinstance(txns.get("m5"), dict) else {}
    change = pair.get("priceChange") if isinstance(pair.get("priceChange"), dict) else {}
    return Snapshot(
        mint=mint,
        symbol=symbol,
        price=price,
        liquidity_usd=_liquidity(pair),
        fdv_usd=fdv,
        volume_h1=finite(volume.get("h1")),
        volume_m5=finite(volume.get("m5")),
        buys_h1=_count(h1.get("buys")),
        sells_h1=_count(h1.get("sells")),
        buys_m5=_count(m5.get("buys")),
        sells_m5=_count(m5.get("sells")),
        change_m5=finite(change.get("m5")),
        change_h1=finite(change.get("h1")),
        age_min=age,
        pair_address=str(pair.get("pairAddress") or "")[:64],
        ts=now,
    )


def _count(value):
    number = finite(value)
    if number is None:
        return None
    return int(number)


def parse_rugcheck(data) -> tuple[float | None, bool | None]:
    """Só aceita score_normalised de 0 a 100. O score bruto não é dividido."""
    if not isinstance(data, dict):
        return None, None
    risks = data.get("risks")
    if not isinstance(risks, list):
        return None, None
    danger = False
    for risk in risks:
        if not isinstance(risk, dict) or not isinstance(risk.get("level"), str):
            return None, None
        if risk.get("level", "").lower() == "danger":
            danger = True
    score = data.get("score_normalised", None)
    if score is None:
        return None, danger
    number = finite(score)
    if number is None or not 0 <= number <= 100:
        return None, None
    return number, danger

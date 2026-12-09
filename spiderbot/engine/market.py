"""Leitura pública da DexScreener e do RugCheck. Poucas chamadas por ciclo."""

from __future__ import annotations

import re
import time
import urllib.parse
from collections import OrderedDict
from dataclasses import dataclass

from .http_client import HttpStatus
from .models import Snapshot, finite

PROFILES = "https://api.dexscreener.com/token-profiles/latest/v1"
TOKENS = "https://api.dexscreener.com/tokens/v1/solana/{}"
RUGCHECK = "https://api.rugcheck.xyz/v1/tokens/{}/report/summary"
RUGCHECK_REPORT = "https://api.rugcheck.xyz/v1/tokens/{}/report"
JUPITER_ORDER = "https://api.jup.ag/swap/v2/order"
WSOL = "So11111111111111111111111111111111111111112"
_MISS = object()

BASE_MINTS = {
    "So11111111111111111111111111111111111111112",
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
}
MINT_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


class Market:
    def __init__(self, client, settings, now=None, log=None, sleep=None, monotonic=None):
        self.client = client
        self.settings = settings
        self.now = now or time.time
        self.log = log
        self.sleep = sleep or time.sleep
        self.monotonic = monotonic or time.monotonic
        self.seen = OrderedDict()
        self.cache = OrderedDict()
        self._jupiter_next = 0.0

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
            failed = MemecoinMomentum().hard_fail(snap, self.settings)
            if failed and not _worth_deep(snap):
                ready.append((snap, None))
                self._remember(mint, 900)
                continue
            deferred.append(snap)
        deferred.sort(key=_deep_rank)
        checked = []
        for index, snap in enumerate(deferred):
            if index >= self.settings.max_rugchecks_per_scan:
                checked.append((snap, "adiado: limite de consultas ao RugCheck"))
                self._remember(snap.mint, 50)
                continue
            self.enrich(snap)
            checked.append((snap, None))
            self._remember(snap.mint, 180 if snap.rugcheck_score is None else 900)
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
        data = self._summary(mint)
        return parse_rugcheck(data)

    def enrich(self, snap: Snapshot) -> None:
        """Filtros caros. Qualquer falha de API fecha a compra e não sobe exceção."""
        snap.checked = True
        try:
            summary = self._summary(snap.mint)
            if not isinstance(summary, dict):
                self._close_unchecked(snap, "rugcheck ausente ou incompleto")
                return
            score, danger = parse_rugcheck(summary)
            snap.rugcheck_score = score
            snap.rugcheck_danger = danger
            snap.lp_locked_pct = parse_lp_locked(summary)
            if not _summary_passes(snap, self.settings):
                snap.sell_ok = False
                snap.sell_reason = "sell test falhou"
                return
            if self.settings.min_lp_locked_pct > 0 and (
                snap.lp_locked_pct is None or snap.lp_locked_pct < self.settings.min_lp_locked_pct
            ):
                snap.sell_ok = False
                snap.sell_reason = "sell test falhou"
                return
            facts, why = self._report(snap.mint)
            if facts is None or not facts.ok:
                self._close_unchecked(snap, why or "relatório rugcheck indisponível")
                return
            _apply_report(snap, facts)
            if _report_blocks(snap, self.settings):
                snap.sell_ok = False
                snap.sell_reason = "sell test falhou"
                return
            if self.settings.goplus_enabled:
                ok, why = self.goplus(snap.mint)
                snap.goplus_ok = ok
                snap.goplus_reason = "" if ok else why
                if not ok:
                    snap.sell_ok = False
                    snap.sell_reason = "sell test falhou"
                    return
            else:
                snap.goplus_ok = True
            if not self.settings.sell_test_enabled:
                snap.sell_ok = True
                snap.sell_reason = ""
                return
            ok, reason = self.sell_quote(snap)
            snap.sell_ok = ok
            snap.sell_reason = reason
        except Exception as exc:
            if self.log:
                self.log.warning("filtro profundo falhou: %s", type(exc).__name__)
            self._close_unchecked(snap, "relatório rugcheck indisponível")

    def goplus(self, mint: str) -> tuple[bool, str]:
        cached = self._cache_get(mint, "goplus")
        if cached is not _MISS:
            return cached
        url = "https://api.gopluslabs.io/api/v1/solana/token_security?contract_addresses=" + urllib.parse.quote(mint)
        try:
            data = self.client.get_json(
                url, max_bytes=80_000, fail_fast=True, timeout=self.settings.report_timeout_sec,
            )
        except Exception:
            result = (False, "goplus indisponível")
            self._cache_put(mint, "goplus", result, 120)
            return result
        result = parse_goplus(data, mint)
        self._cache_put(mint, "goplus", result, 600 if result[0] else 180)
        return result

    def sell_quote(self, snap: Snapshot) -> tuple[bool, str]:
        cached = self._cache_get(snap.mint, "sell")
        if cached is not _MISS:
            return cached
        result = self._sell_quote_live(snap)
        self._cache_put(snap.mint, "sell", result, 600 if result[0] else 120)
        return result

    def _sell_quote_live(self, snap: Snapshot) -> tuple[bool, str]:
        if snap.decimals is None or snap.price is None or snap.price <= 0:
            return False, "sell test falhou"
        try:
            raw = int(self.settings.sell_test_usd / snap.price * (10 ** int(snap.decimals)))
        except (OverflowError, ValueError):
            return False, "sell test falhou"
        if raw < 1 or raw > 10 ** 24:
            return False, "sell test falhou"
        url = sell_quote_url(snap.mint, raw)
        self._jupiter_wait()
        try:
            data = self.client.get_json(
                url, max_bytes=100_000, fail_fast=True,
                timeout=self.settings.sell_test_timeout_sec,
            )
        except Exception:
            return False, "sell test falhou"
        return parse_sell_quote(data, self.settings.sell_test_max_impact_pct)

    def _summary(self, mint: str):
        cached = self._cache_get(mint, "summary")
        if cached is not _MISS:
            return cached
        data = self._get(
            RUGCHECK.format(mint), max_bytes=200_000, fail_fast=True,
            timeout=self.settings.report_timeout_sec,
        )
        if not isinstance(data, dict):
            data = None
        self._cache_put(mint, "summary", data, 120 if data is None else 600)
        return data

    def _report(self, mint: str) -> tuple["ReportFacts | None", str]:
        cached = self._cache_get(mint, "report")
        if cached is not _MISS:
            return cached
        try:
            data = self.client.get_json(
                RUGCHECK_REPORT.format(mint),
                max_bytes=self.settings.rugcheck_max_bytes,
                fail_fast=True,
                timeout=self.settings.report_timeout_sec,
            )
        except HttpStatus as exc:
            why = "relatório rugcheck grande demais" if "grande" in (exc.detail or "") else "relatório rugcheck indisponível"
            result = (None, why)
            self._cache_put(mint, "report", result, 180)
            return result
        except Exception:
            result = (None, "relatório rugcheck indisponível")
            self._cache_put(mint, "report", result, 120)
            return result
        facts = parse_report(data)
        why = "" if facts.ok else (facts.reason or "relatório rugcheck indisponível")
        result = (facts, why)
        self._cache_put(mint, "report", result, 600 if facts.ok else 180)
        return result

    def _jupiter_wait(self) -> None:
        delay = self._jupiter_next - self.monotonic()
        if delay > 0:
            self.sleep(min(delay, self.settings.jupiter_min_interval_sec))
        self._jupiter_next = self.monotonic() + self.settings.jupiter_min_interval_sec

    def _cache_get(self, mint: str, kind: str):
        key = (mint, kind)
        item = self.cache.get(key)
        if item is None:
            return _MISS
        expiry, value = item
        if expiry < self.now():
            self.cache.pop(key, None)
            return _MISS
        self.cache.move_to_end(key)
        return value

    def _cache_put(self, mint: str, kind: str, value, ttl: float) -> None:
        self.cache[(mint, kind)] = (self.now() + ttl, value)
        self.cache.move_to_end((mint, kind))
        while len(self.cache) > 48:
            self.cache.popitem(last=False)

    def _close_unchecked(self, snap: Snapshot, reason: str) -> None:
        snap.report_ok = False
        snap.report_reason = reason
        snap.sell_ok = False
        snap.sell_reason = "sell test falhou"

    def _get(self, url, max_bytes: int = 1_000_000, fail_fast: bool = False, timeout: float | None = None):
        try:
            return self.client.get_json(url, max_bytes=max_bytes, fail_fast=fail_fast, timeout=timeout)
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


def _worth_deep(snap: Snapshot) -> bool:
    """Tokens que as outras estratégias podem querer, mesmo fora do filtro de momentum."""
    dex = (snap.dex_id or "").lower()
    if dex in {"raydium", "pumpswap", "pump-amm", "raydium-clmm"}:
        return True
    age = snap.age_min
    if age is not None and age <= 20 and (snap.buys_m5 or 0) >= 8 and (snap.liquidity_usd or 0) >= 1500:
        return True
    if age is not None and age >= 180 and snap.change_m5 is not None and snap.change_m5 <= -3 and (snap.liquidity_usd or 0) >= 15000:
        return True
    return False


def _deep_rank(snap: Snapshot) -> int:
    dex = (snap.dex_id or "").lower()
    if dex in {"raydium", "pumpswap", "pump-amm", "raydium-clmm"}:
        return 0
    if snap.age_min is not None and snap.age_min <= 20:
        return 1
    return 2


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
        dex_id=str(pair.get("dexId") or "")[:24],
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


@dataclass
class ReportFacts:
    ok: bool
    reason: str = ""
    decimals: int | None = None
    freeze: bool = False
    mint_auth: bool = False
    transfer_fee: bool = False
    permanent_delegate: bool = False
    non_transferable: bool = False
    rugged: bool = False
    insiders: int = 0
    creator_rugged: bool = False


def parse_goplus(data, mint: str) -> tuple[bool, str]:
    if not isinstance(data, dict) or str(data.get("code")) not in {"1", "1.0"}:
        return False, "goplus indisponível"
    result = data.get("result")
    if not isinstance(result, dict):
        return False, "goplus indisponível"
    item = result.get(mint)
    if not isinstance(item, dict):
        for key, value in result.items():
            if str(key).lower() == mint.lower() and isinstance(value, dict):
                item = value
                break
    if not isinstance(item, dict):
        return False, "goplus indisponível"
    if _goplus_on(item.get("mintable")):
        return False, "goplus mintable"
    if _goplus_on(item.get("freezable")):
        return False, "goplus freezable"
    if _goplus_on(item.get("non_transferable")):
        return False, "goplus não transferível"
    fee = item.get("transfer_fee")
    if isinstance(fee, dict):
        for key in ("fee_rate", "pct", "transfer_fee_basis_points", "basis_points", "current_fee_rate"):
            number = finite(fee.get(key))
            if number is not None and number > 0:
                return False, "goplus transfer fee"
    return True, "ok"


def _goplus_on(value) -> bool:
    if isinstance(value, dict):
        return str(value.get("status") or "0") == "1"
    if isinstance(value, str):
        return value == "1"
    return False


def parse_lp_locked(data) -> float | None:
    if not isinstance(data, dict) or "lpLockedPct" not in data:
        return None
    number = finite(data.get("lpLockedPct"))
    if number is None or number < 0 or number > 100:
        return None
    return number


def sell_quote_url(mint: str, amount: int) -> str:
    query = urllib.parse.urlencode({
        "inputMint": mint,
        "outputMint": WSOL,
        "amount": str(int(amount)),
    })
    return JUPITER_ORDER + "?" + query


def parse_sell_quote(data, max_impact_pct: float) -> tuple[bool, str]:
    if not isinstance(data, dict):
        return False, "sell test falhou"
    if data.get("error") or data.get("errorCode"):
        return False, "sell test falhou"
    plan = data.get("routePlan")
    if not isinstance(plan, list) or not plan:
        return False, "sell test falhou"
    out = finite(data.get("outAmount"))
    if out is None or out <= 0:
        return False, "sell test falhou"
    impact = finite(data.get("priceImpactPct"))
    if impact is None:
        return False, "sell test falhou"
    pct = abs(impact) * 100 if abs(impact) <= 1 else abs(impact)
    if pct > max_impact_pct:
        return False, "sell test falhou"
    return True, "ok"


def parse_report(data) -> ReportFacts:
    if not isinstance(data, dict):
        return ReportFacts(False, "relatório rugcheck indisponível")
    insiders = _insiders(data)
    if insiders is None:
        return ReportFacts(False, "cluster indisponível")
    decimals = _decimals(data)
    perm, locked = _extensions(data)
    return ReportFacts(
        ok=True,
        decimals=decimals,
        freeze=_authority(data, "freezeAuthority"),
        mint_auth=_authority(data, "mintAuthority"),
        transfer_fee=_transfer_fee(data),
        permanent_delegate=perm,
        non_transferable=locked,
        rugged=data.get("rugged") is True,
        insiders=insiders,
        creator_rugged=_creator_rugged(data),
    )


def _summary_passes(snap: Snapshot, settings) -> bool:
    if not settings.require_rugcheck:
        return True
    if snap.rugcheck_danger is True or snap.rugcheck_score is None or snap.rugcheck_danger is None:
        return False
    return snap.rugcheck_score <= settings.rugcheck_max_score


def _apply_report(snap: Snapshot, facts: ReportFacts) -> None:
    snap.report_ok = True
    snap.report_reason = ""
    snap.decimals = facts.decimals
    snap.freeze = facts.freeze
    snap.mint_auth = facts.mint_auth
    snap.transfer_fee = facts.transfer_fee
    snap.permanent_delegate = facts.permanent_delegate
    snap.non_transferable = facts.non_transferable
    snap.rugged = facts.rugged
    snap.insiders = facts.insiders
    snap.creator_rugged = facts.creator_rugged


def _report_blocks(snap: Snapshot, settings) -> bool:
    if settings.min_lp_locked_pct > 0:
        if snap.lp_locked_pct is None or snap.lp_locked_pct < settings.min_lp_locked_pct:
            return True
    if snap.freeze or snap.mint_auth or snap.transfer_fee or snap.permanent_delegate:
        return True
    if snap.non_transferable or snap.rugged or snap.creator_rugged:
        return True
    if snap.insiders is None or snap.insiders > settings.max_insiders:
        return True
    return False


def _authority(data: dict, key: str) -> bool:
    if _authority_on(data.get(key)):
        return True
    token = data.get("token")
    if isinstance(token, dict) and _authority_on(token.get(key)):
        return True
    return False


def _authority_on(value) -> bool:
    if value is None or value is False:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, dict):
        if "address" in value:
            return _authority_on(value.get("address"))
        if "enabled" in value:
            return bool(value.get("enabled"))
        return False
    return bool(value)


def _transfer_fee(data: dict) -> bool:
    fee = data.get("transferFee")
    if fee is None:
        fee = data.get("transfer_fee")
    if fee is None or fee is False:
        return False
    if isinstance(fee, (int, float)) and not isinstance(fee, bool):
        return fee > 0
    if isinstance(fee, dict):
        for key in ("pct", "percent", "fee", "feePercent", "basisPoints", "bps"):
            if key not in fee:
                continue
            number = finite(fee.get(key))
            if number is not None and number > 0:
                return True
        return False
    return bool(fee)


def _extensions(data: dict) -> tuple[bool, bool]:
    ext = data.get("token_extensions")
    if ext is None:
        ext = data.get("tokenExtensions")
    if isinstance(ext, dict):
        return _ext_on(ext.get("permanentDelegate")), _ext_on(ext.get("nonTransferable"))
    if isinstance(ext, list):
        names = {str(item).lower() for item in ext[:40]}
        return "permanentdelegate" in names, "nontransferable" in names
    return False, False


def _ext_on(value) -> bool:
    if value is None or value is False:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, dict):
        if "address" in value or "delegate" in value:
            return _authority_on(value.get("address") or value.get("delegate"))
        return bool(value)
    return bool(value)


def _insiders(data: dict) -> int | None:
    if "graphInsidersDetected" in data:
        number = finite(data.get("graphInsidersDetected"))
        if number is None or number < 0:
            return None
        return int(number)
    networks = data.get("insiderNetworks")
    if isinstance(networks, list):
        return min(len(networks), 10_000)
    return 0


def _creator_rugged(data: dict) -> bool:
    risks = data.get("risks")
    if isinstance(risks, list):
        for risk in risks[:40]:
            if not isinstance(risk, dict):
                continue
            name = str(risk.get("name") or risk.get("description") or "").lower()
            if "creator history of rugged" in name:
                return True
    tokens = data.get("creatorTokens")
    if isinstance(tokens, list):
        for item in tokens[:20]:
            if isinstance(item, dict) and item.get("rugged") is True:
                return True
    elif isinstance(tokens, dict):
        number = finite(tokens.get("rugged") if "rugged" in tokens else tokens.get("ruggedCount"))
        if number is not None and number > 0:
            return True
    return False


def _decimals(data: dict) -> int | None:
    containers = (data.get("token"), data.get("tokenMeta"), data)
    for container in containers:
        if not isinstance(container, dict) or "decimals" not in container:
            continue
        number = finite(container.get("decimals"))
        if number is None:
            continue
        whole = int(number)
        if 0 <= whole <= 12:
            return whole
    return None

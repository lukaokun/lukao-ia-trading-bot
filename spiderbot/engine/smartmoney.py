"""Carteiras públicas da pump.fun e leitura opcional via Helius.

As sementes saíram do leaderboard semanal público, pedido nesta sessão
(GET https://frontend-api-v3.pump.fun/pnl-leaderboard?limit=8&period=weekly
em 2026-12-09). Sem link de convite. HELIUS_API_KEY vazio deixa a estratégia parada.
"""

from __future__ import annotations

import os
import re
from collections import OrderedDict

# rank, endereço, nome público no mesmo pedido.
SEED = (
    ("4UrFSCrGxgoCtCUBAEZq7ZmPK3Pczkxx7PwYnkBMi1KR", "J777Crypto"),
    ("Bmi9zf27MNN5pjCtyv2Y15TDQoYgcbcmPTxvEoQ6UwWs", "Crypto_Keys"),
    ("6hcX7fVMzeRpW3d7XhFsxYw2CuePfgSMmouZxSiNLj1U", "Ataberkkkk"),
    ("9BMzTpSo4URse1oN666pmexhdjpU1vA5p7LtroCFQdLU", "Aurelius"),
    ("2QefNUdC4y6MBMbu7VDPaR8G7bwEaF9g9nfd7GvBkNm2", "LikeTrailLord"),
)
_ADDR = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
_BASE = {"So11111111111111111111111111111111111111112", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"}


def load_wallets(env=None, path: str | None = None) -> list[str]:
    env = os.environ if env is None else env
    found = []
    raw = str(env.get("SPIDERBOT_SMART_WALLETS") or "")
    for part in raw.split(","):
        _add(found, part.strip())
    file_path = path or os.path.join(os.path.dirname(__file__), "pump_leaderboard.txt")
    try:
        with open(file_path, "r", encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        text = ""
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        _add(found, line)
    if not found:
        for addr, _name in SEED:
            _add(found, addr)
    return found[:12]


def _add(found: list[str], addr: str) -> None:
    if addr and _ADDR.fullmatch(addr) and addr not in found:
        found.append(addr)


class SmartMoney:
    def __init__(self, client, settings, wallets, log=None):
        self.client = client
        self.settings = settings
        self.wallets = list(wallets)
        self.log = log
        self.mints = OrderedDict()
        self.cursor = 0
        self.last = 0.0
        self.last_discover = 0.0
        key = str(getattr(settings, "helius_api_key", "") or "")
        self.enabled = bool(key)
        self.key = key
        self.status = "ok" if self.enabled else "sem chave Helius"

    def has(self, mint: str, now: float, window: float = 3600.0) -> bool:
        ts = self.mints.get(mint)
        return ts is not None and now - ts <= window

    def poll(self, now: float) -> None:
        if not self.enabled or not self.wallets:
            self.status = "sem chave Helius"
            return
        if now - self.last < 600:
            return
        self.last = now
        wallet = self.wallets[self.cursor % len(self.wallets)]
        self.cursor += 1
        url = (
            "https://api.helius.xyz/v0/addresses/"
            + wallet
            + "/transactions?limit=15&api-key="
            + self.key
        )
        try:
            data = self.client.get_json(url, max_bytes=200_000, fail_fast=True, timeout=6)
        except Exception as exc:
            self.status = "helius indisponível"
            if self.log:
                self.log.warning("helius: %s", type(exc).__name__)
            return
        self.status = "ok"
        if not isinstance(data, list):
            return
        for tx in data[:15]:
            mint = _buy_mint(tx, wallet)
            if mint:
                self.mints[mint] = now
                self.mints.move_to_end(mint)
        while len(self.mints) > 40:
            self.mints.popitem(last=False)

    def note_price(self, box: dict, mint: str, price: float, now: float) -> None:
        """Guarda o primeiro preço visto. Um 5x pede no máximo uma leitura por hora."""
        if price <= 0 or not self.enabled:
            return
        first = box.get(mint)
        if first is None:
            if len(box) >= 80:
                box.pop(next(iter(box)))
            box[mint] = price
            return
        if price < first * 5 or now - self.last_discover < 3600:
            return
        self.last_discover = now
        url = (
            "https://api.helius.xyz/v0/addresses/"
            + mint
            + "/transactions?limit=20&api-key="
            + self.key
        )
        try:
            data = self.client.get_json(url, max_bytes=200_000, fail_fast=True, timeout=6)
        except Exception:
            return
        if not isinstance(data, list):
            return
        buyers = []
        for tx in data[:20]:
            if not isinstance(tx, dict):
                continue
            for transfer in (tx.get("tokenTransfers") or [])[:8]:
                if not isinstance(transfer, dict):
                    continue
                if transfer.get("mint") != mint:
                    continue
                dest = str(transfer.get("toUserAccount") or "")
                if _ADDR.fullmatch(dest) and dest not in self.wallets and dest not in buyers:
                    buyers.append(dest)
        return buyers[:5]


def _buy_mint(tx, wallet: str) -> str:
    if not isinstance(tx, dict):
        return ""
    source = str(tx.get("source") or "").upper()
    kind = str(tx.get("type") or "").upper()
    if kind not in {"SWAP", "TRANSFER"} and "PUMP" not in source:
        return ""
    if "PUMP" not in source and "PUMP" not in str(tx.get("description") or "").upper() and kind != "SWAP":
        return ""
    for transfer in (tx.get("tokenTransfers") or [])[:8]:
        if not isinstance(transfer, dict):
            continue
        mint = str(transfer.get("mint") or "")
        if mint in _BASE or not _ADDR.fullmatch(mint):
            continue
        if str(transfer.get("toUserAccount") or "") == wallet:
            return mint
    return ""

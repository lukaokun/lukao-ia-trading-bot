"""Filtros da fase 1 com respostas gravadas. Sem rede."""

from __future__ import annotations

from pathlib import Path

import unittest

from engine.config import Settings, load_settings
from engine.http_client import HttpStatus, _read_limited
from engine.market import (
    Market,
    WSOL,
    parse_lp_locked,
    parse_report,
    parse_sell_quote,
    sell_quote_url,
)
from engine.sample import good_snapshot
from engine.state import BotState, _reason_bucket
from engine.strategy import MemecoinMomentum

MINT = "ArhqeTyMZxUw5PRbLj88ZHLZgCtdRaMscNABRWY1pump"
NOW = 1_796_771_802.0


def _summary(**extra):
    data = {
        "score_normalised": 10,
        "lpLockedPct": 95,
        "risks": [{"name": "baixo", "level": "warn"}],
    }
    data.update(extra)
    return data


def _report(**extra):
    data = {
        "freezeAuthority": None,
        "mintAuthority": None,
        "rugged": False,
        "graphInsidersDetected": 0,
        "token": {"decimals": 6},
        "risks": [],
        "token_extensions": {},
    }
    data.update(extra)
    return data


def _quote(**extra):
    data = {
        "outAmount": "1000000",
        "priceImpactPct": "0.01",
        "routePlan": [{"swapInfo": {"label": "Raydium"}}],
    }
    data.update(extra)
    return data


def _pair():
    return {
        "chainId": "solana",
        "pairAddress": "pair111111111111111111111111111111111111111",
        "baseToken": {"address": MINT, "symbol": "SAFE"},
        "priceUsd": "1",
        "liquidity": {"usd": 50000},
        "marketCap": 200000,
        "volume": {"h1": 25000, "m5": 2000},
        "txns": {"h1": {"buys": 90, "sells": 40}, "m5": {"buys": 30, "sells": 12}},
        "priceChange": {"m5": 4, "h1": 15},
        "pairCreatedAt": int((NOW - 40 * 60) * 1000),
    }


class FakeClient:
    def __init__(self, routes):
        self.routes = routes
        self.urls = []
        self.limits = []

    def get_json(self, url, max_bytes=1_000_000, timeout=None, fail_fast=False):
        self.urls.append(url)
        self.limits.append(max_bytes)
        if "gopluslabs" in url:
            mint = url.split("contract_addresses=")[-1].split("&")[0]
            return {"code": 1, "message": "OK", "result": {mint: {
                "mintable": {"status": "0"}, "freezable": {"status": "0"},
                "non_transferable": "0", "transfer_fee": {},
            }}}
        for key, value in self.routes.items():
            if key in url:
                if isinstance(value, Exception):
                    raise value
                return value
        raise HttpStatus(404, "sem rota de teste")


def _market(routes, **settings):
    clock = [0.0]

    def sleep(seconds):
        clock[0] += seconds

    client = FakeClient(routes)
    market = Market(
        client,
        Settings(**settings),
        now=lambda: NOW,
        sleep=sleep,
        monotonic=lambda: clock[0],
    )
    market.client_clock = clock
    return market, client


def _armed(**overrides):
    snap = good_snapshot()
    snap.checked = True
    snap.lp_locked_pct = 100
    snap.report_ok = True
    snap.insiders = 0
    snap.sell_ok = True
    snap.goplus_ok = True
    snap.decimals = 6
    for key, value in overrides.items():
        setattr(snap, key, value)
    return snap


class ParseTests(unittest.TestCase):
    def test_lp_e_relatorio_limpo(self):
        self.assertEqual(parse_lp_locked(_summary()), 95)
        self.assertIsNone(parse_lp_locked({"score_normalised": 1, "risks": []}))
        facts = parse_report(_report())
        self.assertTrue(facts.ok)
        self.assertEqual(facts.decimals, 6)
        self.assertEqual(facts.insiders, 0)
        self.assertFalse(facts.freeze)

    def test_autoridades_taxa_extensao_e_rug(self):
        self.assertTrue(parse_report(_report(freezeAuthority="Auth111")).freeze)
        self.assertTrue(parse_report(_report(token={"decimals": 6, "mintAuthority": "Mint111"})).mint_auth)
        self.assertTrue(parse_report(_report(transferFee={"pct": 2})).transfer_fee)
        self.assertFalse(parse_report(_report(transferFee={"pct": 0})).transfer_fee)
        facts = parse_report(_report(token_extensions={"permanentDelegate": {"address": "Del111"}}))
        self.assertTrue(facts.permanent_delegate)
        facts = parse_report(_report(token_extensions={"nonTransferable": True}))
        self.assertTrue(facts.non_transferable)
        self.assertTrue(parse_report(_report(rugged=True)).rugged)

    def test_cluster_e_criador(self):
        self.assertEqual(parse_report(_report(graphInsidersDetected=4)).insiders, 4)
        sem_contagem = _report(insiderNetworks=[{}, {}])
        sem_contagem.pop("graphInsidersDetected")
        self.assertEqual(parse_report(sem_contagem).insiders, 2)
        self.assertFalse(parse_report(_report(graphInsidersDetected="x")).ok)
        facts = parse_report(_report(risks=[{"name": "Creator history of rugged tokens", "level": "danger"}]))
        self.assertTrue(facts.creator_rugged)
        facts = parse_report(_report(creatorTokens=[{"mint": "a", "rugged": True}, {"mint": "b", "rugged": False}]))
        self.assertTrue(facts.creator_rugged)

    def test_cotacao_sem_taker(self):
        url = sell_quote_url(MINT, 1_000_000)
        self.assertIn("api.jup.ag/swap/v2/order", url)
        self.assertIn("outputMint=" + WSOL, url)
        self.assertIn("amount=1000000", url)
        self.assertNotIn("taker", url)
        self.assertTrue(parse_sell_quote(_quote(), 15)[0])
        self.assertFalse(parse_sell_quote(_quote(routePlan=[]), 15)[0])
        self.assertFalse(parse_sell_quote(_quote(priceImpactPct="0.20"), 15)[0])
        self.assertEqual(parse_sell_quote({"error": "No routes found"}, 15)[1], "sell test falhou")

    def test_leitura_aborta_acima_do_limite(self):
        class Body:
            def __init__(self):
                self.left = b"x" * 1000
                self.asked = 0

            def read(self, n):
                self.asked += n
                chunk = self.left[:n]
                self.left = self.left[n:]
                return chunk

        body = Body()
        self.assertIsNone(_read_limited(body, 100))
        self.assertLess(body.asked, 1000)


class StrategyFilterTests(unittest.TestCase):
    def setUp(self):
        self.strategy = MemecoinMomentum()
        self.settings = Settings()

    def test_candidato_checado_ainda_aprova(self):
        signal = self.strategy.evaluate(_armed(), self.settings)
        self.assertTrue(signal.approved)

    def test_motivos_de_kill(self):
        cases = [
            (_armed(lp_locked_pct=10), "lp lock"),
            (_armed(lp_locked_pct=None), "lp lock ausente"),
            (_armed(report_ok=False, report_reason="relatório rugcheck grande demais"), "grande demais"),
            (_armed(freeze=True), "freeze authority"),
            (_armed(mint_auth=True), "mint authority"),
            (_armed(transfer_fee=True), "transfer fee"),
            (_armed(permanent_delegate=True), "permanent delegate"),
            (_armed(non_transferable=True), "não transferível"),
            (_armed(rugged=True), "rugged"),
            (_armed(insiders=3), "cluster"),
            (_armed(creator_rugged=True), "criador"),
            (_armed(sell_ok=False, sell_reason="sell test falhou"), "sell test falhou"),
        ]
        for snap, text in cases:
            signal = self.strategy.evaluate(snap, self.settings)
            self.assertFalse(signal.approved, text)
            self.assertIn(text, signal.reason)

    def test_backtest_sem_checagem_profunda_nao_muda(self):
        signal = self.strategy.evaluate(good_snapshot(), self.settings)
        self.assertTrue(signal.approved)

    def test_baldes_novos_no_placar(self):
        state = BotState(100)
        for reason in (
            "sell test falhou",
            "lp lock 10% abaixo de 80%",
            "cluster de insiders 4 acima de 0",
            "histórico do criador com rugs",
        ):
            state.add_signal({"approved": False, "reason": reason})
        names = [item["name"] for item in state.desk_public()["reasons"]]
        for label in ("sell", "lp", "cluster", "dev"):
            self.assertIn(label, names)
        self.assertEqual(_reason_bucket("token marcado rugged"), "rugged")
        self.assertEqual(_reason_bucket("freeze authority ativa"), "freeze")


class ScanTests(unittest.TestCase):
    def _routes(self, **report):
        return {
            "token-profiles": [{"chainId": "solana", "tokenAddress": MINT}],
            "tokens/v1": [_pair()],
            "report/summary": _summary(),
            "/report": _report(**report),
            "api.jup.ag": _quote(),
        }

    def test_so_cota_quem_passou_e_respeita_jupiter(self):
        market, client = _market(self._routes())
        rows = market.scan()
        self.assertEqual(len(rows), 1)
        snap, deferred = rows[0]
        self.assertIsNone(deferred)
        self.assertTrue(snap.sell_ok)
        self.assertTrue(snap.checked)
        jupiter = [url for url in client.urls if "api.jup.ag" in url]
        self.assertEqual(len(jupiter), 1)
        self.assertNotIn("taker", jupiter[0])
        self.assertIn("amount=1000000", jupiter[0])
        self.assertIn(300_000, client.limits)
        signal = MemecoinMomentum().evaluate(snap, market.settings)
        self.assertTrue(signal.approved)
        before = len(client.urls)
        market.enrich(snap)
        self.assertEqual(len(client.urls), before)

    def test_filtro_barato_nao_pede_jupiter_nem_relatorio(self):
        pair = _pair()
        pair["liquidity"] = None
        market, client = _market({
            "token-profiles": [{"chainId": "solana", "tokenAddress": MINT}],
            "tokens/v1": [pair],
        })
        rows = market.scan()
        self.assertEqual(len(rows), 1)
        self.assertFalse(any("jup.ag" in url or url.endswith("/report") for url in client.urls))

    def test_falha_de_api_nao_sobe_e_nao_compra(self):
        market, _client = _market({
            "token-profiles": [{"chainId": "solana", "tokenAddress": MINT}],
            "tokens/v1": [_pair()],
            "report/summary": _summary(),
            "/report": HttpStatus(0, "timeout"),
        })
        rows = market.scan()
        snap, deferred = rows[0]
        self.assertIsNone(deferred)
        signal = MemecoinMomentum().evaluate(snap, market.settings)
        self.assertFalse(signal.approved)
        self.assertIn("indisponível", signal.reason)

    def test_relatorio_grande_e_cluster_e_pausa_jupiter(self):
        market, client = _market(self._routes())
        client.routes["/report"] = HttpStatus(200, "resposta grande demais")
        snap = good_snapshot(mint=MINT, symbol="SAFE")
        market.enrich(snap)
        signal = MemecoinMomentum().evaluate(snap, market.settings)
        self.assertIn("grande demais", signal.reason)
        self.assertFalse(any("jup.ag" in url for url in client.urls))

        market, client = _market(self._routes(graphInsidersDetected=4))
        snap = good_snapshot(mint=MINT, symbol="SAFE", price=1)
        # novo relógio, cache vazio
        rows_snap = good_snapshot(mint=MINT, symbol="SAFE")
        market.enrich(rows_snap)
        signal = MemecoinMomentum().evaluate(rows_snap, market.settings)
        self.assertIn("cluster", signal.reason)
        self.assertFalse(any("jup.ag" in url for url in client.urls))

    def test_intervalo_minimo_do_jupiter(self):
        market, client = _market(self._routes())
        first = good_snapshot(mint=MINT, decimals=6, price=1)
        second = good_snapshot(
            mint="SoMany111111111111111111111111111111111111",
            decimals=6, price=1,
        )
        market.sell_quote(first)
        market.sell_quote(second)
        self.assertGreaterEqual(market.client_clock[0], 2.0)
        self.assertEqual(sum("jup.ag" in url for url in client.urls), 2)


class ConfigAndPanelTests(unittest.TestCase):
    def test_env_e_teto_de_bytes(self):
        settings = load_settings(env={
            "SPIDERBOT_SELL_TEST": "0",
            "SPIDERBOT_MIN_LP_LOCKED_PCT": "90",
            "SPIDERBOT_MAX_INSIDERS": "2",
            "SPIDERBOT_RUGCHECK_MAX_BYTES": "300000",
        })
        self.assertFalse(settings.sell_test_enabled)
        self.assertEqual(settings.min_lp_locked_pct, 90)
        self.assertEqual(settings.max_insiders, 2)
        with self.assertRaises(ValueError):
            load_settings(env={"SPIDERBOT_JUPITER_MIN_INTERVAL": "0.2"})
        with self.assertRaises(ValueError):
            load_settings(env={"SPIDERBOT_RUGCHECK_MAX_BYTES": "900000"})

    def test_painel_segue_a_spec(self):
        html = (Path(__file__).resolve().parent / "engine" / "dashboard.html").read_text(encoding="utf-8")
        for name in ("Scanner", "Analista", "Executor", "Risco", "Laboratório", "SIMULAÇÃO (PAPER)", "/api/estado"):
            self.assertIn(name, html)
        self.assertIn("fonts.googleapis", html)
        self.assertIn("ui-monospace", html)
        self.assertNotIn("three", html.lower())
        self.assertLess(len(html.encode("utf-8")), 100_000)

"""Testes do motor leve. Não usam rede nem dinheiro real."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from engine.backtest import load_csv, run_backtest
from engine.broker import PaperBroker
from engine.config import Settings, load_settings, paper_only
from engine.http_client import HttpClient, HttpStatus
from engine.logutil import RingLog
from engine.market import parse_pair, parse_rugcheck
from engine.models import Position
from engine.risk import RiskEngine
from engine.runner import Runner
from engine.sample import build_sample_bars, good_snapshot
from engine.server import App, serve
from engine.state import BotState, load_state, save_state
from engine.strategy import MemecoinMomentum


class ConfigTests(unittest.TestCase):
    def test_padrao_e_paper(self):
        settings = load_settings(env={})
        self.assertEqual(settings.mode, "paper")
        self.assertFalse(settings.live_trading_enabled)
        self.assertEqual(settings.host, "127.0.0.1")
        paper_only(settings)

    def test_live_recusado(self):
        settings = load_settings(env={"SPIDERBOT_MODE": "live", "SPIDERBOT_LIVE_TRADING": "false"})
        with self.assertRaises(RuntimeError):
            paper_only(settings)

    def test_flag_live_recusada(self):
        settings = load_settings(env={"SPIDERBOT_LIVE_TRADING": "true"})
        self.assertTrue(settings.live_trading_enabled)
        with self.assertRaises(RuntimeError):
            paper_only(settings)

    def test_senha_nao_vem_do_arquivo(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text(json.dumps({
                "mode": "paper",
                "dashboard_password": "nao-deve-entrar",
                "max_position_usd": 4,
            }), encoding="utf-8")
            settings = load_settings(env={}, config_path=str(path))
            self.assertEqual(settings.dashboard_password, "")
            self.assertEqual(settings.max_position_usd, 4)

    def test_env_por_cima_do_arquivo(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text('{"initial_cash_usd": 50}', encoding="utf-8")
            settings = load_settings(
                env={"SPIDERBOT_INITIAL_CASH": "80", "SPIDERBOT_DASHBOARD_PASSWORD": "segredo"},
                config_path=str(path),
            )
            self.assertEqual(settings.initial_cash_usd, 80)
            self.assertEqual(settings.dashboard_password, "segredo")

    def test_repr_nao_mostra_senha(self):
        settings = load_settings(env={"SPIDERBOT_DASHBOARD_PASSWORD": "super-secreta"})
        self.assertNotIn("super-secreta", repr(settings))

    def test_intervalo_curto_recusado(self):
        with self.assertRaises(ValueError):
            load_settings(env={"SPIDERBOT_SCAN_INTERVAL": "1"})


class StrategyTests(unittest.TestCase):
    def setUp(self):
        self.strategy = MemecoinMomentum()
        self.settings = Settings()

    def test_token_saudavel_aprovado(self):
        signal = self.strategy.evaluate(good_snapshot(), self.settings)
        self.assertTrue(signal.approved)
        self.assertGreaterEqual(signal.score, self.settings.min_score)

    def test_pump_rejeitado(self):
        signal = self.strategy.evaluate(good_snapshot(change_m5=80), self.settings)
        self.assertFalse(signal.approved)
        self.assertIn("5 min", signal.reason)

    def test_rugcheck_ausente_nao_compra(self):
        signal = self.strategy.evaluate(
            good_snapshot(rugcheck_score=None, rugcheck_danger=None), self.settings,
        )
        self.assertFalse(signal.approved)

    def test_perigo_rejeitado(self):
        signal = self.strategy.evaluate(good_snapshot(rugcheck_danger=True, rugcheck_score=1), self.settings)
        self.assertFalse(signal.approved)

    def test_liquidez_ausente_rejeitada(self):
        signal = self.strategy.evaluate(good_snapshot(liquidity_usd=None), self.settings)
        self.assertFalse(signal.approved)


class RiskTests(unittest.TestCase):
    def test_tamanho_respeita_teto_e_liquidez(self):
        risk = RiskEngine()
        settings = Settings()
        size, why = risk.size_usd(100, 100, 50_000, 0, 0, settings)
        self.assertEqual(why, "ok")
        self.assertLessEqual(size, settings.max_position_usd)
        self.assertLessEqual(size, 50_000 * settings.max_impact_pct / 100)

    def test_liquidez_curta_bloqueia(self):
        size, why = RiskEngine().size_usd(100, 100, 50, 0, 0, Settings())
        self.assertEqual(size, 0)
        self.assertTrue(why)

    def test_stop_e_alvo(self):
        risk = RiskEngine()
        settings = Settings()
        pos = Position("m", "T", 1, 1.0, 0, 5, 50_000, 1.0, 1.0)
        reason, _ = risk.exit_reason(pos, 0.87, 50_000, 10, settings)
        self.assertEqual(reason, "stop_loss")
        reason, _ = risk.exit_reason(pos, 1.40, 50_000, 10, settings)
        self.assertEqual(reason, "take_profit")

    def test_drawdown_aciona_trava(self):
        risk = RiskEngine()
        self.assertTrue(risk.kill_triggered(79, 100, Settings(max_drawdown_pct=20)))
        self.assertFalse(risk.kill_triggered(90, 100, Settings(max_drawdown_pct=20)))

    def test_rug_de_liquidez(self):
        pos = Position("m", "T", 1, 1.0, 0, 5, 50_000, 1.0, 1.0)
        reason, _ = RiskEngine().exit_reason(pos, 1.0, 10_000, 10, Settings())
        self.assertEqual(reason, "rug_liquidez")


class BacktestTests(unittest.TestCase):
    def test_amostra_tem_custos_e_metricas(self):
        result = run_backtest(build_sample_bars(), Settings())
        summary = result["summary"]
        self.assertEqual(summary["mode"], "paper_backtest")
        self.assertGreaterEqual(summary["trades"], 2)
        self.assertEqual(summary["wins"], 1)
        self.assertEqual(summary["losses"], 1)
        self.assertIsNotNone(summary["win_rate_pct"])
        self.assertIsNotNone(summary["sharpe_annualized"])
        self.assertGreater(summary["max_drawdown_pct"], 0)
        self.assertTrue(summary["fees_and_slippage_included"])
        sells = [item for item in result["trades"] if item["side"] == "sell"]
        reasons = {item["reason"] for item in sells}
        self.assertIn("take_profit", reasons)
        self.assertIn("stop_loss", reasons)

    def test_uma_barra_nao_entra(self):
        result = run_backtest([good_snapshot()], Settings())
        self.assertEqual(result["summary"]["trades"], 0)

    def test_fill_nao_usa_o_preco_do_sinal(self):
        result = run_backtest(build_sample_bars(), Settings())
        buys = [item for item in result["trades"] if item["side"] == "buy" and item["symbol"] == "PUMP"]
        self.assertEqual(len(buys), 1)
        self.assertGreater(buys[0]["price"], 1.02)

    def test_csv_e_recusa_nan(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bars.csv"
            path.write_text(
                "timestamp,mint,symbol,price_usd,liquidity_usd,fdv_usd,volume_h1,volume_m5,"
                "buys_h1,sells_h1,buys_m5,sells_m5,change_m5,change_h1,age_min,"
                "rugcheck_score,rugcheck_danger\n"
                "1700000000,Mint111111111111111111111111111111111111,AAA,1,50000,200000,"
                "25000,2000,90,40,30,12,4,15,40,12,false\n"
                "1700000300,Mint111111111111111111111111111111111111,AAA,1.08,50000,200000,"
                "25000,2000,90,40,30,12,4,15,45,12,false\n"
                "1700000600,Mint111111111111111111111111111111111111,AAA,1.6,50000,200000,"
                "25000,2000,90,40,30,12,4,15,50,12,false\n",
                encoding="utf-8",
            )
            bars = load_csv(path)
            self.assertEqual(len(bars), 3)
            result = run_backtest(bars, Settings())
            self.assertGreaterEqual(result["summary"]["trades"], 1)
        with self.assertRaises(ValueError):
            run_backtest(build_sample_bars(), Settings(initial_cash_usd=float("nan")))


class HttpTests(unittest.TestCase):
    def test_retenta_429_e_respeita_intervalo(self):
        now = [0.0]
        slept = []

        def sleep(seconds):
            slept.append(seconds)
            now[0] += seconds

        calls = {"n": 0}

        def opener(url, timeout):
            calls["n"] += 1
            if calls["n"] == 1:
                return 429, {"Retry-After": "0.2"}, b""
            return 200, {}, b'{"ok": 1}'

        client = HttpClient(
            Settings(http_retries=3, min_request_interval_sec=0.5),
            opener=opener, sleep=sleep, monotonic=lambda: now[0], rng=lambda: 0,
        )
        self.assertEqual(client.get_json("https://api.dexscreener.com/x"), {"ok": 1})
        self.assertEqual(calls["n"], 2)
        self.assertTrue(any(item >= 0.2 for item in slept))

    def test_404_nao_repete(self):
        calls = {"n": 0}

        def opener(url, timeout):
            calls["n"] += 1
            return 404, {}, b""

        client = HttpClient(Settings(), opener=opener, sleep=lambda s: None, monotonic=lambda: 0, rng=lambda: 0)
        with self.assertRaises(HttpStatus):
            client.get_json("https://api.dexscreener.com/x")
        self.assertEqual(calls["n"], 1)


class MarketParseTests(unittest.TestCase):
    def test_par_real_sem_liquidez(self):
        pair = {
            "chainId": "solana", "dexId": "pumpfun",
            "pairAddress": "9Vswu75Nza6uC1JgAfVXrqZH5e3yD9NCNpfS7dLRs9dp",
            "baseToken": {"address": "ArhqeTyMZxUw5PRbLj88ZHLZgCtdRaMscNABRWY1pump", "symbol": "ESSKETITTT"},
            "priceUsd": "0.000009022", "liquidity": None, "fdv": 9022.82, "marketCap": 9022.82,
            "volume": {"h1": 50515.9, "m5": 4522.44},
            "txns": {"m5": {"buys": 114, "sells": 59}, "h1": {"buys": 906, "sells": 620}},
            "priceChange": {"m5": 23.4, "h1": 403},
            "pairCreatedAt": 1796771702000,
        }
        snap = parse_pair(pair, 1796771802)
        self.assertIsNotNone(snap)
        self.assertIsNone(snap.liquidity_usd)
        self.assertFalse(MemecoinMomentum().evaluate(snap, Settings()).approved)

    def test_score_bruto_nao_e_normalizado(self):
        score, danger = parse_rugcheck({"score": 8000, "risks": []})
        self.assertIsNone(score)
        self.assertFalse(danger)
        score, danger = parse_rugcheck({
            "score_normalised": 10,
            "risks": [{"name": "x", "level": "danger"}],
        })
        self.assertEqual(score, 10)
        self.assertTrue(danger)


class StateTests(unittest.TestCase):
    def test_listas_tem_teto(self):
        state = BotState(100)
        for index in range(150):
            state.add_trade({"mint": "m", "side": "buy", "ts": index})
            state.add_signal({"mint": "m", "ts": index})
        self.assertEqual(len(state.trades), 100)
        self.assertLessEqual(len(state.signals), 40)
        with tempfile.TemporaryDirectory() as folder:
            save_state(folder, state)
            loaded = load_state(folder, 100)
            self.assertEqual(len(loaded.trades), 100)
            self.assertEqual(loaded.cash, 100)

    def test_placar_conta_so_o_que_aconteceu(self):
        state = BotState(100)
        state.add_signal({"symbol": "AAA", "approved": False, "reason": "liquidez baixa"})
        state.add_signal({"symbol": "BBB", "approved": False, "reason": "RugCheck danger"})
        state.add_signal({"symbol": "CCC", "approved": True, "reason": "aprovado 80/100"})
        state.add_trade({"side": "buy", "symbol": "CCC", "pnl_usd": None})
        state.add_trade({"side": "sell", "symbol": "CCC", "pnl_usd": 1.5})
        state.add_trade({"side": "sell", "symbol": "DDD", "pnl_usd": -0.4})
        desk = state.desk_public()
        self.assertEqual(desk["seen"], 3)
        self.assertEqual(desk["kills"], 2)
        self.assertEqual(desk["fills"], 1)
        self.assertEqual(desk["wins"], 1)
        self.assertEqual(desk["losses"], 1)
        names = [item["name"] for item in desk["reasons"]]
        self.assertIn("liquidez", names)
        self.assertIn("rugcheck", names)


class RunnerTests(unittest.TestCase):
    def test_kill_fecha_posicao_sem_rede(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = Settings(data_dir=folder, enable_scan=False)
            state = BotState(100)
            snap = good_snapshot(ts=1_700_000_000)
            pos, trade = PaperBroker().open(snap, 5, settings)
            state.cash -= trade["notional_usd"]
            state.positions[pos.mint] = pos
            runner = Runner(settings, state, _Market(), RingLog())
            runner.log = _Logger()
            runner.request_kill()
            self.assertTrue(state.kill)
            self.assertEqual(state.positions, {})
            self.assertTrue(any(item["side"] == "sell" for item in state.trades))


class _Logger:
    def info(self, *args, **kwargs):
        return None

    def warning(self, *args, **kwargs):
        return None


class _Market:
    def scan(self):
        return []

    def quotes(self, mints):
        return {}


class ServerTests(unittest.TestCase):
    def test_painel_exige_senha_e_health_nao(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = Settings(
                data_dir=folder, dashboard_password="senha-teste", enable_scan=False,
                host="127.0.0.1", port=0,
            )
            runner = Runner(settings, BotState(100), _Market(), _Logger())
            app = App(settings, runner, RingLog(), _Logger())
            result = asyncio.run(self._flow(app))
            self.assertEqual(result["health"], 200)
            self.assertIn(b'"mode":"paper"', result["health_body"])
            self.assertEqual(result["anon"], 401)
            self.assertEqual(result["bad_login"], 401)
            self.assertEqual(result["login"], 200)
            self.assertIn("pausado", result["state_text"])
            self.assertEqual(result["ws"], 101)
            self.assertIn("SpiderBot", result["html"])
            self.assertLess(len(result["html"].encode("utf-8")), 100_000)
            self.assertNotIn("three", result["html"].lower())

    async def _flow(self, app):
        server = await serve(app, "127.0.0.1", 0, start_loop=False)
        port = server.sockets[0].getsockname()[1]
        try:
            health = await _request(port, "GET", "/health")
            anon = await _request(port, "GET", "/api/state")
            bad = await _request(port, "POST", "/api/login", {"password": "errada"})
            good = await _request(port, "POST", "/api/login", {"password": "senha-teste"})
            cookie = _cookie(good["headers"])
            state = await _request(port, "POST", "/api/control", {"op": "pause"}, cookie=cookie)
            page = await _request(port, "GET", "/")
            ws = await _ws_status(port, cookie)
            return {
                "health": health["status"], "health_body": health["body"],
                "anon": anon["status"], "bad_login": bad["status"], "login": good["status"],
                "state_text": state["body"].decode(), "ws": ws, "html": page["body"].decode(),
            }
        finally:
            server.close()
            await server.wait_closed()


async def _request(port, method, path, payload=None, cookie=None):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    body = b"" if payload is None else json.dumps(payload).encode()
    headers = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1", "Connection: close"]
    if payload is not None:
        headers.append("Content-Type: application/json")
        headers.append(f"Content-Length: {len(body)}")
    if cookie:
        headers.append(f"Cookie: {cookie}")
    writer.write(("\r\n".join(headers) + "\r\n\r\n").encode() + body)
    await writer.drain()
    raw = await reader.read()
    writer.close()
    head, _, rest = raw.partition(b"\r\n\r\n")
    status = int(head.split()[1])
    return {"status": status, "headers": head.decode("iso-8859-1", "replace"), "body": rest}


def _cookie(headers: str) -> str:
    for line in headers.split("\r\n"):
        if line.lower().startswith("set-cookie:"):
            return line.split(":", 1)[1].split(";", 1)[0].strip()
    raise AssertionError("sem cookie")


async def _ws_status(port, cookie):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    key = base64.b64encode(os.urandom(16)).decode()
    writer.write((
        "GET /ws HTTP/1.1\r\n"
        "Host: 127.0.0.1\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        f"Cookie: {cookie}\r\n"
        "Sec-WebSocket-Version: 13\r\n\r\n"
    ).encode())
    await writer.drain()
    data = b""
    while b"\r\n\r\n" not in data:
        data += await reader.read(1024)
    head, rest = data.split(b"\r\n\r\n", 1)
    status = int(head.split()[1])
    accept = ""
    for line in head.decode().split("\r\n"):
        if line.lower().startswith("sec-websocket-accept:"):
            accept = line.split(":", 1)[1].strip()
    expected = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
    if accept != expected:
        raise AssertionError("accept errado")
    writer.close()
    return status


if __name__ == "__main__":
    unittest.main()

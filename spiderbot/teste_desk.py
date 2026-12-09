"""Cadeia dos agentes, /api/estado e fecho paper com CSRF. Sem rede."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest

from engine.broker import PaperBroker
from engine.config import Settings
from engine.desktrace import parse_majors
from engine.logutil import RingLog
from engine.runner import Runner
from engine.sample import good_snapshot
from engine.server import App, serve
from engine.state import BotState, load_state, save_state


def _armed(**overrides):
    snap = good_snapshot()
    snap.checked = True
    snap.lp_locked_pct = 100
    snap.report_ok = True
    snap.insiders = 0
    snap.sell_ok = True
    snap.goplus_ok = True
    for key, value in overrides.items():
        setattr(snap, key, value)
    return snap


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


class ChainTests(unittest.TestCase):
    def _runner(self, folder):
        settings = Settings(data_dir=folder, enable_scan=False)
        return Runner(settings, BotState(100), _Market(), _Logger())

    def test_filtro_barato_para_no_analista(self):
        with tempfile.TemporaryDirectory() as folder:
            runner = self._runner(folder)
            snap = _armed(liquidity_usd=10)
            runner._apply_scan([(snap, None)], 1_000)
            self.assertEqual(runner.state.positions, {})
            chain = runner.state.chains[-1]
            self.assertEqual(chain["outcome"], "kill")
            names = [step["agent"] for step in chain["steps"]]
            self.assertIn("scanner", names)
            self.assertIn("analista", names)
            self.assertNotIn("executor", names)
            self.assertEqual(runner.state.agents["analista"]["verb"], "kill")

    def test_btc_corta_o_tamanho_a_metade(self):
        with tempfile.TemporaryDirectory() as folder:
            runner = self._runner(folder)
            runner.majors = {"BTC": {"usd": 100, "h1": 3.0, "h24": 1.0}}
            runner._apply_scan([(_armed(), None)], 1_000)
            self.assertEqual(len(runner.state.positions), 1)
            cost = next(iter(runner.state.positions.values())).cost_usd
            self.assertAlmostEqual(cost, 2.5, places=2)
            text = " ".join(step["text"] for step in runner.state.chains[-1]["steps"])
            self.assertIn("reduz a metade", text)
            self.assertEqual(runner.state.chains[-1]["outcome"], "fill")

    def test_sem_btc_nao_inventa_corte(self):
        with tempfile.TemporaryDirectory() as folder:
            runner = self._runner(folder)
            runner._apply_scan([(_armed(), None)], 1_000)
            cost = next(iter(runner.state.positions.values())).cost_usd
            self.assertAlmostEqual(cost, 5.0, places=2)
            text = " ".join(step["text"] for step in runner.state.chains[-1]["steps"])
            self.assertIn("sem cotação BTC 1h", text)

    def test_estado_e_pequeno_e_nao_inventa_holders(self):
        with tempfile.TemporaryDirectory() as folder:
            runner = self._runner(folder)
            data = runner.estado()
            self.assertIsNone(data["holders"])
            self.assertIsNone(data["focus"]["holders"])
            self.assertEqual([row["name"] for row in data["agents"]], ["Scanner", "Analista", "Executor", "Risco", "Laboratório"])
            raw = json.dumps(data).encode()
            self.assertLess(len(raw), 20_000)

    def test_estado_sobrevive_gravacao(self):
        with tempfile.TemporaryDirectory() as folder:
            runner = self._runner(folder)
            runner._apply_scan([(_armed(liquidity_usd=10), None)], 1_000)
            save_state(folder, runner.state)
            loaded = load_state(folder, 100)
            self.assertEqual(loaded.chains[-1]["outcome"], "kill")
            self.assertEqual(loaded.agents["analista"]["verb"], "kill")

    def test_parse_majors_so_guarda_preco(self):
        parsed = parse_majors([{
            "id": "bitcoin", "current_price": 100.5,
            "price_change_percentage_1h_in_currency": 2.5,
            "price_change_percentage_24h_in_currency": -1.0,
            "image": "http://example.invalid/x",
        }])
        self.assertEqual(parsed["BTC"]["usd"], 100.5)
        self.assertEqual(parsed["BTC"]["h1"], 2.5)
        self.assertNotIn("image", parsed["BTC"])


class PaperHttpTests(unittest.TestCase):
    def test_vender_exige_sessao_csrf_e_confirmacao(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = Settings(data_dir=folder, dashboard_password="senha-teste", enable_scan=False, host="127.0.0.1", port=0)
            state = BotState(100)
            snap = _armed()
            pos, trade = PaperBroker().open(snap, 5, settings)
            state.cash -= trade["notional_usd"]
            state.positions[pos.mint] = pos
            runner = Runner(settings, state, _Market(), _Logger())
            app = App(settings, runner, RingLog(), _Logger())
            result = asyncio.run(self._flow(app, pos.mint))
            self.assertEqual(result["anon"], 401)
            self.assertEqual(result["no_csrf"], 403)
            self.assertEqual(result["no_confirm"], 400)
            self.assertEqual(result["ok"], 200)
            self.assertEqual(state.positions, {})
            self.assertTrue(any(item.get("reason") == "venda manual" for item in state.trades))

    async def _flow(self, app, mint):
        server = await serve(app, "127.0.0.1", 0, start_loop=False)
        port = server.sockets[0].getsockname()[1]
        try:
            anon = await _request(port, "GET", "/api/estado")
            good = await _request(port, "POST", "/api/login", {"password": "senha-teste"})
            cookie = _cookie(good["headers"])
            estado = await _request(port, "GET", "/api/estado", cookie=cookie)
            csrf = json.loads(estado["body"].decode())["csrf"]
            no_csrf = await _request(port, "POST", "/api/paper", {"op": "vender", "mint": mint, "confirm": True}, cookie=cookie)
            no_confirm = await _request(port, "POST", "/api/paper", {"op": "vender", "mint": mint}, cookie=cookie, csrf=csrf)
            ok = await _request(port, "POST", "/api/paper", {"op": "vender", "mint": mint, "confirm": True}, cookie=cookie, csrf=csrf)
            return {"anon": anon["status"], "no_csrf": no_csrf["status"], "no_confirm": no_confirm["status"], "ok": ok["status"]}
        finally:
            server.close()
            await server.wait_closed()


async def _request(port, method, path, payload=None, cookie=None, csrf=None):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    body = b"" if payload is None else json.dumps(payload).encode()
    headers = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1", "Connection: close"]
    if payload is not None:
        headers.append("Content-Type: application/json")
        headers.append(f"Content-Length: {len(body)}")
    if cookie:
        headers.append(f"Cookie: {cookie}")
    if csrf:
        headers.append(f"X-CSRF: {csrf}")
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


if __name__ == "__main__":
    unittest.main()

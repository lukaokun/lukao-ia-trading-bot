"""Torneio paper: estratégias, afinação, migração de estado e fim dos 6 dias."""

from __future__ import annotations

import unittest

from engine.config import Settings, load_settings
from engine.market import parse_goplus
from engine.models import Position
from engine.sample import good_snapshot
from engine.state import BotState, load_state, save_state
from engine.tournament import consider, ensure, rank, tune
from engine.ws import decode_server_frames, encode_client_text
from engine.smartmoney import SmartMoney, load_wallets, _buy_mint
import tempfile


def _checked(**kw):
    snap = good_snapshot(**kw)
    snap.checked = True
    snap.report_ok = True
    snap.lp_locked_pct = 100
    snap.insiders = 0
    snap.sell_ok = True
    snap.goplus_ok = True
    snap.decimals = 6
    return snap


class StrategyTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings()
        self.state = BotState(100)
        ensure(self.state, self.settings, 1_700_000_000)
        self.books = {b["name"]: b for b in self.state.tournament["books"]}

    def test_as_sete_existem(self):
        self.assertEqual(len(self.books), 7)

    def test_sniper_so_em_lancamento_seguro(self):
        book = self.books["sniper"]
        old = _checked(age_min=400)
        self.assertFalse(consider(book, old, self.settings, 1, "ok").approved)
        fresh = _checked(age_min=4, buys_m5=20, liquidity_usd=8000)
        fresh.pump_new = True
        signal = consider(book, fresh, self.settings, 1, "ok")
        self.assertTrue(signal.approved)

    def test_smart_sem_chave_nao_compra(self):
        book = self.books["smart"]
        snap = _checked()
        snap.smart_hit = True
        self.assertIsNone(consider(book, snap, self.settings, 1, "sem chave Helius"))

    def test_smart_compra_mint_visto(self):
        book = self.books["smart"]
        snap = _checked(liquidity_usd=9000)
        snap.smart_hit = True
        self.assertTrue(consider(book, snap, self.settings, 1, "ok").approved)

    def test_goplus_bloqueia(self):
        ok, reason = parse_goplus({
            "code": 1,
            "result": {"Mint": {"mintable": {"status": "1"}, "freezable": {"status": "0"}, "non_transferable": "0", "transfer_fee": {}}},
        }, "Mint")
        self.assertFalse(ok)
        self.assertIn("mintable", reason)
        clean, _ = parse_goplus({
            "code": 1,
            "result": {"Mint": {"mintable": {"status": "0"}, "freezable": {"status": "0"}, "non_transferable": "0", "transfer_fee": {}}},
        }, "Mint")
        self.assertTrue(clean)


class TuneTests(unittest.TestCase):
    def test_afina_dentro_dos_limites(self):
        state = BotState(100)
        ensure(state, Settings(), 1_000)
        book = state.tournament["books"][0]
        book["tuned_at"] = 0
        book["trades"] = [
            {"side": "sell", "pnl_usd": -1},
            {"side": "sell", "pnl_usd": -1},
            {"side": "sell", "pnl_usd": -1},
            {"side": "sell", "pnl_usd": 0.2},
        ]
        before = book["params"]["stop_loss_pct"]
        tune(book, 100_000, 1)
        self.assertLess(book["params"]["stop_loss_pct"], before)
        self.assertGreaterEqual(book["params"]["stop_loss_pct"], 5)
        self.assertLessEqual(book["params"]["min_score"], 90)
        book["params"]["stop_loss_pct"] = 5
        book["tuned_at"] = 0
        tune(book, 200_000, 1)
        self.assertEqual(book["params"]["stop_loss_pct"], 5)


class StateTests(unittest.TestCase):
    def test_estado_antigo_ganha_sete_livros_sem_perder_o_cash(self):
        old = BotState(80)
        old.cash = 77
        old.positions["m"] = Position("m", "T", 1, 1, 10, 5, 1000, 1, 1)
        with tempfile.TemporaryDirectory() as folder:
            save_state(folder, old)
            loaded = load_state(folder, 80)
        self.assertEqual(loaded.cash, 77)
        self.assertIn("m", loaded.positions)
        names = [b["name"] for b in loaded.tournament["books"]]
        self.assertEqual(names, ["momentum", "sniper", "graduation", "dip", "breakout", "smart", "conservative"])
        momentum = loaded.tournament["books"][0]
        self.assertEqual(momentum["cash"], 77)
        self.assertTrue(momentum["positions"])

    def test_fim_declara_vencedor_e_congela(self):
        state = BotState(100)
        ensure(state, Settings(tournament_days=6), 1_000)
        state.tournament["books"][2]["cash"] = 140
        state.tournament["books"][1]["cash"] = 140
        state.tournament["books"][1]["peak"] = 200
        from engine.tournament import _finish
        self.assertFalse(_finish(state.tournament, 1_000 + 5 * 86400))
        self.assertTrue(_finish(state.tournament, 1_000 + 6 * 86400))
        self.assertEqual(state.tournament["winner"], "graduation")
        self.assertTrue(state.tournament["frozen"])
        self.assertFalse(_finish(state.tournament, 1_000 + 7 * 86400))
        rows = rank(state.tournament)
        self.assertEqual(rows[0]["name"], "graduation")


class FeedTests(unittest.TestCase):
    def test_frame_de_texto(self):
        raw = encode_client_text('{"mint":"abc"}', mask=b"\x01\x02\x03\x04")
        self.assertEqual(raw[0], 0x81)
        payload = b'{"mint":"abc"}'
        frame = bytes([0x81, len(payload)]) + payload
        frames, rest = decode_server_frames(frame)
        self.assertEqual(rest, b"")
        self.assertEqual(frames[0][0], 1)
        self.assertEqual(frames[0][1], payload)

    def test_helius_compra_pump(self):
        wallet = "4UrFSCrGxgoCtCUBAEZq7ZmPK3Pczkxx7PwYnkBMi1KR"
        mint = "ArhqeTyMZxUw5PRbLj88ZHLZgCtdRaMscNABRWY1pump"
        tx = {"type": "SWAP", "source": "PUMP_FUN", "tokenTransfers": [{"mint": mint, "toUserAccount": wallet}]}
        self.assertEqual(_buy_mint(tx, wallet), mint)
        self.assertEqual(SmartMoney(None, Settings(), []).status, "sem chave Helius")
        wallets = load_wallets(env={})
        self.assertIn(wallet, wallets)
        self.assertGreaterEqual(len(wallets), 5)


class ConfigTests(unittest.TestCase):
    def test_env_do_torneio(self):
        settings = load_settings(env={
            "SPIDERBOT_TOURNAMENT_DAYS": "6",
            "SPIDERBOT_TUNE_HOURS": "6",
            "HELIUS_API_KEY": "abc",
            "SPIDERBOT_GOPLUS": "0",
        })
        self.assertEqual(settings.tournament_days, 6)
        self.assertEqual(settings.helius_api_key, "abc")
        self.assertFalse(settings.goplus_enabled)
        self.assertNotIn("abc", repr(settings))

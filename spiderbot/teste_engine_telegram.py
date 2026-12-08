"""Telegram do motor: texto, retentativa e isolamento. Sem rede."""

from __future__ import annotations

import tempfile
import unittest
import urllib.error
from datetime import datetime, timezone

from engine.config import Settings
from engine.runner import Runner
from engine.sample import good_snapshot
from engine.state import BotState
from engine.telegram import (
    TelegramConfig,
    TelegramNotifier,
    esc,
    format_buy,
    format_kill,
    format_sell,
    format_summary,
    format_startup,
    lisbon_datetime,
    load_telegram_config,
    reset_disabled_log,
)


class _Log:
    def __init__(self):
        self.lines = []

    def info(self, msg, *args):
        self.lines.append(msg % args if args else msg)

    def warning(self, msg, *args):
        self.lines.append(msg % args if args else msg)

    def error(self, msg, *args):
        self.lines.append(msg % args if args else msg)


class ConfigTests(unittest.TestCase):
    def setUp(self):
        reset_disabled_log()

    def test_sem_token_desliga_e_loga_uma_vez(self):
        cfg = load_telegram_config(env={})
        self.assertFalse(cfg.enabled)
        self.assertEqual(cfg.summary_interval_minutes, 60)
        self.assertTrue(cfg.trade_alerts)
        log = _Log()
        TelegramNotifier(cfg, log=log, start=False)
        TelegramNotifier(cfg, log=log, start=False)
        self.assertEqual(log.lines.count("telegram desligado"), 1)
        self.assertNotIn("token", repr(cfg).lower())

    def test_alertas_desligados_explicitamente(self):
        cfg = load_telegram_config(env={
            "TELEGRAM_BOT_TOKEN": "1:ABC",
            "TELEGRAM_CHAT_ID": "9",
            "TELEGRAM_TRADE_ALERTS": "false",
            "TELEGRAM_SUMMARY_INTERVAL_MINUTES": "15",
        })
        self.assertTrue(cfg.enabled)
        self.assertFalse(cfg.trade_alerts)
        self.assertEqual(cfg.summary_interval_minutes, 15)


class FormatTests(unittest.TestCase):
    def test_lisboa_inverno_e_verao(self):
        inverno = datetime(2026, 12, 8, 23, 30, tzinfo=timezone.utc).timestamp()
        verao = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc).timestamp()
        self.assertEqual(lisbon_datetime(inverno).strftime("%d/%m %H:%M"), "08/12 23:30")
        self.assertEqual(lisbon_datetime(verao).strftime("%d/%m %H:%M"), "01/07 13:00")

    def test_resumo_tem_os_campos_e_escapa_html(self):
        text = format_summary({
            "period_start": datetime(2026, 12, 8, 22, 0, tzinfo=timezone.utc).timestamp(),
            "period_end": datetime(2026, 12, 8, 23, 0, tzinfo=timezone.utc).timestamp(),
            "opened": 2,
            "closed": 1,
            "wins": 1,
            "losses": 0,
            "pnl_period": 1.2,
            "pnl_total": 3.4,
            "equity": 103.4,
            "initial": 100,
            "drawdown_pct": 1.2,
            "positions": [{
                "symbol": "BO<NK>",
                "entry": 0.000012,
                "last": 0.000013,
                "pnl_usd": 0.4,
            }],
            "errors": 0,
            "warnings": 1,
            "uptime_sec": 3 * 3600 + 12 * 60,
        })
        self.assertIn("Modo: paper", text)
        self.assertIn("Período: 08/12 22:00 – 08/12 23:00 (Lisboa)", text)
        self.assertIn("Abertas: 2 · Fechadas: 1", text)
        self.assertIn("Vitórias: 1 · Derrotas: 0", text)
        self.assertIn("PnL do período: +1,20 US$", text)
        self.assertIn("PnL realizado total: +3,40 US$", text)
        self.assertIn("Capital: 103,40 US$ / início 100,00 US$", text)
        self.assertIn("Drawdown: 1,2%", text)
        self.assertIn("BO&lt;NK&gt;", text)
        self.assertNotIn("BO<NK>", text)
        self.assertIn("Erros: 0 · Avisos: 1", text)
        self.assertIn("No ar: 3 h 12 min", text)
        self.assertIn("<b>SpiderBot · resumo</b>", text)

    def test_compra_venda_e_trava(self):
        buy = format_buy({"symbol": "BONK", "price": 0.00001234, "notional_usd": 5, "reason": "entrada"})
        sell = format_sell({
            "symbol": "BONK", "price": 0.00001, "notional_usd": 4.2,
            "reason": "stop_loss", "pnl_usd": -0.8,
        })
        self.assertIn("Compra paper", buy)
        self.assertIn("Motivo: entrada", buy)
        self.assertIn("Tamanho: 5,00 US$", buy)
        self.assertIn("Motivo: stop", sell)
        self.assertIn("PnL: -0,80 US$", sell)
        kill = format_kill("drawdown_maximo", 79, datetime(2026, 12, 8, 23, 56, tzinfo=timezone.utc).timestamp())
        self.assertIn("Trava de emergência", kill)
        self.assertIn("drawdown", kill)
        start = format_startup(False, 100, 100, datetime(2026, 12, 8, 23, 56, tzinfo=timezone.utc).timestamp())
        self.assertIn("SpiderBot iniciado", start)
        self.assertIn("(Lisboa)", start)
        self.assertEqual(esc("a<b>&"), "a&lt;b&gt;&amp;")


class SendTests(unittest.TestCase):
    def test_429_depois_ok_e_token_fora_do_log(self):
        calls = {"n": 0}
        token = "999:SEGREDO-NAO-LOGAR"

        def post(got_token, chat, text):
            calls["n"] += 1
            self.assertEqual(got_token, token)
            if calls["n"] == 1:
                return 429, 0.05
            return 200, 0

        slept = []
        log = _Log()
        note = TelegramNotifier(
            TelegramConfig(token, "42", 60, True),
            post=post, sleep=lambda seconds: slept.append(seconds), log=log, start=False,
        )
        self.assertTrue(note.deliver("oi"))
        self.assertEqual(calls["n"], 2)
        self.assertGreaterEqual(slept[0], 0.05)
        self.assertNotIn(token, " ".join(log.lines))

    def test_erro_de_rede_nao_relanca_nem_loga_token(self):
        token = "111:OUTRO-SEGREDO"

        def post(got_token, chat, text):
            raise urllib.error.URLError(f"https://api.telegram.org/bot{got_token}/sendMessage")

        log = _Log()
        note = TelegramNotifier(
            TelegramConfig(token, "7", 60, True),
            post=post, sleep=lambda seconds: None, log=log, start=False,
        )
        self.assertFalse(note.deliver("oi"))
        blob = " ".join(log.lines)
        self.assertNotIn(token, blob)
        self.assertNotIn("sendMessage", blob)
        self.assertIn("URLError", blob)

    def test_fila_tem_teto(self):
        note = TelegramNotifier(
            TelegramConfig("1:A", "2", 60, True),
            post=lambda *args: (200, 0), sleep=lambda seconds: None, start=False,
        )
        for index in range(40):
            note.enqueue(f"m{index}")
        self.assertLessEqual(note._queue.qsize(), 16)
        self.assertGreater(note._dropped, 0)

    def test_alerta_desligado_nao_enfileira_trade(self):
        note = TelegramNotifier(
            TelegramConfig("1:A", "2", 60, False),
            post=lambda *args: (200, 0), start=False,
        )
        note.trade({"side": "buy", "symbol": "X", "price": 1, "notional_usd": 5, "reason": "entrada"})
        self.assertTrue(note._queue.empty())


class RunnerTests(unittest.TestCase):
    def _runner(self, note):
        folder = tempfile.mkdtemp()
        settings = Settings(data_dir=folder, enable_scan=False)
        state = BotState(100)
        runner = Runner(settings, state, _Market(), _Log(), telegram=note, clock=lambda: 1_700_000_000)
        return runner

    def test_compra_venda_e_trava_viram_mensagem(self):
        sent = []

        def post(token, chat, text):
            sent.append(text)
            return 200, 0

        note = TelegramNotifier(
            TelegramConfig("1:A", "2", 60, True),
            post=post, sleep=lambda seconds: None, start=False,
        )
        runner = self._runner(note)
        snap = good_snapshot(ts=1_700_000_000)
        runner._apply_scan([(snap, None)], snap.ts)
        runner._close(runner.state.positions[snap.mint], snap.price * 0.8, snap.liquidity_usd, "stop_loss", snap.ts)
        note.flush()
        self.assertTrue(any("Compra paper" in item for item in sent))
        self.assertTrue(any("Motivo: stop" in item and "PnL:" in item for item in sent))
        runner.request_kill()
        note.flush()
        self.assertTrue(any("Trava de emergência" in item for item in sent))

    def test_resumo_sai_depois_do_intervalo(self):
        sent = []
        note = TelegramNotifier(
            TelegramConfig("1:A", "2", 60, True),
            post=lambda *args: sent.append(args[2]) or (200, 0),
            sleep=lambda seconds: None, start=False,
        )
        now = 1_700_003_600
        runner = self._runner(note)
        runner.clock = lambda: now
        runner.booted_at = now - 120
        note.period_start = now - 3600
        runner.state.add_trade({
            "side": "sell", "ts": now - 100, "pnl_usd": 1.5, "symbol": "AAA",
            "price": 1, "notional_usd": 5, "reason": "take_profit",
        })
        runner._maybe_summary(now)
        note.flush()
        self.assertEqual(len(sent), 1)
        self.assertIn("Fechadas: 1", sent[0])
        self.assertIn("Vitórias: 1", sent[0])
        self.assertIn("Modo: paper", sent[0])


class _Market:
    def scan(self):
        return []

    def quotes(self, mints):
        return {}


if __name__ == "__main__":
    unittest.main()

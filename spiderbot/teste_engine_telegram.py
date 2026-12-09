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
            "pnl_period": 1.2,
            "pnl_total": 3.4,
            "equity": 103.4,
            "initial": 100,
            "drawdown_pct": 0.9,
            "kill": False,
            "closed_trades": [
                {"symbol": "BONK", "pnl_usd": 0.5, "pnl_pct": 4.1, "reason": "take_profit"},
                {"symbol": "WIF", "pnl_usd": 0.2, "pnl_pct": 1.8, "reason": "trailing_stop"},
                {"symbol": "POPCAT", "pnl_usd": -0.2, "pnl_pct": -2.0, "reason": "stop_loss"},
                {"symbol": "BO<NK>", "pnl_usd": 0.1, "pnl_pct": 1.0, "reason": "manual"},
            ],
            "positions": [{
                "symbol": "MEW",
                "entry": 0.0091,
                "last": 0.0094,
                "pnl_pct": 3.2,
            }],
            "errors": 0,
            "warnings": 1,
            "uptime_sec": 5 * 3600 + 12 * 60,
        })
        self.assertIn("🕷 <b>SPIDERBOT</b>  ·  <i>resumo 22h–23h</i>", text)
        self.assertIn("<i>modo simulado</i>", text)
        self.assertIn("<b>💰 $103,40</b>   🟢 <b>+3,40%</b> total", text)
        self.assertIn("<i>nesta hora:</i> <b>+$1,20</b>", text)
        self.assertIn("<b>🔄 Operações</b>  ·  3 ✅  1 ❌  ·  75%", text)
        self.assertIn("BO&lt;NK&gt;", text)
        self.assertNotIn("BO<NK>", text)
        self.assertIn("<b>📂 Abertas</b>  ·  1", text)
        self.assertIn("🛡 risco ok  ·  queda máx 0,9%", text)
        self.assertIn("⚙️ online 5h12  ·  0 erros  ·  1 aviso", text)
        pre = text.split("<pre>")[1].split("</pre>")[0].split("\n")
        self.assertEqual(len(pre), 4)
        signs = [row.find("+") if "+" in row else row.find("−") for row in pre[:3]]
        self.assertEqual(len(set(signs)), 1)
        self.assertIn("alvo", pre[0])
        self.assertIn("trailing", pre[1])
        self.assertIn("stop", pre[2])
        self.assertIn("manual", pre[3])

    def test_sem_operacao_omite_lista(self):
        text = format_summary({
            "period_start": datetime(2026, 12, 9, 0, 0, tzinfo=timezone.utc).timestamp(),
            "period_end": datetime(2026, 12, 9, 1, 0, tzinfo=timezone.utc).timestamp(),
            "pnl_period": 0,
            "pnl_total": 0,
            "equity": 100,
            "initial": 100,
            "drawdown_pct": 0,
            "closed_trades": [],
            "positions": [],
            "errors": 0,
            "warnings": 0,
            "uptime_sec": 60,
        })
        self.assertIn("Nenhuma operação nesta hora", text)
        self.assertIn("Nenhuma posição aberta", text)
        self.assertIn("<i>resumo 00h–01h</i>", text)
        self.assertNotIn("<pre>", text)
        self.assertIn("<b>💰 $100,00</b>   <b>0,00%</b> total", text)

    def test_lista_de_trades_corta_em_oito(self):
        closed = [
            {"symbol": f"T{i}", "pnl_usd": 1, "pnl_pct": 1, "reason": "take_profit"}
            for i in range(10)
        ]
        text = format_summary({
            "period_start": 0, "period_end": 3600,
            "pnl_period": 10, "pnl_total": 10, "equity": 110, "initial": 100,
            "drawdown_pct": 0, "closed_trades": closed, "positions": [],
            "errors": 0, "warnings": 0, "uptime_sec": 0,
        })
        self.assertIn("+2 outras", text)
        pre = text.split("<pre>")[1].split("</pre>")[0]
        self.assertEqual(len(pre.split("\n")), 8)

    def test_compra_venda_e_trava(self):
        buy = format_buy({"symbol": "BONK", "price": 0.0000231, "notional_usd": 10, "reason": "entrada"})
        sell = format_sell({
            "symbol": "POPCAT", "price": 0.00001, "notional_usd": 9.8,
            "reason": "stop_loss", "pnl_usd": -0.2,
        })
        self.assertEqual(buy, "🟢 <b>Compra · BONK</b>\n$0,0000231 · $10,00 · simulado")
        self.assertIn("🔴 <b>Venda · POPCAT</b>", sell)
        self.assertIn("(stop)", sell)
        self.assertIn("Resultado: −$0,20", sell)
        self.assertLessEqual(buy.count("\n") + 1, 3)
        self.assertLessEqual(sell.count("\n") + 1, 3)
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
        self.assertTrue(any(item.startswith("🟢 <b>Compra ·") for item in sent))
        self.assertTrue(any("(stop)" in item and "Resultado:" in item for item in sent))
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
        self.assertIn("SPIDERBOT", sent[0])
        self.assertIn("1 ✅", sent[0])
        self.assertIn("modo simulado", sent[0])
        self.assertIn("alvo", sent[0])


class _Market:
    def scan(self):
        return []

    def quotes(self, mints):
        return {}


if __name__ == "__main__":
    unittest.main()

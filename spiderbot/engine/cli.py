"""Linha de comando: paper com painel, ou backtest offline."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time

from .backtest import load_csv, run_backtest
from .config import load_settings, paper_only
from .logutil import RingLog, setup_logging
from .market import Market
from .http_client import HttpClient
from .runner import Runner
from .sample import build_sample_bars
from .server import App, serve
from .state import load_state, save_state, state_path
from .telegram import LevelCount, TelegramNotifier, load_telegram_config


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="SpiderBot paper — memecoins Solana, sem ordens reais.")
    parser.add_argument("comando", nargs="?", default="serve", choices=("serve", "paper", "backtest"))
    parser.add_argument("--csv", help="CSV de barras para o backtest")
    parser.add_argument("--config", help="JSON de configuração, sem senha")
    args = parser.parse_args(argv)
    try:
        settings = load_settings(config_path=args.config)
        paper_only(settings)
    except (OSError, ValueError, json.JSONDecodeError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.comando == "backtest":
        return _backtest(settings, args.csv)
    if settings.host not in {"127.0.0.1", "localhost", "::1"} and not settings.dashboard_password:
        print(
            "Recuso publicar o painel sem SPIDERBOT_DASHBOARD_PASSWORD.",
            file=sys.stderr,
        )
        return 2
    try:
        return asyncio.run(_serve(settings))
    except Exception as exc:
        _crash_notice(type(exc).__name__)
        raise


def _crash_notice(error_type: str) -> None:
    try:
        TelegramNotifier(load_telegram_config(), start=False).crash(error_type)
    except Exception:
        pass


def _backtest(settings, csv_path) -> int:
    bars = load_csv(csv_path) if csv_path else build_sample_bars()
    result = run_backtest(bars, settings)
    text = json.dumps(result["summary"], ensure_ascii=False, indent=2)
    print(text)
    return 0


async def _serve(settings) -> int:
    ring = RingLog()
    log = setup_logging(ring)
    counter = LevelCount()
    log.addHandler(counter.handler())
    restarted = os.path.isfile(state_path(settings.data_dir))
    state = load_state(settings.data_dir, settings.initial_cash_usd, log)
    telegram = TelegramNotifier(load_telegram_config(), log=log)
    client = HttpClient(settings)
    market = Market(client, settings, log=log)
    from .feeds import PumpFeed
    from .smartmoney import SmartMoney, load_wallets
    from .tournament import ensure
    ensure(state, settings, time.time())
    runner = Runner(settings, state, market, log, telegram=telegram, level_count=counter)
    runner.feed = PumpFeed(client, log, settings.pump_feed_enabled)
    runner.feed.start()
    runner.smart = SmartMoney(client, settings, load_wallets(), log)
    state.tournament["helius"] = runner.smart.status
    telegram.startup(restarted, state.cash, state.initial_cash, time.time())
    app = App(settings, runner, ring, log)
    server = await serve(app, settings.host, settings.port, start_loop=True)
    sockets = ", ".join(str(sock.getsockname()) for sock in server.sockets)
    log.info("painel paper em %s", sockets)
    print(f"SpiderBot paper em http://{settings.host}:{settings.port}", flush=True)
    if not settings.dashboard_password:
        print("Painel bloqueado até definir SPIDERBOT_DASHBOARD_PASSWORD.", flush=True)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in ("SIGTERM", "SIGINT"):
        try:
            loop.add_signal_handler(getattr(__import__("signal"), sig), stop.set)
        except (NotImplementedError, AttributeError):
            pass
    await stop.wait()
    runner.stop = True
    push = getattr(app, "push_task", None)
    worker = getattr(app, "runner_task", None)
    if push is not None:
        push.cancel()
    save_state(settings.data_dir, state)
    server.close()
    await server.wait_closed()
    if worker is not None:
        try:
            await asyncio.wait_for(worker, timeout=2)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass
    log.info("encerrado, estado gravado")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

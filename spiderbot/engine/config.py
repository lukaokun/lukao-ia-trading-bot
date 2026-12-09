"""Configuração por variáveis de ambiente e arquivo JSON. Sem segredos no código."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, fields


def _finite(value, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} inválido") from exc
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError(f"{name} tem de ser finito")
    return number


def _bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on", "sim"}


@dataclass(repr=False)
class Settings:
    mode: str = "paper"
    live_trading_enabled: bool = False
    host: str = "127.0.0.1"
    port: int = 8080
    dashboard_password: str = ""
    data_dir: str = ".runtime"
    initial_cash_usd: float = 100.0
    scan_interval_sec: float = 45.0
    risk_interval_sec: float = 20.0
    fast_interval_sec: float = 8.0
    enable_scan: bool = True
    min_score: float = 72.0
    min_liquidity_usd: float = 15000.0
    min_age_min: float = 8.0
    max_age_hours: float = 24.0
    min_fdv_usd: float = 20000.0
    max_fdv_usd: float = 5_000_000.0
    min_volume_h1_usd: float = 8000.0
    min_txns_h1: int = 40
    max_pump_m5_pct: float = 35.0
    max_pump_h1_pct: float = 120.0
    max_dump_m5_pct: float = -18.0
    rugcheck_max_score: float = 40.0
    require_rugcheck: bool = True
    position_pct: float = 8.0
    max_position_usd: float = 5.0
    min_position_usd: float = 1.0
    max_positions: int = 2
    max_exposure_pct: float = 25.0
    max_drawdown_pct: float = 20.0
    stop_loss_pct: float = 12.0
    take_profit_pct: float = 35.0
    trailing_activate_pct: float = 18.0
    trailing_distance_pct: float = 10.0
    max_hold_minutes: float = 90.0
    rug_liquidity_drop_pct: float = 45.0
    rug_liquidity_floor_usd: float = 4000.0
    fee_pct: float = 1.0
    slippage_pct: float = 1.5
    max_impact_pct: float = 1.5
    cooldown_sec: float = 6 * 3600
    max_candidates_per_scan: int = 6
    max_rugchecks_per_scan: int = 2
    sell_test_enabled: bool = True
    sell_test_usd: float = 1.0
    sell_test_max_impact_pct: float = 15.0
    sell_test_timeout_sec: float = 4.0
    jupiter_min_interval_sec: float = 2.1
    min_lp_locked_pct: float = 80.0
    max_insiders: int = 0
    rugcheck_max_bytes: int = 300_000
    report_timeout_sec: float = 4.0
    tournament_cash: float = 100.0
    tournament_days: int = 6
    tune_hours: float = 6.0
    goplus_enabled: bool = True
    pump_feed_enabled: bool = True
    helius_api_key: str = ""
    smart_wallets: str = ""
    request_timeout_sec: float = 8.0
    http_retries: int = 3
    min_request_interval_sec: float = 1.1
    cookie_secure: bool = False
    trust_proxy: bool = False

    def __repr__(self) -> str:
        flag = "definida" if self.dashboard_password else "vazia"
        return (
            f"Settings(mode={self.mode!r}, live={self.live_trading_enabled}, "
            f"host={self.host!r}, port={self.port}, senha={flag})"
        )


_FLOATS = {
    "initial_cash_usd", "scan_interval_sec", "risk_interval_sec", "fast_interval_sec",
    "min_score", "min_liquidity_usd", "min_age_min", "max_age_hours", "min_fdv_usd",
    "max_fdv_usd", "min_volume_h1_usd", "max_pump_m5_pct", "max_pump_h1_pct",
    "max_dump_m5_pct", "rugcheck_max_score", "position_pct", "max_position_usd",
    "min_position_usd", "max_exposure_pct", "max_drawdown_pct", "stop_loss_pct",
    "take_profit_pct", "trailing_activate_pct", "trailing_distance_pct",
    "max_hold_minutes", "rug_liquidity_drop_pct", "rug_liquidity_floor_usd",
    "fee_pct", "slippage_pct", "max_impact_pct", "cooldown_sec",
    "request_timeout_sec", "min_request_interval_sec",
    "sell_test_usd", "sell_test_max_impact_pct", "sell_test_timeout_sec",
    "jupiter_min_interval_sec", "min_lp_locked_pct", "report_timeout_sec",
    "tournament_cash", "tune_hours",
}
_INTS = {"port", "min_txns_h1", "max_positions", "max_candidates_per_scan",
         "max_rugchecks_per_scan", "http_retries", "max_insiders", "rugcheck_max_bytes",
         "tournament_days"}
_BOOLS = {"live_trading_enabled", "enable_scan", "require_rugcheck", "cookie_secure", "trust_proxy",
          "sell_test_enabled", "goplus_enabled", "pump_feed_enabled"}

_ENV = {
    "mode": "SPIDERBOT_MODE",
    "live_trading_enabled": "SPIDERBOT_LIVE_TRADING",
    "host": "SPIDERBOT_HOST",
    "port": "SPIDERBOT_PORT",
    "dashboard_password": "SPIDERBOT_DASHBOARD_PASSWORD",
    "data_dir": "SPIDERBOT_DATA_DIR",
    "initial_cash_usd": "SPIDERBOT_INITIAL_CASH",
    "scan_interval_sec": "SPIDERBOT_SCAN_INTERVAL",
    "risk_interval_sec": "SPIDERBOT_RISK_INTERVAL",
    "fast_interval_sec": "SPIDERBOT_FAST_INTERVAL",
    "enable_scan": "SPIDERBOT_ENABLE_SCAN",
    "min_score": "SPIDERBOT_MIN_SCORE",
    "max_position_usd": "SPIDERBOT_MAX_POSITION_USD",
    "max_positions": "SPIDERBOT_MAX_POSITIONS",
    "max_drawdown_pct": "SPIDERBOT_MAX_DRAWDOWN_PCT",
    "stop_loss_pct": "SPIDERBOT_STOP_LOSS_PCT",
    "take_profit_pct": "SPIDERBOT_TAKE_PROFIT_PCT",
    "cookie_secure": "SPIDERBOT_COOKIE_SECURE",
    "trust_proxy": "SPIDERBOT_TRUST_PROXY",
    "sell_test_enabled": "SPIDERBOT_SELL_TEST",
    "sell_test_usd": "SPIDERBOT_SELL_TEST_USD",
    "sell_test_max_impact_pct": "SPIDERBOT_SELL_TEST_MAX_IMPACT_PCT",
    "sell_test_timeout_sec": "SPIDERBOT_SELL_TEST_TIMEOUT",
    "jupiter_min_interval_sec": "SPIDERBOT_JUPITER_MIN_INTERVAL",
    "min_lp_locked_pct": "SPIDERBOT_MIN_LP_LOCKED_PCT",
    "max_insiders": "SPIDERBOT_MAX_INSIDERS",
    "rugcheck_max_bytes": "SPIDERBOT_RUGCHECK_MAX_BYTES",
    "report_timeout_sec": "SPIDERBOT_RUGCHECK_TIMEOUT",
    "tournament_cash": "SPIDERBOT_TOURNAMENT_CASH",
    "tournament_days": "SPIDERBOT_TOURNAMENT_DAYS",
    "tune_hours": "SPIDERBOT_TUNE_HOURS",
    "goplus_enabled": "SPIDERBOT_GOPLUS",
    "pump_feed_enabled": "SPIDERBOT_PUMP_FEED",
    "helius_api_key": "HELIUS_API_KEY",
    "smart_wallets": "SPIDERBOT_SMART_WALLETS",
}


def _coerce(name, value):
    if name in _FLOATS:
        return _finite(value, name)
    if name in _INTS:
        number = int(value)
        if isinstance(value, bool):
            raise ValueError(f"{name} inválido")
        return number
    if name in _BOOLS:
        return _bool(value)
    if name == "mode":
        mode = str(value).strip().lower()
        if mode not in {"paper", "live"}:
            raise ValueError("mode tem de ser paper ou live")
        return mode
    if name == "dashboard_password":
        return str(value)
    if name in {"helius_api_key", "smart_wallets"}:
        return str(value).strip()
    if name in {"host", "data_dir"}:
        text = str(value).strip()
        if not text:
            raise ValueError(f"{name} vazio")
        return text
    return value


def _validate(settings: Settings) -> Settings:
    if not 1 <= settings.port <= 65535:
        raise ValueError("porta inválida")
    if settings.initial_cash_usd <= 0:
        raise ValueError("capital inicial tem de ser positivo")
    if settings.scan_interval_sec < 15 or settings.risk_interval_sec < 5:
        raise ValueError("intervalos curtos demais para um droplet pequeno")
    if settings.fast_interval_sec < 5:
        raise ValueError("intervalo rápido mínimo é 5s")
    if not 0 < settings.fee_pct < 20 or not 0 <= settings.slippage_pct < 30:
        raise ValueError("taxa ou slippage fora do intervalo")
    if not 1 <= settings.max_positions <= 3:
        raise ValueError("max_positions tem de ficar entre 1 e 3")
    if not 0 < settings.max_position_usd <= 25:
        raise ValueError("max_position_usd tem de ser > 0 e <= 25")
    if settings.min_position_usd <= 0 or settings.min_position_usd > settings.max_position_usd:
        raise ValueError("min_position_usd inválido")
    if not 0 < settings.position_pct <= 50 or not 0 < settings.max_exposure_pct <= 100:
        raise ValueError("limites de exposição inválidos")
    if settings.stop_loss_pct <= 0 or settings.stop_loss_pct >= 90:
        raise ValueError("stop_loss_pct inválido")
    if settings.max_drawdown_pct < 0 or settings.max_drawdown_pct >= 100:
        raise ValueError("max_drawdown_pct inválido")
    if settings.max_candidates_per_scan < 1 or settings.max_candidates_per_scan > 10:
        raise ValueError("max_candidates_per_scan tem de ficar entre 1 e 10")
    if settings.max_rugchecks_per_scan < 0 or settings.max_rugchecks_per_scan > 3:
        raise ValueError("max_rugchecks_per_scan tem de ficar entre 0 e 3")
    if settings.http_retries < 1 or settings.http_retries > 5:
        raise ValueError("http_retries inválido")
    if not 0 < settings.sell_test_usd <= 25:
        raise ValueError("sell_test_usd tem de ser > 0 e <= 25")
    if not 0 <= settings.sell_test_max_impact_pct <= 50:
        raise ValueError("sell_test_max_impact_pct fora de 0 a 50")
    if not 1 <= settings.sell_test_timeout_sec <= 8 or not 1 <= settings.report_timeout_sec <= 8:
        raise ValueError("timeout de filtro profundo fora de 1 a 8s")
    if not 2 <= settings.jupiter_min_interval_sec <= 10:
        raise ValueError("jupiter_min_interval_sec tem de ficar entre 2 e 10")
    if not 0 <= settings.min_lp_locked_pct <= 100:
        raise ValueError("min_lp_locked_pct fora de 0 a 100")
    if not 0 <= settings.max_insiders <= 500:
        raise ValueError("max_insiders fora de 0 a 500")
    if not 32_768 <= settings.rugcheck_max_bytes <= 300_000:
        raise ValueError("rugcheck_max_bytes tem de ficar entre 32768 e 300000")
    if not 10 <= settings.tournament_cash <= 1000:
        raise ValueError("tournament_cash tem de ficar entre 10 e 1000")
    if not 1 <= settings.tournament_days <= 30:
        raise ValueError("tournament_days tem de ficar entre 1 e 30")
    if not 1 <= settings.tune_hours <= 48:
        raise ValueError("tune_hours tem de ficar entre 1 e 48")
    return settings


def load_settings(env=None, config_path: str | None = None) -> Settings:
    """Padrões < arquivo JSON < variáveis de ambiente. A senha só vem do ambiente."""
    env = os.environ if env is None else env
    data: dict = {}
    path = config_path if config_path is not None else env.get("SPIDERBOT_CONFIG", "")
    if path:
        with open(path, "r", encoding="utf-8") as handle:
            loaded = json.load(handle)
        if not isinstance(loaded, dict):
            raise ValueError("config JSON tem de ser um objeto")
        data.update(loaded)
    # A senha nunca é lida de arquivo, para não parar no Git por engano.
    data.pop("dashboard_password", None)
    known = {item.name for item in fields(Settings)}
    unknown = sorted(set(data) - known)
    if unknown:
        raise ValueError("chaves de config desconhecidas: " + ", ".join(unknown))
    for name, raw in data.items():
        data[name] = _coerce(name, raw)
    for name, var in _ENV.items():
        if var in env and env.get(var) not in (None, ""):
            data[name] = _coerce(name, env[var])
    return _validate(Settings(**data))


def paper_only(settings: Settings) -> None:
    """Recusa qualquer arranque que não seja paper com execução real desligada."""
    if settings.mode != "paper" or settings.live_trading_enabled:
        raise RuntimeError(
            "Execução real bloqueada. Este bot não assina nem envia transações. "
            "Use SPIDERBOT_MODE=paper e SPIDERBOT_LIVE_TRADING=false."
        )

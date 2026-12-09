"""Sete livros de paper no mesmo feed. Os filtros caros continuam uma vez por mint."""

from __future__ import annotations

from .models import Position
from .strategy import MemecoinMomentum

STRATEGIES = (
    ("momentum", "Momentum"),
    ("sniper", "Sniper"),
    ("graduation", "Graduation"),
    ("dip", "Dip"),
    ("breakout", "Breakout"),
    ("smart", "Smart"),
    ("conservative", "Conservador"),
)
_MIGRATED = {"raydium", "pumpswap", "pump-amm", "raydium-clmm"}


class Params:
    """Settings com alguns campos afinados por estratégia. O resto delega."""

    def __init__(self, settings, overrides: dict):
        self._settings = settings
        self._overrides = overrides or {}

    def __getattr__(self, name):
        if name in self._overrides:
            return self._overrides[name]
        return getattr(self._settings, name)


def default_params(key: str, settings) -> dict:
    base = {
        "stop_loss_pct": settings.stop_loss_pct,
        "take_profit_pct": settings.take_profit_pct,
        "trailing_activate_pct": settings.trailing_activate_pct,
        "trailing_distance_pct": settings.trailing_distance_pct,
        "max_position_usd": settings.max_position_usd,
        "min_score": settings.min_score,
        "max_hold_minutes": settings.max_hold_minutes,
        "max_positions": settings.max_positions,
    }
    if key == "sniper":
        base.update(stop_loss_pct=6, take_profit_pct=28, max_hold_minutes=25, trailing_activate_pct=12, max_position_usd=min(3, settings.max_position_usd))
    elif key == "graduation":
        base.update(stop_loss_pct=10, take_profit_pct=40, max_hold_minutes=60)
    elif key == "dip":
        base.update(stop_loss_pct=8, take_profit_pct=18, max_hold_minutes=120)
    elif key == "breakout":
        base.update(stop_loss_pct=9, take_profit_pct=35, max_hold_minutes=70)
    elif key == "smart":
        base.update(stop_loss_pct=11, take_profit_pct=45, max_hold_minutes=90)
    elif key == "conservative":
        base.update(stop_loss_pct=18, take_profit_pct=22, max_hold_minutes=180, max_position_usd=min(2, settings.max_position_usd), min_score=80, max_positions=1)
    return base


def _bounds():
    return {
        "stop_loss_pct": (5.0, 25.0),
        "take_profit_pct": (12.0, 80.0),
        "trailing_activate_pct": (8.0, 40.0),
        "trailing_distance_pct": (4.0, 20.0),
        "max_position_usd": (1.0, 5.0),
        "min_score": (55.0, 90.0),
        "max_hold_minutes": (15.0, 240.0),
    }


def empty_book(key: str, label: str, cash: float, params: dict) -> dict:
    return {
        "name": key,
        "label": label,
        "cash": float(cash),
        "initial": float(cash),
        "peak": float(cash),
        "positions": [],
        "trades": [],
        "equity": [],
        "params": params,
        "tunings": [],
        "tuned_at": 0.0,
        "halt": False,
        "cooldowns": {},
    }


def attach_tournament(state, raw, fallback_cash: float) -> None:
    """Lê o torneio gravado ou cria um a partir do estado antigo, sem apagar o livro principal."""
    cash = float(getattr(state, "initial_cash", None) or fallback_cash or 100)
    if not isinstance(raw, dict):
        state.tournament = _fresh(state, cash)
        return
    books = []
    incoming = raw.get("books") if isinstance(raw.get("books"), list) else []
    by_name = {item.get("name"): item for item in incoming if isinstance(item, dict)}
    for key, label in STRATEGIES:
        item = by_name.get(key) or empty_book(key, label, cash, {})
        item["name"] = key
        item["label"] = label
        item["cash"] = float(item.get("cash") if item.get("cash") is not None else cash)
        item["initial"] = float(item.get("initial") or cash)
        item["peak"] = float(item.get("peak") or item["cash"])
        item["positions"] = [p for p in (item.get("positions") or []) if isinstance(p, dict)][:3]
        item["trades"] = [t for t in (item.get("trades") or []) if isinstance(t, dict)][-40:]
        item["equity"] = [p for p in (item.get("equity") or []) if isinstance(p, dict)][-160:]
        item["tunings"] = [t for t in (item.get("tunings") or []) if isinstance(t, dict)][-8:]
        item["params"] = item.get("params") if isinstance(item.get("params"), dict) else {}
        item["cooldowns"] = item.get("cooldowns") if isinstance(item.get("cooldowns"), dict) else {}
        item["halt"] = bool(item.get("halt"))
        item["tuned_at"] = float(item.get("tuned_at") or 0)
        books.append(item)
    state.tournament = {
        "started_at": float(raw.get("started_at") or state.started_at or 0),
        "days": int(raw.get("days") or 6),
        "winner": str(raw.get("winner") or ""),
        "frozen": bool(raw.get("frozen")),
        "announced": bool(raw.get("announced")),
        "leader": str(raw.get("leader") or ""),
        "last_daily": str(raw.get("last_daily") or ""),
        "helius": str(raw.get("helius") or ""),
        "pump": str(raw.get("pump") or ""),
        "discovered": [str(w) for w in (raw.get("discovered") or [])][:8],
        "seen_price": {str(k): float(v) for k, v in list((raw.get("seen_price") or {}).items())[:80] if _num(v) is not None},
        "books": books,
    }


def _fresh(state, cash: float) -> dict:
    books = []
    for key, label in STRATEGIES:
        book = empty_book(key, label, cash, {})
        if key == "momentum":
            book["cash"] = float(state.cash)
            book["initial"] = float(state.initial_cash or cash)
            book["peak"] = float(state.peak_equity or book["initial"])
            book["positions"] = [pos.to_dict() for pos in list(state.positions.values())[:3]]
            book["trades"] = [t for t in state.trades if isinstance(t, dict)][-40:]
            book["equity"] = [p for p in state.equity if isinstance(p, dict)][-160:]
        books.append(book)
    return {
        "started_at": float(state.started_at or 0),
        "days": 6,
        "winner": "",
        "frozen": False,
        "announced": False,
        "leader": "",
        "last_daily": "",
        "helius": "",
        "pump": "",
        "discovered": [],
        "seen_price": {},
        "books": books,
    }


def ensure(state, settings, now: float) -> dict:
    if not isinstance(state.tournament, dict):
        attach_tournament(state, None, settings.tournament_cash)
        state.tournament["started_at"] = float(now)
        state.tournament["days"] = int(settings.tournament_days)
    tour = state.tournament
    tour["days"] = int(settings.tournament_days)
    for book in tour["books"]:
        if not book.get("params"):
            book["params"] = default_params(book["name"], settings)
        if not book.get("tuned_at"):
            book["tuned_at"] = float(tour.get("started_at") or now)
    _finish(tour, now)
    return tour


def _finish(tour: dict, now: float) -> bool:
    end = float(tour.get("started_at") or now) + int(tour.get("days") or 6) * 86400
    if now < end or tour.get("frozen"):
        return False
    tour["frozen"] = True
    ranked = rank(tour)
    tour["winner"] = ranked[0]["name"] if ranked else ""
    for book in tour["books"]:
        book["halt"] = True
    return True


def rank(tour: dict) -> list[dict]:
    rows = []
    for book in tour.get("books") or []:
        equity = _marked(book)
        initial = float(book.get("initial") or 1)
        pnl = equity - initial
        pct = 100.0 * pnl / initial if initial else 0.0
        peak = max(float(book.get("peak") or equity), equity)
        book["peak"] = peak
        dd = max(0.0, (peak - equity) / peak * 100.0) if peak else 0.0
        sells = [t for t in book.get("trades") or [] if t.get("side") == "sell" and t.get("pnl_usd") is not None]
        wins = sum(1 for t in sells if float(t.get("pnl_usd") or 0) > 0)
        losses = sum(1 for t in sells if float(t.get("pnl_usd") or 0) < 0)
        decided = wins + losses
        last = (book.get("tunings") or [None])[-1]
        rows.append({
            "name": book["name"],
            "label": book.get("label") or book["name"],
            "equity": round(equity, 4),
            "pnl": round(pnl, 4),
            "pnl_pct": round(pct, 2),
            "drawdown": round(dd, 2),
            "trades": len(book.get("trades") or []),
            "wins": wins,
            "losses": losses,
            "win_rate": round(100.0 * wins / decided, 1) if decided else None,
            "open": len(book.get("positions") or []),
            "params": {k: book.get("params", {}).get(k) for k in ("stop_loss_pct", "take_profit_pct", "max_position_usd", "min_score")},
            "tuning": (last or {}).get("reason") or "",
            "curve": (book.get("equity") or [])[-60:],
            "halt": bool(book.get("halt")),
        })
    rows.sort(key=lambda row: (-row["pnl_pct"], row["drawdown"], row["name"]))
    for index, row in enumerate(rows, start=1):
        row["rank"] = index
    return rows


def _marked(book: dict) -> float:
    total = float(book.get("cash") or 0)
    for raw in book.get("positions") or []:
        if not isinstance(raw, dict):
            continue
        try:
            price = float(raw.get("last_price") or 0)
            entry = float(raw.get("entry_price") or 0)
            qty = float(raw.get("qty") or 0)
        except (TypeError, ValueError):
            continue
        if entry <= 0:
            continue
        total += max(0.0, qty * price)
    return total


def annotate(snap, now: float, feed, smart) -> None:
    snap.pump_new = bool(feed and feed.has_new(snap.mint, now))
    snap.pump_migrated = bool(feed and feed.has_migration(snap.mint, now))
    snap.smart_hit = bool(smart and smart.has(snap.mint, now))


def consider(book: dict, snap, settings, now: float, smart_status: str):
    if book.get("halt"):
        return None
    params = Params(settings, book.get("params") or {})
    name = book["name"]
    if name == "momentum":
        return MemecoinMomentum().evaluate(snap, params)
    if name == "smart" and smart_status == "sem chave Helius":
        return None
    reason = _idea(name, snap, params)
    if reason:
        return _signal(snap, False, 0, reason, now)
    gate = _safety(snap, params)
    if gate:
        return _signal(snap, False, 0, gate, now)
    return _signal(snap, True, 70, f"aprovado {name}", now)


def _idea(name: str, snap, params) -> str | None:
    age = snap.age_min
    liq = snap.liquidity_usd or 0
    dex = (snap.dex_id or "").lower()
    if name == "sniper":
        fresh = snap.pump_new or (age is not None and age <= 12)
        if not fresh:
            return "sniper: não é lançamento novo"
        if (snap.buys_m5 or 0) < 12:
            return "sniper: poucas compras rápidas"
        if liq < 2000:
            return "sniper: liquidez curta"
        return None
    if name == "graduation":
        migrated = snap.pump_migrated or dex in _MIGRATED
        near = dex in {"pumpfun", "pump"} and snap.fdv_usd and 40000 <= snap.fdv_usd <= 120000
        if not migrated and not near:
            return "graduation: ainda na curva"
        if age is not None and age > 240:
            return "graduation: tarde demais"
        if liq < 4000:
            return "graduation: liquidez curta"
        return None
    if name == "dip":
        if age is None or age < 180:
            return "dip: par ainda novo"
        if snap.change_m5 is None or not -15 <= snap.change_m5 <= -3:
            return "dip: sem queda curta"
        if snap.change_h1 is not None and snap.change_h1 < -30:
            return "dip: queda longa demais"
        if liq < 20000:
            return "dip: liquidez curta"
        return None
    if name == "breakout":
        if liq <= 0 or (snap.volume_h1 or 0) / liq < 0.7:
            return "breakout: volume fraco"
        if snap.change_m5 is None or not 3 <= snap.change_m5 <= 30:
            return "breakout: movimento fora da faixa"
        if (snap.buys_h1 or 0) + (snap.sells_h1 or 0) < 80:
            return "breakout: poucas transações"
        return None
    if name == "smart":
        if not getattr(snap, "smart_hit", False):
            return "smart: sem compra recente das carteiras"
        if liq < 3000:
            return "smart: liquidez curta"
        return None
    if name == "conservative":
        if liq < 40000:
            return "conservador: liquidez baixa"
        if age is None or not 90 <= age <= 24 * 60:
            return "conservador: idade fora da faixa"
        if (snap.volume_h1 or 0) < 15000:
            return "conservador: volume baixo"
        if snap.change_m5 is None or snap.change_m5 > 15 or snap.change_m5 < -8:
            return "conservador: movimento forte"
        score = MemecoinMomentum().score(snap, params)
        if score < params.min_score:
            return f"conservador: nota {score:.0f}"
        return None
    return "estratégia desconhecida"


def _safety(snap, params) -> str | None:
    if not snap.checked:
        return "filtros de segurança pendentes"
    return MemecoinMomentum().safety_fail(snap, params)


def _signal(snap, approved, score, reason, now):
    from .models import Signal
    return Signal(snap.mint, snap.symbol, approved, score, reason, now or snap.ts)


def tune(book: dict, now: float, interval_sec: float) -> dict | None:
    if book.get("halt"):
        return None
    if now - float(book.get("tuned_at") or 0) < interval_sec:
        return None
    book["tuned_at"] = now
    sells = [t for t in book.get("trades") or [] if t.get("side") == "sell" and _num(t.get("pnl_usd")) is not None][-12:]
    params = book.setdefault("params", {})
    changes = {}
    if len(sells) < 4:
        reason = "poucos trades para afinar"
    else:
        wins = sum(1 for t in sells if float(t["pnl_usd"]) > 0)
        rate = wins / len(sells)
        if rate < 0.4:
            changes["stop_loss_pct"] = _nudge(params, "stop_loss_pct", -1)
            changes["min_score"] = _nudge(params, "min_score", 2)
            reason = f"acerto {round(rate*100)}% baixo: stop mais curto e nota mais alta"
        elif rate > 0.6:
            changes["take_profit_pct"] = _nudge(params, "take_profit_pct", 4)
            reason = f"acerto {round(rate*100)}% alto: alvo mais longe"
        else:
            reason = f"acerto {round(rate*100)}% estável"
    changes = {k: v for k, v in changes.items() if v is not None}
    entry = {"ts": now, "reason": reason, "changes": changes}
    book.setdefault("tunings", []).append(entry)
    del book["tunings"][:-8]
    return entry


def _nudge(params: dict, key: str, delta: float):
    low, high = _bounds()[key]
    current = float(params.get(key) or low)
    nxt = min(high, max(low, current + delta))
    if abs(nxt - current) < 1e-9:
        return None
    params[key] = round(nxt, 2)
    return params[key]


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def positions_of(book: dict) -> dict[str, Position]:
    out = {}
    for raw in book.get("positions") or []:
        try:
            pos = Position.from_dict(raw)
        except (KeyError, TypeError, ValueError):
            continue
        out[pos.mint] = pos
    return out


def store_positions(book: dict, mapping: dict) -> None:
    book["positions"] = [pos.to_dict() for pos in list(mapping.values())[:3]]


def remember_equity(book: dict, equity: float, now: float) -> None:
    book["peak"] = max(float(book.get("peak") or equity), equity)
    rows = book.setdefault("equity", [])
    if rows and now - float(rows[-1].get("t") or 0) < 900:
        rows[-1] = {"t": round(now, 3), "equity": round(equity, 4)}
    else:
        rows.append({"t": round(now, 3), "equity": round(equity, 4)})
    del rows[-160:]


def public_view(tour: dict, now: float, helius: str, pump: str) -> dict:
    ranked = rank(tour)
    end = float(tour.get("started_at") or now) + int(tour.get("days") or 6) * 86400
    return {
        "started_at": tour.get("started_at"),
        "ends_at": end,
        "seconds_left": max(0, int(end - now)),
        "frozen": bool(tour.get("frozen")),
        "winner": tour.get("winner") or "",
        "leader": ranked[0]["name"] if ranked else "",
        "helius": helius,
        "pump": pump,
        "books": ranked,
    }

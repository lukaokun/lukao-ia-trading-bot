"""Cadeia de decisão dos cinco agentes do painel. Só factos do motor."""

from __future__ import annotations

AGENTS = (
    ("scanner", "Scanner"),
    ("analista", "Analista"),
    ("executor", "Executor"),
    ("risco", "Risco"),
    ("laboratorio", "Laboratório"),
)
BTC_HALVE_PCT = 2.0
MAJORS_URL = (
    "https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd"
    "&ids=bitcoin,ethereum,solana&price_change_percentage=1h,24h&per_page=3&page=1"
)
_MAJORS = {"bitcoin": "BTC", "ethereum": "ETH", "solana": "SOL"}


def empty_agents() -> dict:
    return {
        key: {
            "passes": 0, "kills": 0, "blocks": 0, "hits": 0, "misses": 0,
            "last": "", "last_ts": 0.0, "verb": "", "reasons": {}, "seen": [],
        }
        for key, _name in AGENTS
    }


def ensure_agents(state) -> dict:
    current = state.agents if isinstance(getattr(state, "agents", None), dict) else {}
    fresh = empty_agents()
    for key, slot in fresh.items():
        raw = current.get(key) if isinstance(current.get(key), dict) else {}
        slot["passes"] = _int(raw.get("passes"))
        slot["kills"] = _int(raw.get("kills"))
        slot["blocks"] = _int(raw.get("blocks"))
        slot["hits"] = _int(raw.get("hits"))
        slot["misses"] = _int(raw.get("misses"))
        slot["last"] = str(raw.get("last") or "")[:90]
        slot["last_ts"] = _float(raw.get("last_ts")) or 0.0
        slot["verb"] = str(raw.get("verb") or "")[:8]
        reasons = raw.get("reasons") if isinstance(raw.get("reasons"), dict) else {}
        slot["reasons"] = {str(k)[:24]: _int(v) for k, v in list(reasons.items())[:6]}
        seen = raw.get("seen") if isinstance(raw.get("seen"), list) else []
        slot["seen"] = [str(item)[:48] for item in seen[:12]]
    state.agents = fresh
    if not isinstance(getattr(state, "chains", None), list):
        state.chains = []
    state.chain_n = _int(getattr(state, "chain_n", 0))
    return fresh


def export_agents(agents: dict) -> dict:
    ensure_box = empty_agents()
    if not isinstance(agents, dict):
        return ensure_box
    for key, slot in ensure_box.items():
        raw = agents.get(key) if isinstance(agents.get(key), dict) else {}
        slot["passes"] = _int(raw.get("passes"))
        slot["kills"] = _int(raw.get("kills"))
        slot["blocks"] = _int(raw.get("blocks"))
        slot["hits"] = _int(raw.get("hits"))
        slot["misses"] = _int(raw.get("misses"))
        slot["last"] = str(raw.get("last") or "")[:90]
        slot["last_ts"] = _float(raw.get("last_ts")) or 0.0
        slot["verb"] = str(raw.get("verb") or "")[:8]
        reasons = raw.get("reasons") if isinstance(raw.get("reasons"), dict) else {}
        slot["reasons"] = {str(k)[:24]: _int(v) for k, v in list(reasons.items())[:6]}
        seen = raw.get("seen") if isinstance(raw.get("seen"), list) else []
        slot["seen"] = [str(item)[:48] for item in seen[:12]]
    return ensure_box


def export_chains(chains) -> list:
    out = []
    for chain in list(chains or [])[-20:]:
        if not isinstance(chain, dict):
            continue
        steps = []
        for step in list(chain.get("steps") or [])[:14]:
            if not isinstance(step, dict):
                continue
            steps.append({
                "agent": str(step.get("agent") or "")[:16],
                "ok": bool(step.get("ok")),
                "verb": str(step.get("verb") or "")[:8],
                "text": str(step.get("text") or "")[:90],
                "ts": _float(step.get("ts")) or 0.0,
            })
        out.append({
            "id": _int(chain.get("id")),
            "ts": _float(chain.get("ts")) or 0.0,
            "mint": str(chain.get("mint") or "")[:48],
            "symbol": str(chain.get("symbol") or "")[:16],
            "outcome": str(chain.get("outcome") or "")[:12],
            "steps": steps,
        })
    return out


def market_bits(snap) -> dict:
    out = {}
    for key, attr in (("px", "price"), ("mc", "fdv_usd"), ("ch", "change_h1"), ("vol", "volume_h1"), ("liq", "liquidity_usd")):
        value = getattr(snap, attr, None)
        if isinstance(value, (int, float)) and value == value and abs(value) < 1e15:
            out[key] = round(float(value), 8 if key == "px" else 2)
    return out


def note(state, agent: str, ok: bool, text: str, now: float, mint: str = "", verb: str | None = None) -> None:
    ensure_agents(state)
    slot = state.agents.get(agent)
    if slot is None:
        return
    if verb not in {"pass", "kill", "block"}:
        verb = "pass" if ok else "kill"
    _apply(slot, verb, text, now, mint if verb == "pass" else "")


def note_sell(state, mint: str, pnl) -> None:
    value = _float(pnl)
    if value is None or not mint:
        return
    ensure_agents(state)
    for slot in state.agents.values():
        if mint not in slot["seen"]:
            continue
        if value > 0:
            slot["hits"] += 1
        elif value < 0:
            slot["misses"] += 1
        slot["seen"] = [item for item in slot["seen"] if item != mint]


def trace_deferred(state, snap, reason: str, now: float) -> None:
    ensure_agents(state)
    steps = [
        _step("scanner", True, f"viu {getattr(snap, 'symbol', '?')}", now),
        _step("analista", False, reason or "adiado", now, "block"),
    ]
    _commit(state, snap, steps, "block", now)


def trace_candidate(state, strategy, snap, signal, params, now, majors, risk, equity, cash, open_count, exposure, paused, killed, held, cooling) -> float:
    """Devolve o tamanho paper a usar. Zero se a cadeia não chega a comprar."""
    ensure_agents(state)
    steps = []
    if snap.price is None or snap.price <= 0:
        steps.append(_step("scanner", False, "preço ausente", now))
        _commit(state, snap, steps, "kill", now)
        return 0.0
    steps.append(_step("scanner", True, f"viu {snap.symbol}", now))
    if getattr(snap, "smart_hit", False):
        steps.append(_step("analista", True, "carteira seguida comprou", now))
    hard = strategy.hard_fail(snap, params)
    if hard:
        steps.append(_step("analista", False, hard, now))
        _commit(state, snap, steps, "kill", now)
        return 0.0
    rug = _rug_block(snap, params)
    if rug:
        steps.append(_step("analista", False, rug, now))
        _commit(state, snap, steps, "kill", now)
        return 0.0
    if snap.checked:
        safety = _safety(snap, params)
        steps.extend(_step("analista", ok, text, now) for ok, text in safety)
        if safety and not safety[-1][0]:
            _commit(state, snap, steps, "kill", now)
            return 0.0
    if not signal.approved:
        steps.append(_step("analista", False, signal.reason or "recusado", now))
        _commit(state, snap, steps, "kill", now)
        return 0.0
    steps.append(_step("analista", True, signal.reason or "aprovado", now))
    scale, chief = _chief(majors)
    steps.append(_step("risco", scale == 1.0, chief, now, "pass" if scale == 1.0 else "block"))
    size, why = risk.size_usd(equity, cash, snap.liquidity_usd, open_count, exposure, params)
    sized = round(size * scale, 4) if size > 0 else 0.0
    if size <= 0:
        steps.append(_step("risco", False, why, now, "block"))
        sized = 0.0
    elif sized < params.min_position_usd:
        steps.append(_step("risco", False, "metade abaixo do mínimo", now, "block"))
        sized = 0.0
    else:
        steps.append(_step("risco", True, f"${sized:.2f} teto ${params.max_position_usd:.0f}", now, "pass"))
    if paused:
        steps.append(_step("executor", False, "pausa", now, "block"))
        sized = 0.0
    elif killed:
        steps.append(_step("executor", False, "trava", now, "block"))
        sized = 0.0
    elif held:
        steps.append(_step("executor", False, "já em posição", now, "block"))
        sized = 0.0
    elif cooling:
        steps.append(_step("executor", False, "cooldown", now, "block"))
        sized = 0.0
    elif sized <= 0:
        steps.append(_step("executor", False, "sem tamanho", now, "block"))
    else:
        steps.append(_step("executor", True, f"comprou ${sized:.2f}", now, "pass"))
        steps.append(_step("risco", True, f"stop {params.stop_loss_pct:.0f}% armado", now, "pass"))
    outcome = "fill" if sized > 0 else "block"
    _commit(state, snap, steps, outcome, now)
    return sized


def parse_majors(data) -> dict:
    if not isinstance(data, list):
        return {}
    out = {}
    for row in data[:6]:
        if not isinstance(row, dict):
            continue
        sym = _MAJORS.get(str(row.get("id") or ""))
        price = row.get("current_price")
        if not sym or not isinstance(price, (int, float)) or not price == price:
            continue
        h1 = row.get("price_change_percentage_1h_in_currency")
        h24 = row.get("price_change_percentage_24h_in_currency")
        if not isinstance(h24, (int, float)):
            h24 = row.get("price_change_percentage_24h")
        out[sym] = {
            "usd": round(float(price), 4 if price < 1000 else 2),
            "h1": round(float(h1), 3) if isinstance(h1, (int, float)) and h1 == h1 else None,
            "h24": round(float(h24), 3) if isinstance(h24, (int, float)) and h24 == h24 else None,
        }
    return out


def public_agents(state) -> list:
    ensure_agents(state)
    rows = []
    for key, name in AGENTS:
        slot = state.agents[key]
        decided = slot["hits"] + slot["misses"]
        rows.append({
            "id": key,
            "name": name,
            "verb": slot["verb"],
            "last": slot["last"],
            "ts": slot["last_ts"],
            "passes": slot["passes"],
            "kills": slot["kills"],
            "blocks": slot["blocks"],
            "hit": round(100.0 * slot["hits"] / decided, 1) if decided else None,
            "reasons": [{"name": k, "n": v} for k, v in slot["reasons"].items()],
        })
    return rows


def _rug_block(snap, params) -> str:
    if not params.require_rugcheck:
        return ""
    if snap.rugcheck_danger is True:
        return "rugcheck reportou perigo"
    if snap.rugcheck_score is None or snap.rugcheck_danger is None:
        return "rugcheck ausente ou incompleto"
    if snap.rugcheck_score > params.rugcheck_max_score:
        return f"rugcheck {snap.rugcheck_score:.0f} acima de {params.rugcheck_max_score:.0f}"
    return ""


def _safety(snap, params) -> list[tuple[bool, str]]:
    if params.min_lp_locked_pct > 0:
        if snap.lp_locked_pct is None:
            return [(False, "lp lock ausente")]
        if snap.lp_locked_pct < params.min_lp_locked_pct:
            return [(False, f"lp lock {snap.lp_locked_pct:.0f}% abaixo de {params.min_lp_locked_pct:.0f}%")]
    if not snap.report_ok:
        return [(False, snap.report_reason or "relatório rugcheck indisponível")]
    for flag, text in (
        ("freeze", "freeze authority ativa"),
        ("mint_auth", "mint authority ativa"),
        ("transfer_fee", "transfer fee ativa"),
        ("permanent_delegate", "permanent delegate"),
        ("non_transferable", "token não transferível"),
        ("rugged", "token marcado rugged"),
    ):
        if getattr(snap, flag, False):
            return [(False, text)]
    passed = [(True, "lp, relatório e autoridades ok")]
    if snap.insiders is None:
        return passed + [(False, "cluster indisponível")]
    if snap.insiders > params.max_insiders:
        return passed + [(False, f"cluster de insiders {snap.insiders} acima de {params.max_insiders}")]
    passed.append((True, f"insiders {snap.insiders}"))
    if snap.creator_rugged:
        return passed + [(False, "histórico do criador com rugs")]
    if getattr(params, "goplus_enabled", False) and snap.goplus_ok is not True:
        return passed + [(False, snap.goplus_reason or "goplus indisponível")]
    if getattr(params, "goplus_enabled", False):
        passed.append((True, "goplus limpo"))
    if params.sell_test_enabled and snap.sell_ok is not True:
        return passed + [(False, snap.sell_reason or "sell test falhou")]
    if params.sell_test_enabled:
        passed.append((True, "sell test ok"))
    return passed


def _chief(majors) -> tuple[float, str]:
    row = (majors or {}).get("BTC") if isinstance(majors, dict) else None
    h1 = row.get("h1") if isinstance(row, dict) else None
    if not isinstance(h1, (int, float)):
        return 1.0, "sem cotação BTC 1h"
    if abs(h1) >= BTC_HALVE_PCT:
        return 0.5, f"BTC 1h {h1:+.1f}% reduz a metade"
    return 1.0, f"BTC 1h {h1:+.1f}% tamanho cheio"


def _step(agent, ok, text, now, verb: str | None = None) -> dict:
    if verb not in {"pass", "kill", "block"}:
        verb = "pass" if ok else "kill"
    return {"agent": agent, "ok": bool(ok), "verb": verb, "text": str(text)[:90], "ts": now}


def _commit(state, snap, steps, outcome, now) -> None:
    final: dict[str, dict] = {}
    for step in steps:
        final[step["agent"]] = step
    mint = str(getattr(snap, "mint", "") or "")
    for agent, step in final.items():
        slot = state.agents.get(agent)
        if slot is None:
            continue
        remember = mint if step.get("verb") == "pass" else ""
        _apply(slot, step.get("verb") or "kill", step["text"], now, remember)
    state.chain_n = _int(getattr(state, "chain_n", 0)) + 1
    state.chains.append({
        "id": state.chain_n,
        "ts": now,
        "mint": mint[:48],
        "symbol": str(getattr(snap, "symbol", "") or "")[:16],
        "outcome": outcome,
        "steps": steps[-14:],
    })
    del state.chains[:-20]


def _apply(slot, verb, text, now, mint: str) -> None:
    if verb == "pass":
        slot["passes"] += 1
    elif verb == "block":
        slot["blocks"] += 1
    else:
        slot["kills"] += 1
        label = str(text)[:24] or "outro"
        reasons = slot["reasons"]
        if label not in reasons and len(reasons) >= 6:
            label = "outro"
        reasons[label] = _int(reasons.get(label)) + 1
    slot["last"] = str(text)[:90]
    slot["last_ts"] = now
    slot["verb"] = verb
    if mint and mint not in slot["seen"]:
        slot["seen"].append(mint)
        del slot["seen"][:-12]


def _int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _float(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number

# -*- coding: utf-8 -*-
"""Agentes extra do SpiderBot (MODO OBSERVACAO).
Nunca compram, vendem nem bloqueiam nada: so leem ficheiros do proprio bot
(trades.csv, percursos.jsonl, listas de carteiras) e resumem no painel."""
import csv
import json
import os
import time

_DIR = os.path.dirname(os.path.abspath(__file__))
_CACHE = {"t": 0.0, "v": []}
_TTL = 120.0


def _f(x, d=None):
    try:
        return float(x)
    except Exception:
        return d


def _linhas():
    out = []
    try:
        with open(os.path.join(_DIR, "trades.csv"), newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                out.append(r)
    except Exception:
        pass
    return out


def _vendas(linhas):
    return [r for r in linhas if (r.get("tipo") or "").upper().startswith("VENDA")]


def _percursos():
    out = []
    try:
        with open(os.path.join(_DIR, "percursos.jsonl"), encoding="utf-8") as fh:
            for ln in fh:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    d = json.loads(ln)
                except Exception:
                    continue
                out.append({"pont": _f(d.get("pontuacao")), "fim": d.get("fim"),
                            "liq0": _f(d.get("liq0")), "liq_fim": _f(d.get("liq_fim")),
                            "ts": _f(d.get("ts"))})
    except Exception:
        pass
    return out


def _faixa(p):
    if p is None:
        return "?"
    return "<70" if p < 70 else ("70-79" if p < 80 else "80+")


def auditor(vendas):
    pn = []
    for r in vendas:
        x = _f(r.get("pnl_pct"))
        if x is not None:
            pn.append((x, r))
    n = len(pn)
    if n < 5:
        return "a recolher dados (%d vendas)" % n
    vals = [x for x, _ in pn]
    acerto = 100.0 * sum(1 for x in vals if x > 0) / n
    exp = sum(vals) / n
    mot = {}
    fx = {}
    for x, r in pn:
        k = ((r.get("motivo") or "?").split("[")[0].split()[0] or "?")
        mot.setdefault(k, []).append(x)
        fx.setdefault(_faixa(_f(r.get("pontuacao"))), []).append(x)
    pior = min(mot.items(), key=lambda kv: sum(kv[1]))
    melhor = max(fx.items(), key=lambda kv: sum(kv[1]) / len(kv[1]))
    return "%d vendas - acerto %.0f%% - expectativa %+.1f%%/trade - pior saida: %s (%d) - melhor score: %s" % (
        n, acerto, exp, pior[0], len(pior[1]), melhor[0])


def seguranca(perc):
    com = [p for p in perc if p.get("fim")]
    if len(com) < 5:
        return "a recolher dados (%d tokens)" % len(com)
    rug = [p for p in com if str(p["fim"]).lower() == "rug"]
    alto = [p for p in com if (p.get("pont") or 0) >= 80]
    rug_alto = [p for p in alto if str(p["fim"]).lower() == "rug"]
    t = "%d/%d tokens acabaram em rug (%.0f%%)" % (len(rug), len(com), 100.0 * len(rug) / len(com))
    if alto:
        t += " - com score 80+: %.0f%%" % (100.0 * len(rug_alto) / len(alto))
    return t


def liquidez(linhas):
    sl = [_f(r.get("slippage_total_pct")) for r in linhas]
    sl = [x for x in sl if x is not None]
    lq = sorted(x for x in (_f(r.get("liquidez_us")) for r in linhas) if x)
    if len(sl) < 3 and len(lq) < 3:
        return "a recolher dados"
    t = []
    if sl:
        t.append("slippage medio %.2f%%" % (sum(sl) / len(sl)))
    if lq:
        t.append("liquidez mediana $%s" % format(int(lq[len(lq) // 2]), ","))
        t.append("%d com menos de $10k" % sum(1 for x in lq if x < 10000))
    return " - ".join(t)


def smart_money():
    def tam(nome):
        try:
            with open(os.path.join(_DIR, nome), encoding="utf-8") as fh:
                d = json.load(fh)
            if isinstance(d, dict):
                for k in ("carteiras", "wallets", "items", "candidatas"):
                    if isinstance(d.get(k), (list, dict)):
                        return len(d[k])
            return len(d)
        except Exception:
            return None
    a, b = tam("wallet_watchlist.json"), tam("carteiras_candidatas.json")
    return "%s carteiras seguidas - %s candidatas (observacao)" % (
        "?" if a is None else a, "?" if b is None else b)


def regime(vendas, perc):
    pn = [_f(r.get("pnl_pct")) for r in vendas]
    pn = [x for x in pn if x is not None][-8:]
    agora = time.time()
    rec = [p for p in perc if p.get("fim") and p.get("ts") and agora - p["ts"] < 86400]
    rug24 = 100.0 * sum(1 for p in rec if str(p["fim"]).lower() == "rug") / len(rec) if rec else None
    if len(pn) < 5:
        return "a recolher dados"
    media = sum(pn) / len(pn)
    com = [p for p in perc if p.get("fim")]
    base = 100.0 * sum(1 for p in com if str(p["fim"]).lower() == "rug") / len(com) if com else None
    fraco = (media < -5.0) or all(x <= 0 for x in pn[-5:]) or (
        rug24 is not None and base is not None and len(rec) >= 10 and rug24 > base + 10.0)
    t = "FRACO - pausa sugerida (so observacao)" if fraco else "normal"
    t += " - ultimas %d vendas: %+.1f%% em media" % (len(pn), media)
    if rug24 is not None:
        t += " - rug 24h: %.0f%%" % rug24
    return t


def resumo():
    if time.time() - _CACHE["t"] < _TTL and _CACHE["v"]:
        return _CACHE["v"]
    linhas = _linhas()
    vendas = _vendas(linhas)
    perc = _percursos()
    out = []
    for nome, fn in (("Auditor", lambda: auditor(vendas)), ("Seguranca", lambda: seguranca(perc)),
                     ("Liquidez", lambda: liquidez(linhas)), ("Smart money", smart_money),
                     ("Regime", lambda: regime(vendas, perc))):
        try:
            d = fn()
        except Exception as e:
            d = "indisponivel (%s)" % type(e).__name__
        out.append({"nome": nome, "detalhe": d})
    _CACHE["t"] = time.time()
    _CACHE["v"] = out
    return out

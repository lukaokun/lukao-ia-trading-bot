#!/usr/bin/env python3
# Verifica se ha condicoes para considerar dinheiro real. So leitura; nao liga nada.
import json, os, sys, time, urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
MIN_TRADES = 200
MIN_COTACOES = 30
MAX_SEM_ROTA_PCT = 10.0
MIN_RAM_LIVRE_MB = 150


def get(url):
    with urllib.request.urlopen(url, timeout=25) as r:
        return json.loads(r.read().decode("utf-8"))


def ler(p, pad):
    try:
        with open(os.path.join(BASE, p), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return pad


def ram_livre_mb():
    try:
        for linha in open("/proc/meminfo"):
            if linha.startswith("MemAvailable:"):
                return int(linha.split()[1]) // 1024
    except Exception:
        pass
    return 0


def main():
    e = get("http://127.0.0.1:8000/api/estado")
    s = e.get("stats") or {}
    fechados = int(s.get("fechados") or 0)
    realizado = float(s.get("realizado") or 0)
    exp_sim = realizado / fechados if fechados else 0.0
    trades = [t for t in (e.get("trades") or []) if t.get("tipo") == "COMPRA"]
    valores = [float(t.get("valor_usd") or 0) for t in trades if t.get("valor_usd")]
    valor_medio = sum(valores) / len(valores) if valores else 5.0
    r = ler("sombra_resumo.json", {})
    c = r.get("compra") or {}
    v = r.get("venda") or {}
    cc = c.get("custo_medio_pct")
    cv = v.get("custo_medio_pct")
    extra = None
    exp_adj = None
    if cc is not None and cv is not None:
        extra = (cc + cv) / 100.0 * valor_medio
        exp_adj = exp_sim - extra
    cfg = ler("config_operacoes.json", {})
    ram = ram_livre_mb()
    criterios = [
        ("Trades simulados fechados >= %d" % MIN_TRADES, fechados >= MIN_TRADES, "%d" % fechados),
        ("Expectativa simulada por trade > 0", exp_sim > 0, "%.3f USD" % exp_sim),
        ("Cotacoes reais de compra >= %d" % MIN_COTACOES, (c.get("n") or 0) >= MIN_COTACOES, "%s" % (c.get("n") or 0)),
        ("Cotacoes reais de venda >= %d" % MIN_COTACOES, (v.get("n") or 0) >= MIN_COTACOES, "%s" % (v.get("n") or 0)),
        ("Vendas sem rota real <= %.0f%%" % MAX_SEM_ROTA_PCT,
         v.get("sem_rota_pct") is not None and v["sem_rota_pct"] <= MAX_SEM_ROTA_PCT,
         "%s%%" % v.get("sem_rota_pct")),
        ("Expectativa depois do custo real > 0", exp_adj is not None and exp_adj > 0,
         "n/d" if exp_adj is None else "%.3f USD (custo extra %.3f)" % (exp_adj, extra)),
        ("RAM livre no servidor >= %d MB" % MIN_RAM_LIVRE_MB, ram >= MIN_RAM_LIVRE_MB, "%d MB" % ram),
        ("Travao de emergencia ativo na config", bool(cfg.get("emergency_stop_enabled")), str(cfg.get("emergency_stop_enabled"))),
    ]
    ok = all(x[1] for x in criterios)
    out = {"quando": time.strftime("%Y-%m-%d %H:%M:%S"), "pronto": ok,
           "criterios": [{"nome": n, "ok": b, "valor": val} for n, b, val in criterios],
           "live_trading_enabled": bool(cfg.get("live_trading_enabled")),
           "nota": "Esta verificacao nao liga dinheiro real; so diz se os numeros o justificam."}
    tmp = os.path.join(BASE, "prontidao.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(BASE, "prontidao.json"))
    print("PRONTIDAO PARA DINHEIRO REAL:", "SIM" if ok else "AINDA NAO")
    for n, b, val in criterios:
        print(("  [OK] " if b else "  [  ] ") + n + "  ->  " + val)
    print("  live_trading_enabled =", cfg.get("live_trading_enabled"))
    return 0


if __name__ == "__main__":
    sys.exit(main())

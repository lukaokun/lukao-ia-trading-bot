#!/usr/bin/env python3
# MODO SOMBRA - so leitura. Le os trades simulados do bot (127.0.0.1:8000/api/estado)
# e pede cotacoes reais ao Jupiter para medir o custo real vs simulado.
# NUNCA assina nem envia transacoes; nao le chaves de carteira; nao toca no bot.
import json, math, os, sys, time, urllib.request, urllib.parse, urllib.error

BASE = os.path.dirname(os.path.abspath(__file__))
ESTADO_URL = "http://127.0.0.1:8000/api/estado"
QUOTE_URL = "https://api.jup.ag/swap/v1/quote"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
SOL = "So11111111111111111111111111111111111111112"
LOG = os.path.join(BASE, "sombra_log.jsonl")
EST = os.path.join(BASE, "sombra_estado.json")
RES = os.path.join(BASE, "sombra_resumo.json")
INTERVALO = 15
ESPACO = 1.3


def chave():
    try:
        with open(os.path.join(BASE, "chaves_locais.json"), "r", encoding="utf-8") as f:
            return str(json.load(f).get("jupiter_api_key", "") or "")
    except Exception:
        return ""


def get_json(url, headers=None, timeout=25):
    rq = urllib.request.Request(url, headers=headers or {"User-Agent": "sombra/1"})
    with urllib.request.urlopen(rq, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def cotar(entrada, saida, quantidade, key):
    q = urllib.parse.urlencode({"inputMint": entrada, "outputMint": saida,
                                "amount": str(int(quantidade)), "slippageBps": "300"})
    h = {"User-Agent": "sombra/1"}
    if key:
        h["x-api-key"] = key
    t0 = time.time()
    try:
        j = get_json(QUOTE_URL + "?" + q, h)
        rota = []
        for p in j.get("routePlan", [])[:3]:
            rota.append((p.get("swapInfo") or {}).get("label"))
        return {"ok": True, "out": int(j.get("outAmount", 0)),
                "impacto_raw": j.get("priceImpactPct"), "rota": rota,
                "ms": int((time.time() - t0) * 1000)}
    except urllib.error.HTTPError as e:
        corpo = ""
        try:
            corpo = e.read().decode("utf-8", "ignore")[:140]
        except Exception:
            pass
        return {"ok": False, "erro": "http_%d" % e.code, "detalhe": corpo,
                "ms": int((time.time() - t0) * 1000)}
    except Exception as e:
        return {"ok": False, "erro": type(e).__name__,
                "ms": int((time.time() - t0) * 1000)}


def ler_json(p, padrao):
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return padrao


def gravar_json(p, d):
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, p)


def media(a):
    return sum(a) / len(a) if a else None


def mediana(a):
    s = sorted(a)
    return s[len(s) // 2] if s else None


def resumo():
    compras, vendas = [], []
    try:
        with open(LOG, "r", encoding="utf-8") as f:
            for linha in f:
                try:
                    r = json.loads(linha)
                except Exception:
                    continue
                (compras if r.get("tipo") == "COMPRA" else vendas).append(r)
    except Exception:
        pass
    def stats(L, campo):
        ok = [r for r in L if r.get("ok")]
        v = [r[campo] for r in ok if r.get(campo) is not None]
        return {"n": len(L), "com_rota": len(ok),
                "sem_rota_pct": round(100.0 * (len(L) - len(ok)) / len(L), 1) if L else None,
                "custo_medio_pct": round(media(v), 2) if v else None,
                "custo_mediano_pct": round(mediana(v), 2) if v else None,
                "pior_pct": round(max(v), 2) if v else None,
                "latencia_media_ms": int(media([r.get("ms", 0) for r in ok])) if ok else None}
    d = {"atualizado": time.strftime("%Y-%m-%d %H:%M:%S"),
         "compra": stats(compras, "custo_extra_pct"),
         "venda": stats(vendas, "custo_extra_pct")}
    gravar_json(RES, d)


def teste(key):
    r = cotar(USDC, SOL, 5 * 10 ** 6, key)
    print("teste cotacao 5 USDC -> SOL:", json.dumps(r, ensure_ascii=False))
    return 0 if r.get("ok") else 1


def ciclo(key, est):
    j = get_json(ESTADO_URL)
    trades = j.get("trades") or []
    visto = set(est.get("visto", []))
    decs = est.get("dec", {})
    primeiro = not est.get("iniciado")
    novos = []
    for t in reversed(trades):
        tid = "%s|%s|%s" % (t.get("data_hora"), t.get("tipo"), t.get("mint"))
        if tid in visto:
            continue
        if primeiro:
            visto.add(tid)
            continue
        novos.append((tid, t))
    for tid, t in novos:
        tent = est.setdefault("tent", {})
        tokens = float(t.get("tokens") or 0)
        valor = float(t.get("valor_usd") or 0)
        mint = t.get("mint")
        reg = {"quando": time.strftime("%Y-%m-%d %H:%M:%S"), "trade": t.get("data_hora"),
               "tipo": t.get("tipo"), "simbolo": t.get("simbolo"), "mint": mint,
               "valor_sim_usd": valor, "motivo": t.get("motivo")}
        if t.get("tipo") == "COMPRA" and valor > 0 and tokens > 0:
            c = cotar(USDC, mint, valor * 10 ** 6, key)
            reg.update(c)
            if c.get("ok") and c["out"] > 0:
                dec = int(round(math.log10(c["out"] / tokens)))
                dec = max(0, min(12, dec))
                decs[mint] = dec
                razao = (c["out"] / 10 ** dec) / tokens
                reg["dec"] = dec
                reg["tokens_real_vs_sim"] = round(razao, 4)
                reg["custo_extra_pct"] = round((1 - razao) * 100, 2)
        elif t.get("tipo") == "VENDA" and tokens > 0 and valor > 0:
            dec = decs.get(mint, 6)
            c = cotar(mint, USDC, tokens * 10 ** dec, key)
            reg.update(c)
            if c.get("ok") and c["out"] > 0:
                real = c["out"] / 10 ** 6
                reg["valor_real_usd"] = round(real, 4)
                reg["custo_extra_pct"] = round((1 - real / valor) * 100, 2)
        else:
            visto.add(tid)
            continue
        if not reg.get("ok") and reg.get("erro") == "http_429" and tent.get(tid, 0) < 3:
            tent[tid] = tent.get(tid, 0) + 1
            time.sleep(20)
            continue
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(reg, ensure_ascii=False) + "\n")
        visto.add(tid)
        time.sleep(ESPACO)
    est["visto"] = list(visto)[-800:]
    est["dec"] = dict(list(decs.items())[-400:])
    est["iniciado"] = True
    est["ultimo_ciclo"] = time.strftime("%Y-%m-%d %H:%M:%S")
    gravar_json(EST, est)
    if novos:
        resumo()


def main():
    key = chave()
    if "--teste" in sys.argv:
        sys.exit(teste(key))
    est = ler_json(EST, {})
    while True:
        try:
            ciclo(key, est)
        except Exception as e:
            print("ciclo falhou:", type(e).__name__, str(e)[:120], flush=True)
        time.sleep(INTERVALO)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
# Arquiva (csv.gz) e remove da base ativa os snapshots de mercado com mais de N dias.
# Seguro: so apaga depois de confirmar que o arquivo tem o mesmo numero de linhas.
import csv, datetime, gzip, json, os, sqlite3, sys, time

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "smart_filters_market.db")
ARQ = os.path.join(BASE, "arquivo")
dias = 7
if "--dias" in sys.argv:
    dias = int(sys.argv[sys.argv.index("--dias") + 1])
corte = (datetime.datetime.utcnow() - datetime.timedelta(days=dias)).strftime("%Y-%m-%dT%H:%M:%S.000Z")

con = sqlite3.connect(DB, timeout=30)
con.execute("PRAGMA busy_timeout=30000")
total = con.execute("select count(*) from market_snapshots where observed_at_utc < ?", (corte,)).fetchone()[0]
print("corte", corte, "linhas a arquivar:", total, flush=True)
if total == 0:
    sys.exit(0)

os.makedirs(ARQ, exist_ok=True)
nome = os.path.join(ARQ, "market_snapshots_ate_%s_%s.csv.gz" % (corte[:10], time.strftime("%H%M%S")))
n = 0
cur = con.execute("select * from market_snapshots where observed_at_utc < ? order by id", (corte,))
cols = [d[0] for d in cur.description]
with gzip.open(nome + ".tmp", "wt", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(cols)
    while True:
        rows = cur.fetchmany(5000)
        if not rows:
            break
        w.writerows(rows)
        n += len(rows)
print("arquivadas:", n, flush=True)
if n != total:
    print("ERRO: contagem diferente; nada foi apagado", flush=True)
    os.remove(nome + ".tmp")
    sys.exit(2)
os.replace(nome + ".tmp", nome)
print("ficheiro:", nome, os.path.getsize(nome) // 1024, "KB", flush=True)

apagadas = 0
while True:
    r = con.execute("delete from market_snapshots where id in (select id from market_snapshots where observed_at_utc < ? limit 20000)", (corte,))
    con.commit()
    if r.rowcount <= 0:
        break
    apagadas += r.rowcount
    if apagadas % 100000 < 20000:
        print("apagadas", apagadas, flush=True)
    time.sleep(0.3)
con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
restantes = con.execute("select count(*) from market_snapshots").fetchone()[0]
print("FIM apagadas", apagadas, "restantes", restantes, flush=True)
with open(os.path.join(BASE, "limpeza_ultima.json"), "w", encoding="utf-8") as f:
    json.dump({"quando": time.strftime("%Y-%m-%d %H:%M:%S"), "corte": corte, "apagadas": apagadas,
               "restantes": restantes, "arquivo": nome}, f)

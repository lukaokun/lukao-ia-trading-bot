#!/bin/bash
# Pede so o token do bot Clover Tips e liga o bot.
cd /home/bot/aspirabot || exit 1
read -rsp "Cola o token do bot (nao aparece) e carrega Enter: " TOK; echo
TOK="$(printf '%s' "$TOK" | tr -d '[:space:]')"
if ! [[ "$TOK" =~ ^[0-9]{6,12}:[A-Za-z0-9_-]{30,}$ ]]; then echo "Token com formato invalido. Nada foi alterado."; exit 1; fi
TOK="$TOK" python3 -I -c '
import os,re
P="bot_aspira.py"
s=open(P,encoding="utf-8").read()
pat=re.compile(r"^(BOT_TOKEN\s*=\s*)\"[^\"]*\"",re.M)
assert pat.search(s)
s=pat.sub(lambda m:m.group(1)+chr(34)+os.environ["TOK"]+chr(34),s,count=1)
open(P,"w",encoding="utf-8").write(s)
print("token guardado")
'
unset TOK
chown bot:bot bot_aspira.py; chmod 600 bot_aspira.py
systemctl restart aspirabot; sleep 6
echo "Estado: $(systemctl is-active aspirabot)"
tail -n 15 /home/bot/aspirabot/aspira.log | sed -E 's/[0-9]{8,12}:[A-Za-z0-9_-]{30,}/[TOKEN]/g' | cut -c1-120

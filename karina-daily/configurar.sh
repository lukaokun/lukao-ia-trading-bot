#!/bin/bash
# Pede so o token do bot KARINA DAILY e liga o bot.
cd /home/bot/karinabot || exit 1
echo "Cola SO o token (ex.: 1234567890:AAB...), sem aspas e sem BOT_TOKEN ="
read -rp "Token: " TOK
TOK="$(printf '%s' "$TOK" | tr -d '[:space:]"')"
if ! [[ "$TOK" =~ ^[0-9]{6,12}:[A-Za-z0-9_-]{30,}$ ]]; then echo "Token com formato invalido (tem $(printf '%s' "$TOK" | wc -c) caracteres). Nada foi alterado."; exit 1; fi
export TOK
python3 -I -c '
import os,re
P="bot_karina.py"
s=open(P,encoding="utf-8").read()
pat=re.compile(r"^(BOT_TOKEN\s*=\s*)\"[^\"]*\"",re.M)
assert pat.search(s)
s=pat.sub(lambda m:m.group(1)+chr(34)+os.environ["TOK"]+chr(34),s,count=1)
open(P,"w",encoding="utf-8").write(s)
print("token guardado")
'
unset TOK
chown bot:bot bot_karina.py; chmod 600 bot_karina.py
if grep -qE '^(CHANNEL_ID|ADMIN_GROUP_ID|AFFILIATE_LINK) *= *"COLOCA_AQUI"' bot_karina.py; then echo "Faltam IDs ou link: o bot nao foi iniciado."; exit 0; fi
systemctl restart karinabot; sleep 6
echo "Estado: $(systemctl is-active karinabot)"
tail -n 15 /home/bot/karinabot/karina.log | sed -E 's/[0-9]{8,12}:[A-Za-z0-9_-]{30,}/[TOKEN]/g' | cut -c1-120

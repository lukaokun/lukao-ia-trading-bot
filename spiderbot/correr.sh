#!/bin/bash
cd /home/bot/memebot
rm -f PARAR_LOOP
while true; do
  .venv/bin/python bot.py
  [ -f PARAR_LOOP ] && break
  echo "Bot terminou. A reiniciar em 30 s..."; sleep 30
done

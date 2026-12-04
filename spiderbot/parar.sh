#!/bin/bash
touch /home/bot/memebot/PARAR_LOOP
tmux send-keys -t memebot C-c 2>/dev/null
for i in $(seq 1 30); do tmux has-session -t memebot 2>/dev/null || exit 0; sleep 1; done
tmux kill-session -t memebot 2>/dev/null; exit 0

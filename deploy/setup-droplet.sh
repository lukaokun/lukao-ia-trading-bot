#!/bin/bash
# Prepara um Droplet Ubuntu da DigitalOcean e sobe o SpiderBot em paper.
# Rode como root, na raiz do repositório já clonado:
#   sudo bash deploy/setup-droplet.sh
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "Rode com sudo, a partir da raiz do repositório."
  exit 1
fi

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [ ! -f docker-compose.yml ] || [ ! -f Dockerfile ]; then
  echo "Não achei Dockerfile e docker-compose.yml em $ROOT"
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ca-certificates curl docker.io
if ! apt-get install -y docker-compose-v2; then
  apt-get install -y docker-compose
fi
systemctl enable --now docker

MEM_KB="$(awk '/MemTotal/ {print $2}' /proc/meminfo)"
if [ "${MEM_KB}" -lt 900000 ] && [ ! -f /swapfile ]; then
  echo "Memória abaixo de 1 GB: criando 1 GB de swap."
  fallocate -l 1G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=1024
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  grep -q '/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

if [ ! -f .env ]; then
  cp env.example .env
  chmod 600 .env
fi

if grep -q 'troque-esta-senha-longa' .env; then
  echo
  echo "Edite $ROOT/.env e troque SPIDERBOT_DASHBOARD_PASSWORD."
  echo "Depois rode de novo: sudo bash deploy/setup-droplet.sh"
  exit 1
fi

# O bot antigo, se ainda estiver instalado como serviço, compete por RAM.
for unit in memebot memebot-publico memebot-sombra; do
  if systemctl list-unit-files "${unit}.service" --no-legend 2>/dev/null | grep -q "${unit}.service"; then
    systemctl disable --now "${unit}.service" || true
  fi
done

docker compose up -d --build
docker compose ps
echo
echo "Painel (HTTP): http://SEU_IP:8080"
echo "Saúde:         http://SEU_IP:8080/health"
echo "Estado em:     volume docker spiderbot-data (dentro do container, /data)"
echo "Para HTTPS, preencha SPIDERBOT_DOMAIN e SPIDERBOT_PUBLISH=127.0.0.1:8080 no .env"
echo "e rode: docker compose --profile https up -d"

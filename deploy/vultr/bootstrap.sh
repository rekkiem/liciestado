#!/usr/bin/env bash
# Prepara una instancia Vultr NUEVA (Ubuntu 22.04/24.04) para LiciEstado.
# Ejecutar como root:  bash bootstrap.sh
# Hace: updates, usuario 'deploy', Docker + compose, ufw (22/80/443), fail2ban, swap 2G.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Ejecuta como root"; exit 1; }

export DEBIAN_FRONTEND=noninteractive
apt-get update -y && apt-get upgrade -y
apt-get install -y ca-certificates curl git ufw fail2ban unattended-upgrades

# Docker (repo oficial)
if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker

# Usuario de despliegue (copia tus llaves SSH de root)
if ! id deploy >/dev/null 2>&1; then
  adduser --disabled-password --gecos "" deploy
  usermod -aG docker deploy
  mkdir -p /home/deploy/.ssh
  cp /root/.ssh/authorized_keys /home/deploy/.ssh/authorized_keys
  chown -R deploy:deploy /home/deploy/.ssh && chmod 700 /home/deploy/.ssh && chmod 600 /home/deploy/.ssh/authorized_keys
fi

# Firewall: solo SSH + web. (Postgres no se publica.)
ufw default deny incoming && ufw default allow outgoing
ufw allow OpenSSH && ufw allow 80/tcp && ufw allow 443/tcp
ufw --force enable

# Swap 2G (instancias pequeñas)
if ! swapon --show | grep -q swapfile; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

systemctl enable --now fail2ban
timedatectl set-timezone America/Santiago || true

echo "Listo. Entra como: ssh deploy@<IP>  y sigue docs/VULTR.md (paso 3)."

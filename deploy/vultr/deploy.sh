#!/usr/bin/env bash
# Despliegue / actualización (como usuario deploy, dentro del repo):  ./deploy/vultr/deploy.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
[ -f .env.production ] || { echo "Falta .env.production (cp .env.production.example .env.production)"; exit 1; }
for k in SECRET_KEY FERNET_KEY POSTGRES_PASSWORD DOMAIN ACME_EMAIL; do
  grep -Eq "^${k}=.+" .env.production || { echo "Falta $k en .env.production"; exit 1; }
done
chmod 600 .env.production
git pull --ff-only
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build
docker image prune -f >/dev/null
echo "Esperando salud de la app…"
for i in $(seq 1 30); do
  s=$(docker inspect -f '{{.State.Health.Status}}' liciestado_app 2>/dev/null || echo starting)
  [ "$s" = healthy ] && { echo "OK: app healthy"; docker compose -f docker-compose.prod.yml ps; exit 0; }
  sleep 4
done
echo "La app no quedó healthy; revisa: docker compose -f docker-compose.prod.yml logs --tail=100 app"; exit 1

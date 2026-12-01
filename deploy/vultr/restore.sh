#!/usr/bin/env bash
# Restaura un backup:  deploy/vultr/restore.sh ~/backups/liciestado_XXXX.sql.gz
# DESTRUCTIVO: reemplaza la BD actual. Detiene la app durante la restauración.
set -euo pipefail
[ $# -eq 1 ] && [ -f "$1" ] || { echo "uso: $0 backup.sql.gz"; exit 1; }
cd "$(dirname "$0")/../.."
set -a; . ./.env.production; set +a
read -r -p "Esto BORRA la BD actual y restaura $1. Escribe 'si' para continuar: " ok
[ "$ok" = "si" ] || exit 1
DC="docker compose -f docker-compose.prod.yml --env-file .env.production"
$DC stop app
U="${POSTGRES_USER:-liciestado}"; D="${POSTGRES_DB:-liciestado}"
docker exec liciestado_db psql -U "$U" -d postgres -c "DROP DATABASE IF EXISTS \"$D\" WITH (FORCE);" -c "CREATE DATABASE \"$D\" OWNER \"$U\";"
gunzip -c "$1" | docker exec -i liciestado_db psql -U "$U" -d "$D" -v ON_ERROR_STOP=1 -q
$DC start app
echo "Restauración completa."

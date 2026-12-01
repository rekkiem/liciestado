#!/usr/bin/env bash
# Backup diario de Postgres (pg_dump comprimido) con retención. Cron sugerido (usuario deploy):
#   15 3 * * * /home/deploy/liciestado/deploy/vultr/backup.sh >> /home/deploy/backups/backup.log 2>&1
set -euo pipefail
cd "$(dirname "$0")/../.."
set -a; . ./.env.production; set +a
DEST="${BACKUP_DIR:-$HOME/backups}"; KEEP_DAYS="${KEEP_DAYS:-14}"
mkdir -p "$DEST"; umask 077
F="$DEST/liciestado_$(date +%Y%m%d_%H%M%S).sql.gz"
docker exec liciestado_db pg_dump -U "${POSTGRES_USER:-liciestado}" "${POSTGRES_DB:-liciestado}" | gzip > "$F"
[ -s "$F" ] || { echo "backup vacío: $F"; rm -f "$F"; exit 1; }
find "$DEST" -name 'liciestado_*.sql.gz' -mtime +"$KEEP_DAYS" -delete
echo "$(date -Is) OK $F ($(du -h "$F" | cut -f1))"

# RUNBOOK — LiciEstado

Operación diaria. El despliegue paso a paso está en [`docs/VULTR.md`](docs/VULTR.md).

## Comandos (producción)
```bash
P="docker compose -f docker-compose.prod.yml --env-file .env.production"
$P ps                                   # estado
$P logs -f --tail=100 app               # logs
$P restart app                          # reinicio (apagado limpio por SIGTERM)
$P exec app python main.py --once       # ciclo de sincronización manual
./deploy/vultr/deploy.sh                # actualizar a la última versión de la rama
./deploy/vultr/backup.sh                # backup Postgres
```

## Troubleshooting
| Síntoma | Causa probable | Acción |
|---|---|---|
| App en *restarting*; log "DEFAULTS INSEGUROS" | SECRET_KEY corta/débil o `COOKIE_SECURE=false` en production | Corregir `.env.production`, `$P up -d` |
| Log "FERNET_KEY no encontrada" | Falta `FERNET_KEY` | Generarla (ver docs/VULTR.md) y reiniciar |
| Caddy sin certificado | DNS A no apunta a la IP / puertos 80-443 cerrados | Verificar DNS y `ufw status` |
| 429 en login/registro | Rate limit por IP (10 intentos / 5 min) | Esperar; ajustar `LOGIN_RATE_LIMIT` |
| Emails no salen | SMTP mal configurado | `$P logs app \| grep SMTP`; el outbox reintenta solo |
| Alertas con "Sin ticket API" | El usuario no configuró su ticket | Configuración → Ticket |
| Cuota diaria agotada | Límite global 10.000/día | Esperar al día siguiente (hora Chile) |

## Salud y monitoreo
- `GET /healthz` → 200 `{"status":"ok"}` / 503 si la BD no responde (sin detalle).
- Docker `HEALTHCHECK` usa ese endpoint. Monitorea externamente con UptimeRobot/Better Stack sobre `https://dominio/healthz`.

## Backups
Cron diario (`deploy/vultr/backup.sh`, retención 14 días) + Auto Backups de Vultr. Restauración: `deploy/vultr/restore.sh <archivo>`.

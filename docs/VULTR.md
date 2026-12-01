# Despliegue en Vultr (instancia nueva)

Stack: Docker Compose → **Caddy** (TLS Let's Encrypt automático) → **app** (Flask + waitress, 1 proceso con scheduler y workers) → **Postgres 16** (sin puerto público).

> La app **debe correr con 1 solo proceso** (scheduler, colas y rate limiter viven en memoria). No escales réplicas sin antes mover esos estados a Redis/BD.

## 0. Requisitos
- Dominio con acceso al DNS (ej. `licitaciones.tudominio.cl`).
- Ticket de API de Mercado Público y credenciales SMTP.
- Instancia recomendada: Vultr Cloud Compute **2 GB RAM / 1 vCPU** (Ubuntu 24.04), región Santiago o São Paulo.

## 1. Crear la instancia y el DNS
1. Vultr → *Deploy* → Cloud Compute → Ubuntu 24.04 → añade tu llave SSH.
2. Crea un registro DNS **A** `licitaciones.tudominio.cl → IP de la instancia` (espera a que propague; Caddy lo necesita para emitir el certificado).

## 2. Bootstrap del servidor (como root, una vez)
```bash
ssh root@IP
curl -fsSL https://raw.githubusercontent.com/rekkiem/liciestado/fix/mvp-vultr-ready/deploy/vultr/bootstrap.sh | bash
```
Instala Docker, crea el usuario `deploy`, abre solo 22/80/443 (ufw), fail2ban, swap 2 GB y zona horaria Chile.

## 3. Código y configuración (como `deploy`)
```bash
ssh deploy@IP
git clone https://github.com/rekkiem/liciestado.git && cd liciestado
git checkout fix/mvp-vultr-ready          # o main una vez mergeado
cp .env.production.example .env.production && chmod 600 .env.production
```
Completa `.env.production`:
```bash
openssl rand -hex 32     # SECRET_KEY
openssl rand -hex 32     # WEBHOOK_HMAC_SECRET
openssl rand -hex 24     # POSTGRES_PASSWORD  (hex: evita caracteres que rompen la URL)
python3 -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"   # FERNET_KEY
```
> **Respalda `FERNET_KEY` fuera del servidor** (gestor de contraseñas). Si se pierde, los tickets de API cifrados de los usuarios son irrecuperables.

En `APP_ENV=production` la app **se niega a arrancar** con SECRET_KEY débil/corta, contraseña de ejemplo en la BD o cookies sin `Secure`.

## 4. Desplegar
```bash
./deploy/vultr/deploy.sh
```
Valida las variables, hace `up -d --build`, aplica migraciones Alembic (el contenedor falla si la migración falla) y espera a que `/healthz` esté *healthy*.

## 5. Crear el administrador
```bash
docker compose -f docker-compose.prod.yml --env-file .env.production exec app \
  python main.py --create-admin admin@tudominio.cl 'UnaClaveLargaYSegura'
```
Entra a `https://licitaciones.tudominio.cl`, configura tu ticket en *Configuración*.

## 6. Backups (cron)
```bash
mkdir -p ~/backups && crontab -e
# 03:15 diario, retención 14 días
15 3 * * * /home/deploy/liciestado/deploy/vultr/backup.sh >> /home/deploy/backups/backup.log 2>&1
```
Restaurar: `./deploy/vultr/restore.sh ~/backups/liciestado_YYYYMMDD_HHMMSS.sql.gz` (pide confirmación). Copia los backups fuera del servidor (Vultr Object Storage / `rclone`) y activa los *Auto Backups* de Vultr.

## 7. Operación
| Tarea | Comando |
|---|---|
| Logs | `make prod-logs` |
| Estado | `docker compose -f docker-compose.prod.yml ps` |
| Actualizar | `./deploy/vultr/deploy.sh` (hace `git pull --ff-only`) |
| Ciclo manual | `docker compose -f docker-compose.prod.yml exec app python main.py --once` |
| Rollback | `git checkout <tag/commit>` + `./deploy/vultr/deploy.sh` (migraciones son aditivas; para bajar: `alembic downgrade -1` antes) |

## 8. Checklist post-despliegue
- [ ] `https://dominio/healthz` → `{"status":"ok"}` y candado TLS válido.
- [ ] `curl -I http://dominio` redirige a HTTPS.
- [ ] `nc -zv IP 5432` **cerrado** desde fuera.
- [ ] Login, crear regla, "▶ ejecutar" y recibir un email de prueba.
- [ ] Backup manual probado: `./deploy/vultr/backup.sh`.
- [ ] `FERNET_KEY` y `.env.production` respaldados fuera del servidor.

## Notas
- La cuota de la API (10.000/día) es global; el scheduler corre a las 06:00 America/Santiago.
- SMTP: puerto 587 = STARTTLS (`SMTP_USE_TLS=true`), 465 = SSL implícito. Gmail requiere contraseña de aplicación.
- Para HTTP plano de prueba (sin dominio) pon `COOKIE_SECURE=false` y `APP_ENV=staging`; no lo uses en producción.

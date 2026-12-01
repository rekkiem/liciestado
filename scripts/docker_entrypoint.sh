#!/bin/sh
# Entrypoint: espera Postgres (si aplica), aplica migraciones Alembic, arranca la app.
# Falla (exit != 0) si no hay BD o si la migración falla: nunca arranca con schema roto.
set -e

case "${DATABASE_URL:-}" in
  postgresql*|postgres*)
    echo "[entrypoint] Esperando PostgreSQL…"
    python - <<'PY'
import os, sys, time
import psycopg
dsn = os.environ["DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")
for i in range(30):
    try:
        with psycopg.connect(dsn, connect_timeout=3) as conn:
            conn.execute("SELECT 1")
        print("[entrypoint] PostgreSQL listo")
        sys.exit(0)
    except Exception as e:  # no imprimir el DSN (lleva contraseña)
        print(f"[entrypoint] esperando BD {i+1}/30: {type(e).__name__}")
        time.sleep(2)
print("[entrypoint] TIMEOUT esperando PostgreSQL", file=sys.stderr)
sys.exit(1)
PY
    echo "[entrypoint] alembic upgrade head…"
    python -m alembic upgrade head
    ;;
  *)
    echo "[entrypoint] SQLite u otro motor — init_db manejará el schema"
    ;;
esac

exec python main.py "$@"

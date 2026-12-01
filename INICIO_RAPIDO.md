# LiciEstado — Inicio rápido (local)

```bash
make install                       # venv + dependencias + .env
python scripts/generar_fernet_key.py   # pega FERNET_KEY en .env
# En .env: SECRET_KEY (>=32 chars) y SMTP_* si quieres emails
make run                           # http://localhost:5000
```

1. Crea tu usuario en `/register` (o `python main.py --create-admin tu@mail.cl 'Clave12345'` para un admin Pro).
2. En *Configuración* pega tu ticket de API de Mercado Público.
3. Crea reglas (`/reglas/nueva`) o carga ejemplos: `python scripts/crear_reglas_ejemplo.py tu@mail.cl`.
4. Ejecuta un ciclo: botón ▶ en la regla, o `make run-once`.

Tests: `make test` · Lint: `make lint` · Docker dev (app + Postgres): `make docker-up`.
Producción: [`docs/VULTR.md`](docs/VULTR.md).


## Verificación del MVP (todas las pruebas)

    # Windows (venv activado)
    .\scripts\probar_todo.ps1 -Api -Smtp -Url http://localhost:5000
    # Linux / servidor
    make verify ARGS="--api --smtp --url https://tu-dominio.cl"

Corre lint, pytest y `scripts/verificar_mvp.py` (config, BD, tickets, frescura de datos,
reglas/alertas/correos, API de Mercado Público, SMTP y cabeceras de seguridad). Sale con código 1 si algo crítico falla.
Variables de frescura: `SCHEDULER_HOURS`, `SYNC_DIAS_ATRAS`, `ENRICH_ON_SYNC_MAX`.

"""
main.py — Entry point LiciEstado multi-tenant.
"""
from __future__ import annotations
import argparse
import logging
import os
import signal
import sys
import threading
from config import settings, redact_db_url
from app.database import init_db, get_db

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("main")
_shutdown = threading.Event()


def run_once():
    init_db()
    from app.scheduler import ejecutar_ciclo_completo
    logger.info("Ejecutando ciclo --once…")
    ejecutar_ciclo_completo()
    logger.info("Ciclo --once finalizado.")
    sys.exit(0)


def create_admin(email: str, password: str):
    """Crea un usuario Pro+admin; si ya existe, lo promueve a Pro+admin (no cambia su clave)."""
    init_db()
    from app.auth import registrar_usuario, EmailYaRegistrado, PasswordDebil, EmailInvalido
    from app.models import User
    email = email.strip().lower()
    try:
        registrar_usuario(email, password, "Admin")
        logger.info("Usuario creado: %s", email)
    except EmailYaRegistrado:
        logger.info("Usuario ya existía: %s (se promueve, clave sin cambios)", email)
    except (PasswordDebil, EmailInvalido) as e:
        logger.error("No se creó el usuario: %s", e)
        sys.exit(1)
    with get_db() as db:
        n = db.query(User).filter_by(email=email).update(
            {"plan": "pro", "is_admin": True, "activo": True})
    if not n:
        logger.error("Usuario no encontrado tras crearlo: %s", email)
        sys.exit(1)
    logger.info("OK: %s -> plan=pro, is_admin=True", email)
    sys.exit(0)


def run_server():
    logger.info("=== LiciEstado v1.0 iniciando ===")
    logger.info("BD: %s", redact_db_url(settings.DATABASE_URL))
    logger.info("Scheduler: %02d:%02d (%s)", settings.SCHEDULER_HOUR, settings.SCHEDULER_MINUTE, settings.TIMEZONE)

    init_db()
    logger.info("BD inicializada.")

    from app.email_service import iniciar_worker
    iniciar_worker()
    logger.info("Worker de email iniciado.")

    from app.webhook_service import iniciar_worker_webhook
    iniciar_worker_webhook()
    logger.info("Worker de webhooks/outbox iniciado.")
    from app.outbox import iniciar_worker_outbox
    iniciar_worker_outbox()

    from app.scheduler import iniciar_scheduler
    iniciar_scheduler()
    logger.info("Scheduler iniciado.")

    from app.dashboard import create_app
    app = create_app()

    port = int(os.environ.get("PORT", 5000))
    host = os.environ.get("HOST", "0.0.0.0")
    threads = int(os.environ.get("WEB_THREADS", 8))

    # waitress = servidor WSGI de producción, 1 proceso multi-hilo. Debe ser UN solo
    # proceso: scheduler, workers de email/outbox y rate limiter viven en memoria.
    from waitress import create_server
    server = create_server(app, host=host, port=port, threads=threads, ident="LiciEstado")

    def _stop(signum, _frame):
        logger.info("Señal %s recibida, apagando…", signum)
        _shutdown.set()
        raise KeyboardInterrupt  # waitress la captura en run() y cierra limpio

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    logger.info("Dashboard escuchando en %s:%s (threads=%s)", host, port, threads)
    try:
        server.run()
    finally:
        logger.info("Deteniendo scheduler y workers…")
        from app.scheduler import detener_scheduler
        detener_scheduler()
        from app.email_service import detener_worker
        detener_worker(timeout=5)
        from app.outbox import detener_worker_outbox
        detener_worker_outbox(timeout=5)
        logger.info("Apagado limpio.")


def main():
    p = argparse.ArgumentParser(description="LiciEstado multi-tenant")
    p.add_argument("--once",         action="store_true", help="Ciclo inmediato y salir")
    p.add_argument("--init-db",      action="store_true", help="Inicializar BD y salir")
    p.add_argument("--create-admin", nargs=2, metavar=("EMAIL","PASS"), help="Crear usuario admin Pro")
    args = p.parse_args()

    if args.init_db:
        init_db(); logger.info("BD inicializada."); sys.exit(0)
    if args.once:
        run_once()
    if args.create_admin:
        create_admin(*args.create_admin)
    run_server()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
scripts/verificar_mvp.py — Diagnóstico de viabilidad del MVP sobre TU base de datos real.

Revisa configuración, BD/migraciones, tickets, FRESCURA de datos, enriquecimiento, reglas,
alertas, cola de correos y (opcional) la API de Mercado Público, SMTP y un servidor en marcha.
No modifica datos (salvo --enviar-prueba, que manda un correo).

Uso:
  python scripts/verificar_mvp.py                     # chequeos locales (sin red)
  python scripts/verificar_mvp.py --api               # + sonda a la API de Mercado Público
  python scripts/verificar_mvp.py --smtp              # + login SMTP (sin enviar)
  python scripts/verificar_mvp.py --url http://localhost:5000     # + servidor en marcha
  python scripts/verificar_mvp.py --api --smtp --url https://tu-dominio.cl --enviar-prueba tu@correo.cl

Código de salida: 0 = sin FAIL · 1 = hay FAIL.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dotenv import load_dotenv

load_dotenv()

G, Y, R, C, B, NC = "\033[92m", "\033[93m", "\033[91m", "\033[96m", "\033[1m", "\033[0m"
if os.name == "nt":
    os.system("")          # habilita colores ANSI en PowerShell

RES: list[tuple[str, str, str]] = []     # (estado, titulo, detalle)


def chk(estado: str, titulo: str, detalle: str = ""):
    RES.append((estado, titulo, detalle))
    icono = {"PASS": f"{G}✔{NC}", "WARN": f"{Y}▲{NC}", "FAIL": f"{R}✘{NC}", "INFO": f"{C}•{NC}"}[estado]
    print(f"  {icono} {titulo}" + (f"  {Y if estado == 'WARN' else R if estado == 'FAIL' else ''}— {detalle}{NC}" if detalle else ""))


def seccion(t: str):
    print(f"\n{B}{t}{NC}")


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def hace(dt) -> str:
    if not dt:
        return "nunca"
    s = (utcnow() - dt).total_seconds()
    if s < 3600:
        return f"hace {int(s // 60)} min"
    if s < 86400:
        return f"hace {s / 3600:.1f} h"
    return f"hace {s / 86400:.1f} días"


# ───────────────────────────── configuración ─────────────────────────────
def check_config():
    seccion("1. Configuración")
    from config import settings, redact_db_url
    chk("INFO", f"APP_ENV={settings.APP_ENV} · BD={redact_db_url(settings.DATABASE_URL)}")
    k = settings.SECRET_KEY
    if len(k) >= 32 and k not in ("cambia-esto-en-produccion",):
        chk("PASS", "SECRET_KEY fuerte")
    else:
        chk("FAIL" if settings.is_production else "WARN", "SECRET_KEY débil/corta", "usa: python -c \"import secrets;print(secrets.token_hex(32))\"")
    try:
        from cryptography.fernet import Fernet
        Fernet(settings.FERNET_KEY.encode())
        chk("PASS", "FERNET_KEY válida")
    except Exception:
        chk("FAIL", "FERNET_KEY ausente o inválida", "python scripts/generar_fernet_key.py (¡si ya hay tickets guardados, usa la ORIGINAL!)")
    if settings.is_production and not settings.cookie_secure:
        chk("FAIL", "Cookies sin Secure en producción")
    chk("INFO", f"Scheduler: horas {settings.scheduler_hours} ({settings.TIMEZONE}) · ventana {settings.SYNC_DIAS_ATRAS + 1} días · detalle de nuevos ≤ {settings.ENRICH_ON_SYNC_MAX}/ciclo")
    if settings.SMTP_USER and settings.SMTP_PASSWORD and settings.SMTP_FROM:
        chk("PASS", f"SMTP configurado ({settings.SMTP_HOST}:{settings.SMTP_PORT})")
    else:
        chk("WARN", "SMTP incompleto", "sin SMTP_USER/SMTP_PASSWORD/SMTP_FROM no salen correos de alertas")
    if settings.TICKET_MERCADO_PUBLICO:
        chk("PASS", "TICKET_MERCADO_PUBLICO en .env (lo usan los scripts poblar_bd/enriquecer_bd)")
    else:
        chk("INFO", "Sin TICKET_MERCADO_PUBLICO en .env (la app usa el ticket de cada usuario)")


# ───────────────────────────── base de datos ─────────────────────────────
def check_db():
    seccion("2. Base de datos y migraciones")
    from sqlalchemy import inspect, text
    import app.database as dbm
    try:
        with dbm.engine.connect() as c:
            c.execute(text("SELECT 1"))
        chk("PASS", "Conexión a la BD")
    except Exception as e:
        chk("FAIL", "No conecta a la BD", str(e)[:160])
        return False
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory
        from alembic.runtime.migration import MigrationContext
        head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
        with dbm.engine.connect() as c:
            cur = MigrationContext.configure(c).get_current_revision()
        if cur == head:
            chk("PASS", f"Migraciones al día ({cur})")
        else:
            chk("FAIL", f"Migraciones desfasadas (BD={cur} · código={head})", "python -m alembic upgrade head")
    except Exception as e:
        chk("WARN", "No pude comparar migraciones", str(e)[:120])
    faltan = [t for t in ("users", "user_tickets", "reglas_usuario", "alertas_generadas", "licitaciones_snapshot",
                          "notification_outbox", "sync_runs") if t not in inspect(dbm.engine).get_table_names()]
    chk("FAIL" if faltan else "PASS", "Tablas núcleo presentes" if not faltan else f"Faltan tablas: {faltan}")
    return not faltan


# ───────────────────────────── usuarios y tickets ─────────────────────────────
def check_users():
    seccion("3. Usuarios y tickets")
    from app.database import get_db
    from app.models import User, UserTicket
    with get_db() as db:
        users = db.query(User).all()
        pro = [u for u in users if u.plan in ("pro", "enterprise")]
        admins = [u for u in users if u.is_admin]
        chk("INFO", f"{len(users)} usuario(s) · {len(pro)} Pro · {len(admins)} admin")
        if not admins:
            chk("WARN", "No hay administrador", "python main.py --create-admin correo clave")
        if not pro:
            chk("WARN", "Nadie es Pro (Bid Analyzer / export de alertas quedan bloqueados)", "python scripts/hacer_pro.py correo")
        con_ticket = 0
        for u in users:
            t = db.query(UserTicket).filter_by(user_id=u.id, activo=True).first()
            if not t:
                chk("WARN", f"{u.email}: sin ticket de API", "Configuración → ticket")
                continue
            try:
                t.get_ticket()
                con_ticket += 1
                chk("PASS", f"{u.email}: ticket guardado y descifrable")
            except ValueError:
                chk("FAIL", f"{u.email}: ticket NO descifrable", "FERNET_KEY distinta a la original: restáurala o vuelve a guardar el ticket")
        if users and not con_ticket:
            chk("FAIL", "Ningún usuario tiene ticket usable: no habrá sincronización automática")


# ───────────────────────────── frescura ─────────────────────────────
def check_freshness():
    seccion("4. Frescura de datos (lo que ve el cliente)")
    from sqlalchemy import func
    from app.database import get_db
    from app.models import LicitacionSnapshot as L, SyncRun
    ahora = utcnow()
    with get_db() as db:
        total = db.query(func.count(L.id)).scalar() or 0
        chk("INFO", f"{total:,} snapshots en total")
        if not total:
            chk("FAIL", "BD vacía", "python scripts/poblar_bd.py --dias 7  ·  luego python main.py --once")
            return
        ult_sync = db.query(func.max(L.fecha_sincronizacion)).scalar()
        edad_h = (ahora - ult_sync).total_seconds() / 3600 if ult_sync else 9999
        est = "PASS" if edad_h <= 12 else "WARN" if edad_h <= 36 else "FAIL"
        chk(est, f"Última sincronización: {hace(ult_sync)}", "" if est == "PASS" else "python main.py --once (o deja el servidor corriendo: 06/12/18 h)")
        hoy = (datetime.now(timezone.utc) - timedelta(hours=3)).replace(tzinfo=None).date()  # ≈ Chile
        for dias, nombre in ((0, "hoy"), (1, "ayer"), (2, "anteayer")):
            d0 = datetime.combine(hoy - timedelta(days=dias), datetime.min.time())
            n = db.query(func.count(L.id)).filter(L.fecha_publicacion >= d0, L.fecha_publicacion < d0 + timedelta(days=1)).scalar() or 0
            chk("PASS" if n else "WARN", f"Licitaciones/OC publicadas {nombre}: {n:,}",
                "" if n else "sin datos de ese día (¿sincronización detenida o fin de semana?)")
        max_pub = db.query(func.max(L.fecha_publicacion)).scalar()
        chk("INFO", f"Publicación más reciente en BD: {max_pub.date() if max_pub else 'n/d'}")
        con_region = db.query(func.count(L.id)).filter(L.region.isnot(None)).scalar() or 0
        pct = 100 * con_region / total
        chk("PASS" if pct >= 60 else "WARN", f"Enriquecidas (región/monto): {con_region:,}/{total:,} ({pct:.1f}%)",
            "" if pct >= 60 else "normal en histórico: lo nuevo se enriquece solo; lo viejo: scripts/enriquecer_bd.py --limite 200")
        reciente = datetime.combine(hoy - timedelta(days=2), datetime.min.time())
        rec = db.query(func.count(L.id)).filter(L.fecha_publicacion >= reciente).scalar() or 0
        rec_e = db.query(func.count(L.id)).filter(L.fecha_publicacion >= reciente, L.region.isnot(None)).scalar() or 0
        if rec:
            p2 = 100 * rec_e / rec
            chk("PASS" if p2 >= 50 else "WARN", f"Enriquecidas últimos 3 días: {rec_e:,}/{rec:,} ({p2:.0f}%)",
                "" if p2 >= 50 else "las reglas por región/monto solo ven lo enriquecido: subir ENRICH_ON_SYNC_MAX o correr enriquecer_bd.py")
        runs = db.query(SyncRun).order_by(SyncRun.id.desc()).limit(5).all()
        for r in runs:
            chk("INFO", f"sync_run #{r.id} {getattr(r, 'tipo', '')} {getattr(r, 'fecha', '')} → {r.estado}"
                        + (f" ({r.motivo})" if getattr(r, "motivo", None) else ""))


# ───────────────────────────── reglas / alertas / outbox ─────────────────────────────
def check_rules_alerts():
    seccion("5. Reglas, alertas y correos")
    from sqlalchemy import func
    from app.database import get_db
    from app.models import ReglaUsuario, AlertaGenerada, NotificationOutbox
    ahora = utcnow()
    with get_db() as db:
        reglas = db.query(ReglaUsuario).filter_by(activa=True).all()
        chk("PASS" if reglas else "WARN", f"{len(reglas)} regla(s) activa(s)",
            "" if reglas else "python scripts/crear_reglas_ejemplo.py correo")
        huerfanas = [r for r in reglas if not r.user_id]
        if huerfanas:
            chk("FAIL", f"{len(huerfanas)} regla(s) sin usuario (no se ejecutan)")
        nunca = [r for r in reglas if not r.fecha_ultima_ejecucion]
        if reglas and nunca:
            chk("INFO", f"{len(nunca)} regla(s) aún sin ejecutar (corre un ciclo: python main.py --once)")
        a7 = db.query(func.count(AlertaGenerada.id)).filter(AlertaGenerada.fecha_alerta >= ahora - timedelta(days=7)).scalar() or 0
        chk("PASS" if a7 else "WARN", f"Alertas últimos 7 días: {a7:,}", "" if a7 else "sin alertas: ¿reglas muy estrictas o datos sin enriquecer?")
        pend = db.query(func.count(NotificationOutbox.id)).filter(NotificationOutbox.estado == "pendiente").scalar() or 0
        err = db.query(func.count(NotificationOutbox.id)).filter(NotificationOutbox.estado.in_(["error", "fallido", "muerto"])).scalar() or 0
        chk("PASS" if not err else "WARN", f"Cola de correos: {pend} pendiente(s), {err} con error",
            "" if not err else "revisa SMTP (python scripts/verificar_mvp.py --smtp)")


# ───────────────────────────── sondas con red ─────────────────────────────
def check_api():
    seccion("6. API Mercado Público (sonda real)")
    import requests
    from config import settings
    from app.database import get_db
    from app.models import UserTicket
    ticket = settings.TICKET_MERCADO_PUBLICO
    origen = ".env"
    if not ticket:
        with get_db() as db:
            for t in db.query(UserTicket).filter_by(activo=True).all():
                try:
                    ticket, origen = t.get_ticket(), f"usuario {t.user_id}"
                    break
                except ValueError:
                    continue
    if not ticket:
        chk("FAIL", "Sin ticket para probar")
        return
    chk("INFO", f"Usando ticket de {origen} ({ticket[:4]}…{ticket[-3:]})")
    hoy = (datetime.now(timezone.utc) - timedelta(hours=3)).strftime("%d%m%Y")
    base = settings.API_BASE_URL.rstrip("/")
    codigos = []
    for i in range(4):
        t0 = time.time()
        try:
            r = requests.get(f"{base}/publico/licitaciones.json", params={"ticket": ticket, "fecha": hoy, "pagina": 1}, timeout=40)
        except Exception as e:
            chk("FAIL", f"Petición {i + 1}: {type(e).__name__}")
            continue
        dt = time.time() - t0
        msg = ""
        try:
            j = r.json()
            msg = str(j.get("Mensaje") or "")[:90]
            lst = j.get("Listado") or []
            if lst:
                codigos = [x.get("CodigoExterno") for x in lst[:2]]
            detalle = f"{len(lst)} ítems · Cantidad={j.get('Cantidad')}"
        except Exception:
            detalle = (r.text or "")[:80].replace("\n", " ")
        est = "PASS" if r.status_code == 200 and not msg else "WARN" if r.status_code == 429 else "FAIL"
        chk(est, f"Listado de HOY #{i + 1}: HTTP {r.status_code} en {dt:.1f}s", f"{detalle} {msg}".strip() if est != "PASS" else detalle)
        time.sleep(2)
    if codigos:
        t0 = time.time()
        r = requests.get(f"{base}/publico/licitaciones.json", params={"ticket": ticket, "codigo": codigos[0]}, timeout=40)
        chk("PASS" if r.status_code == 200 else "WARN", f"Detalle de {codigos[0]}: HTTP {r.status_code} en {time.time() - t0:.1f}s")
    n429 = sum(1 for e, t, d in RES if "HTTP 429" in t)
    if n429:
        chk("WARN", "La API respondió 429", "Causas típicas: otra app usando el MISMO ticket a la vez (¿mp_alertas o el servidor local corriendo?), "
            "ticket de prueba compartido, o ráfagas. Apaga otras instancias y usa un ticket propio.")


def check_smtp(enviar_a: str | None):
    seccion("7. SMTP")
    import smtplib
    from config import settings
    if not (settings.SMTP_USER and settings.SMTP_PASSWORD):
        chk("FAIL", "SMTP_USER/SMTP_PASSWORD vacíos")
        return
    try:
        from app.email_service import _crear_smtp
        smtp = _crear_smtp()
        smtp.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
        chk("PASS", f"Login SMTP OK ({settings.SMTP_HOST}:{settings.SMTP_PORT})")
        if enviar_a:
            from email.mime.text import MIMEText
            m = MIMEText("Correo de prueba de LiciEstado: el envío SMTP funciona.")
            m["Subject"], m["From"], m["To"] = "LiciEstado — prueba SMTP", settings.SMTP_FROM or settings.SMTP_USER, enviar_a
            smtp.sendmail(m["From"], [enviar_a], m.as_string())
            chk("PASS", f"Correo de prueba enviado a {enviar_a}")
        smtp.quit()
    except smtplib.SMTPAuthenticationError:
        chk("FAIL", "SMTP rechazó el login", "Gmail: usa una contraseña de aplicación")
    except Exception as e:
        chk("FAIL", f"SMTP: {type(e).__name__}", str(e)[:120])


def check_url(url: str):
    seccion(f"8. Servidor en marcha ({url})")
    import requests
    url = url.rstrip("/")
    try:
        r = requests.get(f"{url}/healthz", timeout=15)
        chk("PASS" if r.status_code == 200 else "FAIL", f"/healthz → {r.status_code}", r.text[:80] if r.status_code != 200 else "")
        r = requests.get(f"{url}/login", timeout=15)
        chk("PASS" if r.status_code == 200 else "FAIL", f"/login → {r.status_code}")
        h = r.headers
        faltan = [x for x in ("X-Content-Type-Options", "X-Frame-Options", "Content-Security-Policy") if x not in h]
        chk("PASS" if not faltan else "WARN", "Cabeceras de seguridad" if not faltan else f"Faltan cabeceras: {faltan}")
        if url.startswith("https"):
            chk("PASS" if "Strict-Transport-Security" in h else "WARN", "HSTS")
        r = requests.get(f"{url}/licitaciones", timeout=15, allow_redirects=False)
        chk("PASS" if r.status_code in (301, 302, 401) else "FAIL", f"/licitaciones sin sesión → {r.status_code} (debe exigir login)")
        r = requests.get(f"{url}/logout", timeout=15, allow_redirects=False)
        chk("PASS" if r.status_code in (302, 401, 405) else "WARN", f"GET /logout → {r.status_code}")
    except Exception as e:
        chk("FAIL", f"No responde: {type(e).__name__}", "¿está corriendo `python main.py`?")


# ───────────────────────────── main ─────────────────────────────
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api", action="store_true", help="sonda a la API de Mercado Público (usa ~6 peticiones)")
    ap.add_argument("--smtp", action="store_true", help="login SMTP (sin enviar)")
    ap.add_argument("--enviar-prueba", metavar="CORREO", help="envía un correo de prueba (implica --smtp)")
    ap.add_argument("--url", help="URL del servidor en marcha (http://localhost:5000 o https://dominio)")
    a = ap.parse_args()

    print(f"{B}LiciEstado — verificación de MVP{NC}  ({datetime.now():%Y-%m-%d %H:%M})")
    check_config()
    try:
        from app.database import init_db
        init_db()
        if check_db():
            check_users()
            check_freshness()
            check_rules_alerts()
    except Exception as e:
        chk("FAIL", f"Error inesperado: {type(e).__name__}", str(e)[:200])
    if a.api:
        check_api()
    if a.smtp or a.enviar_prueba:
        check_smtp(a.enviar_prueba)
    if a.url:
        check_url(a.url)

    fails = [r for r in RES if r[0] == "FAIL"]
    warns = [r for r in RES if r[0] == "WARN"]
    seccion("Resumen")
    print(f"  {G}{sum(1 for r in RES if r[0] == 'PASS')} OK{NC} · {Y}{len(warns)} avisos{NC} · {R}{len(fails)} fallos{NC}")
    if fails:
        print(f"\n  {R}NO listo{NC} — corrige antes de mostrar a terceros:")
        for _, t, d in fails:
            print(f"    ✘ {t}" + (f" → {d}" if d else ""))
    elif warns:
        print(f"\n  {Y}Apto con reservas{NC} — revisa los avisos antes de una demo:")
        for _, t, d in warns:
            print(f"    ▲ {t}" + (f" → {d}" if d else ""))
    else:
        print(f"\n  {G}Apto para revisión de terceros{NC}")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()

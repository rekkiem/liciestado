"""app/email_service.py — Cola de emails; alerta/digest van por outbox (Obj3)."""
from __future__ import annotations
import logging, queue, smtplib, threading
from html import escape as _esc
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import List, Dict
from config import settings

logger = logging.getLogger(__name__)
_email_queue: queue.Queue = queue.Queue()
_worker_thread: threading.Thread | None = None

class EmailSendError(RuntimeError):
    """El SMTP rechazó/ no pudo entregar el correo. El outbox debe reintentar."""


def _safe_link(url) -> str:
    """Solo http(s); cualquier otra cosa (javascript:, data:) se neutraliza."""
    u = str(url or "").strip()
    return _esc(u, quote=True) if u.lower().startswith(("http://", "https://")) else "#"


def _crear_smtp():
    if int(settings.SMTP_PORT) == 465:
        smtp = smtplib.SMTP_SSL(settings.SMTP_HOST, settings.SMTP_PORT, timeout=30)
    elif settings.SMTP_USE_TLS:
        smtp = smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=30)
        smtp.starttls()
    else:
        smtp = smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=30)
    if settings.SMTP_USER and settings.SMTP_PASSWORD:
        smtp.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
    return smtp

def _enviar_raw(msg: MIMEMultipart, destinatarios: List[str], max_retries=3) -> bool:
    for attempt in range(max_retries):
        try:
            with _crear_smtp() as smtp:
                smtp.sendmail(settings.SMTP_FROM or settings.SMTP_USER, destinatarios, msg.as_string())
            return True
        except Exception as e:
            logger.warning("Error SMTP (intento %d/%d): %s", attempt+1, max_retries, e)
    return False

def _html_alerta(regla_nombre: str, entidad: Dict) -> str:
    # Vars fuera del f-string: Python 3.11 no permite \\ en expresiones de f-string
    dash = "\u2014"
    monto_str = (
        f"${entidad.get('monto_clp', 0):,.0f} CLP"
        if entidad.get("monto_clp")
        else dash
    )
    link = _safe_link(entidad.get("link_detalle"))
    titulo = _esc(str(entidad.get("titulo") or "Sin t\u00edtulo"))
    codigo = _esc(str(entidad.get("codigo") or dash))
    organismo = _esc(str(entidad.get("organismo") or dash))
    estado = _esc(str(entidad.get("estado") or dash))
    fecha_cierre = _esc(str(entidad.get("fecha_cierre") or dash))
    regla_nombre = _esc(str(regla_nombre))
    return (
        '<div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;background:#f5f5f5;padding:20px">'
        '<div style="background:#07090f;border-radius:8px;padding:24px;color:#e6edf3">'
        f'<h2 style="margin:0 0 4px;color:#e6a817">Nueva coincidencia: {regla_nombre}</h2>'
        '<p style="margin:0;color:#8b949e;font-size:12px">Sistema de alertas LiciEstado</p>'
        "</div>"
        '<div style="background:#fff;border-radius:8px;margin-top:12px;padding:20px">'
        f'<h3 style="margin:0 0 12px;color:#1a1a2e">{titulo}</h3>'
        '<table style="width:100%;border-collapse:collapse">'
        f'<tr><td style="padding:6px 0;color:#666;width:130px">C\u00f3digo</td>'
        f'<td style="padding:6px 0;font-weight:bold">{codigo}</td></tr>'
        f'<tr><td style="padding:6px 0;color:#666">Organismo</td>'
        f'<td style="padding:6px 0">{organismo}</td></tr>'
        f'<tr><td style="padding:6px 0;color:#666">Monto estimado</td>'
        f'<td style="padding:6px 0;color:#3fb950;font-weight:bold">{monto_str}</td></tr>'
        f'<tr><td style="padding:6px 0;color:#666">Estado</td>'
        f'<td style="padding:6px 0">{estado}</td></tr>'
        f'<tr><td style="padding:6px 0;color:#666">Fecha cierre</td>'
        f'<td style="padding:6px 0">{fecha_cierre}</td></tr>'
        "</table>"
        '<div style="margin-top:20px">'
        f'<a href="{link}" style="background:#e6a817;color:#1c1917;padding:10px 20px;'
        'border-radius:6px;text-decoration:none;font-weight:bold">'
        "Ver en Mercado P\u00fablico \u2192</a>"
        "</div></div></div>"
    )

def encolar_alerta(regla_nombre: str, entidad: Dict, destinatarios: List[str],
                     alerta_id: int | None = None, user_id: int | None = None) -> None:
    """Obj3: encola v\u00eda outbox durable (idempotente)."""
    from app.outbox import enqueue, make_idempotency_key
    for dest in destinatarios or []:
        dest = (dest or "").strip()
        if not dest:
            continue
        payload = {"tipo": "alerta", "regla": regla_nombre, "entidad": entidad}
        key = make_idempotency_key("email", alerta_id, dest, regla_nombre)
        enqueue(
            canal="email", destino=dest, payload=payload,
            user_id=user_id, alerta_id=alerta_id, idempotency_key=key,
        )

def encolar_resumen_admin(stats: Dict) -> None:
    if not settings.ADMIN_EMAIL: return
    _email_queue.put({"tipo": "resumen_admin", "stats": stats,
                      "destinatarios": [settings.ADMIN_EMAIL]})

def _procesar_alerta(item: Dict):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"[LiciEstado] Nueva coincidencia: {item['regla_nombre']}"
    msg["From"]    = settings.SMTP_FROM or settings.SMTP_USER
    msg["To"]      = ", ".join(item["destinatarios"])
    msg.attach(MIMEText(_html_alerta(item["regla_nombre"], item["entidad"]), "html"))
    ok = _enviar_raw(msg, item["destinatarios"])
    if ok: logger.info("Email enviado: %s \u2192 %s", item["regla_nombre"], item["destinatarios"])
    else:  logger.error("Fallo env\u00edo email para regla: %s", item["regla_nombre"])
    return ok

def _procesar_resumen_admin(item: Dict):
    stats = item["stats"]
    body = f"""<h2>Resumen Scheduler LiciEstado</h2>
<ul>
  <li>Usuarios procesados: {stats.get('usuarios_procesados',0)}</li>
  <li>Alertas nuevas: {stats.get('alertas_nuevas',0)}</li>
  <li>Errores: {stats.get('errores',0)}</li>
</ul>"""
    msg = MIMEMultipart("alternative")
    msg["Subject"] = "[LiciEstado Admin] Resumen ciclo diario"
    msg["From"] = settings.SMTP_FROM or settings.SMTP_USER
    msg["To"]   = ", ".join(item["destinatarios"])
    msg.attach(MIMEText(body, "html"))
    return _enviar_raw(msg, item["destinatarios"])

def _worker_loop():
    logger.info("Worker de correos arrancado (thread id=%d).", threading.get_ident())
    while True:
        try:
            item = _email_queue.get(timeout=5)
            if item is None: break
            if item.get("tipo") == "alerta": _procesar_alerta(item)
            elif item.get("tipo") == "digest": _procesar_digest(item)
            elif item.get("tipo") == "resumen_admin": _procesar_resumen_admin(item)
            _email_queue.task_done()
        except queue.Empty:
            continue
        except Exception as e:
            logger.exception("Error en worker de correos: %s", e)

def iniciar_worker():
    global _worker_thread
    if _worker_thread and _worker_thread.is_alive(): return
    logger.info("Worker de correos iniciado.")
    _worker_thread = threading.Thread(target=_worker_loop, daemon=True, name="email-worker")
    _worker_thread.start()

def detener_worker(timeout=10):
    if _worker_thread and _worker_thread.is_alive():
        _email_queue.put(None)
        _worker_thread.join(timeout=timeout)


def _html_digest(alertas: list) -> str:
    dash = "\u2014"
    filas_parts = []
    for a in alertas or []:
        monto = a.get("monto_clp")
        if monto is None and isinstance(a.get("datos"), dict):
            monto = a["datos"].get("monto_clp")
        monto_str = f"${monto:,.0f}" if monto else dash
        d = a.get("datos") if isinstance(a.get("datos"), dict) else {}
        titulo = _esc(str(a.get("titulo") or d.get("titulo") or dash)[:80])
        regla = _esc(str(a.get("regla") or dash))
        link = _safe_link(a.get("link_detalle") or d.get("link_detalle"))
        filas_parts.append(
            "<tr>"
            f'<td style="padding:8px 10px;border-bottom:1px solid #eee;font-size:12px">{regla}</td>'
            f'<td style="padding:8px 10px;border-bottom:1px solid #eee;font-size:12px">{titulo}</td>'
            f'<td style="padding:8px 10px;border-bottom:1px solid #eee;font-size:12px">{monto_str}</td>'
            f'<td style="padding:8px 10px;border-bottom:1px solid #eee;font-size:12px">'
            f'<a href="{link}">Ver</a></td>'
            "</tr>"
        )
    filas = "".join(filas_parts)
    n = len(alertas or [])
    extra = f'<p style="color:#8b949e;font-size:11px;margin-top:12px">...y {n-20} m\u00e1s.</p>' if n > 20 else ""
    return (
        '<div style="font-family:Arial,sans-serif;max-width:700px;margin:0 auto">'
        '<h2 style="color:#e6a817">Resumen de oportunidades</h2>'
        f'<p style="color:#8b949e;font-size:12px">{n} oportunidad(es)</p>'
        '<table style="width:100%;border-collapse:collapse">'
        "<thead><tr>"
        '<th style="padding:8px 10px;text-align:left;font-size:10px;color:#8b949e">Regla</th>'
        '<th style="padding:8px 10px;text-align:left;font-size:10px;color:#8b949e">T\u00edtulo</th>'
        '<th style="padding:8px 10px;text-align:left;font-size:10px;color:#8b949e">Monto</th>'
        '<th style="padding:8px 10px;text-align:left;font-size:10px;color:#8b949e">Link</th>'
        "</tr></thead>"
        f"<tbody>{filas}</tbody>"
        "</table>"
        f"{extra}"
        "</div>"
    )


def encolar_digest(email_destino: str, alertas: list,
                     user_id: int | None = None, alerta_ids: list | None = None) -> None:
    """Obj3: digest v\u00eda outbox; alerta_ids se marcan enviado_email al \u00e9xito."""
    from app.outbox import enqueue, make_idempotency_key
    from datetime import datetime
    dest = (email_destino or "").strip()
    if not dest:
        return
    day = datetime.utcnow().strftime("%Y-%m-%d-%H")
    key = make_idempotency_key("email", None, dest, f"digest-{day}-{len(alertas)}")
    enqueue(
        canal="email",
        destino=dest,
        payload={"tipo": "digest", "alertas": alertas, "alerta_ids": list(alerta_ids or [])},
        user_id=user_id,
        alerta_id=None,
        idempotency_key=key,
    )


def _procesar_digest(item: dict):
    alertas = item.get("alertas", [])
    if not alertas:
        return True
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"[LiciEstado] {len(alertas)} nueva(s) oportunidad(es) hoy"
    msg["From"]    = settings.SMTP_FROM or settings.SMTP_USER
    msg["To"]      = item["email_destino"]
    msg.attach(MIMEText(_html_digest(alertas), "html"))
    ok = _enviar_raw(msg, [item["email_destino"]])
    if ok:
        logger.info("Digest enviado a %s (%d alertas)", item["email_destino"], len(alertas))
    return ok


def enviar_payload_email(destino: str, payload: dict) -> None:
    """Usado por outbox worker (Obj3)."""
    tipo = (payload or {}).get("tipo") or "alerta"
    if tipo == "digest":
        item = {"tipo": "digest", "email_destino": destino, "alertas": payload.get("alertas") or []}
        if not _procesar_digest(item):
            raise EmailSendError(f"SMTP fall\u00f3 (digest) para {destino}")
        return
    if tipo == "alerta":
        entidad = payload.get("entidad") or {}
        regla = payload.get("regla") or "Alerta"
        if not _procesar_alerta({"tipo": "alerta", "regla_nombre": regla, "entidad": entidad, "destinatarios": [destino]}):
            raise EmailSendError(f"SMTP fall\u00f3 (alerta) para {destino}")
        return
    if tipo == "resumen_admin":
        if not _procesar_resumen_admin({"stats": payload.get("stats") or {}, "destinatarios": [destino]}):
            raise EmailSendError(f"SMTP fall\u00f3 (resumen_admin) para {destino}")
        return
    raise RuntimeError(f"payload email tipo desconocido: {tipo}")

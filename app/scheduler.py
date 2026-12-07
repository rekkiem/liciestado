"""
app/scheduler.py — Scheduler multi-tenant con webhooks, digest y quota tracking.
"""
from __future__ import annotations
import logging
import threading
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
import pytz

from config import settings
from app.database import get_db
from app.models import (ReglaUsuario, AlertaGenerada, LicitacionSnapshot,
                        User, UserTicket, UserConfig, ApiQuotaLog)
from app.normalizer import normalizar_entidad, datos_resumen
from app.filter_engine import evaluar_regla
from app.email_service import encolar_alerta, encolar_resumen_admin, encolar_digest

logger = logging.getLogger(__name__)
_scheduler: Optional[BackgroundScheduler] = None


def _utcnow() -> datetime:
    """UTC naive (las columnas DateTime guardan UTC sin tz)."""
    from datetime import timezone
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _fecha_hoy() -> str:
    """Fecha de cuota según zona horaria de negocio (Chile), igual que api_client."""
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo(settings.TIMEZONE)).strftime("%Y-%m-%d")


def _incrementar_quota(user_id: int, n: int = 1):
    fecha = _fecha_hoy()
    with get_db() as db:
        q = db.query(ApiQuotaLog).filter_by(user_id=user_id, fecha=fecha).first()
        if q:
            q.requests += n
        else:
            db.add(ApiQuotaLog(user_id=user_id, fecha=fecha, requests=n, limite=settings.API_RATE_PER_DAY))


def _quota_disponible(user_id: int) -> int:
    fecha = _fecha_hoy()
    with get_db() as db:
        q = db.query(ApiQuotaLog).filter_by(user_id=user_id, fecha=fecha).first()
        usados = q.requests if q else 0
        return max(0, settings.API_RATE_PER_DAY - usados)


_VACIO = (None, "", [], {})


def _dias_a_sincronizar() -> List[datetime]:
    """Hoy (hora Chile) y SYNC_DIAS_ATRAS días previos, del más antiguo al más reciente.

    La API del Mercado Público lista UN día por petición (`fecha=ddmmaaaa`): hay que pedir
    cada día. Cubrir varios días recupera huecos si el servidor estuvo caído.
    """
    from zoneinfo import ZoneInfo
    hoy = datetime.now(ZoneInfo(settings.TIMEZONE))
    n = max(0, int(settings.SYNC_DIAS_ATRAS))
    return [hoy - timedelta(days=d) for d in range(n, -1, -1)]


def _merge_snapshot(snap: LicitacionSnapshot, entidad: Dict, fp: Optional[datetime]) -> None:
    """Actualiza un snapshot SIN borrar datos ya conocidos.

    El listado trae pocos campos (código, nombre, estado, cierre). Un update ingenuo pisaba
    región/monto/organismo enriquecidos con None en cada ciclo.
    """
    old = dict(snap.datos or {})
    nuevo = dict(old)
    for k, v in entidad.items():
        if v in _VACIO and k in nuevo:
            continue
        if k == "_raw" and isinstance(old.get("_raw"), dict) and isinstance(v, dict) \
                and len(old["_raw"]) >= len(v):
            continue
        nuevo[k] = v
    nuevo["_enriquecido"] = bool(old.get("_enriquecido") or entidad.get("_enriquecido"))
    snap.datos = nuevo
    if entidad.get("region") is not None:
        snap.region = entidad["region"]
    if entidad.get("monto_clp") is not None:
        snap.monto_clp = entidad["monto_clp"]
    if entidad.get("estado"):
        snap.estado = entidad["estado"]
    if fp:
        snap.fecha_publicacion = fp
    snap.fecha_sincronizacion = _utcnow()


def _fp(entidad: Dict) -> Optional[datetime]:
    if entidad.get("fecha_publicacion"):
        try:
            return datetime.fromisoformat(str(entidad["fecha_publicacion"])[:19])
        except Exception:
            return None
    return None


def _upsert_snapshots(tipo: str, items: List[tuple]) -> List[str]:
    """items = [(entidad, 'YYYY-MM-DD' del listado)]. Devuelve los códigos NUEVOS (en orden)."""
    nuevos: List[str] = []
    actualizados = 0
    with get_db() as db:
        codigos = [e["codigo"] for e, _ in items]
        existentes: Dict[str, LicitacionSnapshot] = {}
        for k in range(0, len(codigos), 500):          # SQLite limita variables por consulta
            chunk = codigos[k:k + 500]
            for snap in db.query(LicitacionSnapshot).filter(LicitacionSnapshot.codigo.in_(chunk)).all():
                existentes[snap.codigo] = snap
        for entidad, dia in items:
            codigo = entidad["codigo"]
            snap = existentes.get(codigo)
            # El listado de un día = publicadas ese día: sirve de fecha si el ítem no la trae.
            if not entidad.get("fecha_publicacion") and not (snap and snap.fecha_publicacion):
                entidad["fecha_publicacion"] = dia
            fp = _fp(entidad)
            if snap:
                _merge_snapshot(snap, entidad, fp)
                actualizados += 1
            else:
                snap = LicitacionSnapshot(
                    codigo=codigo, tipo=tipo, datos=entidad,
                    region=entidad.get("region"), monto_clp=entidad.get("monto_clp"),
                    estado=entidad.get("estado"), fecha_publicacion=fp,
                )
                db.add(snap)
                existentes[codigo] = snap
                nuevos.append(codigo)
    logger.info("[SYNC] %s → %d nuevos, %d actualizados", tipo, len(nuevos), actualizados)
    return nuevos


def _enriquecer_nuevos(tipo: str, ticket: str, codigos: List[str], max_n: int) -> int:
    """Detalle (región, monto, organismo…) de hasta max_n códigos nuevos. Devuelve cuántos.

    Corta limpio ante 429/cuota: lo pendiente lo recoge scripts/enriquecer_bd.py.
    """
    from app.api_client import make_enrich_client, QuotaExhaustedException, RateLimitedException
    from app.normalizer import normalizar_licitacion, normalizar_orden_compra

    if max_n <= 0 or not codigos:
        return 0
    client = make_enrich_client(ticket=ticket)
    hechos = 0
    for codigo in codigos[:max_n]:
        try:
            if tipo == "orden_compra":
                det = client.get_oc_detalle(codigo)
                norm = normalizar_orden_compra(det) if det else None
            else:
                det = client.get_licitacion_detalle(codigo)
                norm = normalizar_licitacion(det) if det else None
        except (QuotaExhaustedException, RateLimitedException) as e:
            logger.warning("[ENRICH] corte limpio tras %d detalle(s): %s", hechos, e)
            break
        except Exception:
            logger.exception("[ENRICH] error en %s", codigo)
            continue
        if not norm or not norm.get("codigo"):
            continue
        with get_db() as db:
            snap = db.query(LicitacionSnapshot).filter_by(codigo=codigo).first()
            if snap:
                _merge_snapshot(snap, norm, _fp(norm))
                snap.detalle_obtenido_en = _utcnow()
                snap.enrich_attempts = (snap.enrich_attempts or 0) + 1
                snap.last_enrich_error = None
        hechos += 1
    logger.info("[ENRICH] %s: %d/%d con detalle", tipo, hechos, min(len(codigos), max_n))
    return hechos


def _datos_de(codigos: List[str]) -> List[Dict]:
    """Datos vigentes (ya fusionados/enriquecidos) de los códigos dados."""
    out: List[Dict] = []
    with get_db() as db:
        for k in range(0, len(codigos), 500):
            for snap in db.query(LicitacionSnapshot).filter(
                    LicitacionSnapshot.codigo.in_(codigos[k:k + 500])).all():
                if snap.datos:
                    out.append(snap.datos)
    return out


def _sincronizar_tipo(tipo: str, ticket: str, user_id: int, dias: Optional[int] = None) -> List[Dict]:
    """Descarga hoy + días previos, guarda en snapshots sin pisar datos y enriquece lo nuevo.

    Devuelve los datos vigentes de todo lo listado, para evaluar reglas.
    """
    from app.api_client import MercadoPublicoClient, QuotaExhaustedException

    if tipo == "compra_agil":
        logger.warning("[SYNC] compra_agil omitida — API no soporta tipo=CO")
        return []

    MAX_POR_TIPO = {"licitacion": 50_000, "orden_compra": 20_000}
    max_reg = MAX_POR_TIPO.get(tipo, 5_000)

    disponible = _quota_disponible(user_id)
    if disponible < 10:
        logger.warning("[SYNC] user_id=%d sin cuota disponible (%d restantes)", user_id, disponible)
        return []

    client = MercadoPublicoClient(ticket=ticket)
    dias_lista = _dias_a_sincronizar() if dias is None else [
        d for d in _dias_a_sincronizar()[-(max(0, dias) + 1):]]
    items: List[tuple] = []
    seen: set = set()

    try:
        for dia in dias_lista:
            fecha_api = client.to_api_date(dia)
            dia_iso = dia.strftime("%Y-%m-%d")
            iterator = (client.iter_licitaciones(fecha_desde=fecha_api)
                        if tipo == "licitacion"
                        else client.iter_ordenes_compra(fecha_desde=fecha_api))
            logger.info("[SYNC user=%d] Tipo=%s fecha=%s", user_id, tipo, fecha_api)
            for raw in iterator:
                entidad = normalizar_entidad(raw, tipo)
                codigo = (entidad or {}).get("codigo", "")
                if not codigo or codigo in seen:
                    continue
                seen.add(codigo)
                items.append((entidad, dia_iso))
                if len(items) >= min(max_reg, disponible):
                    logger.info("[SYNC] Límite alcanzado (%d)", len(items))
                    break
            if len(items) >= min(max_reg, disponible):
                break
    except QuotaExhaustedException:
        logger.warning("[SYNC] Cuota agotada user=%d tras %d items", user_id, len(items))
    except Exception:
        logger.exception("[SYNC] Error tipo=%s user=%d", tipo, user_id)

    if items:
        _incrementar_quota(user_id, max(1, len(items) // 100 + 1))
    if not items:
        return []

    nuevos = _upsert_snapshots(tipo, items)
    hechos = _enriquecer_nuevos(tipo, ticket, nuevos, int(settings.ENRICH_ON_SYNC_MAX))
    if hechos:
        _incrementar_quota(user_id, hechos)
    return _datos_de([e["codigo"] for e, _ in items])


def _evaluar_reglas_sobre_entidades(reglas, entidades, user_id, notif_mode="digest") -> Dict:
    from app.webhook_service import encolar_webhook
    alertas_nuevas = 0
    cutoff = _utcnow() - timedelta(days=settings.ALERT_DEDUP_DAYS)

    webhook_url = None
    with get_db() as db:
        cfg = db.query(UserConfig).filter_by(user_id=user_id).first()
        if cfg and cfg.webhook_activo and cfg.webhook_url:
            webhook_url = cfg.webhook_url
        notif_mode = cfg.notif_mode if cfg else notif_mode

    with get_db() as db:
        for regla in reglas:
            # Las reglas llegan desacopladas de la sesión: persistir por id (antes nunca se guardaba)
            db.query(ReglaUsuario).filter_by(id=regla.id).update(
                {"fecha_ultima_ejecucion": _utcnow()}, synchronize_session=False)
            coincidencias = [e for e in entidades if evaluar_regla(regla, e)]
            if not coincidencias:
                continue
            existentes = {
                a.entidad_id for a in db.query(AlertaGenerada.entidad_id).filter(
                    AlertaGenerada.regla_id == regla.id,
                    AlertaGenerada.fecha_alerta >= cutoff,
                ).all()
            }
            ya_alertados = set(existentes)
            for entidad in coincidencias:
                eid = str(entidad.get("codigo") or entidad.get("id") or "")
                if not eid or eid in ya_alertados:
                    continue
                resumen = datos_resumen(entidad)
                alerta = AlertaGenerada(
                    user_id=user_id, regla_id=regla.id, entidad_id=eid,
                    tipo_entidad=getattr(regla, "tipo_entidad", None) or "licitacion",
                    datos_resumen=resumen, enviado_email=False,
                )
                db.add(alerta)
                db.flush()
                ya_alertados.add(eid)
                alertas_nuevas += 1

                if webhook_url:
                    encolar_webhook(webhook_url, regla.nombre_regla, resumen, user_id, alerta_id=alerta.id)

                if notif_mode == "realtime":
                    encolar_alerta(
                        regla.nombre_regla, resumen, regla.emails_lista,
                        alerta_id=alerta.id, user_id=user_id,
                    )

    return {"alertas_nuevas": alertas_nuevas}


def _ciclo_usuario(user: User, ticket: str) -> Dict:
    logger.info("[USER %d] Ciclo para %s", user.id, user.email)

    with get_db() as db:
        reglas = db.query(ReglaUsuario).filter_by(user_id=user.id, activa=True).all()
        cfg = db.query(UserConfig).filter_by(user_id=user.id).first()
        notif_mode = cfg.notif_mode if cfg else "digest"

    if not reglas:
        return {"reglas_evaluadas": 0, "alertas_nuevas": 0}

    tipos = {r.tipo_entidad for r in reglas} - {"compra_agil"}
    todas: Dict[str, List[Dict]] = {}
    cutoff_sinc = _utcnow() - timedelta(hours=2)

    for tipo in tipos:
        with get_db() as db:
            snaps = db.query(LicitacionSnapshot).filter(
                LicitacionSnapshot.tipo == tipo,
                LicitacionSnapshot.fecha_sincronizacion >= cutoff_sinc,
            ).all()
            if snaps:
                logger.info("[USER %d] Reutilizando %d del snapshot (< 2h)", user.id, len(snaps))
                todas[tipo] = [s.datos for s in snaps if s.datos]
            else:
                todas[tipo] = _sincronizar_tipo(tipo, ticket, user.id)

    total_alertas = 0
    for tipo, entidades in todas.items():
        reglas_tipo = [r for r in reglas if r.tipo_entidad == tipo]
        if not reglas_tipo or not entidades:
            continue
        stats = _evaluar_reglas_sobre_entidades(reglas_tipo, entidades, user.id, notif_mode)
        total_alertas += stats["alertas_nuevas"]

    if notif_mode == "digest" and total_alertas > 0:
        cutoff_hoy = _utcnow() - timedelta(hours=1)
        with get_db() as db:
            alertas_hoy = db.query(AlertaGenerada).filter(
                AlertaGenerada.user_id == user.id,
                AlertaGenerada.fecha_alerta >= cutoff_hoy,
                AlertaGenerada.enviado_email == False,
            ).all()
            email_user = user.email
            resumen_alertas = [{
                "regla": a.regla.nombre_regla if a.regla else "\u2014",
                "datos": a.datos_resumen,
            } for a in alertas_hoy]
            ids_actualizar = [a.id for a in alertas_hoy]

        if resumen_alertas:
            # Obj3: no marcar enviado_email aquí — outbox tras envío OK
            encolar_digest(email_user, resumen_alertas, user_id=user.id, alerta_ids=ids_actualizar)

    logger.info("[USER %d] Ciclo OK: %d alertas nuevas", user.id, total_alertas)
    return {"reglas_evaluadas": len(reglas), "alertas_nuevas": total_alertas}


_ciclo_lock = threading.Lock()


def _descifrar_ticket_de(user_id: int) -> Optional[str]:
    with get_db() as db:
        row = db.query(UserTicket).filter_by(user_id=user_id, activo=True).first()
        if not row:
            return None
        try:
            return row.get_ticket()
        except ValueError:
            return None


def _sincronizar_catalogo(users: List[User]) -> None:
    """Refresca el catálogo (licitaciones + OC) con el primer ticket usable, tenga o no reglas
    algún usuario: así el dashboard muestra datos recientes aunque nadie haya creado reglas."""
    cutoff = _utcnow() - timedelta(hours=2)
    for user in users:
        ticket = _descifrar_ticket_de(user.id)
        if not ticket:
            continue
        for tipo in ("licitacion", "orden_compra"):
            with get_db() as db:
                reciente = db.query(LicitacionSnapshot.id).filter(
                    LicitacionSnapshot.tipo == tipo,
                    LicitacionSnapshot.fecha_sincronizacion >= cutoff,
                ).first()
            if not reciente:
                _sincronizar_tipo(tipo, ticket, user.id)
        return


def ejecutar_ciclo_completo() -> Dict:
    if not _ciclo_lock.acquire(blocking=False):
        logger.warning("Ciclo ya en ejecución: se omite este disparo")
        return {"usuarios_procesados": 0, "alertas_nuevas": 0, "errores": 0, "omitido": True}
    try:
        return _ciclo_completo()
    finally:
        _ciclo_lock.release()


def _ciclo_completo() -> Dict:
    logger.info("=== Ciclo multi-tenant ===")
    stats = {"usuarios_procesados": 0, "alertas_nuevas": 0, "errores": 0}
    with get_db() as db:
        users = db.query(User).filter_by(activo=True).all()

    try:
        _sincronizar_catalogo(users)
    except Exception:
        stats["errores"] += 1
        logger.exception("Sincronización del catálogo")

    for user in users:
        try:
            with get_db() as db:
                ticket_row = db.query(UserTicket).filter_by(user_id=user.id, activo=True).first()
                if not ticket_row:
                    continue
                try:
                    ticket = ticket_row.get_ticket()
                except ValueError:
                    # FERNET_KEY distinta a la usada al guardar el ticket: no es un bug de la app.
                    stats["errores"] += 1
                    logger.error(
                        "user_id=%s: su ticket no se puede descifrar (FERNET_KEY distinta a la "
                        "original). Restaura la FERNET_KEY antigua o pide al usuario volver a "
                        "guardar su ticket en Configuración.", user.id)
                    continue
            r = _ciclo_usuario(user, ticket)
            stats["usuarios_procesados"] += 1
            stats["alertas_nuevas"] += r.get("alertas_nuevas", 0)
        except Exception:
            stats["errores"] += 1
            logger.exception("Ciclo user_id=%s", user.id)

    encolar_resumen_admin(stats)
    logger.info("Ciclo fin: %s", stats)
    return stats


def ejecutar_regla_manualmente(
    regla_id: int,
    ticket_override: Optional[str] = None,
    user_id: Optional[int] = None,
) -> Dict:
    """Ejecuta una regla. Si se pasa user_id, la regla DEBE pertenecerle (anti-IDOR)."""
    with get_db() as db:
        q = db.query(ReglaUsuario).filter_by(id=regla_id)
        if user_id is not None:
            q = q.filter_by(user_id=user_id)
        regla = q.first()
        if not regla:
            return {"error": "Regla no encontrada"}
        regla_user_id = regla.user_id
        tipo = regla.tipo_entidad
        cfg = db.query(UserConfig).filter_by(user_id=regla_user_id).first()
        mode = cfg.notif_mode if cfg else "digest"
        db.expunge(regla)

    ticket = ticket_override or _descifrar_ticket_de(regla_user_id)
    if not ticket:
        return {"error": "Sin ticket API (o no se puede descifrar: vuelve a guardarlo en Configuración)"}
    # Sesión cerrada durante la red; se sincroniza hoy + ayer (rápido, para uso interactivo).
    entidades = _sincronizar_tipo(tipo, ticket, regla_user_id, dias=1)
    return _evaluar_reglas_sobre_entidades([regla], entidades, regla_user_id, mode)


def iniciar_scheduler() -> None:
    global _scheduler
    if _scheduler and _scheduler.running:
        return
    tz = pytz.timezone(settings.TIMEZONE)
    _scheduler = BackgroundScheduler(timezone=tz)
    _scheduler.add_job(
        ejecutar_ciclo_completo,
        CronTrigger(hour=settings.scheduler_hours, minute=settings.SCHEDULER_MINUTE, timezone=tz),
        id="ciclo_diario", replace_existing=True, coalesce=True, misfire_grace_time=3600,
    )
    _scheduler.start()
    logger.info("Scheduler horas=%s min=%02d %s", settings.scheduler_hours, settings.SCHEDULER_MINUTE, settings.TIMEZONE)


def detener_scheduler() -> None:
    global _scheduler
    if _scheduler:
        _scheduler.shutdown(wait=False)
        _scheduler = None

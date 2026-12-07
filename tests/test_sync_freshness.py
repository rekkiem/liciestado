"""Frescura de datos: ventana de días, no-pisar enriquecimiento, enriquecer nuevos, catálogo sin reglas."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from tests.helpers import mk_user as _mk_user


class FakeClient:
    """Sustituye MercadoPublicoClient: un listado por día y detalle por código."""
    dias_pedidos: list = []
    listado = {}          # ddmmaaaa -> [raw]
    detalles = {}         # codigo -> raw detalle
    detalle_error = None  # excepción a lanzar al pedir detalle

    def __init__(self, *a, **k):
        pass

    @staticmethod
    def to_api_date(dt):
        return dt.strftime("%d%m%Y")

    def iter_licitaciones(self, fecha_desde=None, **k):
        FakeClient.dias_pedidos.append(fecha_desde)
        yield from FakeClient.listado.get(fecha_desde, [])

    def iter_ordenes_compra(self, fecha_desde=None, **k):
        return iter(())

    def get_licitacion_detalle(self, codigo):
        if FakeClient.detalle_error:
            raise FakeClient.detalle_error
        return FakeClient.detalles.get(codigo)

    def get_oc_detalle(self, codigo):
        return None


@pytest.fixture()
def fake(monkeypatch):
    import app.api_client as api
    FakeClient.dias_pedidos, FakeClient.listado = [], {}
    FakeClient.detalles, FakeClient.detalle_error = {}, None
    monkeypatch.setattr(api, "MercadoPublicoClient", FakeClient)
    monkeypatch.setattr(api, "make_enrich_client", lambda ticket=None: FakeClient())
    return FakeClient


def _hoy_api():
    return datetime.now(ZoneInfo("America/Santiago")).strftime("%d%m%Y")


def _raw(codigo, nombre="Compra de laptops"):
    return {"CodigoExterno": codigo, "Nombre": nombre, "CodigoEstado": 2}


def _detalle(codigo, region=13, monto=5_000_000, org="Municipalidad X"):
    return {**_raw(codigo), "MontoEstimado": monto,
            "Comprador": {"NombreOrganismo": org, "CodigoOrganismo": "1", "CodigoRegion": region}}


def test_sync_pide_hoy_y_dias_previos(app, fake):
    import app.scheduler as sch
    uid = _mk_user("s1@test.com")
    sch._sincronizar_tipo("licitacion", "T", uid)
    assert len(fake.dias_pedidos) == 3                      # SYNC_DIAS_ATRAS=2 → hoy, ayer, anteayer
    assert fake.dias_pedidos[-1] == _hoy_api()              # incluye HOY (antes solo pedía ayer)
    assert len(set(fake.dias_pedidos)) == 3


def test_nuevos_se_enriquecen_y_reciben_fecha(app, fake, monkeypatch):
    import app.scheduler as sch
    from app.database import SessionLocal
    from app.models import LicitacionSnapshot
    uid = _mk_user("s2@test.com")
    fake.listado[_hoy_api()] = [_raw("1-L1"), _raw("2-L1")]
    fake.detalles = {"1-L1": _detalle("1-L1"), "2-L1": _detalle("2-L1", region=5)}
    datos = sch._sincronizar_tipo("licitacion", "T", uid)
    assert {d["codigo"] for d in datos} == {"1-L1", "2-L1"}
    with SessionLocal() as db:
        s = db.query(LicitacionSnapshot).filter_by(codigo="1-L1").one()
        assert s.region == 13 and s.monto_clp == 5_000_000
        assert s.datos["organismo"] == "Municipalidad X"
        assert s.fecha_publicacion is not None and s.detalle_obtenido_en is not None


def test_resincronizar_no_borra_enriquecimiento(app, fake):
    import app.scheduler as sch
    from app.database import SessionLocal
    from app.models import LicitacionSnapshot
    uid = _mk_user("s3@test.com")
    fake.listado[_hoy_api()] = [_raw("1-L1")]
    fake.detalles = {"1-L1": _detalle("1-L1")}
    sch._sincronizar_tipo("licitacion", "T", uid)
    fake.detalles = {}                                      # 2º ciclo: el listado vuelve SIN región/monto
    sch._sincronizar_tipo("licitacion", "T", uid)
    with SessionLocal() as db:
        s = db.query(LicitacionSnapshot).filter_by(codigo="1-L1").one()
        assert s.region == 13 and s.monto_clp == 5_000_000
        assert s.datos["organismo"] == "Municipalidad X" and s.datos["_enriquecido"] is True


def test_presupuesto_de_enriquecimiento_y_corte_por_429(app, fake, monkeypatch):
    import app.scheduler as sch
    from app.api_client import RateLimitedException
    monkeypatch.setattr("config.settings.ENRICH_ON_SYNC_MAX", 2)
    uid = _mk_user("s4@test.com")
    fake.listado[_hoy_api()] = [_raw(f"{i}-L1") for i in range(5)]
    fake.detalles = {f"{i}-L1": _detalle(f"{i}-L1") for i in range(5)}
    n = sch._sincronizar_tipo("licitacion", "T", uid)
    assert len(n) == 5                                      # todo se guarda, solo 2 con detalle
    fake.detalle_error = RateLimitedException("429")
    assert sch._enriquecer_nuevos("licitacion", "T", ["x"], 10) == 0   # corte limpio, sin excepción


def test_regla_por_region_dispara_con_datos_nuevos(app, fake):
    import app.scheduler as sch
    from app.database import SessionLocal
    from app.models import ReglaUsuario, AlertaGenerada
    uid = _mk_user("s5@test.com")
    fake.listado[_hoy_api()] = [_raw("1-L1", "Notebooks"), _raw("2-L1", "Notebooks")]
    fake.detalles = {"1-L1": _detalle("1-L1", region=13), "2-L1": _detalle("2-L1", region=5)}
    with SessionLocal() as db:
        db.add(ReglaUsuario(user_id=uid, nombre_regla="RM", tipo_entidad="licitacion",
                            filtros={"region": 13}, email_destino="s5@test.com", activa=True))
        db.commit()
        regla = db.query(ReglaUsuario).first()
        db.expunge(regla)
    datos = sch._sincronizar_tipo("licitacion", "T", uid)
    out = sch._evaluar_reglas_sobre_entidades([regla], datos, uid, "digest")
    assert out["alertas_nuevas"] == 1
    with SessionLocal() as db:
        assert [a.entidad_id for a in db.query(AlertaGenerada).all()] == ["1-L1"]
        assert db.query(ReglaUsuario).first().fecha_ultima_ejecucion is not None


def test_catalogo_se_sincroniza_aunque_nadie_tenga_reglas(app, fake, monkeypatch):
    import app.scheduler as sch
    from app.auth import guardar_ticket
    from app.database import SessionLocal
    from app.models import LicitacionSnapshot
    uid = _mk_user("s6@test.com")
    guardar_ticket(uid, "TICKET-DEMO-123456")
    fake.listado[_hoy_api()] = [_raw("9-L1")]
    monkeypatch.setattr(sch, "encolar_resumen_admin", lambda stats: None)
    stats = sch.ejecutar_ciclo_completo()
    assert stats["errores"] == 0
    with SessionLocal() as db:
        assert db.query(LicitacionSnapshot).filter_by(codigo="9-L1").count() == 1


def test_ciclos_no_se_solapan(app, monkeypatch):
    import app.scheduler as sch
    assert sch._ciclo_lock.acquire(blocking=False)
    try:
        assert sch.ejecutar_ciclo_completo().get("omitido") is True
    finally:
        sch._ciclo_lock.release()


def test_scheduler_hours_parsing(monkeypatch):
    import config
    s = config.Settings(SCHEDULER_HOURS="6, 12,18,99,x,12")
    assert s.scheduler_hours == "6,12,18"
    assert config.Settings(SCHEDULER_HOURS="", SCHEDULER_HOUR=7).scheduler_hours == "7"

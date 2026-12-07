"""Hardening MVP: open-redirect, IDOR, rate limit, CSV injection, email escaping,
password/email validation, cookies, logout POST, healthz sin detalle."""
from __future__ import annotations

import pytest


from tests.helpers import mk_user as _mk_user  # noqa: E402


def _login(c, email):
    return c.post("/login", data={"email": email, "password": "pass12345"})


# ── Redirects ─────────────────────────────────────────────────
@pytest.mark.parametrize("target,ok", [
    ("/reglas", True), ("/a?b=1", True),
    ("//evil.com", False), ("https://evil.com", False), ("/\\evil.com", False),
    ("javascript:alert(1)", False), ("", False), (None, False),
])
def test_is_safe_redirect(target, ok):
    from app.security import is_safe_redirect
    assert is_safe_redirect(target) is ok


def test_login_ignores_open_redirect(app):
    _mk_user("a@test.com")
    c = app.test_client()
    r = c.post("/login?next=//evil.com", data={"email": "a@test.com", "password": "pass12345"})
    assert r.status_code == 302
    assert "evil.com" not in r.headers["Location"]


# ── Logout solo POST ──────────────────────────────────────────
def test_logout_requires_post(app):
    _mk_user("b@test.com")
    c = app.test_client()
    _login(c, "b@test.com")
    assert c.get("/logout").status_code == 405
    assert c.post("/logout").status_code == 302


# ── IDOR: ejecutar regla ajena ────────────────────────────────
def test_run_rule_of_other_user_is_rejected(app):
    from app.database import SessionLocal
    from app.models import ReglaUsuario
    from app.scheduler import ejecutar_regla_manualmente
    owner = _mk_user("owner@test.com")
    other = _mk_user("other@test.com")
    with SessionLocal() as db:
        r = ReglaUsuario(user_id=owner, nombre_regla="r", tipo_entidad="licitacion",
                         filtros={}, email_destino="owner@test.com", activa=True)
        db.add(r); db.commit(); rid = r.id
    res = ejecutar_regla_manualmente(rid, ticket_override="X", user_id=other)
    assert res == {"error": "Regla no encontrada"}


# ── Rate limit ────────────────────────────────────────────────
def test_register_rate_limited(app):
    from app.security import reset_rate_limits
    reset_rate_limits()
    c = app.test_client()
    codes = [c.post("/register", data={"email": f"x{i}@t.com", "password": "short", "password2": "short"}).status_code
             for i in range(15)]
    assert 429 in codes
    reset_rate_limits()


# ── Validación de credenciales ────────────────────────────────
def test_register_invalid_email_and_long_password(app):
    from app.auth import registrar_usuario, EmailInvalido, PasswordDebil
    with pytest.raises(EmailInvalido):
        registrar_usuario("no-es-email", "Password123!", "x")
    with pytest.raises(PasswordDebil):
        registrar_usuario("ok@test.com", "a" * 100, "x")


def test_register_route_invalid_email_is_not_500(app):
    from app.security import reset_rate_limits
    reset_rate_limits()
    c = app.test_client()
    r = c.post("/register", data={"email": "nope", "password": "Password123!", "password2": "Password123!"})
    assert r.status_code in (200, 302)


# ── CSV formula injection ─────────────────────────────────────
@pytest.mark.parametrize("raw,expected", [
    ("=HYPERLINK(\"http://x\")", "'=HYPERLINK(\"http://x\")"),
    ("+1+1", "'+1+1"), ("-2", "'-2"), ("@SUM(A1)", "'@SUM(A1)"),
    ("normal", "normal"), (None, None), (123, 123),
])
def test_csv_safe(raw, expected):
    from app.security import csv_safe
    assert csv_safe(raw) == expected


def test_export_csv_escapes_formulas(app):
    from app.database import SessionLocal
    from app.models import LicitacionSnapshot
    _mk_user("csv@test.com")
    with SessionLocal() as db:
        db.add(LicitacionSnapshot(codigo="1-L1", tipo="licitacion",
                                  datos={"titulo": "=cmd|' /C calc'!A0", "organismo": "Org"}))
        db.commit()
    c = app.test_client()
    _login(c, "csv@test.com")
    body = c.get("/licitaciones/export.csv").get_data(as_text=True)
    assert "'=cmd" in body
    assert ",=cmd" not in body


# ── Email HTML escaping ───────────────────────────────────────
def test_email_html_is_escaped():
    from app.email_service import _html_alerta, _html_digest
    ent = {"titulo": "<script>alert(1)</script>", "organismo": "<b>x</b>",
           "link_detalle": "javascript:alert(1)"}
    html = _html_alerta("<img src=x onerror=1>", ent)
    assert "<script>" not in html and "<img src=x" not in html
    assert 'href="javascript:' not in html
    d = _html_digest([{"titulo": "<script>x</script>", "regla": "<i>", "link_detalle": "data:text/html,x"}])
    assert "<script>" not in d and "data:text" not in d


def test_smtp_failure_makes_outbox_retry(monkeypatch):
    from app import email_service as es
    monkeypatch.setattr(es, "_enviar_raw", lambda *a, **k: False)
    with pytest.raises(es.EmailSendError):
        es.enviar_payload_email("a@test.com", {"tipo": "alerta", "regla": "r", "entidad": {"titulo": "t"}})


# ── Filtros y orden de /licitaciones ──────────────────────────
def test_licitaciones_filters_and_title_sort(app):
    from datetime import datetime
    from app.database import SessionLocal
    from app.models import LicitacionSnapshot
    _mk_user("f@test.com")
    with SessionLocal() as db:
        db.add_all([
            LicitacionSnapshot(codigo="A", tipo="licitacion", datos={"titulo": "Zeta"},
                               fecha_publicacion=datetime(2026, 1, 10), region=13),
            LicitacionSnapshot(codigo="B", tipo="licitacion", datos={"titulo": "Alfa"},
                               fecha_publicacion=datetime(2026, 3, 10)),
        ])
        db.commit()
    c = app.test_client()
    _login(c, "f@test.com")
    r = c.get("/licitaciones?fd=2026-02-01").get_data(as_text=True)
    assert "Alfa" in r and "Zeta" not in r
    r = c.get("/licitaciones?enr=si").get_data(as_text=True)
    assert "Zeta" in r and "Alfa" not in r
    r = c.get("/licitaciones?orden=titulo_asc").get_data(as_text=True)
    assert r.index("Alfa") < r.index("Zeta")


# ── Rule validation ───────────────────────────────────────────
def test_rule_form_rejects_bad_type_and_filters(app):
    from app.database import SessionLocal
    from app.models import ReglaUsuario
    _mk_user("r@test.com")
    c = app.test_client()
    _login(c, "r@test.com")
    for data in (
        {"nombre_regla": "x", "tipo_entidad": "compra_agil", "email_destino": "r@test.com", "filtros": "{}"},
        {"nombre_regla": "x", "tipo_entidad": "licitacion", "email_destino": "mal", "filtros": "{}"},
        {"nombre_regla": "x", "tipo_entidad": "licitacion", "email_destino": "r@test.com", "filtros": "[1]"},
        {"nombre_regla": "x", "tipo_entidad": "licitacion", "email_destino": "r@test.com", "filtros": '{"nope": 1}'},
    ):
        c.post("/reglas/nueva", data=data)
    with SessionLocal() as db:
        assert db.query(ReglaUsuario).count() == 0
    c.post("/reglas/nueva", data={"nombre_regla": "ok", "tipo_entidad": "licitacion",
                                  "email_destino": "r@test.com", "filtros": '{"region": 13}'})
    with SessionLocal() as db:
        assert db.query(ReglaUsuario).count() == 1


# ── Config / cookies / healthz ────────────────────────────────
def test_cookie_flags_and_error_handlers(app):
    assert app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert app.config["SESSION_COOKIE_SAMESITE"] == "Lax"
    c = app.test_client()
    r = c.get("/no-existe")
    assert r.status_code == 404
    assert "Traceback" not in r.get_data(as_text=True)


def test_healthz_does_not_leak_error_detail(app, monkeypatch):
    import app.database as dbmod

    class Boom:
        def connect(self):
            raise RuntimeError("password=supersecreto host=db")
    monkeypatch.setattr(dbmod, "engine", Boom())
    r = app.test_client().get("/healthz")
    assert r.status_code == 503
    assert "supersecreto" not in r.get_data(as_text=True)


def test_config_cookie_secure_and_redact(monkeypatch):
    import config
    s = config.Settings(APP_ENV="production", COOKIE_SECURE=None)
    assert s.cookie_secure is True
    assert config.Settings(APP_ENV="development", COOKIE_SECURE=None).cookie_secure is False
    assert config.Settings(APP_ENV="production", COOKIE_SECURE=False).cookie_secure is False
    assert "secreto" not in config.redact_db_url("postgresql+psycopg://u:secreto@h:5432/d")


def test_production_rejects_weak_secret(monkeypatch):
    import config
    from app.security import check_insecure_defaults
    monkeypatch.setattr(config.settings, "APP_ENV", "production")
    monkeypatch.setattr(config.settings, "SECRET_KEY", "corta")
    with pytest.raises(RuntimeError):
        check_insecure_defaults()


def test_cycle_survives_undecryptable_ticket(app, monkeypatch):
    """FERNET_KEY cambiada: el ciclo no revienta ni imprime traceback, cuenta 1 error."""
    from app.database import SessionLocal
    from app.models import UserTicket
    import app.scheduler as sch
    uid = _mk_user("fk@test.com")
    with SessionLocal() as db:
        db.add(UserTicket(user_id=uid, ticket_cifrado="no-descifrable", activo=True))
        db.commit()
    monkeypatch.setattr(sch, "encolar_resumen_admin", lambda stats: None)
    stats = sch.ejecutar_ciclo_completo()
    assert stats["errores"] == 1 and stats["usuarios_procesados"] == 0


def test_create_admin_on_fresh_db_and_promote_existing(tmp_path):
    """--create-admin funciona en BD vacía y promueve a un usuario ya existente (sin colgarse)."""
    import subprocess, sys, os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{tmp_path}/t.db", APP_ENV="development",
               SECRET_KEY="x" * 40, FERNET_KEY="nxnwbct6-gajdCxxUTPWtgAdrdQhtErWQkERhrABPpg=")
    run = lambda *a: subprocess.run([sys.executable, *a], cwd=root, env=env,
                                    capture_output=True, text=True, timeout=60)
    r = run("main.py", "--create-admin", "ad@test.com", "ClaveLarga12345")
    assert r.returncode == 0, r.stderr[-500:]
    r = run("main.py", "--create-admin", "ad@test.com", "otra-clave-xyz-123")   # ya existe
    assert r.returncode == 0, r.stderr[-500:]
    r = run("scripts/hacer_pro.py", "ad@test.com", "--free")
    assert r.returncode == 0 and "plan=free" in r.stdout
    r = run("scripts/hacer_pro.py", "ad@test.com")
    assert "plan=pro" in r.stdout


def test_etiqueta_plan_pro_prueba_y_free(app):
    from datetime import datetime, timedelta
    from app.auth import cargar_usuario
    from app.database import SessionLocal
    from app.models import UserConfig
    pro = _mk_user("pp@test.com", plan="pro")
    free = _mk_user("ff@test.com", plan="free")
    trial = _mk_user("tt@test.com", plan="free")
    with SessionLocal() as db:
        db.add(UserConfig(user_id=trial, trial_pro_hasta=datetime.utcnow() + timedelta(days=10)))
        db.commit()
    assert cargar_usuario(str(pro)).etiqueta_plan == "PRO"
    assert cargar_usuario(str(free)).etiqueta_plan == "FREE" and not cargar_usuario(str(free)).es_pro
    u = cargar_usuario(str(trial))
    assert u.es_pro and u.etiqueta_plan.startswith("PRO (prueba hasta")


def test_sqlite_nueva_queda_en_head_y_reinicio_limpio(tmp_path):
    """BD SQLite nueva → stamp head; 2º arranque sin 'table already exists' (antes quedaba en 001)."""
    import subprocess, sys, os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{tmp_path}/n.db", SECRET_KEY="x" * 40,
               FERNET_KEY="nxnwbct6-gajdCxxUTPWtgAdrdQhtErWQkERhrABPpg=")
    code = "import logging;logging.basicConfig(level=logging.WARNING);from app.database import init_db;init_db()"
    for _ in range(2):
        r = subprocess.run([sys.executable, "-c", code], cwd=root, env=env, capture_output=True, text=True, timeout=60)
        assert r.returncode == 0 and "already exists" not in r.stderr, r.stderr[-400:]
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    import sqlite3
    head = ScriptDirectory.from_config(Config(os.path.join(root, "alembic.ini"))).get_current_head()
    assert sqlite3.connect(f"{tmp_path}/n.db").execute("select version_num from alembic_version").fetchone()[0] == head

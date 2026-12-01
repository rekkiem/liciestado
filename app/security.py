"""
app/security.py — Seguridad: CSRF, rate limiting auth, security headers, redirects seguros.
"""
from __future__ import annotations
import logging
import os
import time
from collections import defaultdict
from threading import Lock
from urllib.parse import urlparse

from flask import request, abort
from flask_wtf.csrf import CSRFProtect

logger = logging.getLogger(__name__)

# CSRF global
csrf = CSRFProtect()

# ── Rate limiter simple en memoria ────────────────────────────────────────────
# Válido porque la app corre con UN solo proceso (scheduler + workers viven
# dentro del proceso web). Si algún día se escala a varios procesos, mover a Redis.
_auth_attempts: dict = defaultdict(list)
_auth_lock = Lock()


def _limits() -> tuple[int, int]:
    from config import settings
    return max(1, int(settings.LOGIN_RATE_LIMIT)), max(1, int(settings.LOGIN_RATE_WINDOW_SEC))


def check_auth_rate_limit(bucket: str = "auth"):
    """Llamar desde endpoints sensibles (login/registro/ticket). 429 si excede."""
    max_attempts, window = _limits()
    ip = request.remote_addr or "unknown"
    key = f"{bucket}:{ip}"
    now = time.monotonic()
    with _auth_lock:
        attempts = [t for t in _auth_attempts[key] if now - t < window]
        attempts.append(now)
        _auth_attempts[key] = attempts
        # Evita crecimiento sin límite de la tabla en memoria
        if len(_auth_attempts) > 10_000:
            for k in [k for k, v in _auth_attempts.items() if not v or now - v[-1] >= window]:
                _auth_attempts.pop(k, None)
        if len(attempts) > max_attempts:
            logger.warning("Rate limit '%s' superado para IP: %s (%d intentos)", bucket, ip, len(attempts))
            abort(429)


def reset_rate_limits() -> None:
    """Uso en tests."""
    with _auth_lock:
        _auth_attempts.clear()


# ── Redirect seguro (anti open-redirect) ──────────────────────────────────────
def is_safe_redirect(target: str | None) -> bool:
    """True solo para rutas internas relativas (/algo). Rechaza //host, esquemas y backslashes."""
    if not target or not isinstance(target, str):
        return False
    t = target.strip()
    if not t.startswith("/") or t.startswith("//") or "\\" in t:
        return False
    parsed = urlparse(t)
    return not parsed.scheme and not parsed.netloc


# ── CSV seguro (anti formula-injection en Excel/Sheets) ───────────────────────
_CSV_DANGEROUS = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(value):
    """Neutraliza celdas que Excel interpretaría como fórmula (=, +, -, @).

    Los datos vienen del portal público y de reglas de usuarios: no son de confianza.
    Números y None pasan intactos.
    """
    if value is None or isinstance(value, (int, float, bool)):
        return value
    s = str(value)
    if s and s[0] in _CSV_DANGEROUS:
        return "'" + s
    return s


# ── Security headers ──────────────────────────────────────────────────────────
def add_security_headers(response):
    from config import settings
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"]        = "DENY"
    response.headers["Referrer-Policy"]        = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"]     = "geolocation=(), microphone=(), camera=()"
    # CSP permisivo para Chart.js desde CDN y Google Fonts
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    )
    if settings.cookie_secure:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


_WEAK_SECRETS = {"cambia-esto-en-produccion", "change-me", "secret", "", "cambia-esto-por-un-valor-aleatorio-largo"}


def check_insecure_defaults():
    """Llamar al arranque. Warning en dev; RuntimeError en production.

    "production" = APP_ENV in (production, prod) o FLASK_ENV/ENV == production.
    """
    from config import settings
    problemas = []

    if settings.SECRET_KEY in _WEAK_SECRETS or len(settings.SECRET_KEY) < 32:
        problemas.append("SECRET_KEY (usa >= 32 caracteres aleatorios: openssl rand -hex 32)")

    db = (settings.DATABASE_URL or "").lower()
    if "mp_pass" in db or ":changeme@" in db:
        problemas.append("DATABASE_URL usa la contraseña de ejemplo")

    env_flag = (os.environ.get("FLASK_ENV") or os.environ.get("ENV") or "").lower()
    en_produccion = settings.is_production or env_flag == "production"

    if en_produccion and not settings.cookie_secure:
        problemas.append("COOKIE_SECURE=false en producción (las cookies viajarían sin TLS)")

    if not problemas:
        return
    msg = "DEFAULTS INSEGUROS EN USO: %s. Corrígelos en .env antes de producción." % "; ".join(problemas)
    if en_produccion:
        raise RuntimeError(msg)
    logger.warning("⚠️  %s", msg)

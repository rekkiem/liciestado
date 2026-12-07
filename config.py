from pydantic import field_validator
from pydantic_settings import BaseSettings
from typing import Optional


class Settings(BaseSettings):
    TICKET_MERCADO_PUBLICO: str = ""
    API_BASE_URL: str = "https://api.mercadopublico.cl/servicios/v1"
    API_RATE_PER_SECOND: float = 5.0
    API_RATE_PER_DAY: int = 10_000
    MAX_ENRICH_ATTEMPTS: int = 5
    API_ENRICH_RATE_PER_SECOND: float = 2.0
    API_MAX_RETRIES: int = 5
    API_CIRCUIT_BREAKER_THRESHOLD: int = 3
    API_CIRCUIT_BREAKER_PAUSE_SEC: float = 900.0

    DATABASE_URL: str = "sqlite:///./mercadopublico.db"

    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = ""
    SMTP_USE_TLS: bool = True

    # Legado (auth básica pre-multitenant). Ya no se usa; se conserva para que
    # un .env antiguo no falle. No se exige en producción.
    DASHBOARD_USER: str = "admin"
    DASHBOARD_PASS: str = "admin"
    SECRET_KEY: str = "cambia-esto-en-produccion"

    FERNET_KEY: str = ""
    APP_ENV: str = "development"  # development | production | staging

    ADMIN_EMAIL: Optional[str] = None
    SCHEDULER_HOUR: int = 6
    SCHEDULER_MINUTE: int = 0
    # Horas (Chile) de cada ciclo de sincronización, ej. "6,12,18". Vacío = solo SCHEDULER_HOUR.
    SCHEDULER_HOURS: str = "6,12,18"
    # La API lista UN día por petición: se sincroniza hoy + N días hacia atrás (cubre caídas/huecos).
    SYNC_DIAS_ATRAS: int = 2
    # Detalle (región/monto/organismo) de licitaciones NUEVAS por ciclo; el listado no los trae.
    ENRICH_ON_SYNC_MAX: int = 150
    TIMEZONE: str = "America/Santiago"
    ALERT_DEDUP_DAYS: int = 30
    APP_BASE_URL: str = "http://localhost:5000"
    PROXY_COUNT: int = 1
    WEBHOOK_HMAC_SECRET: str = ""
    LOGIN_RATE_LIMIT: int = 10
    LOGIN_RATE_WINDOW_SEC: int = 300

    # Cookies de sesión. None = automático (Secure solo en production).
    # Pon COOKIE_SECURE=false SOLO si pruebas por HTTP plano (sin dominio/TLS).
    COOKIE_SECURE: Optional[bool] = None

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}

    @field_validator("API_RATE_PER_DAY")
    @classmethod
    def _cap_daily_quota(cls, v: int) -> int:
        if v > 10_000:
            raise ValueError(
                "API_RATE_PER_DAY no puede superar 10000 (techo duro Mercado Público / producto)."
            )
        if v < 1:
            raise ValueError("API_RATE_PER_DAY debe ser >= 1")
        return v

    @property
    def scheduler_hours(self) -> str:
        """Lista de horas válida para CronTrigger (ej. '6,12,18')."""
        horas = []
        for h in (self.SCHEDULER_HOURS or "").split(","):
            h = h.strip()
            if h.isdigit() and 0 <= int(h) <= 23 and h not in horas:
                horas.append(h)
        return ",".join(horas) if horas else str(self.SCHEDULER_HOUR)

    @property
    def is_production(self) -> bool:
        return (self.APP_ENV or "").strip().lower() in {"production", "prod"}

    @property
    def cookie_secure(self) -> bool:
        if self.COOKIE_SECURE is not None:
            return bool(self.COOKIE_SECURE)
        return self.is_production


settings = Settings()


def redact_db_url(url: str) -> str:
    """Oculta la contraseña de una URL SQLAlchemy para logs."""
    try:
        from sqlalchemy.engine import make_url

        return make_url(url).render_as_string(hide_password=True)
    except Exception:
        return "<db-url>"

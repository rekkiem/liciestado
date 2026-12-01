from flask import Flask, redirect, url_for
from flask_login import LoginManager
from werkzeug.middleware.proxy_fix import ProxyFix

from config import settings

login_manager = LoginManager()

def _format_number(value):
    try:
        return f"{int(value):,}".replace(",", ".")
    except (TypeError, ValueError):
        return value or "—"

def create_app() -> Flask:
    from app.security import check_insecure_defaults
    check_insecure_defaults()

    app = Flask(__name__, template_folder="templates", static_folder="static")
    # Detrás de nginx: X-Forwarded-For / Proto (Obj3)
    n = int(getattr(settings, "PROXY_COUNT", 0) or 0)
    if n > 0:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=n, x_proto=n, x_host=n)
    app.config["SECRET_KEY"] = settings.SECRET_KEY
    app.config["WTF_CSRF_ENABLED"] = not app.config.get("TESTING", False)
    app.config["WTF_CSRF_TIME_LIMIT"] = 3600
    # Cookies de sesión / "recordarme" endurecidas
    secure = settings.cookie_secure
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=secure,
        REMEMBER_COOKIE_HTTPONLY=True,
        REMEMBER_COOKIE_SAMESITE="Lax",
        REMEMBER_COOKIE_SECURE=secure,
        MAX_CONTENT_LENGTH=1 * 1024 * 1024,
    )

    from app.security import csrf, add_security_headers
    csrf.init_app(app)
    app.after_request(add_security_headers)

    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "Inicia sesión para continuar."
    login_manager.login_message_category = "info"

    from app.auth import cargar_usuario
    login_manager.user_loader(cargar_usuario)

    from app.dashboard.routes import bp as dashboard_bp
    from app.dashboard.auth_routes import bp as auth_bp
    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)

    app.jinja_env.filters["format_number"] = _format_number
    app.jinja_env.filters["fmt_monto"] = lambda v: f"${int(v):,.0f}" if v else "—"

    @app.route("/")
    def index():
        from flask_login import current_user
        if current_user.is_authenticated:
            return redirect(url_for("dashboard.home"))
        return redirect(url_for("auth.landing"))

    _register_error_handlers(app)

    @app.route("/healthz")
    def healthz():
        """Obj6: liveness sin auth. 200 si la app responde; 503 si BD no responde."""
        from flask import jsonify
        from sqlalchemy import text
        try:
            from app.database import engine
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return jsonify({"status": "ok"}), 200
        except Exception:
            import logging
            logging.getLogger(__name__).exception("healthz: la BD no responde")
            return jsonify({"status": "error"}), 503  # sin detalle (no filtrar internals)

    return app


def _register_error_handlers(app: Flask) -> None:
    """Respuestas JSON para /api/*, texto simple para el resto; nunca stack traces."""
    import logging
    from flask import jsonify, request
    from flask_wtf.csrf import CSRFError

    log = logging.getLogger(__name__)

    def _resp(code: int, msg: str):
        if request.path.startswith("/api/"):
            return jsonify({"error": msg}), code
        return msg, code

    @app.errorhandler(CSRFError)
    def _csrf(e):
        return _resp(400, "Sesión expirada o formulario inválido. Recarga la página e intenta de nuevo.")

    @app.errorhandler(404)
    def _404(e):
        return _resp(404, "No encontrado")

    @app.errorhandler(429)
    def _429(e):
        return _resp(429, "Demasiados intentos. Espera unos minutos e intenta de nuevo.")

    @app.errorhandler(500)
    def _500(e):
        log.exception("Error 500 no controlado")
        return _resp(500, "Error interno del servidor")

# ── Stage 1: Builder ─────────────────────────────────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc libpq-dev && \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --upgrade pip && \
    pip install --no-cache-dir --prefix=/install -r requirements.txt


# ── Stage 2: Runtime ─────────────────────────────────────────────────────────
FROM python:3.11-slim AS runtime

LABEL description="LiciEstado — Monitor de Mercado Público con alertas"
LABEL version="1.0.0"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=5000 \
    TZ=America/Santiago

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 curl tzdata && \
    rm -rf /var/lib/apt/lists/*

RUN useradd -m -u 1001 appuser

COPY --from=builder /install /usr/local

WORKDIR /app

COPY --chown=appuser:appuser . .

RUN mkdir -p /data /app/logs && \
    chown -R appuser:appuser /data /app/logs

USER appuser

HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD curl -fsS http://localhost:${PORT:-5000}/healthz || exit 1

EXPOSE ${PORT:-5000}

# Entrypoint: normalizar CRLF (Windows checkout) + wait PG + alembic + main
USER root
RUN sed -i 's/\r$//' /app/scripts/docker_entrypoint.sh && \
    chmod +x /app/scripts/docker_entrypoint.sh
USER appuser

# Usar /bin/sh evita "no such file" cuando el shebang llega con \r
ENTRYPOINT ["/bin/sh", "/app/scripts/docker_entrypoint.sh"]
CMD []

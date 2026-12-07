# Makefile — LiciEstado. Uso: make <target>
.DEFAULT_GOAL := help
.PHONY: help install test lint verify run run-once docker-up docker-down docker-logs prod-up prod-logs backup clean

VENV := .venv
PY   := $(VENV)/bin/python
PROD := docker compose -f docker-compose.prod.yml --env-file .env.production

help: ## Muestra esta ayuda
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-14s %s\n", $$1, $$2}'

install: ## Crea venv e instala dependencias
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install --upgrade pip -q
	$(VENV)/bin/pip install -r requirements.txt pytest pyflakes -q
	@[ -f .env ] || (cp .env.example .env && echo "⚠ .env creado desde .env.example; edítalo")

test: ## Ejecuta la suite pytest (SQLite en memoria)
	$(PY) -m pytest -q

lint: ## pyflakes (igual que CI)
	$(PY) -m pyflakes app main.py config.py tests scripts

verify: ## Lint + tests + verificación del MVP (añade ARGS="--api --smtp")
	./scripts/probar_todo.sh $(ARGS)

run: ## Servidor local (scheduler + workers + web)
	$(PY) main.py

run-once: ## Un ciclo de sincronización y salir
	$(PY) main.py --once

docker-up: ## Dev: app + Postgres con Docker Compose
	docker compose up -d --build

docker-down: ## Dev: detener
	docker compose down

docker-logs: ## Dev: logs de la app
	docker compose logs -f app

prod-up: ## Producción (Vultr): build + up
	$(PROD) up -d --build

prod-logs: ## Producción: logs de la app
	$(PROD) logs -f --tail=100 app

backup: ## Producción: backup de Postgres
	./deploy/vultr/backup.sh

clean: ## Limpia caches
	find . -name __pycache__ -type d -prune -exec rm -rf {} + ; rm -rf .pytest_cache

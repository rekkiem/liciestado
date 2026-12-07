#!/usr/bin/env bash
# scripts/probar_todo.sh — lint + tests + verificación del MVP (Linux/Mac/servidor).
# Uso: ./scripts/probar_todo.sh [--api] [--smtp] [--url URL] [--enviar-prueba correo]
set -u
cd "$(dirname "$0")/.."
PY="${PYTHON:-python3}"
fallos=0
echo "=== 1/3 Lint ===";  $PY -m pyflakes app main.py config.py tests scripts || fallos=$((fallos+1))
echo "=== 2/3 Tests ==="; $PY -m pytest -q -p no:warnings || fallos=$((fallos+1))
echo "=== 3/3 Verificación MVP ==="; $PY scripts/verificar_mvp.py "$@" || fallos=$((fallos+1))
[ "$fallos" -eq 0 ] && echo "TODO OK" || echo "$fallos etapa(s) con fallos"
exit "$fallos"

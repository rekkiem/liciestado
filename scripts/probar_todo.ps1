<#
  scripts/probar_todo.ps1 — Corre TODAS las pruebas del MVP (Windows / PowerShell).
  Uso (con el venv activado, desde la raíz del proyecto):
      .\scripts\probar_todo.ps1                 # lint + tests + verificación de datos
      .\scripts\probar_todo.ps1 -Api -Smtp      # + sonda a la API de Mercado Público y login SMTP
      .\scripts\probar_todo.ps1 -Url http://localhost:5000      # + servidor en marcha
      .\scripts\probar_todo.ps1 -Url https://tu-dominio.cl -Api -Smtp -Correo tu@correo.cl
#>
param([switch]$Api, [switch]$Smtp, [string]$Url = "", [string]$Correo = "")
$ErrorActionPreference = "Continue"
$fallos = 0

function Paso($n, $t) { Write-Host "`n=== $n  $t ===" -ForegroundColor Cyan }

Paso "1/4" "Dependencias de prueba"
python -m pip install -q pytest pyflakes 2>&1 | Out-Null
python -c "import sys;print(sys.executable)"

Paso "2/4" "Lint (pyflakes)"
python -m pyflakes app main.py config.py tests scripts
if ($LASTEXITCODE -ne 0) { $fallos++; Write-Host "LINT: FALLO" -ForegroundColor Red } else { Write-Host "LINT: OK" -ForegroundColor Green }

Paso "3/4" "Tests (pytest)"
python -m pytest -q -p no:warnings
if ($LASTEXITCODE -ne 0) { $fallos++; Write-Host "TESTS: FALLO" -ForegroundColor Red } else { Write-Host "TESTS: OK" -ForegroundColor Green }

Paso "4/4" "Verificación del MVP sobre tu BD real"
$args2 = @("scripts/verificar_mvp.py")
if ($Api)    { $args2 += "--api" }
if ($Smtp)   { $args2 += "--smtp" }
if ($Url)    { $args2 += @("--url", $Url) }
if ($Correo) { $args2 += @("--enviar-prueba", $Correo) }
python @args2
if ($LASTEXITCODE -ne 0) { $fallos++ }

Write-Host ""
if ($fallos -eq 0) { Write-Host "TODO OK" -ForegroundColor Green } else { Write-Host "$fallos etapa(s) con fallos" -ForegroundColor Red }
exit $fallos

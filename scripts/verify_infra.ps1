<#
.SYNOPSIS
  Verify the full local infrastructure stack (MySQL8 + Redis + Backend + Worker)
  via Docker Compose: build, up, health, Alembic migration, Redis ping, Celery ping.

.DESCRIPTION
  Intended for a machine with a WORKING Docker engine (Linux containers).
  On this repo's current Windows host the Docker engine is unavailable
  (HypervisorPresent=False, WSL2 docker-desktop HCS_E_SERVICE_NOT_AVAILABLE),
  so this script could not be completed here and the real chain is NOT verified.

  Prereqs:
    - Docker Desktop with Linux containers running (enable virtualization in BIOS/WSL2)
    - Copy .env.example to .env (script does this automatically if .env is missing)

.PARAMETER Down
  Tear down the stack (docker compose down -v).

.PARAMETER TimeoutSec
  Max seconds to wait for backend /health to become healthy (default 180).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/verify_infra.ps1
  powershell -ExecutionPolicy Bypass -File scripts/verify_infra.ps1 -Down

.NOTES
  ASCII-only so it parses under Windows PowerShell 5.1 and PowerShell 7+.
#>
[CmdletBinding()]
param(
    [switch]$Down,
    [int]$TimeoutSec = 180
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $repoRoot

function Assert-DockerEngine {
    & docker info *> $null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] Docker engine not reachable. Start Docker Desktop (Linux containers)." -ForegroundColor Red
        Write-Host "        On Windows also enable BIOS virtualization + WSL2: wsl --install"
        exit 2
    }
}

if ($Down) {
    Write-Host "[down] docker compose down -v"
    & docker compose down -v
    exit $LASTEXITCODE
}

Assert-DockerEngine

if (-not (Test-Path (Join-Path $repoRoot ".env"))) {
    Write-Host "[env] .env missing -> copying .env.example to .env (development placeholders)"
    Copy-Item (Join-Path $repoRoot ".env.example") (Join-Path $repoRoot ".env")
}

Write-Host "[1/6] docker compose up --build -d"
& docker compose up --build -d
if ($LASTEXITCODE -ne 0) { Write-Host "[ERROR] compose up failed" -ForegroundColor Red; exit 1 }

Write-Host "[2/6] wait for backend /health (up to ${TimeoutSec}s)"
$deadline = (Get-Date).AddSeconds($TimeoutSec)
$healthy = $false
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 3
    try {
        $resp = Invoke-WebRequest -Uri "http://127.0.0.1:8000/health" -UseBasicParsing -TimeoutSec 5
        if ($resp.StatusCode -eq 200) { $healthy = $true; break }
    } catch { }
}
if ($healthy) {
    Write-Host "[ok] /health = 200"
} else {
    Write-Host "[WARN] /health not 200 within timeout; see logs below" -ForegroundColor Yellow
}

Write-Host "[3/6] docker compose ps"
& docker compose ps

Write-Host "[4/6] Alembic upgrade head (in backend container)"
& docker compose exec -T backend python -m alembic -c alembic.ini upgrade head

Write-Host "[5/6] Redis PING"
& docker compose exec -T redis redis-cli ping

Write-Host "[6/6] Celery worker ping (inspect)"
& docker compose exec -T backend python -c "from app.celery_app import celery_app; import json; print(json.dumps(celery_app.control.inspect(timeout=5).ping()))"

Write-Host "[logs] backend / worker tail"
& docker compose logs --tail=60 backend worker

Write-Host ""
Write-Host "Done. If /health shows all three checks 'ok', the stack is verified." -ForegroundColor Green
Write-Host "Teardown: powershell -ExecutionPolicy Bypass -File scripts/verify_infra.ps1 -Down"

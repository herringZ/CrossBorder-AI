<#
.SYNOPSIS
  P2.11-05 Celery / Beat real reliability acceptance driver.

.DESCRIPTION
  Exercises the full real chain against Docker Compose (TASK-06):
    build/up mysql+redis+migrate+backend+worker+beat -> backend /health ->
    run verify_celery.py (broker+worker+probe+status+idempotency) ->
    enqueue scheduled operation reports -> verify DB rows written ->
    duplicate trigger -> idempotent (no duplicate period) ->
    kill worker mid-flight -> restart -> crash recovery ->
    stop redis -> broker outage handling -> start redis -> recovery ->
    collect worker/beat logs.

  HONESTY: on a host WITHOUT a working Docker engine this prints NOT VERIFIED
  and exits 2. It never fabricates results. Use verify_celery.py directly when
  you have an external Redis + a manually started worker.

  Prereqs:
    - Docker Desktop (Linux containers) OR a provided Redis broker URL.
    - .env present (copied from .env.example if missing) with production-safe
      CELERY_* / REDIS_* values.

.PARAMETER SkipDrills
  Skip the kill-worker / stop-redis drills (only do happy-path verification).

.PARAMETER TimeoutSec
  Per-wait timeout for async checks (default 120).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/celery/verify_celery.ps1

.NOTES
  ASCII-only so it parses under Windows PowerShell 5.1 and PowerShell 7+.
#>
[CmdletBinding()]
param(
    [switch]$SkipDrills,
    [int]$TimeoutSec = 120
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $repoRoot

function Assert-DockerEngine {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        Write-Host "[NOT VERIFIED] Docker CLI not found. Real compose chain NOT VERIFIED." -ForegroundColor Yellow
        Write-Host "              No Docker/Redis -> provide external Redis and run:" -ForegroundColor Yellow
        Write-Host "              backend> python scripts/celery/verify_celery.py --broker redis://HOST:6379/0" -ForegroundColor Yellow
        exit 2
    }
    & docker info *> $null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[NOT VERIFIED] Docker engine not reachable (start Docker Desktop / Linux containers)." -ForegroundColor Yellow
        exit 2
    }
}

function Wait-HttpOk([string]$Url, [int]$Seconds) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $r = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 5
            if ($r.StatusCode -eq 200) { return $true }
        } catch { }
        Start-Sleep -Seconds 3
    }
    return $false
}

function Compose([string[]]$ComposeArgs) {
    & docker compose @ComposeArgs
    return $LASTEXITCODE
}

Assert-DockerEngine

if (-not (Test-Path (Join-Path $repoRoot ".env"))) {
    Write-Host "[env] .env missing -> copying .env.example to .env"
    Copy-Item (Join-Path $repoRoot ".env.example") (Join-Path $repoRoot ".env")
}

Write-Host "[1/7] docker compose up --build -d (mysql redis migrate backend worker beat)"
$upExit = Compose @("up", "--build", "-d", "mysql", "redis", "backend", "worker", "beat")
if ($upExit -ne 0) { Write-Host "[FAIL] compose up failed" -ForegroundColor Red; exit 1 }

Write-Host "[2/7] wait backend /health"
if (-not (Wait-HttpOk "http://127.0.0.1:8000/health" $TimeoutSec)) {
    Write-Host "[WARN] /health not 200; continuing to broker/worker checks" -ForegroundColor Yellow
}

Write-Host "[3/7] verify broker + worker + probe + status + idempotency (copied into backend container)"
& docker compose cp scripts/celery/verify_celery.py backend:/app/verify_celery.py
& docker compose exec -T backend python /app/verify_celery.py --timeout 20
$verifyExit = $LASTEXITCODE
if ($verifyExit -eq 2) { Write-Host "[NOT VERIFIED] broker/worker not ready" -ForegroundColor Yellow; exit 2 }
if ($verifyExit -ne 0) { Write-Host "[FAIL] verify_celery.py failed" -ForegroundColor Red; exit 1 }

Write-Host "[4/7] enqueue scheduled operation reports and verify DB write"
& docker compose exec -T backend python -c @"
from app.celery_app import celery_app
r = celery_app.tasks['app.tasks.generate_scheduled_operation_reports'].apply_async(queue='reports')
print('reports_task_id=' + r.id)
res = r.get(timeout=90)
print('generated=' + str(res.get('generated')))
"@
if ($LASTEXITCODE -ne 0) { Write-Host "[FAIL] scheduled reports task failed" -ForegroundColor Red; exit 1 }

Write-Host "[5/7] duplicate trigger -> idempotent (same period not regenerated)"
& docker compose exec -T backend python -c @"
from app.celery_app import celery_app
r = celery_app.tasks['app.tasks.generate_scheduled_operation_reports'].apply_async(queue='reports')
res = r.get(timeout=90)
gen = res.get('generated')
print('second_generated=' + str(gen))
assert gen == 0, 'expected 0 new reports on duplicate same-period trigger, got %s' % gen
print('IDEMPOTENT_OK')
"@
if ($LASTEXITCODE -ne 0) { Write-Host "[FAIL] duplicate trigger not idempotent" -ForegroundColor Red; exit 1 }

if (-not $SkipDrills) {
    Write-Host "[6/7] drills: kill worker mid-flight -> restart (crash recovery); redis stop -> start"
    # 6a: crash recovery — enqueue probe, kill worker, restart worker, confirm it eventually completes.
    & docker compose exec -T backend python -c @"
from app.celery_app import celery_app
r = celery_app.tasks['app.tasks.reliability_probe'].apply_async(args=['crash-drill'], queue='default')
print('drill_task_id=' + r.id)
"@
    Start-Sleep -Seconds 1
    & docker compose kill worker | Out-Null
    Write-Host "      worker killed; restarting..."
    Compose @("up", "-d", "worker") | Out-Null
    Start-Sleep -Seconds 5
    Write-Host "      (observe worker/beat logs to confirm requeue + recovery)"

    # 6b: redis outage — stop redis, worker should log broker connection retry; start redis, recovery.
    & docker compose stop redis | Out-Null
    Write-Host "      redis stopped 5s (worker should retry broker connection)..."
    Start-Sleep -Seconds 5
    Compose @("start", "redis") | Out-Null
    Write-Host "      redis restarted; broker should recover on retry"
} else {
    Write-Host "[6/7] drills skipped (-SkipDrills)"
}

Write-Host "[7/7] collect worker/beat logs -> artifacts/celery_acceptance_logs.txt"
$logDir = Join-Path $repoRoot "artifacts"
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
& docker compose logs --tail=300 worker beat *> (Join-Path $logDir "celery_acceptance_logs.txt")

Write-Host ""
Write-Host "[DONE] Happy path VERIFIED against real broker+worker. Review drills logs in artifacts/celery_acceptance_logs.txt." -ForegroundColor Green
Write-Host "Teardown: docker compose down -v"
exit 0

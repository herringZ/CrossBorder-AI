<#
.SYNOPSIS
  Launch a real Celery worker for local / external-Redis verification.

.DESCRIPTION
  Uses the backend virtualenv python and consumes the routed queues explicitly.
  Requires a reachable broker (CELERY_BROKER_URL / REDIS_URL in .env or env).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/celery/run_worker.ps1
  powershell -ExecutionPolicy Bypass -File scripts/celery/run_worker.ps1 -Concurrency 4
#>
[CmdletBinding()]
param(
    [string]$Queues = "default,sync,reports,maintenance",
    [int]$Concurrency = 0,
    [string]$Loglevel = "info"
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$backend = Join-Path $repoRoot "backend"
$venvPy = Join-Path $backend ".venv\Scripts\python.exe"
if (Test-Path $venvPy) { $py = $venvPy } else { $py = "python" }

Set-Location $backend
$celeryArgs = @("-m", "celery", "-A", "app.celery_app.celery_app", "worker",
                "-Q", $Queues, "--loglevel=$Loglevel",
                "--max-tasks-per-child=200")
if ($Concurrency -gt 0) { $celeryArgs += "--concurrency=$Concurrency" }

Write-Host "[worker] $py $($celeryArgs -join ' ')"
& $py @celeryArgs
exit $LASTEXITCODE

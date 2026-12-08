<#
.SYNOPSIS
  Launch a real Celery Beat scheduler for local / external-Redis verification.

.DESCRIPTION
  Uses the backend virtualenv python. Beat only schedules; a worker must also run
  (scripts/celery/run_worker.ps1) to consume the scheduled tasks.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/celery/run_beat.ps1
#>
[CmdletBinding()]
param(
    [string]$Loglevel = "info",
    [string]$Schedule = "",
    [string]$Pidfile = ""
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$backend = Join-Path $repoRoot "backend"
$venvPy = Join-Path $backend ".venv\Scripts\python.exe"
if (Test-Path $venvPy) { $py = $venvPy } else { $py = "python" }

if (-not $Schedule) { $Schedule = Join-Path $backend "celerybeat-schedule" }
if (-not $Pidfile) { $Pidfile = Join-Path $backend "celerybeat.pid" }

Set-Location $backend
$celeryArgs = @("-m", "celery", "-A", "app.celery_app.celery_app", "beat",
                "--loglevel=$Loglevel", "--schedule=$Schedule", "--pidfile=$Pidfile")

Write-Host "[beat] $py $($celeryArgs -join ' ')"
& $py @celeryArgs
exit $LASTEXITCODE

<#
.SYNOPSIS
  Run the full local infra verification suite (P2.8-05):
    Python 3.12 / MySQL 8 (0001->head + concurrency) / Redis (+ rate-limit) /
    Celery+Beat (worker/beat/retry/idempotency/PII/tenant) / Celery resilience
    (concurrency/restart/disconnect) / Compose + CI static validation.
  and print a consolidated PASS / FAIL / NOT VERIFIED summary.

.NOTES
  Order matters: verify_mysql8 initializes/upgrades the datadir and verify_redis extracts
  redis-server BEFORE the celery scripts consume them. Each verify_*.ps1 leaves its servers
  stopped on exit, so celery_beat and celery_resilience run sequentially.
#>
[CmdletBinding()]
param()
$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot 'lib_infra.ps1')

$repo = Get-RepoRoot
$results = [ordered]@{}
$psExe = (Get-Process -Id $PID).Path
function Run-One($name, [string[]]$argList) {
    Write-Host ""
    Write-Host ("===== {0} =====" -f $name) -ForegroundColor Cyan
    & $psExe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot $argList[0]) @($argList[1..($argList.Count-1)]) 2>&1 | Tee-Object -FilePath (Join-Path (Get-LogDir) ("runall_" + $name + ".log"))
    $code = $LASTEXITCODE
    $results[$name] = switch ($code) { 0 { 'PASS' } 1 { 'FAIL' } 2 { 'NOT VERIFIED' } default { "EXIT $code" } }
}

# Static validation (no external services needed): compose + CI workflow YAML/schema
function Run-Static($name, [string]$script) {
    Write-Host ""
    Write-Host ("===== {0} =====" -f $name) -ForegroundColor Cyan
    $py = Join-Path (Get-InfraRoot) 'py312\Scripts\python.exe'
    if (-not (Test-Path $py)) { $py = 'python' }
    & $py (Join-Path $repo $script) 2>&1 | Tee-Object -FilePath (Join-Path (Get-LogDir) ("runall_" + $name + ".log"))
    $results[$name] = switch ($LASTEXITCODE) { 0 { 'PASS' } default { 'FAIL' } }
}

Run-One 'python312' @('verify_python312.ps1', '-SkipInstall')
Run-Static 'compose' 'scripts/infra/probes/validate_compose.py'
Run-Static 'ci_workflows' 'scripts/ci/validate_ci_workflows.py'
Run-One 'mysql8'    @('verify_mysql8.ps1', '-ReuseInit')
Run-One 'redis'     @('verify_redis.ps1')
Run-One 'celery_beat' @('verify_celery_beat.ps1')
Run-One 'celery_resilience' @('verify_celery_resilience.ps1')

Write-Host ""
Write-Host "================ SUMMARY ================" -ForegroundColor Cyan
$results.GetEnumerator() | ForEach-Object { Write-Host ("{0,-18} {1}" -f $_.Key, $_.Value) }
$bad = @($results.Values | Where-Object { $_ -ne 'PASS' })
if ($bad.Count -eq 0) { Write-Host "ALL: PASS"; exit 0 } else { Write-Host ("ALL: NOT ALL PASS (" + ($bad -join ',') + ")"); exit 1 }

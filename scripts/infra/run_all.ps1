<#
.SYNOPSIS
  Run the full local infra verification suite (Python 3.12 / MySQL 8 / Redis / Celery+Beat)
  and print a consolidated PASS / FAIL / NOT VERIFIED summary.

.NOTES
  Order matters: verify_mysql8 initializes the datadir and verify_redis extracts redis-server
  BEFORE verify_celery_beat consumes them. Each script leaves its own server stopped on exit.
#>
[CmdletBinding()]
param()
$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot 'lib_infra.ps1')

$repo = Get-RepoRoot
$results = [ordered]@{}
# Use the current PowerShell host executable for child runs (pwsh may be absent on some
# hosts). Each verify_*.ps1 calls `exit`, so it must run in a CHILD process, not in-process.
$psExe = (Get-Process -Id $PID).Path
function Run-One($name, [string[]]$argList) {
    Write-Host ""
    Write-Host ("===== {0} =====" -f $name) -ForegroundColor Cyan
    & $psExe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot $argList[0]) @($argList[1..($argList.Count-1)]) 2>&1 | Tee-Object -FilePath (Join-Path (Get-LogDir) ("runall_" + $name + ".log"))
    $code = $LASTEXITCODE
    $results[$name] = switch ($code) { 0 { 'PASS' } 1 { 'FAIL' } 2 { 'NOT VERIFIED' } default { "EXIT $code" } }
}

Run-One 'python312' @('verify_python312.ps1','-SkipInstall')
Run-One 'mysql8'    @('verify_mysql8.ps1','-ReuseInit')
Run-One 'redis'     @('verify_redis.ps1')
Run-One 'celery_beat' @('verify_celery_beat.ps1')

Write-Host ""
Write-Host "================ SUMMARY ================" -ForegroundColor Cyan
$results.GetEnumerator() | ForEach-Object { Write-Host ("{0,-14} {1}" -f $_.Key, $_.Value) }
$bad = @($results.Values | Where-Object { $_ -ne 'PASS' })
if ($bad.Count -eq 0) { Write-Host "ALL: PASS"; exit 0 } else { Write-Host ("ALL: NOT ALL PASS (" + ($bad -join ',') + ")"); exit 1 }

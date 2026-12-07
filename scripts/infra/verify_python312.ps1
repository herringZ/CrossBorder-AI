<#
.SYNOPSIS
  Real Python 3.12 verification: create a 3.12 venv, install backend dev deps, and run
  the backend test suite plus the QA test suite. Emits explicit PASS/FAIL counts.

.DESCRIPTION
  Implements CTO TASK-04 item "Python3.12 (python --version / pytest / pytest qa)".
  THIS ONE IS FULLY RUNNABLE on this host because a real Python 3.12.14 is bundled with
  the harness runtime (C:\Users\<user>\.dsh\...\dependencies\python\python.exe).

.PARAMETER PythonExe
  Real Python 3.12 interpreter. Default: auto-detect (CB_PYTHON312, DSH bundled runtime, py -3.12).

.PARAMETER VenvDir
  Where to create the 3.12 venv. Default: <CB_INFRA_ROOT>\py312

.PARAMETER SkipInstall
  Re-use an existing venv without reinstalling dependencies.

.EXAMPLE
  pwsh -File scripts/infra/verify_python312.ps1
#>
[CmdletBinding()]
param(
    [string]$PythonExe = '',
    [string]$VenvDir = '',
    [switch]$SkipInstall
)

. (Join-Path $PSScriptRoot 'lib_infra.ps1')

$root = Get-InfraRoot
$ErrorActionPreference = 'Continue'
$logDir = Get-LogDir
if (-not $VenvDir) { $VenvDir = Join-Path $root 'py312' }
$repo = Get-RepoRoot
$backend = Join-Path $repo 'backend'

$resolved = Resolve-Python312 -PythonExe $PythonExe
Write-Host "[py312] interpreter: $resolved"
$ver = if ($resolved -eq 'py -3.12') { (& py -3.12 --version 2>&1) -join ' ' } else { (& $resolved --version 2>&1) -join ' ' }
Write-Host "[py312] $ver"

$venvPy = Join-Path $VenvDir 'Scripts\python.exe'
if (-not (Test-Path $venvPy)) {
    Write-Host "[py312] creating venv at $VenvDir"
    Ensure-Dir $VenvDir | Out-Null
    if ($resolved -eq 'py -3.12') { & py -3.12 -m venv $VenvDir } else { & $resolved -m venv $VenvDir }
    if ($LASTEXITCODE -ne 0) { throw "venv creation failed" }
}
$venvVer = (& $venvPy --version 2>&1) -join ' '
Write-Host "[py312] venv python: $venvVer"
if ($venvVer -notmatch '3\.12\.') { throw "venv is not 3.12: $venvVer" }

$constraints = Join-Path $backend 'constraints.txt'
$reqdev = Join-Path $backend 'requirements-dev.txt'
if (-not $SkipInstall) {
    Write-Host "[py312] installing backend dev requirements (constraints + requirements-dev)"
    & $venvPy -m pip install --upgrade pip 2>&1 | Select-Object -Last 1
    & $venvPy -m pip install -c $constraints -r $reqdev 2>&1 | Select-Object -Last 3
    if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
    & $venvPy -m pip check
}

$pytestVer = (& $venvPy -m pytest --version 2>&1) -join ' '
Write-Host "[py312] $pytestVer"

# Robust junit count extraction (do not use [xml] cast: reports may carry non-UTF8 bytes).
function Get-JunitCounts([string]$Path) {
    $raw = Get-Content -Raw -Encoding UTF8 $Path
    return [pscustomobject]@{
        tests    = [regex]::Match($raw, '<testsuite\b[^>]*\btests="(\d+)"').Groups[1].Value
        failures = [regex]::Match($raw, '<testsuite\b[^>]*\bfailures="(\d+)"').Groups[1].Value
        errors   = [regex]::Match($raw, '<testsuite\b[^>]*\berrors="(\d+)"').Groups[1].Value
        skipped  = [regex]::Match($raw, '<testsuite\b[^>]*\bskipped="(\d+)"').Groups[1].Value
    }
}

# ---- backend suite ----
$backendXml = Join-Path $logDir 'py312_backend_junit.xml'
Write-Host "[py312] running backend pytest (backend/tests)"
Push-Location $backend
try {
    & $venvPy -m pytest --junitxml=$backendXml -q -p no:cacheprovider 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'py312_backend_pytest.log') | Out-Null
    $backendExit = $LASTEXITCODE
} finally { Pop-Location }
$b = Get-JunitCounts $backendXml
Write-Host ("[py312] backend: tests={0} failures={1} errors={2} skipped={3} exit={4}" -f $b.tests,$b.failures,$b.errors,$b.skipped,$backendExit)

# ---- QA suite ----
$qaXml = Join-Path $logDir 'py312_qa_junit.xml'
Write-Host "[py312] running QA pytest (qa/)"
Push-Location $repo
try {
    & $venvPy -m pytest qa --junitxml=$qaXml -q -p no:cacheprovider 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'py312_qa_pytest.log') | Out-Null
    $qaExit = $LASTEXITCODE
} finally { Pop-Location }
$q = Get-JunitCounts $qaXml
Write-Host ("[py312] qa: tests={0} failures={1} errors={2} skipped={3} exit={4}" -f $q.tests,$q.failures,$q.errors,$q.skipped,$qaExit)

$ok = ($backendExit -eq 0) -and ($qaExit -eq 0) -and ($b.failures -eq '0') -and ($b.errors -eq '0') -and ($q.failures -eq '0') -and ($q.errors -eq '0')
if ($ok) {
    Write-Host "[py312] RESULT: PASS - Python 3.12 real, backend + qa suites green"
    exit 0
} else {
    Write-Host "[py312] RESULT: FAIL"
    exit 1
}

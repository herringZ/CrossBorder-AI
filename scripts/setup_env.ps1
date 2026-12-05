<#
.SYNOPSIS
  Create/refresh an isolated Python 3.12 venv for the CrossBorder AI backend
  and install locked dependencies.

.DESCRIPTION
  - Runtime baseline is Python 3.12 (same as Docker image python:3.12-slim).
  - Interpreter lookup order: uv-provided CPython 3.12 -> `py -3.12` -> `python` (must be 3.12).
  - Creates the venv only inside this repo; never installs into global site-packages.
  - Applies backend/constraints.txt to prevent version drift.

.PARAMETER VenvPath
  Virtual env folder (relative to repo root). Default: backend/.venv

.PARAMETER RuntimeOnly
  Install only runtime requirements.txt (default: requirements-dev.txt).

.PARAMETER Clear
  Delete and recreate the venv if it already exists.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/setup_env.ps1
  powershell -ExecutionPolicy Bypass -File scripts/setup_env.ps1 -RuntimeOnly -Clear

.NOTES
  This script is intentionally ASCII-only so it parses under both Windows
  PowerShell 5.1 and PowerShell 7+ regardless of console code page.
#>
[CmdletBinding()]
param(
    [string]$VenvPath = "backend/.venv",
    [switch]$RuntimeOnly,
    [switch]$Clear
)

$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$backend = Join-Path $repoRoot "backend"
if (-not (Test-Path $backend)) { throw "backend directory not found: $backend" }

function Resolve-Python312 {
    $candidates = New-Object System.Collections.Generic.List[string]
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        try {
            $p = (& uv python find 3.12 2>$null)
            if ($p) { $candidates.Add(($p | Select-Object -First 1).Trim()) }
        } catch { }
    }
    if (Get-Command py -ErrorAction SilentlyContinue) {
        try {
            $p = (& py -3.12 -c "import sys;print(sys.executable)" 2>$null)
            if ($p) { $candidates.Add(($p | Select-Object -First 1).Trim()) }
        } catch { }
    }
    if (Get-Command python -ErrorAction SilentlyContinue) {
        $candidates.Add((Get-Command python).Source)
    }
    foreach ($c in $candidates) {
        try {
            $ver = & $c -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>$null
            if (($ver | Select-Object -First 1) -eq "3.12") { return $c }
        } catch { }
    }
    return $null
}

$py = Resolve-Python312
if (-not $py) {
    Write-Host "[ERROR] Python 3.12 not found." -ForegroundColor Red
    Write-Host "Pick one and retry:"
    Write-Host "  1) install uv then run: uv python install 3.12"
    Write-Host "  2) install official Python 3.12 so 'py -3.12' works (winget install Python.Python.3.12)"
    Write-Host "  3) use container/CI: docker build -t crossborder-backend ./backend (python:3.12-slim)"
    exit 2
}

$venvFull = Join-Path $repoRoot $VenvPath
if ($Clear -and (Test-Path $venvFull)) {
    Write-Host "Removing old venv: $venvFull"
    Remove-Item -Recurse -Force $venvFull
}

$vpy = Join-Path $venvFull "Scripts/python.exe"

if (-not (Test-Path $vpy)) {
    Write-Host "Creating Python 3.12 venv -> $venvFull"
    # Use stdlib venv so the environment ships with pip (standard, reproducible).
    & $py -m venv $venvFull
}

if (-not (Test-Path $vpy)) { throw "venv creation failed: $vpy" }

$version = & $vpy -c "import sys;print('%d.%d.%d' % sys.version_info[:3])"
if ($version -notlike "3.12.*") { throw "venv is not 3.12.x, got: $version" }
Write-Host "venv Python version: $version"

$reqFile = if ($RuntimeOnly) { "requirements.txt" } else { "requirements-dev.txt" }
$reqPath = Join-Path $backend $reqFile
$constraints = Join-Path $backend "constraints.txt"

Write-Host "Installing $reqFile (with constraints.txt)"
& $vpy -m pip install --upgrade pip
& $vpy -m pip install -c $constraints -r $reqPath
& $vpy -m pip check

Write-Host ""
Write-Host "[OK] Environment ready." -ForegroundColor Green
Write-Host "  Python: $vpy  ($version)"
Write-Host "  Test:   & '$vpy' -m pytest -v    (cwd: backend)"

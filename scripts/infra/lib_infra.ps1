<#
Common helpers for local (non-Docker) real infrastructure verification on Windows.

This library lets the verify_*.ps1 scripts stand up REAL binaries that are NOT
bundled with the repo (MySQL 8 Community Server zip, Redis for Windows zip) under a
scratch root, so the CTO TASK-04 checks can run on a bare Windows host when Docker is
unavailable.

All scripts are ASCII-only so they parse under Windows PowerShell 5.1 and PowerShell 7+.

Configurable via environment variables:
  CB_INFRA_ROOT   scratch root for downloads / data dirs / logs  (default: %USERPROFILE%\.cb-infra-verify)
  CB_MYSQL_PORT   default MySQL port (default 3307)
  CB_REDIS_PORT   default Redis port (default 6380)
  CB_MYSQL_VERSION default MySQL patch version (default 8.0.37)
  CB_PYTHON312    path to a real Python 3.12 interpreter (else auto-detected)
#>

# NOTE: intentionally NOT 'Stop'. Many native tools here (alembic/mysqld/celery) log
# normal INFO to stderr; under 'Stop' PowerShell would treat that as a terminating error.
# Scripts check $LASTEXITCODE explicitly instead.
$ErrorActionPreference = 'Continue'

function Get-InfraRoot {
    if ($env:CB_INFRA_ROOT) { return $env:CB_INFRA_ROOT }
    return (Join-Path $env:USERPROFILE '.cb-infra-verify')
}

function Get-RepoRoot {
    # scripts/infra/lib_infra.ps1 -> repo root is two levels up
    return (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
}

function Ensure-Dir([string]$Path) {
    if (-not (Test-Path $Path)) { New-Item -ItemType Directory -Force -Path $Path | Out-Null }
    return $Path
}

function Get-LogDir {
    $d = Join-Path (Get-InfraRoot) 'logs'
    return (Ensure-Dir $d)
}

function Get-DlDir {
    $d = Join-Path (Get-InfraRoot) 'dl'
    return (Ensure-Dir $d)
}

function Test-TcpPort([string]$TargetHost, [int]$Port) {
    try {
        $c = New-Object System.Net.Sockets.TcpClient
        $iar = $c.BeginConnect($TargetHost, $Port, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne(1000)
        if (-not $ok) { $c.Close(); return $false }
        $c.EndConnect($iar); $c.Close(); return $true
    } catch { return $false }
}

function Wait-TcpPort([string]$TargetHost, [int]$Port, [int]$TimeoutSec = 120) {
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        if (Test-TcpPort $TargetHost $Port) { return $true }
        Start-Sleep -Seconds 2
    }
    return $false
}

function Wait-TcpPortClosed([string]$TargetHost, [int]$Port, [int]$TimeoutSec = 60) {
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        if (-not (Test-TcpPort $TargetHost $Port)) { return $true }
        Start-Sleep -Seconds 1
    }
    return $false
}

# Download a URL with curl.exe (Invoke-WebRequest is unreliable/very slow for large files on
# some hosts). Supports resume (-C -). Returns $true on success.
function Invoke-Download([string]$Url, [string]$Dest, [int]$Retries = 5, [switch]$Resume) {
    $dir = Split-Path -Parent $Dest
    Ensure-Dir $dir | Out-Null
    # -s quiet (no progress meter on stderr), -S show real errors. Redirect stderr so the
    # caller's $ErrorActionPreference='Stop' does not treat progress output as a failure.
    $args = @('-sS', '-L', '--retry', "$Retries", '--retry-delay', '3')
    if ($Resume) { $args += @('-C', '-') }
    $args += @('-o', $Dest, $Url)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    & curl.exe @args 2>$null
    $code = $LASTEXITCODE
    $ErrorActionPreference = $prev
    if ($code -ne 0) { Write-Warning "curl exit=$code for $Url" }
    return (Test-Path $Dest)
}

# Download a large URL via the Windows BITS transfer service (reliable & often faster than
# curl for CDN/GitHub on this host). Synchronous: blocks until the file is transferred.
function Invoke-BitsDownload([string]$Url, [string]$Dest) {
    $dir = Split-Path -Parent $Dest
    Ensure-Dir $dir | Out-Null
    $name = 'bits-' + ([guid]::NewGuid().ToString('N').Substring(0, 10))
    $job = Start-BitsTransfer -Source $Url -Destination $Dest -DisplayName $name -Asynchronous
    while ($true) {
        Start-Sleep -Seconds 3
        $j = Get-BitsTransfer -ErrorAction SilentlyContinue | Where-Object { $_.JobId -eq $job.JobId }
        if (-not $j) { break }
        if ($j.JobState -eq 'Transferred') { Complete-BitsTransfer -BitsJob $j; return $true }
        if ($j.JobState -in @('Error', 'TransientError')) { Write-Warning "BITS $($j.JobState): $($j.ErrorDescription)"; Remove-BitsTransfer -BitsJob $j -ErrorAction SilentlyContinue; return $false }
        Write-Host ("  [bits] {0}: {1:N1}/{2:N1} MB" -f $j.JobState, ($j.BytesTransferred/1MB), ($j.BytesTotal/1MB))
    }
    return (Test-Path $Dest)
}

# Resolve a real Python 3.12 interpreter. Order:
#  1) -PythonExe param  2) $env:CB_PYTHON312  3) DSH bundled runtime  4) py -3.12
function Resolve-Python312([string]$PythonExe) {
    $candidates = @()
    if ($PythonExe) { $candidates += $PythonExe }
    if ($env:CB_PYTHON312) { $candidates += $env:CB_PYTHON312 }
    # DSH bundled runtimes: path differs across harness versions. Probe the known layouts.
    $bundledCandidates = @(
        (Join-Path $env:USERPROFILE '.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\DeepSeek Harness\resources\runtime\primary-runtime\dependencies\python\python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\DeepSeek Harness\resources\app.asar\dsh\runtime\primary-runtime\dependencies\python\python.exe')
    )
    foreach ($b in $bundledCandidates) { if ($b) { $candidates += $b } }
    foreach ($c in $candidates) {
        if ($c -and (Test-Path $c)) {
            $v = (& $c --version 2>&1) -join ' '
            if ($v -match '3\.12\.') { return $c }
        }
    }
    # try the py launcher
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) {
        $out = (& py -3.12 --version 2>&1) -join ' '
        if ($out -match '3\.12\.') { return 'py -3.12' }
    }
    throw "No real Python 3.12 interpreter found. Pass -PythonExe or set CB_PYTHON312."
}

# Invoke a Python interpreter path/expression with args, streaming output to a log + console.
function Invoke-Python([string]$Python, [string[]]$PyArgs, [string]$LogFile) {
    if ($Python -eq 'py -3.12') {
        & py -3.12 @PyArgs 2>&1 | Tee-Object -FilePath $LogFile
    } else {
        & $Python @PyArgs 2>&1 | Tee-Object -FilePath $LogFile
    }
    return $LASTEXITCODE
}

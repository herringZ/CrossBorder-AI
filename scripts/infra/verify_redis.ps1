<#
.SYNOPSIS
  Real Redis verification: stand up a real redis-server (Windows build) and prove
  connection, cache read/write, distributed lock, multi-instance dedup, and
  disconnect/recovery. Emits PASS/FAIL.

.DESCRIPTION
  Implements CTO TASK-04 item "Redis (real connection / cache / distributed lock /
  multi-instance / disconnect recovery)". If no real redis-server can be obtained the
  script exits 2 and reports NOT VERIFIED (never fakes success).

.PARAMETER Port
  Redis port. Default $env:CB_REDIS_PORT or 6380.

.PARAMETER PythonExe
  Python with redis-py installed. Default: py312 venv, else backend .venv, else 'python'.
#>
[CmdletBinding()]
param(
    [int]$Port = 0,
    [string]$PythonExe = ''
)
$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot 'lib_infra.ps1')

$root = Get-InfraRoot
$logDir = Get-LogDir
$dl = Get-DlDir
$repo = Get-RepoRoot
if ($Port -le 0) { $Port = if ($env:CB_REDIS_PORT) { [int]$env:CB_REDIS_PORT } else { 6380 } }
$redisUrl = "redis://127.0.0.1:$Port/0"
$env:REDIS_URL = $redisUrl

# Resolve python with redis-py
if (-not $PythonExe) {
    $py312 = Join-Path $root 'py312\Scripts\python.exe'
    $bkvenv = Join-Path $repo 'backend\.venv\Scripts\python.exe'
    if (Test-Path $py312) { $PythonExe = $py312 }
    elseif (Test-Path $bkvenv) { $PythonExe = $bkvenv }
    else { $PythonExe = 'python' }
}
Write-Host "[redis] python: $PythonExe"

# Locate / obtain redis-server
$redisDir = Join-Path $root 'redis'
$server = Get-ChildItem $redisDir -Recurse -Filter redis-server.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
if (-not $server) {
    Write-Host "[redis] redis-server.exe not found; downloading Windows build"
    $zip = Join-Path $dl 'redis.zip'
    $url = 'https://github.com/redis-windows/redis-windows/releases/download/8.12.1/Redis-8.12.1-Windows-x64-msys2.zip'
    if (-not (Invoke-Download -Url $url -Dest $zip)) { Write-Host "[redis] NOT VERIFIED: download failed"; exit 2 }
    if (Test-Path $redisDir) { Remove-Item -Recurse -Force $redisDir }
    Ensure-Dir $redisDir | Out-Null
    Expand-Archive $zip -DestinationPath $redisDir -Force
    $server = Get-ChildItem $redisDir -Recurse -Filter redis-server.exe | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $server) { Write-Host "[redis] NOT VERIFIED: no redis-server.exe"; exit 2 }
Write-Host "[redis] server: $server"

$dataDir = Ensure-Dir (Join-Path $root 'redis-data')
$redisFwdDir = $dataDir -replace '\\', '/'
$logFile = Join-Path $logDir 'redis-server.log'
# msys2 redis-server mis-parses a Windows-style conf path; start via explicit CLI args
# with forward-slash dir (verified working). Console output redirected to the log file.
function Start-RedisServer {
    param([string]$Exe, [int]$P)
    return Start-Process -FilePath $Exe -ArgumentList @('--port', "$P", '--bind', '127.0.0.1', '--dir', $redisFwdDir, '--appendonly', 'no', '--protected-mode', 'no') -RedirectStandardOutput $logFile -RedirectStandardError "$logFile.err" -PassThru -WindowStyle Hidden
}

function Stop-Redis {
    param($Proc)
    if ($Proc -and -not $Proc.HasExited) { Stop-Process -Id $Proc.Id -Force -ErrorAction SilentlyContinue }
    # also kill any redis-server bound to our port
    Get-Process -Name 'redis-server' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Wait-TcpPortClosed '127.0.0.1' $Port 30 | Out-Null
}

$fail = 0
$proc = $null
try {
    if (Test-TcpPort '127.0.0.1' $Port) { Write-Host "[redis] port $Port busy; aborting" ; exit 1 }
    Write-Host "[redis] starting server on port $Port"
    $proc = Start-RedisServer -Exe $server -P $Port
    if (-not (Wait-TcpPort '127.0.0.1' $Port 30)) {
        Write-Host "[redis] server did not open port $Port"
        Get-Content $logFile -Tail 40 -ErrorAction SilentlyContinue
        exit 1
    }

    $probe = Join-Path $PSScriptRoot 'probes\redis_probe.py'
    Write-Host "[redis] (1/4) PING"
    & $PythonExe $probe ping; if ($LASTEXITCODE -ne 0) { $fail = 1 }
    Write-Host "[redis] (2/4) cache / lock / multi-instance"
    & $PythonExe $probe basic; if ($LASTEXITCODE -ne 0) { $fail = 1 }

    # P2.8-05: Redis 限流（app 真实 RedisRateLimitStore） + 故障暴露 + 策略实测
    Write-Host "[redis] (2b/4) rate-limit store (app RedisRateLimitStore INCR+EXPIRE, real)"
    $env:PYTHONPATH = (Join-Path $repo 'backend')
    $rlProbe = Join-Path $PSScriptRoot 'probes\redis_ratelimit_probe.py'
    & $PythonExe $rlProbe store; if ($LASTEXITCODE -ne 0) { $fail = 1 }
    Write-Host "[redis] (2c/4) rate-limit outage (store must raise when Redis unreachable -> enables fail-closed)"
    & $PythonExe $rlProbe outage; if ($LASTEXITCODE -ne 0) { $fail = 1 }
    Write-Host "[redis] (2d/4) rate-limit policy (measure app fail-open vs fail-closed; informational)"
    & $PythonExe $rlProbe policy

    Write-Host "[redis] (3/4) disconnect: stop server, expect unreachable"
    Stop-Redis $proc; $proc = $null
    & $PythonExe $probe expect-down; if ($LASTEXITCODE -ne 0) { $fail = 1 }
    Write-Host "[redis] (4/4) recovery: restart server, expect reachable again"
    $proc = Start-RedisServer -Exe $server -P $Port
    if (-not (Wait-TcpPort '127.0.0.1' $Port 30)) { Write-Host "[redis] restart failed"; $fail = 1 }
    else { & $PythonExe $probe ping; if ($LASTEXITCODE -ne 0) { $fail = 1 } }
} finally {
    Stop-Redis $proc
}

if ($fail -eq 0) { Write-Host "[redis] RESULT: PASS - real Redis connection/cache/lock/multi-instance/disconnect + rate-limit store verified"; exit 0 }
else { Write-Host "[redis] RESULT: FAIL"; exit 1 }

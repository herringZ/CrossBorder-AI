<#
.SYNOPSIS
  Real Celery resilience verification (P2.8-05) against a REAL Redis broker:
    (1) CONCURRENCY : 2 real workers on the same queue; 8 echo tasks must be served by >=2 distinct worker pids.
    (2) RESTART     : stop both workers, start one fresh worker -> tasks still succeed (worker restart resilience).
    (3) DISCONNECT  : stop Redis -> publishing must fail fast (no silent task loss); restart Redis ->
                      worker reconnects and tasks succeed again.

.DESCRIPTION
  Uses probe app probes/celery_resilience_app.py (echo sleeps 0.4s to force multi-worker distribution).
  If redis-server cannot be located, exits 2 (NOT VERIFIED). exit 0 = PASS, 1 = FAIL.

.PARAMETER RedisPort default $env:CB_REDIS_PORT or 6380
#>
[CmdletBinding()]
param([int]$RedisPort = 0, [string]$PythonExe = '')
$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot 'lib_infra.ps1')

$root = Get-InfraRoot
$logDir = Get-LogDir
$repo = Get-RepoRoot
$backend = Join-Path $repo 'backend'
$probes = Join-Path $PSScriptRoot 'probes'
if ($RedisPort -le 0) { $RedisPort = if ($env:CB_REDIS_PORT) { [int]$env:CB_REDIS_PORT } else { 6380 } }
if (-not $PythonExe) {
    $py312 = Join-Path $root 'py312\Scripts\python.exe'
    $bkvenv = Join-Path $backend '.venv\Scripts\python.exe'
    if (Test-Path $py312) { $PythonExe = $py312 } elseif (Test-Path $bkvenv) { $PythonExe = $bkvenv } else { $PythonExe = 'python' }
}
Write-Host "[resilience] python: $PythonExe"

$redisServer = Get-ChildItem (Join-Path $root 'redis') -Recurse -Filter redis-server.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
if (-not $redisServer) { Write-Host "[resilience] NOT VERIFIED: redis-server.exe not found (run verify_redis.ps1 first)"; exit 2 }

$procs = @{}
function Start-Redis {
    $d = Ensure-Dir (Join-Path $root 'redis-data'); $fwd = $d -replace '\\', '/'; $lf = Join-Path $logDir 'resilience-redis.log'
    return Start-Process -FilePath $redisServer -ArgumentList @('--port', "$RedisPort", '--bind', '127.0.0.1', '--dir', $fwd, '--appendonly', 'no', '--protected-mode', 'no') -RedirectStandardOutput $lf -RedirectStandardError "$lf.err" -PassThru -WindowStyle Hidden
}
function Stop-RedisAll {
    Get-Process -Name 'redis-server' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Wait-TcpPortClosed '127.0.0.1' $RedisPort 20 | Out-Null
}
function Start-Worker([string]$name) {
    $log = Join-Path $logDir "resilience-worker-$name.log"
    return Start-Process -FilePath $PythonExe -ArgumentList @('-m', 'celery', '-A', 'celery_resilience_app', 'worker', '--pool=solo', '--loglevel=info', '-Q', 'resilience', '-n', "$name@%h") -WorkingDirectory $probes -RedirectStandardOutput $log -RedirectStandardError "$log.err" -PassThru -WindowStyle Hidden
}
function Stop-Workers {
    foreach ($k in @($procs.Keys)) { if ($k -like 'w*') { $p = $procs[$k]; if ($p -and -not $p.HasExited) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } } }
}

$env:CELERY_BROKER_URL = "redis://127.0.0.1:$RedisPort/0"
$env:CELERY_RESULT_BACKEND = "redis://127.0.0.1:$RedisPort/0"
$env:PYTHONPATH = $probes

$fail = 0
try {
    if (Test-TcpPort '127.0.0.1' $RedisPort) { Write-Host "[resilience] port $RedisPort busy; aborting"; exit 1 }
    $procs['redis'] = Start-Redis
    if (-not (Wait-TcpPort '127.0.0.1' $RedisPort 30)) { Write-Host "[resilience] redis failed to start"; exit 1 }
    Write-Host "[resilience] redis up on $RedisPort"

    Push-Location $probes
    try {
        # (1) CONCURRENCY
        Write-Host "[resilience] (1/3) concurrency: start 2 workers + 8 echo tasks"
        $procs['w1'] = Start-Worker 'w1'
        $procs['w2'] = Start-Worker 'w2'
        & $PythonExe 'celery_resilience_client.py' wait-workers 2 120; if ($LASTEXITCODE -ne 0) { $fail = 1 }
        & $PythonExe 'celery_resilience_client.py' concurrency; if ($LASTEXITCODE -ne 0) { $fail = 1 }

        # (2) RESTART
        Write-Host "[resilience] (2/3) restart: stop workers, start one fresh worker, ping"
        Stop-Workers
        Start-Sleep -Seconds 2
        $procs['w3'] = Start-Worker 'w3'
        & $PythonExe 'celery_resilience_client.py' wait-workers 1 120; if ($LASTEXITCODE -ne 0) { $fail = 1 }
        & $PythonExe 'celery_resilience_client.py' ping; if ($LASTEXITCODE -ne 0) { $fail = 1 }

        # (3) DISCONNECT + RECOVER
        Write-Host "[resilience] (3/3) disconnect: stop redis (publish must fail) -> restart -> recover"
        Stop-RedisAll
        & $PythonExe 'celery_resilience_client.py' expect-broker-down; if ($LASTEXITCODE -ne 0) { $fail = 1 }
        $procs['redis'] = Start-Redis
        if (-not (Wait-TcpPort '127.0.0.1' $RedisPort 30)) { Write-Host "[resilience] redis restart failed"; $fail = 1 }
        else {
            & $PythonExe 'celery_resilience_client.py' wait-workers 1 120; if ($LASTEXITCODE -ne 0) { $fail = 1 }
            & $PythonExe 'celery_resilience_client.py' ping; if ($LASTEXITCODE -ne 0) { $fail = 1 }
        }
    } finally { Pop-Location }
} finally {
    Write-Host "[resilience] cleanup"
    Stop-Workers
    Get-Process -Name 'celery' -ErrorAction SilentlyContinue | Where-Object { $_.Path -like '*python*' } | Stop-Process -Force -ErrorAction SilentlyContinue
    Stop-RedisAll
}

if ($fail -eq 0) { Write-Host "[resilience] RESULT: PASS - Celery concurrency(2 workers)/restart/broker-disconnect+recover verified"; exit 0 }
else { Write-Host "[resilience] RESULT: FAIL"; exit 1 }

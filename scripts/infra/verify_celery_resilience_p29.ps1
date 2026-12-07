<#
.SYNOPSIS
  P2.9 isolated Celery resilience verification (private queue, collision-proof).

  Real Redis broker + real Celery workers on a PRIVATE queue ``p29infra`` so an unrelated
  concurrent run cannot steal tasks:
    (1) CONCURRENCY: 2 workers on p29infra; 6 echo tasks served by >=2 distinct pids.
    (2) RESTART    : stop workers, start one fresh worker -> ping succeeds (worker restart resilience).
    (3) DISCONNECT : stop Redis -> publish must raise (no silent loss); restart Redis -> ping succeeds again.

  exit 0 = PASS, 1 = FAIL, 2 = NOT VERIFIED (no redis binary).
#>
[CmdletBinding()]
param([int]$RedisPort = 0)
$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot 'lib_infra.ps1')

$root = Get-InfraRoot
$logDir = Get-LogDir
$repo = Get-RepoRoot
$probes = Join-Path $PSScriptRoot 'probes'
if ($RedisPort -le 0) { $RedisPort = if ($env:CB_REDIS_PORT) { [int]$env:CB_REDIS_PORT } else { 6380 } }
$py = Join-Path $root 'py312\Scripts\python.exe'
if (-not (Test-Path $py)) { $py = Join-Path $repo 'backend\.venv\Scripts\python.exe' }

$redisServer = Get-ChildItem (Join-Path $root 'redis') -Recurse -Filter redis-server.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
if (-not $redisServer) { Write-Host "[p29-resil] NOT VERIFIED: redis-server.exe not found"; exit 2 }

$env:CELERY_BROKER_URL = "redis://127.0.0.1:$RedisPort/0"
$env:CELERY_RESULT_BACKEND = "redis://127.0.0.1:$RedisPort/0"
$env:P29_CELERY_QUEUE = 'p29infra'
$env:PYTHONPATH = $probes

$procs = @{}
function Start-Redis {
    $d = Ensure-Dir (Join-Path $root 'redis-data'); $fwd = $d -replace '\\', '/'
    $lf = Join-Path $logDir 'p29resil-redis.log'
    return Start-Process -FilePath $redisServer -ArgumentList @('--port', "$RedisPort", '--bind', '127.0.0.1', '--dir', $fwd, '--appendonly', 'no', '--protected-mode', 'no') -RedirectStandardOutput $lf -RedirectStandardError "$lf.err" -PassThru -WindowStyle Hidden
}
function Stop-RedisAll { Get-Process -Name redis-server -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue; Wait-TcpPortClosed '127.0.0.1' $RedisPort 20 | Out-Null }
function Start-Worker([string]$name) {
    $log = Join-Path $logDir "p29resil-worker-$name.log"
    return Start-Process -FilePath $py -ArgumentList @('-m','celery','-A','celery_resilience_app','worker','--pool=solo','--loglevel=info','-Q','p29infra','-n',"$name@%h") -WorkingDirectory $probes -RedirectStandardOutput $log -RedirectStandardError "$log.err" -PassThru -WindowStyle Hidden
}
function Stop-Workers { foreach ($k in @($procs.Keys)) { if ($k -like 'w*') { $p = $procs[$k]; if ($p -and -not $p.HasExited) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } } } }
function Client([string[]]$a) { Push-Location $probes; try { & $py 'celery_p29_client.py' @a; return $LASTEXITCODE } finally { Pop-Location } }

$fail = 0
try {
    if (Test-TcpPort '127.0.0.1' $RedisPort) { Write-Host "[p29-resil] port $RedisPort busy; aborting"; exit 1 }
    $procs['redis'] = Start-Redis
    if (-not (Wait-TcpPort '127.0.0.1' $RedisPort 30)) { Write-Host "[p29-resil] redis failed"; exit 1 }
    Write-Host "[p29-resil] redis up on $RedisPort"

    # (1) CONCURRENCY
    Write-Host "[p29-resil] (1/3) concurrency: 2 workers on p29infra + 6 echo tasks"
    $procs['w1'] = Start-Worker 'iw1'
    $procs['w2'] = Start-Worker 'iw2'
    if ((Client @('wait','2','90')) -ne 0) { $fail = 1 }
    if ((Client @('concurrency','6')) -ne 0) { $fail = 1 }

    # (2) RESTART
    Write-Host "[p29-resil] (2/3) restart: stop workers, start one fresh worker, ping"
    Stop-Workers; Start-Sleep -Seconds 2
    $procs['w3'] = Start-Worker 'iw3'
    if ((Client @('wait','1','90')) -ne 0) { $fail = 1 }
    if ((Client @('ping')) -ne 0) { $fail = 1 }

    # (3) DISCONNECT + RECOVER
    Write-Host "[p29-resil] (3/3) disconnect: stop redis -> publish must raise -> restart -> ping"
    Stop-RedisAll
    if ((Client @('expect-down')) -ne 0) { $fail = 1 }
    $procs['redis'] = Start-Redis
    if (-not (Wait-TcpPort '127.0.0.1' $RedisPort 30)) { Write-Host "[p29-resil] redis restart failed"; $fail = 1 }
    else {
        Start-Sleep -Seconds 3
        if ((Client @('wait','1','90')) -ne 0) { $fail = 1 }
        if ((Client @('ping')) -ne 0) { $fail = 1 }
    }
} finally {
    Write-Host "[p29-resil] cleanup"
    Stop-Workers
    Get-Process -Name redis-server -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Wait-TcpPortClosed '127.0.0.1' $RedisPort 20 | Out-Null
}

if ($fail -eq 0) { Write-Host "[p29-resil] RESULT: PASS - Celery concurrency(2 workers on private queue)/restart/broker-disconnect+recover verified"; exit 0 }
else { Write-Host "[p29-resil] RESULT: FAIL"; exit 1 }

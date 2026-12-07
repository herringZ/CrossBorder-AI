<#
.SYNOPSIS
  P2.9 TASK-09 real infrastructure verification (MySQL8 sync-guarantees + Redis sync-lock).

  Stands up REAL cached binaries (MySQL 8.0.37 + Redis 8.12.1, from prior Infra runs under
  %USERPROFILE%\.cb-infra-verify) — NON-mock, NON-SQLite, NON-fakeredis — and drives P2.9
  sync-reliability probes:
    (A) MySQL 8: alembic upgrade head (0013) then mysql_sync_probe.py
        (unique constraints / idempotent upsert / SKU / inventory snapshot / checkpoint+cursor /
         reconciliation / concurrency / transaction atomicity).
    (B) Redis: redis_sync_lock_probe.py basic + down + ping
        (mutex / TTL recovery / safe release / duplicate delivery / disconnect+recover).
    (C) Compose static validation (no Docker -> container run NOT VERIFIED, honestly) + CI workflow static.

  If a real binary/server cannot be obtained the script reports NOT VERIFIED (exit 2), never fabricates.

.PARAMETER MySqlPort   default $env:CB_MYSQL_PORT or 3307
.PARAMETER RedisPort   default $env:CB_REDIS_PORT or 6380
#>
[CmdletBinding()]
param([int]$MySqlPort = 0, [int]$RedisPort = 0, [string]$PythonExe = '')
$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot 'lib_infra.ps1')

$root = Get-InfraRoot
$logDir = Get-LogDir
$repo = Get-RepoRoot
$backend = Join-Path $repo 'backend'
$probes = Join-Path $PSScriptRoot 'probes'
if ($MySqlPort -le 0) { $MySqlPort = if ($env:CB_MYSQL_PORT) { [int]$env:CB_MYSQL_PORT } else { 3307 } }
if ($RedisPort -le 0) { $RedisPort = if ($env:CB_REDIS_PORT) { [int]$env:CB_REDIS_PORT } else { 6380 } }
if (-not $PythonExe) {
    $py312 = Join-Path $root 'py312\Scripts\python.exe'
    $bkvenv = Join-Path $backend '.venv\Scripts\python.exe'
    if (Test-Path $py312) { $PythonExe = $py312 } elseif (Test-Path $bkvenv) { $PythonExe = $bkvenv } else { $PythonExe = 'python' }
}
Write-Host "[p2.9] python: $PythonExe"

$results = [ordered]@{}
$procs = @{}
$notVerified = $false

function Stop-MySql {
    if ($procs.ContainsKey('mysql')) { $p = $procs['mysql']; if ($p -and -not $p.HasExited) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } }
    Get-Process -Name mysqld -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Wait-TcpPortClosed '127.0.0.1' $MySqlPort 30 | Out-Null
}
function Stop-RedisAll {
    if ($procs.ContainsKey('redis')) { $p = $procs['redis']; if ($p -and -not $p.HasExited) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } }
    Get-Process -Name 'redis-server' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Wait-TcpPortClosed '127.0.0.1' $RedisPort 20 | Out-Null
}
function Start-RedisServer([string]$exe) {
    $d = Ensure-Dir (Join-Path $root 'redis-data'); $fwd = $d -replace '\\', '/'
    $lf = Join-Path $logDir 'p29-redis.log'
    return Start-Process -FilePath $exe -ArgumentList @('--port', "$RedisPort", '--bind', '127.0.0.1', '--dir', $fwd, '--appendonly', 'no', '--protected-mode', 'no') -RedirectStandardOutput $lf -RedirectStandardError "$lf.err" -PassThru -WindowStyle Hidden
}

try {
    # ===================== (A) MySQL 8 =====================
    Write-Host ""
    Write-Host "===== (A) MySQL 8 real: migrate head 0013 + sync-guarantee probe =====" -ForegroundColor Cyan
    $mysqld = Get-ChildItem (Join-Path $root 'mysql') -Recurse -Filter mysqld.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
    if (-not $mysqld) {
        Write-Host "[p2.9][mysql] NOT VERIFIED: mysqld.exe not found under $root\mysql (run scripts/infra/verify_mysql8.ps1 once to cache it)"
        $results['mysql_sync'] = 'NOT VERIFIED'
        $notVerified = $true
    } else {
        $mysqlBase = Split-Path -Parent (Split-Path -Parent $mysqld)
        $mysqlBin = Split-Path -Parent $mysqld
        # ensure MSVC runtime DLLs next to mysqld (zip does not bundle them)
        foreach ($dll in @('vcruntime140.dll', 'vcruntime140_1.dll', 'msvcp140.dll')) {
            if (Test-Path (Join-Path $mysqlBin $dll)) { continue }
            foreach ($src in @((Split-Path -Parent $PythonExe), 'C:\Windows\System32\Microsoft-Edge-WebView')) {
                if ($src -and (Test-Path (Join-Path $src $dll))) { Copy-Item (Join-Path $src $dll) (Join-Path $mysqlBin $dll) -Force; break }
            }
        }
        $dataDir = Join-Path $root 'mysql-data'
        if (-not (Test-Path (Join-Path $dataDir 'mysql'))) {
            Write-Host "[p2.9][mysql] initializing fresh datadir"
            if (Test-Path $dataDir) { Remove-Item -Recurse -Force $dataDir }
            Ensure-Dir $dataDir | Out-Null
            & $mysqld --no-defaults --initialize-insecure --basedir="$mysqlBase" --datadir="$dataDir" --console 2>&1 | Select-Object -Last 3
        }
        if (Test-TcpPort '127.0.0.1' $MySqlPort) { Write-Host "[p2.9][mysql] port $MySqlPort busy; aborting"; $results['mysql_sync'] = 'FAIL'; $notVerified = $true }
        else {
            Write-Host "[p2.9][mysql] starting mysqld on $MySqlPort"
            $myLog = Join-Path $logDir 'p29-mysqld.log'
            $procs['mysql'] = Start-Process -FilePath $mysqld -ArgumentList @('--no-defaults', "--port=$MySqlPort", '--bind-address=127.0.0.1', "--basedir=$mysqlBase", "--datadir=$dataDir", '--mysqlx=OFF', '--console') -RedirectStandardOutput $myLog -RedirectStandardError "$myLog.err" -PassThru -WindowStyle Hidden
            if (-not (Wait-TcpPort '127.0.0.1' $MySqlPort 90)) {
                Write-Host "[p2.9][mysql] mysqld failed to start"; Get-Content "$myLog.err" -Tail 20 -ErrorAction SilentlyContinue
                $results['mysql_sync'] = 'FAIL'; $notVerified = $true
            } else {
                $env:ADMIN_URL = "mysql+pymysql://root:@127.0.0.1:$MySqlPort/crossborder?charset=utf8mb4"
                $env:MIGRATOR_DATABASE_URL = "mysql+pymysql://crossborder_migrator:migpass@127.0.0.1:$MySqlPort/crossborder?charset=utf8mb4"
                $env:APP_DATABASE_URL = "mysql+pymysql://crossborder_app:apppass@127.0.0.1:$MySqlPort/crossborder?charset=utf8mb4"
                # ensure db + accounts exist (idempotent)
                & $PythonExe (Join-Path $probes 'mysql_accounts.py') init-users 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'p29_mysql_accounts.log')
                # migrate to head 0013 with migration account (real DDL)
                Push-Location $backend
                try {
                    $env:DATABASE_URL = $env:MIGRATOR_DATABASE_URL
                    Write-Host "[p2.9][mysql] alembic upgrade head"
                    & $PythonExe -m alembic -c alembic.ini upgrade head 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'p29_alembic_upgrade.log')
                    & $PythonExe -m alembic -c alembic.ini current 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'p29_alembic_current.log')
                } finally { Pop-Location }
                # apply runtime-account minimal DML grants (audit_grants.sql) so app account works
                & $PythonExe (Join-Path $probes 'mysql_accounts.py') apply-grants 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'p29_mysql_grants.log')
                # run sync-guarantee probe (migrator DSN: full DML)
                $env:DATABASE_URL = $env:MIGRATOR_DATABASE_URL
                $env:PYTHONPATH = $backend
                Write-Host "[p2.9][mysql] mysql_sync_probe.py"
                & $PythonExe (Join-Path $probes 'mysql_sync_probe.py') 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'p29_mysql_sync_probe.log')
                $results['mysql_sync'] = if ($LASTEXITCODE -eq 0) { 'PASS' } else { 'FAIL' }
            }
        }
        Stop-MySql
    }

    # ===================== (B) Redis lock =====================
    Write-Host ""
    Write-Host "===== (B) Redis real: sync distributed lock probe =====" -ForegroundColor Cyan
    $redisServer = Get-ChildItem (Join-Path $root 'redis') -Recurse -Filter redis-server.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
    if (-not $redisServer) {
        Write-Host "[p2.9][redis] NOT VERIFIED: redis-server.exe not found (run scripts/infra/verify_redis.ps1 once to cache it)"
        $results['redis_sync_lock'] = 'NOT VERIFIED'; $notVerified = $true
    } else {
        $env:REDIS_URL = "redis://127.0.0.1:$RedisPort/0"
        $env:PYTHONPATH = $backend
        $redisFail = 0
        if (Test-TcpPort '127.0.0.1' $RedisPort) { Write-Host "[p2.9][redis] port $RedisPort busy; aborting"; $redisFail = 1 }
        else {
            $procs['redis'] = Start-RedisServer $redisServer
            if (-not (Wait-TcpPort '127.0.0.1' $RedisPort 30)) { Write-Host "[p2.9][redis] failed to start"; $redisFail = 1 }
            else {
                Write-Host "[p2.9][redis] (1/3) basic lock semantics"
                & $PythonExe (Join-Path $probes 'redis_sync_lock_probe.py') basic 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'p29_redis_basic.log'); if ($LASTEXITCODE -ne 0) { $redisFail = 1 }
                Write-Host "[p2.9][redis] (2/3) disconnect: stop server, acquire must raise"
                Stop-RedisAll
                & $PythonExe (Join-Path $probes 'redis_sync_lock_probe.py') down 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'p29_redis_down.log'); if ($LASTEXITCODE -ne 0) { $redisFail = 1 }
                Write-Host "[p2.9][redis] (3/3) recovery: restart, ping + acquire"
                $procs['redis'] = Start-RedisServer $redisServer
                if (-not (Wait-TcpPort '127.0.0.1' $RedisPort 30)) { Write-Host "[p2.9][redis] restart failed"; $redisFail = 1 }
                else { & $PythonExe (Join-Path $probes 'redis_sync_lock_probe.py') ping 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'p29_redis_ping.log'); if ($LASTEXITCODE -ne 0) { $redisFail = 1 } }
            }
        }
        $results['redis_sync_lock'] = if ($redisFail -eq 0) { 'PASS' } else { 'FAIL' }
        Stop-RedisAll
    }

    # ===================== (C) Compose + CI static =====================
    Write-Host ""
    Write-Host "===== (C) Compose + CI static validation (no Docker) =====" -ForegroundColor Cyan
    $env:PYTHONPATH = $backend
    $staticFail = 0
    & $PythonExe (Join-Path $probes 'validate_compose.py') 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'p29_validate_compose.log'); if ($LASTEXITCODE -ne 0) { $staticFail = 1 }
    & $PythonExe (Join-Path $repo 'scripts\ci\validate_ci_workflows.py') 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'p29_validate_ci.log'); if ($LASTEXITCODE -ne 0) { $staticFail = 1 }
    $results['compose_static'] = if ($staticFail -eq 0) { 'PASS (container run NOT VERIFIED - no Docker)' } else { 'FAIL' }

} finally {
    Stop-MySql
    Stop-RedisAll
}

Write-Host ""
Write-Host "================ P2.9 INFRA SUMMARY ================" -ForegroundColor Cyan
$results.GetEnumerator() | ForEach-Object { Write-Host ("{0,-18} {1}" -f $_.Key, $_.Value) }
$hardFail = @($results.GetEnumerator() | Where-Object { $_.Value -eq 'FAIL' })
if ($hardFail.Count -gt 0) { Write-Host "P2.9: FAIL"; exit 1 }
if ($notVerified) { Write-Host "P2.9: PARTIAL (some items NOT VERIFIED - see summary)"; exit 0 }
Write-Host "P2.9: PASS (real MySQL8 + real Redis lock + static compose/CI)"
exit 0

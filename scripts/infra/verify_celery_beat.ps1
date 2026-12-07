<#
.SYNOPSIS
  Real Celery + Beat verification against a REAL Redis broker and REAL MySQL 8:
    - start app worker, trigger a real async task through the broker (run_celery_task -> ping)
    - start beat, assert schedule (pii-cleanup-daily @03:00) and "beat: Starting" in log
    - retry + idempotency via a standalone probe app on the same real Redis broker
    - PII cleanup DEFAULT-OFF (skipped) and ENABLED (deidentifies expired row) against real MySQL
    - TENANT ISOLATION (P2.7-001): two seeded tenants driven through a REAL worker that uses the
      app's real TenantScopedRepository; asserts no cross-tenant store read leaks

.DESCRIPTION
  Self-contained: starts the local redis-server (Windows build) and mysqld (from the verified
  datadir produced by verify_mysql8.ps1) if they are not already up. If the real services cannot
  be started, exits 2 and reports NOT VERIFIED.

.PARAMETER RedisPort   default $env:CB_REDIS_PORT or 6380
.PARAMETER MySqlPort   default $env:CB_MYSQL_PORT or 3307
#>
[CmdletBinding()]
param([int]$RedisPort = 0, [int]$MySqlPort = 0, [string]$PythonExe = '')
$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot 'lib_infra.ps1')

$root = Get-InfraRoot
$logDir = Get-LogDir
$repo = Get-RepoRoot
$backend = Join-Path $repo 'backend'
$probes = Join-Path $PSScriptRoot 'probes'
if ($RedisPort -le 0) { $RedisPort = if ($env:CB_REDIS_PORT) { [int]$env:CB_REDIS_PORT } else { 6380 } }
if ($MySqlPort -le 0) { $MySqlPort = if ($env:CB_MYSQL_PORT) { [int]$env:CB_MYSQL_PORT } else { 3307 } }
if (-not $PythonExe) {
    $py312 = Join-Path $root 'py312\Scripts\python.exe'
    $bkvenv = Join-Path $backend '.venv\Scripts\python.exe'
    if (Test-Path $py312) { $PythonExe = $py312 } elseif (Test-Path $bkvenv) { $PythonExe = $bkvenv } else { $PythonExe = 'python' }
}
Write-Host "[celery] python: $PythonExe"

$procs = @{}
function Stop-All {
    foreach ($k in @($procs.Keys)) {
        $p = $procs[$k]
        if ($p -and -not $p.HasExited) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue }
    }
    Get-Process -Name 'celery' -ErrorAction SilentlyContinue | Where-Object { $_.Path -like '*python*' } | Stop-Process -Force -ErrorAction SilentlyContinue
}

# ---------- Redis ----------
$redisServer = Get-ChildItem (Join-Path $root 'redis') -Recurse -Filter redis-server.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
if (-not (Test-TcpPort '127.0.0.1' $RedisPort)) {
    if (-not $redisServer) { Write-Host "[celery] NOT VERIFIED: redis-server.exe not found (run verify_redis.ps1 first)"; exit 2 }
    $rd = Ensure-Dir (Join-Path $root 'redis-data')
    $fwd = $rd -replace '\\', '/'
    $lf = Join-Path $logDir 'celery-redis.log'
    $procs['redis'] = Start-Process -FilePath $redisServer -ArgumentList @('--port', "$RedisPort", '--bind', '127.0.0.1', '--dir', $fwd, '--appendonly', 'no', '--protected-mode', 'no') -RedirectStandardOutput $lf -RedirectStandardError "$lf.err" -PassThru -WindowStyle Hidden
    if (-not (Wait-TcpPort '127.0.0.1' $RedisPort 30)) { Write-Host "[celery] redis failed to start"; exit 1 }
}
Write-Host "[celery] redis up on $RedisPort"

# ---------- MySQL ----------
$mysqld = Get-ChildItem (Join-Path $root 'mysql') -Recurse -Filter mysqld.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
$dataDir = Join-Path $root 'mysql-data'
if (-not (Test-TcpPort '127.0.0.1' $MySqlPort)) {
    if (-not $mysqld -or -not (Test-Path (Join-Path $dataDir 'mysql'))) { Write-Host "[celery] NOT VERIFIED: mysqld/datadir not ready (run verify_mysql8.ps1 first)"; exit 2 }
    $mysqlBase = Split-Path -Parent (Split-Path -Parent $mysqld)
    $myLog = Join-Path $logDir 'celery-mysqld.log'
    $procs['mysql'] = Start-Process -FilePath $mysqld -ArgumentList @('--no-defaults', "--port=$MySqlPort", '--bind-address=127.0.0.1', "--basedir=$mysqlBase", "--datadir=$dataDir", '--mysqlx=OFF', '--console') -RedirectStandardOutput $myLog -RedirectStandardError "$myLog.err" -PassThru -WindowStyle Hidden
    if (-not (Wait-TcpPort '127.0.0.1' $MySqlPort 90)) { Write-Host "[celery] mysqld failed to start"; exit 1 }
}
Write-Host "[celery] mysql up on $MySqlPort"

# env for app runtime (runtime account)
$env:DATABASE_URL = "mysql+pymysql://crossborder_app:apppass@127.0.0.1:$MySqlPort/crossborder?charset=utf8mb4"
$env:MIGRATOR_DATABASE_URL = "mysql+pymysql://crossborder_migrator:migpass@127.0.0.1:$MySqlPort/crossborder?charset=utf8mb4"
$env:REDIS_URL = "redis://127.0.0.1:$RedisPort/0"
$env:CELERY_BROKER_URL = "redis://127.0.0.1:$RedisPort/0"
$env:CELERY_RESULT_BACKEND = "redis://127.0.0.1:$RedisPort/1"
$env:CREDENTIAL_ENCRYPTION_KEY = 'infra-verify-key-do-not-use'
$env:LICENSE_CODE_PEPPER = 'infra-verify-pepper'
$env:AUTH_JWT_SECRET = 'infra-verify-jwt'
$env:SECURITY_CONFIG_STRICT = 'true'
$env:APP_ENV = 'development'
$env:PYTHONPATH = $backend

$fail = 0
try {
    # (1) app worker + real async task
    Write-Host "[celery] (1/6) starting app worker and triggering real async ping task"
    $workerLog = Join-Path $logDir 'celery-app-worker.log'
    $procs['worker'] = Start-Process -FilePath $PythonExe -ArgumentList @('-m','celery','-A','app.celery_app.celery_app','worker','--loglevel=info','--pool=solo') -WorkingDirectory $backend -RedirectStandardOutput $workerLog -RedirectStandardError "$workerLog.err" -PassThru -WindowStyle Hidden
    Push-Location $repo
    & $PythonExe (Join-Path $repo 'scripts\ci\wait_worker.py'); if ($LASTEXITCODE -ne 0) { $fail = 1 }
    & $PythonExe (Join-Path $repo 'scripts\ci\run_celery_task.py'); if ($LASTEXITCODE -ne 0) { $fail = 1 }
    Pop-Location

    # (2) beat + schedule
    Write-Host "[celery] (2/6) starting beat and asserting schedule + startup marker"
    $beatLog = Join-Path $logDir 'celery-beat.log'
    $procs['beat'] = Start-Process -FilePath $PythonExe -ArgumentList @('-m','celery','-A','app.celery_app.celery_app','beat','--loglevel=info') -WorkingDirectory $backend -RedirectStandardOutput "$beatLog.out" -RedirectStandardError $beatLog -PassThru -WindowStyle Hidden
    Start-Sleep -Seconds 8
    Push-Location $repo
    & $PythonExe (Join-Path $repo 'scripts\ci\check_celery_beat.py') --log $beatLog; if ($LASTEXITCODE -ne 0) { $fail = 1 }
    Pop-Location

    # (3) retry + idempotency probe
    Write-Host "[celery] (3/6) retry + idempotency (probe app on real redis broker)"
    # Force probe worker+client onto the SAME broker/result db (db0) so result retrieval matches.
    $env:CELERY_BROKER_URL = "redis://127.0.0.1:$RedisPort/0"
    $env:CELERY_RESULT_BACKEND = "redis://127.0.0.1:$RedisPort/0"
    $probeLog = Join-Path $logDir 'celery-probe-worker.log'
    $procs['probeworker'] = Start-Process -FilePath $PythonExe -ArgumentList @('-m','celery','-A','celery_probe_app','worker','--loglevel=info','--pool=solo','-Q','infra_probe','-n','probe@%h') -WorkingDirectory $probes -RedirectStandardOutput $probeLog -RedirectStandardError "$probeLog.err" -PassThru -WindowStyle Hidden
    Push-Location $probes
    & $PythonExe 'celery_probe_client.py'; if ($LASTEXITCODE -ne 0) { $fail = 1 }
    Pop-Location

    # (4) PII cleanup DEFAULT OFF (real MySQL)
    Write-Host "[celery] (4/6) PII cleanup DEFAULT-OFF (seed expired row via migrator, run via app account)"
    $env:DATABASE_URL = $env:MIGRATOR_DATABASE_URL
    Push-Location $backend
    & $PythonExe (Join-Path $probes 'pii_cleanup_probe.py') seed; if ($LASTEXITCODE -ne 0) { $fail = 1 }
    Pop-Location
    $env:DATABASE_URL = "mysql+pymysql://crossborder_app:apppass@127.0.0.1:$MySqlPort/crossborder?charset=utf8mb4"
    $env:PII_CLEANUP_ENABLED = 'false'
    $env:PII_LEGAL_ACK = ''
    Push-Location $backend
    & $PythonExe (Join-Path $probes 'pii_cleanup_probe.py') run; if ($LASTEXITCODE -ne 0) { $fail = 1 }
    Pop-Location

    # (5) PII cleanup ENABLED (real MySQL)
    Write-Host "[celery] (5/6) PII cleanup ENABLED (PII_CLEANUP_ENABLED=true + PII_LEGAL_ACK)"
    $env:PII_CLEANUP_ENABLED = 'true'
    $env:PII_LEGAL_ACK = 'infra-verify-legal-ack'
    Push-Location $backend
    & $PythonExe (Join-Path $probes 'pii_cleanup_probe.py') run; if ($LASTEXITCODE -ne 0) { $fail = 1 }
    Pop-Location

    # (6/6) TENANT ISOLATION under real worker + real MySQL (P2.7-001)
    # Seeds two tenants via MIGRATOR, then runs probe tasks through a REAL worker that uses
    # the app's real TenantScopedRepository, asserting no cross-tenant read leaks.
    Write-Host "[celery] (6/6) tenant isolation under real worker (P2.7-001)"
    $env:TENANT_PROBE_STATE = Join-Path $logDir 'tenant_probe_state.json'
    $env:DATABASE_URL = $env:MIGRATOR_DATABASE_URL
    Push-Location $backend
    & $PythonExe (Join-Path $probes 'celery_tenant_probe_client.py') seed; if ($LASTEXITCODE -ne 0) { $fail = 1 }
    Pop-Location
    $env:DATABASE_URL = "mysql+pymysql://crossborder_app:apppass@127.0.0.1:$MySqlPort/crossborder?charset=utf8mb4"
    $tenantLog = Join-Path $logDir 'celery-tenant-worker.log'
    $procs['tenantworker'] = Start-Process -FilePath $PythonExe -ArgumentList @('-m','celery','-A','celery_tenant_probe_app','worker','--loglevel=info','--pool=solo','-Q','infra_tenant','-n','tenant@%h') -WorkingDirectory $probes -RedirectStandardOutput $tenantLog -RedirectStandardError "$tenantLog.err" -PassThru -WindowStyle Hidden
    Push-Location $probes
    & $PythonExe 'celery_tenant_probe_client.py' run; if ($LASTEXITCODE -ne 0) { $fail = 1 }
    Pop-Location
} finally {
    Write-Host "[celery] stopping workers/beat"
    Stop-All
    if ($procs.ContainsKey('redis')) { Wait-TcpPortClosed '127.0.0.1' $RedisPort 20 | Out-Null }
    if ($procs.ContainsKey('mysql')) { Wait-TcpPortClosed '127.0.0.1' $MySqlPort 20 | Out-Null }
}

if ($fail -eq 0) { Write-Host "[celery] RESULT: PASS - real worker/beat/async-task/retry/idempotency + PII cleanup default-off/enabled + tenant isolation verified"; exit 0 }
else { Write-Host "[celery] RESULT: FAIL"; exit 1 }

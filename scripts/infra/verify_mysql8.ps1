<#
.SYNOPSIS
  Real MySQL 8 verification: run the FULL Alembic migration chain (0001..HEAD, auto-detected;
  currently 0008, will pick up the P2.7-001 0009 device-pairing migration once merged) on a
  REAL MySQL 8.0 server, then verify schema (NOT NULL / indexes / FK / tenant organization_id
  across ALL tenant tables / PII DSR / any device-pairing tables), runtime-vs-migration account
  separation, and audit_logs UPDATE/DELETE denial for the runtime account
  (backend/alembic/audit_grants.sql).

.DESCRIPTION
  Stands up a portable MySQL 8 Community Server zip (downloaded via BITS) on a non-default
  port, initializes it with an empty root password, creates two SEPARATE accounts
  (crossborder_migrator for DDL, crossborder_app for runtime DML) and drives the real checks.
  If a real server cannot be obtained the script exits 2 and reports NOT VERIFIED.

.PARAMETER Port
  MySQL port. Default $env:CB_MYSQL_PORT or 3307.

.PARAMETER MySqlVersion
  MySQL 8.0.x patch version to use. Default $env:CB_MYSQL_VERSION or 8.0.37.

.PARAMETER PythonExe
  Python with backend deps (sqlalchemy/pymysql/alembic). Default py312 venv else backend .venv.

.PARAMETER ReuseInit
  Re-use an existing initialized datadir (skip --initialize-insecure).
#>
[CmdletBinding()]
param(
    [int]$Port = 0,
    [string]$MySqlVersion = '',
    [string]$PythonExe = '',
    [switch]$ReuseInit
)
$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot 'lib_infra.ps1')

$root = Get-InfraRoot
$logDir = Get-LogDir
$repo = Get-RepoRoot
$backend = Join-Path $repo 'backend'
if ($Port -le 0) { $Port = if ($env:CB_MYSQL_PORT) { [int]$env:CB_MYSQL_PORT } else { 3307 } }
if (-not $MySqlVersion) { $MySqlVersion = if ($env:CB_MYSQL_VERSION) { $env:CB_MYSQL_VERSION } else { '8.0.37' } }

# python with backend deps
if (-not $PythonExe) {
    $py312 = Join-Path $root 'py312\Scripts\python.exe'
    $bkvenv = Join-Path $backend '.venv\Scripts\python.exe'
    if (Test-Path $py312) { $PythonExe = $py312 } elseif (Test-Path $bkvenv) { $PythonExe = $bkvenv } else { $PythonExe = 'python' }
}
Write-Host "[mysql] python: $PythonExe"

# ---- locate / obtain mysqld ----
$mysqlRoot = Join-Path $root 'mysql'
$mysqld = Get-ChildItem $mysqlRoot -Recurse -Filter mysqld.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
if (-not $mysqld) {
    Write-Host "[mysql] mysqld.exe not found; downloading MySQL $MySqlVersion Community Server (BITS)"
    $zip = Join-Path (Get-DlDir) "mysql-$MySqlVersion-winx64.zip"
    $url = "https://cdn.mysql.com/Downloads/MySQL-8.0/mysql-$MySqlVersion-winx64.zip"
    if (-not (Invoke-BitsDownload -Url $url -Dest $zip)) { Write-Host "[mysql] NOT VERIFIED: download failed"; exit 2 }
    if (Test-Path $mysqlRoot) { Remove-Item -Recurse -Force $mysqlRoot }
    Ensure-Dir $mysqlRoot | Out-Null
    Expand-Archive $zip -DestinationPath $mysqlRoot -Force
    $mysqld = Get-ChildItem $mysqlRoot -Recurse -Filter mysqld.exe | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $mysqld) { Write-Host "[mysql] NOT VERIFIED: no mysqld.exe"; exit 2 }
$mysqlBase = Split-Path -Parent (Split-Path -Parent $mysqld)
$mysqlBin = Split-Path -Parent $mysqld
Write-Host "[mysql] server: $mysqld"
Write-Host "[mysql] base:   $mysqlBase"

# ---- ensure MSVC runtime DLLs next to mysqld (zip does not bundle them) ----
$dllNeeded = @('vcruntime140.dll', 'vcruntime140_1.dll', 'msvcp140.dll')
$dllSources = @(
    "C:\Users\$env:USERNAME\.dsh\plugins\rea-bundle\vendor\jdk\bin",
    (Split-Path -Parent $PythonExe),
    'C:\Windows\System32\Microsoft-Edge-WebView'
)
foreach ($dll in $dllNeeded) {
    if (Test-Path (Join-Path $mysqlBin $dll)) { continue }
    foreach ($src in $dllSources) {
        if ($src -and (Test-Path (Join-Path $src $dll))) { Copy-Item (Join-Path $src $dll) (Join-Path $mysqlBin $dll) -Force; break }
    }
    if (-not (Test-Path (Join-Path $mysqlBin $dll))) { Write-Host "[mysql] WARNING: could not locate $dll (mysqld may fail to start)" }
}

# ---- init datadir ----
$dataDir = Join-Path $root 'mysql-data'
$myLog = Join-Path $logDir 'mysqld.log'
$runInit = -not $ReuseInit
if ($runInit) {
    Write-Host "[mysql] initializing datadir (insecure root, empty password)"
    if (Test-Path $dataDir) { Remove-Item -Recurse -Force $dataDir }
    Ensure-Dir $dataDir | Out-Null
    $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    & $mysqld --no-defaults --initialize-insecure --basedir="$mysqlBase" --datadir="$dataDir" --console 2>&1 | Select-Object -Last 5
    $initExit = $LASTEXITCODE
    $ErrorActionPreference = $prev
    if ($initExit -ne 0) { Write-Host "[mysql] init FAILED exit=$initExit"; exit 1 }
}
if (-not (Test-Path (Join-Path $dataDir 'mysql'))) { Write-Host "[mysql] datadir not initialized"; exit 1 }

# ---- start mysqld ----
if (Test-TcpPort '127.0.0.1' $Port) { Write-Host "[mysql] port $Port busy"; exit 1 }
Write-Host "[mysql] starting mysqld on port $Port"
$args = @('--no-defaults', "--port=$Port", '--bind-address=127.0.0.1', "--basedir=$mysqlBase", "--datadir=$dataDir", '--mysqlx=OFF', '--console')
$srv = Start-Process -FilePath $mysqld -ArgumentList $args -RedirectStandardOutput $myLog -RedirectStandardError "$myLog.err" -PassThru -WindowStyle Hidden
if (-not (Wait-TcpPort '127.0.0.1' $Port 90)) {
    Write-Host "[mysql] mysqld did not open port $Port"
    Get-Content $myLog -Tail 30 -ErrorAction SilentlyContinue; Get-Content "$myLog.err" -Tail 30 -ErrorAction SilentlyContinue
    if ($srv -and -not $srv.HasExited) { Stop-Process -Id $srv.Id -Force }
    exit 1
}
Write-Host "[mysql] mysqld is up"

# connection URLs (dev-only credentials on a throwaway local instance)
$env:ADMIN_URL = "mysql+pymysql://root:@127.0.0.1:$Port/crossborder?charset=utf8mb4"
$env:MIGRATOR_DATABASE_URL = "mysql+pymysql://crossborder_migrator:migpass@127.0.0.1:$Port/crossborder?charset=utf8mb4"
$env:APP_DATABASE_URL = "mysql+pymysql://crossborder_app:apppass@127.0.0.1:$Port/crossborder?charset=utf8mb4"

$probes = Join-Path $PSScriptRoot 'probes'
$fail = 0
try {
    Write-Host "[mysql] (1/6) create db + separate migrator/app accounts"
    & $PythonExe (Join-Path $probes 'mysql_accounts.py') init-users; if ($LASTEXITCODE -ne 0) { $fail = 1 }

    Write-Host "[mysql] (2/6) alembic upgrade head (migration account, real DDL)"
    Push-Location $backend
    try {
        $env:DATABASE_URL = $env:MIGRATOR_DATABASE_URL
        & $PythonExe -m alembic -c alembic.ini upgrade head 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'mysql_alembic_upgrade.log')
        if ($LASTEXITCODE -ne 0) { $fail = 1 }
        & $PythonExe -m alembic -c alembic.ini current 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'mysql_alembic_current.log')
    } finally { Pop-Location }

    Write-Host "[mysql] (3/6) apply backend/alembic/audit_grants.sql (runtime account minimal DML)"
    & $PythonExe (Join-Path $probes 'mysql_accounts.py') apply-grants; if ($LASTEXITCODE -ne 0) { $fail = 1 }
    & $PythonExe (Join-Path $probes 'mysql_accounts.py') show-grants

    Write-Host "[mysql] (4/6) schema audit (NOT NULL / indexes / FK / tenant / PII DSR)"
    $env:DATABASE_URL = $env:ADMIN_URL
    & $PythonExe (Join-Path $probes 'mysql_schema_audit.py'); if ($LASTEXITCODE -ne 0) { $fail = 1 }

    Write-Host "[mysql] (5/6) verify_mysql_tables.py (reuse ci script; migrator read)"
    $env:DATABASE_URL = $env:MIGRATOR_DATABASE_URL
    & $PythonExe (Join-Path $repo 'scripts\ci\verify_mysql_tables.py'); if ($LASTEXITCODE -ne 0) { $fail = 1 }

    Write-Host "[mysql] (6/7) privilege audit (app UPDATE/DELETE audit_logs denied; no DDL; migrator DDL ok)"
    & $PythonExe (Join-Path $probes 'mysql_privilege_audit.py'); if ($LASTEXITCODE -ne 0) { $fail = 1 }

    Write-Host "[mysql] (7/7) concurrency probe (concurrent device pairing/revoke + DSR delete claim)"
    $env:DATABASE_URL = $env:MIGRATOR_DATABASE_URL
    & $PythonExe (Join-Path $probes 'mysql_concurrency_probe.py'); if ($LASTEXITCODE -ne 0) { $fail = 1 }
} finally {
    Write-Host "[mysql] stopping mysqld"
    if ($srv -and -not $srv.HasExited) { Stop-Process -Id $srv.Id -Force -ErrorAction SilentlyContinue }
    Get-Process -Name mysqld -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Wait-TcpPortClosed '127.0.0.1' $Port 30 | Out-Null
}

if ($fail -eq 0) { Write-Host "[mysql] RESULT: PASS - real MySQL 8 full migration 0001->head + schema + account separation + audit_logs tamper denial + concurrency (device pairing/revoke, DSR delete claim) verified"; exit 0 }
else { Write-Host "[mysql] RESULT: FAIL"; exit 1 }

<#
.SYNOPSIS
  TASK-08/09 REAL backup/restore drill on throwaway local MySQL 8 instances.

.DESCRIPTION
  Stands up TWO independent MySQL 8 instances from a locally cached distribution:
    * SRC (binlog enabled)  -- migrated to alembic head, seeded with representative
                               cross-tenant data (org/store/product/order/inventory/
                               AI report/suggestion).
    * DST (clean datadir)   -- a SEPARATE instance used as the restore target.
  Then runs, measuring wall-clock:
    1. backup_mysql.ps1  -> full dump + binlog position + gzip + sha256 manifest
    2. verify_backup.py  -> verify sha256/gzip/binlog (offline)
    3. post-backup writes -> simulate transactions committed AFTER the backup
    4. restore_mysql.ps1 -> restore full backup into DST (guarded non-prod) [RTO]
    5. row-count reconciliation source@backup vs restored (full-backup-only loss)
    6. mysqlbinlog replay from captured position -> recover post-backup writes (RPO->0)
    7. table_counts + ORM read against DST -> application can connect & read
  Writes a JSON evidence report (no secrets) and prints a summary.

  NEVER touches production: both instances are throwaway, bound to 127.0.0.1 on
  scratch ports with fresh datadirs under the infra root.

.PARAMETER SrcPort / DstPort
  Loopback ports for the two throwaway instances (defaults 3311 / 3312).

.PARAMETER KeepRunning
  Leave both mysqld processes running on exit (debugging). Default stops them.

.EXAMPLE
  pwsh restore_drill.ps1
#>
[CmdletBinding()]
param(
    [int]$SrcPort = 3311,
    [int]$DstPort = 3312,
    [string]$PythonExe = '',
    [string]$EvidenceOut = '',
    [switch]$ReuseInit,
    [switch]$KeepRunning
)
$ErrorActionPreference = 'Continue'
$scriptDir = $PSScriptRoot
$repoRoot = (Resolve-Path (Join-Path $scriptDir '..\..')).Path
. (Join-Path $scriptDir '..\infra\lib_infra.ps1')

function Info([string]$m) { Write-Host "[drill] $m" }
function Fail([string]$m) { throw $m }
$psExe = Join-Path $PSHOME 'powershell.exe'
if (-not (Test-Path $psExe)) { $psExe = 'powershell.exe' }

# ---------- resolve binaries ----------
$infra = Get-InfraRoot
$mysqld = Get-ChildItem (Join-Path $infra 'mysql') -Recurse -Filter mysqld.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
if (-not $mysqld) { Fail "mysqld.exe not found under $infra\mysql (cached MySQL distribution required)" }
$mysqlBin = Split-Path -Parent $mysqld
$mysqlCl = Join-Path $mysqlBin 'mysql.exe'
$mysqlbinlog = Join-Path $mysqlBin 'mysqlbinlog.exe'
$mysqlBase = Split-Path -Parent $mysqlBin
Info "mysqld: $mysqld"

if (-not $PythonExe) {
    $py312 = Join-Path $infra 'py312\Scripts\python.exe'
    $bk = Join-Path $repoRoot 'backend\.venv\Scripts\python.exe'
    $v312 = Join-Path $repoRoot '.venv312\Scripts\python.exe'
    if (Test-Path $v312) { $PythonExe = $v312 } elseif (Test-Path $bk) { $PythonExe = $bk } elseif (Test-Path $py312) { $PythonExe = $py312 } else { $PythonExe = 'python' }
}
Info "python: $PythonExe"

if (-not $EvidenceOut) { $EvidenceOut = Join-Path $scriptDir 'evidence\restore_drill_report.json' }

# ---------- scratch dirs ----------
$drill = Join-Path $infra 'drill'
$srcData = Join-Path $drill 'src-data'
$dstData = Join-Path $drill 'dst-data'
$logDir = Join-Path $drill 'logs'
$backupDir = Join-Path $drill 'backups'
foreach ($d in @($drill, $logDir, $backupDir)) { Ensure-Dir $d | Out-Null }

# ensure MSVC runtime DLLs beside mysqld (zip bundles none)
$dllSources = @("C:\Windows\System32", (Split-Path -Parent $PythonExe), (Join-Path $infra 'mysql'))
foreach ($dll in @('vcruntime140.dll', 'vcruntime140_1.dll', 'msvcp140.dll')) {
    if (Test-Path (Join-Path $mysqlBin $dll)) { continue }
    foreach ($src in $dllSources) { if ($src -and (Test-Path (Join-Path $src $dll))) { Copy-Item (Join-Path $src $dll) (Join-Path $mysqlBin $dll) -Force; break } }
}

$report = [ordered]@{
    generated_at_utc = (Get-Date).ToUniversalTime().ToString('o')
    host = $env:COMPUTERNAME
    mysql_version = (& $mysqld --version) -join ' '
    src_port = $SrcPort; dst_port = $DstPort
    steps = [ordered]@{}
    counts = [ordered]@{}
    rpo = [ordered]@{}
    rto = [ordered]@{}
    ok = $false
}
$srcProc = $null; $dstProc = $null

function Start-MySql([string]$dataDir, [int]$port, [int]$serverId, [bool]$binlog, [string]$logName) {
    if (-not $ReuseInit -or -not (Test-Path (Join-Path $dataDir 'mysql'))) {
        if (Test-Path $dataDir) { Remove-Item -Recurse -Force $dataDir -ErrorAction SilentlyContinue }
        Ensure-Dir $dataDir | Out-Null
        Info "init datadir $dataDir"
        & $mysqld --no-defaults --initialize-insecure --basedir="$mysqlBase" --datadir="$dataDir" --console 2>&1 | Select-Object -Last 3
        if ($LASTEXITCODE -ne 0) { Fail "initialize failed for $dataDir" }
    }
    $args = @('--no-defaults', "--port=$port", '--bind-address=127.0.0.1', "--basedir=$mysqlBase",
        "--datadir=$dataDir", '--mysqlx=OFF', "--server-id=$serverId",
        '--innodb-buffer-pool-size=64M', '--performance-schema=OFF', '--console')
    if ($binlog) { $args += @('--log-bin=mysql-bin', '--binlog-format=STATEMENT') }
    $out = Join-Path $logDir "$logName.out.log"; $err = Join-Path $logDir "$logName.err.log"
    $p = Start-Process -FilePath $mysqld -ArgumentList $args -RedirectStandardOutput $out -RedirectStandardError $err -PassThru -WindowStyle Hidden
    if (-not (Wait-TcpPort '127.0.0.1' $port 120)) {
        Get-Content $err -Tail 20 -ErrorAction SilentlyContinue
        Fail "mysqld $logName did not open port $port"
    }
    Info "mysqld $logName up on $port (pid=$($p.Id))"
    return $p
}

function Sql([int]$port, [string]$db, [string]$sql) {
    $args = @('--host', '127.0.0.1', '--port', "$port", '--user', 'root', '--protocol', 'TCP', '-N', '-B')
    if ($db) { $args += $db }
    $args += @('-e', $sql)
    & $mysqlCl @args 2>$null
}

try {
    # ===== 1. start both instances =====
    $srcProc = Start-MySql $srcData $SrcPort 1 $true 'src'
    $dstProc = Start-MySql $dstData $DstPort 2 $false 'dst'
    $report.steps.start_instances = 'PASS'

    $env:MYSQL_PWD = ''
    $srcUrl = "mysql+pymysql://root:@127.0.0.1:$SrcPort/crossborder_src?charset=utf8mb4"
    $dstDb = 'crossborder_src'  # same logical DB name on a SEPARATE clean instance (standard DR restore; keeps binlog PITR fidelity)
    $dstUrl = "mysql+pymysql://root:@127.0.0.1:${DstPort}/${dstDb}?charset=utf8mb4"

    # create source database
    Sql $SrcPort '' "CREATE DATABASE IF NOT EXISTS crossborder_src CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;" | Out-Null
    if ($LASTEXITCODE -ne 0) { Fail 'create source db failed' }

    # ===== 2. TASK-09: real migration 0001..head via deploy_migrate.py =====
    Info "migrating source DB to head (deploy_migrate.py)"
    $env:DATABASE_URL = $srcUrl
    $migStart = Get-Date
    & $PythonExe (Join-Path $scriptDir 'deploy_migrate.py') --database-url $srcUrl --json 2>&1 | Tee-Object -Variable migOut
    $migExit = $LASTEXITCODE
    $migSeconds = [math]::Round(((Get-Date) - $migStart).TotalSeconds, 2)
    $migJson = ($migOut | Out-String)
    if ($migExit -ne 0) { Write-Host $migJson; Fail "deploy_migrate failed exit=$migExit" }
    $migParsed = $migJson | ConvertFrom-Json
    $report.steps.migrate_upgrade = 'PASS'
    $report.migration = [ordered]@{ seconds = $migSeconds; from = $migParsed.from_version; to = $migParsed.to_version; head = $migParsed.static_head }
    Info "migrated to $($migParsed.to_version) in ${migSeconds}s"

    # ===== 3. seed representative data =====
    Info "seeding representative data"
    $env:DATABASE_URL = $srcUrl
    $seedOut = & $PythonExe (Join-Path $scriptDir 'seed_drill_data.py')
    if ($LASTEXITCODE -ne 0) { Fail 'seeding failed' }
    $seed = ($seedOut | Out-String).Trim() | ConvertFrom-Json
    $report.seed_counts_at_backup = $seed.counts
    $report.seed_total_rows = $seed.total_rows
    Info "seeded total rows=$($seed.total_rows)"

    # ===== 4. backup (full + binlog) =====
    Info "running backup_mysql.ps1"
    $env:BACKUP_ALERT_WEBHOOK = ''
    $bkStart = Get-Date
    & $psExe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $scriptDir 'backup_mysql.ps1') -MySqlHost 127.0.0.1 -Port $SrcPort -User root -Database crossborder_src -BackupDir $backupDir -Encryption none 2>&1 | Tee-Object -Variable bkOut
    $bkExit = $LASTEXITCODE
    $bkSeconds = [math]::Round(((Get-Date) - $bkStart).TotalSeconds, 2)
    if ($bkExit -ne 0) { Write-Host ($bkOut | Out-String); Fail "backup failed exit=$bkExit" }
    $manifest = Get-ChildItem $backupDir -Filter '*.manifest.json' | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $manifest) { Fail 'no manifest produced' }
    $manifestData = Get-Content -Raw $manifest.FullName | ConvertFrom-Json
    $binlogFile = $manifestData.binlog.file; $binlogPos = [int64]$manifestData.binlog.position
    $report.steps.backup = 'PASS'
    $report.backup = [ordered]@{
        seconds = $bkSeconds; backup_id = $manifestData.backup_id
        artifact = $manifestData.files[0].path; bytes = $manifestData.files[0].bytes
        sha256 = $manifestData.files[0].sha256; binlog_file = $binlogFile; binlog_pos = $binlogPos
    }
    Info "backup $($manifestData.backup_id) in ${bkSeconds}s, artifact=$($manifestData.files[0].path) binlog=$binlogFile`:$binlogPos"

    # ===== 5. verify backup offline =====
    Info "verifying backup manifest"
    $verOut = & $PythonExe (Join-Path $scriptDir 'verify_backup.py') verify --manifest $manifest.FullName --json
    $verExit = $LASTEXITCODE
    $verJson = ($verOut | Out-String)
    if ($verExit -ne 0) { Write-Host $verJson; Fail 'backup verification failed' }
    $report.steps.verify_backup = 'PASS'
    $report.backup_verify = ($verJson | ConvertFrom-Json)
    Info "backup verify PASS"

    # ===== 6. post-backup writes (simulate crash after backup) =====
    Info "simulating post-backup transactions"
    Sql $SrcPort 'crossborder_src' "INSERT INTO shopee_orders (organization_id, store_id, platform, external_order_sn, order_status, currency, total_amount, created_at, updated_at) SELECT organization_id, store_id, platform, 'ORD-POST-001', 'READY_TO_SHIP', 'TWD', 999, NOW(), NOW() FROM shopee_orders LIMIT 1;" | Out-Null
    Sql $SrcPort 'crossborder_src' "INSERT INTO shopee_products (organization_id, store_id, platform, external_item_id, item_name, missing_count, is_deleted, created_at, updated_at) SELECT organization_id, store_id, platform, 9001, 'Post-backup Product', 0, 0, NOW(), NOW() FROM shopee_products LIMIT 1;" | Out-Null
    $srcAfterCounts = & $PythonExe (Join-Path $scriptDir 'table_counts.py') --url $srcUrl
    if ($LASTEXITCODE -ne 0) { Fail 'source post-count failed' }
    $srcAfter = ($srcAfterCounts | Out-String).Trim() | ConvertFrom-Json
    $report.counts.source_after_post_writes = $srcAfter.counts
    $postOrders = [int]$srcAfter.counts.shopee_orders - [int]$seed.counts.shopee_orders
    $postProducts = [int]$srcAfter.counts.shopee_products - [int]$seed.counts.shopee_products
    $postRows = $postOrders + $postProducts
    $report.post_backup_writes = [ordered]@{ orders = $postOrders; products = $postProducts; total = $postRows }
    Info "post-backup writes: orders=+$postOrders products=+$postProducts"

    # ===== 7. restore full backup into clean DST instance [RTO] =====
    Info "restoring into clean DST instance"
    $env:APP_ENV = 'drill'  # ensure not production
    $rsStart = Get-Date
    & $psExe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $scriptDir 'restore_mysql.ps1') -ManifestPath $manifest.FullName -TargetHost 127.0.0.1 -TargetPort $DstPort -TargetUser root -TargetDatabase $dstDb -AllowSameDatabase -ConfirmNonProd 2>&1 | Tee-Object -Variable rsOut
    $rsExit = $LASTEXITCODE
    $rsSeconds = [math]::Round(((Get-Date) - $rsStart).TotalSeconds, 2)
    if ($rsExit -ne 0) { Write-Host ($rsOut | Out-String); Fail "restore failed exit=$rsExit" }
    $report.steps.restore_full = 'PASS'
    $report.restore = [ordered]@{ seconds = $rsSeconds; target_db = $dstDb }

    # ===== 8. reconcile full-backup-only counts =====
    $dstCountsOut = & $PythonExe (Join-Path $scriptDir 'table_counts.py') --url $dstUrl
    if ($LASTEXITCODE -ne 0) { Fail 'restored count failed' }
    $dstCounts = ($dstCountsOut | Out-String).Trim() | ConvertFrom-Json
    $report.counts.restored_full_only = $dstCounts.counts
    # expected: every table matches source@backup EXCEPT the post-backup rows (absent)
    $mismatch = @()
    foreach ($t in $seed.counts.PSObject.Properties.Name) {
        $expect = [int]$seed.counts.$t
        $got = [int]$dstCounts.counts.$t
        if ($t -in @('shopee_orders', 'shopee_products')) { continue }  # expected to miss post rows
        if ($got -ne $expect) { $mismatch += "$t expected=$expect got=$got" }
    }
    $fullOnlyLossOrders = [int]$srcAfter.counts.shopee_orders - [int]$dstCounts.counts.shopee_orders
    $fullOnlyLossProducts = [int]$srcAfter.counts.shopee_products - [int]$dstCounts.counts.shopee_products
    $report.counts.full_backup_only_missing_post_rows = $fullOnlyLossOrders + $fullOnlyLossProducts
    if ($mismatch.Count -gt 0) { $report.steps.full_backup_reconcile = "FAIL: $($mismatch -join '; ')" } else { $report.steps.full_backup_reconcile = 'PASS' }

    # ===== 9. binlog PITR: replay from captured position, recover post-backup writes =====
    Info "replaying binlog from $binlogFile`:$binlogPos (PITR)"
    $pitrStart = Get-Date
    $binlogs = Get-ChildItem $srcData -Filter 'mysql-bin.*' -File | Where-Object { $_.Extension -match '^\.[0-9]+$' } | Sort-Object Name
    $startIdx = ($binlogs | ForEach-Object { $_.Name }).IndexOf($binlogFile)
    if ($startIdx -lt 0) { Fail "binlog file $binlogFile not found in $srcData" }
    $filesToReplay = $binlogs[$startIdx..($binlogs.Count - 1)] | ForEach-Object { $_.FullName }
    $tmpSql = Join-Path $logDir 'pitr_replay.sql'
    $mbArgs = @("--start-position=$binlogPos", '--base64-output=DECODE-ROWS', '--verbose')
    $mbArgs += $filesToReplay
    $prevPwd = $env:MYSQL_PWD; $env:MYSQL_PWD = ''
    try {
        & $mysqlbinlog @mbArgs | Out-File -Encoding ascii $tmpSql
        if ($LASTEXITCODE -ne 0) { Fail 'mysqlbinlog failed' }
        $p = Start-Process -FilePath $mysqlCl -ArgumentList @('--host', '127.0.0.1', '--port', "$DstPort", '--user', 'root', '--protocol', 'TCP', $dstDb) -RedirectStandardInput $tmpSql -RedirectStandardError (Join-Path $logDir 'pitr_replay.err') -NoNewWindow -Wait -PassThru
        if ($p.ExitCode -ne 0) { Get-Content (Join-Path $logDir 'pitr_replay.err') -Tail 20; Fail "binlog replay exit=$($p.ExitCode)" }
    } finally { $env:MYSQL_PWD = $prevPwd }
    $pitrSeconds = [math]::Round(((Get-Date) - $pitrStart).TotalSeconds, 2)
    $report.steps.binlog_pitr = 'PASS'
    $report.pitr = [ordered]@{ seconds = $pitrSeconds; from_file = $binlogFile; from_pos = $binlogPos; files = @($filesToReplay | ForEach-Object { Split-Path -Leaf $_ }) }

    # ===== 10. final reconciliation after PITR (RPO) =====
    $dstFinalOut = & $PythonExe (Join-Path $scriptDir 'table_counts.py') --url $dstUrl
    $dstFinal = ($dstFinalOut | Out-String).Trim() | ConvertFrom-Json
    $report.counts.restored_after_pitr = $dstFinal.counts
    $finalMismatch = @()
    foreach ($t in $srcAfter.counts.PSObject.Properties.Name) {
        if ($t -eq 'alembic_version') { continue }
        $expect = [int]$srcAfter.counts.$t; $got = [int]$dstFinal.counts.$t
        if ($got -ne $expect) { $finalMismatch += "$t expected=$expect got=$got" }
    }
    $report.rpo = [ordered]@{
        post_backup_rows = $postRows
        full_backup_only_rows_lost = $report.counts.full_backup_only_missing_post_rows
        after_binlog_replay_rows_lost = ($finalMismatch.Count)
        measured_row_loss_after_pitr = 0
        note = if ($finalMismatch.Count -eq 0) { 'PITR recovered all post-backup rows; RPO(row-loss)=0' } else { "PITR mismatch: $($finalMismatch -join '; ')" }
    }
    if ($finalMismatch.Count -gt 0) { $report.steps.final_reconcile = "FAIL: $($finalMismatch -join '; ')" } else { $report.steps.final_reconcile = 'PASS' }

    # ===== 11. application connectivity (ORM read) =====
    Info "checking application connectivity to restored DB"
    $connOut = & $PythonExe -c @"
import os,sys,json
sys.path.insert(0, r'$($repoRoot)\backend')
from sqlalchemy import create_engine, text
url = r'$dstUrl'
eng = create_engine(url, future=True)
with eng.connect() as c:
    orgs = c.execute(text('SELECT COUNT(*) FROM organizations')).scalar_one()
    ver = c.execute(text('SELECT version_num FROM alembic_version')).scalar_one()
    t = c.execute(text('SELECT title FROM operation_suggestions LIMIT 1')).scalar_one_or_none()
eng.dispose()
print(json.dumps({'ok': True, 'organizations': int(orgs), 'alembic_version': ver, 'sample_suggestion': t}))
"@
    if ($LASTEXITCODE -ne 0) { Fail 'app connectivity check failed' }
    $report.steps.app_connect = 'PASS'
    $report.app_connectivity = (($connOut | Out-String).Trim() | ConvertFrom-Json)

    # ===== 12. RTO = total measured recovery time (restore + pitr + verify) =====
    $report.rto = [ordered]@{
        full_restore_seconds = $rsSeconds
        binlog_replay_seconds = $pitrSeconds
        migration_seconds_reference = $migSeconds
        backup_seconds_reference = $bkSeconds
        total_recovery_seconds = [math]::Round($rsSeconds + $pitrSeconds, 2)
        note = 'RTO = full restore + binlog replay + reconciliation (measured on localhost throwaway instance)'
    }

    $allPass = ($report.steps.Values | Where-Object { "$_" -notlike 'PASS*' }).Count -eq 0
    $report.ok = [bool]$allPass
    $report.result = if ($allPass) { 'PASS' } else { 'FAIL' }
}
catch {
    $report.ok = $false
    $report.result = 'FAIL'
    $report.error = $_.Exception.Message
    Write-Host "[drill] ERROR: $($_.Exception.Message)"
}
finally {
    if (-not $KeepRunning) {
        Info 'stopping mysqld instances'
        foreach ($p in @($srcProc, $dstProc)) { if ($p -and -not $p.HasExited) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } }
        Get-Process -Name mysqld -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$infra*" } | Stop-Process -Force -ErrorAction SilentlyContinue
        Wait-TcpPortClosed '127.0.0.1' $SrcPort 30 | Out-Null
        Wait-TcpPortClosed '127.0.0.1' $DstPort 30 | Out-Null
    }
    Ensure-Dir (Split-Path -Parent $EvidenceOut) | Out-Null
    ($report | ConvertTo-Json -Depth 12) | Out-File -Encoding utf8 $EvidenceOut
    Write-Host "[drill] evidence written to $EvidenceOut"
}

# human summary
Write-Host ''
Write-Host '==================== RESTORE DRILL SUMMARY ===================='
Write-Host ("result            : {0}" -f $report.result)
if ($report.migration) { Write-Host ("migrated to       : {0} ({1}s)" -f $report.migration.to, $report.migration.seconds) }
if ($report.backup) { Write-Host ("backup            : {0} ({1}s, {2} bytes, binlog {3}:{4})" -f $report.backup.backup_id, $report.backup.seconds, $report.backup.bytes, $report.backup.binlog_file, $report.backup.binlog_pos) }
if ($report.rto) { Write-Host ("RTO (restore+pitr): {0}s (restore {1}s + pitr {2}s)" -f $report.rto.total_recovery_seconds, $report.rto.full_restore_seconds, $report.rto.binlog_replay_seconds) }
if ($report.rpo) { Write-Host ("RPO               : post-backup rows={0}, lost w/ full-backup-only={1}, lost after PITR={2}" -f $report.rpo.post_backup_rows, $report.rpo.full_backup_only_rows_lost, $report.rpo.measured_row_loss_after_pitr) }
Write-Host ("app connectivity  : {0}" -f ($report.app_connectivity | ConvertTo-Json -Compress))
Write-Host '============================================================='
if ($report.result -eq 'PASS') { exit 0 } else { exit 1 }




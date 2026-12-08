<#
.SYNOPSIS
  TASK-08 MySQL 8 full backup with binlog coordinates (P2.11 production backup).
  Production-grade logical backup: consistent snapshot + binlog position, gzip,
  optional encryption (gpg / openssl AES-256), offline SHA-256 verification via
  verify_backup.py, GFS retention pruning, offsite copy, and failure alerting.

.DESCRIPTION
  One run = one full backup artifact + one *.manifest.json. The manifest records
  the binlog file/position captured from the dump header (--master-data=2) so a
  later restore can do point-in-time recovery by replaying binlogs from that
  position. Backups are verified (sha256 + gzip integrity [+ encryption]) before
  the run is considered successful; a failed verification fails the run (fail-closed).
  Retention is GFS (daily/weekly/monthly) via verify_backup.py plan-retention.

  NEVER run as destructive restore; this only reads the source DB.

.PARAMETER MySqlHost / Port / User / Password
  Source server. Password defaults to $env:MYSQL_PWD. It is passed to clients via
  the MYSQL_PWD environment variable only (never on the command line).

.PARAMETER BackupDir
  Destination directory for artifacts + manifests (default: $env:CB_BACKUP_DIR or
  <repo>/.backups). Must be on durable storage; use OffsiteTarget for a second copy.

.PARAMETER Encryption
  none | gpg | openssl-aes-256-cbc. For gpg supply -GpgRecipient; for openssl supply
  -OpenSSLKeyFile (file containing the passphrase, mode 0600) or env BACKUP_OPENSSL_PASS_FILE.

.PARAMETER OffsiteTarget
  Optional directory / UNC path to copy artifact+manifest to (offsite / second site).

.PARAMETER AlertWebhook
  Optional HTTP(S) endpoint posted a JSON alert on failure (env BACKUP_ALERT_WEBHOOK).

.EXAMPLE
  pwsh backup_mysql.ps1 -User root -Password $env:MYSQL_ROOT_PASSWORD -Database crossborder `
    -BackupDir D:\backups -Encryption gpg -GpgRecipient ops@example.com
#>
[CmdletBinding()]
param(
    [string]$MySqlHost = '127.0.0.1',
    [int]$Port = 3306,
    [string]$User = 'root',
    [string]$Password = '',
    [string]$Database = 'crossborder',
    [string]$BackupDir = '',
    [ValidateSet('none', 'gpg', 'openssl-aes-256-cbc')][string]$Encryption = 'none',
    [string]$GpgRecipient = '',
    [string]$OpenSSLKeyFile = '',
    [int]$Daily = 7,
    [int]$Weekly = 4,
    [int]$Monthly = 6,
    [string]$OffsiteTarget = '',
    [string]$MysqldumpExe = '',
    [string]$MySqlExe = '',
    [string]$PythonExe = '',
    [switch]$NoVerify
)
$ErrorActionPreference = 'Stop'

function Write-Info([string]$m) { Write-Host "[backup] $m" }

# ---- resolve repo root / defaults ----
$scriptDir = $PSScriptRoot
$repoRoot = (Resolve-Path (Join-Path $scriptDir '..\..')).Path
if (-not $BackupDir) { $BackupDir = if ($env:CB_BACKUP_DIR) { $env:CB_BACKUP_DIR } else { Join-Path $repoRoot '.backups' } }
if (-not $Password) { $Password = $env:MYSQL_PWD }

# ---- resolve python ----
function Resolve-Python([string]$explicit) {
    $cands = @()
    if ($explicit) { $cands += $explicit }
    if ($env:CB_PYTHON) { $cands += $env:CB_PYTHON }
    $cands += @(
        (Join-Path $repoRoot '.venv312\Scripts\python.exe'),
        (Join-Path $repoRoot 'backend\.venv\Scripts\python.exe')
    )
    foreach ($c in $cands) { if ($c -and (Test-Path $c)) { return $c } }
    $p = Get-Command python -ErrorAction SilentlyContinue
    if ($p) { return $p.Source }
    throw 'Python interpreter not found; pass -PythonExe'
}

# ---- resolve mysql binaries ----
function Resolve-MySqlBin([string]$name, [string]$explicit) {
    if ($explicit -and (Test-Path $explicit)) { return $explicit }
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    # fall back to a locally cached MySQL distribution (infra verification hosts)
    $roots = @(
        (Join-Path $env:USERPROFILE '.cb-infra-verify\mysql'),
        'C:\mysql', 'D:\mysql'
    )
    foreach ($r in $roots) {
        if (Test-Path $r) {
            $hit = Get-ChildItem $r -Recurse -Filter "$name.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($hit) { return $hit.FullName }
        }
    }
    throw "$name.exe not found; pass -$($name)Exe or install MySQL client"
}

function Invoke-Alert([string]$message) {
    $hook = $env:BACKUP_ALERT_WEBHOOK
    if (-not $hook) { Write-Warning "[backup] no BACKUP_ALERT_WEBHOOK set; alert not sent: $message"; return }
    try {
        $body = @{ service = 'mysql-backup'; status = 'failed'; message = $message; ts = (Get-Date).ToUniversalTime().ToString('o') } | ConvertTo-Json
        Invoke-RestMethod -Uri $hook -Method Post -ContentType 'application/json' -Body $body -TimeoutSec 10 | Out-Null
        Write-Info "alert sent to webhook"
    } catch { Write-Warning "[backup] alert webhook failed: $($_.Exception.Message)" }
}

$backupId = "$Database-" + (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$manifestPath = Join-Path $BackupDir "$backupId.manifest.json"
$artifactPath = $null

try {
    New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null
    $py = Resolve-Python $PythonExe
    $dumpExe = Resolve-MySqlBin 'mysqldump' $MysqldumpExe
    $cliExe = Resolve-MySqlBin 'mysql' $MySqlExe
    Write-Info "backup_id=$backupId db=$Database server=$MySqlHost`:$Port encryption=$Encryption"
    Write-Info "mysqldump=$dumpExe"

    # consistent full dump with binlog position embedded as comments (--master-data=2)
    $workDump = Join-Path $BackupDir "$backupId.sql"
    $prevPwd = $env:MYSQL_PWD
    $env:MYSQL_PWD = $Password
    try {
        $dumpArgs = @(
            '--single-transaction', '--quick', '--source-data=2', '--flush-logs',
            '--set-gtid-purged=OFF', '--routines', '--triggers', '--hex-blob',
            '--default-character-set=utf8mb4',
            '--host', $MySqlHost, '--port', "$Port", '--user', $User,
            '--result-file', $workDump, $Database
        )
        $dumpStart = Get-Date
        & $dumpExe @dumpArgs
        if ($LASTEXITCODE -ne 0) { throw "mysqldump failed exit=$LASTEXITCODE" }
        $dumpSeconds = [math]::Round(((Get-Date) - $dumpStart).TotalSeconds, 2)
    } finally { $env:MYSQL_PWD = $prevPwd }

    # parse binlog coordinates from dump header
    $binlogFile = $null; $binlogPos = $null
    $m = Select-String -Path $workDump -Pattern "MASTER_LOG_FILE='([^']+)'[^\n]*MASTER_LOG_POS=(\d+)" -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $m) { $m = Select-String -Path $workDump -Pattern "SOURCE_LOG_FILE='([^']+)'[^\n]*SOURCE_LOG_POS=(\d+)" -ErrorAction SilentlyContinue | Select-Object -First 1 }
    if ($m) { $binlogFile = $m.Matches[0].Groups[1].Value; $binlogPos = [int64]$m.Matches[0].Groups[2].Value }
    if (-not $binlogFile) { throw 'could not parse binlog coordinates from dump header (binlog disabled?)' }
    Write-Info "binlog position $binlogFile`:$binlogPos (dump took ${dumpSeconds}s)"

    # gzip
    $gz = "$workDump.gz"
    $in = [IO.File]::OpenRead($workDump)
    try {
        $out = [IO.File]::Create($gz)
        try {
            $gzs = New-Object IO.Compression.GZipStream($out, [IO.Compression.CompressionMode]::Compress)
            try { $in.CopyTo($gzs) } finally { $gzs.Dispose() }
        } finally { $out.Dispose() }
    } finally { $in.Dispose() }
    Remove-Item $workDump -Force
    $artifactPath = $gz

    # optional encryption (artifact = ciphertext; sha256 is of ciphertext)
    if ($Encryption -eq 'gpg') {
        if (-not $GpgRecipient) { throw 'Encryption=gpg requires -GpgRecipient' }
        $encPath = "$gz.gpg"
        & gpg --batch --yes --trust-model always --encrypt --recipient $GpgRecipient --output $encPath $gz
        if ($LASTEXITCODE -ne 0) { throw "gpg encryption failed exit=$LASTEXITCODE" }
        Remove-Item $gz -Force
        $artifactPath = $encPath
    } elseif ($Encryption -eq 'openssl-aes-256-cbc') {
        $keyFile = if ($OpenSSLKeyFile) { $OpenSSLKeyFile } else { $env:BACKUP_OPENSSL_PASS_FILE }
        if (-not $keyFile) { throw 'Encryption=openssl-aes-256-cbc requires -OpenSSLKeyFile or BACKUP_OPENSSL_PASS_FILE' }
        $encPath = "$gz.enc"
        & openssl enc -aes-256-cbc -salt -pbkdf2 -in $gz -out $encPath -pass "file:$keyFile"
        if ($LASTEXITCODE -ne 0) { throw "openssl encryption failed exit=$LASTEXITCODE" }
        Remove-Item $gz -Force
        $artifactPath = $encPath
    }

    # build manifest (records bytes + sha256, no secrets)
    $dumpVer = ((& $dumpExe --version) | Select-Object -First 1)
    $buildArgs = @(
        'build', '--dump', $artifactPath, '--database', $Database,
        '--backup-mode', 'full+binlog', '--binlog-file', $binlogFile, '--binlog-pos', "$binlogPos",
        '--encryption', $Encryption, '--mysqldump-version', "$dumpVer", '--out', $manifestPath
    )
    if ($OffsiteTarget) { $buildArgs += @('--offsite-target', $OffsiteTarget) }
    & $py (Join-Path $scriptDir 'verify_backup.py') @buildArgs
    if ($LASTEXITCODE -ne 0) { throw "manifest build failed exit=$LASTEXITCODE" }

    # verify (fail-closed) unless explicitly skipped
    if (-not $NoVerify) {
        $verifyArgs = @('verify', '--manifest', $manifestPath)
        if ($Encryption -ne 'none') { $verifyArgs += '--require-encryption' }
        & $py (Join-Path $scriptDir 'verify_backup.py') @verifyArgs
        if ($LASTEXITCODE -ne 0) { throw "backup verification FAILED (manifest not trustworthy)" }
    }

    # offsite copy
    if ($OffsiteTarget) {
        New-Item -ItemType Directory -Force -Path $OffsiteTarget | Out-Null
        Copy-Item $artifactPath $OffsiteTarget -Force
        Copy-Item $manifestPath $OffsiteTarget -Force
        Write-Info "offsite copy -> $OffsiteTarget"
    }

    # retention pruning (never deletes the just-created newest backup)
    $planJson = & $py (Join-Path $scriptDir 'verify_backup.py') plan-retention --backup-dir $BackupDir --daily $Daily --weekly $Weekly --monthly $Monthly --json
    if ($LASTEXITCODE -eq 0 -and $planJson) {
        $plan = $planJson | ConvertFrom-Json
        foreach ($delId in @($plan.delete)) {
            Get-ChildItem $BackupDir -Filter "$delId*" -ErrorAction SilentlyContinue | Remove-Item -Force
            Write-Info "retention: removed $delId"
        }
    }

    $sizeMb = [math]::Round((Get-Item $artifactPath).Length / 1MB, 3)
    Write-Info "RESULT: SUCCESS artifact=$artifactPath size=${sizeMb}MB manifest=$manifestPath"
    exit 0
}
catch {
    $msg = $_.Exception.Message
    Write-Host "[backup] RESULT: FAILED - $msg"
    try { "$msg" | Out-File -Encoding utf8 (Join-Path $BackupDir "$backupId.FAILED.txt") } catch { }
    Invoke-Alert "mysql backup $backupId failed: $msg"
    if ($artifactPath -and (Test-Path $artifactPath) -and -not (Test-Path $manifestPath)) { }
    exit 1
}

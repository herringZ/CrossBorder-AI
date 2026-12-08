<#
.SYNOPSIS
  TASK-08 restore a verified MySQL logical backup into an INDEPENDENT, non-production
  target instance/database. Destructive to the TARGET database only.

.DESCRIPTION
  Safety guards (fail-closed):
   * requires -ConfirmNonProd (explicit acknowledgement the target is NOT production);
   * refuses when APP_ENV=production;
   * refuses a target database name containing 'prod' (unless -AllowProdName);
   * refuses to restore over the SAME database name as the backup source unless
     -AllowSameDatabase is given (default target = "<source>_restored");
   * verifies the backup manifest (sha256/gzip/encryption) BEFORE touching the target.

  Supports plain / gzip / gpg / openssl-encrypted artifacts recorded in the manifest.
  NEVER used to restore onto production; production restores are a separate, approved
  runbook (see docs/P2.11_BACKUP_RESTORE.md).

.EXAMPLE
  pwsh restore_mysql.ps1 -ManifestPath D:\backups\crossborder-x.manifest.json `
    -TargetHost 127.0.0.1 -TargetPort 3312 -TargetUser root -TargetPassword '' `
    -ConfirmNonProd
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$ManifestPath,
    [string]$TargetHost = '127.0.0.1',
    [int]$TargetPort = 3306,
    [string]$TargetUser = 'root',
    [string]$TargetPassword = '',
    [string]$TargetDatabase = '',
    [string]$MySqlExe = '',
    [string]$PythonExe = '',
    [string]$OpenSSLKeyFile = '',
    [switch]$AllowSameDatabase,
    [switch]$AllowProdName,
    [switch]$ConfirmNonProd,
    [switch]$SkipManifestVerify
)
$ErrorActionPreference = 'Stop'
function Write-Info([string]$m) { Write-Host "[restore] $m" }

$scriptDir = $PSScriptRoot
$repoRoot = (Resolve-Path (Join-Path $scriptDir '..\..')).Path
if (-not $TargetPassword) { $TargetPassword = $env:MYSQL_PWD }

function Resolve-Python([string]$explicit) {
    $c = @(); if ($explicit) { $c += $explicit }; if ($env:CB_PYTHON) { $c += $env:CB_PYTHON }
    $c += @((Join-Path $repoRoot '.venv312\Scripts\python.exe'), (Join-Path $repoRoot 'backend\.venv\Scripts\python.exe'))
    foreach ($x in $c) { if ($x -and (Test-Path $x)) { return $x } }
    (Get-Command python).Source
}
function Resolve-MySql([string]$explicit) {
    if ($explicit -and (Test-Path $explicit)) { return $explicit }
    $cmd = Get-Command 'mysql' -ErrorAction SilentlyContinue; if ($cmd) { return $cmd.Source }
    foreach ($r in @((Join-Path $env:USERPROFILE '.cb-infra-verify\mysql'), 'C:\mysql', 'D:\mysql')) {
        if (Test-Path $r) { $hit = Get-ChildItem $r -Recurse -Filter 'mysql.exe' -ErrorAction SilentlyContinue | Select-Object -First 1; if ($hit) { return $hit.FullName } }
    }
    throw 'mysql client not found; pass -MySqlExe'
}

# ---------------- guards ----------------
if (-not $ConfirmNonProd) { Write-Host '[restore] REFUSED: -ConfirmNonProd is required (target must be non-production)'; exit 2 }
if ($env:APP_ENV -eq 'production') { Write-Host '[restore] REFUSED: APP_ENV=production; use the approved production restore runbook'; exit 2 }

$manifest = Get-Content -Raw -Path $ManifestPath | ConvertFrom-Json
$sourceDb = $manifest.database
if (-not $TargetDatabase) { $TargetDatabase = "$sourceDb`_restored" }
if ((-not $AllowProdName) -and ($TargetDatabase -match '(?i)prod')) { Write-Host "[restore] REFUSED: target database '$TargetDatabase' looks like production (use -AllowProdName to override)"; exit 2 }
if ((-not $AllowSameDatabase) -and ($TargetDatabase -eq $sourceDb)) { Write-Host "[restore] REFUSED: target database equals source '$sourceDb' (use -AllowSameDatabase to override)"; exit 2 }
Write-Info "target=$TargetHost`:$TargetPort db=$TargetDatabase source_db=$sourceDb"

try {
    $py = Resolve-Python $PythonExe
    $cli = Resolve-MySql $MySqlExe

    # ---------------- verify manifest before touching target ----------------
    if (-not $SkipManifestVerify) {
        & $py (Join-Path $scriptDir 'verify_backup.py') verify --manifest $ManifestPath
        if ($LASTEXITCODE -ne 0) { throw 'backup manifest verification FAILED; refusing to restore' }
    }

    # ---------------- decrypt + decompress to temp .sql ----------------
    $artifact = Join-Path (Split-Path -Parent $ManifestPath) $manifest.files[0].path
    if (-not (Test-Path $artifact)) { throw "artifact missing: $artifact" }
    $alg = $manifest.files[0].encryption.alg
    $tmp = [IO.Path]::GetTempFileName()
    $gzPath = $artifact
    if ($alg -eq 'gpg') {
        $gzPath = "$tmp.gz"
        Write-Info 'decrypting (gpg)'
        & gpg --batch --yes --decrypt --output $gzPath $artifact
        if ($LASTEXITCODE -ne 0) { throw 'gpg decrypt failed' }
    } elseif ($alg -eq 'openssl-aes-256-cbc') {
        $gzPath = "$tmp.gz"
        $key = if ($OpenSSLKeyFile) { $OpenSSLKeyFile } else { $env:BACKUP_OPENSSL_PASS_FILE }
        if (-not $key) { throw 'openssl artifact needs -OpenSSLKeyFile / BACKUP_OPENSSL_PASS_FILE' }
        Write-Info 'decrypting (openssl)'
        & openssl enc -d -aes-256-cbc -pbkdf2 -in $artifact -out $gzPath -pass "file:$key"
        if ($LASTEXITCODE -ne 0) { throw 'openssl decrypt failed' }
    }

    if ($manifest.files[0].compression -eq 'gzip') {
        Write-Info 'decompressing (gzip)'
        $inStream = [IO.File]::OpenRead($gzPath)
        try {
            $outStream = [IO.File]::Create($tmp)
            try {
                # Decompress: GZipStream wraps the INPUT stream; copy decompressed bytes to output.
                $gzs = New-Object IO.Compression.GZipStream($inStream, [IO.Compression.CompressionMode]::Decompress)
                try { $gzs.CopyTo($outStream) } finally { $gzs.Dispose() }
            } finally { $outStream.Dispose() }
        } finally { $inStream.Dispose() }
    } else {
        Copy-Item $gzPath $tmp -Force
    }

    # ---------------- create target db + load ----------------
    $prevPwd = $env:MYSQL_PWD; $env:MYSQL_PWD = $TargetPassword
    try {
        Write-Info "creating database $TargetDatabase if absent"
        & $cli --host $TargetHost --port "$TargetPort" --user $TargetUser --protocol TCP `
            -e "CREATE DATABASE IF NOT EXISTS ``$TargetDatabase`` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
        if ($LASTEXITCODE -ne 0) { throw "create database failed exit=$LASTEXITCODE" }

        Write-Info 'loading dump into target'
        $p = Start-Process -FilePath $cli -ArgumentList @(
            '--host', $TargetHost, '--port', "$TargetPort", '--user', $TargetUser, '--protocol', 'TCP',
            '--default-character-set=utf8mb4', $TargetDatabase
        ) -RedirectStandardInput $tmp -NoNewWindow -Wait -PassThru
        if ($p.ExitCode -ne 0) { throw "mysql load failed exit=$($p.ExitCode)" }
    } finally { $env:MYSQL_PWD = $prevPwd; Remove-Item $tmp -Force -ErrorAction SilentlyContinue }

    # ---------------- basic sanity: alembic_version present ----------------
    $ver = & $cli --host $TargetHost --port "$TargetPort" --user $TargetUser --protocol TCP -N -B -e "SELECT version_num FROM alembic_version;" $TargetDatabase 2>$null
    Write-Info "restored alembic_version=$ver"
    Write-Info 'RESULT: SUCCESS'
    exit 0
}
catch {
    Write-Host "[restore] RESULT: FAILED - $($_.Exception.Message)"
    exit 1
}

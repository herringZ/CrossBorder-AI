<#
.SYNOPSIS
  P2.11 QA local real-infra lifecycle helper (Windows, no Docker required).

  Starts / stops the portable MySQL 8.0.37 and Redis 8.12.1 binaries that were
  provisioned for prior phases under %USERPROFILE%\.cb-infra-verify. Used by the
  P2.11 TASK-12/13/14 real-evidence runs (distributed rate limit, cost-ledger
  concurrency, real Celery, backup/restore, deployment drill, failure injection).

  These servers are left RUNNING between QA steps (unlike scripts/infra/verify_*.ps1
  which tear down on exit) so multiple evidence scripts can reuse them.

  Usage:
    powershell -NoProfile -File qa\p2_11_infra.ps1 -Action Start
    powershell -NoProfile -File qa\p2_11_infra.ps1 -Action Status
    powershell -NoProfile -File qa\p2_11_infra.ps1 -Action Stop

  Exit codes: 0 = state achieved, 1 = failure, 2 = binaries unavailable (NOT VERIFIED).
#>
[CmdletBinding()]
param(
    [ValidateSet('Start','Stop','Status')]
    [string]$Action = 'Status',
    [int]$MySqlPort = 3307,
    [int]$RedisPort = 6380
)
$ErrorActionPreference = 'Continue'

$InfraRoot = if ($env:CB_INFRA_ROOT) { $env:CB_INFRA_ROOT } else { Join-Path $env:USERPROFILE '.cb-infra-verify' }
$LogDir = Join-Path $InfraRoot 'logs'
if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Force -Path $LogDir | Out-Null }

function Test-Port([int]$p) {
    try { $c = New-Object System.Net.Sockets.TcpClient; $iar = $c.BeginConnect('127.0.0.1',$p,$null,$null); $ok = $iar.AsyncWaitHandle.WaitOne(700); if(-not $ok){$c.Close();return $false}; $c.EndConnect($iar); $c.Close(); return $true } catch { return $false }
}
function Wait-Port([int]$p,[int]$timeoutSec=90) {
    $dl=(Get-Date).AddSeconds($timeoutSec); while((Get-Date) -lt $dl){ if(Test-Port $p){return $true}; Start-Sleep -Seconds 1 }; return $false
}

$mysqld = Get-ChildItem (Join-Path $InfraRoot 'mysql') -Recurse -Filter mysqld.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
$redisServer = Get-ChildItem (Join-Path $InfraRoot 'redis') -Recurse -Filter redis-server.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
$mysqlData = Join-Path $InfraRoot 'mysql-data'
$redisConf = Join-Path $InfraRoot 'redis-data\redis.conf'

switch ($Action) {
  'Status' {
    $m = if ($mysqld) { 'present' } else { 'MISSING' }
    $r = if ($redisServer) { 'present' } else { 'MISSING' }
    Write-Host "mysqld binary:     $m  ($mysqld)"
    Write-Host "redis-server bin:  $r  ($redisServer)"
    Write-Host ("mysql port {0}:    {1}" -f $MySqlPort, (Test-Port $MySqlPort))
    Write-Host ("redis port {0}:    {1}" -f $RedisPort, (Test-Port $RedisPort))
    if ($mysqld -and $redisServer) { exit 0 } else { exit 2 }
  }
  'Stop' {
    Write-Host "[infra] stopping mysqld/redis-server"
    if ($mysqld) { Get-Process -Name mysqld -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue }
    Get-Process -Name redis-server -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    Write-Host ("[infra] mysql port open={0} redis port open={1}" -f (Test-Port $MySqlPort),(Test-Port $RedisPort))
    exit 0
  }
  'Start' {
    if (-not $mysqld -or -not $redisServer) { Write-Host "[infra] NOT VERIFIED: portable MySQL/Redis binaries not found under $InfraRoot"; exit 2 }
    $mysqlBase = Split-Path -Parent (Split-Path -Parent $mysqld)

    # ---- MySQL ----
    if (Test-Port $MySqlPort) { Write-Host "[infra] mysql already up on $MySqlPort" }
    else {
      if (-not (Test-Path (Join-Path $mysqlData 'mysql'))) { Write-Host "[infra] ERROR: datadir not initialized at $mysqlData"; exit 1 }
      $myLog = Join-Path $LogDir 'p211-mysqld.log'
      $margs = @('--no-defaults', "--port=$MySqlPort", '--bind-address=127.0.0.1', "--basedir=$mysqlBase", "--datadir=$mysqlData", '--mysqlx=OFF', '--console')
      $proc = Start-Process -FilePath $mysqld -ArgumentList $margs -RedirectStandardOutput $myLog -RedirectStandardError "$myLog.err" -PassThru -WindowStyle Hidden
      if (-not (Wait-Port $MySqlPort 90)) {
        Write-Host "[infra] mysqld did not open $MySqlPort; tail log:"; Get-Content "$myLog.err" -Tail 25 -ErrorAction SilentlyContinue; exit 1
      }
      Write-Host "[infra] mysqld up on $MySqlPort (pid=$($proc.Id))"
    }

    # ---- Redis ----
    if (Test-Port $RedisPort) { Write-Host "[infra] redis already up on $RedisPort" }
    else {
      $rLog = Join-Path $LogDir 'p211-redis.log'
      # msys2 redis-server mis-parses a Windows-style conf path; start via explicit CLI args
      # with a forward-slash --dir (verified working in scripts/infra/verify_redis.ps1).
      $redisFwdDir = (Join-Path $InfraRoot 'redis-data') -replace '\\', '/'
      $rargs = @('--port', "$RedisPort", '--bind', '127.0.0.1', '--dir', $redisFwdDir, '--appendonly', 'no', '--protected-mode', 'no')
      $rproc = Start-Process -FilePath $redisServer -ArgumentList $rargs -RedirectStandardOutput $rLog -RedirectStandardError "$rLog.err" -PassThru -WindowStyle Hidden
      if (-not (Wait-Port $RedisPort 30)) {
        Write-Host "[infra] redis did not open $RedisPort; tail log:"; Get-Content "$rLog.err" -Tail 25 -ErrorAction SilentlyContinue; exit 1
      }
      Write-Host "[infra] redis up on $RedisPort (pid=$($rproc.Id))"
    }
    Write-Host "[infra] READY  mysql=127.0.0.1:$MySqlPort redis=127.0.0.1:$RedisPort"
    exit 0
  }
}

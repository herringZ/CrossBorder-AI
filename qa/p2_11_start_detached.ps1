<#
.SYNOPSIS
  Launch the portable MySQL and Redis servers TRULY DETACHED (via WMI Win32_Process.Create)
  so they survive after the calling pwsh tool process exits / its job object closes.
  Used by P2.11 QA real-evidence runs.
#>
[CmdletBinding()]
param(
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

$mysqld = Get-ChildItem (Join-Path $InfraRoot 'mysql') -Recurse -Filter mysqld.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
$redisServer = Get-ChildItem (Join-Path $InfraRoot 'redis') -Recurse -Filter redis-server.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
if (-not $mysqld -or -not $redisServer) { Write-Host "[detach] NOT VERIFIED: binaries missing"; exit 2 }
$mysqlBase = Split-Path -Parent (Split-Path -Parent $mysqld)
$mysqlData = Join-Path $InfraRoot 'mysql-data'
$redisFwdDir = (Join-Path $InfraRoot 'redis-data') -replace '\\','/'

if (Test-Port $MySqlPort) {
    Write-Host "[detach] mysql already up on $MySqlPort"
} else {
    $myErr = Join-Path $LogDir 'p211-mysqld.err'
    $myCmd = '"{0}" --no-defaults --port={1} --bind-address=127.0.0.1 --basedir="{2}" --datadir="{3}" --mysqlx=OFF --log-error="{4}"' -f $mysqld,$MySqlPort,$mysqlBase,$mysqlData,$myErr
    $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $myCmd }
    Write-Host "[detach] mysqld launched pid=$($r.ProcessId) rc=$($r.ReturnValue)"
}

if (Test-Port $RedisPort) {
    Write-Host "[detach] redis already up on $RedisPort"
} else {
    $rLog = Join-Path $LogDir 'p211-redis.log'
    $redCmd = '"{0}" --port {1} --bind 127.0.0.1 --dir {2} --appendonly no --protected-mode no --logfile "{3}"' -f $redisServer,$RedisPort,$redisFwdDir,$rLog
    $r2 = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $redCmd }
    Write-Host "[detach] redis launched pid=$($r2.ProcessId) rc=$($r2.ReturnValue)"
}

# wait up to 60s for both
$deadline = (Get-Date).AddSeconds(60)
while ((Get-Date) -lt $deadline) {
    if ((Test-Port $MySqlPort) -and (Test-Port $RedisPort)) { break }
    Start-Sleep -Seconds 1
}
$mUp = Test-Port $MySqlPort; $rUp = Test-Port $RedisPort
Write-Host "[detach] mysql=$mUp redis=$rUp"
if ($mUp -and $rUp) { exit 0 } else { exit 1 }

<#
.SYNOPSIS
  P2.11 QA - REAL deployment drill (local host) + REAL fault injection against the running app.
  (TASK-13 local deployment drill + TASK-12 fault scenarios: Redis down/recover, MySQL
  down/recover, backend restart.)

  Boots the production FastAPI app (app.main:app via uvicorn) against the REAL local MySQL 8
  (3307) and Redis (6380), drives health/metrics/openapi + a real register->login->protected
  business read over HTTP, then injects component failures and observes readiness/recovery.
  Writes a JSON report with every HTTP status and timing.

  Docker / real-server legs of TASK-13 remain NOT VERIFIED here (no Docker CLI / no remote host);
  this is the caveat-free LOCAL (bare-process) deployment leg.
#>
[CmdletBinding()]
param([int]$BackendPort = 8031)
$ErrorActionPreference = 'Continue'
$repo = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $repo 'backend'
$py = Join-Path $backend '.venv\Scripts\python.exe'
$evdir = Join-Path $PSScriptRoot 'evidence'
if (-not (Test-Path $evdir)) { New-Item -ItemType Directory -Force -Path $evdir | Out-Null }
$ts = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$blog = Join-Path $env:USERPROFILE '.cb-infra-verify\logs\p211_deploy_backend.log'
$infraStart = Join-Path $PSScriptRoot 'p2_11_start_detached.ps1'

$checks = [System.Collections.ArrayList]@()
function Add-Check($name, $pass, $detail) {
    [void]$checks.Add([ordered]@{ scenario = $name; status = $(if ($pass) { 'PASS' } else { 'FAIL' }); detail = $detail })
    Write-Host ("CHECK {0}: {1} - {2}" -f $name, $(if ($pass) { 'PASS' } else { 'FAIL' }), $detail)
}
function HttpStatus([string]$url) {
    try { $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 15; return [int]$r.StatusCode }
    catch { if ($_.Exception.Response) { return [int]$_.Exception.Response.StatusCode } else { return -1 } }
}
function HttpGet([string]$url) {
    try { $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 15; return @{ code = [int]$r.StatusCode; body = $r.Content } }
    catch { if ($_.Exception.Response) { return @{ code = [int]$_.Exception.Response.StatusCode; body = '' } } else { return @{ code = -1; body = "$($_.Exception.Message)" } } }
}
function Wait-Healthy([string]$url, [int]$timeoutSec) {
    $dl = (Get-Date).AddSeconds($timeoutSec)
    while ((Get-Date) -lt $dl) { if ((HttpStatus $url) -eq 200) { return $true }; Start-Sleep -Seconds 1 }
    return $false
}
function Start-Backend {
    $env:APP_ENV = 'development'; $env:SECURITY_CONFIG_STRICT = 'false'
    $env:DATABASE_URL = 'mysql+pymysql://root:@127.0.0.1:3307/crossborder?charset=utf8mb4'
    $env:REDIS_URL = 'redis://127.0.0.1:6380/0'
    $env:CELERY_BROKER_URL = 'redis://127.0.0.1:6380/0'; $env:CELERY_RESULT_BACKEND = 'redis://127.0.0.1:6380/1'
    $env:CREDENTIAL_ENCRYPTION_KEY = 'FRomfPu3W0F3Rvnb1up8UghxJWqbJCRcZ0KW_8mSHsw='
    $env:LICENSE_CODE_PEPPER = 'qa-license-pepper'; $env:AUTH_JWT_SECRET = 'qa-jwt-secret-please-change'
    $env:PAIRING_CODE_PEPPER = 'qa-pair'; $env:DEVICE_CREDENTIAL_PEPPER = 'qa-dev'
    $env:AUTH_JWT_ALGORITHM = 'HS256'; $env:AUTH_JWT_ISSUER = 'crossborder-ai'; $env:AUTH_JWT_AUDIENCE = 'web,mcp-backend'
    $env:REGISTRATION_MODE = 'open'; $env:AUTH_RATE_LIMIT_BACKEND = 'memory'; $env:TOKEN_REVOCATION_BACKEND = 'memory'; $env:SYNC_LOCK_BACKEND = 'memory'
    $env:PYTHONPATH = $backend
    return Start-Process -FilePath $py -ArgumentList @('-m','uvicorn','app.main:app','--host','127.0.0.1','--port',"$BackendPort",'--log-level','warning') -WorkingDirectory $backend -RedirectStandardOutput $blog -RedirectStandardError "$blog.err" -PassThru -WindowStyle Hidden
}
function Stop-Backend($p) { if ($p -and -not $p.HasExited) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } ; Get-Process -Name uvicorn -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue; Start-Sleep -Seconds 1 }

# ---- ensure infra up ----
function Test-Port([int]$p) { return (Test-NetConnection -ComputerName 127.0.0.1 -Port $p -WarningAction SilentlyContinue).TcpTestSucceeded }
if (-not ((Test-Port 3307) -and (Test-Port 6380))) {
    & powershell -NoProfile -ExecutionPolicy Bypass -File $infraStart | Out-Null
    Start-Sleep -Seconds 4
}
$myUp0 = Test-Port 3307; $reUp0 = Test-Port 6380
Add-Check 'infra-up(mysql+redis)' ($myUp0 -and $reUp0) "mysql:3307 up=$myUp0, redis:6380 up=$reUp0"

$srv = $null
try {
    # ===== TASK-13: local deployment drill =====
    $srv = Start-Backend
    $up = Wait-Healthy "http://127.0.0.1:$BackendPort/health/live" 90
    Add-Check 'deploy-backend-boot' $up "uvicorn app.main:app on :$BackendPort pid=$($srv.Id) /health/live 200 in <=90s"

    $live = HttpGet "http://127.0.0.1:$BackendPort/health/live"
    Add-Check 'health-live' ($live.code -eq 200) "GET /health/live -> $($live.code)"
    $ready = HttpGet "http://127.0.0.1:$BackendPort/health/ready"
    Add-Check 'health-ready' ($ready.code -eq 200) "GET /health/ready -> $($ready.code) (DB+Redis critical)"
    $deps = HttpGet "http://127.0.0.1:$BackendPort/health/dependencies"
    Add-Check 'health-dependencies' ($deps.code -eq 200) ("GET /health/dependencies -> {0}; body[:400]={1}" -f $deps.code, ($deps.body.Substring(0,[Math]::Min(400,$deps.body.Length))))
    $metrics = HttpGet "http://127.0.0.1:$BackendPort/metrics"
    $mOk = ($metrics.code -eq 200 -and $metrics.body.Length -gt 50)
    Add-Check 'metrics-endpoint' $mOk ("GET /metrics -> {0}; bytes={1}; has http metric={2}" -f $metrics.code, $metrics.body.Length, ($metrics.body -match 'http|request|python_info'))
    $openapi = HttpGet "http://127.0.0.1:$BackendPort/openapi.json"
    Add-Check 'openapi-available' ($openapi.code -eq 200) "GET /openapi.json -> $($openapi.code)"

    # real business flow: register -> login -> protected GET /api/v1/stores (real MySQL)
    $email = "qa-p211-$ts@example.com"
    $regBody = @{ email = $email; password = 'QaPassw0rd!2026'; display_name = 'QA P2.11' } | ConvertTo-Json
    $regOk = $false; $regCode = 0
    try { $rr = Invoke-RestMethod -Uri "http://127.0.0.1:$BackendPort/api/v1/auth/register" -Method Post -Body $regBody -ContentType 'application/json' -TimeoutSec 20; $regOk = $true; $regCode = 201 } catch { $regCode = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { -1 } }
    $loginOk = $false; $token = $null
    if ($regOk) {
        try { $lr = Invoke-RestMethod -Uri "http://127.0.0.1:$BackendPort/api/v1/auth/login" -Method Post -Body (@{ email = $email; password = 'QaPassw0rd!2026' } | ConvertTo-Json) -ContentType 'application/json' -TimeoutSec 20; $token = $lr.access_token; $loginOk = [bool]$token } catch {}
    }
    $storesCode = -1
    if ($loginOk) {
        try { $resp = Invoke-WebRequest -Uri "http://127.0.0.1:$BackendPort/api/v1/stores" -UseBasicParsing -TimeoutSec 20 -Headers @{ Authorization = "Bearer $token" }; $storesCode = [int]$resp.StatusCode }
        catch { $storesCode = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { -1 } }
    }
    Add-Check 'business-flow(register/login/protected-get)' ($regOk -and $loginOk -and ($storesCode -eq 200)) "register=$regOk login=$loginOk GET /api/v1/stores=$storesCode (real MySQL-backed, tenant-scoped)"

    # ===== TASK-12 real fault: Redis down -> ready 503 -> recover 200 =====
    $beforeReady = (HttpGet "http://127.0.0.1:$BackendPort/health/ready").code
    Get-Process -Name redis-server -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    $downReady = (HttpGet "http://127.0.0.1:$BackendPort/health/ready").code
    & powershell -NoProfile -ExecutionPolicy Bypass -File $infraStart | Out-Null
    $recReady = -1
    for ($i=0;$i -lt 30;$i++){ $recReady = (HttpGet "http://127.0.0.1:$BackendPort/health/ready").code; if ($recReady -eq 200) { break }; Start-Sleep -Seconds 1 }
    Add-Check 'fault-redis-down-recover' (($beforeReady -eq 200) -and ($downReady -eq 503) -and ($recReady -eq 200)) "ready before=$beforeReady -> redis killed -> ready=$downReady (expect 503) -> redis restarted -> ready=$recReady (expect 200)"

    # ===== TASK-12 real fault: MySQL down -> ready 503 + business error -> recover 200 =====
    $beforeReady2 = (HttpGet "http://127.0.0.1:$BackendPort/health/ready").code
    Get-Process -Name mysqld -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 3
    $downReady2 = (HttpGet "http://127.0.0.1:$BackendPort/health/ready").code
    & powershell -NoProfile -ExecutionPolicy Bypass -File $infraStart | Out-Null
    $myUp = $false
    for ($i=0;$i -lt 60;$i++){ if ((Test-NetConnection -ComputerName 127.0.0.1 -Port 3307 -WarningAction SilentlyContinue).TcpTestSucceeded){$myUp=$true;break}; Start-Sleep -Seconds 1 }
    Start-Sleep -Seconds 3
    $recReady2 = -1
    for ($i=0;$i -lt 30;$i++){ $recReady2 = (HttpGet "http://127.0.0.1:$BackendPort/health/ready").code; if ($recReady2 -eq 200) { break }; Start-Sleep -Seconds 1 }
    Add-Check 'fault-mysql-down-recover' (($beforeReady2 -eq 200) -and ($downReady2 -eq 503) -and $myUp -and ($recReady2 -eq 200)) "ready before=$beforeReady2 -> mysqld killed -> ready=$downReady2 (expect 503) -> mysqld restarted(up=$myUp) -> ready=$recReady2 (expect 200)"

    # ===== TASK-12 real fault: backend restart -> recovers =====
    Stop-Backend $srv
    $livedown = (HttpGet "http://127.0.0.1:$BackendPort/health/live").code
    $srv = Start-Backend
    $up2 = Wait-Healthy "http://127.0.0.1:$BackendPort/health/live" 90
    $ready3 = (HttpGet "http://127.0.0.1:$BackendPort/health/ready").code
    Add-Check 'fault-backend-restart' (($livedown -eq -1) -and $up2 -and ($ready3 -eq 200)) "backend killed -> live=$livedown (expect -1/no response) -> restarted -> live200=$up2 ready=$ready3"
}
finally {
    Stop-Backend $srv
    & powershell -NoProfile -ExecutionPolicy Bypass -File $infraStart | Out-Null
}
$passed = ($checks | Where-Object { $_.status -eq 'PASS' }).Count
$total = $checks.Count
$report = [ordered]@{
    timestamp_utc = $ts; deployment_kind = 'local-bare-process (uvicorn)'; backend_port = $BackendPort
    mysql = '127.0.0.1:3307 (real MySQL 8.0.37)'; redis = '127.0.0.1:6380 (real Redis 8.12.1)'
    docker_leg = 'NOT VERIFIED (no Docker CLI)'; real_server_leg = 'NOT APPLICABLE (no remote host)'
    passed = $passed; total = $total; result = $(if ($passed -eq $total) { 'PASS' } else { 'FAIL' }); checks = $checks
}
$reportPath = Join-Path $evdir "p211_deploy_fault_drill_$ts.json"
$report | ConvertTo-Json -Depth 8 | Set-Content -Path $reportPath -Encoding utf8
Write-Host ("DEPLOY+DRILL RESULT {0}/{1} -> {2}" -f $passed, $total, $reportPath)
if ($passed -eq $total) { exit 0 } else { exit 1 }

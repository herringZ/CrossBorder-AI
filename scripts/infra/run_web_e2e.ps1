<#
.SYNOPSIS
  Launch a REAL backend + REAL built frontend for a browser E2E (P2.9 TASK-09).

  - Backend: the production FastAPI app (``app.main:app``) via uvicorn on -BackendPort, wired to
    the REAL MySQL 8 (migrator DSN on 3307) and REAL Redis (6380). REGISTRATION_MODE=open so the
    UI can self-register a personal org (no invite needed) for the E2E.
  - Frontend: the REAL built SPA (frontend/dist) served by web_e2e_proxy.py which also proxies
    ``/api`` to the backend, so the browser exercises the production bundle + production backend.

  Pre-req: MySQL 3307 + Redis 6380 already running (see verify_p2.9_sync_reliability.ps1).
  This script starts backend + proxy and LEAVES them running; run -Stop to tear down.

.PARAMETER Stop  Stop previously started backend/proxy (via recorded pid file).
#>
[CmdletBinding()]
param([int]$BackendPort = 8020, [int]$ProxyPort = 5188, [switch]$Stop)
$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot 'lib_infra.ps1')

$root = Get-InfraRoot
$logDir = Get-LogDir
$repo = Get-RepoRoot
$backend = Join-Path $repo 'backend'
$dist = Join-Path $repo 'frontend\dist'
$pidFile = Join-Path $logDir 'web_e2e_pids.json'
$py = Join-Path $root 'py312\Scripts\python.exe'
if (-not (Test-Path $py)) { $py = Join-Path $backend '.venv\Scripts\python.exe' }

if ($Stop) {
    if (Test-Path $pidFile) {
        $pids = Get-Content $pidFile -Raw | ConvertFrom-Json
        foreach ($p in @($pids.backend, $pids.proxy)) { if ($p) { Stop-Process -Id $p -Force -ErrorAction SilentlyContinue } }
        Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
        Write-Host "[web_e2e] stopped backend/proxy"
    } else { Write-Host "[web_e2e] no pid file; nothing to stop" }
    return
}

if (-not (Test-TcpPort '127.0.0.1' 3307)) { Write-Host "[web_e2e] MySQL 3307 not up (run verify_p2.9_sync_reliability.ps1 first)"; exit 2 }
if (-not (Test-TcpPort '127.0.0.1' 6380)) { Write-Host "[web_e2e] WARN: Redis 6380 not up; backend uses memory rate-limit/revocation backends for this E2E" }
if (-not (Test-Path (Join-Path $dist 'index.html'))) { Write-Host "[web_e2e] frontend/dist missing; build frontend first"; exit 2 }

# --- backend env (dev-only throwaway secrets; NEVER real) ---
$env:APP_ENV = 'development'
$env:DATABASE_URL = "mysql+pymysql://crossborder_migrator:migpass@127.0.0.1:3307/crossborder?charset=utf8mb4"
$env:REDIS_URL = "redis://127.0.0.1:6380/0"
$env:CELERY_BROKER_URL = "redis://127.0.0.1:6380/0"
$env:CELERY_RESULT_BACKEND = "redis://127.0.0.1:6380/1"
$env:CREDENTIAL_ENCRYPTION_KEY = 'FRomfPu3W0F3Rvnb1up8UghxJWqbJCRcZ0KW_8mSHsw='
$env:LICENSE_CODE_PEPPER = 'web-e2e-license-pepper'
$env:AUTH_JWT_SECRET = 'web-e2e-jwt-secret-do-not-use'
$env:PAIRING_CODE_PEPPER = 'web-e2e-pairing-pepper'
$env:DEVICE_CREDENTIAL_PEPPER = 'web-e2e-device-pepper'
$env:AUTH_JWT_ALGORITHM = 'HS256'
$env:AUTH_JWT_ISSUER = 'crossborder-ai'
$env:AUTH_JWT_AUDIENCE = 'web,mcp-backend'
$env:SECURITY_CONFIG_STRICT = 'false'
$env:REGISTRATION_MODE = 'open'
$env:SHOPEE_CLIENT_MODE = 'mock'
$env:AUTH_RATE_LIMIT_BACKEND = 'memory'
$env:TOKEN_REVOCATION_BACKEND = 'memory'
$env:SYNC_LOCK_BACKEND = 'memory'
$env:PYTHONPATH = $backend

$backendLog = Join-Path $logDir 'web_e2e_backend.log'
$proxyLog = Join-Path $logDir 'web_e2e_proxy.log'
Write-Host "[web_e2e] starting backend uvicorn app.main:app on $BackendPort"
$bp = Start-Process -FilePath $py -ArgumentList @('-m','uvicorn','app.main:app','--host','127.0.0.1','--port',"$BackendPort",'--log-level','info') -WorkingDirectory $backend -RedirectStandardOutput $backendLog -RedirectStandardError "$backendLog.err" -PassThru -WindowStyle Hidden

$healthy = $false
for ($i = 0; $i -lt 60; $i++) {
    try { $r = Invoke-WebRequest -Uri "http://127.0.0.1:$BackendPort/health/live" -UseBasicParsing -TimeoutSec 3; if ($r.StatusCode -eq 200) { $healthy = $true; break } } catch {}
    Start-Sleep -Seconds 2
}
if (-not $healthy) {
    Write-Host "[web_e2e] backend did not become healthy; tail:"
    Get-Content "$backendLog.err" -Tail 40 -ErrorAction SilentlyContinue
    if ($bp -and -not $bp.HasExited) { Stop-Process -Id $bp.Id -Force -ErrorAction SilentlyContinue }
    exit 1
}
Write-Host "[web_e2e] backend healthy (/health/live 200)"

Write-Host "[web_e2e] starting frontend proxy on $ProxyPort -> $BackendPort"
$pp = Start-Process -FilePath $py -ArgumentList @((Join-Path $PSScriptRoot 'probes\web_e2e_proxy.py'),'--port',"$ProxyPort",'--backend',"http://127.0.0.1:$BackendPort",'--dist',$dist) -RedirectStandardOutput $proxyLog -RedirectStandardError "$proxyLog.err" -PassThru -WindowStyle Hidden
$ready = $false
for ($i = 0; $i -lt 30; $i++) { if (Test-TcpPort '127.0.0.1' $ProxyPort) { $ready = $true; break }; Start-Sleep -Seconds 1 }
if (-not $ready) { Write-Host "[web_e2e] proxy did not start"; Get-Content "$proxyLog.err" -Tail 20 -ErrorAction SilentlyContinue; exit 1 }

@{ backend = $bp.Id; proxy = $pp.Id } | ConvertTo-Json | Set-Content $pidFile -Encoding utf8
Write-Host "[web_e2e] READY: open http://127.0.0.1:$ProxyPort  (backend :$BackendPort). Teardown: -Stop"
exit 0

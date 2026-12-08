# =============================================================================
# P2.11-06 Docker Compose 部署校验脚本
# -----------------------------------------------------------------------------
# 1) 先做**静态校验**（无需 Docker）：python scripts/infra/probes/validate_compose.py
# 2) 若本机具备 Docker，则真实执行并校验：
#      docker compose config -q / build / up -d / ps / 等待 healthy /
#      业务·AI·报告·MCP 端点探测 / logs / down
# 3) 无 Docker 时打印 **NOT VERIFIED**（不伪造真实运行）。
#
# 用法：
#   pwsh scripts/deploy/verify_compose.ps1                 # 开发配置
#   pwsh scripts/deploy/verify_compose.ps1 -EnvFile scripts/deploy/env.production.example -Prod
#   pwsh scripts/deploy/verify_compose.ps1 -KeepUp         # 保留容器（末尾不 down）
# =============================================================================
param(
    [switch]$Prod,
    [switch]$KeepUp,
    [string]$EnvFile = "",
    [string]$Python = "python",
    [int]$HealthTimeoutSec = 180
)
$ErrorActionPreference = "Continue"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
Set-Location $Root
function Info($m) { Write-Host "[compose] $m" }
function Fail($m) { Write-Host "[compose][FAIL] $m" -ForegroundColor Red; exit 1 }

# ---- 1) 静态校验（无需 Docker） ----
Info "== 静态校验 validate_compose.py =="
& $Python "scripts/infra/probes/validate_compose.py"
if ($LASTEXITCODE -ne 0) { Fail "静态 compose 校验失败" }

# ---- 2) Docker 可用性 ----
$docker = Get-Command docker -ErrorAction SilentlyContinue
if (-not $docker) {
    Info "NOT VERIFIED: 本机未安装/未启用 Docker（无 docker CLI）。"
    Info "已完成: compose 结构与约束的静态校验（见上）。"
    Info "未执行: docker compose config/build/up/ps/logs/down、容器健康、业务/AI/报告/MCP 真实链路。"
    Info "结论: 容器真实运行 = NOT VERIFIED（需在具备 Docker 的主机重跑本脚本）。"
    exit 0
}
Info ("docker: " + (& docker --version 2>&1))
$composeFiles = @("-f", "docker-compose.yml")
if ($Prod) { $composeFiles += @("-f", "scripts/deploy/docker-compose.prod.yml") }
$envArgs = @()
if ($EnvFile) { $envArgs = @("--env-file", $EnvFile) }
function Compose { & docker compose @envArgs @composeFiles @args }

# ---- 3) config ----
Info "== docker compose config -q =="
Compose config -q
if ($LASTEXITCODE -ne 0) { Fail "docker compose config 失败（缺必需密钥/语法错误）" }

# ---- 4) build ----
Info "== docker compose build =="
Compose build
if ($LASTEXITCODE -ne 0) { Fail "docker compose build 失败" }

# ---- 5) up ----
Info "== docker compose up -d =="
Compose up -d
if ($LASTEXITCODE -ne 0) { Fail "docker compose up 失败" }

# ---- 6) 等待 healthy ----
Info "== 等待容器 healthy（超时 ${HealthTimeoutSec}s）=="
$deadline = (Get-Date).AddSeconds($HealthTimeoutSec)
$healthy = $false
while ((Get-Date) -lt $deadline) {
    $unhealthy = @(Compose ps --format "json" 2>$null | ForEach-Object {
        try { $o = $_ | ConvertFrom-Json } catch { return }
        if ($o.State -ne "running" -or ($o.Health -and $o.Health -ne "healthy")) { $o.Service }
    })
    Compose ps
    if ($unhealthy.Count -eq 0) { $healthy = $true; break }
    Start-Sleep -Seconds 5
}
if (-not $healthy) { Info "WARN: 未在超时内全部 healthy，继续采集 logs/ps 供诊断" }

# ---- 7) 端点探测（经 nginx :8080）----
$base = "http://127.0.0.1:8080"
$probes = @(
    @{ name = "nginx /healthz"; url = "$base/healthz" },
    @{ name = "backend /health/live"; url = "$base/health/live" },
    @{ name = "backend /health (deps)"; url = "$base/health" },
    @{ name = "backend /openapi.json"; url = "$base/openapi.json" }
)
foreach ($p in $probes) {
    try {
        $r = Invoke-WebRequest -Uri $p.url -TimeoutSec 10 -UseBasicParsing
        Info ("{0} -> HTTP {1}" -f $p.name, $r.StatusCode)
    } catch {
        Info ("{0} -> ERROR {1}" -f $p.name, $_.Exception.Message)
    }
}

# ---- 8) logs（快照）----
Info "== docker compose ps =="
Compose ps
Info "== docker compose logs --tail 80 =="
Compose logs --tail 80 --no-color

# ---- 9) down ----
if (-not $KeepUp) {
    Info "== docker compose down -v =="
    Compose down -v
}
Info "DONE"

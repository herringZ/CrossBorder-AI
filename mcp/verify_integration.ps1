# One-shot LIVE integration verification for TASK-06 (MCP / DSH 用户级身份 integration).
# Boots the REAL backend (backend venv, seeded SQLite + MockShopeeClient + identity endpoints +
# SEC-1 membership + L1 capability gating) and the REAL MCP server (mcp venv), then drives the MCP
# protocol with different device credentials to prove multi-tenant isolation, membership re-validation,
# no-permission rejection, 6 read-only tools, no-secret/PII, Mock/real distinction, AND P2.8-06 sync
# (list_sync_tasks/get_sync_task per-user org + controlled read-only trigger_sync).
# Usage:  powershell -NoProfile -ExecutionPolicy Bypass -File mcp\verify_integration.ps1
# NOTE: real Shopee / MySQL8 / Redis = NOT VERIFIED (Mock client + SQLite only).
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $here '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "mcp venv missing: $py" }
$backendPy = Join-Path (Split-Path -Parent $here) 'backend\.venv\Scripts\python.exe'
if (-not (Test-Path $backendPy)) { throw "backend venv missing: $backendPy" }
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
& $py (Join-Path $here 'tests\verify_identity_integration.py')
exit $LASTEXITCODE

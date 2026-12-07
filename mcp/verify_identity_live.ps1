# One-shot LIVE integration verification for P2.7-001 MCP user-level identity.
# Boots the REAL backend (backend venv, seeded SQLite + MockShopeeClient + identity endpoints)
# and the REAL MCP server (mcp venv), then drives the MCP protocol with DIFFERENT device
# credentials to prove multi-tenant isolation, revocation and fail-closed behavior.
# Requires BOTH virtualenvs installed:
#   mcp\.venv        (mcp==2.3.0, httpx2)
#   backend\.venv    (FastAPI/SQLAlchemy/... for the seeded backend)
# Usage:  powershell -NoProfile -ExecutionPolicy Bypass -File mcp\verify_identity_live.ps1
# NOTE: real Shopee / MySQL8 / Redis = NOT VERIFIED (Mock client + SQLite only).
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $here '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "mcp venv missing: $py (run 'python -m venv .venv; .venv\Scripts\python -m pip install -r requirements.txt')" }
$backendPy = Join-Path (Split-Path -Parent $here) 'backend\.venv\Scripts\python.exe'
if (-not (Test-Path $backendPy)) { throw "backend venv missing: $backendPy (needed for the seeded real backend harness)" }
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
& $py (Join-Path $here 'tests\verify_identity_live.py')
exit $LASTEXITCODE

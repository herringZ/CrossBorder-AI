# One-shot verification for P2.10-09 MCP AI tools (analyze_* / operation suggestions / reports).
#   - Runs the Fast CONTRACT test (Fake identity + Fake analytics/operation backend) first.
#   - Then runs the LIVE multi-process integration (REAL backend venv seeded SQLite + MockShopeeClient
#     + MockProvider, and the REAL MCP server mcp venv), driving the MCP protocol.
# Requires BOTH virtualenvs installed:
#   mcp\.venv       (mcp==2.3.0)
#   backend\.venv   (FastAPI/SQLAlchemy/... for the seeded backend)
# Usage:  powershell -NoProfile -ExecutionPolicy Bypass -File mcp\verify_ai.ps1
# NOTE: real Shopee / MySQL8 / Redis / real LLM = NOT VERIFIED (Mock client + SQLite + MockProvider).
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $here '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "mcp venv missing: $py (run 'python -m venv .venv; .venv\Scripts\python -m pip install -r requirements.txt')" }
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'

Write-Host "===== AI tools CONTRACT test (Fake) =====" -ForegroundColor Cyan
& $py (Join-Path $here 'tests\verify_ai_tools.py')
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$backendPy = Join-Path (Split-Path -Parent $here) 'backend\.venv\Scripts\python.exe'
if (-not (Test-Path $backendPy)) { throw "backend venv missing: $backendPy (needed for the seeded real backend harness)" }

Write-Host "===== AI tools LIVE integration (REAL backend + REAL MCP) =====" -ForegroundColor Cyan
& $py (Join-Path $here 'tests\verify_ai_live.py')
exit $LASTEXITCODE

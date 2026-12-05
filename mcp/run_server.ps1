# Start the CrossBorder AI Remote MCP server (T002) in the foreground.
# Usage:  pwsh -File mcp\run_server.ps1
# Env (optional): MCP_HOST, MCP_PORT, MCP_TOKEN, MCP_LOG_LEVEL
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $here '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "venv missing: run 'python -m venv .venv; .venv\Scripts\python -m pip install -r requirements.txt' in $here" }
if (-not $env:MCP_TOKEN) { $env:MCP_TOKEN = 'dev-token-123' ; Write-Host "[run_server] MCP_TOKEN not set, using dev default 'dev-token-123' (validation only)" }
if (-not $env:MCP_HOST) { $env:MCP_HOST = '127.0.0.1' }
if (-not $env:MCP_PORT) { $env:MCP_PORT = '8000' }
$env:PYTHONPATH = $here
Push-Location $here
try { & $py -m server.app } finally { Pop-Location }

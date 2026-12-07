# One-shot local verification for the Remote MCP server (T002).
# Starts the server, waits for /health, then:
#   [A] runs tests/verify_mcp.py         (HTTP auth + MCP protocol, Python SDK client)
#   [B] runs tests/dsh_client_probe.cjs   (the EXACT SDK DSH's mcp-client uses), if DSH_NODE_EXECUTABLE is set
# finally stops the server. Does NOT touch the DSH profile.
# Usage:  pwsh -File mcp\verify.ps1
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $here '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "venv missing. In $here run: python -m venv .venv; .venv\Scripts\python -m pip install -r requirements.txt" }

if (-not $env:MCP_TOKEN) { $env:MCP_TOKEN = 'dev-token-123'; Write-Host "[verify] using dev token 'dev-token-123' (validation only)" }
if (-not $env:MCP_HOST) { $env:MCP_HOST = '127.0.0.1' }
if (-not $env:MCP_PORT) { $env:MCP_PORT = '8450' }
$env:PYTHONPATH = $here
$env:MCP_URL = "http://127.0.0.1:$($env:MCP_PORT)/mcp"

$log = Join-Path $here '.server.log'
$errlog = Join-Path $here '.server.err.log'
Remove-Item -LiteralPath $log, $errlog -ErrorAction SilentlyContinue
$proc = Start-Process -FilePath $py -ArgumentList '-m', 'server.app' -WorkingDirectory $here -PassThru `
  -RedirectStandardOutput $log -RedirectStandardError $errlog -WindowStyle Hidden
Write-Host "[verify] server pid=$($proc.Id), url=$($env:MCP_URL), log=$log"

$ready = $false
for ($i = 0; $i -lt 40; $i++) {
  try {
    $code = & $py -c "import httpx2; print(httpx2.get('http://127.0.0.1:$($env:MCP_PORT)/health').status_code)" 2>$null
    if ("$code".Trim() -eq '200') { $ready = $true; break }
  } catch {}
  Start-Sleep -Milliseconds 500
}
Write-Host "[verify] health ready=$ready"

$code = 1
try {
  if (-not $ready) { Write-Host '[verify] server did not become ready:'; Get-Content $errlog -ErrorAction SilentlyContinue; exit 1 }

  Write-Host "`n===== [A] Python MCP client verification (tests/verify_mcp.py) ====="
  & $py (Join-Path $here 'tests\verify_mcp.py')
  $code = $LASTEXITCODE

  if ($code -eq 0) {
    Write-Host "`n===== [C] Read-only biz tools contract verification (tests/verify_biz_tools.py) ====="
    & $py (Join-Path $here 'tests\verify_biz_tools.py')
    if ($LASTEXITCODE -ne 0) { $code = $LASTEXITCODE }
  }

  if ($code -eq 0 -and $env:DSH_NODE_EXECUTABLE) {
    Write-Host "`n===== [B] DSH-equivalent client probe (tests/dsh_client_probe.cjs, @modelcontextprotocol/client 2.2.0) ====="
    $start = [System.Diagnostics.ProcessStartInfo]::new($env:DSH_NODE_EXECUTABLE)
    $start.UseShellExecute = $false
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $start.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    $start.Arguments = '"' + (Join-Path $here 'tests\dsh_client_probe.cjs') + '"'
    $start.Environment['ELECTRON_RUN_AS_NODE'] = '1'
    $start.Environment['DSH_INSTALL_DIR'] = $env:DSH_INSTALL_DIR
    $start.Environment['MCP_URL'] = $env:MCP_URL
    $start.Environment['MCP_TOKEN'] = $env:MCP_TOKEN
    $p = [System.Diagnostics.Process]::Start($start)
    $stderr = $p.StandardError.ReadToEndAsync()
    $stdout = $p.StandardOutput.ReadToEnd()
    $p.WaitForExit()
    [Console]::Out.Write($stdout)
    if ($stderr.Result) { Write-Host ('STDERR: ' + $stderr.Result) }
    if ($p.ExitCode -ne 0) { $code = $p.ExitCode }
  } elseif (-not $env:DSH_NODE_EXECUTABLE) {
    Write-Host "`n[verify] DSH_NODE_EXECUTABLE not set; skipping DSH-equivalent client probe (run inside a DSH shell to enable)."
  }
} finally {
  if ($proc -and -not $proc.HasExited) { Stop-Process -Id $proc.Id -Force; Write-Host "[verify] server stopped (pid=$($proc.Id))" }
}
Write-Host "[verify] exit=$code"
exit $code

# P1-007: end-to-end verification that a real DSH Agent discovers and calls system_ping
# through the MCP client, using the ISOLATED profile `p1e2e` + an overlay. The shared
# `desktop` profile is never modified and is hash-checked before/after.
# Usage:  pwsh -File mcp\e2e\run_e2e.ps1 [-Port 8000] [-Profile p1e2e] [-Token dev-token-123] [-KeepServer]
param(
  [int]$Port = 8000,
  [string]$Profile = 'p1e2e',
  [string]$Token = 'dev-token-123',
  [switch]$KeepServer
)
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$mcpRoot = Split-Path -Parent $here
$py = Join-Path $mcpRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "venv missing: create it in $mcpRoot (python -m venv .venv; .venv\Scripts\python -m pip install -r requirements.txt)" }
$overlay = Join-Path $here 'overlay.p1e2e.yml'
if (-not (Test-Path $overlay)) { throw "overlay missing: $overlay" }

# Ensure isolated profile (never desktop)
if (-not (Test-Path (Join-Path $env:USERPROFILE ".dsh\profiles\$Profile\package.json"))) {
  & (Join-Path $here 'install_e2e_profile.ps1') -Profile $Profile
}

# Load model credentials into this process env from the managed credential store, silently
# (values are never printed). The isolated profile still uses the shared $DSH_HOME store.
$credPath = Join-Path $env:USERPROFILE '.dsh\.credentials.yaml'
if (Test-Path $credPath) {
  $cred = Get-Content $credPath -Raw
  foreach ($k in 'MAGPIE_API_KEY', 'RSIAI_API_KEY') {
    $m = [regex]::Match($cred, "(?m)^\s*$k\s*:\s*(\S+)\s*$")
    if ($m.Success) { Set-Item -Path ("env:" + $k) -Value $m.Groups[1].Value }
  }
}
$env:MCP_TOKEN = $Token

# UTF-8 so the captured JSONL keeps non-ASCII agent text intact
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)

# Snapshot desktop profile files to prove they are not modified
$desktopFiles = @(
  (Join-Path $env:USERPROFILE '.dsh\profiles\desktop\cordis.patch.yml'),
  (Join-Path $env:USERPROFILE '.dsh\profiles\desktop\package.json')
)
$before = @{}
foreach ($f in $desktopFiles) { if (Test-Path $f) { $before[$f] = (Get-FileHash $f -Algorithm SHA256).Hash } }

function Test-Health {
  try { $c = & $py -c "import httpx2;print(httpx2.get('http://127.0.0.1:$Port/health').status_code)" 2>$null; return ("$c".Trim() -eq '200') } catch { return $false }
}

$srv = $null; $started = $false
try {
  if (-not (Test-Health)) {
    Write-Host "[e2e] starting local MCP server on 127.0.0.1:$Port"
    $env:PYTHONPATH = $mcpRoot; $env:MCP_HOST = '127.0.0.1'; $env:MCP_PORT = "$Port"; $env:MCP_LOG_LEVEL = 'info'
    $srv = Start-Process -FilePath $py -ArgumentList '-m', 'server.app' -WorkingDirectory $mcpRoot -PassThru `
      -RedirectStandardOutput (Join-Path $here '.mcp-server.log') -RedirectStandardError (Join-Path $here '.mcp-server.err.log') -WindowStyle Hidden
    $started = $true
    for ($i = 0; $i -lt 40 -and -not (Test-Health); $i++) { Start-Sleep -Milliseconds 500 }
    if (-not (Test-Health)) { throw "MCP server did not become healthy on port $Port" }
  } else { Write-Host "[e2e] reusing MCP server already healthy on 127.0.0.1:$Port" }

  $json = Join-Path $here 'e2e-run.jsonl'
  $err = Join-Path $here 'e2e-run.err.log'
  $task = 'Use the tool named mcp__demo__system_ping with arguments {} to check the Remote MCP server, then reply with the returned status and version.'
  Write-Host "[e2e] running isolated DSH headless agent (profile=$Profile, overlay=$overlay)"
  # Run dsh through cmd.exe OS-level redirection so raw UTF-8 bytes from the Node CLI land in
  # the log unchanged (PowerShell's native-output decoding would otherwise mangle CJK).
  $dsh = (Get-Command dsh).Source
  $inner = '""' + $dsh + '" --profile ' + $Profile + ' --patch "' + $overlay +
    '" --permission-mode danger-full-access --approval-policy never --json "' + $task +
    '" > "' + $json + '" 2> "' + $err + '""'
  $psi = [System.Diagnostics.ProcessStartInfo]::new($env:ComSpec)
  $psi.Arguments = '/c ' + $inner
  $psi.UseShellExecute = $false
  $psi.CreateNoWindow = $true
  $p = [System.Diagnostics.Process]::Start($psi)
  $p.WaitForExit()
  $code = $p.ExitCode

  $hasCall = $false; $hasResult = $false; $sessionId = $null
  foreach ($ln in Get-Content $json -Encoding utf8) {
    try { $o = $ln | ConvertFrom-Json } catch { continue }
    if ($o.type -eq 'session') { $sessionId = $o.sessionId }
    if ($o.type -eq 'tool_call' -and $o.tool -eq 'mcp__demo__system_ping') { $hasCall = $true }
    if ($o.type -eq 'tool_result' -and $o.status -eq 'completed' -and ($o.result -match '"status":\s*"ok"')) { $hasResult = $true }
  }
  Write-Host "[e2e] session=$sessionId tool_call=$hasCall tool_result_ok=$hasResult dsh_exit=$code"
  if (-not ($hasCall -and $hasResult)) { Write-Host '[e2e] EVIDENCE INCOMPLETE'; $code = 1 }
} finally {
  # desktop integrity check
  $unchanged = $true
  foreach ($f in $desktopFiles) { if ((Test-Path $f) -and $before.ContainsKey($f)) { if ((Get-FileHash $f -Algorithm SHA256).Hash -ne $before[$f]) { $unchanged = $false; Write-Host "[e2e] WARNING desktop file changed: $f" } } }
  Write-Host "[e2e] desktop profile unchanged: $unchanged"
  if (-not $unchanged) { $code = 1 }
  if ($started -and -not $KeepServer -and $srv -and -not $srv.HasExited) { Stop-Process -Id $srv.Id -Force; Write-Host "[e2e] stopped MCP server pid=$($srv.Id)" }
}
Write-Host "[e2e] exit=$code"
exit $code

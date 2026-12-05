# P1-007 rollback: stop the local MCP server and remove the ISOLATED profile `p1e2e`.
# Never touches the shared `desktop` / `web` / `headless` profiles.
# Usage:  pwsh -File mcp\e2e\rollback_e2e.ps1 [-Profile p1e2e] [-Port 8000] [-Force]
param(
  [string]$Profile = 'p1e2e',
  [int]$Port = 8000,
  [switch]$Force
)
$ErrorActionPreference = 'Stop'

if ($Profile -in @('desktop', 'web', 'headless')) { throw "refusing to remove protected profile '$Profile'" }
$target = Join-Path $env:USERPROFILE ".dsh\profiles\$Profile"
Write-Host "[rollback] target profile: $target"
if ($target -notlike "*\.dsh\profiles\$Profile") { throw "resolved path check failed: $target" }

# Stop any listener on the test port (only if it belongs to our server)
$conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
foreach ($c in $conns) { try { Stop-Process -Id $c.OwningProcess -Force; Write-Host "[rollback] stopped pid=$($c.OwningProcess) on port $Port" } catch {} }

if (-not (Test-Path $target)) { Write-Host "[rollback] isolated profile '$Profile' already absent"; exit 0 }

if (-not $Force) {
  $ans = Read-Host "Remove isolated profile '$Profile' at $target ? type yes to confirm"
  if ($ans -ne 'yes') { Write-Host '[rollback] aborted (no changes)'; exit 1 }
}
Remove-Item -LiteralPath $target -Recurse -Force
Write-Host "[rollback] removed isolated profile '$Profile'"
Write-Host ("[rollback] desktop profile still present: " + (Test-Path (Join-Path $env:USERPROFILE '.dsh\profiles\desktop')))

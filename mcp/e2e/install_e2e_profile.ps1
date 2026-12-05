# P1-007: create the ISOLATED DSH profile `p1e2e` used for MCP end-to-end verification.
# It is a fresh copy of the shipped `headless` profile template; the shared `desktop`
# profile is NEVER read for writes or modified.
# Usage:  pwsh -File mcp\e2e\install_e2e_profile.ps1 [-Profile p1e2e]
param([string]$Profile = 'p1e2e')
$ErrorActionPreference = 'Stop'

if ($Profile -in @('desktop', 'web', 'headless')) {
  throw "refusing to (re)create protected profile '$Profile'; choose an isolated name"
}
$dir = Join-Path $env:USERPROFILE ".dsh\profiles\$Profile"
if (Test-Path (Join-Path $dir 'package.json')) {
  Write-Host "[install] isolated profile '$Profile' already exists at $dir"
  exit 0
}

Write-Host "[install] creating isolated profile '$Profile' from shipped 'headless' template (desktop untouched)"
& dsh --profile $Profile --from-default-profile headless --dump-config *> $null
if (-not (Test-Path (Join-Path $dir 'package.json'))) { throw "failed to create profile '$Profile'" }

$overlay = Join-Path $PSScriptRoot 'overlay.p1e2e.yml'
Write-Host "[install] OK: $dir"
Write-Host "[install] overlay that will be applied at run time: $overlay"
Write-Host "[install] next: pwsh -File `"$PSScriptRoot\run_e2e.ps1`""

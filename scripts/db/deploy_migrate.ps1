<#
.SYNOPSIS
  TASK-09 deploy-time migration wrapper (Windows). Thin pass-through to
  deploy_migrate.py: static tree check -> optional pre-backup verify -> advisory
  lock -> alembic upgrade head -> post-verify. Forward args, e.g.:
    pwsh deploy_migrate.ps1 --require-backup --backup-manifest D:\backups\x.manifest.json --json
    pwsh deploy_migrate.ps1 --dry-run
#>
[CmdletBinding()]
param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Args)
$ErrorActionPreference = 'Stop'
$scriptDir = $PSScriptRoot
$repoRoot = (Resolve-Path (Join-Path $scriptDir '..\..')).Path
$cands = @()
if ($env:CB_PYTHON) { $cands += $env:CB_PYTHON }
$cands += @((Join-Path $repoRoot '.venv312\Scripts\python.exe'), (Join-Path $repoRoot 'backend\.venv\Scripts\python.exe'))
$py = $null
foreach ($c in $cands) { if ($c -and (Test-Path $c)) { $py = $c; break } }
if (-not $py) { $py = (Get-Command python).Source }
& $py (Join-Path $scriptDir 'deploy_migrate.py') @Args
exit $LASTEXITCODE

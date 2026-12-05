# QA one-shot runner (Stage 0 / T008)
# Runs: backend pytest -> QA pytest -> platform signature -> docker compose static check.
# Prereq: backend/requirements-dev.txt installed (pytest/httpx/fastapi ...).
# Usage: powershell -File qa\run_qa.ps1   (or: & .\qa\run_qa.ps1)
$ErrorActionPreference = 'Continue'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = Split-Path -Parent $here
Set-Location $repo

$script:fail = 0
function Step($name, [scriptblock]$body) {
  Write-Host ""
  Write-Host "===== $name ====="
  & $body
  if ($LASTEXITCODE -ne 0) {
    Write-Host "[FAIL] $name (exit=$LASTEXITCODE)"
    $script:fail = 1
  } else {
    Write-Host "[OK] $name"
  }
}

Step 'Backend pytest (backend/tests)' {
  Push-Location (Join-Path $repo 'backend')
  try { python -m pytest } finally { Pop-Location }
}

Step 'QA pytest (qa/)' { python -m pytest qa -v }

Step 'Platform signature unittest' { python platform/mock/test_shopee_sign.py }
Step 'Platform signature self_test (MOCK)' { python platform/mock/self_test.py }

Step 'Platform OAuth security tests (P1-006)' { python -m pytest platform/crossborder_oauth/tests -q }

if (Get-Command docker -ErrorAction SilentlyContinue) {
  Step 'Docker compose config' { docker compose -f docker-compose.yml config --quiet }
} else {
  Write-Host ""
  Write-Host "[docker] CLI not found; skip compose static check"
}

Write-Host ""
Write-Host "================================="
if ($script:fail -eq 0) { Write-Host "QA RESULT: ALL PASS"; exit 0 }
else { Write-Host "QA RESULT: FAILURES PRESENT"; exit 1 }

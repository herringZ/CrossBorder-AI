# CrossBorder AI - DSH MCP health check (P2.7-001).
#
# Checks:
#   1) MCP server alive:      GET {McpBaseUrl}/health          -> 200 {"status":"ok"}
#   2) Backend alive:         GET {BackendUrl}/health/live     -> 2xx
#   3) Device credential ok:  GET {BackendUrl}/api/v1/identity/me
#                             with Authorization: Device <device_credential>
#                             -> shows user / active_org / orgs (if paired)
#
# Usage:
#     pwsh -File dsh\health-check.ps1
#     pwsh -File dsh\health-check.ps1 -McpBaseUrl http://127.0.0.1:8000 -BackendUrl http://127.0.0.1:8001
param(
    [string]$McpBaseUrl = 'http://127.0.0.1:8000',
    [string]$BackendUrl = 'http://127.0.0.1:8001',
    [string]$DeviceCredentialFile = (Join-Path $env:USERPROFILE '.crossborder\device-credential')
)
$ErrorActionPreference = 'Stop'
$McpBaseUrl = $McpBaseUrl.TrimEnd('/')
$BackendUrl = $BackendUrl.TrimEnd('/')
$script:failed = $false

function Check($label, [scriptblock]$action) {
    try {
        & $action
        Write-Host "PASS  $label"
    } catch {
        Write-Host "FAIL  $label  | $($_.Exception.Message)"
        $script:failed = $true
    }
}

Check "MCP /health reachable" {
    $h = Invoke-RestMethod -Method Get -Uri "$McpBaseUrl/health" -TimeoutSec 10
    if ($h.status -ne 'ok') { throw "unexpected health: $($h | ConvertTo-Json -Compress)" }
    Write-Host "      -> status=$($h.status) identity=$($h.identity)"
}

Check "Backend /health/live reachable" {
    $r = Invoke-WebRequest -Method Get -Uri "$BackendUrl/health/live" -TimeoutSec 10 -UseBasicParsing
    if ($r.StatusCode -ge 400) { throw "HTTP $($r.StatusCode)" }
    Write-Host "      -> HTTP $($r.StatusCode)"
}

if (Test-Path $DeviceCredentialFile) {
    Check "Device credential valid (backend /identity/me)" {
        $cred = (Get-Content -Raw -LiteralPath $DeviceCredentialFile).Trim()
        if (-not $cred) { throw "empty credential file: $DeviceCredentialFile" }
        $me = Invoke-RestMethod -Method Get -Uri "$BackendUrl/api/v1/identity/me" `
            -Headers @{ Authorization = "Device $cred" } -TimeoutSec 10
        if ($me.active_org) { $org = "$($me.active_org.org_ref)/$($me.active_org.role)" } else { $org = '(none)' }
        Write-Host "      -> user=$($me.user.user_ref) active_org=$org device=$($me.device_ref)"
        if (-not $me.active_org) {
            Write-Host "      !! no active org (multi-org user must switch org in DSH/Web before business tools)"
        }
    }
} else {
    Write-Host "SKIP  device credential check (not paired: $DeviceCredentialFile missing; run pair-device.ps1)"
}

if ($script:failed) { Write-Host "`nHEALTH: FAILED"; exit 1 }
Write-Host "`nHEALTH: OK"
exit 0

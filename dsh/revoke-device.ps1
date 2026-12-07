# CrossBorder AI - DSH device REVOCATION helper (P2.8-06 / pairs with pair-device.ps1).
#
# This is the **headless / CLI equivalent** of the Web GUI "设备管理 → 撤销设备" action
# (backend endpoint E8: DELETE /api/v1/identity/devices/{device_ref}, requires a USER JWT —
# a device credential cannot revoke; obtain the user JWT by logging in on the Web console).
#
# Typical manual-verification flow (see docs/P2.8_DSH_INTEGRATION.md §7):
#   1. Web login  -> 设备管理 -> 生成配对码 (E1)
#   2. dsh/pair-device.ps1 -PairingCode <code>            (E2 -> device credential on disk)
#   3. configure DSH bundle + CROSSBORDER_DEVICE_CREDENTIAL; business/sync tools work
#   4. REVOKE this device (Web GUI revoke, or this script with a user JWT)
#   5. call any tool again -> { ok:false, error.code:"device_revoked" } (fail-closed)
#
# Usage:
#   pwsh -File dsh\revoke-device.ps1 -UserJwt <jwt> -DeviceRef dev_xxx
#   pwsh -File dsh\revoke-device.ps1 -UserJwt <jwt>                       # list own devices first
# Env fallback: $env:CROSSBORDER_USER_JWT
#
# Security: never paste a device credential here; a user JWT is short-lived and obtained from a
# real Web login. This script prints no secrets.
param(
    [string]$UserJwt = $env:CROSSBORDER_USER_JWT,
    [string]$DeviceRef,
    [string]$BackendUrl = 'http://127.0.0.1:8001',
    [string]$Reason = 'dsh-manual-revoke',
    [switch]$Yes
)
$ErrorActionPreference = 'Stop'
$BackendUrl = $BackendUrl.TrimEnd('/')

if (-not $UserJwt) {
    Write-Error "[revoke] need a USER JWT (-UserJwt or `$env:CROSSBORDER_USER_JWT); device credentials cannot revoke. Log in on the Web console to obtain one."
    exit 1
}
$headers = @{ Authorization = "Bearer $UserJwt" }

if (-not $DeviceRef) {
    Write-Host "[revoke] no -DeviceRef given; listing your devices (E6 GET /api/v1/identity/devices) ..."
    $devices = Invoke-RestMethod -Method Get -Uri "$BackendUrl/api/v1/identity/devices" -Headers $headers -TimeoutSec 15
    if (-not $devices.items -or $devices.items.Count -eq 0) { Write-Host "[revoke] no devices."; exit 0 }
    $devices.items | ForEach-Object { Write-Host ("      device_ref={0}  name={1}  status={2}" -f $_.device_ref, $_.device_name, $_.status) }
    Write-Host "[revoke] re-run with -DeviceRef <device_ref> to revoke one."
    exit 0
}

if (-not $Yes) {
    $ans = Read-Host "[revoke] revoke device '$DeviceRef'? In-flight tokens for it will be invalidated immediately. (y/N)"
    if ($ans -notmatch '^(y|yes)$') { Write-Host '[revoke] aborted.'; exit 0 }
}

$uri = "$BackendUrl/api/v1/identity/devices/$([uri]::EscapeDataString($DeviceRef))?reason=$([uri]::EscapeDataString($Reason))"
Write-Host "[revoke] DELETE $uri ..."
try {
    $resp = Invoke-RestMethod -Method Delete -Uri $uri -Headers $headers -TimeoutSec 15
} catch {
    Write-Error "[revoke] failed: $($_.Exception.Message) $($_.ErrorDetails.Message)"
    exit 1
}
Write-Host "[revoke] OK  device_ref=$($resp.device_ref)  status=$($resp.status)  revoked_at=$($resp.revoked_at)"
Write-Host "[revoke] verify: next MCP tool call with that device credential should return"
Write-Host "         { ok:false, error.code:'device_revoked' } (backend fails closed per request)."

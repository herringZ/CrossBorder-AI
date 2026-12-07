# CrossBorder AI - DSH device pairing (P2.7-001 / ADR-0006).
#
# After a human signs in on the Web and generates a one-time pairing code, run this script
# on the DSH machine to exchange the pairing code for a DEVICE CREDENTIAL (E2
# POST /api/v1/identity/devices/pair; the secret is returned only once) and save it locally
# for the MCP bundle to reference:
#     $env:CROSSBORDER_DEVICE_CREDENTIAL = <contents of OutFile>
#
# Usage:
#     pwsh -File dsh\pair-device.ps1 -PairingCode "K7Q4-2M9Z" -BackendUrl http://127.0.0.1:8001
# Params:
#     -PairingCode   pairing code from the Web (prompted if omitted)
#     -BackendUrl    backend base URL (default http://127.0.0.1:8001)
#     -DeviceName    device display name (default "<COMPUTERNAME>-DSH")
#     -Platform      dsh | cli | web | other (default dsh)
#     -OutFile       credential file path (default %USERPROFILE%\.crossborder\device-credential)
#
# Security: the device credential is equivalent to this user's identity on this device.
# Keep it in the private user profile file; never commit it to a repo or paste into logs.
param(
    [string]$PairingCode,
    [string]$BackendUrl = 'http://127.0.0.1:8001',
    [string]$DeviceName = "$env:COMPUTERNAME-DSH",
    [string]$Platform = 'dsh',
    [string]$OutFile = (Join-Path $env:USERPROFILE '.crossborder\device-credential')
)
$ErrorActionPreference = 'Stop'

if (-not $PairingCode) { $PairingCode = Read-Host 'Enter pairing code (from Web)' }
$BackendUrl = $BackendUrl.TrimEnd('/')

$payload = @{
    pairing_code = $PairingCode.Trim()
    device_name  = $DeviceName
    platform     = $Platform
} | ConvertTo-Json -Compress

Write-Host "[pair] exchanging pairing code at $BackendUrl/api/v1/identity/devices/pair ..."
try {
    $resp = Invoke-RestMethod -Method Post -Uri "$BackendUrl/api/v1/identity/devices/pair" `
        -ContentType 'application/json; charset=utf-8' -Body $payload
} catch {
    $detail = $_.ErrorDetails.Message
    Write-Error "[pair] pairing failed: $($_.Exception.Message) $detail"
    exit 1
}

$secret = $resp.device_credential
if (-not $secret) { Write-Error '[pair] backend did not return device_credential'; exit 1 }

$dir = Split-Path -Parent $OutFile
if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
Set-Content -LiteralPath $OutFile -Value $secret -NoNewline -Encoding ascii

# Best-effort: restrict the credential file to the current user (ignore where unsupported).
try {
    $null = icacls $OutFile /inheritance:r /grant:r "$($env:USERNAME):(F)" 2>$null
} catch {
    Write-Warning "[pair] could not tighten ACL on $OutFile (ok for local test)"
}

Write-Host "[pair] OK  device_ref=$($resp.device_ref)  credential_version=$($resp.credential_version)"
if ($resp.active_org) {
    Write-Host "[pair] active_org=$($resp.active_org.org_ref) role=$($resp.active_org.role)"
} else {
    Write-Host '[pair] active_org=(none) - multi-org user must switch org in DSH/Web'
}
$orgList = ($resp.orgs | ForEach-Object { "$($_.org_ref)/$($_.role)" }) -join ', '
Write-Host "[pair] orgs: $orgList"
Write-Host "[pair] credential saved to: $OutFile (keep secret; do NOT commit)"
Write-Host "[pair] next: set CROSSBORDER_DEVICE_CREDENTIAL from '$OutFile',"
Write-Host "             then install/activate dsh\mcp-bundle-example and restart the DSH session."

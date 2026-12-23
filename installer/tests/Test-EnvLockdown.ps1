# VM check for the .env / Cloudflare folder lockdown (run inside the guest, elevated, AFTER Setup 1.0.26
# has upgraded a 1.0.25 install). Prints PASS/FAIL lines and exits 1 on any FAIL. Read-only: it changes
# nothing. Pair it with the non-admin probe below, run from the host with guestcontrol as a standard user.
#
#   Elevated (HermesElevated job):  powershell -NoProfile -ExecutionPolicy Bypass -File Test-EnvLockdown.ps1 [-InstallDir C:\F7FIVE0]
#   Standard user (guestcontrol run --username <std>):  powershell -NoProfile -Command "Get-Content C:\F7FIVE0\.env -TotalCount 1"
#       -> must print "Access to the path ... is denied" (and the same for C:\F7FIVE0\cloudflared\*).
#
# ASCII only, Windows PowerShell 5.1 compatible. Never prints a secret value.
param([string]$InstallDir = "C:\F7FIVE0")
$ErrorActionPreference = "Continue"
$fail = 0
function Line([bool]$ok, [string]$what) {
    if ($ok) { Write-Host "PASS $what" } else { Write-Host "FAIL $what"; $script:fail++ }
}
$common = Join-Path $InstallDir "installer\common.ps1"
if (-not (Test-Path -LiteralPath $common)) { $common = Join-Path (Split-Path -Parent $PSScriptRoot) "common.ps1" }
function Fail([string]$m) { throw $m }
. $common
if (-not (Get-Command Get-PrivateAclProblems -ErrorAction SilentlyContinue)) {
    # An install older than 1.0.26 has no checker: use the one next to this script.
    . (Join-Path (Split-Path -Parent $PSScriptRoot) "common.ps1")
}

# Which account do the services run as? SYSTEM needs no extra reader.
$names = @("F7FIVE0-API", "F7FIVE0-Stream", "F7FIVE0-Web", "F7FIVE0-Tunnel")
$readers = @()
foreach ($n in $names) {
    $svc = Get-CimInstance Win32_Service -Filter "Name='$n'" -ErrorAction SilentlyContinue
    if (-not $svc) { continue }
    $run = ($svc.State -eq "Running")
    Line $run "$n is running as $($svc.StartName)"
    if ($svc.StartName -and $svc.StartName -notmatch '^(LocalSystem|NT AUTHORITY\\SYSTEM)$') {
        $sid = Get-AccountSid $svc.StartName
        if ($sid) { $readers += $sid }
    }
}
$readers = @($readers | Sort-Object -Unique)
Write-Host ("INFO service reader SIDs: " + ($readers -join ","))

$envFile = Join-Path $InstallDir ".env"
$p = @(Get-PrivateAclProblems $envFile $readers)
Line ($p.Count -eq 0) ".env is private (Administrators, SYSTEM, service account only)"
foreach ($l in $p) { Write-Host "     $l" }
$icacls = (& icacls $envFile) -join " | "
Write-Host "INFO icacls .env: $icacls"

$cf = Join-Path $InstallDir "cloudflared"
if (Test-Path -LiteralPath $cf) {
    $cp = @(Get-CloudflaredDirProblems $cf -Readers $readers)
    Line ($cp.Count -eq 0) "cloudflared folder and every file in it is private"
    foreach ($l in $cp) { Write-Host "     $l" }
} else {
    Write-Host "INFO no cloudflared folder on this install"
}
if ($fail -gt 0) { Write-Host "RESULT FAIL ($fail)"; exit 1 }
Write-Host "RESULT PASS"
exit 0

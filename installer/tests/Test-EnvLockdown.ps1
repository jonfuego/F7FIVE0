# VM check for the secrets lockdown (run inside the guest, elevated, AFTER Setup 1.0.26 has upgraded a
# 1.0.25 install, and again after a fresh install). Prints PASS/FAIL lines and exits 1 on any FAIL.
# Read-only: it changes nothing. It checks every place Setup keeps a copy of a secret:
#   .env, the cloudflared folder, the NSSM settings of each F7FIVE0 service in the registry
#   (HKLM\SYSTEM\CurrentControlSet\Services\<name>\Parameters: AppEnvironmentExtra, AppParameters ...),
#   the Caddyfile, and Caddy's data folder (TLS private keys and caddy\autosave.json, the saved config
#   with the proxy secret). Pair it with the non-admin probe below, run from the host with guestcontrol as
#   a standard user.
#
#   Elevated (HermesElevated job):  powershell -NoProfile -ExecutionPolicy Bypass -File Test-EnvLockdown.ps1 [-InstallDir C:\F7FIVE0]
#   Standard user (guestcontrol run --username <std>):
#       powershell -NoProfile -Command "Get-Content C:\F7FIVE0\.env -TotalCount 1"
#       powershell -NoProfile -Command "Get-ItemProperty HKLM:\SYSTEM\CurrentControlSet\Services\F7FIVE0-Web\Parameters"
#       powershell -NoProfile -Command "Get-Content C:\F7FIVE0\caddy\Caddyfile -TotalCount 1"
#       powershell -NoProfile -Command "Get-Content C:\F7FIVE0\data\caddy\caddy\autosave.json -TotalCount 1"
#       -> each must print "Access ... is denied" (and the same for C:\F7FIVE0\cloudflared\*).
#
# -Hive, -ServicesPath, -ServiceNames, -ExtraReaders and -KeepOwner exist for the Pester tests (a
# scratch key under HKCU, a non-elevated token); leave them alone on a real install.
# ASCII only, Windows PowerShell 5.1 compatible. Never prints a secret value.
# Module autoloading is off in Windows PowerShell 5.1 and the modules come from System32 by full path (header below).
param(
    [string]$InstallDir = "C:\F7FIVE0",
    [string]$Hive = "LocalMachine",
    [string]$ServicesPath = "SYSTEM\CurrentControlSet\Services",
    [string[]]$ServiceNames = @("F7FIVE0-API", "F7FIVE0-Stream", "F7FIVE0-Web", "F7FIVE0-Tunnel", "F7FIVE0-Proxy"),
    [string[]]$ExtraReaders = @(),
    [switch]$KeepOwner
)
# Module loading: this script can run elevated or as SYSTEM, and Windows PowerShell 5.1 searches a per-user module
# folder (Documents/WindowsPowerShell/Modules) before System32. Any non-elevated process of that user can write there,
# so a planted module with the name of a cmdlet module would run as admin. Autoloading is therefore switched off and
# the modules this script uses are imported from System32 by full path, before anything else runs.
# Windows PowerShell only: pwsh 7 is not what the task or the go window runs this script with.
if ($PSVersionTable.PSEdition -eq 'Desktop') {
    $PSModuleAutoLoadingPreference = 'None'
    $f7ModDir = [System.IO.Path]::Combine([Environment]::SystemDirectory, 'WindowsPowerShell', 'v1.0', 'Modules')
    foreach ($f7Mod in @('Microsoft.PowerShell.Management', 'Microsoft.PowerShell.Utility', 'Microsoft.PowerShell.Security', 'CimCmdlets')) {
        Import-Module -Name ([System.IO.Path]::Combine($f7ModDir, $f7Mod, ($f7Mod + '.psd1'))) -ErrorAction Stop
    }
}
$ErrorActionPreference = "Continue"
$fail = 0
function Line([bool]$ok, [string]$what) {
    if ($ok) { Write-Host "PASS $what" } else { Write-Host "FAIL $what"; $script:fail++ }
}
$common = Join-Path $InstallDir "installer\common.ps1"
if (-not (Test-Path -LiteralPath $common)) { $common = Join-Path (Split-Path -Parent $PSScriptRoot) "common.ps1" }
function Fail([string]$m) { throw $m }
. $common
if (-not (Get-Command Get-CaddyDataProblems -ErrorAction SilentlyContinue)) {
    # Only reached when the installed common.ps1 is older than this Setup (a run before Setup finished,
    # or this script run from the repo against an old install): it has no checker for the service
    # settings or Caddy's data folder, so use the one next to this script. After a good 1.0.26 Setup the
    # installed copy has everything and this block does not run.
    . (Join-Path (Split-Path -Parent $PSScriptRoot) "common.ps1")
}
# Compile the ACL helper (Add-Type, csc.exe) from the System32 folder, whatever folder this run was started in. A pwsh 7
# window's folder holds a PowerShell 7 System.dll, csc.exe looks in the current folder first for the unqualified System.dll
# Add-Type references, and the compile then fails ("forwarded to System.Private.CoreLib", "Unable to find type [F7Acl]").
# Initialize-F7Acl does nothing when the type already exists, so the checks below use the compiled copy.
if ($PSVersionTable.PSEdition -eq 'Desktop' -and (Get-Command Initialize-F7Acl -ErrorAction SilentlyContinue)) {
    $f7OldDir = [Environment]::CurrentDirectory
    try {
        [Environment]::CurrentDirectory = [Environment]::SystemDirectory
        Initialize-F7Acl
    } catch {
        Write-Host ("INFO the ACL helper did not compile: " + $_.Exception.Message)
    } finally { [Environment]::CurrentDirectory = $f7OldDir }
}

# Which account does each service run as? SYSTEM needs no extra reader.
$readers = @()
$own = @{}
foreach ($n in $ServiceNames) {
    $svc = Get-CimInstance Win32_Service -Filter "Name='$n'" -ErrorAction SilentlyContinue
    if (-not $svc) { continue }
    $run = ($svc.State -eq "Running")
    Line $run "$n is running as $($svc.StartName)"
    if ($svc.StartName -and $svc.StartName -notmatch '^(LocalSystem|NT AUTHORITY\\SYSTEM)$') {
        $sid = Get-AccountSid $svc.StartName
        if ($sid) { $readers += $sid; $own[$n] = @($sid) }
    }
}
$readers = @(@($readers) + @($ExtraReaders) | Where-Object { $_ } | Sort-Object -Unique)
Write-Host ("INFO service reader SIDs: " + ($readers -join ","))

$envFile = Join-Path $InstallDir ".env"
$p = @(Get-PrivateAclProblems $envFile $readers -KeepOwner:$KeepOwner)
Line ($p.Count -eq 0) ".env is private (Administrators, SYSTEM, service account only)"
foreach ($l in $p) { Write-Host "     $l" }
$icacls = (& ([System.IO.Path]::Combine([Environment]::SystemDirectory, 'icacls.exe')) $envFile) -join " | "
Write-Host "INFO icacls .env: $icacls"

$cf = Join-Path $InstallDir "cloudflared"
if (Test-Path -LiteralPath $cf) {
    $cp = @(Get-CloudflaredDirProblems $cf -Readers $readers -KeepOwner:$KeepOwner)
    Line ($cp.Count -eq 0) "cloudflared folder and every file in it is private"
    foreach ($l in $cp) { Write-Host "     $l" }
} else {
    Write-Host "INFO no cloudflared folder on this install"
}

# The NSSM settings of each service (the web service holds the proxy secret, a token-mode tunnel holds
# the Cloudflare token). A missing key is fine; a key anyone but Administrators, SYSTEM and that
# service's own account can read is a FAIL.
foreach ($n in $ServiceNames) {
    $sub = "$ServicesPath\$n\Parameters"
    if (-not (Test-RegKeyExists $Hive $sub)) { Write-Host "INFO $n has no settings key on this machine"; continue }
    $own1 = @(@($own[$n]) + @($ExtraReaders) | Where-Object { $_ })
    $rp = @(Get-ServiceParametersProblems $n $own1 -KeepOwner:$KeepOwner -Hive $Hive -ServicesPath $ServicesPath)
    Line ($rp.Count -eq 0) "$n service settings (registry Parameters, and every key under it) are private"
    foreach ($l in $rp) { Write-Host "     $l" }
}

$cad = Join-Path (Join-Path $InstallDir "caddy") "Caddyfile"
if (Test-Path -LiteralPath $cad) {
    $kp = @(Get-PrivateAclProblems $cad @(@($own["F7FIVE0-Proxy"]) + @($ExtraReaders) | Where-Object { $_ }) -KeepOwner:$KeepOwner)
    Line ($kp.Count -eq 0) "Caddyfile is private (Administrators, SYSTEM, the proxy's account only)"
    foreach ($l in $kp) { Write-Host "     $l" }
} else {
    Write-Host "INFO no Caddyfile on this install"
}

# Caddy's data folder: TLS private keys, and caddy\autosave.json (the saved config, proxy secret included).
# Private to Administrators, SYSTEM and the proxy's own account (modify: Caddy renews certificates there);
# every file and folder under it is checked, so is the saved config on its own line. No folder is fine.
$cdata = Join-Path (Join-Path $InstallDir "data") "caddy"
if (Test-Path -LiteralPath $cdata) {
    $dw = @(@($own["F7FIVE0-Proxy"]) + @($ExtraReaders) | Where-Object { $_ })
    $dp = @(Get-CaddyDataProblems $cdata $dw -KeepOwner:$KeepOwner)
    Line ($dp.Count -eq 0) "Caddy data folder (TLS private keys) and every file in it is private (Administrators, SYSTEM, the proxy's account only)"
    foreach ($l in $dp) { Write-Host "     $l" }
    $auto = Join-Path $cdata "caddy\autosave.json"
    if (Test-Path -LiteralPath $auto) {
        $ap = @(Get-PrivateAclProblems $auto @() -KeepOwner:$KeepOwner -Writers $dw -AllowInherited)
        Line ($ap.Count -eq 0) "Caddy autosave.json (saved config, proxy secret) is private"
        foreach ($l in $ap) { Write-Host "     $l" }
    } else {
        Write-Host "INFO no Caddy autosave.json yet"
    }
} else {
    Write-Host "INFO no Caddy data folder on this install"
}
if ($fail -gt 0) { Write-Host "RESULT FAIL ($fail)"; exit 1 }
Write-Host "RESULT PASS"
exit 0

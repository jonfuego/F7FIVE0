# Helpers for secret-copies.Tests.ps1 (dot-sourced inside each It, after common.ps1). Not a test file.
# Works in Windows PowerShell 5.1 and pwsh 7, Pester 3.4 and 5.1. ASCII only.

function Assert-That([bool]$Condition, [string]$Message) {
    if (-not $Condition) { throw "ASSERT FAILED: $Message" }
}

function Get-MeSid { return [Security.Principal.WindowsIdentity]::GetCurrent().User.Value }

function New-TempFolder {
    $root = Join-Path ([IO.Path]::GetTempPath()) ("f7sec-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $root | Out-Null
    return $root
}

# Takes a locked fixture back and deletes it. A file locked by Set-PrivateAcl keeps a protected DACL
# that a "grant (OI)(CI)" on the folder does not reach, so each entry is first reset to inherit from its
# parent (the owner may always do that), and the folder's own rights are given back afterwards.
function Remove-TempFolder([string]$root) {
    try {
        & icacls $root /reset /T /C /Q 2>&1 | Out-Null
        & icacls $root /grant "$($env:USERNAME):(OI)(CI)F" /T /C /Q 2>&1 | Out-Null
        & icacls $root /remove:d "$($env:USERNAME)" /T /C /Q 2>&1 | Out-Null
    } catch { }
    try { Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue } catch { }
}

# The SIDs that have an entry on a file or folder (explicit or inherited).
function Get-FileAceSids([string]$path) {
    return @((Get-Acl -LiteralPath $path).Access | ForEach-Object { $_.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value } | Sort-Object -Unique)
}

# Adds an inherit-only allow entry (so the system keeps its generic bits as written; it maps them only on
# an entry that applies to the object itself) with a generic right ("GW" GENERIC_WRITE or "GA"
# GENERIC_ALL) for a SID on a folder.
function Add-GenericFolderAce([string]$path, [string]$sid, [string]$right) {
    & icacls $path /grant "*${sid}:(OI)(CI)(IO)($right)" | Out-Null
}

# A Caddy data folder as an old Setup left it: <parent>\<name>\caddy\autosave.json and a TLS key, all
# inheriting from the parent. Returns the folder.
function New-CaddyDataFixture([string]$parent, [string]$name = "caddy") {
    $data = Join-Path $parent $name
    $keyDir = Join-Path $data "caddy\certificates\acme\site"
    New-Item -ItemType Directory -Path $keyDir -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $data "caddy\autosave.json") -Value '{"apps":{"http":{"note":"dummy-proxy-secret"}}}'
    Set-Content -LiteralPath (Join-Path $keyDir "site.key") -Value "dummy-tls-private-key"
    return $data
}

# A scratch copy of the NSSM layout under HKCU, shaped like HKLM: the key the service keys sit under
# carries an inheritable "Users can read" entry, so each Parameters key below it inherits it (the
# exposure the 1.0.26 review found). The values are dummies.
function New-RegFixture([string[]]$Names = @("F7TEST-Web")) {
    $base = "Software\f7test-" + [guid]::NewGuid().ToString("N")
    $services = "$base\Services"
    $hkcu = [Microsoft.Win32.Registry]::CurrentUser
    $root = $hkcu.CreateSubKey($services)
    $users = New-Object System.Security.Principal.SecurityIdentifier("S-1-5-32-545")
    $inherit = [System.Security.AccessControl.InheritanceFlags]::ContainerInherit
    $rule = New-Object System.Security.AccessControl.RegistryAccessRule($users, [System.Security.AccessControl.RegistryRights]::ReadKey, $inherit, [System.Security.AccessControl.PropagationFlags]::None, [System.Security.AccessControl.AccessControlType]::Allow)
    $sec = Get-FxSecurity $root
    $sec.AddAccessRule($rule)
    Set-FxSecurity $root $sec
    foreach ($n in $Names) {
        $sk = $root.CreateSubKey($n)
        $pk = $sk.CreateSubKey("Parameters")
        $pk.SetValue("AppEnvironmentExtra", [string[]]@("NODE_ENV=production", "TRUSTED_PROXY_SECRET=dummy-proxy-secret-for-tests"), [Microsoft.Win32.RegistryValueKind]::MultiString)
        $pk.SetValue("AppParameters", "tunnel run --token dummy-token-for-tests")
        $ex = $pk.CreateSubKey("AppExit")
        $ex.SetValue("", "Restart")
        $ex.Close(); $pk.Close(); $sk.Close()
    }
    $root.Close()
    return [pscustomobject]@{ Base = $base; Services = $services }
}

function Get-RegAceSids([string]$sub) {
    $k = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey($sub, [Microsoft.Win32.RegistryKeyPermissionCheck]::ReadSubTree, [System.Security.AccessControl.RegistryRights]"ReadPermissions")
    try { $sec = Get-FxSecurity $k } finally { $k.Close() }
    return @($sec.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier]) | ForEach-Object { $_.IdentityReference.Value } | Sort-Object -Unique)
}

function Get-RegSddl([string]$sub) {
    $k = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey($sub, [Microsoft.Win32.RegistryKeyPermissionCheck]::ReadSubTree, [System.Security.AccessControl.RegistryRights]"ReadPermissions")
    try { $sec = Get-FxSecurity $k } finally { $k.Close() }
    return $sec.GetSecurityDescriptorSddlForm("Access")
}

# Gives the current user the keys back (the test locked them) and deletes the tree. Writing a key's
# security also rewrites the inherited entries of the keys under it, so each key is first opened for
# "change permissions" only (the owner always may), then listed once it is readable again.
function Remove-RegFixture($fx) {
    $me = New-Object System.Security.Principal.SecurityIdentifier((Get-MeSid))
    $hkcu = [Microsoft.Win32.Registry]::CurrentUser
    $reset = $null
    $reset = {
        param([string]$sub)
        try {
            $k = $hkcu.OpenSubKey($sub, [Microsoft.Win32.RegistryKeyPermissionCheck]::ReadWriteSubTree, [System.Security.AccessControl.RegistryRights]"ChangePermissions")
            if (-not $k) { return }
            try {
                $sec = New-Object System.Security.AccessControl.RegistrySecurity
                $sec.SetAccessRuleProtection($true, $false)
                $sec.AddAccessRule((New-Object System.Security.AccessControl.RegistryAccessRule($me, [System.Security.AccessControl.RegistryRights]::FullControl, [System.Security.AccessControl.InheritanceFlags]::ContainerInherit, [System.Security.AccessControl.PropagationFlags]::None, [System.Security.AccessControl.AccessControlType]::Allow)))
                Set-FxSecurity $k $sec
            } finally { $k.Close() }
            $r = $hkcu.OpenSubKey($sub, $false)
            $names = @()
            try { $names = @($r.GetSubKeyNames()) } finally { $r.Close() }
            foreach ($n in $names) { & $reset "$sub\$n" }
        } catch { }
    }
    try { & $reset $fx.Base } catch { }
    try { $hkcu.DeleteSubKeyTree($fx.Base, $false) } catch { }
}

# Runs Test-EnvLockdown.ps1 against a fixture install folder and the HKCU service-settings fixture.
function Invoke-LockdownForTest([string]$install, $fx) {
    $script = Join-Path $PSScriptRoot "Test-EnvLockdown.ps1"
    $me = Get-MeSid
    $out = & $script -InstallDir $install -Hive CurrentUser -ServicesPath $fx.Services -ServiceNames @("F7TEST-Web") -ExtraReaders @($me) -KeepOwner *>&1 | Out-String
    return [pscustomobject]@{ Code = $LASTEXITCODE; Text = $out }
}

# The fixture's own copies of the key-security calls, so building a fixture does not depend on the code
# under test. 5.1 has the methods on the key; pwsh 7 has them as extension methods.
function Get-FxSecurity($key) {
    $sections = [System.Security.AccessControl.AccessControlSections]"Access, Owner"
    if ($key.GetType().GetMethod("GetAccessControl", [Type[]]@([System.Security.AccessControl.AccessControlSections]))) { return $key.GetAccessControl($sections) }
    return [System.Security.AccessControl.RegistryAclExtensions]::GetAccessControl($key, $sections)
}
function Set-FxSecurity($key, $sec) {
    if ($key.GetType().GetMethod("SetAccessControl", [Type[]]@([System.Security.AccessControl.RegistrySecurity]))) { $key.SetAccessControl($sec) }
    else { [System.Security.AccessControl.RegistryAclExtensions]::SetAccessControl($key, $sec) }
}

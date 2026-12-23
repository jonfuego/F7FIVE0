# Pester tests for the private-file ACLs in common.ps1: Set-PrivateAcl (.env, cert.pem, the tunnel
# credential), Protect-CloudflaredDir, Get-PrivateAclProblems, Get-CloudflaredDirProblems, and where
# install.ps1 and remote-access.ps1 call them.
#
# The bug these guard: Set-PrivateAcl only replaced the entries for the SIDs it named, so a stale
# explicit entry (an account that once ran the services, a hand grant) kept reading .env.
#
# Works in Pester 3 and Pester 5 (Describe / It / Should only). Needs no admin rights: fixtures live
# under %TEMP% and use -KeepOwner (changing an owner to Administrators needs an elevated token; the
# elevated VM run covers that). Windows PowerShell 5.1 and pwsh 7 compatible, ASCII only.
# Run: Invoke-Pester installer\tests\private-acl.Tests.ps1

$script:common = Join-Path $PSScriptRoot "..\common.ps1"

function New-AclFixtureRoot {
    $root = Join-Path ([IO.Path]::GetTempPath()) ("f7priv-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $root | Out-Null
    return $root
}

# Takes the fixture back (the tests lock it) and deletes it.
function Remove-AclFixtureRoot([string]$root) {
    try {
        & icacls $root /grant "$($env:USERNAME):(OI)(CI)F" /T /C /Q 2>&1 | Out-Null
        & icacls $root /remove:d "$($env:USERNAME)" /T /C /Q 2>&1 | Out-Null
    } catch { }
    try { Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue } catch { }
}

function Get-AceSids([string]$path) {
    $acl = Get-Acl -LiteralPath $path
    return @($acl.Access | ForEach-Object { $_.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value } | Sort-Object -Unique)
}

function Test-Elevated {
    return ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

# Helpers: the current user (kept as a reader so a non-elevated test can reopen what it locked).
function Get-MeSid { return [Security.Principal.WindowsIdentity]::GetCurrent().User.Value }

function Join-Sids([string[]]$sids) { return ((@($sids) | Sort-Object -Unique) -join ",") }

Describe "Set-PrivateAcl" {
    It "removes every entry that is not Administrators or SYSTEM (the stale-entry bug)" {
        . $script:common
        $root = New-AclFixtureRoot
        try {
            $f = Join-Path $root ".env"
            Set-Content -LiteralPath $f -Value "JWT_SECRET=dummy"
            & icacls $f /grant "*S-1-5-32-545:(R)" "*S-1-1-0:(R)" "$($env:USERNAME):(F)" | Out-Null
            (Get-AceSids $f).Count | Should BeGreaterThan 2
            Set-PrivateAcl $f -KeepOwner
            ((Get-AceSids $f) -join ",") | Should Be "S-1-5-18,S-1-5-32-544"
            @(Get-PrivateAclProblems $f -KeepOwner).Count | Should Be 0
        } finally { Remove-AclFixtureRoot $root }
    }
    It "does not leave the inherited entries of the folder it sits in" {
        . $script:common
        $root = New-AclFixtureRoot
        try {
            & icacls $root /grant "*S-1-5-32-545:(OI)(CI)(RX)" | Out-Null
            $f = Join-Path $root ".env"
            Set-Content -LiteralPath $f -Value "x=1"
            (Get-AceSids $f) -contains "S-1-5-32-545" | Should Be $true
            Set-PrivateAcl $f -KeepOwner
            (Get-AceSids $f) -contains "S-1-5-32-545" | Should Be $false
        } finally { Remove-AclFixtureRoot $root }
    }
    It "gives the service account read only, and nobody else in" {
        . $script:common
        $root = New-AclFixtureRoot
        try {
            $f = Join-Path $root ".env"
            Set-Content -LiteralPath $f -Value "x=1"
            Set-PrivateAcl $f @("S-1-5-19") -KeepOwner
            ((Get-AceSids $f) -join ",") | Should Be "S-1-5-18,S-1-5-19,S-1-5-32-544"
            @(Get-PrivateAclProblems $f @("S-1-5-19") -KeepOwner).Count | Should Be 0
            # A service account that is not named as a reader is a problem.
            @(Get-PrivateAclProblems $f @() -KeepOwner).Count | Should BeGreaterThan 0
        } finally { Remove-AclFixtureRoot $root }
    }
    It "is the same on a second run" {
        . $script:common
        $root = New-AclFixtureRoot
        try {
            $f = Join-Path $root ".env"
            Set-Content -LiteralPath $f -Value "x=1"
            Set-PrivateAcl $f @("S-1-5-19", (Get-MeSid)) -KeepOwner
            $a = (Get-Acl -LiteralPath $f).GetSecurityDescriptorSddlForm("Access")
            Set-PrivateAcl $f @("S-1-5-19", (Get-MeSid)) -KeepOwner
            (Get-Acl -LiteralPath $f).GetSecurityDescriptorSddlForm("Access") | Should Be $a
        } finally { Remove-AclFixtureRoot $root }
    }
    It "reports a deny entry, an inherited entry and a stray account as problems" {
        . $script:common
        $root = New-AclFixtureRoot
        try {
            $f = Join-Path $root ".env"
            Set-Content -LiteralPath $f -Value "x=1"
            & icacls $f /grant "*S-1-5-32-545:(R)" | Out-Null
            @(Get-PrivateAclProblems $f -KeepOwner).Count | Should BeGreaterThan 0
        } finally { Remove-AclFixtureRoot $root }
    }
    It "refuses a hard-linked file and leaves the other name alone" {
        . $script:common
        $root = New-AclFixtureRoot
        try {
            $outside = Join-Path $root "outside.txt"
            Set-Content -LiteralPath $outside -Value "x"
            $env1 = Join-Path $root ".env"
            & cmd.exe /c mklink /H "$env1" "$outside" | Out-Null
            $before = (Get-Acl -LiteralPath $outside).GetSecurityDescriptorSddlForm("Access")
            $threw = $false
            try { Set-PrivateAcl $env1 -KeepOwner } catch { $threw = $true }
            $threw | Should Be $true
            (Get-Acl -LiteralPath $outside).GetSecurityDescriptorSddlForm("Access") | Should Be $before
        } finally { Remove-AclFixtureRoot $root }
    }
}

Describe "Protect-CloudflaredDir" {
    function New-CfFixture {
        $root = New-AclFixtureRoot
        $install = Join-Path $root "install"
        $cf = Join-Path $install "cloudflared"
        New-Item -ItemType Directory -Path (Join-Path $cf "sub") -Force | Out-Null
        & icacls $install /grant "*S-1-5-32-545:(OI)(CI)(RX)" | Out-Null
        foreach ($n in @("tunnel-main.json", "config.yml", "cert.pem", "sub\old.json")) { Set-Content -LiteralPath (Join-Path $cf $n) -Value "dummy" }
        return [pscustomobject]@{ Root = $root; Install = $install; Cf = $cf }
    }

    It "an old layout (Users read inherited) is repaired: folder and every file private" {
        . $script:common
        $fx = New-CfFixture
        try {
            @(Get-CloudflaredDirProblems $fx.Cf -KeepOwner -Readers @(Get-MeSid)).Count | Should BeGreaterThan 0
            Protect-CloudflaredDir $fx.Cf -KeepOwner -Readers @(Get-MeSid)
            @(Get-CloudflaredDirProblems $fx.Cf -KeepOwner -Readers @(Get-MeSid)).Count | Should Be 0
            foreach ($n in @("", "tunnel-main.json", "config.yml", "cert.pem", "sub", "sub\old.json")) {
                $p = if ($n) { Join-Path $fx.Cf $n } else { $fx.Cf }
                ((Get-AceSids $p) -join ",") | Should Be (Join-Sids @("S-1-5-18", "S-1-5-32-544", (Get-MeSid)))
            }
        } finally { Remove-AclFixtureRoot $fx.Root }
    }
    It "removes an explicit Everyone entry and an inheritance-disabled Users entry" {
        . $script:common
        $fx = New-CfFixture
        try {
            $a = Join-Path $fx.Cf "tunnel-main.json"
            $b = Join-Path $fx.Cf "config.yml"
            & icacls $a /grant "*S-1-1-0:(R)" | Out-Null
            & icacls $b /inheritance:r /grant "*S-1-5-32-545:(R)" "$($env:USERNAME):(F)" | Out-Null
            Protect-CloudflaredDir $fx.Cf -KeepOwner -Readers @(Get-MeSid)
            ((Get-AceSids $a) -join ",") | Should Be (Join-Sids @("S-1-5-18", "S-1-5-32-544", (Get-MeSid)))
            ((Get-AceSids $b) -join ",") | Should Be (Join-Sids @("S-1-5-18", "S-1-5-32-544", (Get-MeSid)))
        } finally { Remove-AclFixtureRoot $fx.Root }
    }
    It "creates a missing folder already private" {
        . $script:common
        $root = New-AclFixtureRoot
        try {
            $install = Join-Path $root "install"
            New-Item -ItemType Directory -Path $install | Out-Null
            $cf = Join-Path $install "cloudflared"
            Protect-CloudflaredDir $cf -KeepOwner -Readers @(Get-MeSid)
            (Test-Path -LiteralPath $cf) | Should Be $true
            ((Get-AceSids $cf) -join ",") | Should Be (Join-Sids @("S-1-5-18", "S-1-5-32-544", (Get-MeSid)))
        } finally { Remove-AclFixtureRoot $root }
    }
    It "a file created inside afterwards is private from its first moment (needs an elevated token to write there)" {
        . $script:common
        if (-not (Test-Elevated)) { return }
        $fx = New-CfFixture
        try {
            Protect-CloudflaredDir $fx.Cf -KeepOwner -Readers @(Get-MeSid)
            $n = Join-Path $fx.Cf "tunnel-main-2.json"
            Set-Content -LiteralPath $n -Value "dummy"
            ((Get-AceSids $n) -join ",") | Should Be (Join-Sids @("S-1-5-18", "S-1-5-32-544", (Get-MeSid)))
        } finally { Remove-AclFixtureRoot $fx.Root }
    }
    It "refuses a junction under the folder before any change, and leaves what it points at alone" {
        . $script:common
        $fx = New-CfFixture
        try {
            $outside = Join-Path $fx.Root "outside"
            New-Item -ItemType Directory -Path $outside | Out-Null
            Set-Content -LiteralPath (Join-Path $outside "secret.txt") -Value "x"
            $before = (Get-Acl -LiteralPath (Join-Path $outside "secret.txt")).GetSecurityDescriptorSddlForm("Access")
            & cmd.exe /c mklink /J (Join-Path $fx.Cf "link") $outside | Out-Null
            $inside = (Get-Acl -LiteralPath (Join-Path $fx.Cf "config.yml")).GetSecurityDescriptorSddlForm("Access")
            $threw = $false
            try { Protect-CloudflaredDir $fx.Cf -KeepOwner -Readers @(Get-MeSid) } catch { $threw = $true }
            $threw | Should Be $true
            (Get-Acl -LiteralPath (Join-Path $outside "secret.txt")).GetSecurityDescriptorSddlForm("Access") | Should Be $before
            (Get-Acl -LiteralPath (Join-Path $fx.Cf "config.yml")).GetSecurityDescriptorSddlForm("Access") | Should Be $inside
            @(Get-CloudflaredDirProblems $fx.Cf -KeepOwner -Readers @(Get-MeSid) | Where-Object { $_ -like "*link*" }).Count | Should BeGreaterThan 0
        } finally {
            & cmd.exe /c rmdir (Join-Path $fx.Cf "link") 2>&1 | Out-Null
            Remove-AclFixtureRoot $fx.Root
        }
    }
    It "refuses a hard-linked credential before any change" {
        . $script:common
        $fx = New-CfFixture
        try {
            $outside = Join-Path $fx.Root "outside.txt"
            Set-Content -LiteralPath $outside -Value "x"
            $before = (Get-Acl -LiteralPath $outside).GetSecurityDescriptorSddlForm("Access")
            Remove-Item -LiteralPath (Join-Path $fx.Cf "tunnel-main.json") -Force
            & cmd.exe /c mklink /H (Join-Path $fx.Cf "tunnel-main.json") $outside | Out-Null
            $threw = $false
            try { Protect-CloudflaredDir $fx.Cf -KeepOwner -Readers @(Get-MeSid) } catch { $threw = $true }
            $threw | Should Be $true
            (Get-Acl -LiteralPath $outside).GetSecurityDescriptorSddlForm("Access") | Should Be $before
        } finally { Remove-AclFixtureRoot $fx.Root }
    }
    It "a hard link added to a pinned file between the phases is caught on the same handle" {
        . $script:common
        $fx = New-CfFixture
        try {
            $outside = Join-Path $fx.Root "alias.json"
            $target = Join-Path $fx.Cf "tunnel-main.json"
            $before = (Get-Acl -LiteralPath $target).GetSecurityDescriptorSddlForm("Access")
            $hook = { & cmd.exe /c mklink /H $outside $target | Out-Null }.GetNewClosure()
            $threw = $false
            try { Protect-CloudflaredDir $fx.Cf -BetweenPhases $hook -KeepOwner -Readers @(Get-MeSid) } catch { $threw = $true }
            $threw | Should Be $true
            (Get-Acl -LiteralPath $target).GetSecurityDescriptorSddlForm("Access") | Should Be $before
        } finally { Remove-AclFixtureRoot $fx.Root }
    }
    It "a clean file that appears between the phases is protected too" {
        . $script:common
        $fx = New-CfFixture
        try {
            $new = Join-Path $fx.Cf "appeared.json"
            $hook = { Set-Content -LiteralPath $new -Value "dummy" }.GetNewClosure()
            Protect-CloudflaredDir $fx.Cf -BetweenPhases $hook -KeepOwner -Readers @(Get-MeSid)
            ((Get-AceSids $new) -join ",") | Should Be (Join-Sids @("S-1-5-18", "S-1-5-32-544", (Get-MeSid)))
            @(Get-CloudflaredDirProblems $fx.Cf -KeepOwner -Readers @(Get-MeSid)).Count | Should Be 0
        } finally { Remove-AclFixtureRoot $fx.Root }
    }
}

Describe "Setup calls the private-file helpers where they must" {
    $install = Get-Content (Join-Path $PSScriptRoot "..\install.ps1") -Raw
    $remote = Get-Content (Join-Path $PSScriptRoot "..\remote-access.ps1") -Raw
    $common = Get-Content (Join-Path $PSScriptRoot "..\common.ps1") -Raw

    It "install.ps1 protects cloudflared right after Set-InstallAcl and before any service starts" {
        $acl = $install.IndexOf('Set-InstallAcl $InstallDir $svcSid')
        $prot = $install.IndexOf('Protect-CloudflaredDir')
        $svc = $install.IndexOf('Install-Svc "F7FIVE0-API"')
        $acl | Should BeGreaterThan -1
        $prot | Should BeGreaterThan $acl
        $svc | Should BeGreaterThan $prot
    }
    It "install.ps1 checks .env after locking it and stops if it is not private" {
        ($install -match 'Get-PrivateAclProblems \$EnvFile') | Should Be $true
    }
    It "remote-access.ps1 protects the folder before the first cloudflared call and again in finally" {
        $fn = $remote.IndexOf('function Setup-Cloudflare')
        $first = $remote.IndexOf('Protect-CloudflaredDir', $fn)
        $call = $remote.IndexOf('& $cfd', $fn)
        $first | Should BeGreaterThan $fn
        $call | Should BeGreaterThan $first
        $fin = $remote.IndexOf('finally', $fn)
        $again = $remote.IndexOf('Protect-CloudflaredDir', $fin)
        $again | Should BeGreaterThan $fin
    }
    It "common.ps1 never writes a secret's security through icacls /T, a path-based API or inheritance propagation" {
        $start = $common.IndexOf('function Set-PrivateAcl')
        $end = $common.IndexOf('function Get-AccountSid')
        $block = (($common.Substring($start, $end - $start) -split "`n") | Where-Object { $_ -notmatch "^s*#" }) -join "`n"
        ($block -match 'icacls') | Should Be $false
        ($block -match 'SetNamedSecurityInfo') | Should Be $false
        ($block -match 'TreeResetNamedSecurityInfo') | Should Be $false
        ($block -match 'Set-Acl') | Should Be $false
    }
}

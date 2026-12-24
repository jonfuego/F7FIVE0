# Pester tests for the copies of secrets that live outside .env: the NSSM settings of each F7FIVE0
# service (registry Parameters key: AppEnvironmentExtra, AppParameters) and the Caddyfile.
#
# The bug these guard: Setup locked .env and the cloudflared folder, but the web service's
# TRUSTED_PROXY_SECRET sat in HKLM\SYSTEM\CurrentControlSet\Services\F7FIVE0-Web\Parameters (readable by
# every local account, inherited from the Services key), and the same secret sat in the Caddyfile under
# the Users-readable install folder. A token-mode tunnel's Cloudflare token sat in AppParameters.
#
# Written to run in BOTH Pester 3.4 and Pester 5.1: no Should (the dashless form is gone in 5, the dashed
# form is not in 3.4); each It dot-sources what it needs and asserts with Assert-That (a throw fails the
# It in both). Needs no admin rights: registry fixtures live under HKCU, folders under %TEMP%, and every
# call that changes an owner uses -KeepOwner (the elevated VM run covers owner changes). Windows
# PowerShell 5.1 and pwsh 7 compatible, ASCII only.
# Run: scripts\tests\run-pester.ps1 -Path installer/tests/secret-copies.Tests.ps1 [-PesterModule <5.1 Pester.psd1>]

Describe "Protect-ServiceParameters (the NSSM settings key)" {
    It "an old layout (Users read inherited) is reported, then repaired: Users gone, the key and its subkeys private" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $fx = New-RegFixture
        $me = Get-MeSid
        try {
            $sub = "$($fx.Services)\F7TEST-Web\Parameters"
            $before = @(Get-ServiceParametersProblems "F7TEST-Web" @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            Assert-That ($before.Count -gt 0) "the fixture should look exposed first (Users read, inherited)"
            Assert-That ((Get-RegAceSids $sub) -contains "S-1-5-32-545") "Users has an entry before"
            $r = Protect-ServiceParameters "F7TEST-Web" @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services
            Assert-That ($r -eq $true) "it reports the key was protected"
            foreach ($k in @($sub, "$sub\AppExit")) {
                $sids = Get-RegAceSids $k
                Assert-That (-not ($sids -contains "S-1-5-32-545")) "Users is gone from $k"
                Assert-That ((($sids | Sort-Object -Unique) -join ",") -eq ((@("S-1-5-18", "S-1-5-32-544", $me) | Sort-Object -Unique) -join ",")) "only SYSTEM, Administrators and the reader on $k (got $($sids -join ','))"
            }
            $after = @(Get-ServiceParametersProblems "F7TEST-Web" @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            Assert-That ($after.Count -eq 0) ("no problems left, got: " + ($after -join "; "))
        } finally { Remove-RegFixture $fx }
    }

    It "keeps the values (the service still reads them) and hands them to the named reader only" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $fx = New-RegFixture
        $me = Get-MeSid
        try {
            [void](Protect-ServiceParameters "F7TEST-Web" @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            $k = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey("$($fx.Services)\F7TEST-Web\Parameters", $false)
            try {
                $env1 = @($k.GetValue("AppEnvironmentExtra"))
                Assert-That ($env1.Count -eq 2) "both environment lines are still there"
                Assert-That ($env1[1] -like "TRUSTED_PROXY_SECRET=*") "the proxy line is intact"
            } finally { $k.Close() }
            # Without the reader named, the same key is a problem (an account that is not the service's own).
            $strangers = @(Get-ServiceParametersProblems "F7TEST-Web" @() -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            Assert-That ($strangers.Count -gt 0) "an entry for an account that is not a named reader is a problem"
        } finally { Remove-RegFixture $fx }
    }

    It "removes a stale explicit Everyone entry and an inheritance-disabled Users entry on a subkey" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $fx = New-RegFixture
        $me = Get-MeSid
        try {
            $sub = "$($fx.Services)\F7TEST-Web\Parameters\AppExit"
            $k = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey($sub, [Microsoft.Win32.RegistryKeyPermissionCheck]::ReadWriteSubTree, [System.Security.AccessControl.RegistryRights]"ChangePermissions, ReadPermissions")
            try {
                $sec = Get-FxSecurity $k
                $sec.SetAccessRuleProtection($true, $true)
                foreach ($s in @("S-1-1-0", "S-1-5-32-545")) {
                    $sec.AddAccessRule((New-Object System.Security.AccessControl.RegistryAccessRule((New-Object System.Security.Principal.SecurityIdentifier($s)), [System.Security.AccessControl.RegistryRights]::ReadKey, [System.Security.AccessControl.AccessControlType]::Allow)))
                }
                Set-FxSecurity $k $sec
            } finally { $k.Close() }
            Assert-That ((Get-RegAceSids $sub) -contains "S-1-1-0") "Everyone is on the subkey before"
            [void](Protect-ServiceParameters "F7TEST-Web" @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            $sids = Get-RegAceSids $sub
            Assert-That (-not ($sids -contains "S-1-1-0")) "Everyone is gone"
            Assert-That (-not ($sids -contains "S-1-5-32-545")) "Users is gone"
        } finally { Remove-RegFixture $fx }
    }

    It "its entries pass down to keys created under it later (so AppExit, set after the lock, is private from its first moment)" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $fx = New-RegFixture
        $me = Get-MeSid
        try {
            [void](Protect-ServiceParameters "F7TEST-Web" @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            $k = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey("$($fx.Services)\F7TEST-Web\Parameters", [Microsoft.Win32.RegistryKeyPermissionCheck]::ReadSubTree, [System.Security.AccessControl.RegistryRights]"ReadPermissions")
            try { $sec = Get-FxSecurity $k } finally { $k.Close() }
            $rules = @($sec.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier]))
            Assert-That ($rules.Count -ge 3) "Administrators, SYSTEM and the reader have entries"
            foreach ($r in $rules) {
                Assert-That (([int]$r.InheritanceFlags -band 1) -eq 1) "the entry for $($r.IdentityReference.Value) is inherited by subkeys"
            }
            Assert-That ($sec.AreAccessRulesProtected) "the key takes nothing from the Services key above it"
        } finally { Remove-RegFixture $fx }
    }

    It "gives a service account read only: a reader that can write is a problem" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $fx = New-RegFixture
        try {
            [void](Protect-ServiceParameters "F7TEST-Web" @("S-1-5-19", (Get-MeSid)) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            Assert-That ((Get-RegAceSids "$($fx.Services)\F7TEST-Web\Parameters") -contains "S-1-5-19") "the service account has an entry"
            $ok = @(Get-ServiceParametersProblems "F7TEST-Web" @("S-1-5-19", (Get-MeSid)) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            Assert-That ($ok.Count -eq 0) "read only is fine"
            # Add a write entry for that reader and the checker must say so.
            $k = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey("$($fx.Services)\F7TEST-Web\Parameters", [Microsoft.Win32.RegistryKeyPermissionCheck]::ReadWriteSubTree, [System.Security.AccessControl.RegistryRights]"ChangePermissions, ReadPermissions")
            try {
                $sec = Get-FxSecurity $k
                $sec.AddAccessRule((New-Object System.Security.AccessControl.RegistryAccessRule((New-Object System.Security.Principal.SecurityIdentifier("S-1-5-19")), [System.Security.AccessControl.RegistryRights]::SetValue, [System.Security.AccessControl.AccessControlType]::Allow)))
                Set-FxSecurity $k $sec
            } finally { $k.Close() }
            $bad = @(Get-ServiceParametersProblems "F7TEST-Web" @("S-1-5-19", (Get-MeSid)) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            Assert-That ($bad.Count -gt 0) "a reader that can write is reported"
        } finally { Remove-RegFixture $fx }
    }

    It "reports a deny entry as a problem" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $fx = New-RegFixture
        $me = Get-MeSid
        try {
            [void](Protect-ServiceParameters "F7TEST-Web" @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            $k = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey("$($fx.Services)\F7TEST-Web\Parameters", [Microsoft.Win32.RegistryKeyPermissionCheck]::ReadWriteSubTree, [System.Security.AccessControl.RegistryRights]"ChangePermissions, ReadPermissions")
            try {
                $sec = Get-FxSecurity $k
                $sec.AddAccessRule((New-Object System.Security.AccessControl.RegistryAccessRule((New-Object System.Security.Principal.SecurityIdentifier("S-1-5-32-545")), [System.Security.AccessControl.RegistryRights]::Delete, [System.Security.AccessControl.AccessControlType]::Deny)))
                Set-FxSecurity $k $sec
            } finally { $k.Close() }
            $bad = @(Get-ServiceParametersProblems "F7TEST-Web" @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            Assert-That ($bad.Count -gt 0) "a deny entry is reported"
        } finally { Remove-RegFixture $fx }
    }

    It "is the same on a second run" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $fx = New-RegFixture
        $me = Get-MeSid
        try {
            $sub = "$($fx.Services)\F7TEST-Web\Parameters"
            [void](Protect-ServiceParameters "F7TEST-Web" @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            $a = Get-RegSddl $sub
            [void](Protect-ServiceParameters "F7TEST-Web" @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            Assert-That ((Get-RegSddl $sub) -eq $a) "the second run changes nothing"
        } finally { Remove-RegFixture $fx }
    }

    It "a service with no settings key returns false and changes nothing" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $fx = New-RegFixture
        try {
            $r = Protect-ServiceParameters "F7TEST-Nothing" @() -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services
            Assert-That ($r -eq $false) "no key, no work"
            $p = @(Get-ServiceParametersProblems "F7TEST-Nothing" @() -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            Assert-That ($p.Count -eq 0) "a missing key is not a problem"
            Assert-That ((Get-ServiceReaderSids "F7TEST-Nothing").Count -eq 0) "an unregistered service has no reader account"
        } finally { Remove-RegFixture $fx }
    }

    It "locks every F7FIVE0 service in the list, not only the web one" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $names = @("F7FIVE0-API", "F7FIVE0-Stream", "F7FIVE0-Web", "F7FIVE0-Tunnel", "F7FIVE0-Proxy")
        Assert-That ((($script:F7ServiceNames | Sort-Object) -join ",") -eq (($names | Sort-Object) -join ",")) "the list is the five services Setup registers"
        $fx = New-RegFixture $names
        $me = Get-MeSid
        try {
            foreach ($n in $names) {
                Assert-That (@(Get-ServiceParametersProblems $n @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services).Count -gt 0) "$n looks exposed first"
                [void](Protect-ServiceParameters $n @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
                Assert-That (@(Get-ServiceParametersProblems $n @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services).Count -eq 0) "$n is private after"
            }
        } finally { Remove-RegFixture $fx }
    }
}

Describe "Protect-CaddyFile (the Caddyfile holds the proxy secret)" {
    It "an existing Caddyfile under a Users-readable folder is repaired" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $root = New-TempFolder
        try {
            & icacls $root /grant "*S-1-5-32-545:(OI)(CI)(RX)" | Out-Null
            $f = Join-Path $root "Caddyfile"
            Set-Content -LiteralPath $f -Value "header_up X-F7five0-Proxy dummy-proxy-secret"
            Assert-That (@(Get-PrivateAclProblems $f @((Get-MeSid)) -KeepOwner).Count -gt 0) "exposed first"
            $r = Protect-CaddyFile $f @((Get-MeSid)) -KeepOwner
            Assert-That ($r -eq $true) "reports it protected the file"
            Assert-That (@(Get-PrivateAclProblems $f @((Get-MeSid)) -KeepOwner).Count -eq 0) "private after"
            Assert-That (-not ((Get-Acl -LiteralPath $f).Access | Where-Object { $_.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value -eq "S-1-5-32-545" })) "Users has no entry"
        } finally { Remove-TempFolder $root }
    }

    It "-Create makes the file private BEFORE the secret is written, and writing keeps it private" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $root = New-TempFolder
        try {
            & icacls $root /grant "*S-1-5-32-545:(OI)(CI)(RX)" | Out-Null
            $f = Join-Path $root "Caddyfile"
            $r = Protect-CaddyFile $f @((Get-MeSid)) -Create -KeepOwner
            Assert-That ($r -eq $true) "created and protected"
            Assert-That ((Get-Item -LiteralPath $f).Length -eq 0) "nothing written yet: the file was locked while empty"
            Assert-That (@(Get-PrivateAclProblems $f @((Get-MeSid)) -KeepOwner).Count -eq 0) "private while empty"
            # Setup runs elevated and writes the text as Administrators. A non-elevated token cannot
            # write here (it is only a reader), so that step runs only when this window is elevated; the
            # next test proves that writing over an existing file keeps its entries.
            $id = [Security.Principal.WindowsIdentity]::GetCurrent()
            if (([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
                [IO.File]::WriteAllText($f, "x.example {`r`n    reverse_proxy 127.0.0.1:3001 {`r`n        header_up X-F7five0-Proxy dummy-proxy-secret`r`n    }`r`n}`r`n", (New-Object Text.UTF8Encoding($false)))
                Assert-That (@(Get-PrivateAclProblems $f @((Get-MeSid)) -KeepOwner).Count -eq 0) "still private after the text is written"
                Assert-That ((Get-Content -LiteralPath $f -Raw) -like "*dummy-proxy-secret*") "the text is there for the reader"
            }
        } finally { Remove-TempFolder $root }
    }

    It "writing text over an existing locked file keeps its entries (the .NET call Setup uses)" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $root = New-TempFolder
        try {
            & icacls $root /grant "*S-1-5-32-545:(OI)(CI)(RX)" | Out-Null
            $f = Join-Path $root "Caddyfile"
            [IO.File]::WriteAllBytes($f, [byte[]]@())
            & icacls $f /inheritance:r /grant:r "$($env:USERNAME):(F)" | Out-Null
            $before = (Get-Acl -LiteralPath $f).GetSecurityDescriptorSddlForm("Access")
            [IO.File]::WriteAllText($f, "header_up X-F7five0-Proxy dummy-proxy-secret", (New-Object Text.UTF8Encoding($false)))
            Assert-That ((Get-Acl -LiteralPath $f).GetSecurityDescriptorSddlForm("Access") -eq $before) "the entries did not change"
            Assert-That (-not ((Get-Acl -LiteralPath $f).GetSecurityDescriptorSddlForm("Access") -match "S-1-5-32-545|;;;BU")) "Users did not come back"
        } finally { Remove-TempFolder $root }
    }

    It "no Caddyfile and no -Create: returns false, creates nothing" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $root = New-TempFolder
        try {
            $f = Join-Path $root "Caddyfile"
            Assert-That ((Protect-CaddyFile $f @()) -eq $false) "false"
            Assert-That (-not (Test-Path -LiteralPath $f)) "nothing was created"
        } finally { Remove-TempFolder $root }
    }

    It "refuses a hard-linked Caddyfile and leaves the other name alone" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $root = New-TempFolder
        try {
            $outside = Join-Path $root "outside.txt"
            Set-Content -LiteralPath $outside -Value "x"
            $f = Join-Path $root "Caddyfile"
            & cmd.exe /c mklink /H "$f" "$outside" | Out-Null
            $before = (Get-Acl -LiteralPath $outside).GetSecurityDescriptorSddlForm("Access")
            $threw = ""
            try { [void](Protect-CaddyFile $f @() -KeepOwner) } catch { $threw = "$_" }
            Assert-That ($threw -like "*hard link*") "a hard link stops it (got: $threw)"
            Assert-That ((Get-Acl -LiteralPath $outside).GetSecurityDescriptorSddlForm("Access") -eq $before) "the other name was not touched"
        } finally { Remove-TempFolder $root }
    }
}

Describe "Test-EnvLockdown.ps1 covers the service settings and the Caddyfile" {
    It "FAILs while the service settings key or the Caddyfile is readable by Users, PASSes after the lockdown" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $fx = New-RegFixture
        $root = New-TempFolder
        $me = Get-MeSid
        try {
            & icacls $root /grant "*S-1-5-32-545:(OI)(CI)(RX)" | Out-Null
            New-Item -ItemType Directory -Path (Join-Path $root "caddy") | Out-Null
            $envFile = Join-Path $root ".env"
            Set-Content -LiteralPath $envFile -Value "JWT_SECRET=dummy"
            Set-PrivateAcl $envFile @($me) -KeepOwner
            $caddyFile = Join-Path (Join-Path $root "caddy") "Caddyfile"
            Set-Content -LiteralPath $caddyFile -Value "header_up X-F7five0-Proxy dummy-proxy-secret"

            $bad = Invoke-LockdownForTest $root $fx
            Assert-That ($bad.Code -eq 1) "exit code 1 while exposed (got $($bad.Code))"
            Assert-That ($bad.Text -match "FAIL F7TEST-Web service settings") "the service settings line fails"
            Assert-That ($bad.Text -match "FAIL Caddyfile is private") "the Caddyfile line fails"
            Assert-That ($bad.Text -notmatch "dummy-proxy-secret") "it never prints a secret value"

            [void](Protect-ServiceParameters "F7TEST-Web" @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            [void](Protect-CaddyFile $caddyFile @($me) -KeepOwner)
            $good = Invoke-LockdownForTest $root $fx
            Assert-That ($good.Code -eq 0) "exit code 0 after the lockdown (got $($good.Code)): $($good.Text)"
            Assert-That ($good.Text -match "PASS F7TEST-Web service settings") "the service settings line passes"
            Assert-That ($good.Text -match "PASS Caddyfile is private") "the Caddyfile line passes"
            Assert-That ($good.Text -match "RESULT PASS") "result PASS"
        } finally { Remove-RegFixture $fx; Remove-TempFolder $root }
    }
}

Describe "Where Setup calls the lockdown" {
    It "install.ps1 locks the service settings and the Caddyfile after Set-InstallAcl and before any service is registered" {
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $install = Get-Content (Join-Path $PSScriptRoot "..\install.ps1") -Raw
        $acl = $install.IndexOf('Set-InstallAcl $InstallDir $svcSid')
        $prot = $install.IndexOf('Protect-ServiceParameters $svcName')
        $cad = $install.IndexOf('Protect-CaddyFile $caddyFile')
        $svc = $install.IndexOf('Install-Svc "F7FIVE0-API"')
        Assert-That ($acl -ge 0) "Set-InstallAcl call found"
        Assert-That ($prot -gt $acl) "Protect-ServiceParameters comes after Set-InstallAcl"
        Assert-That ($cad -gt $acl) "Protect-CaddyFile comes after Set-InstallAcl"
        Assert-That ($svc -gt $prot -and $svc -gt $cad) "both come before the first Install-Svc"
    }
    It "Install-Svc locks the settings key before it writes AppParameters or the environment, and checks it again after" {
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $common = Get-Content (Join-Path $PSScriptRoot "..\common.ps1") -Raw
        $fn = $common.IndexOf('function Install-Svc')
        $end = $common.IndexOf('function Remove-Svc')
        $body = $common.Substring($fn, $end - $fn)
        $first = $body.IndexOf('Protect-ServiceParameters')
        $params = $body.IndexOf('set $Name AppParameters')
        $envSet = $body.IndexOf('set $Name AppEnvironmentExtra')
        $last = $body.LastIndexOf('Protect-ServiceParameters')
        Assert-That ($first -ge 0) "Install-Svc calls Protect-ServiceParameters"
        Assert-That ($params -gt $first) "locked before AppParameters is written"
        Assert-That ($envSet -gt $first) "locked before AppEnvironmentExtra is written"
        Assert-That ($last -gt $envSet) "checked again after AppEnvironmentExtra is written"
    }
    It "remote-access.ps1 creates the Caddyfile private before the secret goes in, and rechecks it once the service exists" {
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $remote = Get-Content (Join-Path $PSScriptRoot "..\remote-access.ps1") -Raw
        $create = $remote.IndexOf('Protect-CaddyFile $caddyfile @(Get-ServiceReaderSids "F7FIVE0-Proxy") -Create')
        $write = $remote.IndexOf('WriteAllText($caddyfile')
        $svc = $remote.IndexOf('Install-Svc "F7FIVE0-Proxy"')
        $again = $remote.IndexOf('Protect-CaddyFile $caddyfile', $svc)
        Assert-That ($create -ge 0) "-Create call found"
        Assert-That ($write -gt $create) "private file first, text second"
        Assert-That ($again -gt $svc) "checked again after Install-Svc"
    }
    It "Test-EnvLockdown.ps1 checks the registry settings of every service and the Caddyfile" {
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $t = Get-Content (Join-Path $PSScriptRoot "Test-EnvLockdown.ps1") -Raw
        Assert-That ($t -match 'Get-ServiceParametersProblems') "registry check present"
        Assert-That ($t -match 'F7FIVE0-Proxy') "the proxy service is in the list"
        Assert-That ($t -match 'Caddyfile') "Caddyfile check present"
    }
    It "the new code never writes security through icacls /T, Set-Acl or a path-based API" {
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $common = Get-Content (Join-Path $PSScriptRoot "..\common.ps1") -Raw
        $start = $common.IndexOf('$script:F7ServiceNames')
        $end = $common.IndexOf('function Set-InstallAcl')
        Assert-That ($start -ge 0 -and $end -gt $start) "block found"
        $block = (($common.Substring($start, $end - $start) -split "`n") | Where-Object { $_ -notmatch '^\s*#' }) -join "`n"
        Assert-That ($block -notmatch 'icacls') "no icacls"
        Assert-That ($block -notmatch 'SetNamedSecurityInfo') "no SetNamedSecurityInfo"
        Assert-That ($block -notmatch 'TreeResetNamedSecurityInfo') "no TreeResetNamedSecurityInfo"
        Assert-That ($block -notmatch 'Set-Acl') "no Set-Acl"
        Assert-That ($block -notmatch 'Set-ItemProperty') "no Set-ItemProperty on a secret"
    }
}

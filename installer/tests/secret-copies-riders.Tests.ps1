# Pester tests for the 1.0.26 review riders on the secrets lockdown (Checker SF + Sentinel N-1/N-2/NITs):
#   - Caddy's data folder (TLS private keys, caddy\autosave.json with the saved config and the proxy
#     secret) is private like the Caddyfile, and Test-EnvLockdown.ps1 checks it
#   - the "reader can write" check also catches generic write rights (GENERIC_WRITE, GENERIC_ALL)
#   - the registry walk reports keys below its depth limit instead of silently stopping
#   - the test helper really deletes a locked fixture folder (no f7sec-* folders left in %TEMP%)
#
# Same rules as secret-copies.Tests.ps1: Pester 3.4 and 5.1, no Should, helpers dot-sourced inside each
# It, no admin rights needed (-KeepOwner everywhere; the VM run covers owner changes), ASCII only.
# Run: scripts\tests\run-pester.ps1 -Path installer/tests/secret-copies-riders.Tests.ps1

Describe "Caddy data folder (TLS keys and autosave.json)" {
    It "an old layout (Users read, inherited) is reported, then repaired on the folder and every file in it" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $root = New-TempFolder
        $me = Get-MeSid
        try {
            & icacls $root /grant "*S-1-5-32-545:(OI)(CI)(RX)" | Out-Null
            $data = New-CaddyDataFixture $root
            $before = @(Get-CaddyDataProblems $data @($me) -KeepOwner)
            Assert-That ($before.Count -gt 0) "the fixture looks exposed first"
            Assert-That ((Get-FileAceSids $data) -contains "S-1-5-32-545") "Users has an entry on the folder before"
            $r = Protect-CaddyDataDir $data @($me) -KeepOwner
            Assert-That ($r -eq $true) "it reports the folder was protected"
            foreach ($p in @($data, (Join-Path $data "caddy\autosave.json"), (Join-Path $data "caddy\certificates\acme\site\site.key"))) {
                $sids = Get-FileAceSids $p
                Assert-That (-not ($sids -contains "S-1-5-32-545")) "Users is gone from $p"
                Assert-That ((($sids | Sort-Object -Unique) -join ",") -eq ((@("S-1-5-18", "S-1-5-32-544", $me) | Sort-Object -Unique) -join ",")) "only SYSTEM, Administrators and the service account on $p (got $($sids -join ','))"
            }
            $after = @(Get-CaddyDataProblems $data @($me) -KeepOwner)
            Assert-That ($after.Count -eq 0) ("no problems left, got: " + ($after -join "; "))
        } finally { Remove-TempFolder $root }
    }

    It "a file Caddy writes later inherits the private entries, and that is not a problem" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $root = New-TempFolder
        $me = Get-MeSid
        try {
            & icacls $root /grant "*S-1-5-32-545:(OI)(CI)(RX)" | Out-Null
            $data = New-CaddyDataFixture $root
            [void](Protect-CaddyDataDir $data @($me) -KeepOwner)
            $new = Join-Path $data "caddy\certificates\acme\site\renewed.key"
            Set-Content -LiteralPath $new -Value "dummy-renewed-key"
            Assert-That (-not ((Get-FileAceSids $new) -contains "S-1-5-32-545")) "the new file has no Users entry"
            $p = @(Get-CaddyDataProblems $data @($me) -KeepOwner)
            Assert-That ($p.Count -eq 0) ("an inherited private entry is fine, got: " + ($p -join "; "))
            # ... but the folder itself must not inherit from above.
            $acl = Get-Acl -LiteralPath $data
            Assert-That ($acl.AreAccessRulesProtected) "the data\caddy folder takes nothing from the folder above it"
        } finally { Remove-TempFolder $root }
    }

    It "the service account gets modify (Caddy renews certificates), never full control; extra entries are reported" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $root = New-TempFolder
        $me = Get-MeSid
        try {
            $data = New-CaddyDataFixture $root
            [void](Protect-CaddyDataDir $data @($me) -KeepOwner)
            $mine = @((Get-Acl -LiteralPath $data).Access | Where-Object { $_.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value -eq $me })
            Assert-That ($mine.Count -ge 1) "the service account has an entry"
            $bits = [int]$mine[0].FileSystemRights
            Assert-That (($bits -band [int][System.Security.AccessControl.FileSystemRights]::WriteData) -ne 0) "it can write (Caddy stores its renewed certificates here)"
            Assert-That (($bits -band [int][System.Security.AccessControl.FileSystemRights]::ChangePermissions) -eq 0) "it cannot change permissions"
            Assert-That (($bits -band [int][System.Security.AccessControl.FileSystemRights]::TakeOwnership) -eq 0) "it cannot take ownership"
            # An account that is not the service account is a problem.
            $stranger = @(Get-CaddyDataProblems $data @() -KeepOwner)
            Assert-That ($stranger.Count -gt 0) "an entry for an account that is not named is a problem"
            # The service account with full control (it could rewrite the entries) is a problem.
            & icacls $data /grant "*${me}:(F)" | Out-Null
            $full = @(Get-CaddyDataProblems $data @($me) -KeepOwner)
            Assert-That (@($full | Where-Object { $_ -like "*change*" -or $_ -like "*owner*" -or $_ -like "*permissions*" }).Count -gt 0) ("full control is reported, got: " + ($full -join "; "))
        } finally { Remove-TempFolder $root }
    }

    It "reports a deny entry and a hard-linked file" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $root = New-TempFolder
        $me = Get-MeSid
        try {
            $data = New-CaddyDataFixture $root
            [void](Protect-CaddyDataDir $data @($me) -KeepOwner)
            & icacls (Join-Path $data "caddy\autosave.json") /deny "*S-1-5-32-545:(WD)" | Out-Null
            $deny = @(Get-CaddyDataProblems $data @($me) -KeepOwner)
            Assert-That (@($deny | Where-Object { $_ -like "*deny entry*" }).Count -gt 0) ("a deny entry is reported, got: " + ($deny -join "; "))
        } finally { Remove-TempFolder $root }
        $root2 = New-TempFolder
        try {
            $data2 = New-CaddyDataFixture $root2
            $outside = Join-Path $root2 "outside.txt"
            Set-Content -LiteralPath $outside -Value "x"
            & cmd.exe /c mklink /H (Join-Path $data2 "caddy\linked.key") $outside | Out-Null
            $before = (Get-Acl -LiteralPath $outside).GetSecurityDescriptorSddlForm("Access")
            $threw = ""
            try { [void](Protect-CaddyDataDir $data2 @($me) -KeepOwner) } catch { $threw = "$_" }
            Assert-That ($threw -like "*hard link*") "a hard link stops it (got: $threw)"
            Assert-That ((Get-Acl -LiteralPath $outside).GetSecurityDescriptorSddlForm("Access") -eq $before) "the other name was not touched"
        } finally { Remove-TempFolder $root2 }
    }

    It "no folder and no -Create: false and nothing made; -Create makes it private; a second run changes nothing" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $root = New-TempFolder
        $me = Get-MeSid
        try {
            & icacls $root /grant "*S-1-5-32-545:(OI)(CI)(RX)" | Out-Null
            $data = Join-Path $root "caddy"
            Assert-That ((Protect-CaddyDataDir $data @($me) -KeepOwner) -eq $false) "false when there is no folder"
            Assert-That (-not (Test-Path -LiteralPath $data)) "nothing was created"
            Assert-That ((Protect-CaddyDataDir $data @($me) -KeepOwner -Create) -eq $true) "-Create makes it"
            Assert-That (-not ((Get-FileAceSids $data) -contains "S-1-5-32-545")) "private from the first moment (Users has no entry)"
            Assert-That (@(Get-CaddyDataProblems $data @($me) -KeepOwner).Count -eq 0) "no problems"
            $a = (Get-Acl -LiteralPath $data).GetSecurityDescriptorSddlForm("Access")
            [void](Protect-CaddyDataDir $data @($me) -KeepOwner)
            Assert-That ((Get-Acl -LiteralPath $data).GetSecurityDescriptorSddlForm("Access") -eq $a) "the second run changes nothing"
        } finally { Remove-TempFolder $root }
    }
}

Describe "Test-EnvLockdown.ps1 checks the Caddy data folder" {
    It "FAILs while data\caddy or autosave.json is readable by Users, PASSes after the lockdown" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $fx = New-RegFixture
        $root = New-TempFolder
        $me = Get-MeSid
        try {
            & icacls $root /grant "*S-1-5-32-545:(OI)(CI)(RX)" | Out-Null
            $envFile = Join-Path $root ".env"
            Set-Content -LiteralPath $envFile -Value "JWT_SECRET=dummy"
            Set-PrivateAcl $envFile @($me) -KeepOwner
            [void](Protect-ServiceParameters "F7TEST-Web" @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            New-Item -ItemType Directory -Path (Join-Path $root "data") | Out-Null
            $data = New-CaddyDataFixture (Join-Path $root "data") "caddy"

            $bad = Invoke-LockdownForTest $root $fx
            Assert-That ($bad.Code -eq 1) "exit code 1 while exposed (got $($bad.Code)): $($bad.Text)"
            Assert-That ($bad.Text -match "FAIL Caddy data folder") "the data folder line fails"
            Assert-That ($bad.Text -match "FAIL Caddy autosave.json") "the autosave.json line fails"
            Assert-That ($bad.Text -notmatch "dummy-proxy-secret") "it never prints a secret value"

            [void](Protect-CaddyDataDir $data @($me) -KeepOwner)
            $good = Invoke-LockdownForTest $root $fx
            Assert-That ($good.Code -eq 0) "exit code 0 after the lockdown (got $($good.Code)): $($good.Text)"
            Assert-That ($good.Text -match "PASS Caddy data folder") "the data folder line passes"
            Assert-That ($good.Text -match "PASS Caddy autosave.json") "the autosave.json line passes"
            Assert-That ($good.Text -match "RESULT PASS") "result PASS"
        } finally { Remove-RegFixture $fx; Remove-TempFolder $root }
    }

    It "an install with no Caddy data folder is not a failure" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $fx = New-RegFixture
        $root = New-TempFolder
        $me = Get-MeSid
        try {
            $envFile = Join-Path $root ".env"
            Set-Content -LiteralPath $envFile -Value "JWT_SECRET=dummy"
            Set-PrivateAcl $envFile @($me) -KeepOwner
            [void](Protect-ServiceParameters "F7TEST-Web" @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            $r = Invoke-LockdownForTest $root $fx
            Assert-That ($r.Code -eq 0) "exit code 0 (got $($r.Code)): $($r.Text)"
            Assert-That ($r.Text -match "INFO no Caddy data folder") "it says there is none"
        } finally { Remove-RegFixture $fx; Remove-TempFolder $root }
    }
}

Describe "Where Setup locks the Caddy data folder" {
    It "install.ps1 locks it right after the Caddyfile, before the first Install-Svc" {
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $install = Get-Content (Join-Path $PSScriptRoot "..\install.ps1") -Raw
        $cad = $install.IndexOf('Protect-CaddyFile $caddyFile')
        $dat = $install.IndexOf('Protect-CaddyDataDir')
        $svc = $install.IndexOf('Install-Svc "F7FIVE0-API"')
        Assert-That ($dat -gt $cad -and $cad -ge 0) "Protect-CaddyDataDir comes after Protect-CaddyFile"
        Assert-That ($svc -gt $dat) "and before the first Install-Svc"
    }
    It "remote-access.ps1 creates it private before Caddy runs, and rechecks it once the service account is known" {
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $remote = Get-Content (Join-Path $PSScriptRoot "..\remote-access.ps1") -Raw
        $first = $remote.IndexOf('Protect-CaddyDataDir $caddyData')
        $svc = $remote.IndexOf('Install-Svc "F7FIVE0-Proxy"')
        $again = $remote.IndexOf('Protect-CaddyDataDir $caddyData', $svc)
        $start = $remote.IndexOf('Start-Service -Name "F7FIVE0-Proxy"')
        Assert-That ($first -ge 0) "called before the service is installed"
        Assert-That ($svc -gt $first) "first call comes before Install-Svc"
        Assert-That ($again -gt $svc) "checked again after Install-Svc"
        Assert-That ($start -gt $again) "and before the service starts"
    }
}

Describe "Generic write rights count as write" {
    It "an inherit-only registry reader entry holding GENERIC_WRITE or GENERIC_ALL is reported (the system keeps generic bits on entries that do not apply to the key itself)" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        foreach ($bits in @(1073741824, 268435456)) {
            $fx = New-RegFixture
            try {
                [void](Protect-ServiceParameters "F7TEST-Web" @("S-1-5-19", (Get-MeSid)) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
                $ok = @(Get-ServiceParametersProblems "F7TEST-Web" @("S-1-5-19", (Get-MeSid)) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
                Assert-That ($ok.Count -eq 0) "read only is fine first"
                $k = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey("$($fx.Services)\F7TEST-Web\Parameters", [Microsoft.Win32.RegistryKeyPermissionCheck]::ReadWriteSubTree, [System.Security.AccessControl.RegistryRights]"ChangePermissions, ReadPermissions")
                try {
                    $sec = Get-FxSecurity $k
                    $sec.AddAccessRule((New-Object System.Security.AccessControl.RegistryAccessRule((New-Object System.Security.Principal.SecurityIdentifier("S-1-5-19")), [System.Enum]::ToObject([System.Security.AccessControl.RegistryRights], [int]$bits), [System.Security.AccessControl.InheritanceFlags]::ContainerInherit, [System.Security.AccessControl.PropagationFlags]::InheritOnly, [System.Security.AccessControl.AccessControlType]::Allow)))
                    Set-FxSecurity $k $sec
                } finally { $k.Close() }
                $bad = @(Get-ServiceParametersProblems "F7TEST-Web" @("S-1-5-19", (Get-MeSid)) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
                Assert-That (@($bad | Where-Object { $_ -like "*can write it*" }).Count -gt 0) ("generic right $bits is reported as write, got: " + ($bad -join "; "))
            } finally { Remove-RegFixture $fx }
        }
    }

    It "an inherit-only folder reader entry holding GENERIC_WRITE or GENERIC_ALL is reported" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $root = New-TempFolder
        $me = Get-MeSid
        try {
            foreach ($right in @("GW", "GA")) {
                $d = Join-Path $root "d$right"
                New-Item -ItemType Directory -Path $d | Out-Null
                Protect-CloudflaredDir $d -KeepOwner -Readers @($me, "S-1-5-19")
                Assert-That (@(Get-PrivateAclProblems $d @($me, "S-1-5-19") -KeepOwner).Count -eq 0) "read only is fine first"
                Add-GenericFolderAce $d "S-1-5-19" $right
                $bad = @(Get-PrivateAclProblems $d @($me, "S-1-5-19") -KeepOwner)
                Assert-That (@($bad | Where-Object { $_ -like "*can write it*" }).Count -gt 0) ("generic right $right is reported as write, got: " + ($bad -join "; "))
            }
        } finally { Remove-TempFolder $root }
    }
}

Describe "The registry walk reports what it does not cover" {
    It "a normal layout (a few levels) has no depth problem" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $fx = New-RegFixture
        $me = Get-MeSid
        try {
            [void](Protect-ServiceParameters "F7TEST-Web" @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            $clean = @(Get-ServiceParametersProblems "F7TEST-Web" @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            Assert-That ($clean.Count -eq 0) ("a normal layout has no problems, got: " + ($clean -join "; "))
        } finally { Remove-RegFixture $fx }
    }

    It "a key nested below the depth limit is a problem, not silence" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $fx = New-RegFixture
        $me = Get-MeSid
        try {
            $deep = "$($fx.Services)\F7TEST-Web\Parameters"
            1..12 | ForEach-Object { $deep = "$deep\level$_" }
            $k = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey($deep)
            $k.Close()
            $bad = @(Get-ServiceParametersProblems "F7TEST-Web" @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services)
            Assert-That (@($bad | Where-Object { $_ -like "*not checked*" -or $_ -like "*deeper*" }).Count -gt 0) ("the unchecked depth is reported, got: " + ($bad -join "; "))
        } finally { Remove-RegFixture $fx }
    }

    It "Protect-ServiceParameters stops (fails closed) on a tree it cannot fully cover" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $fx = New-RegFixture
        $me = Get-MeSid
        try {
            $deep = "$($fx.Services)\F7TEST-Web\Parameters"
            1..12 | ForEach-Object { $deep = "$deep\level$_" }
            $k = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey($deep)
            $k.Close()
            $threw = ""
            try { [void](Protect-ServiceParameters "F7TEST-Web" @($me) -KeepOwner -Hive CurrentUser -ServicesPath $fx.Services) } catch { $threw = "$_" }
            Assert-That ($threw -match "not checked|deeper") "it stops and says why (got: $threw)"
        } finally { Remove-RegFixture $fx }
    }
}

Describe "The test helper cleans up after itself" {
    It "Remove-TempFolder deletes a folder that holds a Set-PrivateAcl locked file (no f7sec-* left behind)" {
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "secret-copies.helpers.ps1")
        $root = New-TempFolder
        $me = Get-MeSid
        $f = Join-Path $root "Caddyfile"
        Set-Content -LiteralPath $f -Value "x"
        Set-PrivateAcl $f @($me) -KeepOwner
        $sub = Join-Path $root "caddy"
        New-Item -ItemType Directory -Path $sub | Out-Null
        $g = Join-Path $sub "autosave.json"
        Set-Content -LiteralPath $g -Value "x"
        Set-PrivateAcl $g @($me) -KeepOwner
        Remove-TempFolder $root
        Assert-That (-not (Test-Path -LiteralPath $root)) "the fixture folder is gone"
    }
}

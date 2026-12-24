# Pester tests for how install.ps1 starts: the part that runs before its main try block and its transcript.
#
# The bug these guard: Setup 1.0.26 on a server (upgrade from 1.0.25, Setup /VERYSILENT started from
# PowerShell 7 with Start-Process -Verb RunAs) copied its files and then reported "F7FIVE0 setup did not
# finish (code 1)". install.ps1 had exited 1 about a second after it started and no install-*.log existed,
# leaving the services stopped. Setup.exe hands install.ps1 the environment it was started with, so the
# Windows PowerShell 5.1 process had PowerShell 7's PSModulePath, resolved Microsoft.PowerShell.Security,
# CimCmdlets and Microsoft.PowerShell.Host to PowerShell 7's copies and could not load them: Start-Transcript
# failed (inside an empty catch, so silently), Get-CimInstance failed (Get-ServiceAccountSid, the first call
# on an upgrade) and nothing recorded why. Run from Windows PowerShell 5.1 with a normal environment the
# same script finished.
#
# Written to run in BOTH Pester 3.4 and Pester 5.1: no Should; each It dot-sourcing its helpers and asserting
# with Assert-That (a throw fails the It in both). Needs no admin rights and installs nothing: the script under
# test is install.ps1 cut off before its main try block, run as a child powershell.exe (5.1) against a scratch
# folder. The polluted-path cases need PowerShell 7 installed on this PC (its module folder is what breaks
# 5.1); without it they fail on purpose rather than pass without testing anything.
# Windows PowerShell 5.1 and pwsh 7 compatible, ASCII only.
# Run: scripts\tests\run-pester.ps1 -Path installer/tests/early-start.Tests.ps1 [-PesterModule <5.1 Pester.psd1>]

Describe "Get-CleanModulePath" {
    It "drops PowerShell 7's module folders, puts Windows PowerShell's own first and keeps everything else" {
        . (Join-Path $PSScriptRoot "early-start.helpers.ps1")
        . ([scriptblock]::Create((Get-InstallFunctionText (Join-Path $PSScriptRoot "..") "Get-CleanModulePath")))
        $shell = "C:\WINDOWS\system32\WindowsPowerShell\v1.0"
        $in = @(
            "C:\Users\x\Documents\PowerShell\Modules",
            "C:\Program Files\PowerShell\Modules",
            "c:\program files\powershell\7\Modules",
            "C:\Program Files\PowerShell\7-preview\Modules",
            "C:\Program Files\WindowsApps\Microsoft.PowerShell_7.6.9.0_x64__8wekyb3d8bbwe\Modules",
            "C:\Program Files\WindowsPowerShell\Modules",
            "C:\WINDOWS\system32\WindowsPowerShell\v1.0\Modules",
            "C:\Program Files\SharePoint Online Management Shell\"
        ) -join ";"
        $out = @((Get-CleanModulePath $in $shell) -split ";")
        Assert-That ($out[0] -eq "$shell\Modules") "Windows PowerShell's own module folder comes first (got $($out[0]))"
        Assert-That ($out -contains "C:\Program Files\WindowsPowerShell\Modules") "WindowsPowerShell\Modules is kept"
        Assert-That ($out -contains "C:\Program Files\SharePoint Online Management Shell\") "an unrelated folder is kept"
        Assert-That (@($out | Where-Object { $_ -match '(?i)\\PowerShell\\|Microsoft\.PowerShell_' }).Count -eq 0) ("no PowerShell 7 folder is left: " + ($out -join " ; "))
        Assert-That (@($out | Where-Object { $_ -ieq "$shell\Modules" }).Count -eq 1) "the system folder is listed once"
    }

    It "returns a normal Windows PowerShell path unchanged, order and all" {
        . (Join-Path $PSScriptRoot "early-start.helpers.ps1")
        . ([scriptblock]::Create((Get-InstallFunctionText (Join-Path $PSScriptRoot "..") "Get-CleanModulePath")))
        $normal = "C:\Users\x\Documents\WindowsPowerShell\Modules;C:\Program Files\WindowsPowerShell\Modules;C:\WINDOWS\system32\WindowsPowerShell\v1.0\Modules"
        $out = Get-CleanModulePath $normal "C:\WINDOWS\system32\WindowsPowerShell\v1.0"
        Assert-That ($out -ceq $normal) "nothing to remove, nothing changes (got $out)"
    }
}

Describe "install.ps1 started under Windows PowerShell 5.1 with PowerShell 7's PSModulePath" {
    It "control: that environment really does break the cmdlets install.ps1 calls first (so the test below proves something)" {
        . (Join-Path $PSScriptRoot "early-start.helpers.ps1")
        Assert-That (Test-HasPowerShell7) "PowerShell 7 is not installed on this PC, so its module folder cannot be shown to break Windows PowerShell 5.1"
        $dir = Join-Path ([IO.Path]::GetTempPath()) ("f7early-ctl-" + [guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Path $dir | Out-Null
        try {
            $probe = Join-Path $dir "probe.ps1"
            $lines = @(
                '$ErrorActionPreference = "Stop"',
                'try { $null = Get-CimInstance Win32_OperatingSystem; "CIM-OK" } catch { "CIM-FAIL" }',
                'try { $null = Get-Acl $env:TEMP; "ACL-OK" } catch { "ACL-FAIL" }',
                'try { Start-Transcript -Path (Join-Path $env:TEMP "f7early-probe.log") | Out-Null; Stop-Transcript | Out-Null; "TRANSCRIPT-OK" } catch { "TRANSCRIPT-FAIL" }'
            )
            [IO.File]::WriteAllText($probe, ($lines -join "`r`n"), (New-Object System.Text.ASCIIEncoding))
            $r = Invoke-Ps51 $probe "" (Get-Ps7ModulePath)
            Assert-That ($r.Out -match "FAIL") ("no cmdlet failed with PowerShell 7's PSModulePath; output was: " + $r.Out)
        } finally { Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It "still gets through the start-up part, writes its transcript and an early log" {
        . (Join-Path $PSScriptRoot "early-start.helpers.ps1")
        Assert-That (Test-HasPowerShell7) "PowerShell 7 is not installed on this PC, so the polluted PSModulePath cannot be reproduced"
        $fx = New-EarlyStartFixture (Join-Path $PSScriptRoot "..")
        try {
            $r = Invoke-EarlyStart $fx '{ "appVersion": "1.0.27" }' (Get-Ps7ModulePath)
            $diag = "exit $($r.ExitCode); out: $($r.Out); err: $($r.Err)"
            Assert-That ($r.ExitCode -eq 0) ("install.ps1's start-up part failed: " + $diag)
            Assert-That ($r.Out -match "CIM-OK" -and $r.Out -match "ACL-OK") ("the cmdlets after it did not run: " + $diag)
            $transcript = Get-LogText $fx.Logs "install-2*.log"
            Assert-That ($null -ne $transcript) ("no install-*.log transcript was written: " + $diag)
            $early = Get-LogText $fx.Logs "install-early-*.log"
            Assert-That ($null -ne $early) "no install-early-*.log was written"
            Assert-That ($early -match "transcript: ") "the early log does not say the transcript started"
            Assert-That ($early -match "PSModulePath listed PowerShell 7 folders") "the early log does not say the module path was cleaned"
        } finally { Remove-EarlyStartFixture $fx }
    }
}

Describe "install.ps1 failing before its transcript" {
    It "stops with exit code 1, names the error in an early log, and does not copy the answers file's content into it" {
        . (Join-Path $PSScriptRoot "early-start.helpers.ps1")
        $fx = New-EarlyStartFixture (Join-Path $PSScriptRoot "..")
        try {
            $r = Invoke-EarlyStart $fx '{ "adminPassword": SECRETMARK-12345 ' $null
            $diag = "exit $($r.ExitCode); out: $($r.Out); err: $($r.Err)"
            Assert-That ($r.ExitCode -eq 1) ("a broken answers file ends the run with exit code 1: " + $diag)
            $early = Get-LogText $fx.Logs "install-early-*.log"
            Assert-That ($null -ne $early) ("no install-early-*.log was written: " + $diag)
            Assert-That ($early -match "FAILED: ") "the early log has no FAILED line"
            Assert-That ($early -match "answers file could not be read") "the early log does not name the error"
            Assert-That ($early -notmatch "SECRETMARK") "the early log quotes the answers file"
            Assert-That ($r.Out -notmatch "SECRETMARK" -and $r.Err -notmatch "SECRETMARK") "the console output quotes the answers file"
        } finally { Remove-EarlyStartFixture $fx }
    }
}

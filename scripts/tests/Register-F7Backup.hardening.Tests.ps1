# Pester tests for the Register-F7Backup.ps1 hardening that Sentinel gate v1 asked for (S2, S3) and one Checker gap
# (the owner finding of Get-WriteFindings had no test that fails when it is removed).
# Scratch folders under %TEMP% only; no admin rights, no task. No Should: each It dot-sources the helpers and asserts with
# Assert-That (Pester 3.4 and 5.1). Windows PowerShell 5.1 and pwsh 7, ASCII only.
# Run: scripts/tests/run-pester.ps1 -Path scripts/tests/Register-F7Backup.hardening.Tests.ps1 [-PesterModule <5.1 Pester.psd1>]

Describe "Register-F7Backup.ps1 ACL checks" {
    It "Get-WriteFindings counts an inherit-only GENERIC_WRITE or GENERIC_ALL entry as write, and not an inherit-only read entry (S2)" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        . (Join-Path (Join-Path $repo "scripts") "Register-F7Backup.ps1")
        $root = New-TempRoot "f7reg-"
        try {
            $me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
            & icacls $root /inheritance:r /grant:r ("*" + $me + ":(OI)(CI)F") "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" | Out-Null
            Assert-That ($LASTEXITCODE -eq 0) "icacls set the explicit test ACL"
            & icacls $root /grant "*S-1-5-32-545:(OI)(CI)(IO)(GR)" | Out-Null
            Assert-That ($LASTEXITCODE -eq 0) "icacls granted an inherit-only generic read entry"
            $r = @(Get-WriteFindings $root @($me))
            Assert-That ($r.Count -eq 0) ("an inherit-only generic READ entry is not a write finding; got: " + ($r -join ", "))
            & icacls $root /remove "*S-1-5-32-545" | Out-Null
            & icacls $root /grant "*S-1-5-32-545:(OI)(CI)(IO)(GW)" | Out-Null
            Assert-That ($LASTEXITCODE -eq 0) "icacls granted an inherit-only generic write entry"
            $w = @(Get-WriteFindings $root @($me))
            Assert-That ($w -contains "write S-1-5-32-545") ("an inherit-only GENERIC_WRITE entry is a write finding; got: " + ($w -join ", "))
            & icacls $root /remove "*S-1-5-32-545" | Out-Null
            & icacls $root /grant "*S-1-1-0:(OI)(CI)(IO)(GA)" | Out-Null
            Assert-That ($LASTEXITCODE -eq 0) "icacls granted an inherit-only generic all entry"
            $a = @(Get-WriteFindings $root @($me))
            Assert-That ($a -contains "write S-1-1-0") ("an inherit-only GENERIC_ALL entry is a write finding; got: " + ($a -join ", "))
        } finally { Remove-TempRoot $root }
    }

    It "Get-WriteFindings reports an untrusted owner when the entries are all trusted" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        . (Join-Path (Join-Path $repo "scripts") "Register-F7Backup.ps1")
        $root = New-TempRoot "f7reg-"
        try {
            & icacls $root /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" | Out-Null
            Assert-That ($LASTEXITCODE -eq 0) "icacls set an ACL with only SYSTEM and Administrators"
            $owner = (Get-Acl -LiteralPath $root).GetOwner([System.Security.Principal.SecurityIdentifier]).Value
            $f = @(Get-WriteFindings $root @())
            if (($owner -eq "S-1-5-18") -or ($owner -eq "S-1-5-32-544")) {
                Assert-That ($f.Count -eq 0) "owned by SYSTEM or Administrators: clean"
            } else {
                Assert-That (($f.Count -eq 1) -and ($f[0] -eq ("owner " + $owner))) ("the only finding is the untrusted owner; got: " + ($f -join ", "))
                $t = @(Get-WriteFindings $root @($owner))
                Assert-That ($t.Count -eq 0) ("control: trusting that owner leaves nothing; got: " + ($t -join ", "))
            }
        } finally { Remove-TempRoot $root }
    }

    It "Get-OwnedByRunnerFinding names a folder owned by the account running the script and passes one owned by someone else (S3)" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        . (Join-Path (Join-Path $repo "scripts") "Register-F7Backup.ps1")
        $root = New-TempRoot "f7reg-"
        try {
            $owner = (Get-Acl -LiteralPath $root).GetOwner([System.Security.Principal.SecurityIdentifier]).Value
            $mine = Get-OwnedByRunnerFinding $root $owner
            Assert-That ($mine -ne "") "a folder owned by the running account is a finding"
            Assert-That ($mine.Contains($owner)) ("the finding names the owner SID; got: " + $mine)
            $other = Get-OwnedByRunnerFinding $root "S-1-5-21-1-2-3-1234"
            Assert-That ($other -eq "") ("control: a folder owned by someone else is not a finding; got: " + $other)
        } finally { Remove-TempRoot $root }
    }
}

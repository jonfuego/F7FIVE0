# Pester tests for scripts/Register-F7Backup.ps1: the one elevated script that locks the backup folder, sets BACKUP_DEST,
# registers the F7FIVE0-Backup task as SYSTEM, runs it once and checks the dump layout Test-BackupRestore (Z2) reads.
#
# The script refuses to do anything unless elevated, so these tests dot-source it (which loads its functions only)
# and run each piece on scratch files and folders under %TEMP%; no task is registered, no admin rights are needed,
# nothing outside %TEMP% is touched. What only an elevated run can show (the SYSTEM account running the task, the
# first real backup, Z2 itself) is covered by the go window's own checks, not here.
#
# Written for Pester 3.4 and 5.1: no Should; each It dot-sources the helpers and asserts with Assert-That.
# Windows PowerShell 5.1 and pwsh 7 compatible, ASCII only.
# Run: scripts\tests\run-pester.ps1 -Path scripts/tests/Register-F7Backup.Tests.ps1 [-PesterModule <5.1 Pester.psd1>]

Describe "Register-F7Backup.ps1 env file edit" {
    It "fills an empty BACKUP_DEST in place: only that line changes, CRLF and a non-ASCII byte survive" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        . (Join-Path (Join-Path $repo "scripts") "Register-F7Backup.ps1")
        $root = New-TempRoot "f7reg-"
        try {
            $enc = [System.Text.Encoding]::GetEncoding(28591)
            $before = "JWT_SECRET=dummy" + [char]233 + "x`r`nBACKUP_DEST=`r`nART_ROOT=D:/art`r`n"
            $f = Join-Path $root ".env"
            [IO.File]::WriteAllBytes($f, $enc.GetBytes($before))
            $res = Set-EnvKeyIfUnset $f "BACKUP_DEST" "C:/F7FIVE0-backups"
            Assert-That ($res -eq "filled") ("expected 'filled', got " + $res)
            $after = $enc.GetString([IO.File]::ReadAllBytes($f))
            $want = "JWT_SECRET=dummy" + [char]233 + "x`r`nBACKUP_DEST=C:/F7FIVE0-backups`r`nART_ROOT=D:/art`r`n"
            Assert-That ($after -ceq $want) "every other byte is unchanged"
            $k = Get-EnvKeyInfo $f "BACKUP_DEST"
            Assert-That (($k.Count -eq 1) -and ($k.Value -eq "C:/F7FIVE0-backups")) "the value reads back"
        } finally { Remove-TempRoot $root }
    }

    It "adds the line when the key is absent, in the file's own line-ending style, even without a trailing newline" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        . (Join-Path (Join-Path $repo "scripts") "Register-F7Backup.ps1")
        $root = New-TempRoot "f7reg-"
        try {
            $enc = [System.Text.Encoding]::GetEncoding(28591)
            $f = Join-Path $root ".env"
            [IO.File]::WriteAllBytes($f, $enc.GetBytes("A=1`nB=2"))
            $res = Set-EnvKeyIfUnset $f "BACKUP_DEST" "C:/F7FIVE0-backups"
            Assert-That ($res -eq "added") ("expected 'added', got " + $res)
            $after = $enc.GetString([IO.File]::ReadAllBytes($f))
            Assert-That ($after -ceq "A=1`nB=2`nBACKUP_DEST=C:/F7FIVE0-backups`n") ("LF file stays LF (got: " + ($after -replace "`n", "<LF>") + ")")
            $g = Join-Path $root "crlf.env"
            [IO.File]::WriteAllBytes($g, $enc.GetBytes("A=1`r`n# BACKUP_DEST=old`r`nXBACKUP_DEST=other`r`n"))
            $res2 = Set-EnvKeyIfUnset $g "BACKUP_DEST" "C:/F7FIVE0-backups"
            Assert-That ($res2 -eq "added") "a commented or look-alike key does not count as BACKUP_DEST"
            $after2 = $enc.GetString([IO.File]::ReadAllBytes($g))
            Assert-That ($after2 -ceq "A=1`r`n# BACKUP_DEST=old`r`nXBACKUP_DEST=other`r`nBACKUP_DEST=C:/F7FIVE0-backups`r`n") "CRLF file stays CRLF"
        } finally { Remove-TempRoot $root }
    }

    It "leaves a file with a value already set byte-for-byte alone, and stops on a duplicated key" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        . (Join-Path (Join-Path $repo "scripts") "Register-F7Backup.ps1")
        $root = New-TempRoot "f7reg-"
        try {
            $f = Join-Path $root ".env"
            [IO.File]::WriteAllText($f, "A=1`r`nBACKUP_DEST=E:/Other/backups`r`n")
            $h1 = (Get-FileHash -LiteralPath $f -Algorithm SHA256).Hash
            $res = Set-EnvKeyIfUnset $f "BACKUP_DEST" "C:/F7FIVE0-backups"
            Assert-That ($res -eq "kept") ("expected 'kept', got " + $res)
            Assert-That ((Get-FileHash -LiteralPath $f -Algorithm SHA256).Hash -eq $h1) "the file is untouched"
            $g = Join-Path $root "dup.env"
            [IO.File]::WriteAllText($g, "BACKUP_DEST=`r`nBACKUP_DEST=C:/x`r`n")
            $threw = $false
            try { [void](Set-EnvKeyIfUnset $g "BACKUP_DEST" "C:/F7FIVE0-backups") } catch { $threw = $true }
            Assert-That $threw "a duplicated key stops the edit"
        } finally { Remove-TempRoot $root }
    }

    It "treats the default folder as the same however it is spelled, and another folder as different" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        . (Join-Path (Join-Path $repo "scripts") "Register-F7Backup.ps1")
        Assert-That (Test-SamePath "C:/F7FIVE0-backups" "c:/f7five0-backups/") "case and a trailing slash do not matter"
        Assert-That (Test-SamePath ("C:" + [char]92 + "F7FIVE0-backups") "C:/F7FIVE0-backups") "forward and back slashes do not matter"
        Assert-That (-not (Test-SamePath "E:/F7FIVE0-backups" "C:/F7FIVE0-backups")) "another drive is different"
    }
}

Describe "Register-F7Backup.ps1 folder ACL" {
    It "Get-WriteFindings names a non-admin write entry and an untrusted owner" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        . (Join-Path (Join-Path $repo "scripts") "Register-F7Backup.ps1")
        $root = New-TempRoot "f7reg-"
        try {
            $me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
            # A fresh folder under %TEMP% inherits that folder's ACL, which on some PCs holds other accounts' write
            # entries (correctly reported). Cut inheritance and set an explicit ACL: me, SYSTEM, Administrators.
            & icacls $root /inheritance:r /grant:r ("*" + $me + ":(OI)(CI)F") "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" | Out-Null
            Assert-That ($LASTEXITCODE -eq 0) "icacls set the explicit test ACL"
            $plain = @(Get-WriteFindings $root @($me))
            Assert-That ($plain.Count -eq 0) ("a fresh folder with only me, SYSTEM and Administrators is clean once I am trusted; got: " + ($plain -join ", "))
            $noTrust = @(Get-WriteFindings $root @())
            Assert-That ($noTrust.Count -gt 0) "without trusting myself the owner or my own entry shows up"
            & icacls $root /grant "*S-1-5-32-545:(OI)(CI)M" | Out-Null
            $f = @(Get-WriteFindings $root @($me))
            Assert-That ($f -contains "write S-1-5-32-545") ("a Users modify entry is a finding; got: " + ($f -join ", "))
            & icacls $root /remove "*S-1-5-32-545" | Out-Null
            & icacls $root /grant "*S-1-5-32-545:(OI)(CI)RX" | Out-Null
            $r = @(Get-WriteFindings $root @($me))
            Assert-That ($r.Count -eq 0) ("a Users read-and-execute entry is not a write finding; got: " + ($r -join ", "))
        } finally { Remove-TempRoot $root }
    }

    It "Set-AdminOnlyAcl leaves only SYSTEM and Administrators (and the test's own account), names what it removed, and is idempotent" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        . (Join-Path (Join-Path $repo "scripts") "Register-F7Backup.ps1")
        $root = New-TempRoot "f7reg-"
        try {
            $me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
            $dir = Join-Path $root "dest"
            New-Item -ItemType Directory -Path $dir | Out-Null
            & icacls $dir /grant "*S-1-5-32-545:(OI)(CI)RX" "*S-1-1-0:(R)" | Out-Null
            $removed = @(Set-AdminOnlyAcl $dir @($me))
            Assert-That (($removed -contains "S-1-5-32-545") -and ($removed -contains "S-1-1-0")) ("it names the removed entries; got: " + ($removed -join ", "))
            $acl = Get-Acl -LiteralPath $dir
            $sids = @($acl.Access | ForEach-Object { $_.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value } | Sort-Object -Unique)
            $want = @("S-1-5-18", "S-1-5-32-544", $me) | Sort-Object -Unique
            Assert-That (($sids -join ",") -eq ($want -join ",")) ("only SYSTEM, Administrators and the test account remain; got: " + ($sids -join ","))
            Assert-That ($acl.AreAccessRulesProtected) "inheritance from the parent is off"
            $again = @(Set-AdminOnlyAcl $dir @($me))
            Assert-That ($again.Count -eq 0) "a second run removes nothing"
            $f = @(Get-WriteFindings $dir @($me))
            Assert-That ($f.Count -eq 0) ("the locked folder has no write finding; got: " + ($f -join ", "))
        } finally { Remove-TempRoot $root }
    }
}

Describe "Register-F7Backup.ps1 dump layout (what Test-BackupRestore Z2 reads)" {
    It "accepts <dest>\db\f7five0-<stamp>.dump with a matching .sha256 and picks the newest by name" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        . (Join-Path (Join-Path $repo "scripts") "Register-F7Backup.ps1")
        $root = New-TempRoot "f7reg-"
        try {
            $fx = [pscustomobject]@{ Db = (Join-Path $root "db") }
            $old = Add-SeedDump $fx 5 $true
            $new = Add-SeedDump $fx 0 $true
            $f = Test-DumpLayout $root ([datetime]::MinValue)
            Assert-That ($f.Name -eq $new) ("the newest dump is " + $new + "; got " + $f.Name)
            Assert-That ($old -ne $new) "two different dumps were seeded"
        } finally { Remove-TempRoot $root }
    }

    It "rejects a dump that is only in the folder root, a bad name, a missing or wrong .sha256, an empty file and an old one" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        . (Join-Path (Join-Path $repo "scripts") "Register-F7Backup.ps1")
        $root = New-TempRoot "f7reg-"
        try {
            $fx = [pscustomobject]@{ Db = (Join-Path $root "db") }
            function Test-Throws([scriptblock]$b) { try { & $b } catch { return $true }; return $false }
            [IO.File]::WriteAllText((Join-Path $root "f7five0-1.0.27-before-1.0.28-20261201-0100.dump"), "x")
            Assert-That (Test-Throws { [void](Test-DumpLayout $root ([datetime]::MinValue)) }) "a pre-upgrade dump in the root is not the nightly layout"
            New-Item -ItemType Directory -Path $fx.Db | Out-Null
            [IO.File]::WriteAllText((Join-Path $fx.Db "backup.dump"), "x")
            Assert-That (Test-Throws { [void](Test-DumpLayout $root ([datetime]::MinValue)) }) "a dump not named f7five0-<stamp>.dump is not accepted"
            $n = Add-SeedDump $fx 0 $false
            Assert-That (Test-Throws { [void](Test-DumpLayout $root ([datetime]::MinValue)) }) "a dump with no .sha256 is not accepted"
            [IO.File]::WriteAllText((Join-Path $fx.Db ($n + ".sha256")), ("0" * 64) + "  " + $n)
            Assert-That (Test-Throws { [void](Test-DumpLayout $root ([datetime]::MinValue)) }) "a dump whose hash differs from its .sha256 is not accepted"
            $h = (Get-FileHash -LiteralPath (Join-Path $fx.Db $n) -Algorithm SHA256).Hash.ToLower()
            [IO.File]::WriteAllText((Join-Path $fx.Db ($n + ".sha256")), ($h + "  " + $n))
            Assert-That (-not (Test-Throws { [void](Test-DumpLayout $root ([datetime]::MinValue)) })) "control: the same dump with the right .sha256 is accepted"
            Assert-That (Test-Throws { [void](Test-DumpLayout $root (Get-Date).AddHours(1)) }) "a dump older than the run start is not accepted"
            [IO.File]::WriteAllText((Join-Path $fx.Db $n), "")
            Assert-That (Test-Throws { [void](Test-DumpLayout $root ([datetime]::MinValue)) }) "an empty dump is not accepted"
        } finally { Remove-TempRoot $root }
    }
}

Describe "Register-F7Backup.ps1 task definition" {
    It "builds a SYSTEM, no-password, highest-privilege daily 03:30 task with the intended settings and reads back clean" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        . (Join-Path (Join-Path $repo "scripts") "Register-F7Backup.ps1")
        $ps = Join-Path (Join-Path (Join-Path (Join-Path $env:SystemRoot "System32") "WindowsPowerShell") "v1.0") "powershell.exe"
        $sp = Join-Path (Join-Path "C:" "F7FIVE0") "scripts"
        $sp = Join-Path $sp "backup-f7five0.ps1"
        $p = New-F7BackupTaskParts $sp $ps "03:30"
        Assert-That ($p.Principal.UserId -match '^(NT AUTHORITY.)?SYSTEM$') ("runs as SYSTEM, got " + $p.Principal.UserId)
        Assert-That ([string]$p.Principal.LogonType -eq "ServiceAccount") ("ServiceAccount logon (no stored password), got " + $p.Principal.LogonType)
        Assert-That ([string]$p.Principal.RunLevel -eq "Highest") "highest run level"
        Assert-That ($p.Action.Execute -ieq $ps) "runs Windows PowerShell 5.1 by full path"
        Assert-That ($p.Action.Arguments.Contains("-File") -and $p.Action.Arguments.Contains($sp)) "runs the backup script with -File"
        Assert-That ($p.Action.Arguments.Contains("-NonInteractive") -and $p.Action.Arguments.Contains("-NoProfile")) "non-interactive, no profile"
        # pwsh 7 shows StartBoundary as a UTC string (...T11:30:00Z), 5.1 as local text: compare the local time of day.
        $sb = [DateTimeOffset]::Parse([string]$p.Trigger.StartBoundary, [Globalization.CultureInfo]::InvariantCulture)
        Assert-That ($sb.LocalDateTime.TimeOfDay -eq [TimeSpan]::FromMinutes(210)) ("daily at 03:30 local, got " + $p.Trigger.StartBoundary + " = " + $sb.LocalDateTime.TimeOfDay)
        Assert-That ($p.Trigger.DaysInterval -eq 1) "every day"
        Assert-That ($p.Settings.StartWhenAvailable -eq $true) "starts when available after a missed run"
        Assert-That ([string]$p.Settings.MultipleInstances -eq "IgnoreNew") "never a second copy"
        Assert-That ([string]$p.Settings.ExecutionTimeLimit -eq "PT2H") ("2 hour limit, got " + $p.Settings.ExecutionTimeLimit)
        $task = [pscustomobject]@{ Principal = $p.Principal; Actions = @($p.Action); Triggers = @($p.Trigger); Settings = $p.Settings }
        $problems = @(Get-TaskProblems $task $sp $ps)
        Assert-That ($problems.Count -eq 0) ("the definition reads back clean; got: " + ($problems -join "; "))
    }

    It "Get-TaskProblems flags a stored-password account, another program, and a missing script path" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        . (Join-Path (Join-Path $repo "scripts") "Register-F7Backup.ps1")
        $ps = Join-Path (Join-Path (Join-Path (Join-Path $env:SystemRoot "System32") "WindowsPowerShell") "v1.0") "powershell.exe"
        $sp = Join-Path (Join-Path (Join-Path "C:" "F7FIVE0") "scripts") "backup-f7five0.ps1"
        $p = New-F7BackupTaskParts $sp $ps "03:30"
        $pw = New-ScheduledTaskPrincipal -UserId "SOMEPC\someone" -LogonType Password -RunLevel Highest
        $t1 = [pscustomobject]@{ Principal = $pw; Actions = @($p.Action); Triggers = @($p.Trigger); Settings = $p.Settings }
        $prob1 = @(Get-TaskProblems $t1 $sp $ps)
        Assert-That ($prob1.Count -ge 2) ("a named account with a stored password is flagged (not SYSTEM, logon Password); got: " + ($prob1 -join "; "))
        $other = New-ScheduledTaskAction -Execute (Join-Path (Join-Path $env:SystemRoot "System32") "cmd.exe") -Argument "/c echo hi"
        $t2 = [pscustomobject]@{ Principal = $p.Principal; Actions = @($other); Triggers = @($p.Trigger); Settings = $p.Settings }
        $prob2 = @(Get-TaskProblems $t2 $sp $ps)
        Assert-That ($prob2.Count -ge 2) ("a different program and arguments are flagged; got: " + ($prob2 -join "; "))
    }
}

Describe "Register-F7Backup.ps1 elevation" {
    It "refuses to run unless elevated and changes nothing" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $elevated = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
        Assert-That (-not $elevated) "this test must run from a normal (non-elevated) shell: run elevated, the script under test would really register a task"
        $root = New-TempRoot "f7reg-"
        try {
            $inst = Join-Path $root "inst"
            $dest = Join-Path $root "dest"
            $a = "-InstallDir `"" + $inst + "`" -DefaultDest `"" + $dest + "`" -TaskName F7FIVE0-Backup-NoSuchTest"
            $r = Invoke-Ps51 (Join-Path (Join-Path $repo "scripts") "Register-F7Backup.ps1") $a $null $root
            Assert-That ($r.ExitCode -eq 1) ("exit code 1 expected, got " + $r.ExitCode + ": " + $r.Out + $r.Err)
            Assert-That ($r.Out -match "REFUSED") ("it says REFUSED; got: " + $r.Out)
            Assert-That (-not (Test-Path -LiteralPath $inst)) "no install folder or log folder was created"
            Assert-That (-not (Test-Path -LiteralPath $dest)) "no backup folder was created"
        } finally { Remove-TempRoot $root }
    }
}

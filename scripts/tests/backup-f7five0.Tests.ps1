# Pester tests for scripts/backup-f7five0.ps1, the nightly F7FIVE0 database backup.
#
# What these guard (findings: Fuego-HQ/projects/f7five0/f7-nightly-backup_findings_v1.md):
#   - a run that stops early (BACKUP_DEST unset, no pg_dump) left no log line, so a nightly that never worked went
#     unnoticed; every failure now logs "STOPPED: <why>", writes a FAILED status file and exits 1
#   - DATABASE_URL was not URL-unescaped and kept a ?query in the database name
#   - a failed pg_dump left a half file named f7five0-<stamp>.dump that Test-BackupRestore (Z2) would pick as the
#     newest dump; a dump now goes to .partial, is checked (pg_restore -l, SHA-256) and only then renamed
#   - retention deleted by age alone (a long outage could remove every dump) and left orphan .sha256 records
#     (Z2 reports "recorded but MISSING" for those)
#   - a relative or missing BACKUP_DEST was accepted and a new world-readable top folder created; pg_dump was taken
#     from PATH although the task runs as SYSTEM
#
# The script under test runs as a child powershell.exe (5.1) in a scratch install with a fake pg_dump.exe and
# pg_restore.exe (scripts/tests/fakepg.cs, built with the .NET Framework csc.exe). No real database, no admin rights,
# nothing outside %TEMP%.
#
# Written for Pester 3.4 and 5.1: no Should; each It dot-sources the helpers and asserts with Assert-That.
# Windows PowerShell 5.1 and pwsh 7 compatible, ASCII only.
# Run: scripts\tests\run-pester.ps1 -Path scripts/tests/backup-f7five0.Tests.ps1 [-PesterModule <5.1 Pester.psd1>]

Describe "backup-f7five0.ps1 dump" {
    It "writes db/f7five0-<stamp>.dump with a matching .sha256, a status file and a log, and exits 0" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $fx = New-BackupFixture $repo @{}
        try {
            $r = Invoke-BackupScript $fx "ok" $null
            Assert-That ($r.ExitCode -eq 0) ("exit code 0 expected, got " + $r.ExitCode + ": " + $r.Out + $r.Err)
            $d = @(Get-DumpFiles $fx)
            Assert-That ($d.Count -eq 1) ("one dump expected in db, found " + $d.Count)
            Assert-That ($d[0].Name -match '^f7five0-\d{8}-\d{6}\.dump$') ("dump name should be f7five0-<yyyyMMdd-HHmmss>.dump, got " + $d[0].Name)
            $shaFile = $d[0].FullName + ".sha256"
            Assert-That (Test-Path -LiteralPath $shaFile) "a .sha256 file next to the dump"
            $have = (Get-FileHash -LiteralPath $d[0].FullName -Algorithm SHA256).Hash.ToLower()
            $line = (Get-Content -LiteralPath $shaFile | Select-Object -First 1)
            Assert-That ($line.StartsWith($have + "  " + $d[0].Name)) ("the .sha256 line is '<hash>  <name>', got: " + $line)
            Assert-That (@(Get-ChildItem -LiteralPath $fx.Db -Filter "*.partial").Count -eq 0) "no .partial file is left"
            Assert-That ((Get-StatusValue $fx "result") -eq "OK") "backup-status.txt says result=OK"
            Assert-That ([bool](Get-StatusValue $fx "last_ok")) "backup-status.txt has a last_ok time"
            Assert-That ((Get-Content -LiteralPath $fx.Log -Raw) -match "backup complete") "the log says backup complete"
            Assert-That (Test-Path -LiteralPath (Join-Path (Join-Path $fx.Dest "art") "a.txt")) "the art folder was mirrored"
            Assert-That (Test-Path -LiteralPath (Join-Path (Join-Path $fx.Dest "metadata-cache") "m.txt")) "the metadata-cache folder was mirrored"
        } finally { Remove-TempRoot $fx.Root }
    }

    It "still hashes and finishes when a PowerShell 7 PSModulePath is inherited (no Get-FileHash dependency)" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $fx = New-BackupFixture $repo @{}
        try {
            # What a 5.1 child gets when something launches it from pwsh 7: PS7 module folders first.
            $bad = $env:PSModulePath
            $ps7 = Join-Path (Join-Path (Join-Path $env:ProgramFiles "PowerShell") "7") "Modules"
            if ($PSVersionTable.PSEdition -ne "Core" -and (Test-Path -LiteralPath $ps7)) { $bad = $ps7 + ";" + $bad }
            $r = Invoke-BackupScript $fx "ok" @{ PSModulePath = $bad }
            Assert-That ($r.ExitCode -eq 0) ("exit code 0 expected, got " + $r.ExitCode + ": " + $r.Out + $r.Err)
            $d = @(Get-DumpFiles $fx)
            Assert-That ($d.Count -eq 1) ("one dump expected in db, found " + $d.Count)
            $have = (Get-FileHash -LiteralPath $d[0].FullName -Algorithm SHA256).Hash.ToLower()
            $line = (Get-Content -LiteralPath ($d[0].FullName + ".sha256") | Select-Object -First 1)
            Assert-That ($line.StartsWith($have + "  " + $d[0].Name)) ("the .sha256 line is '<hash>  <name>', got: " + $line)
        } finally { Remove-TempRoot $fx.Root }
    }

    It "hands pg_dump the unescaped user, password and database name, with no ?query, and never logs the password" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $fx = New-BackupFixture $repo @{ UrlQuery = "?sslmode=disable" }
        try {
            $r = Invoke-BackupScript $fx "ok" $null
            Assert-That ($r.ExitCode -eq 0) ("exit code 0 expected, got " + $r.ExitCode + ": " + $r.Out + $r.Err)
            Assert-That (Test-Path -LiteralPath $fx.FakeLog) "the fake pg_dump was called"
            $calls = @(Get-Content -LiteralPath $fx.FakeLog | Where-Object { $_.StartsWith("pg_dump ") })
            Assert-That ($calls.Count -eq 1) ("one pg_dump call expected, got " + $calls.Count)
            $c = $calls[0]
            Assert-That ($c -match '--dbname=f7five0\|') ("the database name must stop at the ? (got: " + $c + ")")
            Assert-That ($c -match '--username=f7user\|') "the user name"
            Assert-That ($c.EndsWith("PGPASSWORD=p@ss:w!")) ("PGPASSWORD must be the URL-unescaped password (got: " + $c + ")")
            $log = Get-Content -LiteralPath $fx.Log -Raw
            foreach ($bad in @("p@ss:w!", "p%40ss%3Aw%21", "ss:w")) {
                Assert-That (-not $log.Contains($bad)) "the log must not hold the password"
                Assert-That (-not $r.Out.Contains($bad)) "the console output must not hold the password"
            }
        } finally { Remove-TempRoot $fx.Root }
    }

    It "deletes a failed dump instead of leaving a half file named like a real one, logs why, writes FAILED, exits 1" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $fx = New-BackupFixture $repo @{}
        try {
            $r = Invoke-BackupScript $fx "dumpfail" $null
            Assert-That ($r.ExitCode -eq 1) ("exit code 1 expected, got " + $r.ExitCode + ": " + $r.Out + $r.Err)
            Assert-That (@(Get-DumpFiles $fx).Count -eq 0) "no .dump may remain after a failed pg_dump (Z2 would test it as the newest)"
            Assert-That (@(Get-ChildItem -LiteralPath $fx.Db -Filter "*.partial").Count -eq 0) "no .partial may remain either"
            Assert-That ((Get-Content -LiteralPath $fx.Log -Raw) -match "STOPPED: pg_dump failed") "the log says why"
            Assert-That ((Get-StatusValue $fx "result") -eq "FAILED") "backup-status.txt says result=FAILED"
        } finally { Remove-TempRoot $fx.Root }
    }

    It "rejects a dump whose table of contents is too short and keeps nothing" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $fx = New-BackupFixture $repo @{}
        try {
            $r = Invoke-BackupScript $fx "thin" $null
            Assert-That ($r.ExitCode -eq 1) ("exit code 1 expected, got " + $r.ExitCode + ": " + $r.Out + $r.Err)
            Assert-That (@(Get-DumpFiles $fx).Count -eq 0) "a dump that fails the table-of-contents check is not kept"
            Assert-That ((Get-Content -LiteralPath $fx.Log -Raw) -match "table of contents") "the log names the table-of-contents check"
        } finally { Remove-TempRoot $fx.Root }
    }

    It "keeps the last_ok time in the status file when a later run fails" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $fx = New-BackupFixture $repo @{}
        try {
            $r1 = Invoke-BackupScript $fx "ok" $null
            Assert-That ($r1.ExitCode -eq 0) ("first run should pass: " + $r1.Out + $r1.Err)
            $ok = Get-StatusValue $fx "last_ok"
            Assert-That ([bool]$ok) "the first run records last_ok"
            Start-Sleep -Seconds 2
            $r2 = Invoke-BackupScript $fx "dumpfail" $null
            Assert-That ($r2.ExitCode -eq 1) "second run should fail"
            Assert-That ((Get-StatusValue $fx "result") -eq "FAILED") "status says FAILED after the failing run"
            Assert-That ((Get-StatusValue $fx "last_ok") -eq $ok) "last_ok still names the last good run"
            Assert-That (@(Get-DumpFiles $fx).Count -eq 1) "the earlier good dump is untouched"
        } finally { Remove-TempRoot $fx.Root }
    }
}

Describe "backup-f7five0.ps1 settings" {
    It "logs and exits 1 when BACKUP_DEST is unset (the run used to die before any log line)" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $fx = New-BackupFixture $repo @{ BackupDest = "" }
        try {
            $r = Invoke-BackupScript $fx "ok" $null
            Assert-That ($r.ExitCode -eq 1) ("exit code 1 expected, got " + $r.ExitCode + ": " + $r.Out + $r.Err)
            Assert-That (Test-Path -LiteralPath $fx.Log) "the log file exists even though the run stopped at once"
            $log = Get-Content -LiteralPath $fx.Log -Raw
            Assert-That ($log -match "STOPPED: BACKUP_DEST is not set") ("the log names the cause (got: " + $log + ")")
            Assert-That (-not (Test-Path -LiteralPath $fx.FakeLog)) "pg_dump was not called"
        } finally { Remove-TempRoot $fx.Root }
    }

    It "refuses a relative BACKUP_DEST" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $fx = New-BackupFixture $repo @{ BackupDest = "relative-dest" }
        try {
            $r = Invoke-BackupScript $fx "ok" $null
            Assert-That ($r.ExitCode -eq 1) ("exit code 1 expected, got " + $r.ExitCode + ": " + $r.Out + $r.Err)
            Assert-That ((Get-Content -LiteralPath $fx.Log -Raw) -match "absolute path") "the log says BACKUP_DEST must be absolute"
            Assert-That (-not (Test-Path -LiteralPath (Join-Path $fx.Root "relative-dest"))) "no relative folder was created"
        } finally { Remove-TempRoot $fx.Root }
    }

    It "does not create a missing backup folder (only Register-F7Backup.ps1 makes it, admin-only)" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $fx = New-BackupFixture $repo @{ NoDest = $true }
        try {
            $r = Invoke-BackupScript $fx "ok" $null
            Assert-That ($r.ExitCode -eq 1) ("exit code 1 expected, got " + $r.ExitCode + ": " + $r.Out + $r.Err)
            Assert-That (-not (Test-Path -LiteralPath $fx.Dest)) "the folder was not created"
            Assert-That ((Get-Content -LiteralPath $fx.Log -Raw) -match "does not exist") "the log says the folder does not exist"
        } finally { Remove-TempRoot $fx.Root }
    }

    It "does not run a pg_dump found on PATH (the task runs as SYSTEM)" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $fx = New-BackupFixture $repo @{ NoPg = $true; Port = "1" }
        try {
            $pathBin = Join-Path $fx.Root "pathbin"
            New-Item -ItemType Directory -Path $pathBin | Out-Null
            $fake = Get-FakePgExe $repo
            Copy-Item -LiteralPath $fake -Destination (Join-Path $pathBin "pg_dump.exe")
            Copy-Item -LiteralPath $fake -Destination (Join-Path $pathBin "pg_restore.exe")
            $r = Invoke-BackupScript $fx "ok" @{ PATH = ($pathBin + ";" + $env:PATH) }
            Assert-That (-not (Test-Path -LiteralPath $fx.FakeLog)) "the pg_dump on PATH was run; only runtime\pgsql\bin and the PostgreSQL folder under Program Files are trusted"
            Assert-That ($r.ExitCode -eq 1) ("exit code 1 expected (no trusted pg_dump, or the real one cannot connect to port 1), got " + $r.ExitCode)
            Assert-That (@(Get-DumpFiles $fx).Count -eq 0) "no dump was kept"
        } finally { Remove-TempRoot $fx.Root }
    }
}

Describe "backup-f7five0.ps1 retention" {
    It "prunes dumps older than 14 days with their .sha256 but always keeps the newest three" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $fx = New-BackupFixture $repo @{}
        try {
            $n40 = Add-SeedDump $fx 40 $true
            $n30 = Add-SeedDump $fx 30 $true
            $n20 = Add-SeedDump $fx 20 $true
            $r = Invoke-BackupScript $fx "ok" $null
            Assert-That ($r.ExitCode -eq 0) ("exit code 0 expected, got " + $r.ExitCode + ": " + $r.Out + $r.Err)
            $names = @(Get-DumpFiles $fx | ForEach-Object { $_.Name })
            Assert-That ($names.Count -eq 3) ("the new dump plus the two newest old ones = 3 expected, got " + $names.Count + ": " + ($names -join ", "))
            Assert-That ($names -contains $n30) "the 30 day old dump stays (it is among the newest three)"
            Assert-That ($names -contains $n20) "the 20 day old dump stays (it is among the newest three)"
            Assert-That (-not (Test-Path -LiteralPath (Join-Path $fx.Db $n40))) "the 40 day old dump is pruned"
            Assert-That (-not (Test-Path -LiteralPath (Join-Path $fx.Db ($n40 + ".sha256")))) "its .sha256 goes with it (an orphan makes Z2 report MISSING)"
            Assert-That (Test-Path -LiteralPath (Join-Path $fx.Db ($n30 + ".sha256"))) "a kept dump keeps its .sha256"
        } finally { Remove-TempRoot $fx.Root }
    }

    It "prunes by age when there are enough recent dumps, and leaves files outside db alone" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $fx = New-BackupFixture $repo @{}
        try {
            $n40 = Add-SeedDump $fx 40 $true
            $n3 = Add-SeedDump $fx 3 $true
            $n2 = Add-SeedDump $fx 2 $true
            $loose = Join-Path $fx.Dest "f7five0-1.0.27-before-1.0.28-20261201-0100.dump"
            [IO.File]::WriteAllText($loose, "pre-upgrade dump")
            [IO.File]::SetLastWriteTime($loose, (Get-Date).AddDays(-30))
            $r = Invoke-BackupScript $fx "ok" $null
            Assert-That ($r.ExitCode -eq 0) ("exit code 0 expected, got " + $r.ExitCode + ": " + $r.Out + $r.Err)
            $names = @(Get-DumpFiles $fx | ForEach-Object { $_.Name })
            Assert-That (-not ($names -contains $n40)) "the 40 day old dump is pruned"
            Assert-That (-not (Test-Path -LiteralPath (Join-Path $fx.Db ($n40 + ".sha256")))) "and so is its .sha256"
            Assert-That (($names -contains $n3) -and ($names -contains $n2)) "the recent dumps stay"
            Assert-That ($names.Count -eq 3) ("3 dumps expected (new, 2 d, 3 d), got " + $names.Count)
            Assert-That (Test-Path -LiteralPath $loose) "a pre-upgrade dump in the folder root is never touched"
        } finally { Remove-TempRoot $fx.Root }
    }
}

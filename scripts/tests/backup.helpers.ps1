# Helpers for backup-f7five0.Tests.ps1 and Register-F7Backup.Tests.ps1 (dot-sourced inside each It). Not a test file.
# Works in Windows PowerShell 5.1 and pwsh 7, Pester 3.4 and 5.1. ASCII only.

function Assert-That([bool]$Condition, [string]$Message) {
    if (-not $Condition) { throw "ASSERT FAILED: $Message" }
}

function New-TempRoot([string]$prefix) {
    $root = Join-Path ([IO.Path]::GetTempPath()) ($prefix + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $root | Out-Null
    return $root
}

function Remove-TempRoot([string]$root) {
    try {
        & icacls $root /grant ($env:USERNAME + ":(OI)(CI)F") /T /C /Q 2>&1 | Out-Null
    } catch { }
    try { Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue } catch { }
}

# A real console program standing in for pg_dump.exe / pg_restore.exe: scripts/tests/fakepg.cs built once per PC with
# the .NET Framework csc.exe, cached under %TEMP%. See fakepg.cs for its environment switches.
function Get-FakePgExe([string]$repoRoot) {
    $cs = Join-Path (Join-Path (Join-Path $repoRoot "scripts") "tests") "fakepg.cs"
    $h = (Get-FileHash -LiteralPath $cs -Algorithm SHA256).Hash.Substring(0, 12).ToLower()
    $dir = Join-Path ([IO.Path]::GetTempPath()) ("f7fakepg-" + $h)
    $exe = Join-Path $dir "fakepg.exe"
    if (Test-Path -LiteralPath $exe) { return $exe }
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    $csc = Join-Path $env:SystemRoot "Microsoft.NET"
    $csc = Join-Path (Join-Path (Join-Path $csc "Framework64") "v4.0.30319") "csc.exe"
    if (-not (Test-Path -LiteralPath $csc)) { throw "csc.exe not found at $csc (the .NET Framework 4 compiler is needed to build the fake pg_dump)" }
    $tmpExe = Join-Path $dir ("build-" + [guid]::NewGuid().ToString("N") + ".exe")
    & $csc /nologo /target:exe ("/out:" + $tmpExe) $cs 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $tmpExe)) { throw "csc.exe failed to build the fake pg_dump (exit $LASTEXITCODE)" }
    Move-Item -LiteralPath $tmpExe -Destination $exe -Force
    return $exe
}

# Runs a script under Windows PowerShell 5.1 as a child process (the scheduled task uses 5.1).
# $extraEnv: hashtable of environment variables for the child. $workDir: its current folder.
function Invoke-Ps51([string]$scriptPath, [string]$scriptArgs, [hashtable]$extraEnv, [string]$workDir) {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = Join-Path (Join-Path (Join-Path (Join-Path $env:SystemRoot "System32") "WindowsPowerShell") "v1.0") "powershell.exe"
    $psi.Arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$scriptPath`" $scriptArgs"
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true
    if ($workDir) { $psi.WorkingDirectory = $workDir }
    # The scheduled task starts 5.1 directly, so its PSModulePath is the 5.1 default. A child spawned from a pwsh 7 test
    # host would otherwise inherit pwsh's PSModulePath (PS7 module folders first), which Windows PowerShell 5.1 cannot
    # load Microsoft.PowerShell.Utility from. Unset it here; a test that wants the bad path passes it in $extraEnv.
    [void]$psi.EnvironmentVariables.Remove("PSModulePath")
    if ($extraEnv) { foreach ($k in $extraEnv.Keys) { $psi.EnvironmentVariables[$k] = [string]$extraEnv[$k] } }
    $p = [System.Diagnostics.Process]::Start($psi)
    $outTask = $p.StandardOutput.ReadToEndAsync()
    $errTask = $p.StandardError.ReadToEndAsync()
    if (-not $p.WaitForExit(240000)) {
        try { $p.Kill() } catch { }
        throw "the child powershell.exe did not finish in 240 s"
    }
    [void]$outTask.Wait(10000)
    [void]$errTask.Wait(10000)
    return [pscustomobject]@{ ExitCode = $p.ExitCode; Out = [string]$outTask.Result; Err = [string]$errTask.Result }
}

# A scratch install: <root>\scripts\backup-f7five0.ps1 (the real one from the repo), <root>\runtime\pgsql\bin\pg_dump.exe
# and pg_restore.exe (the fake), <root>\.env, <root>\data\art, <root>\data\metadata-cache and the destination
# <root>\dest (made unless NoDest). The password is a throwaway; its URL-escaped form is what goes in the file.
#   pass in the file : p%40ss%3Aw%21     pass pg_dump must get : p@ss:w!
# Options (hashtable): NoPg, NoDest, Port, UrlQuery, BackupDest.
function New-BackupFixture([string]$repoRoot, [hashtable]$opt) {
    if ($null -eq $opt) { $opt = @{} }
    $root = New-TempRoot "f7bk-"
    $scripts = Join-Path $root "scripts"
    New-Item -ItemType Directory -Path $scripts | Out-Null
    Copy-Item -LiteralPath (Join-Path (Join-Path $repoRoot "scripts") "backup-f7five0.ps1") -Destination (Join-Path $scripts "backup-f7five0.ps1")
    if (-not $opt.NoPg) {
        $bin = Join-Path (Join-Path (Join-Path $root "runtime") "pgsql") "bin"
        New-Item -ItemType Directory -Path $bin -Force | Out-Null
        $fake = Get-FakePgExe $repoRoot
        Copy-Item -LiteralPath $fake -Destination (Join-Path $bin "pg_dump.exe")
        Copy-Item -LiteralPath $fake -Destination (Join-Path $bin "pg_restore.exe")
    }
    $data = Join-Path $root "data"
    foreach ($n in @("art", "metadata-cache")) { New-Item -ItemType Directory -Path (Join-Path $data $n) -Force | Out-Null }
    Set-Content -LiteralPath (Join-Path (Join-Path $data "art") "a.txt") -Value "art bytes"
    Set-Content -LiteralPath (Join-Path (Join-Path $data "metadata-cache") "m.txt") -Value "meta bytes"
    $dest = Join-Path $root "dest"
    if (-not $opt.NoDest) { New-Item -ItemType Directory -Path $dest | Out-Null }
    $port = "55432"; if ($opt.Port) { $port = [string]$opt.Port }
    $tail = ""; if ($opt.UrlQuery) { $tail = $opt.UrlQuery }
    $url = "postgresql+psycopg://" + "f7user" + ":" + "p%40ss%3Aw%21" + "@" + "127.0.0.1:" + $port + "/f7five0" + $tail
    $bd = $dest; if ($opt.ContainsKey("BackupDest")) { $bd = $opt.BackupDest }
    $lines = @("JWT_SECRET=dummy-not-a-secret", ("DATABASE_URL=" + $url), ("BACKUP_DEST=" + $bd))
    $envFile = Join-Path $root ".env"
    [IO.File]::WriteAllText($envFile, (($lines -join "`r`n") + "`r`n"))
    return [pscustomobject]@{
        Root = $root; Script = (Join-Path $scripts "backup-f7five0.ps1"); EnvFile = $envFile; Dest = $dest
        Log = (Join-Path (Join-Path $root "logs") "f7five0-backup.log"); FakeLog = (Join-Path $root "fake-calls.txt")
        Db = (Join-Path $dest "db"); Status = (Join-Path $dest "backup-status.txt")
    }
}

function Invoke-BackupScript($fx, [string]$mode, [hashtable]$extraEnv) {
    $e = @{ F7FAKE_LOG = $fx.FakeLog; F7FAKE_MODE = $mode }
    if ($extraEnv) { foreach ($k in $extraEnv.Keys) { $e[$k] = $extraEnv[$k] } }
    return (Invoke-Ps51 $fx.Script ("-EnvFile `"" + $fx.EnvFile + "`"") $e $fx.Root)
}

function Get-DumpFiles($fx) {
    if (-not (Test-Path -LiteralPath $fx.Db)) { return @() }
    return @(Get-ChildItem -LiteralPath $fx.Db -File | Where-Object { $_.Name -like "*.dump" })
}

function Get-StatusValue($fx, [string]$key) {
    if (-not (Test-Path -LiteralPath $fx.Status)) { return $null }
    foreach ($l in @(Get-Content -LiteralPath $fx.Status)) { if ($l.StartsWith($key + "=")) { return $l.Substring($key.Length + 1) } }
    return $null
}

# A seeded old dump (and its .sha256) in the db folder, named by a stamp $days ago, with that last-write time.
function Add-SeedDump($fx, [int]$days, [bool]$withSha) {
    New-Item -ItemType Directory -Path $fx.Db -Force | Out-Null
    $when = (Get-Date).AddDays(-$days)
    $name = "f7five0-" + $when.ToString("yyyyMMdd-HHmmss") + ".dump"
    $path = Join-Path $fx.Db $name
    [IO.File]::WriteAllText($path, ("seed dump " + $name))
    [IO.File]::SetLastWriteTime($path, $when)
    if ($withSha) {
        $h = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLower()
        [IO.File]::WriteAllText(($path + ".sha256"), ($h + "  " + $name + "`r`n"))
        [IO.File]::SetLastWriteTime(($path + ".sha256"), $when)
    }
    return $name
}

# Pester tests for fix round 3 of the F7FIVE0 backup registration: the go window is a pwsh 7 window, and the Windows
# PowerShell 5.1 children it starts inherit its current folder (C:/Program Files/PowerShell/7). That folder holds a
# PowerShell 7 System.dll; Add-Type's csc.exe looks in the current folder first for the unqualified System.dll it is asked
# to reference, so the F7Acl compile in Test-EnvLockdown failed there ("forwarded to System.Private.CoreLib").
# The child is Windows PowerShell 5.1 (powershell.exe by full path) whatever the host is; PSModulePath is not the cause
# (5.1 drops the PowerShell 7 module folders itself). Scratch folders under %TEMP% only; no admin rights.
# No Should: each It dot-sources the helpers and asserts with Assert-That (Pester 3.4 and 5.1). ASCII only.
# Run: scripts/tests/run-pester.ps1 -Path scripts/tests/work-folder.Tests.ps1 [-PesterModule <5.1 Pester.psd1>]

Describe "start folder of the launching window" {
    It "Test-EnvLockdown.ps1 compiles its ACL helper when started from the pwsh 7 folder (red on a056951)" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $pwshDir = "C:/Program Files/PowerShell/7"
        if (-not (Test-Path -LiteralPath (Join-Path $pwshDir "System.dll"))) {
            $pc = Get-Command pwsh -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($pc) { $pwshDir = Split-Path -Parent $pc.Source }
        }
        Assert-That (Test-Path -LiteralPath (Join-Path $pwshDir "System.dll")) ("this test needs the PowerShell 7 folder with its System.dll; looked in " + $pwshDir)
        $root = New-TempRoot "f7cwd-"
        try {
            $inst = Join-Path $root "inst"
            New-Item -ItemType Directory -Path (Join-Path $inst "cloudflared") -Force | Out-Null
            [IO.File]::WriteAllText((Join-Path $inst ".env"), "JWT_SECRET=dummy-not-a-secret`r`n")
            [IO.File]::WriteAllText((Join-Path (Join-Path $inst "cloudflared") "config.yml"), "tunnel: dummy`r`n")
            $script = Join-Path (Join-Path (Join-Path $repo "installer") "tests") "Test-EnvLockdown.ps1"
            $a = "-InstallDir `"" + $inst + "`" -ServiceNames F7TEST-NoSuchService"
            $ctl = Invoke-Ps51 $script $a @{} $root
            Assert-That ($ctl.Out -match "cloudflared folder and every file in it is private") ("control (started in a scratch folder): the cloudflared check ran: " + $ctl.Out + $ctl.Err)
            Assert-That ($ctl.Out -notmatch "Unable to find type|forwarded to assembly|Cannot add type") ("control: the ACL helper compiled: " + $ctl.Out)
            $r = Invoke-Ps51 $script $a @{} $pwshDir
            Assert-That ($r.Out -match "cloudflared folder and every file in it is private") ("started in the pwsh 7 folder: the cloudflared check ran: " + $r.Out + $r.Err)
            Assert-That ($r.Out -notmatch "Unable to find type|forwarded to assembly|Cannot add type") ("started in the pwsh 7 folder: the ACL helper compiled: " + $r.Out)
            Assert-That ($r.Out -match "RESULT (PASS|FAIL)") ("the check ran to its RESULT line: " + $r.Out + $r.Err)
        } finally { Remove-TempRoot $root }
    }

    It "Register-F7Backup.ps1 runs every child it starts in System32, whatever folder it was started in (red on a056951)" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $pwshDir = "C:/Program Files/PowerShell/7"
        if (-not (Test-Path -LiteralPath $pwshDir)) { $pwshDir = $env:SystemRoot }
        $root = New-TempRoot "f7cwd-"
        try {
            $child = Join-Path $root "child.ps1"
            $src = @'
$ErrorActionPreference = 'Stop'
. (Join-Path (Join-Path $env:F7REPO 'scripts') 'Register-F7Backup.ps1')
$sys = [Environment]::SystemDirectory
$cmd = [System.IO.Path]::Combine($sys, 'cmd.exe')
Set-Location -LiteralPath $env:F7WORK
[Environment]::CurrentDirectory = $env:F7WORK
$r = Invoke-Native $cmd @('/c', 'cd')
Write-Output ('CHILDDIR ' + $r.Output[0])
Write-Output ('KEPTLOC ' + (Get-Location).Path)
Write-Output ('KEPTDIR ' + [Environment]::CurrentDirectory)
$env:F7KEEP = 'before'
$e = Invoke-Native $cmd @('/c', 'echo %F7KEEP%.%F7NEW%') @{ F7KEEP = 'during'; F7NEW = 'set' }
Write-Output ('CHILDENV ' + $e.Output[0])
Write-Output ('KEPTENV ' + $env:F7KEEP + '.' + [string][Environment]::GetEnvironmentVariable('F7NEW', 'Process'))
'@
            Set-Content -LiteralPath $child -Value $src -Encoding ASCII
            $r = Invoke-Ps51 $child "" @{ F7REPO = $repo; F7WORK = $pwshDir } $pwshDir
            Assert-That ($r.ExitCode -eq 0) ("the child finished (exit " + $r.ExitCode + "): " + $r.Out + $r.Err)
            $sysDir = Join-Path $env:SystemRoot "System32"
            $m = [regex]::Match($r.Out, "CHILDDIR (.+)")
            Assert-That ($m.Success -and ($m.Groups[1].Value.Trim() -ieq $sysDir)) ("the native child started in System32 (" + $sysDir + "), got: " + $r.Out)
            $w = (Resolve-Path -LiteralPath $pwshDir).Path.TrimEnd("\")
            $k1 = [regex]::Match($r.Out, "KEPTLOC (.+)").Groups[1].Value.Trim().TrimEnd("\")
            $k2 = [regex]::Match($r.Out, "KEPTDIR (.+)").Groups[1].Value.Trim().TrimEnd("\")
            Assert-That ($k1 -ieq $w) ("the caller's location is restored after the child (" + $w + "), got: " + $k1)
            Assert-That ($k2 -ieq $w) ("the caller's process folder is restored after the child (" + $w + "), got: " + $k2)
            Assert-That ($r.Out -match "CHILDENV during\.set") ("the child saw the variables passed for it: " + $r.Out)
            Assert-That ($r.Out -match "KEPTENV before\.\s") ("the caller's variables are restored after the child: " + $r.Out)
        } finally { Remove-TempRoot $root }
    }

    It "Register-F7Backup.ps1 runs the lockdown check with a TEMP inside the admin-only logs folder, after checking it (red on a056951)" {
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $t = [IO.File]::ReadAllText((Join-Path (Join-Path $repo "scripts") "Register-F7Backup.ps1"))
        $call = [regex]::Match($t, 'Invoke-Native \$psExe @\(.-NoProfile.+')
        if (-not $call.Success) { throw "ASSERT FAILED: the lockdown call was not found" }
        if (-not $call.Value.Contains("TEMP = `$lockTmp; TMP = `$lockTmp")) { throw ("ASSERT FAILED: the lockdown child gets TEMP and TMP from the private folder: " + $call.Value) }
        $i1 = $t.IndexOf("`$lockTmp = Get-AdminOnlyWorkDir (Join-Path (Join-Path `$InstallDir 'logs') 'lockdown-tmp')")
        $i2 = $t.IndexOf($call.Value)
        if ($i1 -lt 0 -or $i1 -gt $i2) { throw "ASSERT FAILED: the private TEMP folder (lockdown-tmp under the logs folder) is checked admin-only before the check runs" }
    }

    It "Get-AdminOnlyWorkDir refuses a folder a normal user can write, one it just made and one that already exists (red on a056951)" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        . (Join-Path (Join-Path $repo "scripts") "Register-F7Backup.ps1")
        $root = New-TempRoot "f7cwd-"
        try {
            $new = Join-Path $root "made-now"
            $msg = ""
            try { [void](Get-AdminOnlyWorkDir $new); $msg = "NO THROW" } catch { $msg = [string]$_.Exception.Message }
            Assert-That ($msg -match "REFUSED|could not set the owner") ("a folder made under a user-writable parent is refused (this run is not elevated): " + $msg)
            $msg2 = ""
            try { [void](Get-AdminOnlyWorkDir $root); $msg2 = "NO THROW" } catch { $msg2 = [string]$_.Exception.Message }
            Assert-That ($msg2 -match "REFUSED") ("an existing folder owned by the running account is refused: " + $msg2)
        } finally { Remove-TempRoot $root }
    }
}

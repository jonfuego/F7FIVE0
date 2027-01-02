# Pester tests for the module-loading hardening (Sentinel gate v1 B1 items 2-4, S1) of the F7FIVE0 backup scripts:
#   scripts/Register-F7Backup.ps1 (elevated), scripts/backup-f7five0.ps1 (SYSTEM task) and
#   installer/tests/Test-EnvLockdown.ps1 (run by Register, elevated).
# Windows PowerShell 5.1 searches Documents/WindowsPowerShell/Modules (writable by the user's non-elevated processes)
# before System32. These scripts switch module autoloading off and import their modules from System32 by full path first.
# Each behaviour test puts FAKE modules (ScheduledTasks, CimCmdlets) first on the child's PSModulePath: a script that
# autoloads by name runs the fake (it writes a marker file and throws); a fixed one never touches it.
#
# No Should; each It dot-sources the helpers and asserts with Assert-That (Pester 3.4 and 5.1). The children are
# Windows PowerShell 5.1 (powershell.exe by full path) whatever the host is. ASCII only. Nothing outside %TEMP% is touched.
# Run: scripts/tests/run-pester.ps1 -Path scripts/tests/module-loading.Tests.ps1 [-PesterModule <5.1 Pester.psd1>]

Describe "module-loading header" {
    It "Register-F7Backup.ps1, backup-f7five0.ps1 and Test-EnvLockdown.ps1 start by turning module autoloading off and importing their modules from System32 by full path" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $base = @("Microsoft.PowerShell.Management", "Microsoft.PowerShell.Utility", "Microsoft.PowerShell.Security")
        $cases = @(
            @{ File = (Join-Path (Join-Path $repo "scripts") "Register-F7Backup.ps1"); Mods = ($base + @("ScheduledTasks")) },
            @{ File = (Join-Path (Join-Path $repo "scripts") "backup-f7five0.ps1"); Mods = $base },
            @{ File = (Join-Path (Join-Path (Join-Path $repo "installer") "tests") "Test-EnvLockdown.ps1"); Mods = ($base + @("CimCmdlets")) }
        )
        foreach ($c in $cases) {
            $name = Split-Path -Leaf $c.File
            $tokens = $null; $errs = $null
            $ast = [System.Management.Automation.Language.Parser]::ParseFile($c.File, [ref]$tokens, [ref]$errs)
            Assert-That (@($errs).Count -eq 0) ($name + " parses")
            $stmts = @($ast.EndBlock.Statements | Where-Object { $_ -isnot [System.Management.Automation.Language.FunctionDefinitionAst] })
            Assert-That ($stmts.Count -gt 0) ($name + " has statements")
            $first = $stmts[0]
            $head = $first.Extent.Text; if ($head.Length -gt 70) { $head = $head.Substring(0, 70) }
            Assert-That ($first -is [System.Management.Automation.Language.IfStatementAst]) ($name + ": the first statement that runs must be the module-loading header, got: " + $head)
            $t = $first.Extent.Text
            Assert-That ($t.Contains("PSModuleAutoLoadingPreference = 'None'")) ($name + ": autoloading is set to None")
            Assert-That ($t.Contains("[Environment]::SystemDirectory")) ($name + ": modules come from the System32 folder")
            Assert-That ($t.Contains("Import-Module -Name ([System.IO.Path]::Combine(")) ($name + ": modules are imported by full path, not by name")
            foreach ($m in $c.Mods) { Assert-That ($t.Contains("'" + $m + "'")) ($name + ": imports " + $m) }
        }
    }

    It "programs are called from System32 by full path, not found through PATH (S1)" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $reg = [IO.File]::ReadAllText((Join-Path (Join-Path $repo "scripts") "Register-F7Backup.ps1"))
        Assert-That (-not $reg.Contains("Invoke-Native 'icacls.exe'")) "Register-F7Backup.ps1 does not run icacls.exe by bare name"
        Assert-That ($reg.Contains("Get-System32Exe 'icacls.exe'")) "Register-F7Backup.ps1 runs icacls.exe from System32"
        foreach ($rel in @("scripts/backup-f7five0.ps1", "installer/tests/Test-EnvLockdown.ps1")) {
            $f = Join-Path $repo $rel
            $tokens = $null; $errs = $null
            $ast = [System.Management.Automation.Language.Parser]::ParseFile($f, [ref]$tokens, [ref]$errs)
            $names = @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.CommandAst] }, $true) | ForEach-Object { $_.GetCommandName() } | Where-Object { $_ })
            Assert-That (-not ($names -contains "robocopy")) ($rel + " does not run robocopy by bare name")
            Assert-That (-not ($names -contains "icacls")) ($rel + " does not run icacls by bare name")
        }
    }

    It "Register-F7Backup.ps1 never loads a planted ScheduledTasks module, and every command it uses resolves to System32 (autoloading off)" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        . (Join-Path $PSScriptRoot "decoy.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $root = New-TempRoot "f7mod-"
        try {
            $decoy = New-DecoyModules $root @{ "ScheduledTasks" = @("New-ScheduledTaskAction", "New-ScheduledTaskTrigger", "New-ScheduledTaskSettingsSet", "New-ScheduledTaskPrincipal", "Register-ScheduledTask", "Get-ScheduledTask", "Get-ScheduledTaskInfo", "Start-ScheduledTask") }
            $marker = Join-Path $root "marker.txt"
            $child = Join-Path $root "child.ps1"
            $src = @'
$ErrorActionPreference = 'Stop'
$file = Join-Path (Join-Path $env:F7REPO 'scripts') 'Register-F7Backup.ps1'
. $file
$sys = [Environment]::SystemDirectory
$mods = [System.IO.Path]::Combine($sys, 'WindowsPowerShell', 'v1.0', 'Modules')
$p = New-F7BackupTaskParts 'C:/x/backup-f7five0.ps1' ([System.IO.Path]::Combine($sys, 'WindowsPowerShell', 'v1.0', 'powershell.exe')) '03:30'
Write-Output ('TASK ' + $p.Principal.UserId)
$tokens = $null; $errs = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($file, [ref]$tokens, [ref]$errs)
$defined = @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true) | ForEach-Object { $_.Name })
$seen = @{}
foreach ($c in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.CommandAst] }, $true)) {
    $n = $c.GetCommandName()
    if (-not $n) { continue }
    if ($defined -contains $n) { continue }
    if ($seen.ContainsKey($n)) { continue }
    $seen[$n] = 1
    $cmd = Get-Command $n -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $cmd) { Write-Output ('BAD not found: ' + $n); continue }
    if ([string]$cmd.CommandType -eq 'Application') { Write-Output ('BAD program by name: ' + $n); continue }
    if ($cmd.Module) {
        $mp = [string]$cmd.Module.Path
        if (-not $mp.StartsWith($mods, [System.StringComparison]::OrdinalIgnoreCase)) { Write-Output ('BAD outside System32: ' + $n + ' from ' + $mp) }
    } elseif (-not ($cmd.PSSnapIn -and $cmd.PSSnapIn.Name -eq 'Microsoft.PowerShell.Core')) {
        Write-Output ('BAD unknown origin: ' + $n)
    }
}
Write-Output ('CHECKED ' + $seen.Count)
'@
            Set-Content -LiteralPath $child -Value $src -Encoding ASCII
            $r = Invoke-Ps51 $child "" @{ PSModulePath = (Get-DecoyModulePath $decoy); F7DECOY_MARKER = $marker; F7REPO = $repo } $root
            $marked = ""; if (Test-Path -LiteralPath $marker) { $marked = [IO.File]::ReadAllText($marker) }
            Assert-That ($marked -eq "") ("the planted ScheduledTasks module was loaded: " + $marked)
            Assert-That ($r.ExitCode -eq 0) ("the child finished (exit " + $r.ExitCode + "): " + $r.Out + $r.Err)
            Assert-That ($r.Out -match "TASK SYSTEM|TASK NT AUTHORITY") ("the task parts were built by the real ScheduledTasks module: " + $r.Out)
            Assert-That ($r.Out -notmatch "BAD ") ("every command resolves to System32: " + $r.Out)
            Assert-That ($r.Out -match "CHECKED \d+") "the command check ran"
        } finally { Remove-TempRoot $root }
    }

    It "Test-EnvLockdown.ps1 never loads a planted CimCmdlets module" {
        . (Join-Path $PSScriptRoot "backup.helpers.ps1")
        . (Join-Path $PSScriptRoot "decoy.helpers.ps1")
        $repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $root = New-TempRoot "f7mod-"
        try {
            $decoy = New-DecoyModules $root @{ "CimCmdlets" = @("Get-CimInstance") }
            $marker = Join-Path $root "marker.txt"
            $inst = Join-Path $root "inst"
            New-Item -ItemType Directory -Path $inst | Out-Null
            [IO.File]::WriteAllText((Join-Path $inst ".env"), "JWT_SECRET=dummy-not-a-secret`r`n")
            $script = Join-Path (Join-Path (Join-Path $repo "installer") "tests") "Test-EnvLockdown.ps1"
            $a = "-InstallDir `"" + $inst + "`" -ServiceNames F7TEST-NoSuchService"
            $r = Invoke-Ps51 $script $a @{ PSModulePath = (Get-DecoyModulePath $decoy); F7DECOY_MARKER = $marker } $root
            $marked = ""; if (Test-Path -LiteralPath $marker) { $marked = [IO.File]::ReadAllText($marker) }
            Assert-That ($marked -eq "") ("the planted CimCmdlets module was loaded: " + $marked)
            Assert-That ($r.Out -match "RESULT (PASS|FAIL)") ("the check ran to its RESULT line (exit " + $r.ExitCode + "): " + $r.Out + $r.Err)
        } finally { Remove-TempRoot $root }
    }
}

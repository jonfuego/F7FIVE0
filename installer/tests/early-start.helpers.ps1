# Helpers for early-start.Tests.ps1 (dot-sourced inside each It). Not a test file.
# Works in Windows PowerShell 5.1 and pwsh 7, Pester 3.4 and 5.1. ASCII only.

function Assert-That([bool]$Condition, [string]$Message) {
    if (-not $Condition) { throw "ASSERT FAILED: $Message" }
}

function Get-InstallFunctionText([string]$installerDir, [string]$name) {
    $tokens = $null; $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $installerDir "install.ps1"), [ref]$tokens, [ref]$errors)
    $fn = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name }, $true) | Select-Object -First 1
    if (-not $fn) { throw "function $name not found in install.ps1" }
    return $fn.Extent.Text
}

# The PSModulePath a Windows PowerShell 5.1 process inherits when PowerShell 7 started it through another
# process (Setup.exe): pwsh's own list, PowerShell 7 folders first.
function Get-Ps7ModulePath {
    $pf = $env:ProgramFiles
    $docs = [Environment]::GetFolderPath("MyDocuments")
    $list = @(
        (Join-Path $docs "PowerShell\Modules"),
        (Join-Path $pf "PowerShell\Modules"),
        (Join-Path $pf "PowerShell\7\Modules"),
        (Join-Path $pf "WindowsPowerShell\Modules"),
        (Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\Modules")
    )
    return ($list -join ";")
}

function Test-HasPowerShell7 {
    return (Test-Path -LiteralPath (Join-Path $env:ProgramFiles "PowerShell\7\Modules\Microsoft.PowerShell.Security"))
}

# Runs a script under Windows PowerShell 5.1 as a child process. $modulePath, when given, replaces its
# PSModulePath. Returns ExitCode, Out and Err.
function Invoke-Ps51([string]$scriptPath, [string]$scriptArgs, [string]$modulePath) {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
    $psi.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$scriptPath`" $scriptArgs"
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true
    if ($modulePath) { $psi.EnvironmentVariables["PSModulePath"] = $modulePath }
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

# A scratch copy of the installer scripts plus install-prefix.ps1: install.ps1 up to (not including) its main
# "try {" block, with the elevation requirement removed, then a few of the calls the real script makes next
# (the Get-CimInstance in Get-ServiceAccountSid and the Get-Acl owner check). It does not install anything.
function New-EarlyStartFixture([string]$installerDir) {
    $root = Join-Path ([IO.Path]::GetTempPath()) ("f7early-" + [guid]::NewGuid().ToString("N"))
    $inst = Join-Path $root "installer"
    New-Item -ItemType Directory -Path $inst -Force | Out-Null
    Get-ChildItem -LiteralPath $installerDir -File | Where-Object { $_.Extension -eq ".ps1" -or $_.Extension -eq ".psd1" } | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $inst $_.Name)
    }
    $text = [IO.File]::ReadAllText((Join-Path $installerDir "install.ps1"))
    $m = [regex]::Match($text, '(?m)^try \{\s*$')
    if (-not $m.Success) { throw "install.ps1 has no main 'try {' line" }
    $prefix = $text.Substring(0, $m.Index)
    $prefix = [regex]::Replace($prefix, '(?m)^#Requires[^\r\n]*\r?\n', "")
    $tail = @'

Write-Host "PREFIX-OK"
$null = Get-ServiceAccountSid
Write-Host "CIM-OK"
$null = (Get-Acl $InstallDir).GetOwner([System.Security.Principal.SecurityIdentifier]).Value
Write-Host "ACL-OK"
try { Stop-Transcript | Out-Null } catch { }
exit 0
'@
    $script = Join-Path $inst "install-prefix.ps1"
    [IO.File]::WriteAllText($script, ($prefix + $tail), (New-Object System.Text.ASCIIEncoding))
    return [pscustomobject]@{ Root = $root; Installer = $inst; Script = $script; Install = (Join-Path $root "F7FIVE0"); Logs = (Join-Path $root "F7FIVE0\logs") }
}

function Invoke-EarlyStart($fx, [string]$answersText, [string]$modulePath) {
    $cfg = Join-Path $fx.Root "answers.json"
    [IO.File]::WriteAllText($cfg, $answersText, (New-Object System.Text.ASCIIEncoding))
    $a = "-InstallDir `"$($fx.Install)`" -ConfigFile `"$cfg`" -NonInteractive"
    return (Invoke-Ps51 $fx.Script $a $modulePath)
}

function Remove-EarlyStartFixture($fx) {
    try { Remove-Item -LiteralPath $fx.Root -Recurse -Force -ErrorAction SilentlyContinue } catch { }
}

function Get-LogText([string]$logs, [string]$filter) {
    $files = @(Get-ChildItem -LiteralPath $logs -Filter $filter -File -ErrorAction SilentlyContinue)
    if ($files.Count -eq 0) { return $null }
    return ((($files | ForEach-Object { [IO.File]::ReadAllText($_.FullName) })) -join "`n")
}

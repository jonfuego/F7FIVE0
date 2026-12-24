# Runs Pester test files and prints one result line per file plus any failures.
# Usage: pwsh -NoProfile -NonInteractive -File <repo>/scripts/tests/run-pester.ps1 -Path <test files> [-Out file]
# Paths are relative to the repo root (this script's grandparent folder). Works with Pester 3.4 and 5.
# ASCII only.
param(
    [Parameter(Mandatory = $true)] [string[]] $Path,
    [string] $Out = "",
    # Full path of a Pester.psd1 to import first (to run the same files under another Pester version).
    [string] $PesterModule = ""
)
$ErrorActionPreference = "Continue"
# Under -File a list arrives as one comma-separated string.
$Path = @($Path | ForEach-Object { $_ -split ',' } | Where-Object { $_ })
if ($PesterModule) { Import-Module -Name $PesterModule -Force }
$loaded = @(Get-Module Pester | Sort-Object Version | Select-Object -Last 1)
if ($loaded.Count -eq 0) { $loaded = @(Get-Module -ListAvailable Pester | Sort-Object Version | Select-Object -Last 1) }
$pesterV5 = ($loaded.Count -gt 0 -and $loaded[0].Version.Major -ge 5)
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$lines = New-Object System.Collections.Generic.List[string]
$mods = @(Get-Module -ListAvailable Pester | Sort-Object Version)
$lines.Add("PowerShell " + $PSVersionTable.PSVersion + "; Pester loaded " + $(if ($loaded.Count) { $loaded[0].Version.ToString() } else { "(none yet)" }) + "; installed " + (($mods | ForEach-Object { $_.Version.ToString() }) -join ", "))
$bad = 0
foreach ($p in $Path) {
    $full = Join-Path $root $p
    if ($pesterV5) { $raw = @(Invoke-Pester -Path $full -PassThru -Output None) }
    else { $raw = @(Invoke-Pester -Path $full -PassThru -Quiet) }
    $res = $raw | Where-Object { $_ -ne $null -and $_.PSObject.Properties.Name -contains "PassedCount" } | Select-Object -Last 1
    $passed = 0; $failed = 0
    if ($res) {
        $passed = $res.PassedCount
        $failed = $res.FailedCount
        $fl = @()
        if ($res.PSObject.Properties.Name -contains "TestResult") { $fl = @($res.TestResult | Where-Object { $_.Result -eq "Failed" }) }
        elseif ($res.PSObject.Properties.Name -contains "Failed") { $fl = @($res.Failed) }
        foreach ($f in $fl) {
            $msg = "" + $f.FailureMessage + $f.ErrorRecord
            $lines.Add("  FAILED: " + $f.Name + " :: " + $msg.Substring(0, [Math]::Min(300, $msg.Length)))
        }
    } else {
        $failed = 1
        $lines.Add("  no result object from Invoke-Pester")
    }
    $lines.Add("$p passed=$passed failed=$failed")
    $bad += $failed
}
foreach ($l in $lines) { Write-Host $l }
if ($Out) { [IO.File]::WriteAllLines($Out, $lines) }
if ($bad -gt 0) { exit 1 } else { exit 0 }

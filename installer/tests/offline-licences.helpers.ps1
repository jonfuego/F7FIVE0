# Helpers for offline-licences.Tests.ps1. Dot-source inside each It, after offline-setup.helpers.ps1:
#   . (Join-Path $PSScriptRoot "offline-licences.helpers.ps1")
# ASCII only. PowerShell 5.1 compatible. Paths use "/" so no backslash escape can be misread.

# Text of one entry of a zip, or $null when there is no such entry.
function Get-ZipEntryText([string]$zipPath, [string]$entryName) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $z = [IO.Compression.ZipFile]::OpenRead($zipPath)
    try {
        $e = $z.Entries | Where-Object { $_.FullName -eq $entryName } | Select-Object -First 1
        if (-not $e) { return $null }
        $r = New-Object IO.StreamReader($e.Open())
        try { return $r.ReadToEnd() } finally { $r.Dispose() }
    } finally { $z.Dispose() }
}

# The bundled runtimes in THIRD-PARTY-NOTICES.txt: returns the manifest keys whose pinned
# Version string the notices text does not contain (so a version bump without a notices
# update is found, and so is a component nobody wrote up).
function Get-MissingNotices([string]$noticesText, $manifest, [string[]]$keys) {
    $missing = @()
    foreach ($k in $keys) {
        $v = "$($manifest[$k].Version)"
        if (-not $v -or $noticesText.IndexOf($v, [StringComparison]::Ordinal) -lt 0) { $missing += $k }
    }
    return $missing
}

# Checks install.ps1 text (not a file, so a broken copy can be tried) for the bundle cleanup rule:
# exactly one Remove-RedistFolder call, after Write-InstallComplete, inside its own try (not the
# install's outer try) whose catch only warns. Returns $null when the rule holds, else what is wrong.
function Test-RedistCleanupGuard([string]$text) {
    $tokens = $null; $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseInput($text, [ref]$tokens, [ref]$errors)
    if ($errors -and $errors.Count -gt 0) { return "does not parse: $($errors[0].Message)" }
    $isCmd = { param($n, $name) ($n -is [System.Management.Automation.Language.CommandAst]) -and ($n.GetCommandName() -eq $name) }
    $rm = @($ast.FindAll({ param($n) & $isCmd $n "Remove-RedistFolder" }, $true))
    $wc = @($ast.FindAll({ param($n) & $isCmd $n "Write-InstallComplete" }, $true))
    if ($rm.Count -ne 1) { return "expected one Remove-RedistFolder call, found $($rm.Count)" }
    if ($wc.Count -ne 1) { return "expected one Write-InstallComplete call, found $($wc.Count)" }
    if ($rm[0].Extent.StartOffset -le $wc[0].Extent.EndOffset) { return "Remove-RedistFolder is not after Write-InstallComplete" }
    $n = $rm[0].Parent
    $try = $null
    while ($n) { if ($n -is [System.Management.Automation.Language.TryStatementAst]) { $try = $n; break }; $n = $n.Parent }
    if ($null -eq $try) { return "Remove-RedistFolder is not inside a try" }
    if ($try.Extent.StartOffset -le $wc[0].Extent.EndOffset) { return "the try around Remove-RedistFolder starts before Write-InstallComplete (it is the install's outer try, so a failure would fail the install)" }
    if (($rm[0].Extent.StartOffset -lt $try.Body.Extent.StartOffset) -or ($rm[0].Extent.EndOffset -gt $try.Body.Extent.EndOffset)) { return "Remove-RedistFolder is not in the try body" }
    if ($try.CatchClauses.Count -lt 1) { return "the try has no catch" }
    $catchBody = $try.CatchClauses[0].Body
    $warn = @($catchBody.FindAll({ param($x) & $isCmd $x "Warn" }, $true))
    if ($warn.Count -lt 1) { return "the catch does not Warn" }
    $stop = @($catchBody.FindAll({ param($x) (($x -is [System.Management.Automation.Language.ThrowStatementAst]) -or (& $isCmd $x "Fail") -or (($x -is [System.Management.Automation.Language.ExitStatementAst]))) }, $true))
    if ($stop.Count -gt 0) { return "the catch stops Setup (throw, Fail or exit)" }
    return $null
}

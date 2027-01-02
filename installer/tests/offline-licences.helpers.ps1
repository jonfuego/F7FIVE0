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

# One numbered entry of THIRD-PARTY-NOTICES.txt ("5. PostgreSQL ..."): from its number to the next
# numbered entry, or to "Not carried by Setup". Returns "" when there is no such entry.
function Get-NoticeItem([string]$text, [int]$n) {
    $t = $text -replace "`r", ""
    $m = [regex]::Match($t, ('(?ms)^' + $n + '\. .*?(?=^\d+\. |^Not carried by Setup|\z)'))
    if ($m.Success) { return $m.Value }
    return ""
}

# Which of the needles the text does not contain (case-sensitive, plain substring).
function Get-MissingIn([string]$text, [string[]]$needles) {
    $missing = @()
    foreach ($n in $needles) { if ($text.IndexOf($n, [StringComparison]::Ordinal) -lt 0) { $missing += $n } }
    return $missing
}

# The ffmpeg written-offer block in the notices: one block between [BEGIN GPL-SOURCE-OFFER] and
# [END GPL-SOURCE-OFFER], so Jon's answer (keep, reword, drop) is a change inside that block only.
# Returns $null when the rule holds, else what is wrong.
function Test-OfferBlock([string]$text) {
    $t = $text -replace "`r", ""
    $rx = '(?ms)^[ \t]*\[BEGIN GPL-SOURCE-OFFER\][^\n]*\n(.*?)^[ \t]*\[END GPL-SOURCE-OFFER\][^\n]*(\n|\z)'
    $found = @([regex]::Matches($t, $rx))
    if ($found.Count -ne 1) { return "expected one marked offer block, found $($found.Count)" }
    $inner = @($found[0].Groups[1].Value -split "`n" | Where-Object { $_.Trim() })
    if ($inner.Count -lt 1) { return "the offer block is empty (drop the markers too when there is no offer)" }
    if ($inner.Count -gt 4) { return "the offer block holds $($inner.Count) lines; keep it to the offer itself" }
    $outside = $t.Remove($found[0].Index, $found[0].Length)
    if ($outside -match '(?i)will point you to|or provide, the source|written offer') { return "offer wording outside the marked block" }
    return $null
}

# The text between the offer block's markers, or $null when there is not exactly one block.
function Get-OfferBlockText([string]$text) {
    $t = $text -replace "`r", ""
    $rx = '(?ms)^[ \t]*\[BEGIN GPL-SOURCE-OFFER\][^\n]*\n(.*?)^[ \t]*\[END GPL-SOURCE-OFFER\]'
    $found = @([regex]::Matches($t, $rx))
    if ($found.Count -ne 1) { return $null }
    return $found[0].Groups[1].Value
}

# Jon's answer on the ffmpeg source (HQ f7-gpl-offer-line, 2027-01-01): the matching source is an
# asset of every release and the block points at it, with no offer made in his name. Returns $null
# when the block does that for the ffmpeg entry of the manifest, else what is wrong.
function Test-OfferBlockSource([string]$text, $ffmpegSpec) {
    $inner = Get-OfferBlockText $text
    if ($null -eq $inner) { return "no single offer block" }
    if ($inner.IndexOf("$($ffmpegSpec.SourceFile)", [StringComparison]::Ordinal) -lt 0) { return "the block does not name the attached file $($ffmpegSpec.SourceFile)" }
    if ($inner.ToUpperInvariant().IndexOf("$($ffmpegSpec.SourceSha256)".ToUpperInvariant(), [StringComparison]::Ordinal) -lt 0) { return "the block does not give the SHA-256 of $($ffmpegSpec.SourceFile) from the manifest" }
    if ($inner -notmatch 'https://github\.com/jonfuego/F7FIVE0/releases') { return "the block does not link the F7FIVE0 releases page" }
    if ($inner -match "(?i)\bask\b|\bwill\b|\bwe'll\b|on request|upon request|written offer|\bprovide\b|point you") { return "the block makes a promise in Jon's name; it may only say where the attached source is" }
    return $null
}

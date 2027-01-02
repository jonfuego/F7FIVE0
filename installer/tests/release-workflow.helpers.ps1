# Helpers for release-workflow.Tests.ps1. Dot-source inside each It:
#   . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
# ASCII only. PowerShell 5.1 compatible. Reads .github/workflows/release.yml as text (no YAML
# parser needed: the workflow is laid out with two-space job keys and six-space step keys).
# $env:F7_RELEASE_WORKFLOW points the suite at another copy of the file (used to run the suite
# against the old workflow and show it red).

function Assert-That($cond, [string]$msg) {
    if (-not $cond) { throw "ASSERT FAILED: $msg" }
}

function Get-WorkflowPath {
    if ($env:F7_RELEASE_WORKFLOW) { return $env:F7_RELEASE_WORKFLOW }
    return (Join-Path $PSScriptRoot "../../.github/workflows/release.yml")
}

# The workflow text with LF line ends and whole-line comments removed (a comment that names the
# token is not a use of it).
function Get-WorkflowText([string]$path) {
    if (-not $path) { $path = Get-WorkflowPath }
    $t = [IO.File]::ReadAllText((Resolve-Path $path).Path)
    $t = $t -replace "`r`n", "`n"
    $keep = @()
    foreach ($l in ($t -split "`n")) { if ($l -notmatch '^\s*#') { $keep += $l } }
    return ($keep -join "`n")
}

# Job name -> the job's text (everything under "  <name>:" up to the next job).
function Get-WorkflowJobs([string]$text) {
    $names = New-Object System.Collections.ArrayList
    $bodies = @{}
    $inJobs = $false
    $cur = $null
    foreach ($l in ($text -split "`n")) {
        if (-not $inJobs) { if ($l -match '^jobs:\s*$') { $inJobs = $true }; continue }
        if ($l -match '^[A-Za-z]') { break }
        if ($l -match '^  ([A-Za-z0-9_-]+):\s*$') {
            $cur = $Matches[1]
            [void]$names.Add($cur)
            $bodies[$cur] = New-Object System.Collections.ArrayList
            continue
        }
        if ($cur) { [void]$bodies[$cur].Add($l) }
    }
    $result = @{}
    foreach ($n in $names) { $result[$n] = ($bodies[$n] -join "`n") }
    return $result
}

function Test-JobPermission([string]$jobText, [string]$scope, [string]$level) {
    return ($jobText -match ("(?m)^      " + [regex]::Escape($scope) + ":\s*" + [regex]::Escape($level) + "\s*$"))
}

# Every line that is shell script in the given text: the body of each "run: |" block and each
# one-line "run: cmd".
function Get-RunScriptLines([string]$text) {
    $out = New-Object System.Collections.ArrayList
    $lines = $text -split "`n"
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match '^(\s*)(?:- )?run:\s*(.*)$') {
            $ind = $Matches[1].Length
            $rest = $Matches[2].Trim()
            if ($rest -eq '|' -or $rest -eq '|-' -or $rest -eq '>') {
                $j = $i + 1
                while ($j -lt $lines.Count -and ($lines[$j].Trim() -eq '' -or ($lines[$j].Length - $lines[$j].TrimStart().Length) -gt $ind)) {
                    [void]$out.Add($lines[$j])
                    $j++
                }
                $i = $j - 1
            } else {
                [void]$out.Add($rest)
            }
        }
    }
    return @($out)
}

# Script lines that hold a GitHub expression: the text is pasted into the script before it runs,
# so the value has to come in through env: instead.
function Find-RunExpressions([string]$text) {
    return @(Get-RunScriptLines $text | Where-Object { $_ -match '\$\{\{' })
}

# Script lines that install or run a tool without an exact version.
function Find-UnpinnedTools([string[]]$scriptLines) {
    $bad = @()
    foreach ($l in $scriptLines) {
        if ($l -match '\bchoco\s+install\b' -and $l -notmatch '--version\s+\d') { $bad += $l }
        elseif ($l -match '\bpip3?\s+install\b' -and $l -notmatch '==\d') { $bad += $l }
        elseif ($l -match '\bpipx\s+run\b' -and $l -notmatch '--spec\s+\S+==\d') { $bad += $l }
        elseif ($l -match '\bnpx\b' -and $l -notmatch '\S@\d+\.\d+\.\d+') { $bad += $l }
    }
    return $bad
}

# The "owner/repo@ref" of every uses: line.
function Get-UsesList([string]$text) {
    $r = @()
    foreach ($l in ($text -split "`n")) {
        if ($l -match '^\s*(?:- )?uses:\s*(\S+)') { $r += $Matches[1] }
    }
    return $r
}

# The body of the run: | block of the step called $stepName in one job's text, dedented. $null
# when the job has no such step.
function Get-StepScript([string]$jobText, [string]$stepName) {
    if (-not $jobText) { return $null }
    $lines = $jobText -split "`n"
    $start = -1
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match ('^\s*- name:\s*' + [regex]::Escape($stepName) + '\s*$')) { $start = $i; break }
    }
    if ($start -lt 0) { return $null }
    $stepIndent = $lines[$start].Length - $lines[$start].TrimStart().Length
    $end = $lines.Count
    for ($i = $start + 1; $i -lt $lines.Count; $i++) {
        $l = $lines[$i]
        if ($l.Trim() -ne '' -and ($l.Length - $l.TrimStart().Length) -eq $stepIndent -and $l.TrimStart().StartsWith('- ')) { $end = $i; break }
    }
    $run = -1
    for ($i = $start; $i -lt $end; $i++) { if ($lines[$i] -match '^\s+run:\s*\|\s*$') { $run = $i; break } }
    if ($run -lt 0) { return $null }
    $runIndent = $lines[$run].Length - $lines[$run].TrimStart().Length
    $body = @()
    for ($i = $run + 1; $i -lt $end; $i++) {
        $l = $lines[$i]
        if ($l.Trim() -ne '' -and ($l.Length - $l.TrimStart().Length) -le $runIndent) { break }
        $body += $l
    }
    $min = 1000
    foreach ($l in $body) { if ($l.Trim() -ne '') { $n = $l.Length - $l.TrimStart().Length; if ($n -lt $min) { $min = $n } } }
    if ($min -eq 1000) { $min = 0 }
    $ded = @()
    foreach ($l in $body) { if ($l.Length -ge $min) { $ded += $l.Substring($min) } else { $ded += '' } }
    return ($ded -join "`n")
}

function New-StepWork {
    $w = Join-Path $env:TEMP ("f7-relwf-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $w | Out-Null
    return $w
}

# Runs one step's script in a child shell (pwsh when present, as on the runner; else Windows
# PowerShell), with ErrorActionPreference Stop as GitHub's pwsh shell sets. Only the variables in
# $envVars are set among the ones the workflow reads; GITHUB_OUTPUT is a file in $workDir.
# Returns ExitCode, Text (stdout and stderr) and Output (what the script wrote to GITHUB_OUTPUT).
function Invoke-StepScript([string]$script, [hashtable]$envVars, [string]$workDir) {
    $names = @("SIGNPATH_API_TOKEN", "SIGNPATH_ORGANIZATION_ID", "SIGNPATH_PROJECT_SLUG", "SIGNPATH_SIGNING_POLICY_SLUG",
        "SIGNPATH_EXPECTED_SUBJECT", "SIGNING_REQUIRED", "IS_TAG", "SIGN_REQUESTED", "SIGNED_DIR", "VERSION", "GITHUB_OUTPUT")
    $shell = Join-Path $PSHOME "powershell.exe"
    $p = Get-Command pwsh -ErrorAction SilentlyContinue
    if ($p) { $shell = $p.Source }
    $saved = @{}
    foreach ($n in $names) { $saved[$n] = [Environment]::GetEnvironmentVariable($n) }
    $id = [guid]::NewGuid().ToString("N")
    $tmp = Join-Path $workDir ("step-" + $id + ".ps1")
    $outFile = Join-Path $workDir ("out-" + $id + ".txt")
    [IO.File]::WriteAllText($tmp, ("`$ErrorActionPreference = 'Stop'`n" + $script), (New-Object Text.ASCIIEncoding))
    $rc = -1
    $text = ""
    try {
        foreach ($n in $names) { [Environment]::SetEnvironmentVariable($n, $null) }
        foreach ($k in $envVars.Keys) { [Environment]::SetEnvironmentVariable($k, [string]$envVars[$k]) }
        [Environment]::SetEnvironmentVariable("GITHUB_OUTPUT", $outFile)
        Push-Location $workDir
        try {
            $text = & $shell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $tmp 2>&1 | Out-String
            $rc = $LASTEXITCODE
        } finally { Pop-Location }
    } finally {
        foreach ($n in $names) { [Environment]::SetEnvironmentVariable($n, $saved[$n]) }
    }
    $o = ""
    if (Test-Path -LiteralPath $outFile) { $o = (Get-Content -LiteralPath $outFile) -join "`n" }
    return @{ ExitCode = $rc; Text = $text; Output = $o; Shell = $shell }
}

# A copy of a signed file with one byte changed inside the signed part: the certificate is still
# there (so the subject reads the same) but the signature no longer checks out.
function New-TamperedCopy([string]$src, [string]$dest) {
    $b = [IO.File]::ReadAllBytes($src)
    $i = 3000
    $b[$i] = [byte](($b[$i] + 1) % 256)
    [IO.File]::WriteAllBytes($dest, $b)
    $sig = Get-AuthenticodeSignature -LiteralPath $dest
    if ($sig.Status -eq "Valid") { throw "ASSERT FAILED: the tampered copy still reads as Valid; pick another byte" }
    if (-not $sig.SignerCertificate) { throw "ASSERT FAILED: the tampered copy lost its certificate, so it does not test the status check" }
}

# A file with a valid embedded or catalog Authenticode signature to stand in for a signed Setup.exe.
# Returns @{ Path; Subject } (a copy named F7FIVE0-Setup-<version>.exe in $dir), or $null.
function New-SignedDonor([string]$dir, [string]$version) {
    $cands = @()
    if ($env:ProgramFiles) { $cands += (Join-Path $env:ProgramFiles "PowerShell/7/pwsh.exe") }
    $cands += (Join-Path $PSHOME "powershell.exe")
    $cands += (Join-Path $env:windir "System32/notepad.exe")
    $cands += (Join-Path $env:windir "System32/cmd.exe")
    foreach ($c in $cands) {
        if (-not (Test-Path -LiteralPath $c)) { continue }
        $dest = Join-Path $dir ("F7FIVE0-Setup-" + $version + ".exe")
        Copy-Item -LiteralPath $c -Destination $dest -Force
        $sig = Get-AuthenticodeSignature -LiteralPath $dest
        if ($sig.Status -eq "Valid" -and $sig.SignerCertificate) { return @{ Path = $dest; Subject = $sig.SignerCertificate.Subject } }
        Remove-Item -LiteralPath $dest -Force
    }
    return $null
}

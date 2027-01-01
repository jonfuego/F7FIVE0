# Helpers for release-token-exposure.Tests.ps1 (Checker S1, offline-setup_release_v2_checker_v1.md):
# every way the SignPath token can reach a step other than the two SignPath steps of the sign job.
# Dot-source release-workflow.helpers.ps1 first (Get-WorkflowText, Get-WorkflowJobs, Assert-That), then:
#   . (Join-Path $PSScriptRoot "release-exposure.helpers.ps1")
# ASCII only. PowerShell 5.1 compatible. No YAML parser: the workflow is laid out with two-space job
# keys, four-space job settings and six-space step keys (release-workflow.helpers.ps1 relies on that too).

# Everything above "jobs:" (name, on, permissions, and any workflow-level env or defaults).
function Get-WorkflowPreamble([string]$text) {
    $keep = @()
    foreach ($l in ($text -split "`n")) {
        if ($l -match '^jobs:\s*$') { break }
        $keep += $l
    }
    return ($keep -join "`n")
}

# A job's own env: block (job level, four spaces in), or "" when it has none.
function Get-JobEnvBlock([string]$jobText) {
    $lines = $jobText -split "`n"
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match '^    env:\s*(.*)$') {
            $out = @($Matches[1])
            $j = $i + 1
            while ($j -lt $lines.Count -and ($lines[$j].Trim() -eq '' -or $lines[$j].StartsWith('     '))) { $out += $lines[$j]; $j++ }
            return ($out -join "`n")
        }
    }
    return ""
}

# The steps of a job, each @{ Name; Text }. Name is "" for a step without one (a bare uses:).
function Get-JobSteps([string]$jobText) {
    $steps = @()
    $cur = $null
    $inSteps = $false
    foreach ($l in ($jobText -split "`n")) {
        if (-not $inSteps) { if ($l -match '^    steps:\s*$') { $inSteps = $true }; continue }
        if ($l -match '^      - ') {
            if ($cur) { $steps += , $cur }
            $cur = @{ Name = ""; Text = $l }
        } elseif ($cur) {
            $cur.Text = $cur.Text + "`n" + $l
        }
        if ($cur -and $cur.Name -eq "" -and $l -match '^(?:      - |        )name:\s*(.+?)\s*$') { $cur.Name = $Matches[1] }
    }
    if ($cur) { $steps += , $cur }
    return $steps
}

# What is wrong with the workflow text as far as the token goes; an empty list when nothing is.
#  - the secrets context above jobs: (a workflow-level env: reaches every step of every job);
#  - a job-level env: that reads secrets (reaches every step of that job);
#  - any use of the secrets context in a job other than sign, in any form (secrets.X, secrets[...],
#    toJSON(secrets)), not only the token's name;
#  - in sign, any use of the secrets context other than secrets.SIGNPATH_API_TOKEN, and any step other
#    than the presence check and the SignPath step that reads it.
function Find-TokenExposure([string]$text) {
    $p = @()
    $jobs = Get-WorkflowJobs $text
    $pre = Get-WorkflowPreamble $text
    if ($pre -match '(?i)\bsecrets\b') { $p += "the secrets context is used above jobs: (workflow level)" }
    foreach ($n in @($jobs.Keys)) {
        $j = $jobs[$n]
        if ((Get-JobEnvBlock $j) -match '(?i)\bsecrets\b') { $p += "job $n has a job-level env: that reads secrets" }
        if ($n -ne "sign" -and $j -match '(?i)\bsecrets\b') { $p += "job $n uses the secrets context; only sign may" }
    }
    if ($jobs.ContainsKey("sign")) {
        $s = $jobs["sign"]
        $all = @([regex]::Matches($s, '(?i)\bsecrets\b')).Count
        $tok = @([regex]::Matches($s, '\bsecrets\.SIGNPATH_API_TOKEN\b')).Count
        if ($all -ne $tok) { $p += "sign uses the secrets context in a form other than secrets.SIGNPATH_API_TOKEN (toJSON(secrets), secrets[...], another name)" }
        $want = @("SignPath available?", "Submit Setup.exe to SignPath")
        $holders = @(Get-JobSteps $s | Where-Object { $_.Text -match '(?i)\bsecrets\b' } | ForEach-Object { $_.Name })
        $extra = @($holders | Where-Object { $want -notcontains $_ })
        if ($extra.Count -gt 0) { $p += "sign: steps other than the presence check and the SignPath step read a secret: '$($extra -join "', '")'" }
    }
    return $p
}

# Adds one line to the env: block of the named step (the step must already have one).
function Add-StepEnvLine([string]$text, [string]$stepName, [string]$envLine) {
    $at = $text.IndexOf("- name: $stepName`n", [StringComparison]::Ordinal)
    if ($at -lt 0) { throw "mutant: no step called '$stepName'" }
    $envAt = $text.IndexOf("`n        env:`n", $at, [StringComparison]::Ordinal)
    $next = $text.IndexOf("`n      - ", $at + 1, [StringComparison]::Ordinal)
    if ($envAt -lt 0 -or ($next -ge 0 -and $envAt -gt $next)) { throw "mutant: step '$stepName' has no env: block" }
    $marker = "`n        env:`n"
    $ins = $envAt + $marker.Length
    return $text.Insert($ins, "          $envLine`n")
}

# The workflow with one way of exposing the token added. Kinds:
#  A1 workflow-level env: above jobs:        A1b job-level env: in build
#  A1c job-level env: in sign                A2 toJSON(secrets) in a build step env
#  A2b secrets['...'] in a publish step env  A2c toJSON(secrets) in a sign step other than the two
#  A4 the token in the env of a sign step other than the two
function New-ExposureMutant([string]$text, [string]$kind) {
    $t = $text -replace "`r`n", "`n"
    $tok = '${{ secrets.SIGNPATH_API_TOKEN }}'
    switch ($kind) {
        "A1" { $r = $t.Replace("`njobs:`n", "`nenv:`n  SIGNPATH_API_TOKEN: $tok`n`njobs:`n") }
        "A1b" { $r = $t.Replace("  build:`n    needs: prepare`n", "  build:`n    needs: prepare`n    env:`n      LEAK: $tok`n") }
        "A1c" { $r = $t.Replace("  sign:`n    needs: build`n", "  sign:`n    needs: build`n    env:`n      LEAK: $tok`n") }
        "A2" { $r = Add-StepEnvLine $t "Zip" 'ALL: ${{ toJSON(secrets) }}' }
        "A2b" { $r = Add-StepEnvLine $t "Attach and publish" "LEAK: `${{ secrets['SIGNPATH_API_TOKEN'] }}" }
        "A2c" { $r = Add-StepEnvLine $t "Check the signed Setup.exe" 'ALL: ${{ toJSON(secrets) }}' }
        "A4" { $r = Add-StepEnvLine $t "Check the signed Setup.exe" "LEAK: $tok" }
        default { throw "unknown mutant kind $kind" }
    }
    if ($r -eq $t) { throw "mutant $kind changed nothing; the workflow layout moved" }
    return $r
}

# Pester tests for Checker S1 (offline-setup_release_v2_checker_v1.md), gate 3 (secrets): the
# token-exposure tests used to look only inside job bodies and for the token's literal name, so a
# workflow-level env: (A1) or toJSON(secrets) / secrets[...] in a step that runs choco, pipx or npx
# (A2) passed. These tests catch every way the SignPath secret can reach a step other than the
# presence check and the SignPath step of the sign job, and each way is a mutant below.
# No network, no admin rights, no workflow run. Written for Pester 3.4 and 5 alike: no Should.
# Every It loads its own helpers. Paths use "/" on purpose.
# Red run on another copy of the workflow: $env:F7_RELEASE_WORKFLOW = <path of that copy>.
# Run: scripts\tests\run-pester.ps1 -Path installer/tests/release-token-exposure.Tests.ps1
# Windows PowerShell 5.1 compatible, ASCII only.

Describe "S1 (Checker): the token reaches no step but the SignPath steps of the sign job" {
    It "the workflow has no workflow-level or job-level env with a secret, no secrets context outside sign, and only the two SignPath steps read it inside sign" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-exposure.helpers.ps1")
        $problems = @(Find-TokenExposure (Get-WorkflowText))
        Assert-That ($problems.Count -eq 0) "token exposure: $($problems -join ' | ')"
    }
    It "the two steps that may read the token exist and read it (so the scan looked at something)" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-exposure.helpers.ps1")
        $jobs = Get-WorkflowJobs (Get-WorkflowText)
        Assert-That ($jobs.ContainsKey("sign")) "there is a job called sign"
        $holders = @(Get-JobSteps $jobs["sign"] | Where-Object { $_.Text -match 'secrets\.SIGNPATH_API_TOKEN' } | ForEach-Object { $_.Name })
        Assert-That ($holders.Count -eq 2) "two steps read the token, got $($holders.Count): $($holders -join ', ')"
        Assert-That ($holders -contains "SignPath available?") "the presence check reads it"
        Assert-That ($holders -contains "Submit Setup.exe to SignPath") "the SignPath step reads it"
        Assert-That ((Get-WorkflowPreamble (Get-WorkflowText)) -match 'permissions:') "the preamble scan sees the top of the file"
    }
    It "CONTROL: each way of exposing the token is flagged (A1 workflow env, A1b build env, A1c sign env, A2 toJSON(secrets) in build, A2b secrets[...] in publish, A2c toJSON(secrets) and A4 the token in another sign step)" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-exposure.helpers.ps1")
        $text = Get-WorkflowText
        foreach ($k in @("A1", "A1b", "A1c", "A2", "A2b", "A2c", "A4")) {
            $mutant = New-ExposureMutant $text $k
            $problems = @(Find-TokenExposure $mutant)
            Assert-That ($problems.Count -ge 1) "mutant $k must be flagged"
        }
    }
    It "CONTROL: the two mutants Checker found (A1, A2) pass the older literal-name checks and are caught only by the new ones" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-exposure.helpers.ps1")
        $text = Get-WorkflowText
        # On an already exposed copy of the workflow the first It is the red one; a mutant made on top of it proves nothing.
        if (@(Find-TokenExposure $text).Count -gt 0) { return }
        $a1 = New-ExposureMutant $text "A1"
        $a2 = New-ExposureMutant $text "A2"
        # The old S1 check: the name appears in no job but sign, and only that one secret is read.
        $oldA1 = @((Get-WorkflowJobs $a1).Keys | Where-Object { $_ -ne "sign" -and (Get-WorkflowJobs $a1)[$_] -match 'SIGNPATH_API_TOKEN' })
        Assert-That ($oldA1.Count -eq 0) "A1 hides from the per-job name check (the token name is above jobs:)"
        $oldA2 = @((Get-WorkflowJobs $a2).Keys | Where-Object { $_ -ne "sign" -and (Get-WorkflowJobs $a2)[$_] -match 'SIGNPATH_API_TOKEN' })
        Assert-That ($oldA2.Count -eq 0) "A2 hides from the per-job name check (no token name, no secrets.X)"
        Assert-That ((@([regex]::Matches($a2, 'secrets\.([A-Za-z0-9_]+)')).Count) -eq (@([regex]::Matches($text, 'secrets\.([A-Za-z0-9_]+)')).Count)) "A2 adds no secrets.X for the old one-secret check to see"
        Assert-That (@(Find-TokenExposure $a1).Count -ge 1) "the new scan flags A1"
        Assert-That (@(Find-TokenExposure $a2).Count -ge 1) "the new scan flags A2"
    }
}

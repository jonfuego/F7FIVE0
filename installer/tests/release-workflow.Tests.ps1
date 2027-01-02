# Pester tests for the release workflow (.github/workflows/release.yml) after Sentinel's gate on the
# SignPath token (offline-setup_release_v1_sentinel_v1.md): S1 the token is read by one small job,
# S2 signing goes through SignPath's own action, S3 a tag build cannot publish unsigned once
# SIGNING_REQUIRED is on, N1 no ${{ }} inside a run script, pinned tools, and the checks that a
# failed or wrong signature stops the release.
# No network, no admin rights, no workflow run. Written for Pester 3.4 and 5 alike: no Should.
# Every It loads its own helpers. Paths use "/" on purpose.
# Red run on another copy of the workflow: $env:F7_RELEASE_WORKFLOW = <path of that copy>.
# Run: scripts\tests\run-pester.ps1 -Path installer/tests/release-workflow.Tests.ps1
# Windows PowerShell 5.1 compatible, ASCII only.

Describe "S1: the SignPath token is read by the sign job and nothing else" {
    It "SIGNPATH_API_TOKEN appears in the sign job only, and it is the only secret the file reads" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        $text = Get-WorkflowText
        $jobs = Get-WorkflowJobs $text
        Assert-That ($jobs.ContainsKey("sign")) "there is a job called sign (jobs found: $(($jobs.Keys | Sort-Object) -join ', '))"
        foreach ($n in $jobs.Keys) {
            if ($n -ne "sign") { Assert-That ($jobs[$n] -notmatch 'SIGNPATH_API_TOKEN') "job $n must not mention SIGNPATH_API_TOKEN" }
        }
        Assert-That ($jobs["sign"] -match 'secrets\.SIGNPATH_API_TOKEN') "the sign job reads the token"
        $secrets = @([regex]::Matches($text, 'secrets\.([A-Za-z0-9_]+)') | ForEach-Object { $_.Groups[1].Value } | Sort-Object -Unique)
        Assert-That ((@($secrets | Where-Object { $_ -ne "SIGNPATH_API_TOKEN" })).Count -eq 0) "no other secret is read; found: $($secrets -join ', ')"
    }
    It "the job with the token cannot write to the repository and runs no package tool" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        $jobs = Get-WorkflowJobs (Get-WorkflowText)
        Assert-That ($jobs.ContainsKey("sign")) "there is a job called sign"
        $s = $jobs["sign"]
        Assert-That (-not (Test-JobPermission $s "contents" "write")) "sign must not have contents: write"
        Assert-That (Test-JobPermission $s "contents" "read") "sign sets its own permissions (contents: read)"
        $tools = @(Get-RunScriptLines $s | Where-Object { $_ -match '\b(choco|pip3?|pipx|npx|npm|node|python)\b' })
        Assert-That ($tools.Count -eq 0) "sign runs no package or script tool: $($tools -join ' | ')"
    }
    It "no job that runs choco, pip, pipx or npx can write to the repository or see the token" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        $jobs = Get-WorkflowJobs (Get-WorkflowText)
        $seen = 0
        foreach ($n in $jobs.Keys) {
            $tools = @(Get-RunScriptLines $jobs[$n] | Where-Object { $_ -match '\b(choco|pip3?|pipx|npx)\b' })
            if ($tools.Count -eq 0) { continue }
            $seen++
            Assert-That (-not (Test-JobPermission $jobs[$n] "contents" "write")) "job $n runs third-party tools and has contents: write"
            Assert-That ($jobs[$n] -notmatch 'SIGNPATH_API_TOKEN') "job $n runs third-party tools and sees the token"
        }
        Assert-That ($seen -ge 1) "at least one job runs the build tools (so this check looked at something)"
    }
    It "checkout does not leave the GitHub token in .git/config" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        $text = Get-WorkflowText
        $lines = $text -split "`n"
        $n = 0
        for ($i = 0; $i -lt $lines.Count; $i++) {
            if ($lines[$i] -match 'uses:\s*actions/checkout@') {
                $n++
                $window = ($lines[($i + 1)..([Math]::Min($i + 3, $lines.Count - 1))]) -join "`n"
                Assert-That ($window -match 'persist-credentials:\s*false') "checkout at line $($i + 1) sets persist-credentials: false"
            }
        }
        Assert-That ($n -ge 1) "the workflow checks out the repo at least once"
    }
}

Describe "A failed signing publishes nothing" {
    It "publish needs sign, runs on tags only, and nothing overrides a failure" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        $text = Get-WorkflowText
        $jobs = Get-WorkflowJobs $text
        Assert-That ($jobs.ContainsKey("publish")) "there is a job called publish (jobs found: $(($jobs.Keys | Sort-Object) -join ', '))"
        Assert-That ($jobs["publish"] -match "(?m)^    needs:.*\bsign\b") "publish lists sign in needs"
        Assert-That ($jobs["publish"] -match "(?m)^    if:\s*github\.ref_type == 'tag'\s*$") "publish runs for tags only"
        Assert-That ($text -notmatch 'always\(\)') "no always() anywhere"
        Assert-That ($text -notmatch 'continue-on-error') "no continue-on-error anywhere"
        Assert-That ($jobs["publish"] -notmatch '(?m)^    if:.*(failure|cancelled|always)\(') "publish's if does not run after a failure"
        Assert-That (Test-JobPermission $jobs["publish"] "contents" "write") "publish is the job that writes the release"
    }
    It "the unsigned file goes to SignPath before any third-party tool runs in the build job" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        $jobs = Get-WorkflowJobs (Get-WorkflowText)
        Assert-That ($jobs.ContainsKey("build")) "there is a job called build"
        $b = $jobs["build"]
        $up = $b.IndexOf("name: unsigned-setup")
        $sbom = $b.IndexOf("cyclonedx")
        Assert-That ($up -ge 0) "the build job uploads the artifact unsigned-setup"
        Assert-That ($sbom -ge 0) "the build job still makes the SBOMs"
        Assert-That ($up -lt $sbom) "unsigned-setup is uploaded before the SBOM tools run"
    }
}

Describe "S2: signing goes through SignPath's own action" {
    It "the sign job uses the pinned SignPath action with the artifact id, a wait and an output folder; no hand-built REST call" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        $text = Get-WorkflowText
        $jobs = Get-WorkflowJobs $text
        Assert-That ($jobs.ContainsKey("sign")) "there is a job called sign"
        $s = $jobs["sign"]
        Assert-That ($s -match 'uses:\s*signpath/github-action-submit-signing-request@[0-9a-f]{40}\b') "the sign job uses signpath/github-action-submit-signing-request pinned by SHA"
        foreach ($k in @("api-token:", "organization-id:", "project-slug:", "signing-policy-slug:", "github-artifact-id:", "wait-for-completion:", "wait-for-completion-timeout-in-seconds:", "output-artifact-directory:")) {
            Assert-That ($s.Contains($k)) "the SignPath step sets $k"
        }
        Assert-That ($s -match 'api-token:\s*\$\{\{\s*secrets\.SIGNPATH_API_TOKEN\s*\}\}') "the token goes in as the action's api-token"
        Assert-That ($text -notmatch 'Invoke-RestMethod|Invoke-WebRequest|app\.signpath\.io') "no hand-built call to app.signpath.io"
        $others = @($jobs.Keys | Where-Object { $_ -ne "sign" -and $jobs[$_] -match 'signpath/' })
        Assert-That ($others.Count -eq 0) "only the sign job uses the SignPath action; also in: $($others -join ', ')"
    }
    It "every uses: is pinned to a 40-character SHA, and the only non-actions owner is SignPath" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        $uses = @(Get-UsesList (Get-WorkflowText))
        Assert-That ($uses.Count -ge 5) "found the uses: lines (got $($uses.Count))"
        foreach ($u in $uses) {
            Assert-That ($u -match '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+@[0-9a-f]{40}$') "$u is pinned by full SHA"
            Assert-That ($u -match '^(actions/|signpath/github-action-submit-signing-request@)') "$u is an actions/* action or the SignPath action"
        }
    }
    It "every package tool is pinned to an exact version" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        $jobs = Get-WorkflowJobs (Get-WorkflowText)
        $all = @()
        foreach ($n in $jobs.Keys) { $all += @(Get-RunScriptLines $jobs[$n]) }
        $tools = @($all | Where-Object { $_ -match '\b(choco|pip3?|pipx|npx)\b' })
        Assert-That ($tools.Count -ge 4) "found the tool lines (choco, pip, pipx, two npx); got $($tools.Count)"
        $bad = @(Find-UnpinnedTools $all)
        Assert-That ($bad.Count -eq 0) "unpinned: $($bad -join ' | ')"
    }
    It "CONTROL: the pin check flags the unpinned forms the old workflow used" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        $old = @(
            'if (-not (Test-Path x)) { choco install innosetup -y --no-progress }',
            'python -m pip install --upgrade pipx',
            'pipx run --spec cyclonedx-bom cyclonedx-py requirements a.lock',
            'npx --yes @cyclonedx/cyclonedx-npm --ignore-npm-errors x')
        $bad = @(Find-UnpinnedTools $old)
        Assert-That ($bad.Count -eq 4) "all four old lines are flagged, got $($bad.Count)"
        $good = @(
            'choco install innosetup --version 6.7.1 -y --no-progress',
            'python -m pip install pipx==1.22.0',
            'pipx run --spec cyclonedx-bom==9.0.2 cyclonedx-py requirements a.lock',
            'npx --yes @cyclonedx/cyclonedx-npm@7.0.1 --ignore-npm-errors x')
        Assert-That (@(Find-UnpinnedTools $good).Count -eq 0) "the pinned forms pass"
    }
}

Describe "N1: no GitHub expression inside a run script" {
    It "run scripts take their values from env:, not from pasted expressions" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        $text = Get-WorkflowText
        $lines = @(Get-RunScriptLines $text)
        Assert-That ($lines.Count -gt 20) "found the run scripts (got $($lines.Count) lines)"
        $bad = @(Find-RunExpressions $text)
        Assert-That ($bad.Count -eq 0) "expressions inside run scripts: $(($bad | ForEach-Object { $_.Trim() }) -join ' | ')"
    }
    It "CONTROL: the scan flags an expression in a block and in a one-line run" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        $block = "    steps:`n      - name: x`n        run: |`n          `$v = `"`${{ inputs.version }}`"`n          echo ok`n      - name: y`n        run: echo `${{ github.ref_name }}`n      - name: z`n        env:`n          V: `${{ inputs.version }}`n        run: echo `$env:V"
        $bad = @(Find-RunExpressions $block)
        Assert-That ($bad.Count -eq 2) "two run lines are flagged and the env: line is not, got $($bad.Count): $($bad -join ' | ')"
    }
}

Describe "S3 and B1: the SignPath available? step" {
    It "a tag build with SIGNING_REQUIRED on and no token stops the run" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        $jobs = Get-WorkflowJobs (Get-WorkflowText)
        $script = Get-StepScript $jobs["sign"] "SignPath available?"
        Assert-That ($script) "the sign job has a step called 'SignPath available?' with a run script"
        $w = New-StepWork
        $r = Invoke-StepScript $script @{ IS_TAG = "true"; SIGNING_REQUIRED = "true" } $w
        Assert-That ($r.ExitCode -ne 0) "exit code must not be 0 (got $($r.ExitCode)): $($r.Text)"
        Assert-That ($r.Output -notmatch 'available=true') "must not report available"
        $r2 = Invoke-StepScript $script @{ IS_TAG = "true"; SIGNING_REQUIRED = "true"; SIGNPATH_API_TOKEN = "   " } $w
        Assert-That ($r2.ExitCode -ne 0) "a blank token counts as no token (got $($r2.ExitCode))"
    }
    It "without SIGNING_REQUIRED a tag build with no token carries on unsigned; a manual run asks for nothing" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        $jobs = Get-WorkflowJobs (Get-WorkflowText)
        $script = Get-StepScript $jobs["sign"] "SignPath available?"
        Assert-That ($script) "the sign job has a step called 'SignPath available?' with a run script"
        $w = New-StepWork
        $r = Invoke-StepScript $script @{ IS_TAG = "true" } $w
        Assert-That ($r.ExitCode -eq 0) "exit 0 (got $($r.ExitCode)): $($r.Text)"
        Assert-That ($r.Output -match 'available=false') "reports available=false, got '$($r.Output)'"
        $r2 = Invoke-StepScript $script @{ IS_TAG = "false"; SIGNING_REQUIRED = "true"; SIGN_REQUESTED = "false" } $w
        Assert-That ($r2.ExitCode -eq 0) "a manual run without sign ticked never needs the token (got $($r2.ExitCode)): $($r2.Text)"
        Assert-That ($r2.Output -match 'available=false') "reports available=false, got '$($r2.Output)'"
    }
    It "a manual run with sign ticked and no token stops" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        $jobs = Get-WorkflowJobs (Get-WorkflowText)
        $script = Get-StepScript $jobs["sign"] "SignPath available?"
        Assert-That ($script) "the sign job has a step called 'SignPath available?' with a run script"
        $r = Invoke-StepScript $script @{ IS_TAG = "false"; SIGN_REQUESTED = "true" } (New-StepWork)
        Assert-That ($r.ExitCode -ne 0) "exit code must not be 0 (got $($r.ExitCode)): $($r.Text)"
    }
    It "with a token, every SignPath variable must be set (no defaults), the signer subject included" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        $jobs = Get-WorkflowJobs (Get-WorkflowText)
        $script = Get-StepScript $jobs["sign"] "SignPath available?"
        Assert-That ($script) "the sign job has a step called 'SignPath available?' with a run script"
        $w = New-StepWork
        $full = @{ IS_TAG = "true"; SIGNPATH_API_TOKEN = "t"; SIGNPATH_ORGANIZATION_ID = "o"; SIGNPATH_PROJECT_SLUG = "p"; SIGNPATH_SIGNING_POLICY_SLUG = "s"; SIGNPATH_EXPECTED_SUBJECT = "CN=x" }
        $ok = Invoke-StepScript $script $full $w
        Assert-That ($ok.ExitCode -eq 0) "all set: exit 0 (got $($ok.ExitCode)): $($ok.Text)"
        Assert-That ($ok.Output -match 'available=true') "all set: available=true, got '$($ok.Output)'"
        foreach ($k in @("SIGNPATH_ORGANIZATION_ID", "SIGNPATH_PROJECT_SLUG", "SIGNPATH_SIGNING_POLICY_SLUG", "SIGNPATH_EXPECTED_SUBJECT")) {
            $v = @{}
            foreach ($x in $full.Keys) { if ($x -ne $k) { $v[$x] = $full[$x] } }
            $r = Invoke-StepScript $script $v $w
            Assert-That ($r.ExitCode -ne 0) "without $k the step must stop (got $($r.ExitCode))"
            Assert-That ($r.Output -notmatch 'available=true') "without $k it must not report available=true"
        }
    }
}

Describe "The signature checks refuse anything but the pinned signer" {
    It "sign job: one Valid file with the expected subject passes; wrong subject, no pin, unsigned, none, two all stop" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        $jobs = Get-WorkflowJobs (Get-WorkflowText)
        $script = Get-StepScript $jobs["sign"] "Check the signed Setup.exe"
        Assert-That ($script) "the sign job has a step called 'Check the signed Setup.exe' with a run script"
        $w = New-StepWork
        $dir = Join-Path $w "signed"
        New-Item -ItemType Directory -Path $dir | Out-Null
        $donor = New-SignedDonor $dir "9.9.9"
        Assert-That ($donor) "found a Microsoft-signed file on this PC to stand in for the signed Setup.exe"
        $ok = Invoke-StepScript $script @{ SIGNED_DIR = $dir; SIGNPATH_EXPECTED_SUBJECT = $donor.Subject } $w
        Assert-That ($ok.ExitCode -eq 0) "right file, right subject: exit 0 (got $($ok.ExitCode)): $($ok.Text)"
        Assert-That ($ok.Output -match 'signed=true') "reports signed=true, got '$($ok.Output)'"
        $bad = Invoke-StepScript $script @{ SIGNED_DIR = $dir; SIGNPATH_EXPECTED_SUBJECT = "CN=Somebody Else" } $w
        Assert-That ($bad.ExitCode -ne 0) "a different signer must stop the run (got $($bad.ExitCode))"
        Assert-That ($bad.Output -notmatch 'signed=true') "and must not report signed=true"
        $nopin = Invoke-StepScript $script @{ SIGNED_DIR = $dir } $w
        Assert-That ($nopin.ExitCode -ne 0) "no pinned subject must stop the run (got $($nopin.ExitCode))"
        $dir2 = Join-Path $w "unsigned"
        New-Item -ItemType Directory -Path $dir2 | Out-Null
        [IO.File]::WriteAllText((Join-Path $dir2 "F7FIVE0-Setup-9.9.9.exe"), "not signed", (New-Object Text.ASCIIEncoding))
        $uns = Invoke-StepScript $script @{ SIGNED_DIR = $dir2; SIGNPATH_EXPECTED_SUBJECT = $donor.Subject } $w
        Assert-That ($uns.ExitCode -ne 0) "an unsigned file must stop the run (got $($uns.ExitCode))"
        Assert-That ($uns.Output -notmatch 'signed=true') "and must not report signed=true"
        $dirT = Join-Path $w "tampered"
        New-Item -ItemType Directory -Path $dirT | Out-Null
        New-TamperedCopy $donor.Path (Join-Path $dirT "F7FIVE0-Setup-9.9.9.exe")
        $tam = Invoke-StepScript $script @{ SIGNED_DIR = $dirT; SIGNPATH_EXPECTED_SUBJECT = $donor.Subject } $w
        Assert-That ($tam.ExitCode -ne 0) "a file with the right certificate but a broken signature must stop the run (got $($tam.ExitCode))"
        Assert-That ($tam.Output -notmatch 'signed=true') "and must not report signed=true"
        $dir3 = Join-Path $w "empty"
        New-Item -ItemType Directory -Path $dir3 | Out-Null
        $none = Invoke-StepScript $script @{ SIGNED_DIR = $dir3; SIGNPATH_EXPECTED_SUBJECT = $donor.Subject } $w
        Assert-That ($none.ExitCode -ne 0) "no Setup.exe must stop the run (got $($none.ExitCode))"
        Copy-Item -LiteralPath $donor.Path -Destination (Join-Path $dir "F7FIVE0-Setup-9.9.8.exe")
        $two = Invoke-StepScript $script @{ SIGNED_DIR = $dir; SIGNPATH_EXPECTED_SUBJECT = $donor.Subject } $w
        Assert-That ($two.ExitCode -ne 0) "two Setup.exe files must stop the run (got $($two.ExitCode))"
    }
    It "publish job: checks the signature again, puts exactly the signed file in installer/Output, refuses the rest" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        $jobs = Get-WorkflowJobs (Get-WorkflowText)
        $script = Get-StepScript $jobs["publish"] "Put the signed Setup.exe in place"
        Assert-That ($script) "the publish job has a step called 'Put the signed Setup.exe in place' with a run script"
        $w = New-StepWork
        $signedDir = Join-Path $w "signed-setup"
        New-Item -ItemType Directory -Path $signedDir | Out-Null
        $out = Join-Path $w "installer/Output"
        New-Item -ItemType Directory -Path $out -Force | Out-Null
        [IO.File]::WriteAllText((Join-Path $out "F7FIVE0-Setup-9.9.9.exe"), "unsigned build", (New-Object Text.ASCIIEncoding))
        $donor = New-SignedDonor $signedDir "9.9.9"
        Assert-That ($donor) "found a Microsoft-signed file on this PC to stand in for the signed Setup.exe"
        $bad = Invoke-StepScript $script @{ SIGNED_DIR = $signedDir; VERSION = "9.9.9"; SIGNPATH_EXPECTED_SUBJECT = "CN=Somebody Else" } $w
        Assert-That ($bad.ExitCode -ne 0) "a different signer must stop the run (got $($bad.ExitCode))"
        Assert-That ((Get-Content -LiteralPath (Join-Path $out "F7FIVE0-Setup-9.9.9.exe") -Raw) -match 'unsigned build') "and the unsigned file is left as it was"
        $nopin = Invoke-StepScript $script @{ SIGNED_DIR = $signedDir; VERSION = "9.9.9" } $w
        Assert-That ($nopin.ExitCode -ne 0) "no pinned subject must stop the run (got $($nopin.ExitCode))"
        $missing = Invoke-StepScript $script @{ SIGNED_DIR = $signedDir; VERSION = "9.9.7"; SIGNPATH_EXPECTED_SUBJECT = $donor.Subject } $w
        Assert-That ($missing.ExitCode -ne 0) "a signed artifact without this version's Setup.exe must stop the run (got $($missing.ExitCode))"
        $ok = Invoke-StepScript $script @{ SIGNED_DIR = $signedDir; VERSION = "9.9.9"; SIGNPATH_EXPECTED_SUBJECT = $donor.Subject } $w
        Assert-That ($ok.ExitCode -eq 0) "right file, right subject: exit 0 (got $($ok.ExitCode)): $($ok.Text)"
        $h1 = (Get-FileHash -LiteralPath (Join-Path $out "F7FIVE0-Setup-9.9.9.exe") -Algorithm SHA256).Hash
        $h2 = (Get-FileHash -LiteralPath $donor.Path -Algorithm SHA256).Hash
        Assert-That ($h1 -eq $h2) "installer/Output now holds the signed file"
        $dir2 = Join-Path $w "unsigned-artifact"
        New-Item -ItemType Directory -Path $dir2 | Out-Null
        [IO.File]::WriteAllText((Join-Path $dir2 "F7FIVE0-Setup-9.9.9.exe"), "not signed", (New-Object Text.ASCIIEncoding))
        $uns = Invoke-StepScript $script @{ SIGNED_DIR = $dir2; VERSION = "9.9.9"; SIGNPATH_EXPECTED_SUBJECT = $donor.Subject } $w
        Assert-That ($uns.ExitCode -ne 0) "an unsigned file in the signed artifact must stop the run (got $($uns.ExitCode))"
        $dirT = Join-Path $w "tampered-artifact"
        New-Item -ItemType Directory -Path $dirT | Out-Null
        New-TamperedCopy $donor.Path (Join-Path $dirT "F7FIVE0-Setup-9.9.9.exe")
        $tam = Invoke-StepScript $script @{ SIGNED_DIR = $dirT; VERSION = "9.9.9"; SIGNPATH_EXPECTED_SUBJECT = $donor.Subject } $w
        Assert-That ($tam.ExitCode -ne 0) "a file with the right certificate but a broken signature must stop the run (got $($tam.ExitCode))"
    }
}

# Pester tests for the matching ffmpeg source (Jon, 2027-01-01, HQ f7-gpl-offer-line: option A) and
# Sentinel S7 / Checker S3 (offline-setup_release_v2_sentinel_v1.md, _checker_v1.md):
#  - the manifest pins the ffmpeg source archive (file, https URL, SHA-256);
#  - the build job checks that archive (hash, its own RELEASE file, the version the bundled
#    ffmpeg.exe prints) against the manifest before anything is signed, and uploads it;
#  - the publish job refuses a release set without it, and attaches everything in installer/Output;
#  - the release files go up as an artifact before any SBOM tool runs; the SBOMs are their own artifact.
# The two workflow steps are cut out of release.yml and run in a child shell against a stand-in
# folder (a real tar.xz made with Windows' tar, a zip holding a compiled stand-in ffmpeg.exe that
# prints a chosen version line). Needs Windows PowerShell 5.1. No network, no admin rights.
# Red run on another copy of the workflow: $env:F7_RELEASE_WORKFLOW = <path of that copy>.
# Run: scripts\tests\run-pester.ps1 -Path installer/tests/release-ffmpeg-source.Tests.ps1
# Windows PowerShell 5.1 compatible, ASCII only.

Describe "The manifest pins the ffmpeg source archive" {
    It "ffmpeg has SourceFile, SourceUrl and SourceSha256, and the file name carries the bundled version" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        $m = Import-PowerShellDataFile -Path (Join-Path $PSScriptRoot "../downloads.manifest.psd1")
        $f = $m.ffmpeg
        Assert-That ($f.SourceFile -eq "ffmpeg-$($f.Version).tar.xz") "SourceFile is ffmpeg-$($f.Version).tar.xz, got '$($f.SourceFile)'"
        Assert-That ("$($f.SourceUrl)" -match '^https://[A-Za-z0-9.-]+/') "SourceUrl is an https address, got '$($f.SourceUrl)'"
        Assert-That (("$($f.SourceUrl)".Split("/") | Select-Object -Last 1) -eq $f.SourceFile) "SourceUrl ends with the SourceFile name"
        Assert-That ("$($f.SourceSha256)" -match '^[0-9A-F]{64}$') "SourceSha256 is 64 upper-case hex digits, got '$($f.SourceSha256)'"
    }
}

Describe "S7: the release files are uploaded before any SBOM tool runs" {
    It "build: the source check and the zip come first, then the release artifact, then the SBOM tools, then the SBOM artifact on its own" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-exposure.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-ffmpeg-source.helpers.ps1")
        $jobs = Get-WorkflowJobs (Get-WorkflowText)
        Assert-That ($jobs.ContainsKey("build")) "there is a job called build"
        $b = $jobs["build"]
        $check = Find-StepIndex $b '- name: FFmpeg source archive matches the bundled ffmpeg'
        $zip = Find-StepIndex $b '- name: Zip'
        $rel = Find-StepIndex $b 'upload-artifact@[0-9a-f]{40}[\s\S]*name: F7FIVE0-\$\{\{'
        $sbom = Find-StepIndex $b '- name: SBOMs \(CycloneDX\)'
        $sbomUp = Find-StepIndex $b 'upload-artifact@[0-9a-f]{40}[\s\S]*name: sbom-\$\{\{'
        Assert-That ($check -ge 0) "the build job has the ffmpeg source check"
        Assert-That ($zip -ge 0) "the build job zips"
        Assert-That ($rel -ge 0) "the build job uploads the release artifact F7FIVE0-<version>"
        Assert-That ($sbom -ge 0) "the build job makes the SBOMs"
        Assert-That ($sbomUp -ge 0) "the SBOMs are uploaded as their own artifact sbom-<version>"
        Assert-That (($check -lt $rel) -and ($zip -lt $rel)) "the source check and the zip come before the release artifact is uploaded"
        Assert-That ($rel -lt $sbom) "the release artifact is uploaded before the SBOM tools run (index $rel versus $sbom)"
        Assert-That ($sbom -lt $sbomUp) "the SBOM artifact is uploaded after the SBOMs are made"
        $steps = @(Get-JobSteps $b)
        for ($i = 0; $i -lt $sbom; $i++) {
            Assert-That ($steps[$i].Text -notmatch '\b(pipx|npx|cyclonedx)') "step $i ('$($steps[$i].Name)') runs an SBOM tool before the release artifact is up"
        }
        Assert-That ($steps[$sbomUp].Text -match 'path:\s*installer/Output/sbom-\*\.cdx\.json') "the SBOM artifact holds only the sbom files"
        Assert-That ($steps[$rel].Text -notmatch 'sbom') "the release artifact does not name the SBOM files"
    }
    It "publish: downloads the release artifact and the SBOM artifact, and checks the ffmpeg source before it writes the sums and publishes" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-exposure.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-ffmpeg-source.helpers.ps1")
        $jobs = Get-WorkflowJobs (Get-WorkflowText)
        Assert-That ($jobs.ContainsKey("publish")) "there is a job called publish"
        $p = $jobs["publish"]
        $dRel = Find-StepIndex $p 'download-artifact@[0-9a-f]{40}[\s\S]*name: F7FIVE0-\$\{\{'
        $dSbom = Find-StepIndex $p 'download-artifact@[0-9a-f]{40}[\s\S]*name: sbom-\$\{\{'
        $guard = Find-StepIndex $p '- name: The ffmpeg source archive is in the release set'
        $sums = Find-StepIndex $p '- name: Checksums'
        $go = Find-StepIndex $p '- name: Attach and publish'
        Assert-That (($dRel -ge 0) -and ($dSbom -ge 0)) "publish downloads both artifacts (release $dRel, sbom $dSbom)"
        Assert-That ($guard -ge 0) "publish has the ffmpeg source guard"
        Assert-That (($guard -gt $dRel) -and ($guard -gt $dSbom)) "the guard runs after the downloads"
        Assert-That (($guard -lt $sums) -and ($sums -lt $go)) "the guard runs before the sums and before the publish step"
        Assert-That ($p -match 'gh release upload \$tag \(Get-ChildItem installer/Output -File\)\.FullName') "the publish step attaches every file in installer/Output, the source archive included"
    }
}

Describe "Build step: the source archive must be the pinned one and the bundled ffmpeg's version" {
    It "consistent archive, manifest and bundled ffmpeg.exe pass" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-exposure.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-ffmpeg-source.helpers.ps1")
        $script = Get-StepScript (Get-WorkflowJobs (Get-WorkflowText))["build"] "FFmpeg source archive matches the bundled ffmpeg"
        Assert-That ($script) "the build job has a step called 'FFmpeg source archive matches the bundled ffmpeg' with a run script"
        $fx = New-FfmpegFixture @{}
        $r = Invoke-StepScript $script @{} $fx.Work
        Assert-That ($r.ExitCode -eq 0) "exit 0 (got $($r.ExitCode)): $($r.Text)"
        Assert-That ($r.Text -match '8\.1\.1 = bundled ffmpeg\.exe 8\.1\.1 = manifest 8\.1\.1') "the log says the three versions agree: $($r.Text)"
    }
    It "a source archive whose RELEASE file says another version stops the build" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-exposure.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-ffmpeg-source.helpers.ps1")
        $script = Get-StepScript (Get-WorkflowJobs (Get-WorkflowText))["build"] "FFmpeg source archive matches the bundled ffmpeg"
        Assert-That ($script) "the build job has the source check step"
        $fx = New-FfmpegFixture @{ SourceRelease = "8.1.0" }
        $r = Invoke-StepScript $script @{} $fx.Work
        Assert-That ($r.ExitCode -ne 0) "an archive that is ffmpeg 8.1.0 while 8.1.1 is bundled must stop the run (got $($r.ExitCode)): $($r.Text)"
        Assert-That (Test-Said $r '8\.1\.0') "and the message names the archive's version: $($r.Text)"
    }
    It "a bundled ffmpeg.exe that prints another version than the manifest and the archive stops the build" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-exposure.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-ffmpeg-source.helpers.ps1")
        $script = Get-StepScript (Get-WorkflowJobs (Get-WorkflowText))["build"] "FFmpeg source archive matches the bundled ffmpeg"
        Assert-That ($script) "the build job has the source check step"
        $fx = New-FfmpegFixture @{ BinLine = "ffmpeg version 8.1.2-essentials_build-www.gyan.dev Copyright (c) 2000-2026 the FFmpeg developers" }
        $r = Invoke-StepScript $script @{} $fx.Work
        Assert-That ($r.ExitCode -ne 0) "a bundled 8.1.2 against an 8.1.1 archive must stop the run (got $($r.ExitCode)): $($r.Text)"
        Assert-That (Test-Said $r '8\.1\.2') "and the message names the binary's version: $($r.Text)"
        $git = New-FfmpegFixture @{ BinLine = "ffmpeg version N-118234-g1a2b3c4d5e-20260601 Copyright (c) 2000-2026 the FFmpeg developers" }
        $g = Invoke-StepScript $script @{} $git.Work
        Assert-That ($g.ExitCode -ne 0) "a git build with no release number must stop the run (got $($g.ExitCode)): $($g.Text)"
    }
    It "a source archive that is not the pinned file (hash), an unversioned file name, an http URL, a missing bundle zip and an absent unreachable archive each stop the build" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-exposure.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-ffmpeg-source.helpers.ps1")
        $script = Get-StepScript (Get-WorkflowJobs (Get-WorkflowText))["build"] "FFmpeg source archive matches the bundled ffmpeg"
        Assert-That ($script) "the build job has the source check step"
        $cases = @(
            @{ Why = "archive does not match the pinned SHA-256"; O = @{ PinWrongHash = $true }; Pattern = 'SHA-256' },
            @{ Why = "SourceFile without the version"; O = @{ SourceFile = "ffmpeg-latest.tar.xz" }; Pattern = 'ffmpeg-8\.1\.1\.tar\.xz' },
            @{ Why = "SourceUrl over http"; O = @{ SourceUrl = "http://source.invalid/ffmpeg-8.1.1.tar.xz" }; Pattern = 'https' },
            @{ Why = "bundled ffmpeg zip missing"; O = @{ NoZip = $true }; Pattern = 'bundled ffmpeg zip' },
            @{ Why = "archive absent and its address does not resolve"; O = @{ NoSource = $true }; Pattern = 'Could not download' }
        )
        foreach ($c in $cases) {
            $fx = New-FfmpegFixture $c.O
            $r = Invoke-StepScript $script @{} $fx.Work
            Assert-That ($r.ExitCode -ne 0) "$($c.Why): must stop the run (got $($r.ExitCode)): $($r.Text)"
            Assert-That (Test-Said $r $c.Pattern) "$($c.Why): the message says why ($($c.Pattern)): $($r.Text)"
        }
    }
    It "the check reads the version of the real gyan.dev ffmpeg.exe when this PC has the pinned zip from a build" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-exposure.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-ffmpeg-source.helpers.ps1")
        $m = Import-PowerShellDataFile -Path (Join-Path $PSScriptRoot "../downloads.manifest.psd1")
        $zip = Join-Path $env:LOCALAPPDATA ("F7FIVE0-build-cache/" + ("$($m.ffmpeg.Url)".Split("/") | Select-Object -Last 1))
        if (-not (Test-Path -LiteralPath $zip)) { return }
        $script = Get-StepScript (Get-WorkflowJobs (Get-WorkflowText))["build"] "FFmpeg source archive matches the bundled ffmpeg"
        Assert-That ($script) "the build job has the source check step"
        $fx = New-FfmpegFixture @{ RealZip = $zip; Version = "$($m.ffmpeg.Version)" }
        $r = Invoke-StepScript $script @{} $fx.Work
        Assert-That ($r.ExitCode -eq 0) "the real zip's ffmpeg.exe reads as $($m.ffmpeg.Version): exit 0 (got $($r.ExitCode)): $($r.Text)"
        $bad = New-FfmpegFixture @{ RealZip = $zip; Version = "8.1.2"; SourceRelease = "8.1.2" }
        $rb = Invoke-StepScript $script @{} $bad.Work
        Assert-That ($rb.ExitCode -ne 0) "a manifest and archive at 8.1.2 against the real 8.1.1 binary must stop the run (got $($rb.ExitCode)): $($rb.Text)"
    }
}

Describe "Publish step: no source archive in the release set, no release" {
    It "passes with the pinned archive in installer/Output; stops when it is missing or is not the pinned file" {
        . (Join-Path $PSScriptRoot "release-workflow.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-exposure.helpers.ps1")
        . (Join-Path $PSScriptRoot "release-ffmpeg-source.helpers.ps1")
        $script = Get-StepScript (Get-WorkflowJobs (Get-WorkflowText))["publish"] "The ffmpeg source archive is in the release set"
        Assert-That ($script) "the publish job has a step called 'The ffmpeg source archive is in the release set' with a run script"
        $fx = New-FfmpegFixture @{}
        $ok = Invoke-StepScript $script @{} $fx.Work
        Assert-That ($ok.ExitCode -eq 0) "archive present and pinned: exit 0 (got $($ok.ExitCode)): $($ok.Text)"
        $none = New-FfmpegFixture @{ NoSource = $true }
        $n = Invoke-StepScript $script @{} $none.Work
        Assert-That ($n.ExitCode -ne 0) "no archive in the release set must stop the run (got $($n.ExitCode)): $($n.Text)"
        Assert-That (Test-Said $n 'release set has no ffmpeg-8\.1\.1\.tar\.xz') "and the message says the archive is missing: $($n.Text)"
        $wrong = New-FfmpegFixture @{ PinWrongHash = $true }
        $w = Invoke-StepScript $script @{} $wrong.Work
        Assert-That ($w.ExitCode -ne 0) "an archive that is not the pinned file must stop the run (got $($w.ExitCode)): $($w.Text)"
    }
}

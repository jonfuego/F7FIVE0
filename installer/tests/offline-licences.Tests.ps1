# Pester tests for the Checker's offline-setup round 1 (offline-setup_v1_checker_v1.md):
#  B1  the bundled PostgreSQL subset carries EnterpriseDB's licence files, and
#      THIRD-PARTY-NOTICES.txt covers every bundled runtime;
#  S1  that notices file gives the ffmpeg GPLv3 source pointers;
#  S2  install.ps1 removes the bundle only after Write-InstallComplete, in its own try/Warn.
# No network, no admin rights, no services. Written for Pester 3.4 and 5 alike: no Should.
# Every It loads its own helpers. Paths use "/" on purpose.
# Run: scripts\tests\run-pester.ps1 -Path installer/tests/offline-licences.Tests.ps1
# Windows PowerShell 5.1 compatible, ASCII only.

Describe "B1: the PostgreSQL subset carries its licence files" {
    It "New-SubsetZip keeps the listed licence files exactly, and no other file at the zip root" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "offline-licences.helpers.ps1")
        . (Join-Path $PSScriptRoot "../common.ps1")
        . (Join-Path $PSScriptRoot "../redist-logic.ps1")
        $work = New-TestWork
        $full = Join-Path $work "full.zip"
        New-FakePgZip $full $work
        $sub = Join-Path $work "subset.zip"
        $lic = @("pgsql/server_license.txt", "pgsql/commandlinetools_3rd_party_licenses.txt")
        $n = New-SubsetZip $full $sub @("pgsql/bin", "pgsql/lib", "pgsql/share") $lic
        $names = Get-ZipNames $sub
        Assert-That ($n -eq 7) "five files from the folders plus two licence files, got $n"
        foreach ($l in $lic) { Assert-That ($names -contains $l) "$l must be in the subset; entries were: $($names -join ', ')" }
        Assert-That ($names -notcontains "pgsql/pgAdmin_license.txt") "only the listed files come along, not pgAdmin's licence"
        Assert-That ($names -notcontains "pgsql/doc/big.html") "doc stays out"
        Assert-That ((Get-ZipEntryText $sub "pgsql/server_license.txt") -eq "fake PostgreSQL License") "the licence text is unchanged"
        Assert-That ((Get-ZipEntryText $sub "pgsql/commandlinetools_3rd_party_licenses.txt") -eq "fake third-party licences") "the third-party text is unchanged"
    }
    It "NEGATIVE CONTROL: with the folders alone (what the first build did) both licences are dropped" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "offline-licences.helpers.ps1")
        . (Join-Path $PSScriptRoot "../common.ps1")
        . (Join-Path $PSScriptRoot "../redist-logic.ps1")
        $work = New-TestWork
        $full = Join-Path $work "full.zip"
        New-FakePgZip $full $work
        $sub = Join-Path $work "subset.zip"
        $null = New-SubsetZip $full $sub @("pgsql/bin", "pgsql/lib", "pgsql/share")
        $names = Get-ZipNames $sub
        Assert-That ($names -notcontains "pgsql/server_license.txt") "the folder-only subset has no server_license.txt, so the test above would catch it"
        Assert-That ($names -notcontains "pgsql/commandlinetools_3rd_party_licenses.txt") "nor the third-party licences"
    }
    It "NEGATIVE: a source zip that lacks a listed licence file stops the build and leaves no zip" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "offline-licences.helpers.ps1")
        . (Join-Path $PSScriptRoot "../common.ps1")
        . (Join-Path $PSScriptRoot "../redist-logic.ps1")
        $work = New-TestWork
        $full = Join-Path $work "full.zip"
        New-FakePgZip $full $work
        $sub = Join-Path $work "subset.zip"
        $threw = $false
        $msg = ""
        try { $null = New-SubsetZip $full $sub @("pgsql/bin") @("pgsql/server_license.txt", "pgsql/renamed_by_upstream.txt") } catch { $threw = $true; $msg = "$($_.Exception.Message)" }
        Assert-That $threw "a missing licence file must stop the build"
        Assert-That ($msg -match 'renamed_by_upstream') "the error names the missing file: $msg"
        Assert-That (-not (Test-Path -LiteralPath $sub)) "no half-built subset is left"
        Assert-That (-not (Test-Path -LiteralPath "$sub.partial")) "no .partial is left"
    }
    It "New-RedistFolder builds the subset with the manifest's BundleFiles" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "offline-licences.helpers.ps1")
        . (Join-Path $PSScriptRoot "../common.ps1")
        . (Join-Path $PSScriptRoot "../redist-logic.ps1")
        $work = New-TestWork
        $up = Join-Path $work "upstream"
        New-Item -ItemType Directory -Path $up -Force | Out-Null
        $pgZip = Join-Path $up "pg-16-binaries.zip"
        New-FakePgZip $pgZip $work
        $shaPg = (Get-FileHash -LiteralPath $pgZip -Algorithm SHA256).Hash
        $manifest = @{
            postgresql = @{ Url = (ConvertTo-FileUrl $pgZip); Sha256 = $shaPg; Publisher = ""; BundleFile = "pg-16.subset.zip"; BundleMembers = @("pgsql/bin", "pgsql/lib", "pgsql/share"); BundleFiles = @("pgsql/server_license.txt", "pgsql/commandlinetools_3rd_party_licenses.txt") }
        }
        $out = Join-Path $work "redist"
        $r = New-RedistFolder $manifest @("postgresql") $out (Join-Path $work "cache")
        $names = Get-ZipNames (Join-Path $out "pg-16.subset.zip")
        Assert-That ($names -contains "pgsql/server_license.txt") "the built bundle has server_license.txt: $($names -join ', ')"
        Assert-That ($names -contains "pgsql/commandlinetools_3rd_party_licenses.txt") "the built bundle has the third-party licences"
        Assert-That ($names -notcontains "pgsql/pgAdmin_license.txt") "pgAdmin's licence is not bundled (pgAdmin is not)"
        Assert-That ((Resolve-BundledFile $manifest["postgresql"] $out $r.Anchors["postgresql"]).Path) "install.ps1 accepts the subset with the licences in it"
    }
    It "the real manifest lists both EnterpriseDB licence files, and the pinned zip has them at the root" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        $m = Import-PowerShellDataFile -Path (Join-Path $PSScriptRoot "../downloads.manifest.psd1")
        $files = @($m.postgresql.BundleFiles)
        Assert-That ($files.Count -eq 2) "two BundleFiles, found $($files.Count)"
        Assert-That ($files -contains "pgsql/server_license.txt") "BundleFiles has pgsql/server_license.txt"
        Assert-That ($files -contains "pgsql/commandlinetools_3rd_party_licenses.txt") "BundleFiles has pgsql/commandlinetools_3rd_party_licenses.txt"
        foreach ($k in @("python", "node", "ffmpeg", "nssm")) { Assert-That (-not $m[$k].BundleFiles) "$k ships as the upstream file, with no BundleFiles" }
        # The pinned upstream zip, when this PC has it from a build: the names must exist in it.
        $cached = Join-Path $env:LOCALAPPDATA ("F7FIVE0-build-cache/" + ("$($m.postgresql.Url)".Split("/") | Select-Object -Last 1))
        if (Test-Path -LiteralPath $cached) {
            Add-Type -AssemblyName System.IO.Compression.FileSystem
            $z = [IO.Compression.ZipFile]::OpenRead($cached)
            try {
                $have = @($z.Entries | ForEach-Object { $_.FullName })
                foreach ($f in $files) { Assert-That ($have -contains $f) "$f is in the pinned EnterpriseDB zip" }
            } finally { $z.Dispose() }
        }
    }
}

Describe "B1c and S1: THIRD-PARTY-NOTICES.txt" {
    It "names every bundled runtime at the version the manifest pins" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "offline-licences.helpers.ps1")
        $m = Import-PowerShellDataFile -Path (Join-Path $PSScriptRoot "../downloads.manifest.psd1")
        $path = Join-Path $PSScriptRoot "../../THIRD-PARTY-NOTICES.txt"
        Assert-That (Test-Path -LiteralPath $path) "THIRD-PARTY-NOTICES.txt is at the repo root"
        $text = Get-Content -Raw -LiteralPath $path
        $missing = @(Get-MissingNotices $text $m @("python", "node", "ffmpeg", "nssm", "postgresql"))
        Assert-That ($missing.Count -eq 0) "the notices do not cover: $($missing -join ', ')"
        foreach ($name in @("Python", "Node.js", "FFmpeg", "NSSM", "PostgreSQL")) { Assert-That ($text -match $name) "the notices name $name" }
        foreach ($lic in @("Python Software Foundation", "MIT", "GNU General Public License", "public domain", "PostgreSQL License", "OpenSSL", "ICU")) {
            Assert-That ($text -match $lic) "the notices state the licence: $lic"
        }
        Assert-That ($text -match 'https://www\.python\.org/') "a Python source link"
        Assert-That ($text -match 'https://github\.com/nodejs/node/') "a Node.js source link"
        Assert-That ($text -match 'https://ftp\.postgresql\.org/pub/source/v16\.16/') "a PostgreSQL source link"
        Assert-That ($text -match 'https://nssm\.cc/') "an NSSM link"
        Assert-That ($text -match 'Permission to use, copy, modify, and distribute this software') "the PostgreSQL License text is reproduced"
        Assert-That ($text -match 'server_license\.txt' -and $text -match 'commandlinetools_3rd_party_licenses\.txt') "it names the two bundled licence files"
    }
    It "NEGATIVE CONTROL: the coverage check reports a component whose version is not written up" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "offline-licences.helpers.ps1")
        $m = Import-PowerShellDataFile -Path (Join-Path $PSScriptRoot "../downloads.manifest.psd1")
        $text = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot "../../THIRD-PARTY-NOTICES.txt")
        $v = "$($m.ffmpeg.Version)"
        $noFfmpeg = $text.Replace($v, "")
        $missing = @(Get-MissingNotices $noFfmpeg $m @("python", "node", "ffmpeg", "nssm", "postgresql"))
        Assert-That (($missing.Count -eq 1) -and ($missing[0] -eq "ffmpeg")) "dropping the ffmpeg version must report exactly ffmpeg, got: $($missing -join ', ')"
        $bumped = @{ ffmpeg = @{ Version = "9.9.9" } }
        Assert-That (@(Get-MissingNotices $text $bumped @("ffmpeg")).Count -eq 1) "a version bump that the notices do not know is reported"
    }
    It "gives the ffmpeg GPLv3 source pointers (S1)" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        $text = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot "../../THIRD-PARTY-NOTICES.txt")
        Assert-That ($text -match 'GPLv3') "states GPLv3"
        Assert-That ($text -match 'https://www\.gnu\.org/licenses/gpl-3\.0') "links the licence text"
        Assert-That ($text -match 'https://github\.com/FFmpeg/FFmpeg/commit/[0-9a-f]{7,}') "links the FFmpeg commit the build was made from"
        Assert-That ($text -match 'https://www\.gyan\.dev/ffmpeg/builds/#libraries') "links the library list with versions"
        Assert-That ($text -match 'https://github\.com/GyanD/codexffmpeg/releases/tag/') "links the release the pinned zip comes from"
        Assert-That ($text -match 'libx264' -and $text -match 'libx265') "names the GPL libraries in the build"
        Assert-That ($text -match 'Unmodified') "says F7FIVE0 did not modify it"
    }
    It "is plain ASCII, ships in dist, and is kept after the bundle is removed" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        $bytes = [IO.File]::ReadAllBytes((Join-Path $PSScriptRoot "../../THIRD-PARTY-NOTICES.txt"))
        $bad = @($bytes | Where-Object { $_ -gt 126 -or ($_ -lt 32 -and $_ -ne 10 -and $_ -ne 13 -and $_ -ne 9) })
        Assert-That ($bad.Count -eq 0) "THIRD-PARTY-NOTICES.txt has $($bad.Count) non-ASCII or control byte(s)"
        $b = (Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot "../build-dist.ps1")) -replace "`r", ""
        Assert-That ($b -match 'foreach \(\$f in @\([^)]*"THIRD-PARTY-NOTICES\.txt"') "build-dist.ps1 copies THIRD-PARTY-NOTICES.txt into dist (Setup installs dist\*)"
        $iss = (Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot "../F7FIVE0.iss")) -replace "`r", ""
        Assert-That ($iss -match 'Source: "dist\\\*"; DestDir: "\{app\}"') "F7FIVE0.iss installs everything in dist"
    }
}

Describe "S2: install.ps1 removes the bundle only after a finished install" {
    It "the real install.ps1 calls Remove-RedistFolder once, after Write-InstallComplete, in its own try that only warns" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "offline-licences.helpers.ps1")
        $text = (Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot "../install.ps1")) -replace "`r", ""
        $why = Test-RedistCleanupGuard $text
        Assert-That ($null -eq $why) "install.ps1: $why"
    }
    It "NEGATIVE CONTROLS: the same check fails on a removed call, a call moved before Write-InstallComplete, an unguarded call and a silent or fatal catch" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "offline-licences.helpers.ps1")
        $text = (Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot "../install.ps1")) -replace "`r", ""
        $lines = @($text -split "`n")
        $iRm = -1; $iWc = -1
        for ($i = 0; $i -lt $lines.Count; $i++) {
            if ($lines[$i] -match '^try \{ if \(Remove-RedistFolder ') { $iRm = $i }
            if ($lines[$i] -match 'Write-InstallComplete \$InstallDir') { $iWc = $i }
        }
        Assert-That (($iRm -gt 0) -and ($iWc -gt 0) -and ($iRm -gt $iWc)) "found the two lines (remove $iRm, complete $iWc)"
        $rmLine = $lines[$iRm]

        # 1. the call is gone (M6); a comment that still names it must not fool the check
        $m1 = @($lines); $m1[$iRm] = '# Remove-RedistFolder was here'
        Assert-That ($null -ne (Test-RedistCleanupGuard ($m1 -join "`n"))) "a removed call must be reported"

        # 2. the call runs before the install is marked complete
        $m2 = New-Object System.Collections.Generic.List[string]
        for ($i = 0; $i -lt $lines.Count; $i++) {
            if ($i -eq $iRm) { continue }
            if ($i -eq $iWc) { $m2.Add($rmLine) }
            $m2.Add($lines[$i])
        }
        $why2 = Test-RedistCleanupGuard ($m2 -join "`n")
        Assert-That ($null -ne $why2) "a call moved before Write-InstallComplete must be reported"

        # 3. no try of its own: a failure would land in the install's outer catch
        $m3 = @($lines); $m3[$iRm] = 'if (Remove-RedistFolder $RedistDir $InstallDir) { Info "removed" }'
        $why3 = Test-RedistCleanupGuard ($m3 -join "`n")
        Assert-That ($null -ne $why3) "an unguarded call must be reported"

        # 4. a catch that says nothing, and one that stops Setup
        $m4 = @($lines); $m4[$iRm] = 'try { if (Remove-RedistFolder $RedistDir $InstallDir) { Info "removed" } } catch { }'
        Assert-That ($null -ne (Test-RedistCleanupGuard ($m4 -join "`n"))) "a silent catch must be reported"
        $m5 = @($lines); $m5[$iRm] = 'try { if (Remove-RedistFolder $RedistDir $InstallDir) { Info "removed" } } catch { Warn "x"; throw }'
        Assert-That ($null -ne (Test-RedistCleanupGuard ($m5 -join "`n"))) "a catch that rethrows must be reported"

        # and the untouched text passes, so the reports above are not a parse accident
        Assert-That ($null -eq (Test-RedistCleanupGuard ($lines -join "`n"))) "the unmodified install.ps1 text is clean"
    }
}

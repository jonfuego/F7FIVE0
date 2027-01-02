# Pester tests for the offline Setup (installer\redist-logic.ps1 and what
# wires it in): Setup carries Python, Node, ffmpeg, NSSM and PostgreSQL, proves
# them against the pinned hashes, and only downloads when a bundled file is
# missing or fails its check. No network, no admin rights, no services.
#
# Written for Pester 3.4 and 5 alike: no Should, no top-level functions; every
# It loads its own copy of the code (dot-sourced inside the It) and the
# helpers. The "network" in these tests is a stub Download that records its
# call, or a file:// URL for the real Download.
# Run: scripts\tests\run-pester.ps1 -Path installer/tests/offline-setup.Tests.ps1
# Windows PowerShell 5.1 compatible, ASCII only.

Describe "Resolve-BundledFile and Get-Payload" {
    It "uses a bundled file that matches the pin and never touches the network" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "..\redist-logic.ps1")
        $work = New-TestWork
        $global:F7Calls = @()
        function Download([string]$url, [string]$dest, [string]$sha, [string]$pub = "") { $global:F7Calls += $url; throw "network used" }
        $sha = New-TestFile (Join-Path $work "redist\node-v1-win-x64.zip") "node payload"
        $spec = @{ Url = "https://example.invalid/dist/node-v1-win-x64.zip"; Sha256 = $sha; Publisher = "" }
        $dest = Join-Path $work "out.zip"
        Get-Payload $spec $dest (Join-Path $work "redist")
        Assert-That (Test-Path -LiteralPath $dest) "the file should be at the destination"
        Assert-That ((Get-FileHash -LiteralPath $dest -Algorithm SHA256).Hash -eq $sha) "the copy should be the bundled file"
        Assert-That ($global:F7Calls.Count -eq 0) "Download must not be called (it was: $($global:F7Calls -join ','))"
        Assert-That (Test-Path -LiteralPath (Join-Path $work "redist\node-v1-win-x64.zip")) "the bundled original stays (callers delete only their copy)"
    }
    It "NEGATIVE: a bundled file with one byte changed is refused, warned about, and the pinned download is used" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "..\redist-logic.ps1")
        $work = New-TestWork
        $global:F7Calls = @()
        $good = Join-Path $work "network-copy.zip"
        $sha = New-TestFile $good "node payload"
        function Download([string]$url, [string]$dest, [string]$sha, [string]$pub = "") { $global:F7Calls += $url; Copy-Item -LiteralPath (Join-Path $work "network-copy.zip") -Destination $dest }
        $null = New-TestFile (Join-Path $work "redist\node-v1-win-x64.zip") "node paylobd"
        $spec = @{ Url = "https://example.invalid/dist/node-v1-win-x64.zip"; Sha256 = $sha; Publisher = "" }
        $script:Warnings = New-Object System.Collections.Generic.List[string]
        $dest = Join-Path $work "out.zip"
        Get-Payload $spec $dest (Join-Path $work "redist")
        Assert-That ($global:F7Calls.Count -eq 1) "the tampered bundle must fall back to exactly one download"
        Assert-That ((Get-FileHash -LiteralPath $dest -Algorithm SHA256).Hash -eq $sha) "the destination must hold the verified download, not the tampered file"
        Assert-That (@($script:Warnings | Where-Object { $_ -match "not used" }).Count -eq 1) "one warning that the bundled copy is not used"
    }
    It "NEGATIVE: tampered bundle and no network installs nothing" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "..\redist-logic.ps1")
        $work = New-TestWork
        function Download([string]$url, [string]$dest, [string]$sha, [string]$pub = "") { throw "offline: no route to host" }
        $sha = (Get-FileHash -LiteralPath (Join-Path $PSScriptRoot "offline-setup.helpers.ps1") -Algorithm SHA256).Hash
        $null = New-TestFile (Join-Path $work "redist\ffmpeg-1.zip") "not the pinned bytes"
        $spec = @{ Url = "https://example.invalid/r/ffmpeg-1.zip"; Sha256 = $sha; Publisher = "" }
        $dest = Join-Path $work "out.zip"
        $threw = $false
        try { Get-Payload $spec $dest (Join-Path $work "redist") } catch { $threw = $true }
        Assert-That $threw "Get-Payload must fail when the bundle is bad and the network is off"
        Assert-That (-not (Test-Path -LiteralPath $dest)) "no file may land at the destination"
    }
    It "NEGATIVE: a bundled file swapped between the check and the copy is caught and removed" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "..\redist-logic.ps1")
        $work = New-TestWork
        function Download([string]$url, [string]$dest, [string]$sha, [string]$pub = "") { throw "network used" }
        $sha = New-TestFile (Join-Path $work "redist\node-v1-win-x64.zip") "node payload"
        $spec = @{ Url = "https://example.invalid/dist/node-v1-win-x64.zip"; Sha256 = $sha; Publisher = "" }
        # The copy step writes other bytes, as if the file changed after Resolve-BundledFile hashed it.
        function Copy-Item { param($LiteralPath, $Destination, [switch]$Force) [IO.File]::WriteAllText($Destination, "swapped after the check") }
        $dest = Join-Path $work "out.zip"
        $threw = $false
        try { Get-Payload $spec $dest (Join-Path $work "redist") } catch { $threw = $true }
        Assert-That $threw "Get-Payload must fail when the copy differs from what was checked"
        Assert-That (-not (Test-Path -LiteralPath $dest)) "the swapped copy must be removed"
    }
    It "downloads when there is no bundle (source zip, or a rerun after the bundle was cleaned up)" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "..\redist-logic.ps1")
        $work = New-TestWork
        $global:F7Calls = @()
        $good = Join-Path $work "network-copy.zip"
        $sha = New-TestFile $good "nssm payload"
        function Download([string]$url, [string]$dest, [string]$sha, [string]$pub = "") { $global:F7Calls += $url; Copy-Item -LiteralPath (Join-Path $work "network-copy.zip") -Destination $dest }
        $spec = @{ Url = "https://example.invalid/ci/nssm-2.zip"; Sha256 = $sha; Publisher = "" }
        Get-Payload $spec (Join-Path $work "a.zip") (Join-Path $work "no-such-folder")
        $null = New-Item -ItemType Directory -Path (Join-Path $work "empty-redist")
        Get-Payload $spec (Join-Path $work "b.zip") (Join-Path $work "empty-redist")
        Assert-That ($global:F7Calls.Count -eq 2) "both cases must download"
        Assert-That ((Test-Path -LiteralPath (Join-Path $work "a.zip")) -and (Test-Path -LiteralPath (Join-Path $work "b.zip"))) "both files must land"
    }
    It "the PostgreSQL subset is used only when it matches the hash Setup passed" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "..\redist-logic.ps1")
        $work = New-TestWork
        $sha = New-TestFile (Join-Path $work "redist\pg-16.subset.zip") "subset bytes"
        $full = "0000000000000000000000000000000000000000000000000000000000000001"
        $spec = @{ Url = "https://example.invalid/pg-16-binaries.zip"; Sha256 = $full; Publisher = ""; BundleFile = "pg-16.subset.zip" }
        $dir = Join-Path $work "redist"
        $ok = Resolve-BundledFile $spec $dir $sha
        Assert-That ($ok.Path -and ($ok.Path -like "*pg-16.subset.zip")) "matching anchor: the subset is used"
        $lower = Resolve-BundledFile $spec $dir $sha.ToLowerInvariant()
        Assert-That ($lower.Path) "the anchor compares case-insensitively"
        $blank = Resolve-BundledFile $spec $dir ""
        Assert-That ((-not $blank.Path) -and $blank.Rejected) "blank anchor: refused, and reported as rejected"
        $wrong = Resolve-BundledFile $spec $dir "FFFF000000000000000000000000000000000000000000000000000000000002"
        Assert-That ((-not $wrong.Path) -and $wrong.Rejected -and ($wrong.Reason -match "expects")) "wrong anchor: refused with the reason"
        $renamed = @{ Url = $spec.Url; Sha256 = $full; Publisher = ""; BundleFile = "other-name.zip" }
        $r3 = Resolve-BundledFile $renamed $dir $sha
        Assert-That (-not $r3.Path) "the right bytes under another name are not used"
    }
    It "a bundled file is never accepted for a spec with an empty pin" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "..\redist-logic.ps1")
        $work = New-TestWork
        $null = New-TestFile (Join-Path $work "redist\x-1.zip") "bytes"
        $spec = @{ Url = "https://example.invalid/x-1.zip"; Sha256 = ""; Publisher = "" }
        $r = Resolve-BundledFile $spec (Join-Path $work "redist") ""
        Assert-That (-not $r.Path) "no pin, no bundled use"
    }
}

Describe "New-SubsetZip" {
    It "keeps only bin, lib and share, with names and bytes unchanged, and tar.exe can unpack a folder from it" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "..\redist-logic.ps1")
        $work = New-TestWork
        $full = Join-Path $work "full.zip"
        New-FakePgZip $full $work
        $sub = Join-Path $work "subset.zip"
        $n = New-SubsetZip $full $sub @("pgsql/bin", "pgsql/lib", "pgsql/share")
        $names = Get-ZipNames $sub
        $expect = @("pgsql/bin/initdb.exe", "pgsql/bin/postgres.exe", "pgsql/lib/libpq.dll", "pgsql/share/postgres.bki", "pgsql/share/timezone/UTC")
        Assert-That ($n -eq 5) "five files written, got $n"
        Assert-That (($names -join "|") -eq ($expect -join "|")) "entries were: $($names -join ', ')"
        $dest = Join-Path $work "unpacked"
        Expand-Zip $sub $dest @("pgsql/bin", "pgsql/lib", "pgsql/share")
        Assert-That ((Get-Content -Raw -LiteralPath (Join-Path $dest "pgsql\bin\postgres.exe")) -eq "fake postgres") "postgres.exe unpacks with its content"
        Assert-That (Test-Path -LiteralPath (Join-Path $dest "pgsql\share\timezone\UTC")) "a nested share file unpacks"
        Assert-That (-not (Test-Path -LiteralPath (Join-Path $dest "pgsql\doc"))) "doc must not be in the subset"
    }
    It "NEGATIVE: refuses to overwrite, and refuses a zip with nothing under the prefixes" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "..\redist-logic.ps1")
        $work = New-TestWork
        $full = Join-Path $work "full.zip"
        New-FakePgZip $full $work
        $sub = Join-Path $work "subset.zip"
        $null = New-SubsetZip $full $sub @("pgsql/bin")
        $threw = $false
        try { $null = New-SubsetZip $full $sub @("pgsql/bin") } catch { $threw = $true }
        Assert-That $threw "a second write to the same file must throw"
        $none = Join-Path $work "none.zip"
        $threw2 = $false
        try { $null = New-SubsetZip $full $none @("postgres/bin") } catch { $threw2 = $true }
        Assert-That $threw2 "a layout change upstream must stop the build"
        Assert-That (-not (Test-Path -LiteralPath $none)) "no half-written zip is left"
        Assert-That (-not (Test-Path -LiteralPath "$none.partial")) "no .partial is left"
    }
}

Describe "New-RedistFolder (the build step)" {
    It "bundles the upstream files as they are and a PostgreSQL subset, and returns the subset's hash" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "..\redist-logic.ps1")
        $work = New-TestWork
        $up = Join-Path $work "upstream"
        $shaNode = New-TestFile (Join-Path $up "node-v1-win-x64.zip") "node bytes"
        $pgZip = Join-Path $up "pg-16-binaries.zip"
        New-Item -ItemType Directory -Path $up -Force | Out-Null
        New-FakePgZip $pgZip $work
        $shaPg = (Get-FileHash -LiteralPath $pgZip -Algorithm SHA256).Hash
        $manifest = @{
            node = @{ Url = (ConvertTo-FileUrl (Join-Path $up "node-v1-win-x64.zip")); Sha256 = $shaNode; Publisher = "" }
            postgresql = @{ Url = (ConvertTo-FileUrl $pgZip); Sha256 = $shaPg; Publisher = ""; BundleFile = "pg-16.subset.zip"; BundleMembers = @("pgsql/bin", "pgsql/lib", "pgsql/share") }
        }
        $out = Join-Path $work "redist"
        $r = New-RedistFolder $manifest @("node", "postgresql") $out (Join-Path $work "cache")
        Assert-That ((Get-FileHash -LiteralPath (Join-Path $out "node-v1-win-x64.zip") -Algorithm SHA256).Hash -eq $shaNode) "node is bundled byte for byte"
        Assert-That (Test-Path -LiteralPath (Join-Path $out "pg-16.subset.zip")) "the subset is bundled"
        Assert-That (-not (Test-Path -LiteralPath (Join-Path $out "pg-16-binaries.zip"))) "the full PostgreSQL zip is not bundled"
        Assert-That ($r.Anchors["postgresql"] -eq (Get-FileHash -LiteralPath (Join-Path $out "pg-16.subset.zip") -Algorithm SHA256).Hash) "the anchor is the subset's SHA-256"
        Assert-That (-not (Test-Path -LiteralPath "$out.new")) "no staging folder is left"
        # What the build wrote is what install.ps1 accepts.
        $spec = $manifest["postgresql"]
        Assert-That ((Resolve-BundledFile $spec $out $r.Anchors["postgresql"]).Path) "Resolve-BundledFile accepts the built subset"
        Assert-That ((Resolve-BundledFile $manifest["node"] $out "").Path) "Resolve-BundledFile accepts the built node zip"
    }
    It "NEGATIVE: an upstream file that does not match its pin stops the build and leaves no redist folder" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "..\redist-logic.ps1")
        $work = New-TestWork
        $up = Join-Path $work "upstream"
        $good = New-TestFile (Join-Path $up "python-1.nupkg") "python bytes"
        $null = New-TestFile (Join-Path $up "node-v1-win-x64.zip") "node bytes, but not what the pin says"
        $manifest = @{
            python = @{ Url = (ConvertTo-FileUrl (Join-Path $up "python-1.nupkg")); Sha256 = $good; Publisher = "" }
            node = @{ Url = (ConvertTo-FileUrl (Join-Path $up "node-v1-win-x64.zip")); Sha256 = "0000000000000000000000000000000000000000000000000000000000000002"; Publisher = "" }
        }
        $out = Join-Path $work "redist"
        $threw = $false
        try { $null = New-RedistFolder $manifest @("python", "node") $out (Join-Path $work "cache") } catch { $threw = $true }
        Assert-That $threw "a hash mismatch must stop the build"
        Assert-That (-not (Test-Path -LiteralPath $out)) "no redist folder may exist after a failed build"
        Assert-That (-not (Test-Path -LiteralPath "$out.new")) "no staging folder may be left"
    }
}

Describe "Remove-RedistFolder" {
    It "removes the install folder's own redist folder when it holds only files" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "..\redist-logic.ps1")
        $work = New-TestWork
        $null = New-TestFile (Join-Path $work "inst\redist\a.zip") "a"
        $null = New-TestFile (Join-Path $work "inst\redist\b.zip") "b"
        $null = New-TestFile (Join-Path $work "inst\keep.txt") "keep"
        $r = Remove-RedistFolder (Join-Path $work "inst\redist") (Join-Path $work "inst")
        Assert-That $r "it reports the removal"
        Assert-That (-not (Test-Path -LiteralPath (Join-Path $work "inst\redist"))) "the bundle is gone"
        Assert-That (Test-Path -LiteralPath (Join-Path $work "inst\keep.txt")) "nothing else in the install folder is touched"
    }
    It "NEGATIVE: never removes a folder that is not <install>\redist, or one that holds a folder" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        . (Join-Path $PSScriptRoot "..\common.ps1")
        . (Join-Path $PSScriptRoot "..\redist-logic.ps1")
        $work = New-TestWork
        $null = New-TestFile (Join-Path $work "elsewhere\redist\a.zip") "a"
        $r1 = Remove-RedistFolder (Join-Path $work "elsewhere\redist") (Join-Path $work "inst")
        Assert-That (-not $r1) "a redist folder outside the install folder is left alone"
        Assert-That (Test-Path -LiteralPath (Join-Path $work "elsewhere\redist\a.zip")) "its file is still there"
        $null = New-TestFile (Join-Path $work "inst\redist\sub\c.zip") "c"
        $r2 = Remove-RedistFolder (Join-Path $work "inst\redist") (Join-Path $work "inst")
        Assert-That (-not $r2) "a bundle folder holding a subfolder is left alone"
        Assert-That (Test-Path -LiteralPath (Join-Path $work "inst\redist\sub\c.zip")) "its content is still there"
    }
}

Describe "Setup is wired to the bundle" {
    It "install.ps1 downloads only the Visual C++ runtime, everything else goes through Get-Payload" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        $path = Join-Path $PSScriptRoot "..\install.ps1"
        $dl = Get-ScriptCalls $path "Download"
        Assert-That ($dl.Count -eq 1) "install.ps1 calls Download $($dl.Count) time(s); only the VC++ runtime may"
        Assert-That ($dl[0].Extent.Text -match 'VcRedistSpec') "the one Download is the VC++ runtime: $($dl[0].Extent.Text)"
        $p = Get-ScriptCalls $path "Get-Payload"
        Assert-That ($p.Count -eq 5) "five Get-Payload calls (python, node, ffmpeg, nssm, postgresql), found $($p.Count)"
        $keys = @($p | ForEach-Object { $_.Extent.Text })
        foreach ($k in @("PythonSpec", "NodeSpec", "FfmpegSpec", "NssmSpec", "PostgresSpec")) {
            Assert-That (@($keys | Where-Object { $_ -match $k }).Count -eq 1) "Get-Payload for $k"
        }
        Assert-That (@($keys | Where-Object { $_ -match 'PostgresSpec.*PgBundleSha256' }).Count -eq 1) "the PostgreSQL call passes the hash Setup gave"
    }
    It "install.ps1 reads the hash from Setup's answers, dot-sources the logic, and cleans up only after a finished install" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        $text = (Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot "..\install.ps1")) -replace "`r", ""
        Assert-That ($text -match 'redist-logic\.ps1') "install.ps1 dot-sources redist-logic.ps1"
        Assert-That ($text -match 'Answer "pgBundleSha256"') "the answers file carries pgBundleSha256"
        $iComplete = $text.IndexOf("Write-InstallComplete `$InstallDir")
        $iClean = $text.IndexOf("Remove-RedistFolder")
        Assert-That (($iComplete -gt 0) -and ($iClean -gt $iComplete)) "the bundle is removed after Write-InstallComplete, never on a failed run"
    }
    It "the VC++ download failure says what to do" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        $dl = Get-ScriptCalls (Join-Path $PSScriptRoot "..\install.ps1") "Download"
        $n = $dl[0].Parent
        $try = $null
        while ($n) { if ($n -is [System.Management.Automation.Language.TryStatementAst]) { $try = $n; break }; $n = $n.Parent }
        Assert-That ($null -ne $try) "the VC++ Download is inside a try"
        $c = $try.CatchClauses[0].Body.Extent.Text
        Assert-That (($c -match 'microsoft\.com') -and ($c -match 'Fail')) "the catch stops Setup with a message naming microsoft.com"
    }
    It "F7FIVE0.iss ships redist, hides the console on a silent install, and passes the subset hash" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        $iss = (Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot "..\F7FIVE0.iss")) -replace "`r", ""
        Assert-That ($iss -match 'Source: "redist\\\*"; DestDir: "\{app\}\\redist"') "[Files] takes redist\* to {app}\redist"
        Assert-That ($iss -match 'skipifsourcedoesntexist') "a -SkipRedist build still compiles"
        Assert-That ($iss -match 'Name: "\{app\}\\redist"') "[InstallDelete] clears an old bundle"
        Assert-That ($iss -match "JsonPair\('pgBundleSha256', '\{#PgBundleSha256\}'") "the answers file gets the compiled-in subset hash"
        Assert-That ($iss -match '(?m)^\s*#define PgBundleSha256 ""') "PgBundleSha256 defaults to empty"
        Assert-That ($iss -match 'if WizardSilent then\s+ShowCmd := SW_HIDE') "silent: SW_HIDE"
        Assert-That ($iss -match 'else\s+ShowCmd := SW_SHOW') "interactive: SW_SHOW"
        Assert-That ($iss -match "Exec\('powershell\.exe', Params, ExpandConstant\('\{app\}'\), ShowCmd,") "install.ps1 runs with ShowCmd"
        Assert-That ($iss -notmatch '10 minutes') "the caption no longer promises 10 minutes"
    }
    It "build-dist.ps1 builds the bundle outside dist, on by default, and hands the hash to ISCC" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        $b = (Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot "..\build-dist.ps1")) -replace "`r", ""
        Assert-That ($b -match '\[switch\] \$SkipRedist') "-SkipRedist exists"
        Assert-That ($b -match 'New-RedistFolder') "the build calls New-RedistFolder"
        Assert-That ($b -match '\$RedistDir = Join-Path \$PSScriptRoot "redist"') "the bundle is installer\redist, not under dist (the release zip is made from dist)"
        Assert-That ($b -match '/DPgBundleSha256=') "the subset hash goes to ISCC"
        Assert-That ($b -match 'redist-logic\.ps1') "redist-logic.ps1 ships in dist\installer"
        $g = (Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot "..\..\.gitignore")) -replace "`r", ""
        Assert-That ($g -match '(?m)^installer/redist/') "the bundle is gitignored"
    }
    It "the manifest pins only the PostgreSQL subset's name and members on top of the existing pins" {
        . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
        $m = Import-PowerShellDataFile -Path (Join-Path $PSScriptRoot "..\downloads.manifest.psd1")
        Assert-That ($m.postgresql.BundleFile -match '\.zip$') "postgresql has a BundleFile"
        Assert-That ((@($m.postgresql.BundleMembers) -join ",") -eq "pgsql/bin,pgsql/lib,pgsql/share") "postgresql BundleMembers"
        foreach ($k in @("python", "node", "ffmpeg", "nssm")) { Assert-That (-not $m[$k].BundleFile) "$k ships as the upstream file" }
    }
}

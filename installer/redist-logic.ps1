# Bundled runtimes for an offline Setup. Dot-source after common.ps1:
#   . (Join-Path $PSScriptRoot "common.ps1")
#   . (Join-Path $PSScriptRoot "redist-logic.ps1")
#
# Setup.exe carries the five files step 6 of install.ps1 used to download
# (Python, Node.js, ffmpeg, NSSM, PostgreSQL) in <install>\redist, so a first
# install needs no internet. Nothing is trusted because it is in the bundle:
#  - Python, Node, ffmpeg and NSSM ship as the unmodified upstream files and
#    must match the SHA-256 pinned in downloads.manifest.psd1 (the same pins
#    the Download helper enforces).
#  - PostgreSQL ships as a subset zip (bin, lib, share: the full zip is 378 MB
#    and the server needs a third of it). Its hash cannot be pinned upstream, so
#    build-dist.ps1 compiles the subset's SHA-256 into Setup.exe and Setup
#    passes it to install.ps1 (answer "pgBundleSha256"). The subset is used only
#    when it matches that value.
# A bundled file that does not match is never used: Get-Payload warns and goes
# to the pinned, hash-checked Download instead, so a source zip, a rerun after
# the bundle was removed, or a damaged bundle still install online.
# ASCII only. PowerShell 5.1 compatible. Tested by tests\offline-setup.Tests.ps1.

function Get-BundledName($spec) {
    return ("$($spec.Url)".Split("/") | Select-Object -Last 1)
}

function Get-FileSha256([string]$path) {
    return (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToUpperInvariant()
}

# The bundled copy of $spec, when there is one that is proven. Returns
# @{ Path; Sha256; Reason; Rejected }: Path is $null when nothing can be used;
# Rejected is $true when a file was in the bundle but failed its check (as
# opposed to no bundle at all); Reason says why.
function Resolve-BundledFile($spec, [string]$redistDir, [string]$anchorSha256 = "") {
    $res = [pscustomobject]@{ Path = $null; Sha256 = ""; Reason = ""; Rejected = $false }
    if (-not $redistDir -or -not (Test-Path -LiteralPath $redistDir -PathType Container)) {
        $res.Reason = "this package carries no bundled files"
        return $res
    }
    $reasons = New-Object System.Collections.Generic.List[string]

    # 1. The unmodified upstream file, checked against the manifest pin.
    $name = Get-BundledName $spec
    $asIs = Join-Path $redistDir $name
    if (Test-Path -LiteralPath $asIs -PathType Leaf) {
        $want = "$($spec.Sha256)".Trim().ToUpperInvariant()
        $got = Get-FileSha256 $asIs
        if ($want -and $got -eq $want) { $res.Path = $asIs; $res.Sha256 = $got; return $res }
        $res.Rejected = $true
        $reasons.Add("$name has SHA-256 $got, the pinned value is $want")
    }

    # 2. The subset zip built by build-dist.ps1, checked against the value
    #    compiled into Setup.exe.
    if ($spec.BundleFile) {
        $sub = Join-Path $redistDir $spec.BundleFile
        if (Test-Path -LiteralPath $sub -PathType Leaf) {
            $want = "$anchorSha256".Trim().ToUpperInvariant()
            if (-not $want) {
                $res.Rejected = $true
                $reasons.Add("$($spec.BundleFile) cannot be checked: Setup gave no expected SHA-256 for it")
            } else {
                $got = Get-FileSha256 $sub
                if ($got -eq $want) { $res.Path = $sub; $res.Sha256 = $got; return $res }
                $res.Rejected = $true
                $reasons.Add("$($spec.BundleFile) has SHA-256 $got, Setup expects $want")
            }
        }
    }
    if ($reasons.Count -eq 0) { $reasons.Add("$name is not in the bundle") }
    $res.Reason = ($reasons -join "; ")
    return $res
}

# Puts the file for $spec at $dest: the proven bundled copy when there is one,
# else the pinned download. The copy at $dest is hashed again, so a bundled
# file changed between the check and the copy is caught.
function Get-Payload($spec, [string]$dest, [string]$redistDir, [string]$anchorSha256 = "") {
    $b = Resolve-BundledFile $spec $redistDir $anchorSha256
    if ($b.Path) {
        Info ("using the copy bundled with Setup, no download: {0}" -f (Split-Path $b.Path -Leaf))
        Copy-Item -LiteralPath $b.Path -Destination $dest -Force
        if ((Get-FileSha256 $dest) -ne $b.Sha256) {
            Remove-Item -LiteralPath $dest -Force -ErrorAction SilentlyContinue
            Fail "the bundled copy of $(Split-Path $b.Path -Leaf) changed while it was being copied; it was removed. Run Setup again."
        }
        return
    }
    if ($b.Rejected) { Warn "the bundled copy is not used ($($b.Reason)); downloading the pinned file instead." }
    else { Info "not bundled ($($b.Reason)); downloading." }
    Download $spec.Url $dest $spec.Sha256 $spec.Publisher
}

# Copies only the entries under $prefixes (for example "pgsql/bin") plus the
# exact files in $files (for example "pgsql/server_license.txt", the licence
# notices the prefixes would drop) from $srcZip into a new $destZip, names and
# contents unchanged. Never overwrites, refuses a source with nothing under the
# prefixes (a layout change upstream), and refuses one that lacks any of
# $files (a licence that must travel with the binaries went missing). Returns
# the number of files written.
function New-SubsetZip([string]$srcZip, [string]$destZip, [string[]]$prefixes, [string[]]$files = @()) {
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    if (Test-Path -LiteralPath $destZip) { throw "refusing to overwrite $destZip" }
    $roots = @($prefixes | ForEach-Object { ("$_".TrimEnd("/") + "/") })
    $exact = @{}
    foreach ($f in @($files)) { if ("$f") { $exact["$f"] = $false } }
    $tmp = "$destZip.partial"
    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force }
    $written = 0
    $src = [IO.Compression.ZipFile]::OpenRead($srcZip)
    try {
        $fs = New-Object IO.FileStream($tmp, [IO.FileMode]::CreateNew, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
        try {
            $dst = New-Object IO.Compression.ZipArchive($fs, [IO.Compression.ZipArchiveMode]::Create, $false)
            try {
                foreach ($e in $src.Entries) {
                    $n = $e.FullName
                    $keep = $false
                    foreach ($r in $roots) { if ($n.StartsWith($r, [StringComparison]::Ordinal)) { $keep = $true; break } }
                    if ($exact.ContainsKey($n) -and -not $n.EndsWith("/")) { $keep = $true; $exact[$n] = $true }
                    if (-not $keep) { continue }
                    if ($n.EndsWith("/")) { $null = $dst.CreateEntry($n); continue }
                    $ne = $dst.CreateEntry($n, [IO.Compression.CompressionLevel]::Optimal)
                    $ne.LastWriteTime = $e.LastWriteTime
                    $in = $e.Open()
                    try {
                        $out = $ne.Open()
                        try { $in.CopyTo($out) } finally { $out.Dispose() }
                    } finally { $in.Dispose() }
                    $written++
                }
            } finally { $dst.Dispose() }
        } finally { $fs.Dispose() }
    } catch {
        $src.Dispose()
        Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
        throw
    }
    $src.Dispose()
    if ($written -eq 0) {
        Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
        throw "nothing under $($roots -join ', ') in $srcZip"
    }
    $missing = @($exact.Keys | Where-Object { -not $exact[$_] } | Sort-Object)
    if ($missing.Count -gt 0) {
        Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
        throw "$srcZip has no $($missing -join ', '); it must be bundled with the files it licenses"
    }
    Move-Item -LiteralPath $tmp -Destination $destZip
    return $written
}

# Build step (build-dist.ps1): fills $outDir with the bundle for $keys from
# the pinned manifest. Every upstream file goes through Download, so the pin
# and any Publisher are enforced before anything is bundled; a file whose hash
# differs stops the build and leaves no $outDir. $cacheDir keeps the upstream
# downloads between builds. Returns @{ Anchors = @{ key = sha256 of the subset
# zip } ; Files = names }.
function New-RedistFolder([hashtable]$manifest, [string[]]$keys, [string]$outDir, [string]$cacheDir) {
    if (-not (Test-Path -LiteralPath $cacheDir)) { New-Item -ItemType Directory -Path $cacheDir | Out-Null }
    $stage = "$outDir.new"
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
    New-Item -ItemType Directory -Path $stage | Out-Null
    $anchors = @{}
    $files = New-Object System.Collections.Generic.List[string]
    try {
        foreach ($k in $keys) {
            $spec = $manifest[$k]
            if (-not $spec) { throw "no pinned download '$k' in the manifest" }
            $name = Get-BundledName $spec
            $cached = Join-Path $cacheDir $name
            $want = "$($spec.Sha256)".Trim().ToUpperInvariant()
            if (-not ((Test-Path -LiteralPath $cached -PathType Leaf) -and (Get-FileSha256 $cached) -eq $want)) {
                Download $spec.Url $cached $spec.Sha256 $spec.Publisher
            }
            if ($spec.BundleFile) {
                $dest = Join-Path $stage $spec.BundleFile
                $n = New-SubsetZip $cached $dest @($spec.BundleMembers) @($spec.BundleFiles)
                $anchors[$k] = Get-FileSha256 $dest
                Info ("bundled {0}: {1} files, {2:N1} MB" -f $spec.BundleFile, $n, ((Get-Item -LiteralPath $dest).Length / 1MB))
                $files.Add($spec.BundleFile)
            } else {
                $dest = Join-Path $stage $name
                Copy-Item -LiteralPath $cached -Destination $dest
                if ((Get-FileSha256 $dest) -ne $want) { throw "$name changed while it was being copied" }
                Info ("bundled {0}: {1:N1} MB" -f $name, ((Get-Item -LiteralPath $dest).Length / 1MB))
                $files.Add($name)
            }
        }
        if (Test-Path -LiteralPath $outDir) { Remove-Item -LiteralPath $outDir -Recurse -Force }
        Move-Item -LiteralPath $stage -Destination $outDir
    } catch {
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
        throw
    }
    return @{ Anchors = $anchors; Files = $files.ToArray() }
}

# After a finished install: removes the bundle copy Setup put in the install
# folder, so the runtimes are not on disk twice. Only <install>\redist itself
# and only when it holds plain files; returns $true when it was removed.
function Remove-RedistFolder([string]$redistDir, [string]$installDir) {
    if (-not $redistDir -or -not (Test-Path -LiteralPath $redistDir -PathType Container)) { return $false }
    $want = [IO.Path]::GetFullPath((Join-Path $installDir "redist")).TrimEnd("\")
    $have = [IO.Path]::GetFullPath($redistDir).TrimEnd("\")
    if ($have -ine $want) { return $false }
    $items = @(Get-ChildItem -LiteralPath $redistDir -Force)
    foreach ($i in $items) {
        if ($i.PSIsContainer -or ($i.Attributes -band [IO.FileAttributes]::ReparsePoint)) { return $false }
    }
    if ((Get-Item -LiteralPath $redistDir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
    foreach ($i in $items) { Remove-Item -LiteralPath $i.FullName -Force }
    Remove-Item -LiteralPath $redistDir -Force
    return $true
}

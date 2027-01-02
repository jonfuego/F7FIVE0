# Helpers for release-ffmpeg-source.Tests.ps1: a stand-in work folder for the two release.yml steps
# that handle the ffmpeg source archive. Dot-source release-workflow.helpers.ps1 first, then:
#   . (Join-Path $PSScriptRoot "release-ffmpeg-source.helpers.ps1")
# ASCII only. Windows PowerShell 5.1 (the fake ffmpeg.exe is compiled with Add-Type -OutputAssembly,
# which PowerShell 7 does not have). Needs the tar.exe that comes with Windows 10 and 11.

$script:RealFfmpegFirstLine = "ffmpeg version 8.1.1-essentials_build-www.gyan.dev Copyright (c) 2000-2026 the FFmpeg developers"

function Get-WindowsTar {
    $t = Join-Path $env:SystemRoot "System32/tar.exe"
    if (-not (Test-Path -LiteralPath $t)) { throw "ASSERT FAILED: no System32/tar.exe on this PC" }
    return $t
}

# A console program that prints $firstLine, built once per line of text and kept in the temp folder.
function Get-FakeFfmpegExe([string]$firstLine) {
    if ($PSVersionTable.PSEdition -eq "Core") { throw "ASSERT FAILED: run this suite under Windows PowerShell 5.1" }
    $sha = [BitConverter]::ToString((New-Object Security.Cryptography.SHA256Managed).ComputeHash([Text.Encoding]::ASCII.GetBytes($firstLine))).Replace("-", "").Substring(0, 16)
    $dir = Join-Path $env:TEMP "f7-fakeffmpeg-cache"
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $exe = Join-Path $dir ($sha + ".exe")
    if (-not (Test-Path -LiteralPath $exe)) {
        $cls = "Fake" + [guid]::NewGuid().ToString("N")
        $src = "using System; public static class $cls { public static int Main(string[] a) { Console.WriteLine(`"" + $firstLine.Replace('"', "'") + "`"); Console.WriteLine(`"built with a stand-in`"); return 0; } }"
        Add-Type -TypeDefinition $src -OutputAssembly $exe -OutputType ConsoleApplication
    }
    return $exe
}

# A zip laid out like gyan.dev's: <top>/bin/ffmpeg.exe (forward slashes in the entry name).
function New-FakeFfmpegZip([string]$zipPath, [string]$top, [string]$firstLine) {
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $exe = Get-FakeFfmpegExe $firstLine
    $fs = [IO.File]::Open($zipPath, [IO.FileMode]::Create)
    try {
        $za = New-Object IO.Compression.ZipArchive($fs, [IO.Compression.ZipArchiveMode]::Create)
        try {
            $e = $za.CreateEntry("$top/bin/ffmpeg.exe")
            $es = $e.Open()
            try { $b = [IO.File]::ReadAllBytes($exe); $es.Write($b, 0, $b.Length) } finally { $es.Dispose() }
            $e2 = $za.CreateEntry("$top/README.txt")
            $w = New-Object IO.StreamWriter($e2.Open())
            try { $w.Write("stand-in") } finally { $w.Dispose() }
        } finally { $za.Dispose() }
    } finally { $fs.Dispose() }
}

# A .tar.xz with <top>/RELEASE holding $releaseText, made with the tar that comes with Windows.
function New-FakeSourceTar([string]$dest, [string]$top, [string]$releaseText, [string]$scratch) {
    $d = Join-Path $scratch ("tarsrc-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path (Join-Path $d $top) | Out-Null
    [IO.File]::WriteAllText((Join-Path $d "$top/RELEASE"), $releaseText + "`n", (New-Object Text.ASCIIEncoding))
    [IO.File]::WriteAllText((Join-Path $d "$top/Makefile"), "all:`n", (New-Object Text.ASCIIEncoding))
    $tar = Get-WindowsTar
    & $tar -cJf $dest -C $d $top
    if ($LASTEXITCODE -ne 0) { throw "ASSERT FAILED: tar could not build the stand-in source archive" }
}

# The folder the build and publish steps run in: installer/downloads.manifest.psd1, installer/redist/<zip>,
# installer/Output/<source archive>. Options (all optional):
#  Version "8.1.1"        the manifest's ffmpeg Version
#  SourceFile             default ffmpeg-<Version>.tar.xz
#  SourceUrl              default an address that never resolves
#  SourceRelease "8.1.1"  what the archive's RELEASE file says
#  BinLine                first line the bundled ffmpeg.exe prints (default a gyan.dev 8.1.1 line)
#  RealZip <path>         use this zip as the bundled one (the real gyan.dev zip) instead of a stand-in
#  PinWrongHash, NoSource, NoZip
# Returns @{ Work; SourceHash; SourcePath }.
function New-FfmpegFixture([hashtable]$o) {
    if (-not $o) { $o = @{} }
    $version = "8.1.1"; if ($o.Version) { $version = $o.Version }
    $rel = $version; if ($o.SourceRelease) { $rel = $o.SourceRelease }
    $sourceFile = "ffmpeg-$version.tar.xz"; if ($o.SourceFile) { $sourceFile = $o.SourceFile }
    $sourceUrl = "https://source.invalid/releases/$sourceFile"; if ($o.SourceUrl) { $sourceUrl = $o.SourceUrl }
    $binLine = $script:RealFfmpegFirstLine.Replace("8.1.1", $version); if ($o.BinLine) { $binLine = $o.BinLine }
    $work = New-StepWork
    $zipName = "ffmpeg-$version-essentials_build.zip"
    $zipUrl = "https://zip.invalid/download/$version/$zipName"
    New-Item -ItemType Directory -Force -Path (Join-Path $work "installer/redist") | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path $work "installer/Output") | Out-Null
    if ($o.RealZip) {
        $zipName = Split-Path -Leaf $o.RealZip
        $zipUrl = "https://zip.invalid/download/$zipName"
        if (-not $o.NoZip) { Copy-Item -LiteralPath $o.RealZip -Destination (Join-Path $work "installer/redist/$zipName") }
    } elseif (-not $o.NoZip) {
        New-FakeFfmpegZip (Join-Path $work "installer/redist/$zipName") "ffmpeg-$version-essentials_build" $binLine
    }
    $srcPath = Join-Path $work "installer/Output/$sourceFile"
    $hash = "0" * 64
    if (-not $o.NoSource) {
        New-FakeSourceTar $srcPath "ffmpeg-$version" $rel $work
        $hash = (Get-FileHash -LiteralPath $srcPath -Algorithm SHA256).Hash
    }
    $pin = $hash; if ($o.PinWrongHash) { $pin = ("F" * 64) }
    $m = "@{`n    ffmpeg = @{`n        Name = `"stand-in`"`n        Version = `"$version`"`n        Url = `"$zipUrl`"`n        Sha256 = `"" + ("A" * 64) + "`"`n        SourceFile = `"$sourceFile`"`n        SourceUrl = `"$sourceUrl`"`n        SourceSha256 = `"$pin`"`n    }`n}`n"
    [IO.File]::WriteAllText((Join-Path $work "installer/downloads.manifest.psd1"), $m, (New-Object Text.ASCIIEncoding))
    return @{ Work = $work; SourceHash = $hash; SourcePath = $srcPath }
}

# True when the step's output (stdout and stderr) contains the pattern, ignoring all white space: the
# child shell wraps long error lines at the console width, so a message can be split mid-phrase.
function Test-Said($result, [string]$pattern) {
    $flat = "$($result.Text)" -replace '\s+', ''
    return ($flat -match ($pattern -replace ' ', ''))
}

# The index of the first step in a job whose text matches, or -1 (a step is a "      - " item).
function Find-StepIndex([string]$jobText, [string]$pattern) {
    $steps = @(Get-JobSteps $jobText)
    for ($i = 0; $i -lt $steps.Count; $i++) { if ($steps[$i].Text -match $pattern) { return $i } }
    return -1
}

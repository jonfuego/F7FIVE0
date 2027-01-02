<#
.SYNOPSIS
  Builds the release payload that Setup.exe and the release zip ship.

.DESCRIPTION
  Produces installer\dist\ with this layout (the same layout install.ps1
  installs into C:\F7FIVE0):

    backend\     FastAPI source + requirements.txt + requirements.lock (no venv, no tests)
    wheels\      the locked Python packages as Windows x64 / CPython 3.12 wheels (offline install)
    web\         Next.js standalone bundle, launched via `node server-wrapper.js`
    installer\   install.ps1 / uninstall.ps1 / remote-access.ps1 / update.ps1 / common.ps1 / tunnel-logic.ps1 / pathmap-logic.ps1
    android\     F7FIVE0-<version>.apk (+ -armv7) and .sha256 files, when
                 -ApkDir is given. install.ps1 copies them into data\downloads.
    alembic.ini  .env.example  LICENSE  THIRD-PARTY-NOTICES.txt  PRIVACY.md  README.md  INSTALL.md  VERSION

  Then, if Inno Setup is installed (or -Compile is passed), compiles
  installer\Output\F7FIVE0-Setup-<version>.exe.

  Needs Node.js 20+ on PATH. Used by the GitHub release workflow and handy
  locally:  pwsh .\installer\build-dist.ps1 -Version 1.0.0
#>
[CmdletBinding()]
param(
    [string] $Version = "0.0.0-dev",
    [switch] $Compile,
    [switch] $SkipWebBuild,
    # Leave the offline Python wheelhouse (dist\wheels) out. Local builds only.
    [switch] $SkipWheels,
    # Folder holding the signed phone APK(s) from scripts\release-apk.ps1 and
    # their .sha256 files. Release builds pass it (the workflow downloads them
    # from the draft release); -RequireApk makes a missing APK fatal.
    [string] $ApkDir = "",
    [switch] $RequireApk,
    # Leave the bundled runtimes (installer\redist: Python, Node, ffmpeg, NSSM, a
    # PostgreSQL subset) out of Setup, which then downloads them at install time
    # like before. Local builds only; a release carries them.
    [switch] $SkipRedist,
    # Where the pinned upstream files are kept between builds (hash-checked on every use).
    [string] $RedistCache = (Join-Path $env:LOCALAPPDATA "F7FIVE0-build-cache")
)
$ErrorActionPreference = "Stop"
# Windows PowerShell 5.1 draws a progress bar for Invoke-WebRequest that slows a
# 378 MB download to a crawl (the bundle step downloads the pinned runtimes).
$ProgressPreference = "SilentlyContinue"
$Repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
# common.ps1 holds the Download helper (pinned URL, SHA-256, Authenticode) the bundle is built with.
. (Join-Path $PSScriptRoot "common.ps1")
. (Join-Path $PSScriptRoot "redist-logic.ps1")
$script:FailPrefix = "F7FIVE0 build stopped"
$Dist = Join-Path $PSScriptRoot "dist"
$Frontend = Join-Path $Repo "frontend"

function Mirror([string]$from, [string]$to, [string[]]$xd = @(), [string[]]$xf = @()) {
    $extra = @()
    if ($xd.Count) { $extra += @("/XD") + $xd }
    if ($xf.Count) { $extra += @("/XF") + $xf }
    & robocopy $from $to /MIR /NFL /NDL /NJH /NJS /NC /NS /NP @extra | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "robocopy $from -> $to failed ($LASTEXITCODE)" }
}

if (Test-Path $Dist) { Remove-Item -Recurse -Force $Dist }
New-Item -ItemType Directory -Path $Dist | Out-Null

if (-not $SkipWebBuild) {
    Push-Location $Frontend
    try {
        $env:NEXT_TELEMETRY_DISABLED = "1"
        npm ci --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { throw "npm ci failed" }
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "next build failed" }
    } finally { Pop-Location }
}
$standalone = Join-Path $Frontend ".next\standalone"
if (-not (Test-Path (Join-Path $standalone "server.js"))) { throw "no standalone build at $standalone" }
Mirror $standalone (Join-Path $Dist "web")
Mirror (Join-Path $Frontend ".next\static") (Join-Path $Dist "web\.next\static")
Mirror (Join-Path $Frontend "public") (Join-Path $Dist "web\public")
# The web service runs the launcher (server-wrapper.js), not server.js directly,
# so it can record the real client IP (criterion 4). Ship it next to server.js.
$launcher = Join-Path $Frontend "server-wrapper.js"
if (-not (Test-Path $launcher)) { throw "web launcher missing: $launcher" }
Copy-Item $launcher (Join-Path $Dist "web\server-wrapper.js") -Force

Mirror (Join-Path $Repo "backend") (Join-Path $Dist "backend") @(".venv", "__pycache__", ".pytest_cache", "tests", "_reports") @("*.pyc")

# The backend's Python packages as wheels (Windows x64, CPython 3.12, checked
# against the hashes in requirements.lock), so a fresh install does not depend
# on PyPI. install.ps1 installs from <install>\wheels with --no-index and falls
# back to the internet when the folder is missing. -SkipWheels is for quick local
# builds only; a release must carry them.
if (-not $SkipWheels) {
    $py = (Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1)
    if (-not $py) { throw "python not found on PATH: it builds the offline wheelhouse (use -SkipWheels for a local build without it)" }
    & $py.Source (Join-Path $Repo "scripts\build_wheelhouse.py") --lock (Join-Path $Repo "backend\requirements.lock") --out (Join-Path $Dist "wheels")
    if ($LASTEXITCODE -ne 0) { throw "wheelhouse build failed ($LASTEXITCODE)" }
}
Mirror (Join-Path $Repo "scripts") (Join-Path $Dist "scripts") @() @("dev-*.ps1", "publish.ps1")
New-Item -ItemType Directory -Path (Join-Path $Dist "installer") | Out-Null
foreach ($f in @("install.ps1", "uninstall.ps1", "common.ps1", "tunnel-logic.ps1", "pathmap-logic.ps1", "redist-logic.ps1", "remote-access.ps1", "update.ps1", "downloads.manifest.psd1")) {
    Copy-Item (Join-Path $PSScriptRoot $f) (Join-Path $Dist "installer\$f")
}
# The Apps list icon (UninstallDisplayIcon in F7FIVE0.iss) points at the
# installed copy, so ship the generated .ico next to the installer scripts.
# The wizard images and the Setup.exe icon are compiled into Setup.exe and are
# not needed at runtime. All of these come from installer\branding-src\, which
# renders them from design\logos; the files in installer\branding\ are committed.
$brandIco = Join-Path $PSScriptRoot "branding\f7five0.ico"
if (Test-Path $brandIco) { Copy-Item $brandIco (Join-Path $Dist "installer\f7five0.ico") }
# THIRD-PARTY-NOTICES.txt names every runtime Setup carries with its licence and source;
# it stays in the install folder after the bundled copies (redist) are removed.
foreach ($f in @("alembic.ini", ".env.example", "LICENSE", "THIRD-PARTY-NOTICES.txt", "PRIVACY.md", "README.md", "INSTALL.md")) {
    $s = Join-Path $Repo $f
    if (Test-Path $s) { Copy-Item $s (Join-Path $Dist $f) }
}
Set-Content -Path (Join-Path $Dist "VERSION") -Value $Version -NoNewline -Encoding ASCII

# Android app. Phone builds only (F7FIVE0-<x.y.z>.apk and -armv7); TV builds
# are a separate download. Every APK needs a matching .sha256 file.
$apkCount = 0
if ($ApkDir) {
    if (-not (Test-Path $ApkDir)) { throw "APK folder not found: $ApkDir" }
    $androidOut = Join-Path $Dist "android"
    New-Item -ItemType Directory -Path $androidOut | Out-Null
    foreach ($apk in Get-ChildItem $ApkDir -Filter "F7FIVE0-*.apk" -File) {
        if ($apk.Name -notmatch '^F7FIVE0-\d+\.\d+\.\d+(-armv7)?\.apk$') { continue }
        $shaFile = "$($apk.FullName).sha256"
        if (-not (Test-Path $shaFile)) { throw "missing $($apk.Name).sha256" }
        $want = ((Get-Content -LiteralPath $shaFile -Raw).Trim() -split '\s+')[0].ToLowerInvariant()
        $got = (Get-FileHash -LiteralPath $apk.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($want -ne $got) { throw "$($apk.Name) checksum mismatch (file $got, .sha256 $want)" }
        Copy-Item $apk.FullName (Join-Path $androidOut $apk.Name)
        Copy-Item $shaFile (Join-Path $androidOut "$($apk.Name).sha256")
        Write-Host "android: $($apk.Name) ($([math]::Round($apk.Length / 1MB)) MB, checksum ok)"
        $apkCount++
    }
}
$hasPhone = $apkCount -gt 0 -and (Get-ChildItem (Join-Path $Dist "android") -Filter "F7FIVE0-*.apk" | Where-Object { $_.Name -notmatch '-armv7\.apk$' })
if ($RequireApk -and -not (Test-Path (Join-Path $Dist "android\F7FIVE0-$Version.apk"))) {
    throw "No F7FIVE0-$Version.apk to bundle. The server and app ship as one version: run scripts\release-apk.ps1 -Version $Version first."
}
if (-not $hasPhone) { Write-Host "android: no APK bundled; the server will not offer the Android app." }

# The runtimes Setup used to download, bundled so a first install needs no
# internet. installer\redist is NOT under dist\: the release .zip is made from
# dist\ and stays small; Setup.exe picks redist\ up through F7FIVE0.iss. Every
# file is fetched through Download (pinned URL, SHA-256, publisher), so a file
# that does not match its pin stops the build. The PostgreSQL subset's hash goes
# into Setup.exe (ISCC /DPgBundleSha256) for install.ps1 to check it against.
$RedistDir = Join-Path $PSScriptRoot "redist"
$PgBundleSha256 = ""
if ($SkipRedist) {
    if (Test-Path $RedistDir) { Remove-Item -Recurse -Force $RedistDir }
    Write-Host "redist: skipped (-SkipRedist); this Setup downloads its runtimes at install time."
} else {
    $downloadManifest = Import-PowerShellDataFile -Path (Join-Path $PSScriptRoot "downloads.manifest.psd1")
    $redist = New-RedistFolder $downloadManifest @("python", "node", "ffmpeg", "nssm", "postgresql") $RedistDir $RedistCache
    $PgBundleSha256 = $redist.Anchors["postgresql"]
    $redistMb = [math]::Round(((Get-ChildItem $RedistDir -File | Measure-Object Length -Sum).Sum) / 1MB)
    Write-Host "redist ready: $RedistDir ($redistMb MB, $($redist.Files.Count) files)"
}

# Checksums for the assembled payload. SHA256SUMS.txt lists every file under
# dist\ in the usual "<hash>  <relative-path>" form (sha256sum -c and certutil
# both verify it). We skip a pre-existing SHA256SUMS.txt so re-runs stay stable.
$sumsFile = Join-Path $Dist "SHA256SUMS.txt"
if (Test-Path $sumsFile) { Remove-Item -Force $sumsFile }
$distFull = (Resolve-Path $Dist).Path
$lines = @()
foreach ($f in Get-ChildItem $Dist -Recurse -File | Sort-Object FullName) {
    $rel = $f.FullName.Substring($distFull.Length).TrimStart('\', '/').Replace('\', '/')
    # -LiteralPath: the Next standalone bundle has dynamic-route files whose
    # names contain [ ] (e.g. app\music\[id]\page.js). Positional -Path treats
    # those as wildcards, matches nothing, returns null, and .Hash then throws.
    $hash = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    $lines += "$hash  $rel"
}
Set-Content -Path $sumsFile -Value $lines -Encoding ASCII
Write-Host "wrote $($lines.Count) checksums: $sumsFile"
Write-Host "dist ready: $Dist"

$iscc = @(
    (Get-Command iscc -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source),
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if ($iscc) {
    $numeric = ($Version -replace '[^0-9.].*$', '')
    if (-not $numeric) { $numeric = "0.0.0" }
    $isccArgs = @("/DAppVersion=$Version", "/DAppVersionNumeric=$numeric")
    if ($PgBundleSha256) { $isccArgs += "/DPgBundleSha256=$PgBundleSha256" }
    & $iscc @isccArgs (Join-Path $PSScriptRoot "F7FIVE0.iss")
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup compile failed" }
    # Checksum for the compiled Setup.exe, next to it in installer\Output.
    $outDir = Join-Path $PSScriptRoot "Output"
    $setup = Get-ChildItem $outDir -Filter "F7FIVE0-Setup-*.exe" -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1
    if ($setup) {
        $h = (Get-FileHash -LiteralPath $setup.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        Set-Content -Path (Join-Path $outDir "SHA256SUMS.txt") -Value "$h  $($setup.Name)" -Encoding ASCII
        Write-Host "wrote checksum for $($setup.Name)"
    }
} elseif ($Compile) {
    throw "Inno Setup 6 not found. Install it (winget install JRSoftware.InnoSetup) and re-run."
} else {
    Write-Host "Inno Setup not found; skipped Setup.exe. The dist folder can be zipped and installed with installer\install.ps1."
}

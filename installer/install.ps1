<#
.SYNOPSIS
  Installs or upgrades F7FIVE0 on this Windows machine.

.DESCRIPTION
  One script does the whole job and is safe to re-run:

    1. Installs what F7FIVE0 needs: Python 3.12, PostgreSQL 16, Node.js,
       ffmpeg, and NSSM (the Windows service wrapper). Anything already
       present is reused.
    2. Copies the app into the install folder (default C:\F7FIVE0).
    3. Creates the database and writes .env with freshly generated secrets.
    4. Installs the backend packages and applies database migrations.
    5. Creates your admin account.
    6. Registers three Windows services (F7FIVE0-API, F7FIVE0-Stream,
       F7FIVE0-Web) that start with Windows.
    7. Optionally opens the firewall for your home network.
    8. Registers the F7FIVE0-RemoteAccess scheduled task, which the web
       app's Admin > Remote access page uses to set up access from anywhere
       (Tailscale, Cloudflare, or port forwarding) after install.
    9. Registers the F7FIVE0-Update scheduled task (SYSTEM, on demand), which
       Admin > Updates uses to update the server from a GitHub release or an
       uploaded Setup, and records the installed version in version.json.

  The Setup wizard (F7FIVE0-Setup.exe) runs this script for you. You can
  also run it by hand from an elevated PowerShell:

    powershell -ExecutionPolicy Bypass -File .\installer\install.ps1

  and it asks for anything it needs.

  Upgrading: run the new Setup.exe (or this script from the new release), or
  use Admin > Updates, which runs the same Setup silently (installer\update.ps1).
  Your .env, database, art, and watch history are kept, and so are the Windows
  account the services run as and the settings in the web app (NAS sign-ins,
  the TMDB key). Silent runs get no answers from the wizard, so every answer
  is "keep what is there".

.PARAMETER InstallDir
  Where F7FIVE0 lives. Default C:\F7FIVE0.

.PARAMETER ConfigFile
  JSON answers file written by the Setup wizard. Deleted after it is read.

.PARAMETER NonInteractive
  Never prompt. Missing answers fall back to defaults or fail.

.PARAMETER WebPort
  The one port people connect to. Default 3001. Setup stops if another
  program is already listening on it.

.PARAMETER ApiPort
  Internal API port on 127.0.0.1. Default 8001. When left unset and 8001 is
  taken, setup picks the next free port (8101, 8201, ...).

.PARAMETER RemoteAccess
  Advanced / recovery: set up remote access from this console as part of
  the install (tailscale, cloudflare, portforward, token, or none). Most
  people use Admin > Remote access in the web app instead. Same as running
  installer\remote-access.ps1 -Method <name> afterwards.

.PARAMETER StreamPort
  Internal stream gateway port on 127.0.0.1. Default 8002, same rules as
  ApiPort. An upgrade keeps the ports saved in .env.

  Example, next to another media server that already uses 3001/8001/8002:

    .\installer\install.ps1 -WebPort 3101 -ApiPort 8101 -StreamPort 8102
#>
[CmdletBinding()]
param(
    [string] $InstallDir = "C:\F7FIVE0",
    [string] $ConfigFile = "",
    [switch] $NonInteractive,

    # Answers (all optional; the wizard passes them through -ConfigFile).
    [string] $AdminUser = "",
    [string] $MoviesDir = "",
    [string] $TvDir = "",
    [string] $MusicDir = "",
    [string] $MusicVideosDir = "",
    [int]    $WebPort = 0,
    [int]    $ApiPort = 0,
    [int]    $StreamPort = 0,
    [string] $OpenFirewall = "",
    [ValidateSet("", "none", "tailscale", "cloudflare", "portforward", "token")]
    [string] $RemoteAccess = "",
    [string] $PublicHost = "",
    [string] $DuckDnsToken = "",
    [string] $TunnelToken = "",
    [string] $TmdbKey = "",
    [string] $ContactEmail = "",
    # "0" turns off the daily GitHub update check (UPDATE_CHECK_ENABLED=false).
    [string] $UpdateCheck = "",
    [string] $ServiceUser = ""
)

#Requires -RunAsAdministrator
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # Invoke-WebRequest is 10x faster without the bar
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

# ---------------------------------------------------------------------------
# Early start. Nothing between here and the transcript may fail where nobody can see it.
#
# 1. PSModulePath. Setup.exe passes this script the environment of whatever started Setup. Started
#    from PowerShell 7 (pwsh), that is pwsh's PSModulePath, which lists PowerShell 7's module
#    folders first. Windows PowerShell 5.1 then resolves Microsoft.PowerShell.Security, CimCmdlets,
#    Microsoft.PowerShell.Host and the other shared modules to PowerShell 7's copies and cannot load
#    them ("found in the module ... but the module could not be loaded"), so Get-CimInstance,
#    Get-Acl and Start-Transcript fail. The 1.0.26 upgrade on a server started this way ended with
#    exit code 1 about a second in and no install log. The path is cleaned here, before any cmdlet
#    from those modules runs.
# 2. Early log. logs\install-early-<time>.log is written with .NET only (no module cmdlets), so
#    it exists even when the transcript cannot start, and it holds the error of anything that
#    stops Setup before or after the transcript begins.
# ---------------------------------------------------------------------------
function Get-CleanModulePath([string]$Current, [string]$ShellHome) {
    $keep = New-Object System.Collections.Generic.List[string]
    $keep.Add([IO.Path]::Combine($ShellHome, "Modules"))
    $dropped = 0
    foreach ($raw in @($Current -split ";")) {
        $p = $raw.Trim()
        if (-not $p) { continue }
        # PowerShell 7 folders: ...\PowerShell\Modules, ...\PowerShell\7\Modules, ...\PowerShell\7-preview\Modules
        # and the store package ...\Microsoft.PowerShell_7.x...\Modules. WindowsPowerShell does not match: the
        # backslash must sit right before "PowerShell".
        if ($p -match '(?i)\x5cPowerShell\x5c(Modules|\d)' -or $p -match '(?i)\x5cMicrosoft\.PowerShell(Preview)?_\d') { $dropped++; continue }
        if ($keep -contains $p) { continue }
        $keep.Add($p)
    }
    if ($dropped -eq 0) { return $Current }
    return ($keep -join ";")
}

$script:EarlyLog = $null
function Write-EarlyLog([string]$line) {
    if (-not $script:EarlyLog) { return }
    try { [IO.File]::AppendAllText($script:EarlyLog, ([DateTime]::Now.ToString("HH:mm:ss") + " " + $line + "`r`n")) } catch { }
}
function Start-EarlyLog([string]$Dir) {
    try {
        $logs = [IO.Path]::Combine([IO.Path]::GetFullPath($Dir), "logs")
        [void][IO.Directory]::CreateDirectory($logs)
        $script:EarlyLog = [IO.Path]::Combine($logs, ("install-early-{0}.log" -f ([DateTime]::Now.ToString("yyyyMMdd-HHmmss"))))
        Write-EarlyLog ("start: Windows PowerShell " + $PSVersionTable.PSVersion + " as " + [Security.Principal.WindowsIdentity]::GetCurrent().Name + ", install folder " + $Dir)
    } catch { $script:EarlyLog = $null }
}
# Logs the error that stopped Setup (message, where, call stack). -Quiet: the caller already printed it.
function Write-EarlyFailure($ErrorRecord, [switch]$Quiet) {
    $msg = ""
    try { $msg = [string]$ErrorRecord.Exception.Message } catch { }
    Write-EarlyLog ("FAILED: " + $msg)
    try { Write-EarlyLog ("where: " + ([string]$ErrorRecord.InvocationInfo.PositionMessage -replace "\r?\n", " | ")) } catch { }
    try { Write-EarlyLog ("stack: " + ([string]$ErrorRecord.ScriptStackTrace -replace "\r?\n", " | ")) } catch { }
    if (-not $Quiet) {
        Write-Host ""
        Write-Host $msg -ForegroundColor Red
        if ($script:EarlyLog) { Write-Host ("Early log: " + $script:EarlyLog) -ForegroundColor Yellow }
    }
    # Users may read Setup's own logs (Grant-SetupLogRead is in common.ps1, which may not be loaded yet).
    try { Grant-SetupLogRead $script:EarlyLog } catch { }
}
# A terminating error anywhere before the main try block below ends Setup here, logged.
trap { Write-EarlyFailure $_; exit 1 }

Start-EarlyLog $InstallDir
$cleanModulePath = if ($env:PSModulePath) { Get-CleanModulePath $env:PSModulePath $PSHOME } else { "" }
if ($cleanModulePath -and $cleanModulePath -ne $env:PSModulePath) {
    Write-EarlyLog ("PSModulePath listed PowerShell 7 folders; using only Windows PowerShell's. It was: " + $env:PSModulePath)
    $env:PSModulePath = $cleanModulePath
    Write-EarlyLog ("PSModulePath is now: " + $env:PSModulePath)
}

$ServiceNames = @("F7FIVE0-API", "F7FIVE0-Stream", "F7FIVE0-Web")
$RemoteAccessTask = "F7FIVE0-RemoteAccess"
$UpdateTask = "F7FIVE0-Update"
$DefaultApiPort = 8001
$DefaultStreamPort = 8002
$DbName = "f7five0"
$DbUser = "f7five0"

# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------
# Every step line carries the clock time, and the step before it reports how
# long it took, so a slow install or update shows where the time went.
$script:StepNo = 0
$script:RunStart = Get-Date
$script:StepStart = $null
function Close-StepTiming {
    if ($script:StepStart) {
        $secs = [int]((Get-Date) - $script:StepStart).TotalSeconds
        Write-Host ("    (step {0} took {1} s)" -f $script:StepNo, $secs) -ForegroundColor DarkGray
    }
}
function Step([string]$msg) {
    Close-StepTiming
    $script:StepNo++
    $script:StepStart = Get-Date
    Write-Host ""
    Write-Host ("[{0}] {1}  ({2})" -f $script:StepNo, $msg, $script:StepStart.ToString("HH:mm:ss")) -ForegroundColor Cyan
}
# Info / Ok / Warn / Fail, Download, Set-PrivateAcl,
# Set-EnvKey, Install-Svc, and friends live in common.ps1 (shared with
# remote-access.ps1).
. (Join-Path $PSScriptRoot "common.ps1")
# Pure decisions for the drive-letter mapping step (installer\tests\pathmap-logic.Tests.ps1).
. (Join-Path $PSScriptRoot "pathmap-logic.ps1")
# Bundled runtimes: Python, Node, ffmpeg, NSSM and PostgreSQL ship inside Setup, so
# step 6 needs no internet (installer\tests\offline-setup.Tests.ps1).
. (Join-Path $PSScriptRoot "redist-logic.ps1")
# A click in the Setup console must not pause the install (QuickEdit).
$null = Disable-ConsoleQuickEdit
# Every Warn during this run, repeated in the summary at the end.
$script:Warnings = New-Object System.Collections.Generic.List[string]

# Pinned downloads live in installer\downloads.manifest.psd1 (SEC-P0-2): exact
# version, immutable URL, and SHA-256 per file. Get-DownloadSpec (common.ps1)
# reads them; the Download helper verifies the hash. To bump a version, see
# "Refreshing a pinned download" in CLAUDE.md. cloudflared and Caddy are only
# downloaded by remote-access.ps1, so their specs are read there.
$PythonSpec  = Get-DownloadSpec "python"
$NodeSpec    = Get-DownloadSpec "node"
$NodeVersion = $NodeSpec.Version
$FfmpegSpec  = Get-DownloadSpec "ffmpeg"
$VcRedistSpec = Get-DownloadSpec "vcredist"
$PostgresSpec = Get-DownloadSpec "postgresql"
$NssmSpec    = Get-DownloadSpec "nssm"

function Ask([string]$prompt, [string]$default = "") {
    if ($NonInteractive) { return $default }
    $suffix = if ($default) { " [$default]" } else { "" }
    $a = Read-Host "$prompt$suffix"
    if ([string]::IsNullOrWhiteSpace($a)) { return $default }
    return $a.Trim()
}
function AskSecret([string]$prompt) {
    if ($NonInteractive) { return "" }
    $s = Read-Host $prompt -AsSecureString
    $b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
}
function AskYesNo([string]$prompt, [bool]$default) {
    $d = if ($default) { "Y" } else { "N" }
    $a = Ask "$prompt (Y/N)" $d
    return $a.ToUpper().StartsWith("Y")
}

# Media folders: one per library, or several separated by ";". The server
# reads the same format from LIBRARY_ROOT_* (app/services/library_folders.py).
function Split-Folders([string]$raw) {
    $out = New-Object System.Collections.Generic.List[string]
    foreach ($part in ($raw -split ';')) {
        $p = $part.Trim().Trim('"').Trim()
        if (-not $p) { continue }
        if ($p.Length -gt 3) { $p = $p.TrimEnd('\') }
        if (-not ($out | Where-Object { $_ -ieq $p })) { $out.Add($p) }
    }
    return ,$out.ToArray()
}
function Join-Folders([string]$raw) { return ((Split-Folders $raw) -join ';') }

function Read-EnvPort([string]$key, [int]$fallback) {
    $m = Select-String -Path $EnvFile -Pattern "^$key=(\d+)" -ErrorAction SilentlyContinue
    if ($m) { return [int]$m.Matches[0].Groups[1].Value }
    return $fallback
}

# Name and PID of the process listening on a TCP port, or "" when free.
# Retries briefly so a service that was just stopped can release the port.
function Get-PortOwner([int]$port) {
    for ($i = 0; $i -lt 5; $i++) {
        $conn = @(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
        if ($conn.Count -eq 0) { return "" }
        Start-Sleep -Seconds 1
    }
    $procId = $conn[0].OwningProcess
    $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
    $name = if ($proc) { $proc.ProcessName } else { "an unknown program" }
    return "$name (PID $procId)"
}

# First port at or after $start (stepping by 100) that is free and not in $avoid.
function Find-FreePort([int]$start, [int[]]$avoid) {
    for ($p = $start; $p -le 65535; $p += 100) {
        if ($avoid -contains $p) { continue }
        if (-not @(Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue).Count) {
            if ($p -ne $start) { Info "port $start is taken; using $p instead" }
            return $p
        }
    }
    Fail "No free port found starting at $start."
}

function New-Secret([int]$bytes = 48) {
    $buf = New-Object byte[] $bytes
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($buf)
    # URL-safe base64, no padding: safe inside .env and connection strings.
    return ([Convert]::ToBase64String($buf)).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

# ---------------------------------------------------------------------------
# Answers
# ---------------------------------------------------------------------------
$cfg = @{}
if ($ConfigFile -and (Test-Path $ConfigFile)) {
    # A JSON error message can quote part of the file (the wizard's admin password on a new install),
    # so only the kind of error is reported.
    try { $json = Get-Content -Raw -Path $ConfigFile | ConvertFrom-Json }
    catch { throw ("Setup's answers file could not be read (" + $_.Exception.GetType().Name + "). Run Setup again.") }
    foreach ($p in $json.PSObject.Properties) { $cfg[$p.Name] = [string]$p.Value }
    Remove-Item -Force $ConfigFile -ErrorAction SilentlyContinue
    $NonInteractive = $true
}
function Answer([string]$name, [string]$current) {
    if ($current) { return $current }
    if ($cfg.ContainsKey($name)) { return $cfg[$name] }
    return ""
}
$AdminUser      = Answer "adminUser" $AdminUser
$AdminPassword  = Answer "adminPassword" ""
$MoviesDir      = Answer "moviesDir" $MoviesDir
$TvDir          = Answer "tvDir" $TvDir
$MusicDir       = Answer "musicDir" $MusicDir
$MusicVideosDir = Answer "musicVideosDir" $MusicVideosDir
$OpenFirewall   = Answer "openFirewall" $OpenFirewall
$TunnelToken    = Answer "tunnelToken" $TunnelToken
$RemoteAccess   = Answer "remoteAccess" $RemoteAccess
$PublicHost     = Answer "publicHost" $PublicHost
$DuckDnsToken   = Answer "duckDnsToken" $DuckDnsToken
$TmdbKey        = Answer "tmdbKey" $TmdbKey
$ContactEmail   = Answer "contactEmail" $ContactEmail
$UpdateCheck    = Answer "updateCheck" $UpdateCheck
$ServiceUser    = Answer "serviceUser" $ServiceUser
$AppVersion     = Answer "appVersion" ""
$ServicePassword = Answer "servicePassword" ""
$PgSuperPassword = Answer "postgresPassword" ""
# SHA-256 of the PostgreSQL subset zip bundled in Setup, compiled into Setup.exe.
$PgBundleSha256 = Answer "pgBundleSha256" ""
if (-not $WebPort) { $p = Answer "webPort" ""; $WebPort = if ($p) { [int]$p } else { 0 } }
if (-not $ApiPort) { $p = Answer "apiPort" ""; $ApiPort = if ($p) { [int]$p } else { 0 } }
if (-not $StreamPort) { $p = Answer "streamPort" ""; $StreamPort = if ($p) { [int]$p } else { 0 } }
# Ports given explicitly (parameter, wizard, or saved .env) are never moved;
# setup stops if one is taken. Unset internal ports may be moved to a free one.
$ApiPortPinned = [bool]$ApiPort
$StreamPortPinned = [bool]$StreamPort

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
$SourceDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$RedistDir = Join-Path $SourceDir "redist"
$InstallDir = [IO.Path]::GetFullPath($InstallDir)
$BinDir     = Join-Path $InstallDir "bin"
$RuntimeDir = Join-Path $InstallDir "runtime"
$DataDir    = Join-Path $InstallDir "data"
$LogsDir    = Join-Path $InstallDir "logs"
$EnvFile    = Join-Path $InstallDir ".env"
$BackendDir = Join-Path $InstallDir "backend"
$WebDir     = Join-Path $InstallDir "web"
$VenvPy     = Join-Path $BackendDir ".venv\Scripts\python.exe"
# An upgrade is a COMPLETED install, not just an .env: a first install that
# stopped partway already wrote .env, and its rerun must still create the admin
# account (Test-CompletedInstall in common.ps1; F7FIVE0.iss IsUpgrade matches).
$IsUpgrade  = Test-CompletedInstall $InstallDir ([bool](Get-Service -Name "F7FIVE0-API" -ErrorAction SilentlyContinue))

foreach ($d in @($InstallDir, $BinDir, $RuntimeDir, $DataDir, $LogsDir)) {
    if (-not (Test-Path $d)) { New-Item -ItemType Directory -Path $d | Out-Null }
}
$LogFile = Join-Path $LogsDir ("install-{0}.log" -f (Get-Date -Format "yyyyMMdd-HHmmss"))
try { Start-Transcript -Path $LogFile -Append | Out-Null; Write-EarlyLog ("transcript: " + $LogFile) }
catch { Write-EarlyLog ("Start-Transcript failed, so this run has no install-*.log: " + $_.Exception.Message) }

Write-Host ""
Write-Host "  F7FIVE0 setup" -ForegroundColor White
Write-Host "  Install folder: $InstallDir" -ForegroundColor Gray
if ($IsUpgrade) { Write-Host "  Existing install found: upgrading in place." -ForegroundColor Gray }

try {

# ---------------------------------------------------------------------------
Step "Securing the install folder"
# ---------------------------------------------------------------------------
$svcSid = $null
$script:KeepServiceAccount = $false
if ($ServiceUser) {
    $svcSid = Get-AccountSid $ServiceUser
    if (-not $svcSid) { Fail "Could not find the Windows account '$ServiceUser' (-ServiceUser)." }
} elseif ($IsUpgrade) {
    # An upgrade without -ServiceUser (the wizard never has it, and a silent
    # update can't ask for a password) keeps the Windows account the services
    # already run as: its folder rights stay, and Install-Svc changes the
    # services in place instead of re-creating them as LocalSystem.
    $svcSid = Get-ServiceAccountSid
    if ($svcSid) { $script:KeepServiceAccount = $true; Info "keeping the Windows account the services run as" }
}
# The short owner walk is only for a folder an earlier Setup already locked:
# its owner is Administrators, which a standard user cannot set.
$aclLocked = $false
if ($IsUpgrade) {
    try {
        $ownerSid = (Get-Acl $InstallDir).GetOwner([System.Security.Principal.SecurityIdentifier]).Value
        $aclLocked = ($ownerSid -eq "S-1-5-32-544")
    } catch { $aclLocked = $false }
}
Set-InstallAcl $InstallDir $svcSid -Upgrade:$aclLocked
Ok "only administrators can change F7FIVE0's files"
# The Cloudflare tunnel folder (tunnel credential, cert.pem, config) is Administrators and SYSTEM only.
# Repaired on every run: Setup before this left it readable by every local account. A missing folder is
# created later, already private, by remote access setup.
$cfProtect = Join-Path $InstallDir "cloudflared"
if (Test-Path -LiteralPath $cfProtect) {
    Protect-CloudflaredDir $cfProtect -Readers @($svcSid)
    $cfProblems = @(Get-CloudflaredDirProblems $cfProtect -Readers @($svcSid))
    if ($cfProblems.Count -gt 0) { Fail ("could not protect the cloudflared folder: " + ($cfProblems -join "; ")) }
    Ok "the Cloudflare tunnel folder is private (Administrators and SYSTEM only)"
}
# The other copies of the secrets: the NSSM settings of each F7FIVE0 service (registry; the web service
# holds the trusted-proxy secret, a token-mode tunnel holds the Cloudflare token), the Caddyfile and
# Caddy's data folder (TLS keys, autosave.json).
# Repaired on every run, read back, and Setup stops when one is still readable.
$locked = 0
foreach ($svcName in $script:F7ServiceNames) {
    if (Protect-ServiceParameters $svcName @(Get-ServiceReaderSids $svcName)) { $locked++ }
}
$caddyFile = Join-Path (Join-Path $InstallDir "caddy") "Caddyfile"
if (Protect-CaddyFile $caddyFile @(Get-ServiceReaderSids "F7FIVE0-Proxy")) { $locked++ }
# Caddy's data folder: TLS private keys and caddy\autosave.json (the saved config, proxy secret included).
$caddyDataDir = Join-Path (Join-Path $InstallDir "data") "caddy"
if (Protect-CaddyDataDir $caddyDataDir @(Get-ServiceReaderSids "F7FIVE0-Proxy")) { $locked++ }
Ok "service settings, the Caddyfile and Caddy's data folder are private ($locked checked)"
# Let Users read Setup's own install log without elevation. Set-InstallAcl just
# reset the logs folder, so grant the log file now (and again at the end once
# the transcript has flushed). Service logs are not touched, so they stay
# private.
Grant-SetupLogRead $LogFile
Grant-SetupLogRead $script:EarlyLog

# ---------------------------------------------------------------------------
Step "Checking this PC"
# ---------------------------------------------------------------------------
if (-not [Environment]::Is64BitOperatingSystem) { Fail "F7FIVE0 needs 64-bit Windows." }
$os = Get-CimInstance Win32_OperatingSystem
Info "$($os.Caption) ($($os.Version))"
$gpu = @(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | Where-Object { $_.Name -match "NVIDIA" })
$HasNvidia = $gpu.Count -gt 0
if ($HasNvidia) { Ok "NVIDIA GPU found ($($gpu[0].Name)): hardware transcoding is tested once ffmpeg is in place." }
else { Info "No NVIDIA GPU found: software transcoding (works fine for a few streams)." }

# ---------------------------------------------------------------------------
Step "Collecting settings"
# ---------------------------------------------------------------------------
$DeferAdmin = $false
if (-not $IsUpgrade) {
    if (-not $AdminUser) { $AdminUser = Ask "Admin username" "admin" }
    $AdminUser = $AdminUser.Trim().ToLower()
    if ($AdminUser -notmatch '^[a-z0-9._-]{3,64}$') { Fail "Admin username must be 3-64 characters: lowercase letters, digits, dot, dash, underscore." }
    while (-not $AdminPassword) {
        $p1 = AskSecret "Admin password (8+ characters)"
        $p2 = AskSecret "Confirm password"
        if ($NonInteractive) { break }
        if ($p1 -ne $p2) { Warn "Passwords do not match."; continue }
        if ($p1.Length -lt 8) { Warn "Too short."; continue }
        $AdminPassword = $p1
    }
    if (-not $AdminPassword -and $NonInteractive) {
        # A silent install (winget, Setup /SILENT) has nobody to type a
        # password. Make no account: the web app asks for the first admin on
        # the first visit from this PC (backend app/api/setup.py).
        $AdminUser = ""
        $DeferAdmin = $true
        Info "No admin password given: the first visit to http://localhost on this PC creates the admin account."
    }
    elseif (-not $AdminPassword -or $AdminPassword.Length -lt 8) { Fail "An admin password of 8+ characters is required." }

    if (-not ($MoviesDir -or $TvDir -or $MusicDir -or $MusicVideosDir) -and -not $NonInteractive) {
        Info "Point F7FIVE0 at your media folders. Leave any blank to skip it."
        Info "For more than one folder per library, separate them with ;  (D:\Movies; \\nas\media\Movies)"
        $MoviesDir = Ask "Movies folder(s)" ""
        $TvDir = Ask "TV shows folder(s)" ""
        $MusicDir = Ask "Music folder(s)" ""
        $MusicVideosDir = Ask "Music videos folder(s)" ""
    }
    $MoviesDir = Join-Folders $MoviesDir
    $TvDir = Join-Folders $TvDir
    $MusicDir = Join-Folders $MusicDir
    $MusicVideosDir = Join-Folders $MusicVideosDir
    if (-not $WebPort) { $WebPort = [int](Ask "Web port" "3001") }
    if (-not $OpenFirewall) { $OpenFirewall = if (AskYesNo "Allow phones, TVs, and other PCs on your home network to connect?" $true) { "1" } else { "0" } }
    $allFolders = @()
    foreach ($v in @($MoviesDir, $TvDir, $MusicDir, $MusicVideosDir)) { $allFolders += Split-Folders $v }
    foreach ($d in $allFolders) {
        if (-not (Test-Path -LiteralPath $d)) { Warn "Folder not found right now: $d (it will be scanned once it exists)." }
    }
} else {
    if (-not $WebPort) { $WebPort = Read-EnvPort "WEB_PORT" 3001 }
    if (-not $ApiPort) { $ApiPort = Read-EnvPort "API_PORT" 0; $ApiPortPinned = [bool]$ApiPort }
    if (-not $StreamPort) { $StreamPort = Read-EnvPort "STREAM_PORT" 0; $StreamPortPinned = [bool]$StreamPort }
}
if (-not $WebPort) { $WebPort = 3001 }
if (-not $ApiPort) { $ApiPort = $DefaultApiPort }
if (-not $StreamPort) { $StreamPort = $DefaultStreamPort }
if ($ServiceUser -and -not $ServicePassword) {
    $ServicePassword = AskSecret "Windows password for $ServiceUser (services run as this account)"
    if (-not $ServicePassword) { Fail "A password for $ServiceUser is required to run the services as that account." }
}

# ---------------------------------------------------------------------------
Step "Stopping F7FIVE0 services (if running)"
# ---------------------------------------------------------------------------
foreach ($svc in $ServiceNames) {
    $s = Get-Service -Name $svc -ErrorAction SilentlyContinue
    if ($s -and $s.Status -ne "Stopped") { Info "stop $svc"; Stop-Service -Name $svc -Force -ErrorAction SilentlyContinue }
}

# ---------------------------------------------------------------------------
Step "Checking ports"
# ---------------------------------------------------------------------------
# F7FIVE0's own services are stopped above, so anything still listening on
# these ports belongs to another program (for example another media server).
foreach ($pair in @(@("Web", $WebPort), @("API", $ApiPort), @("Stream", $StreamPort))) {
    if ($pair[1] -lt 1024 -or $pair[1] -gt 65535) { Fail "$($pair[0]) port $($pair[1]) is out of range (1024-65535)." }
}
if (-not $ApiPortPinned) { $ApiPort = Find-FreePort $ApiPort @($WebPort) }
if (-not $StreamPortPinned) { $StreamPort = Find-FreePort $StreamPort @($WebPort, $ApiPort) }
if (($WebPort -eq $ApiPort) -or ($WebPort -eq $StreamPort) -or ($ApiPort -eq $StreamPort)) {
    Fail "Web ($WebPort), API ($ApiPort), and stream ($StreamPort) ports must all be different."
}
foreach ($pair in @(@("Web", $WebPort, "-WebPort"), @("API", $ApiPort, "-ApiPort"), @("Stream", $StreamPort, "-StreamPort"))) {
    $owner = Get-PortOwner $pair[1]
    if ($owner) {
        Fail "$($pair[0]) port $($pair[1]) is already in use by $owner. Stop that program or run setup with a different port, for example $($pair[2]) $([int]$pair[1] + 100)."
    }
}
Ok "ports: web $WebPort, API $ApiPort, stream $StreamPort"

# ---------------------------------------------------------------------------
Step "Installing prerequisites"
# ---------------------------------------------------------------------------
# Python: F7FIVE0's own copy in runtime\python, like Node. It is the official
# NuGet "python" package, a plain zip of a full CPython with venv and pip, so
# nothing is installed for the whole PC and it unpacks in about a second. The
# python.org installer used before took minutes (and once hung for 29 minutes
# under winget). An install from 1.0.24 or older built its venv on a system
# Python; that venv is kept as it is.
$PyHome = Join-Path $RuntimeDir "python"
$PyPrivate = Join-Path $PyHome "python.exe"
$PyVersionFile = Join-Path $PyHome "f7five0-python.version"
$havePyVersion = ""
if (Test-Path $PyVersionFile) { $havePyVersion = "$(Get-Content $PyVersionFile -Raw)".Trim() }
$Py = $null
if ((Test-Path $VenvPy) -and -not (Test-Path $PyPrivate)) {
    Ok "Python: keeping the existing virtual environment"
} else {
    if (-not (Test-Path $PyPrivate) -or $havePyVersion -ne $PythonSpec.Version) {
        $pkg = Join-Path $env:TEMP ("f7five0-python-{0}.nupkg" -f $PythonSpec.Version)
        Get-Payload $PythonSpec $pkg $RedistDir
        # Unpack inside the install folder so the files inherit its rights.
        $stage = Join-Path $RuntimeDir "python.new"
        if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
        Expand-Zip $pkg $stage @("tools")
        $inner = Join-Path $stage ("tools\" + $PythonSpec.InnerFile)
        if (-not (Test-Path $inner)) { Fail "the Python package has no tools\$($PythonSpec.InnerFile)" }
        $sig = Get-AuthenticodeSignature -FilePath $inner
        $subject = if ($sig.SignerCertificate) { $sig.SignerCertificate.Subject } else { "" }
        if ($sig.Status -ne "Valid" -or $subject -notlike "*$($PythonSpec.InnerPublisher)*") {
            Remove-Item -Recurse -Force $stage -ErrorAction SilentlyContinue
            Fail "python.exe in the Python package is not signed by $($PythonSpec.InnerPublisher) (status '$($sig.Status)', subject '$subject')."
        }
        if (Test-Path $PyHome) { Remove-Item -Recurse -Force $PyHome }
        Move-Item (Join-Path $stage "tools") $PyHome
        Remove-Item -Recurse -Force $stage, $pkg -ErrorAction SilentlyContinue
        & icacls $PyHome /reset /T /C /Q | Out-Null
        Set-Content -Path $PyVersionFile -Value $PythonSpec.Version -Encoding ASCII
    }
    $Py = $PyPrivate
    Ok "Python $($PythonSpec.Version): $Py"
}

# Node.js: private copy under runtime\ so it never clashes with a system Node.
$NodeDir = Join-Path $RuntimeDir "node"
$Node = Join-Path $NodeDir "node.exe"
$nodeOk = (Test-Path $Node) -and ((& $Node --version) -eq "v$NodeVersion")
if (-not $nodeOk) {
    $zip = Join-Path $env:TEMP "f7five0-node.zip"
    Get-Payload $NodeSpec $zip $RedistDir
    $unz = Join-Path $env:TEMP "f7five0-node"
    if (Test-Path $unz) { Remove-Item -Recurse -Force $unz }
    Expand-Zip $zip $unz
    if (Test-Path $NodeDir) { Remove-Item -Recurse -Force $NodeDir }
    Move-Item (Get-ChildItem $unz | Select-Object -First 1).FullName $NodeDir
    # Move-Item keeps the ACL the folder had in %TEMP% (the admin's profile:
    # only that admin, SYSTEM and Administrators). "Securing the install
    # folder" already ran, so put the folder back on the install folder's
    # inherited rights; otherwise a -ServiceUser account can't run node.exe
    # and F7FIVE0-Web fails to start (hand test I-14).
    & icacls $NodeDir /reset /T /C /Q | Out-Null
    if ($LASTEXITCODE -ne 0) { Fail "could not set permissions on $NodeDir (icacls $LASTEXITCODE)" }
    Remove-Item -Force $zip
}
Ok "Node.js: $Node"

# ffmpeg + ffprobe into bin\.
$Ffmpeg = Join-Path $BinDir "ffmpeg.exe"
$Ffprobe = Join-Path $BinDir "ffprobe.exe"
# bin\ffmpeg.version holds the pinned version that was copied in. An upgrade
# that pins a different ffmpeg replaces the old binaries (before 1.0.19 an
# existing ffmpeg.exe was kept forever).
$FfmpegVersionFile = Join-Path $BinDir "ffmpeg.version"
$haveFfmpegVersion = ""
if (Test-Path $FfmpegVersionFile) { $haveFfmpegVersion = "$(Get-Content $FfmpegVersionFile -Raw)".Trim() }
if (-not ((Test-Path $Ffmpeg) -and (Test-Path $Ffprobe)) -or $haveFfmpegVersion -ne $FfmpegSpec.Version) {
    if ($haveFfmpegVersion -ne $FfmpegSpec.Version -and (Test-Path $Ffmpeg)) {
        Info "replacing ffmpeg $(if ($haveFfmpegVersion) { $haveFfmpegVersion } else { '(unknown version)' }) with the pinned $($FfmpegSpec.Version)"
    }
    $zip = Join-Path $env:TEMP "f7five0-ffmpeg.zip"
    Get-Payload $FfmpegSpec $zip $RedistDir
    $unz = Join-Path $env:TEMP "f7five0-ffmpeg"
    if (Test-Path $unz) { Remove-Item -Recurse -Force $unz }
    Expand-Zip $zip $unz
    $bin = Get-ChildItem -Path $unz -Recurse -Filter ffmpeg.exe | Select-Object -First 1
    Copy-Item $bin.FullName $Ffmpeg -Force
    Copy-Item (Join-Path $bin.DirectoryName "ffprobe.exe") $Ffprobe -Force
    Remove-Item -Recurse -Force $unz, $zip
    Set-Content -Path $FfmpegVersionFile -Value $FfmpegSpec.Version -Encoding ASCII
}
Ok "ffmpeg: $Ffmpeg"

# NVENC: an NVIDIA card is not enough. The pinned ffmpeg needs a driver new
# enough for its NVENC SDK (ffmpeg 9.x wants driver 610+, which GeForce
# 10-series cards never get), so run one tiny encode through the transcode
# path and turn NVENC on only when it works. The services test it again at
# start (backend/app/services/nvenc_check.py), so an upgrade that keeps
# NVENC_ENABLED=true still falls back to the CPU on its own.
$NvencOk = $false
if ($HasNvidia) {
    $NvencOk = Test-NvencEncode $Ffmpeg
    if ($NvencOk) { Ok "NVENC test encode worked: hardware transcoding on." }
    else { Warn "NVENC test encode failed (often the NVIDIA driver is older than this ffmpeg needs): software transcoding. Details in the install log." }
}

# NSSM into bin\. The pinned zip, not winget: Setup itself may be running under
# `winget install`, and winget runs one install at a time (a nested winget
# waits forever). An nssm.exe already on PATH is reused.
$Nssm = Join-Path $BinDir "nssm.exe"
if (-not (Test-Path $Nssm)) {
    $found = Get-Command nssm -ErrorAction SilentlyContinue
    if ($found) {
        Copy-Item $found.Source $Nssm -Force
    } else {
        $zip = Join-Path $env:TEMP "f7five0-nssm.zip"
        Get-Payload $NssmSpec $zip $RedistDir
        $unz = Join-Path $env:TEMP "f7five0-nssm"
        if (Test-Path $unz) { Remove-Item -Recurse -Force $unz }
        Expand-Zip $zip $unz
        $src = Get-ChildItem -Path $unz -Recurse -Filter nssm.exe | Where-Object { $_.DirectoryName -match '\\win64$' } | Select-Object -First 1
        if (-not $src) { Fail "the NSSM download has no win64\nssm.exe. Download nssm.exe (64-bit) from nssm.cc into $BinDir and run Setup again." }
        Copy-Item $src.FullName $Nssm -Force
        Remove-Item -Recurse -Force $unz, $zip
    }
}
Ok "NSSM: $Nssm"

# PostgreSQL: F7FIVE0's own. Binaries in runtime\pgsql (from the pinned
# EnterpriseDB binaries zip, only bin, lib and share), the cluster in
# data\pgdata, the Windows service F7FIVE0-Postgres listening on 127.0.0.1.
# This replaced running the EnterpriseDB installer, which took 15 to 30 minutes
# and asked for the password of any PostgreSQL already on the PC. An upgrade of
# an install that uses a system PostgreSQL (1.0.24 and older) keeps it. The
# decisions are Get-PgPlan in common.ps1 (tests\fast-install.Tests.ps1).
$PgService = "F7FIVE0-Postgres"
$PgHome = Join-Path $RuntimeDir "pgsql"
$PgBinDir = Join-Path $PgHome "bin"
$PgData = Join-Path $DataDir "pgdata"
$PgVersionFile = Join-Path $PgHome "f7five0-pgsql.version"
$pgNote = Join-Path $DataDir "postgres-superuser.txt"
$havePgVersion = ""
if (Test-Path $PgVersionFile) { $havePgVersion = "$(Get-Content $PgVersionFile -Raw)".Trim() }
$pgPlan = Get-PgPlan $IsUpgrade (Test-Path (Join-Path $PgData "PG_VERSION")) (Test-Path (Join-Path $PgBinDir "postgres.exe")) $havePgVersion $PostgresSpec.Version ([bool](Get-Service -Name $PgService -ErrorAction SilentlyContinue))
$Psql = $null
$PgPort = 5432
$PgPrivate = ($pgPlan.Mode -eq "private")
# Native tools (initdb, pg_ctl, the VC++ installer) write to stderr; run them
# with "Continue" and judge them by exit code (see Invoke-VenvPy below).
function Invoke-Native([string]$exe, [string[]]$argv) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $out = & $exe @argv 2>&1 | ForEach-Object { "$_" }
        $script:NativeExit = $LASTEXITCODE
        return $out
    } finally { $ErrorActionPreference = $prev }
}
if (-not $PgPrivate) {
    Ok "PostgreSQL: keeping the one this install already uses"
} else {
    # The wizard no longer asks for a PostgreSQL password: this cluster is
    # F7FIVE0's own, and its password is the one saved in postgres-superuser.txt.
    $PgSuperPassword = ""

    # 1. The Visual C++ runtime the PostgreSQL binaries load.
    $vc = Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\X64" -ErrorAction SilentlyContinue
    if (Test-VcRuntimeNeeded "$($vc.Installed)" "$($vc.Version)" $VcRedistSpec.MinVersion) {
        $vcExe = Join-Path $env:TEMP ("f7five0-vc_redist-{0}.x64.exe" -f $VcRedistSpec.Version)
        # The one download Setup still makes on a normal install, and only when the runtime
        # is missing: Microsoft's own redistributable, fetched from Microsoft.
        try { Download $VcRedistSpec.Url $vcExe $VcRedistSpec.Sha256 $VcRedistSpec.Publisher }
        catch { Fail "The Microsoft Visual C++ runtime is missing on this PC and could not be downloaded ($($_.Exception.Message)). Connect to the internet, or install 'Visual C++ Redistributable for Visual Studio 2015-2022 (x64)' from microsoft.com, then run Setup again." }
        Info "installing the Microsoft Visual C++ runtime that PostgreSQL needs"
        $vcProc = Start-Process -FilePath $vcExe -ArgumentList "/install /quiet /norestart" -Wait -PassThru -WindowStyle Hidden
        $vcRc = $vcProc.ExitCode
        Remove-Item -Force $vcExe -ErrorAction SilentlyContinue
        $vc = Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\X64" -ErrorAction SilentlyContinue
        if (Test-VcRuntimeNeeded "$($vc.Installed)" "$($vc.Version)" $VcRedistSpec.MinVersion) {
            Fail "The Microsoft Visual C++ runtime did not install (exit $vcRc). Install the latest 'Visual C++ Redistributable for Visual Studio 2015-2022 (x64)' from microsoft.com, then run Setup again."
        }
        # 3010: installed, Windows wants a restart at some point. PostgreSQL runs without it.
        Ok ("Visual C++ runtime {0}" -f "$($vc.Version)".TrimStart("v"))
    }

    # 2. The binaries. An upgrade that pins a new PostgreSQL 16 build replaces
    #    them with the service stopped; the cluster in data\pgdata is untouched.
    if ($pgPlan.Extract) {
        $pgSvc = Get-Service -Name $PgService -ErrorAction SilentlyContinue
        if ($pgSvc -and $pgSvc.Status -ne "Stopped") { Info "stop $PgService"; Stop-Service -Name $PgService -Force }
        $zip = Join-Path $env:TEMP ("f7five0-postgresql-{0}.zip" -f $PostgresSpec.Version)
        Get-Payload $PostgresSpec $zip $RedistDir $PgBundleSha256
        $stage = Join-Path $RuntimeDir "pgsql.new"
        if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
        Expand-Zip $zip $stage @($PostgresSpec.BundleMembers)
        if (-not (Test-Path (Join-Path $stage "pgsql\bin\postgres.exe"))) { Fail "the PostgreSQL download has no pgsql\bin\postgres.exe" }
        if (Test-Path $PgHome) { Remove-Item -Recurse -Force $PgHome }
        Move-Item (Join-Path $stage "pgsql") $PgHome
        Remove-Item -Recurse -Force $stage, $zip -ErrorAction SilentlyContinue
        & icacls $PgHome /reset /T /C /Q | Out-Null
        Set-Content -Path $PgVersionFile -Value $PostgresSpec.Version -Encoding ASCII
        Info "PostgreSQL $($PostgresSpec.Version) unpacked into $PgHome"
    }
    $Psql = Join-Path $PgBinDir "psql.exe"

    # 3. The cluster. A new one takes port 5432, or the next free one when
    #    another PostgreSQL (or anything else) already listens there. An
    #    existing one keeps the port in its postgresql.conf.
    if ($pgPlan.Init) {
        $PgPort = Find-FreePort 5432 @($WebPort, $ApiPort, $StreamPort)
        # Reuse the password a first install that stopped partway saved; save a
        # new one BEFORE initdb, so it is never lost.
        if (Test-Path $pgNote) { $PgSuperPassword = (Get-Content $pgNote | Select-Object -Last 1).Trim() }
        if (-not $PgSuperPassword) { $PgSuperPassword = New-Secret 24 }
        Set-Content -Path $pgNote -Value "PostgreSQL superuser 'postgres' password (F7FIVE0's own database, created by F7FIVE0 setup):`r`n$PgSuperPassword" -Encoding ASCII
        Set-PrivateAcl $pgNote
        if (Test-Path $PgData) {
            # A folder with no PG_VERSION is what a failed initdb leaves. Keep it aside.
            $aside = Move-PgDataAside $PgData (Get-Date -Format "yyyyMMdd-HHmmss")
            Warn "an unfinished database folder was left by an earlier Setup; moved it to $aside"
        }
        New-Item -ItemType Directory -Path $PgData | Out-Null
        # The service runs as NETWORK SERVICE, so it gets Modify. initdb runs as
        # this admin but drops the Administrators group from its own token, so
        # this account gets Full Control for the run and loses it after.
        $me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        $pgGrants = @("*S-1-5-32-544:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F", "*S-1-5-20:(OI)(CI)M")
        if ($me -ne "S-1-5-18") { $pgGrants += "*${me}:(OI)(CI)F" }
        & icacls $PgData /inheritance:r /grant:r @pgGrants /C /Q | Out-Null
        if ($LASTEXITCODE -ne 0) { Fail "could not set permissions on $PgData (icacls $LASTEXITCODE)" }
        $pwFile = Join-Path $env:TEMP ("f7five0-pgpw-{0}.txt" -f [guid]::NewGuid().ToString("N"))
        try {
            [IO.File]::WriteAllText($pwFile, $PgSuperPassword, (New-Object Text.ASCIIEncoding))
            Info "creating the database cluster in $PgData"
            $initOut = Invoke-Native (Join-Path $PgBinDir "initdb.exe") @("-D", $PgData, "-U", "postgres", "-E", "UTF8", "-A", "scram-sha-256", "--pwfile=$pwFile")
            $initRc = $script:NativeExit
        } finally { Remove-Item -Force $pwFile -ErrorAction SilentlyContinue }
        if ($initRc -ne 0) {
            $initOut | Select-Object -Last 20 | ForEach-Object { Info $_ }
            Fail "initdb failed ($initRc). Its output is above and in the install log."
        }
        if ($me -ne "S-1-5-18") { & icacls $PgData /remove:g "*$me" /C /Q | Out-Null }
        $conf = @(
            "",
            "# F7FIVE0 (written by Setup)",
            "listen_addresses = '127.0.0.1'",
            "port = $PgPort",
            "logging_collector = on",
            "log_directory = 'log'",
            "log_filename = 'postgresql-%a.log'",
            "log_truncate_on_rotation = on",
            "log_rotation_age = 1d",
            "log_rotation_size = 0"
        )
        Add-Content -Path (Join-Path $PgData "postgresql.conf") -Value $conf -Encoding ASCII
        Ok "database cluster created (port $PgPort)"
    } else {
        $portLine = Select-String -Path (Join-Path $PgData "postgresql.conf") -Pattern '^\s*port\s*=\s*(\d+)' -ErrorAction SilentlyContinue | Select-Object -Last 1
        if ($portLine) { $PgPort = [int]$portLine.Matches[0].Groups[1].Value }
    }

    # 4. The service.
    if ($pgPlan.Register) {
        $regOut = Invoke-Native (Join-Path $PgBinDir "pg_ctl.exe") @("register", "-N", $PgService, "-U", "NT AUTHORITY\NetworkService", "-D", $PgData, "-S", "auto")
        if ($script:NativeExit -ne 0) {
            $regOut | ForEach-Object { Info $_ }
            Fail "could not register the $PgService service (pg_ctl register $($script:NativeExit))"
        }
        & sc.exe description $PgService "F7FIVE0 database (PostgreSQL $($PostgresSpec.Version), 127.0.0.1:$PgPort)" | Out-Null
        Info "service $PgService registered"
    }
    $pgSvc = Get-Service -Name $PgService
    if ($pgSvc.Status -ne "Running") {
        Start-Service -Name $PgService -ErrorAction SilentlyContinue
        $pgSvc.WaitForStatus("Running", (New-TimeSpan -Seconds 60))
    }
    $pgSvc.Refresh()
    if ($pgSvc.Status -ne "Running") {
        $pgLog = Get-ChildItem (Join-Path $PgData "log") -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1
        if ($pgLog) { Get-Content $pgLog.FullName -Tail 20 | ForEach-Object { Info $_ } }
        Fail "the $PgService service did not start. The PostgreSQL log is in $(Join-Path $PgData 'log')."
    }
    Ok "PostgreSQL $($PostgresSpec.Version): F7FIVE0's own, on 127.0.0.1:$PgPort"
}

# ---------------------------------------------------------------------------
Step "Copying F7FIVE0 into $InstallDir"
# ---------------------------------------------------------------------------
function Mirror([string]$from, [string]$to, [string[]]$excludeDirs = @()) {
    $xd = @()
    if ($excludeDirs.Count) { $xd = @("/XD") + $excludeDirs }
    & robocopy $from $to /MIR /NFL /NDL /NJH /NJS /NC /NS /NP @xd | Out-Null
    if ($LASTEXITCODE -ge 8) { Fail "copy $from -> $to failed (robocopy $LASTEXITCODE)" }
}
$sameDir = ([IO.Path]::GetFullPath($SourceDir).TrimEnd('\') -ieq $InstallDir.TrimEnd('\'))

# Web bundle: prebuilt in releases; built here when running from a git clone.
$srcWeb = Join-Path $SourceDir "web"
if (-not (Test-Path (Join-Path $srcWeb "server.js"))) {
    $frontend = Join-Path $SourceDir "frontend"
    if (-not (Test-Path (Join-Path $frontend "package.json"))) { Fail "No web bundle found in $SourceDir." }
    Info "building the web app (first run from source takes a few minutes)"
    $npm = Join-Path $NodeDir "npm.cmd"
    $env:Path = "$NodeDir;$env:Path"
    Push-Location $frontend
    try {
        & $npm ci --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { Fail "npm ci failed ($LASTEXITCODE)" }
        & $npm run build
        if ($LASTEXITCODE -ne 0) { Fail "web build failed ($LASTEXITCODE)" }
    } finally { Pop-Location }
    $standalone = Join-Path $frontend ".next\standalone"
    Mirror (Join-Path $frontend ".next\static") (Join-Path $standalone ".next\static")
    Mirror (Join-Path $frontend "public") (Join-Path $standalone "public")
    # The launcher runs instead of server.js; lay it next to server.js.
    Copy-Item (Join-Path $frontend "server-wrapper.js") (Join-Path $standalone "server-wrapper.js") -Force
    $srcWeb = $standalone
}
if (-not $sameDir -or $srcWeb -ne (Join-Path $InstallDir "web")) {
    Mirror $srcWeb $WebDir
}
if (-not $sameDir) {
    Mirror (Join-Path $SourceDir "backend") $BackendDir @(".venv", "__pycache__", ".pytest_cache", "tests")
    Mirror (Join-Path $SourceDir "installer") (Join-Path $InstallDir "installer")
    $srcScripts = Join-Path $SourceDir "scripts"
    if (Test-Path $srcScripts) { Mirror $srcScripts (Join-Path $InstallDir "scripts") }
    foreach ($f in @("alembic.ini", ".env.example", "LICENSE", "README.md", "INSTALL.md", "VERSION")) {
        $s = Join-Path $SourceDir $f
        if (Test-Path $s) { Copy-Item $s (Join-Path $InstallDir $f) -Force }
    }
}
foreach ($d in @("art", "metadata-cache", "transcode-cache", "downloads")) {
    $p = Join-Path $DataDir $d
    if (-not (Test-Path $p)) { New-Item -ItemType Directory -Path $p | Out-Null }
}
Ok "files in place"

# Android app. Releases bundle the phone APK that matches this version in
# android\ (installer\build-dist.ps1). Copy the newest one per ABI into
# data\downloads, where the web app stamps it with this server's addresses on
# every download, and drop the phone APKs it replaces so the server and the
# app it hands out stay on the same version. TV builds are left alone. Never
# fatal: without an APK the server simply does not offer the app.
$AndroidAppVersion = ""
$apkSrc = Join-Path $SourceDir "android"
$apkDest = Join-Path $DataDir "downloads"
$apkPattern = '^F7FIVE0-(\d+\.\d+\.\d+)(-armv7)?\.apk$'
$bundled = @{}
if (Test-Path $apkSrc) {
    foreach ($f in Get-ChildItem $apkSrc -Filter "F7FIVE0-*.apk" -File) {
        if ($f.Name -notmatch $apkPattern) { continue }
        $ver = [version]$matches[1]
        $abiKey = if ($matches[2]) { "armv7" } else { "arm64" }
        if (-not $bundled.ContainsKey($abiKey) -or $ver -gt $bundled[$abiKey].Version) {
            $bundled[$abiKey] = @{ File = $f; Version = $ver }
        }
    }
}
if ($bundled.Count -eq 0) {
    Info "no Android app in this package; the server will not offer one"
} else {
    $keep = @()
    foreach ($abiKey in @($bundled.Keys)) {
        $f = $bundled[$abiKey].File
        $shaFile = "$($f.FullName).sha256"
        try {
            if (-not (Test-Path $shaFile)) { throw "no .sha256 file" }
            $want = ((Get-Content $shaFile -Raw).Trim() -split '\s+')[0].ToLowerInvariant()
            $got = (Get-FileHash $f.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($want -ne $got) { throw "checksum mismatch" }
            $target = Join-Path $apkDest $f.Name
            if ($f.FullName -ne $target) { Copy-Item $f.FullName $target -Force }
            $keep += $f.Name
            if ($abiKey -eq "arm64") { $AndroidAppVersion = "$($bundled[$abiKey].Version)" }
        } catch {
            Warn "Android app $($f.Name) not published: $($_.Exception.Message)"
        }
    }
    if ($keep.Count) {
        foreach ($old in Get-ChildItem $apkDest -Filter "F7FIVE0-*.apk" -File) {
            if ($old.Name -match $apkPattern -and $keep -notcontains $old.Name) {
                Remove-Item $old.FullName -Force -ErrorAction SilentlyContinue
                Info "removed old Android app $($old.Name)"
            }
        }
        Ok "Android app ready: $($keep -join ', ')"
    }
}

# ---------------------------------------------------------------------------
Step "Database"
# ---------------------------------------------------------------------------
$DbPassword = $null
if (-not $IsUpgrade) {
    # Every new install runs F7FIVE0's own PostgreSQL (see Installing
    # prerequisites), whose superuser password Setup saved in
    # postgres-superuser.txt before it ran initdb.
    $saved = $pgNote
    if (-not $PgSuperPassword -and (Test-Path $saved)) { $PgSuperPassword = (Get-Content $saved | Select-Object -Last 1).Trim() }
    if (-not $PgSuperPassword) {
        Fail "The password of F7FIVE0's database ('postgres') is missing: $saved is gone. Delete $PgData (it holds nothing yet on a first install) and run Setup again."
    }
    $env:PGPASSWORD = $PgSuperPassword
    # Windows PowerShell turns native stderr into terminating errors under
    # "Stop", so psql runs with Continue and we check its exit code instead.
    function Psql([string]$sql) {
        $prev = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            $out = & $Psql -h 127.0.0.1 -p $PgPort -U postgres -d postgres -tA -v ON_ERROR_STOP=1 -c $sql 2>&1
            $script:PsqlExit = $LASTEXITCODE
            return ("$out").Trim()
        } finally { $ErrorActionPreference = $prev }
    }
    # A rerun after a first install that stopped once .env was written: keep
    # the database password .env already has (Merge-EnvFile never replaces
    # DATABASE_URL), or the role would get a password .env does not know.
    $DbPassword = Get-DbUrlPassword (Get-EnvValue "DATABASE_URL") $DbUser
    if ($DbPassword) { Info "reusing the database password already in .env" }
    else { $DbPassword = New-Secret 24 }
    $ready = $false
    $lastErr = ""
    for ($i = 0; $i -lt 30; $i++) {
        $lastErr = Psql "SELECT 1"
        if ($script:PsqlExit -eq 0) { $ready = $true; break }
        Start-Sleep -Seconds 2
    }
    if (-not $ready) { Fail "Could not sign in to F7FIVE0's database as 'postgres' on 127.0.0.1:$PgPort ($lastErr). Check that the $PgService service is running. The password Setup uses is the last line of $saved." }
    $verb = if ((Psql "SELECT 1 FROM pg_roles WHERE rolname='$DbUser'") -eq "1") { "ALTER" } else { "CREATE" }
    $r = Psql ("$verb ROLE $DbUser WITH LOGIN PASSWORD '" + $DbPassword.Replace("'", "''") + "';")
    if ($script:PsqlExit -ne 0) { Fail "Could not create the database role: $r" }
    if ((Psql "SELECT 1 FROM pg_database WHERE datname='$DbName'") -ne "1") {
        $r = Psql "CREATE DATABASE $DbName OWNER $DbUser ENCODING 'UTF8' TEMPLATE template0;"
        if ($script:PsqlExit -ne 0) { Fail "Could not create the database: $r" }
    }
    Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue
    Ok "database '$DbName' ready"
} else {
    Ok "keeping the existing database"
}

# ---------------------------------------------------------------------------
Step "Writing configuration (.env)"
# ---------------------------------------------------------------------------
# Existing keys always win, so an upgrade never clobbers your settings
# (Merge-EnvFile in common.ps1; installer\tests\update-verify.ps1 covers it).
$want = [ordered]@{
    "ENVIRONMENT"             = "production"
    "LOG_LEVEL"               = "INFO"
    "DATABASE_URL"            = if ($DbPassword) { "postgresql+psycopg://${DbUser}:$DbPassword@127.0.0.1:${PgPort}/$DbName" } else { "" }
    "JWT_SECRET"              = New-Secret 64
    "STREAM_HMAC_SECRET"      = New-Secret 64
    "FFMPEG_BIN"              = $Ffmpeg
    "FFPROBE_BIN"             = $Ffprobe
    "NVENC_ENABLED"           = if ($NvencOk) { "true" } else { "false" }
    "TRANSCODE_CACHE_DIR"     = Join-Path $DataDir "transcode-cache"
    "ART_ROOT"                = Join-Path $DataDir "art"
    "METADATA_CACHE_ROOT"     = Join-Path $DataDir "metadata-cache"
    "LIBRARY_ROOT_MOVIES"     = $MoviesDir
    "LIBRARY_ROOT_TV"         = $TvDir
    "LIBRARY_ROOT_MUSIC"      = $MusicDir
    "LIBRARY_ROOT_MUSIC_VIDEOS" = $MusicVideosDir
    "TMDB_API_KEY"            = $TmdbKey
    "MUSICBRAINZ_USER_AGENT_EMAIL" = $ContactEmail
    # The wizard's "Check GitHub for updates" box (new installs only; an
    # existing value is kept like every other key).
    "UPDATE_CHECK_ENABLED"    = if ($UpdateCheck -eq "0") { "false" } else { "true" }
    "API_PORT"                = "$ApiPort"
    "STREAM_PORT"             = "$StreamPort"
    "WEB_PORT"                = "$WebPort"
    "F7FIVE0_DOWNLOADS_DIR"   = Join-Path $DataDir "downloads"
    # SEC-P1-1: only the local front door may set forwarding headers. The Next
    # proxy and any tunnel run on this host over loopback, so loopback is the
    # whole trusted set for a normal install. Add a LAN proxy IP/CIDR here only
    # if one actually fronts the services.
    "TRUSTED_PROXIES"         = "127.0.0.1,::1"
    # Shared secret the Caddy front door sends to the Next web app as the
    # X-F7five0-Proxy header so Next forwards the real client-IP headers to the
    # backend only on that trusted path; a direct LAN browser can't spoof an IP.
    # remote-access.ps1 reads this back and writes header_up into the Caddyfile.
    "TRUSTED_PROXY_SECRET"    = New-Secret 48
    # Shared token the Radarr / Sonarr / Lidarr webhooks send (Admin shows it to
    # copy). 32 random bytes as URL-safe text, 43 characters. Made when .env has
    # none or a blank one; an existing value is never replaced.
    "ARR_WEBHOOK_SECRET"      = New-Secret 32
}
# Ports are the exception: the services are registered with the ports chosen
# above, so .env must match them even when they changed on this run.
$portKeys = @{ "API_PORT" = "$ApiPort"; "STREAM_PORT" = "$StreamPort"; "WEB_PORT" = "$WebPort" }
# A new install always points DATABASE_URL at the database it just set up: a
# rerun after a first install that stopped partway may hold one for a
# PostgreSQL an older Setup was installing. An upgrade keeps its own.
if (-not $IsUpgrade -and $want["DATABASE_URL"]) { $portKeys["DATABASE_URL"] = $want["DATABASE_URL"] }
# A blank or CHANGE_ME secret (a .env copied from .env.example before Setup) is
# replaced; a real one is never changed, so sessions and signed links survive.
$added = Merge-EnvFile $EnvFile $want $portKeys @("ARR_WEBHOOK_SECRET", "JWT_SECRET", "STREAM_HMAC_SECRET")
# The services read .env, so their account (when not SYSTEM) gets read access.
# Everything else is removed: a stale entry from an account that once ran the services is
# gone after this call, and the result is read back (a .env others can read stops Setup).
Set-PrivateAcl $EnvFile @($svcSid)
$envProblems = @(Get-PrivateAclProblems $EnvFile @($svcSid))
if ($envProblems.Count -gt 0) { Fail (".env is not private: " + ($envProblems -join "; ")) }
Ok ("{0} ({1} new setting(s))" -f $EnvFile, $added)

# An older Setup refreshed DuckDNS from a hidden PowerShell scheduled task
# (F7FIVE0-DuckDNS) that held the token in its arguments. Defender flags that
# pattern as malware. The API refreshes DuckDNS now, from DUCKDNS_DOMAIN and
# DUCKDNS_TOKEN in .env: move the values over (never over a value already in
# .env), then remove the task. The token is never printed.
try {
    $duckTask = Get-ScheduledTask -TaskName "F7FIVE0-DuckDNS" -ErrorAction SilentlyContinue
    if ($duckTask) {
        $duckArgs = (@($duckTask.Actions) | ForEach-Object { $_.Arguments }) -join " "
        $duck = Get-DuckDnsFromTaskArgs $duckArgs
        if ($duck) {
            if (-not (Get-EnvValue "DUCKDNS_DOMAIN")) { Set-EnvKey "DUCKDNS_DOMAIN" $duck.Domain }
            if (-not (Get-EnvValue "DUCKDNS_TOKEN")) { Set-EnvKey "DUCKDNS_TOKEN" $duck.Token }
            Set-PrivateAcl $EnvFile @($svcSid)
            Ok "DuckDNS settings moved from the old scheduled task into .env"
        } else {
            Warn "Could not read the DuckDNS settings from the old F7FIVE0-DuckDNS task. Set DuckDNS again in Admin > Remote access."
        }
        Unregister-ScheduledTask -TaskName "F7FIVE0-DuckDNS" -Confirm:$false -ErrorAction SilentlyContinue
        Ok "removed the old F7FIVE0-DuckDNS scheduled task (the API refreshes DuckDNS now)"
    }
} catch {
    Warn "Could not move the old DuckDNS task: $($_.Exception.Message)"
}
$secretProblems = @(Get-EnvSecretProblems $EnvFile)
if ($secretProblems.Count -gt 0) {
    Warn ("The signing secrets in .env are weak: " + ($secretProblems -join "; ") + ". The API refuses to start with them in production. Set JWT_SECRET and STREAM_HMAC_SECRET to two different random values of 32 or more characters, then restart the F7FIVE0 services.")
}

# ---------------------------------------------------------------------------
Step "Mapping network drives for Radarr, Sonarr and Lidarr"
# ---------------------------------------------------------------------------
# Radarr, Sonarr and Lidarr often list files on a drive letter (N:\Movies) that
# is mapped only in this Windows login. The F7FIVE0 services run as a system
# account that has no N:, so those files would look missing. Setup runs in your
# login, where N: exists, so it asks each app that has a key in .env for its root
# folders, finds the network path behind each drive letter, and saves the rule
# as PATH_REWRITE_RULES in .env (Admin > Library folders > Path mappings shows it
# and adds its own on top). A network (UNC) folder needs nothing. A letter that is
# not a network drive is left alone. A drive mapped in another Windows login, or an
# *arr app saved only in Admin, is not seen here: add that mapping in Admin.
# Nothing in this step can fail the install; every problem is one line in the log.
# The decisions are in pathmap-logic.ps1 (tested by tests\pathmap-logic.Tests.ps1).
$script:PathMappingsWritten = New-Object System.Collections.Generic.List[string]
try {
    $arrApps = @()
    foreach ($a in @(
        @{ Name = "Radarr"; Key = "RADARR"; Url = "http://127.0.0.1:7878"; Api = "v3" },
        @{ Name = "Sonarr"; Key = "SONARR"; Url = "http://127.0.0.1:8989"; Api = "v3" },
        @{ Name = "Lidarr"; Key = "LIDARR"; Url = "http://127.0.0.1:8686"; Api = "v1" }
    )) {
        $apiKey = Get-EnvValue "$($a.Key)_API_KEY"
        if (-not $apiKey) { continue }
        $arrUrl = Get-EnvValue "$($a.Key)_URL"
        if (-not $arrUrl) { $arrUrl = $a.Url }
        $arrApps += [pscustomobject]@{ Name = $a.Name; Url = $arrUrl.TrimEnd('/'); Key = $apiKey; Api = $a.Api }
    }
    if ($arrApps.Count -eq 0) {
        Ok "no Radarr, Sonarr or Lidarr key in .env; nothing to map here (Admin > Library folders > Path mappings covers the rest)"
    } else {
        $smbSource = { Get-SmbMapping -ErrorAction Stop }
        $netUseSource = {
            $prevEap = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            try { @(& net use) } finally { $ErrorActionPreference = $prevEap }
        }
        $regSource = {
            Get-ChildItem "HKCU:\Network" -ErrorAction Stop | ForEach-Object {
                [pscustomobject]@{ LocalPath = $_.PSChildName; RemotePath = (Get-ItemProperty -LiteralPath $_.PSPath).RemotePath }
            }
        }
        $driveMap = Get-NetworkDriveMap $smbSource $netUseSource $regSource
        $fetchRoots = {
            param($app)
            $resp = Invoke-RestMethod -Uri "$($app.Url)/api/$($app.Api)/rootfolder" -Headers @{ "X-Api-Key" = $app.Key } -TimeoutSec 8
            @($resp | ForEach-Object { $_.path })
        }
        $plan = Invoke-PathMappingStep $arrApps (Get-EnvValue "PATH_REWRITE_RULES") $driveMap $fetchRoots { param($line) Info $line }
        if ($plan.Changed) {
            Set-EnvKey "PATH_REWRITE_RULES" $plan.Rules
            Set-PrivateAcl $EnvFile @($svcSid)
            foreach ($m in $plan.Added) {
                $script:PathMappingsWritten.Add("$($m.Src) -> $($m.Dst)  (for $($m.For))")
            }
            Ok ("saved {0} drive mapping(s) in .env" -f $plan.Added.Count)
        } elseif ($plan.Asked -eq 0) {
            Info "none of the *arr apps answered, so no drive mappings were written"
        } else {
            Ok "no drive mappings needed"
        }
    }
} catch {
    Info "Could not set up drive mappings: $($_.Exception.Message). Add them in Admin > Library folders > Path mappings."
}

# ---------------------------------------------------------------------------
Step "Backend packages"
# ---------------------------------------------------------------------------
# Python tools (pip, alembic, the app CLI) log to stderr. When this script's
# output is redirected (install.ps1 *> log), Windows PowerShell 5.1 turns each
# stderr line into an error record, and with "Stop" the first INFO line ends
# the install. Run them with "Continue" and judge them by exit code only.
function Invoke-VenvPy {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try { & $VenvPy @args } finally { $ErrorActionPreference = $prev }
}
if (-not (Test-Path $VenvPy)) {
    & $Py -m venv (Join-Path $BackendDir ".venv")
    if ($LASTEXITCODE -ne 0) { Fail "could not create the Python virtual environment" }
}
# No `pip install --upgrade pip`: the venv's own pip installs the hashed lock
# fine, and the upgrade was one more download on every install.
# Install the hash-pinned lock (SEC-P0-1): --require-hashes refuses any dist
# whose SHA-256 is not pinned, so a swapped or tampered wheel fails the
# install rather than running with SYSTEM/service authority.
# Setup ships the locked packages as wheels in <install>\wheels (built by
# scripts\build_wheelhouse.py), so a fresh install needs no PyPI access: pip
# runs with --no-index and the same hashes. A missing or unusable wheelhouse
# (a source zip, an older Setup) falls back to the internet install.
# Run pip in its own process with a heartbeat like PostgreSQL's, so a slow
# download never looks like a hang. --timeout/--retries make a dead
# connection end in an error; the hard cap stops anything else that sticks.
# pip's own output goes to logs\pip-install-*.log (shown here on failure).
$pipLock = Join-Path $BackendDir "requirements.lock"
$wheelDir = Join-Path $SourceDir "wheels"
$haveWheels = $false
if (Test-Path -LiteralPath $wheelDir) {
    $haveWheels = $null -ne (Get-ChildItem -LiteralPath $wheelDir -Filter "*.whl" -File -ErrorAction SilentlyContinue | Select-Object -First 1)
}
function Invoke-PipLockInstall([string]$Mode) {
    # $Mode "bundled": no network, wheels from $wheelDir. "online": PyPI.
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $out = Join-Path $LogsDir "pip-install-$stamp-$Mode.log"
    $err = Join-Path $LogsDir "pip-install-$stamp-$Mode.err.log"
    $pipArgs = "-m pip install --disable-pip-version-check --no-input --progress-bar off --require-hashes -r `"$pipLock`""
    if ($Mode -eq "bundled") {
        $pipArgs += " --only-binary=:all: --no-index --find-links `"$wheelDir`""
    } else {
        $pipArgs += " --timeout 60 --retries 5"
    }
    $maxSeconds = 45 * 60
    $start = Get-Date
    $proc = Start-Process -FilePath $VenvPy -ArgumentList $pipArgs -NoNewWindow -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
    $null = $proc.Handle
    $nextBeat = 30
    while (-not $proc.WaitForExit(1000)) {
        $elapsed = [int]((Get-Date) - $start).TotalSeconds
        if ($elapsed -ge $maxSeconds) {
            try { $proc.Kill() } catch { }
            Fail "Python packages did not finish installing in $([int]($maxSeconds / 60)) minutes. Check the internet connection, then run Setup again. pip's output is in $out."
        }
        if ($elapsed -ge $nextBeat) {
            Info ("still installing Python packages ({0}:{1:00} elapsed)" -f [int][math]::Floor($elapsed / 60), ($elapsed % 60))
            $nextBeat += 30
        }
    }
    return [pscustomobject]@{ Rc = $proc.ExitCode; Out = $out; Err = $err }
}
$pipRes = $null
if ($haveWheels) {
    Info "installing the Python packages from the copy bundled with Setup (no download)"
    $pipRes = Invoke-PipLockInstall "bundled"
    if ($pipRes.Rc -ne 0) {
        Warn "BUNDLED PACKAGE FAILURE - HASH MISMATCH POSSIBLE: check $($pipRes.Out) and $($pipRes.Err) before the online fallback; a hash mismatch means the supplied package is not trusted."
        Warn "The bundled Python packages did not install (pip exit $($pipRes.Rc)). Trying the hash-pinned internet install instead."
        $pipRes = $null
    }
}
if (-not $haveWheels) {
    Warn "Bundled Python packages are missing; no local wheel hashes were checked (HASH MISMATCH cannot be ruled out). Using the hash-pinned internet install."
}
if (-not $pipRes) { $pipRes = Invoke-PipLockInstall "online" }
$pipRc = $pipRes.Rc
if ($pipRc -ne 0) {
    foreach ($f in @($pipRes.Err, $pipRes.Out)) {
        if ((Test-Path $f) -and (Get-Item $f).Length -gt 0) {
            Warn "pip output ($f), last lines:"
            Get-Content $f -Tail 25 | ForEach-Object { Info $_ }
        }
    }
    Fail "pip install failed ($pipRc). Full output: $($pipRes.Out)"
}
# Compile now: a -ServiceUser account can't write __pycache__ in backend\.
Invoke-VenvPy -m compileall -q (Join-Path $BackendDir "app") | Out-Null
Ok "Python packages installed"

# ---------------------------------------------------------------------------
Step "Database migrations"
# ---------------------------------------------------------------------------
$env:PYTHONPATH = $BackendDir
Push-Location $InstallDir
try {
    Invoke-VenvPy -m alembic -c (Join-Path $InstallDir "alembic.ini") upgrade head
    if ($LASTEXITCODE -ne 0) { Fail "alembic upgrade failed ($LASTEXITCODE)" }
} finally { Pop-Location }
Ok "schema up to date"

if (-not $IsUpgrade -and $AdminUser) {
    Step "Creating admin account '$AdminUser'"
    $env:F7FIVE0_ADMIN_PASSWORD = $AdminPassword
    Push-Location $BackendDir
    try {
        Invoke-VenvPy -m app.cli create-admin --username $AdminUser --name $AdminUser
        $rc = $LASTEXITCODE
    } finally {
        Pop-Location
        Remove-Item Env:\F7FIVE0_ADMIN_PASSWORD -ErrorAction SilentlyContinue
    }
    if ($rc -eq 1) { Warn "user '$AdminUser' already exists; keeping it." }
    elseif ($rc -ne 0) { Fail "could not create the admin account ($rc)" }
    else { Ok "admin created" }
}

# ---------------------------------------------------------------------------
Step "Windows services"
# ---------------------------------------------------------------------------
$pyEnv = @("PYTHONPATH=$BackendDir", "PYTHONUNBUFFERED=1", "PYTHONIOENCODING=utf-8")
Install-Svc "F7FIVE0-API" $VenvPy "-m uvicorn app.main:app --host 127.0.0.1 --port $ApiPort --proxy-headers" $BackendDir $pyEnv "F7FIVE0 API"
# Single worker on purpose: the transcoder session registry is in-process.
Install-Svc "F7FIVE0-Stream" $VenvPy "-m uvicorn app.stream:app --host 127.0.0.1 --port $StreamPort --workers 1 --proxy-headers" $BackendDir $pyEnv "F7FIVE0 stream gateway"
# With F7FIVE0's own PostgreSQL, the API and the stream gateway start after it
# at boot (NSSM would also retry every 5 s, but this keeps the first start clean).
if ($PgPrivate) {
    foreach ($svc in @("F7FIVE0-API", "F7FIVE0-Stream")) {
        $prev = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        & $Nssm set $svc DependOnService $PgService *> $null
        $ErrorActionPreference = $prev
    }
}
# Listen on the network only when LAN access was chosen (or chosen on an
# earlier install). Tunnel-only installs stay on loopback.
$lanRule = Get-NetFirewallRule -DisplayName "F7FIVE0 web" -ErrorAction SilentlyContinue
$bind = if ($OpenFirewall -eq "1" -or $lanRule) { "0.0.0.0" } else { "127.0.0.1" }
# The Next proxy needs the trusted-proxy secret so it can tell front-door
# traffic (Caddy sends it as X-F7five0-Proxy) from a direct LAN browser and
# forward client-IP headers only on the trusted path. Read the effective value
# from .env (an existing one wins over the freshly generated one above).
# The launcher (server-wrapper.js) reads PUBLIC_URL / HOME_URL /
# APP_ALLOWED_HOSTS from this .env at start so the web origin helper
# (lib/origin.ts) keeps redirects and the CSRF self-origin on the configured
# public host instead of falling back to 127.0.0.1. Point it at the install-root
# .env; remote-access.ps1 rewrites PUBLIC_URL there and restarts F7FIVE0-Web, so
# a new address is picked up on the restart with no service-env change.
$webEnv = @(
    "NODE_ENV=production", "PORT=$WebPort", "HOSTNAME=$bind",
    "API_ORIGIN=http://127.0.0.1:$ApiPort", "STREAM_ORIGIN=http://127.0.0.1:$StreamPort",
    "F7FIVE0_DOWNLOADS_DIR=$(Join-Path $DataDir 'downloads')",
    "F7FIVE0_ENV_FILE=$EnvFile",
    "TRUSTED_PROXY_SECRET=$(Get-EnvValue 'TRUSTED_PROXY_SECRET')",
    "NEXT_TELEMETRY_DISABLED=1"
)
# Run the launcher (server-wrapper.js), never server.js directly. The launcher
# stamps the real socket peer as x-f7five0-peer and sets F7FIVE0_LAUNCHER so the
# Next proxy can record the real client IP (criterion 4); it ships next to
# server.js via build-dist.ps1. Install-Svc removes and re-registers the service,
# so re-running Setup upgrades an existing install onto the launcher.
$webLauncher = Join-Path $WebDir 'server-wrapper.js'
if (-not (Test-Path $webLauncher)) { Fail "web launcher missing: $webLauncher" }
Install-Svc "F7FIVE0-Web" $Node "`"$webLauncher`"" $WebDir $webEnv "F7FIVE0 web app"

if ($OpenFirewall -eq "1" -or $lanRule) {
    if ($lanRule) {
        # Follow a changed WEB_PORT.
        $lanRule | Get-NetFirewallPortFilter | Set-NetFirewallPortFilter -LocalPort $WebPort
    } else {
        New-NetFirewallRule -DisplayName "F7FIVE0 web" -Direction Inbound -Protocol TCP -LocalPort $WebPort -Action Allow -Profile Private,Domain | Out-Null
    }
    Ok "firewall open on port $WebPort for private (home) networks"
}

# ---------------------------------------------------------------------------
Step "Remote access helper"
# ---------------------------------------------------------------------------
# Admin > Remote access in the web app sets up Tailscale, Cloudflare, or port
# forwarding after install, while the person is at the screen. The API may
# run as a non-admin account, so the privileged steps run in a scheduled task
# (SYSTEM, on demand only) that the API's account is allowed to start. See
# installer\remote-access.ps1.
$RaDir = Join-Path $DataDir "remote-access"
if (-not (Test-Path $RaDir)) { New-Item -ItemType Directory -Path $RaDir | Out-Null }
$raGrants = @("*S-1-5-32-544:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F")
if ($svcSid) { $raGrants += "*${svcSid}:(OI)(CI)M" }
# Requests can carry tokens: only admins, SYSTEM, and the service account.
# /reset first drops a previous service account's entry.
& icacls $RaDir /reset | Out-Null
& icacls $RaDir /inheritance:r /grant:r @raGrants | Out-Null
# The task runs installer\remote-access.ps1 as SYSTEM. The install folder ACL
# (Set-InstallAcl) already limits changes to administrators; this keeps the
# installer folder locked even if someone loosens the folder above it.
& icacls (Join-Path $InstallDir "installer") /inheritance:r /grant:r "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-545:(OI)(CI)RX" | Out-Null
$raScript = Join-Path $InstallDir "installer\remote-access.ps1"
$raAction = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$raScript`" -InstallDir `"$InstallDir`" -FromRequest" -WorkingDirectory $InstallDir
$raPrincipal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$raSettings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 45) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $RemoteAccessTask -Action $raAction -Principal $raPrincipal -Settings $raSettings -Description "Runs F7FIVE0 remote access setup when an admin starts it from the web app." -Force | Out-Null
if ($svcSid) {
    # Read + execute on the task lets that account start it (schtasks /Run).
    $sched = New-Object -ComObject Schedule.Service
    $sched.Connect()
    $raTask = $sched.GetFolder("\").GetTask($RemoteAccessTask)
    $sddl = $raTask.GetSecurityDescriptor(4)   # DACL only
    if ($sddl -notmatch [regex]::Escape($svcSid)) { $raTask.SetSecurityDescriptor("$sddl(A;;GRGX;;;$svcSid)", 0) }
}
Ok "scheduled task $RemoteAccessTask registered (used by Admin > Remote access)"

# ---------------------------------------------------------------------------
Step "Updater"
# ---------------------------------------------------------------------------
# Admin > Updates updates the server from a GitHub release or an uploaded
# Setup. The web app verifies the Setup and writes a request; F7FIVE0-Update
# (a scheduled task that runs as SYSTEM, on demand only) runs the updater. The
# task runs a COPY of update.ps1 kept under data\updates\run, because Setup
# replaces the install folder while the updater is still running. See
# installer\update.ps1.
$UpdDir = Join-Path $DataDir "updates"
$UpdRun = Join-Path $UpdDir "run"
foreach ($d in @($UpdDir, (Join-Path $UpdDir "incoming"), (Join-Path $UpdDir "setup"), (Join-Path $UpdDir "backup"), $UpdRun)) {
    if (-not (Test-Path $d)) { New-Item -ItemType Directory -Path $d | Out-Null }
}
# updates\ and incoming\: the web app's account writes the request, the status,
# and the Setup it downloaded. run\ holds the updater itself and backup\ holds
# full database dumps: Administrators and SYSTEM only. setup\ holds the cached
# Setups a rollback runs: Administrators and SYSTEM write, the service account
# may only read.
$upGrants = @("*S-1-5-32-544:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F")
if ($svcSid) { $upGrants += "*${svcSid}:(OI)(CI)M" }
& icacls $UpdDir /reset | Out-Null
& icacls $UpdDir /inheritance:r /grant:r @upGrants | Out-Null
foreach ($sub in @("run", "backup")) {
    & icacls (Join-Path $UpdDir $sub) /inheritance:r /grant:r "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" | Out-Null
}
$setupGrants = @("*S-1-5-32-544:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F")
if ($svcSid) { $setupGrants += "*${svcSid}:(OI)(CI)RX" }
& icacls (Join-Path $UpdDir "setup") /inheritance:r /grant:r @setupGrants | Out-Null
foreach ($name in @("update.ps1", "common.ps1")) {
    $from = Join-Path $InstallDir "installer\$name"
    if (Test-Path $from) { Copy-Item $from (Join-Path $UpdRun $name) -Force }
    else { Warn "installer\$name is missing from this package; Admin > Updates can't update this server" }
}
$updScript = Join-Path $UpdRun "update.ps1"
$upAction = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$updScript`" -InstallDir `"$InstallDir`" -FromRequest" -WorkingDirectory $UpdRun
$upPrincipal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$upSettings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 2) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$upRunning = @(Get-ScheduledTask -TaskName $UpdateTask -ErrorAction SilentlyContinue | Where-Object { $_.State -eq "Running" })
if ($upRunning.Count) {
    # Setup was started by this very task (an update from Admin). Its
    # registration is the one in use and doesn't change between versions.
    Info "$UpdateTask is running this update; its registration is left as it is"
} else {
    Register-ScheduledTask -TaskName $UpdateTask -Action $upAction -Principal $upPrincipal -Settings $upSettings -Description "Runs F7FIVE0 updates when an admin starts one from the web app." -Force | Out-Null
}
if ($svcSid) {
    # Read + execute on the task lets that account start it (schtasks /Run).
    $sched = New-Object -ComObject Schedule.Service
    $sched.Connect()
    $upTask = $sched.GetFolder("\").GetTask($UpdateTask)
    $upSddl = $upTask.GetSecurityDescriptor(4)   # DACL only
    if ($upSddl -notmatch [regex]::Escape($svcSid)) { $upTask.SetSecurityDescriptor("$upSddl(A;;GRGX;;;$svcSid)", 0) }
}
Ok "scheduled task $UpdateTask registered (used by Admin > Updates)"

# ---------------------------------------------------------------------------
Step "Recording the version"
# ---------------------------------------------------------------------------
# version.json is what the API, Admin > Updates, and the updater's health check
# read. Setup passes appVersion; a release zip carries a VERSION file. Written
# before the services start, so a started API already reports it. Without a
# version (a git checkout) the file is left as it is.
$VersionNow = $AppVersion
if (-not $VersionNow) {
    $versionFile = Join-Path $SourceDir "VERSION"
    if (Test-Path $versionFile) { $VersionNow = (Get-Content $versionFile -Raw).Trim() }
}
if ($VersionNow -and (Test-SemVer $VersionNow)) {
    $VersionNow = $VersionNow.TrimStart("v")
    $record = [ordered]@{ version = $VersionNow; installed_at = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ") }
    [IO.File]::WriteAllText((Join-Path $InstallDir "version.json"), ($record | ConvertTo-Json), (New-Object Text.UTF8Encoding($false)))
    Ok "version $VersionNow recorded"
    # Setup copied itself into data\updates\setup. Keep this version's copy and the previous one.
    Prune-SetupCache (Join-Path $UpdDir "setup") $VersionNow
} elseif ($VersionNow) {
    Warn "'$VersionNow' is not a version number; version.json was not written."
} else {
    Info "no version given; version.json left as it is"
}

# Command-line remote access (advanced and recovery). The Setup wizard
# installs for home use only and never runs this.
$PublicUrl = Get-EnvValue "PUBLIC_URL"
$raMethod = $RemoteAccess
if (-not $raMethod -and $TunnelToken) { $raMethod = "token" }
$RemoteAccessFailed = $false
if ($raMethod -and $raMethod -ne "none") {
    Step "Remote access: $raMethod"
    $raArgs = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $raScript, "-InstallDir", $InstallDir, "-Method", $raMethod, "-NoRestart")
    if ($PublicHost) { $raArgs += @("-PublicHost", $PublicHost) }
    if ($DuckDnsToken) { $raArgs += @("-DuckDnsToken", $DuckDnsToken) }
    if ($TunnelToken) { $raArgs += @("-TunnelToken", $TunnelToken) }
    & powershell.exe @raArgs
    if ($LASTEXITCODE -eq 0) {
        $PublicUrl = Get-EnvValue "PUBLIC_URL"
    } else {
        $RemoteAccessFailed = $true
        Warn "Remote access is not set up. F7FIVE0 still works at home; finish it from Admin > Remote access."
    }
}

# ---------------------------------------------------------------------------
Step "Starting F7FIVE0"
# ---------------------------------------------------------------------------
foreach ($svc in $ServiceNames) { Start-Service -Name $svc }
function Wait-Http([string]$url, [int]$seconds) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 5 -MaximumRedirection 0 -ErrorAction Stop
            if ($r.StatusCode -lt 500) { return $true }
        } catch {
            $resp = $_.Exception.Response
            if ($resp -and [int]$resp.StatusCode -lt 500) { return $true }
        }
        Start-Sleep -Seconds 2
    }
    return $false
}
$apiUp = Wait-Http "http://127.0.0.1:$ApiPort/api/health" 90
$webUp = Wait-Http "http://127.0.0.1:$WebPort/login" 90
if ($apiUp) { Ok "API is up" } else { Warn "API did not answer yet. Check $LogsDir\F7FIVE0-API.err.log" }
if ($webUp) { Ok "web app is up" } else { Warn "web app did not answer yet. Check $LogsDir\F7FIVE0-Web.err.log" }
Close-StepTiming
$script:StepStart = $null
Write-Host ("    (setup took {0} s in all)" -f [int]((Get-Date) - $script:RunStart).TotalSeconds) -ForegroundColor DarkGray

# ---------------------------------------------------------------------------
# Summary (console, and logs\setup-summary.txt for the wizard's last page)
# ---------------------------------------------------------------------------
$lanOn = ($bind -eq "0.0.0.0")
$lan = @(Get-LanIPv4)
$publicNets = @()
if ($lanOn) {
    $publicNets = @(Get-NetConnectionProfile -ErrorAction SilentlyContinue |
        Where-Object { $_.NetworkCategory -eq "Public" } | Select-Object -ExpandProperty Name)
}
$summary = New-Object System.Collections.Generic.List[string]
$attention = New-Object System.Collections.Generic.List[string]
$summary.Add("F7FIVE0 is installed.")
$summary.Add("")
$summary.Add("On this PC:  http://localhost:$WebPort")
if ($lanOn) {
    if ($lan.Count) { $summary.Add("At home:  http://$($lan[0]):$WebPort  (phones, TVs, other computers)") }
    foreach ($n in $publicNets) {
        $attention.Add("Windows treats the network '$n' as Public, so its firewall blocks phones and TVs. Set it to Private: Settings > Network & internet > (your Wi-Fi or Ethernet) > Network profile type > Private.")
    }
} else {
    $summary.Add("Home network access: off. Only this PC can open F7FIVE0.")
    $summary.Add("  To let phones and TVs connect, run in an elevated PowerShell:")
    $summary.Add("  & '$InstallDir\installer\install.ps1' -OpenFirewall 1")
}
if ($PublicUrl) {
    $summary.Add("From anywhere:  $PublicUrl")
} else {
    $summary.Add("Away from home: sign in and go to Admin > Remote access.")
}
if ($AndroidAppVersion) {
    $summary.Add("Android app $($AndroidAppVersion):  sign in on your phone's browser, then Account > Download for Android.")
}
if ($DeferAdmin) {
    $summary.Add("")
    $summary.Add("Next: open http://localhost:$WebPort on this PC to create your admin account.")
    $summary.Add("  It only works from this PC, and only until the first account exists.")
} elseif (-not $IsUpgrade) {
    $summary.Add("")
    $summary.Add("Sign in as '$AdminUser'. Your libraries fill in over the next few minutes.")
}
if ($script:PathMappingsWritten.Count -gt 0) {
    $summary.Add("")
    $summary.Add("Network drives mapped for the services (so Radarr, Sonarr and Lidarr files are found):")
    foreach ($m in $script:PathMappingsWritten) { $summary.Add("  $m") }
}
# A key saved later in Admin > Metadata lives in the database, so .env alone
# can only answer on a fresh install. On a rerun or upgrade ask the backend
# (it reads both). If it cannot answer, .env decides (Resolve-TmdbMissing), so a
# missing key still gets its line rather than the line vanishing.
$tmdbStatus = $null
if ($IsUpgrade) {
    try {
        $env:PYTHONPATH = $BackendDir
        Push-Location $BackendDir
        try {
            $tmdbStatus = @(Invoke-VenvPy -m app.cli tmdb-key-status 2>$null)
            if ($LASTEXITCODE -ne 0) { $tmdbStatus = $null }
        } finally { Pop-Location }
    } catch { $tmdbStatus = $null }
}
$tmdbMissing = Resolve-TmdbMissing $tmdbStatus (Get-EnvValue "TMDB_API_KEY")
if ($tmdbMissing) {
    $summary.Add("")
    $summary.Add("Next: add a free TMDB key for movie and show posters and descriptions.")
    $summary.Add("  Sign in, then Admin > Metadata. It walks you through getting one.")
}
foreach ($w in $script:Warnings) { $attention.Add($w) }
if ($attention.Count) {
    $summary.Add("")
    $summary.Add("Needs attention:")
    foreach ($w in $attention) { $summary.Add("- $w") }
}
Write-Host ""
foreach ($line in $summary) {
    $color = if ($line -like "- *" -or $line -eq "Needs attention:") { "Yellow" } elseif ($line -like "F7FIVE0 is installed*") { "Green" } else { "White" }
    Write-Host "  $line" -ForegroundColor $color
}
Write-Host "  Settings: $EnvFile   Logs: $LogsDir" -ForegroundColor Gray
Write-Host ""
$summaryFile = Join-Path $LogsDir "setup-summary.txt"
try { [IO.File]::WriteAllLines($summaryFile, $summary, (New-Object Text.UTF8Encoding($false))) } catch { }
# Let Users read Setup's own summary without elevation. Service logs stay private.
Grant-SetupLogRead $summaryFile
# Last: this install is complete, so the next Setup is an upgrade (see
# Test-CompletedInstall). A run that stopped before here never writes it.
try { Write-InstallComplete $InstallDir $VersionNow } catch { Warn "could not write $InstallCompleteMarker ($($_.Exception.Message)); the next Setup still sees the services and upgrades" }
# The bundled runtimes (redist\) only fed step 6; drop that copy now the install is complete.
# A rerun after a failed install still finds it; a rerun after this one downloads the pinned files.
try { if (Remove-RedistFolder $RedistDir $InstallDir) { Info "removed the bundled setup files (redist)" } } catch { Warn "could not remove $RedistDir ($($_.Exception.Message)); it can be deleted by hand" }
} catch {
    Write-Host ""
    Write-Host $_.Exception.Message -ForegroundColor Red
    Write-Host "Full log: $LogFile" -ForegroundColor Yellow
    Write-Host "If Windows says access denied, open it from an elevated PowerShell." -ForegroundColor Yellow
    Write-EarlyFailure $_ -Quiet
    try { Stop-Transcript | Out-Null } catch { }
    try { Grant-SetupLogRead $LogFile } catch { }
    exit 1
}
try { Stop-Transcript | Out-Null } catch { }
# Re-grant after the transcript is closed so Users can read the finished log.
try { Grant-SetupLogRead $LogFile } catch { }
try { Grant-SetupLogRead $script:EarlyLog } catch { }
exit 0

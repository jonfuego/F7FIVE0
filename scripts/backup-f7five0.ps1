<#
.SYNOPSIS
  Nightly backup of everything in F7FIVE0 that cannot be regenerated:
  the Postgres database (users, watch progress, overrides, playlists) plus
  the locally-owned art and metadata-cache bytes.

  Media files themselves are NOT backed up: back those up however you
  already do. This covers what only F7FIVE0 knows.

.DESCRIPTION
  Steps:
    1. Read DATABASE_URL from the env file (C:\F7FIVE0\.env). The user and
       password are URL-unescaped; a ?query suffix is not part of the
       database name. The password reaches pg_dump through PGPASSWORD only.
    2. Read BACKUP_DEST from the env file. Fail loudly (and in the log) if it
       is unset, not an absolute path, or the folder does not exist: the
       folder is made admin-only by scripts\Register-F7Backup.ps1, and this
       script never creates a world-readable one.
    3. pg_dump (custom format) to <BACKUP_DEST>\db\f7five0-<stamp>.dump.partial,
       check it with pg_restore -l (table of contents), then rename it to
       f7five0-<stamp>.dump and write f7five0-<stamp>.dump.sha256 next to it.
       A failed or short dump is deleted; no half dump ever looks like a
       real one.
    4. robocopy /MIR the art and metadata-cache directories to
       <BACKUP_DEST>\art and <BACKUP_DEST>\metadata-cache.
    5. Retention: delete dumps (and their .sha256) older than 14 days, but
       always keep the newest 3.
    6. Write <BACKUP_DEST>\backup-status.txt (result, time, last_ok).

  Exit code 0 = everything worked; 1 = anything failed (the log says what).
  The log is logs\f7five0-backup.log next to the scripts folder. It starts
  before any check, so a run that stops early still leaves a line.

  pg_dump and pg_restore are taken from runtime\pgsql\bin or from
  C:\Program Files\PostgreSQL\<n>\bin only. PATH is not searched (this runs
  as SYSTEM).

  Restore the database from a dump with:
    pg_restore --clean --if-exists --no-owner -d <db_url> <file.dump>
  (stop the F7FIVE0 services first; pg_restore --list <file.dump> shows
  the archive contents without restoring).

.NOTES
  Runs unattended via the F7FIVE0-Backup scheduled task, registered by
  scripts\Register-F7Backup.ps1 (as SYSTEM, no stored password).
  ASCII only: Windows PowerShell 5.1 reads a BOM-less file as ANSI.
#>
[CmdletBinding()]
param(
    [string] $EnvFile       = 'C:\F7FIVE0\.env',
    [int]    $RetentionDays = 14,
    [int]    $KeepNewest    = 3,
    [int]    $MinTocLines   = 50,
    [string] $PgRoot        = 'C:\Program Files\PostgreSQL'
)

# Module loading: this script can run elevated or as SYSTEM, and Windows PowerShell 5.1 searches a per-user module
# folder (Documents/WindowsPowerShell/Modules) before System32. Any non-elevated process of that user can write there,
# so a planted module with the name of a cmdlet module would run as admin. Autoloading is therefore switched off and
# the modules this script uses are imported from System32 by full path, before anything else runs.
# Windows PowerShell only: pwsh 7 is not what the task or the go window runs this script with.
if ($PSVersionTable.PSEdition -eq 'Desktop') {
    $PSModuleAutoLoadingPreference = 'None'
    $f7ModDir = [System.IO.Path]::Combine([Environment]::SystemDirectory, 'WindowsPowerShell', 'v1.0', 'Modules')
    foreach ($f7Mod in @('Microsoft.PowerShell.Management', 'Microsoft.PowerShell.Utility', 'Microsoft.PowerShell.Security')) {
        Import-Module -Name ([System.IO.Path]::Combine($f7ModDir, $f7Mod, ($f7Mod + '.psd1'))) -ErrorAction Stop
    }
}

$ErrorActionPreference = 'Stop'
$ProgressPreference    = 'SilentlyContinue'

$RepoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$LogFile  = $null
try {
    $LogDir = Join-Path $RepoRoot 'logs'
    if (-not (Test-Path -LiteralPath $LogDir)) { New-Item -ItemType Directory -Path $LogDir -Force | Out-Null }
    $LogFile = Join-Path $LogDir 'f7five0-backup.log'
} catch { $LogFile = $null }

function Log([string]$msg) {
    $line = '{0}  {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $msg
    Write-Host $line
    if ($LogFile) {
        try { Add-Content -LiteralPath $LogFile -Value $line -Encoding ASCII } catch { }
    }
}

$script:StatusPath = $null
function Write-Status([string]$result, [string]$detail, [string]$dumpName, [string]$hash) {
    if (-not $script:StatusPath) { return }
    try {
        $lastOk = ''
        if (Test-Path -LiteralPath $script:StatusPath) {
            foreach ($l in @(Get-Content -LiteralPath $script:StatusPath)) {
                if ($l -match '^last_ok=(.*)$') { $lastOk = $Matches[1] }
            }
        }
        $now = Get-Date -Format 'yyyy-MM-ddTHH:mm:ss'
        if ($result -eq 'OK') { $lastOk = $now }
        $out = @(('result=' + $result), ('time=' + $now), ('last_ok=' + $lastOk))
        if ($dumpName) { $out += ('dump=' + $dumpName) }
        if ($hash)     { $out += ('sha256=' + $hash) }
        if ($detail)   { $out += ('detail=' + (($detail -replace '[\x00-\x1f]', ' ').Trim())) }
        Set-Content -LiteralPath $script:StatusPath -Value $out -Encoding ASCII
    } catch {
        Log ('WARN could not write the status file: ' + $_.Exception.Message)
    }
}

# One value from the env text. Never logged.
function Get-EnvValue([string]$text, [string]$key) {
    $m = [regex]::Match($text, '(?m)^' + [regex]::Escape($key) + '[ ]*=([^\x0d\x0a]*)')
    if (-not $m.Success) { return '' }
    $v = $m.Groups[1].Value.Trim()
    if ($v.Length -ge 2) {
        $first = $v.Substring(0, 1); $last = $v.Substring($v.Length - 1, 1)
        if (($first -eq '"' -and $last -eq '"') -or ($first -eq "'" -and $last -eq "'")) { $v = $v.Substring(1, $v.Length - 2) }
    }
    return $v
}

# SHA-256 of a file as lowercase hex, straight from .NET. Get-FileHash lives in Microsoft.PowerShell.Utility, which
# Windows PowerShell 5.1 fails to load when the process inherited a PowerShell 7 PSModulePath, so nothing here
# depends on module loading for the hash.
function Get-Sha256Hex([string]$Path) {
    $stream = [System.IO.File]::OpenRead($Path)
    try {
        $sha = [System.Security.Cryptography.SHA256]::Create()
        try { return ([System.BitConverter]::ToString($sha.ComputeHash($stream)) -replace '-', '').ToLower() }
        finally { $sha.Dispose() }
    } finally { $stream.Dispose() }
}

function Get-PgMajor([string]$name) {
    $n = 0
    if ([int]::TryParse(($name -split '\.')[0], [ref]$n)) { return $n }
    return 0
}

# Runs a native program without letting its stderr become a terminating error (Windows PowerShell 5.1 does that
# under $ErrorActionPreference = 'Stop' when stderr is redirected).
function Invoke-Native([string]$exe, [string[]]$argList) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $o = & $exe @argList 2>&1
        $code = $LASTEXITCODE
    } finally { $ErrorActionPreference = $prev }
    return [pscustomobject]@{ Code = $code; Output = @($o | ForEach-Object { [string]$_ }) }
}

$exitCode = 0
$partial  = $null
try {
    Log 'backup start'

    if (-not (Test-Path -LiteralPath $EnvFile)) { throw ('env file not found: ' + $EnvFile) }
    $envText = [string](Get-Content -LiteralPath $EnvFile -Raw)

    # --- DB credentials (values are never logged) ---
    $dbUrl = Get-EnvValue $envText 'DATABASE_URL'
    $urlPattern = '^postgres(?:ql)?(?:\+\w+)?://([^:/@]+)(?::([^@]*))?@([^:/]+)(?::(\d+))?/([^?\s]+)'
    $um = [regex]::Match($dbUrl, $urlPattern)
    if (-not $um.Success) { throw 'could not parse DATABASE_URL from the env file (the value is not shown)' }
    $pgUser = [Uri]::UnescapeDataString($um.Groups[1].Value)
    $pgPass = [Uri]::UnescapeDataString($um.Groups[2].Value)
    $pgHost = $um.Groups[3].Value
    $pgPort = '5432'
    if ($um.Groups[4].Success -and $um.Groups[4].Value) { $pgPort = $um.Groups[4].Value }
    $pgDb   = $um.Groups[5].Value

    # --- BACKUP_DEST ---
    $dest = Get-EnvValue $envText 'BACKUP_DEST'
    if ([string]::IsNullOrWhiteSpace($dest)) {
        throw ('BACKUP_DEST is not set in ' + $EnvFile + '. Run scripts\Register-F7Backup.ps1 from an elevated PowerShell (it sets it and registers the nightly task).')
    }
    if (-not [IO.Path]::IsPathRooted($dest) -or $dest -match '[*?<>|"]' -or $dest -match '(^|[/\x5c])\.\.([/\x5c]|$)') {
        throw 'BACKUP_DEST must be an absolute path without wildcards or .. (the value is not shown)'
    }
    $dest = [IO.Path]::GetFullPath($dest)
    if (-not (Test-Path -LiteralPath $dest -PathType Container)) {
        throw 'the BACKUP_DEST folder does not exist (scripts\Register-F7Backup.ps1 creates it admin-only; this script never makes a new top folder)'
    }
    $script:StatusPath = Join-Path $dest 'backup-status.txt'

    # --- locate pg_dump and pg_restore (no PATH lookup) ---
    $cands = @(Join-Path (Join-Path (Join-Path $RepoRoot 'runtime') 'pgsql') 'bin')
    if (Test-Path -LiteralPath $PgRoot) {
        $cands += @(Get-ChildItem -LiteralPath $PgRoot -Directory -ErrorAction SilentlyContinue |
            Sort-Object { Get-PgMajor $_.Name } -Descending | ForEach-Object { Join-Path $_.FullName 'bin' })
    }
    $pgBin = $null
    foreach ($c in $cands) {
        if ((Test-Path -LiteralPath (Join-Path $c 'pg_dump.exe')) -and (Test-Path -LiteralPath (Join-Path $c 'pg_restore.exe'))) { $pgBin = $c; break }
    }
    if (-not $pgBin) { throw 'pg_dump.exe and pg_restore.exe not found (looked in runtime\pgsql\bin and in the PostgreSQL folder under Program Files; PATH is not searched)' }
    Log ('using PostgreSQL tools in ' + $pgBin)

    $dbDir = Join-Path $dest 'db'
    if (-not (Test-Path -LiteralPath $dbDir)) { New-Item -ItemType Directory -Path $dbDir -Force | Out-Null }

    # --- pg_dump (custom format) to a .partial name ---
    $stamp    = Get-Date -Format 'yyyyMMdd-HHmmss'
    $dumpName = 'f7five0-' + $stamp + '.dump'
    $dumpFile = Join-Path $dbDir $dumpName
    $partial  = $dumpFile + '.partial'
    if ((Test-Path -LiteralPath $dumpFile) -or (Test-Path -LiteralPath $partial)) { throw ('a dump named ' + $dumpName + ' already exists (two runs in the same second?)') }

    $env:PGPASSWORD = $pgPass
    try {
        $r = Invoke-Native (Join-Path $pgBin 'pg_dump.exe') @('--format=custom', '--no-owner', ('--host=' + $pgHost), ('--port=' + $pgPort), ('--username=' + $pgUser), ('--dbname=' + $pgDb), ('--file=' + $partial))
    } finally {
        Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue
    }
    foreach ($l in $r.Output) { if ($l.Trim()) { Log ('  pg_dump: ' + $l) } }
    if ($r.Code -ne 0) { throw ('pg_dump failed (exit ' + $r.Code + ')') }
    if (-not (Test-Path -LiteralPath $partial) -or (Get-Item -LiteralPath $partial).Length -le 0) { throw 'pg_dump wrote no file' }

    # --- verify: table of contents, then hash ---
    $t = Invoke-Native (Join-Path $pgBin 'pg_restore.exe') @('-l', $partial)
    if ($t.Code -ne 0) { throw ('the dump failed the pg_restore -l check (exit ' + $t.Code + ')') }
    $toc = @($t.Output | Where-Object { $_.Trim() }).Count
    if ($toc -lt $MinTocLines) { throw ('the dump table of contents has only ' + $toc + ' lines (need at least ' + $MinTocLines + '); not kept') }
    $hash = Get-Sha256Hex $partial
    Move-Item -LiteralPath $partial -Destination $dumpFile
    $partial = $null
    Set-Content -LiteralPath ($dumpFile + '.sha256') -Value ($hash + '  ' + $dumpName) -Encoding ASCII
    $sizeMB = [math]::Round((Get-Item -LiteralPath $dumpFile).Length / 1MB, 1)
    Log ('pg_dump ok -> ' + $dumpFile + ' (' + $sizeMB + ' MB, ' + $toc + ' TOC lines, sha256 ' + $hash + ')')

    # --- art + metadata-cache mirror ---
    # Sourced from the env file so a drive-letter change is picked up, instead of hardcoded.
    $dataRoot = Join-Path (Split-Path $EnvFile -Parent) 'data'
    $artSrc  = Get-EnvValue $envText 'ART_ROOT'
    if ([string]::IsNullOrWhiteSpace($artSrc)) { $artSrc = Join-Path $dataRoot 'art' }
    $metaSrc = Get-EnvValue $envText 'METADATA_CACHE_ROOT'
    if ([string]::IsNullOrWhiteSpace($metaSrc)) { $metaSrc = Join-Path $dataRoot 'metadata-cache' }

    $robocopyExe = [System.IO.Path]::Combine([Environment]::SystemDirectory, 'robocopy.exe')
    foreach ($pair in @(
        @{ Src = $artSrc;  Dst = (Join-Path $dest 'art') },
        @{ Src = $metaSrc; Dst = (Join-Path $dest 'metadata-cache') }
    )) {
        if (Test-Path -LiteralPath $pair.Src) {
            # /MT parallelizes the copy: the art tree is thousands of small files. /MIR still mirrors deletes.
            & $robocopyExe $pair.Src $pair.Dst /MIR /MT:32 /R:1 /W:1 /NFL /NDL /NJH /NJS /NC /NS /NP | Out-Null
            # robocopy exit codes below 8 are success (0-7 = copied/extra/mismatch, not failure).
            if ($LASTEXITCODE -ge 8) { throw ('robocopy of ' + $pair.Src + ' failed (' + $LASTEXITCODE + ')') }
            Log ('mirrored ' + $pair.Src + ' -> ' + $pair.Dst)
        } else {
            Log ('WARN source missing, skipped: ' + $pair.Src)
        }
    }

    # --- retention: old dumps go with their .sha256, the newest $KeepNewest always stay ---
    $cutoff = (Get-Date).AddDays(-$RetentionDays)
    $dumps  = @(Get-ChildItem -LiteralPath $dbDir -Filter 'f7five0-*.dump' -File | Sort-Object Name -Descending)
    $keep   = @($dumps | Select-Object -First $KeepNewest | ForEach-Object { $_.Name })
    $pruned = 0
    foreach ($d in $dumps) {
        if ($keep -contains $d.Name) { continue }
        if ($d.LastWriteTime -ge $cutoff) { continue }
        Remove-Item -LiteralPath $d.FullName -Force
        $sha = $d.FullName + '.sha256'
        if (Test-Path -LiteralPath $sha) { Remove-Item -LiteralPath $sha -Force }
        $pruned++
    }
    foreach ($p in @(Get-ChildItem -LiteralPath $dbDir -Filter '*.partial' -File -ErrorAction SilentlyContinue)) {
        if ($p.LastWriteTime -lt (Get-Date).AddDays(-1)) { Remove-Item -LiteralPath $p.FullName -Force }
    }
    Log ('retention: pruned ' + $pruned + ' dump(s) older than ' + $RetentionDays + ' days (the newest ' + $KeepNewest + ' are always kept)')

    Write-Status 'OK' '' $dumpName $hash
    Log 'backup complete'
} catch {
    $msg = $_.Exception.Message
    Log ('STOPPED: ' + $msg)
    if ($partial) {
        try { if (Test-Path -LiteralPath $partial) { Remove-Item -LiteralPath $partial -Force } } catch { }
    }
    Write-Status 'FAILED' $msg '' ''
    $exitCode = 1
}

# Report the real result: robocopy exit codes 1-7 must not leak out as the script's exit code, and a failure is 1.
exit $exitCode

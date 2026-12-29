<#
.SYNOPSIS
  One elevated run that makes the F7FIVE0 nightly database backup actually run:
  prints what it finds first, locks the backup folder to administrators, sets
  BACKUP_DEST in the env file when it is unset, registers the F7FIVE0-Backup
  scheduled task as SYSTEM, runs one backup now and checks the result.

.DESCRIPTION
  Run it from an elevated PowerShell, from the installed, admin-only copy
  (C:\F7FIVE0\scripts\Register-F7Backup.ps1), never from a folder a normal
  user can write to: it registers a task that runs backup-f7five0.ps1 as SYSTEM.

  Steps (it stops at the first failure and says which):
    0. Refuse unless elevated. Print the state it found (install version, the
       task, BACKUP_DEST as unset / default / other WITHOUT its value, the
       backup folder, the dumps in it, the log tail). Read-only.
    1. Refuse unless backup-f7five0.ps1 parses and neither it, its folder nor
       the install folder can be changed by a non-admin (SYSTEM would run it).
    2. Create the backup folder (default C:/F7FIVE0-backups) and make it
       SYSTEM + Administrators only. Stray extra entries are removed and named.
       A folder that already exists and is owned by the account running this
       script is refused (nothing changed).
    3. If BACKUP_DEST is unset or empty in the env file, set it to the default
       by rewriting that one line in place (the file keeps its ACL; no other
       byte changes; no value is printed). If it is already the default, leave
       it. If it is something else, stop: this script only manages the default
       local folder. If -LockdownScript is given, run it afterwards.
    4. Register F7FIVE0-Backup: SYSTEM (service account, no stored password),
       highest run level, daily at 03:30, start when available, 2 hour limit,
       do not start a second copy. Read the task back and check each setting.
       Running it again replaces the task (idempotent).
    5. Unless -NoRunNow: run the task once, wait for it, show the new log
       lines, and check the newest dump is <dest>\db\f7five0-<stamp>.dump with
       a matching .sha256 and an OK backup-status.txt (the layout the
       Test-BackupRestore Z2 check reads).
    6. Print ALL DONE or STOPPED: <why>. Everything is also appended to
       <InstallDir>\logs\f7five0-register-backup.log.

  Retention (in backup-f7five0.ps1): dumps older than 14 days go, with their
  .sha256, but the newest 3 always stay.

.NOTES
  ASCII only (Windows PowerShell 5.1). A NAS destination needs a task that
  runs as a user with the share credentials; use register-backup-task.ps1 for
  that, not this script.
#>
[CmdletBinding()]
param(
    [string] $InstallDir     = 'C:\F7FIVE0',
    [string] $DefaultDest    = 'C:/F7FIVE0-backups',
    [string] $TaskName       = 'F7FIVE0-Backup',
    [string] $At             = '03:30',
    [int]    $WaitMinutes    = 60,
    [switch] $NoRunNow,
    [string] $LockdownScript = '',
    [string] $LogFile        = ''
)

# Module loading: this script can run elevated or as SYSTEM, and Windows PowerShell 5.1 searches a per-user module
# folder (Documents/WindowsPowerShell/Modules) before System32. Any non-elevated process of that user can write there,
# so a planted module with the name of a cmdlet module would run as admin. Autoloading is therefore switched off and
# the modules this script uses are imported from System32 by full path, before anything else runs.
# Windows PowerShell only: pwsh 7 is not what the task or the go window runs this script with.
if ($PSVersionTable.PSEdition -eq 'Desktop') {
    $PSModuleAutoLoadingPreference = 'None'
    $f7ModDir = [System.IO.Path]::Combine([Environment]::SystemDirectory, 'WindowsPowerShell', 'v1.0', 'Modules')
    foreach ($f7Mod in @('Microsoft.PowerShell.Management', 'Microsoft.PowerShell.Utility', 'Microsoft.PowerShell.Security', 'ScheduledTasks')) {
        Import-Module -Name ([System.IO.Path]::Combine($f7ModDir, $f7Mod, ($f7Mod + '.psd1'))) -ErrorAction Stop
    }
}

$ErrorActionPreference = 'Stop'
$ProgressPreference    = 'SilentlyContinue'

$script:LogPath = $null
$script:Rc      = 1

function Say([string]$m) {
    Write-Host $m
    if ($script:LogPath) {
        try { Add-Content -LiteralPath $script:LogPath -Value ('{0}  {1}' -f (Get-Date -Format 'HH:mm:ss'), $m) -Encoding ASCII } catch { }
    }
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

# A program from System32 by full path, never found through PATH (this runs elevated).
function Get-System32Exe([string]$Name) {
    return [System.IO.Path]::Combine([Environment]::SystemDirectory, $Name)
}

function Test-IsElevated {
    return ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

# Runs a native program; its stderr never becomes a terminating error (Windows PowerShell 5.1 under 'Stop').
# The child always starts in the System32 folder, whatever folder this process was started in: the go window is a
# pwsh 7 window whose folder holds a PowerShell 7 System.dll, and Add-Type's csc.exe looks in the current folder first
# for the unqualified System.dll it is asked to reference (so the F7Acl compile failed there). $childEnv names
# environment variables to set for this one child (restored after); a $null value removes the variable.
function Invoke-Native([string]$exe, [string[]]$argList, [hashtable]$childEnv = @{}) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $oldDir = [Environment]::CurrentDirectory
    $savedEnv = @{}
    try {
        Push-Location -LiteralPath ([Environment]::SystemDirectory)
        [Environment]::CurrentDirectory = [Environment]::SystemDirectory
        foreach ($k in @($childEnv.Keys)) {
            $savedEnv[$k] = [Environment]::GetEnvironmentVariable($k, 'Process')
            [Environment]::SetEnvironmentVariable($k, $childEnv[$k], 'Process')
        }
        $o = & $exe @argList 2>&1
        $code = $LASTEXITCODE
    } finally {
        foreach ($k in @($savedEnv.Keys)) { [Environment]::SetEnvironmentVariable($k, $savedEnv[$k], 'Process') }
        [Environment]::CurrentDirectory = $oldDir
        Pop-Location
        $ErrorActionPreference = $prev
    }
    return [pscustomobject]@{ Code = $code; Output = @($o | ForEach-Object { [string]$_ }) }
}

# ---------------------------------------------------------------- ACLs

function Get-SidString($identity) {
    try { return $identity.Translate([System.Security.Principal.SecurityIdentifier]).Value } catch { return [string]$identity.Value }
}

# What stops a path from being admin-only: an owner that is not SYSTEM/Administrators/TrustedInstaller (or one of
# -TrustedSids), or an Allow entry with any write-class right for another SID. @() when it is admin-only.
function Get-WriteFindings([string]$Path, [string[]]$TrustedSids = @()) {
    $trusted = @('S-1-5-18', 'S-1-5-32-544', 'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464') + @($TrustedSids)
    # Generic bits (GENERIC_WRITE 0x40000000, GENERIC_ALL 0x10000000) stay unmapped on inherit-only entries; they count too.
    $writeMask = 2 + 4 + 16 + 64 + 256 + 65536 + 262144 + 524288 + 1073741824 + 268435456
    $found = @()
    $acl = Get-Acl -LiteralPath $Path
    $ownerSid = $acl.GetOwner([System.Security.Principal.SecurityIdentifier]).Value
    if ($trusted -notcontains $ownerSid) { $found += ('owner ' + $ownerSid) }
    foreach ($ace in $acl.Access) {
        if ($ace.AccessControlType -ne 'Allow') { continue }
        $sid = Get-SidString $ace.IdentityReference
        if (($trusted -contains $sid) -or $sid -eq 'S-1-3-0') { continue }
        if (([int]$ace.FileSystemRights -band $writeMask) -ne 0) { $found += ('write ' + $sid) }
    }
    return $found
}

# S3: '' when $Path is not owned by the account running this script. A folder that already exists and is owned by that
# account was made, or can still be changed, by something running as that account without elevation: refuse it.
function Get-OwnedByRunnerFinding([string]$Path, [string]$RunnerSid) {
    $acl = Get-Acl -LiteralPath $Path
    $ownerSid = $acl.GetOwner([System.Security.Principal.SecurityIdentifier]).Value
    if ($ownerSid -eq $RunnerSid) { return ('owned by ' + $RunnerSid + ', the account running this script') }
    return ''
}

# A scratch folder for a child that compiles or writes temp files while elevated: it lives under an admin-only parent and
# must itself be admin-only. Made if absent (a new folder gets the Administrators owner when this account would own it,
# like the backup folder); a link, a folder that already exists and is owned by the running account (S3), or anything
# a normal user could write to is refused. Returns the path.
function Get-AdminOnlyWorkDir([string]$Path) {
    $existed = Test-Path -LiteralPath $Path
    if (-not $existed) { [void](New-Item -ItemType Directory -Path $Path -Force) }
    if (([IO.File]::GetAttributes($Path) -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw ('REFUSED: ' + $Path + ' is a reparse point. Nothing was changed.') }
    $me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    if ($existed) {
        $mine = Get-OwnedByRunnerFinding $Path $me
        if ($mine) { throw ('REFUSED: ' + $Path + ' already exists and is ' + $mine + '. Nothing was changed.') }
    }
    $f = @(Get-WriteFindings $Path)
    if (-not $existed -and ($f -contains ('owner ' + $me))) {
        $r = Invoke-Native (Get-System32Exe 'icacls.exe') @($Path, '/setowner', '*S-1-5-32-544')
        if ($r.Code -ne 0) { throw ('could not set the owner of ' + $Path + ' to Administrators (exit ' + $r.Code + ')') }
        $f = @(Get-WriteFindings $Path)
    }
    if ($f.Count -gt 0) { throw ('REFUSED: ' + $Path + ' is not admin-only (' + ($f -join ', ') + '). Nothing was changed.') }
    return $Path
}

function Get-AclSummary([string]$Path) {
    $acl = Get-Acl -LiteralPath $Path
    $ownerSid = $acl.GetOwner([System.Security.Principal.SecurityIdentifier]).Value
    $parts = @()
    foreach ($ace in $acl.Access) { $parts += ((Get-SidString $ace.IdentityReference) + ' ' + $ace.AccessControlType + ' ' + $ace.FileSystemRights) }
    return ('owner ' + $ownerSid + '; inherited entries ' + (@($acl.Access | Where-Object { $_.IsInherited }).Count) + '; ' + ($parts -join ' | '))
}

# Inheritance off; SYSTEM and Administrators (and -AlsoFullSids, for tests) full control; every other entry removed.
# Returns the SIDs it removed.
function Set-AdminOnlyAcl([string]$Path, [string[]]$AlsoFullSids = @()) {
    $keepSids = @('S-1-5-18', 'S-1-5-32-544') + @($AlsoFullSids)
    $a = @($Path, '/inheritance:r')
    foreach ($s in $keepSids) { $a += '/grant:r'; $a += ('*' + $s + ':(OI)(CI)F') }
    $r = Invoke-Native (Get-System32Exe 'icacls.exe') $a
    if ($r.Code -ne 0) { throw ('icacls could not set the ACL on ' + $Path + ' (exit ' + $r.Code + ')') }
    $removed = @()
    $acl = Get-Acl -LiteralPath $Path
    foreach ($ace in $acl.Access) {
        $sid = Get-SidString $ace.IdentityReference
        if (($keepSids -contains $sid) -or $sid -eq 'S-1-3-0') { continue }
        $r2 = Invoke-Native (Get-System32Exe 'icacls.exe') @($Path, '/remove', ('*' + $sid))
        if ($r2.Code -ne 0) { throw ('icacls could not remove ' + $sid + ' from ' + $Path + ' (exit ' + $r2.Code + ')') }
        $removed += $sid
    }
    $acl2 = Get-Acl -LiteralPath $Path
    foreach ($ace in $acl2.Access) {
        $sid = Get-SidString $ace.IdentityReference
        if (($keepSids -notcontains $sid) -and $sid -ne 'S-1-3-0') { throw ('the ACL on ' + $Path + ' still holds ' + $sid + ' after the lock-down') }
    }
    if ($acl2.AreAccessRulesProtected -ne $true) { throw ('the ACL on ' + $Path + ' still inherits from its parent') }
    return $removed
}

# ---------------------------------------------------------------- the env file (byte exact: Latin-1 round trip, only one line changes)

function Get-EnvRegex([string]$Key) {
    return (New-Object System.Text.RegularExpressions.Regex('(?m)^' + [regex]::Escape($Key) + '[ ]*=([^\x0d\x0a]*)'))
}

function Get-UnquotedValue([string]$raw) {
    $v = $raw.Trim()
    if ($v.Length -ge 2) {
        $first = $v.Substring(0, 1); $last = $v.Substring($v.Length - 1, 1)
        if (($first -eq '"' -and $last -eq '"') -or ($first -eq "'" -and $last -eq "'")) { $v = $v.Substring(1, $v.Length - 2) }
    }
    return $v
}

# Count of lines for the key and the first value. The value is for comparing in memory; never print it.
function Get-EnvKeyInfo([string]$Path, [string]$Key) {
    $text = [System.Text.Encoding]::GetEncoding(28591).GetString([IO.File]::ReadAllBytes($Path))
    $ms = (Get-EnvRegex $Key).Matches($text)
    $val = ''
    if ($ms.Count -ge 1) { $val = Get-UnquotedValue $ms[0].Groups[1].Value }
    return [pscustomobject]@{ Count = $ms.Count; Value = $val }
}

# 'kept' (already has a value; file untouched) | 'filled' (empty value replaced in place) | 'added' (line appended).
function Set-EnvKeyIfUnset([string]$Path, [string]$Key, [string]$Value) {
    $enc  = [System.Text.Encoding]::GetEncoding(28591)
    $orig = [IO.File]::ReadAllBytes($Path)
    $text = $enc.GetString($orig)
    $ms = (Get-EnvRegex $Key).Matches($text)
    if ($ms.Count -gt 1) { throw ($Key + ' appears more than once in the env file; fix that by hand first') }
    $nl = "`n"
    if ($text.Contains("`r`n")) { $nl = "`r`n" }
    if ($ms.Count -eq 1) {
        if ((Get-UnquotedValue $ms[0].Groups[1].Value) -ne '') { return 'kept' }
        $new = $text.Substring(0, $ms[0].Index) + $Key + '=' + $Value + $text.Substring($ms[0].Index + $ms[0].Length)
        $result = 'filled'
    } else {
        $new = $text
        if ($new.Length -gt 0 -and -not $new.EndsWith("`n")) { $new += $nl }
        $new += $Key + '=' + $Value + $nl
        $result = 'added'
    }
    $bytes = $enc.GetBytes($new)
    $fs = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try {
        try {
            $fs.Write($bytes, 0, $bytes.Length)
            $fs.SetLength($bytes.Length)
            $fs.Flush()
        } catch {
            try { $fs.Position = 0; $fs.Write($orig, 0, $orig.Length); $fs.SetLength($orig.Length); $fs.Flush() } catch { }
            throw
        }
    } finally { $fs.Dispose() }
    return $result
}

function Test-SamePath([string]$a, [string]$b) {
    $x = [IO.Path]::GetFullPath($a).TrimEnd([char[]]@([char]92, [char]47))
    $y = [IO.Path]::GetFullPath($b).TrimEnd([char[]]@([char]92, [char]47))
    return ($x -ieq $y)
}

# ---------------------------------------------------------------- the dump layout Test-BackupRestore Z2 reads

function Get-NewestDump([string]$Dest) {
    $db = Join-Path $Dest 'db'
    if (-not (Test-Path -LiteralPath $db -PathType Container)) { return $null }
    $files = @(Get-ChildItem -LiteralPath $db -File -Filter '*.dump' | Where-Object { $_.Name -match '^f7five0-\d{8}-\d{6}\.dump$' } | Sort-Object Name)
    if ($files.Count -eq 0) { return $null }
    return $files[$files.Count - 1]
}

# Throws unless <Dest>\db holds a newest f7five0-<yyyyMMdd-HHmmss>.dump that is not empty, is not older than
# -NotBefore, and matches its .sha256. Returns the file.
function Test-DumpLayout([string]$Dest, [datetime]$NotBefore) {
    $f = Get-NewestDump $Dest
    if (-not $f) { throw 'no f7five0-<stamp>.dump in the db folder of the backup folder (Test-BackupRestore reads <BACKUP_DEST>\db\*.dump)' }
    if ($f.Length -le 0) { throw ('the newest dump ' + $f.Name + ' is empty') }
    if ($f.LastWriteTime -lt $NotBefore) { throw ('the newest dump ' + $f.Name + ' is older than this run: the run did not make a new one') }
    $shaFile = $f.FullName + '.sha256'
    if (-not (Test-Path -LiteralPath $shaFile)) { throw ('no ' + $f.Name + '.sha256 next to the newest dump') }
    $line = @(Get-Content -LiteralPath $shaFile | Where-Object { $_.Trim() }) | Select-Object -First 1
    $want = (([string]$line).Trim() -split '\s+')[0].ToLower()
    $have = Get-Sha256Hex $f.FullName
    if ($want -ne $have) { throw ('the SHA-256 of ' + $f.Name + ' does not match its .sha256 file') }
    return $f
}

# ---------------------------------------------------------------- the task

function New-F7BackupTaskParts([string]$ScriptPath, [string]$PsExe, [string]$At) {
    $arg = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + $ScriptPath + '"'
    return [pscustomobject]@{
        Action    = (New-ScheduledTaskAction -Execute $PsExe -Argument $arg)
        Trigger   = (New-ScheduledTaskTrigger -Daily -At $At)
        Settings  = (New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 2) -MultipleInstances IgnoreNew)
        Principal = (New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest)
    }
}

function Get-TaskProblems($task, [string]$ScriptPath, [string]$PsExe) {
    $p = @()
    if ($task.Principal.UserId -notmatch '^(NT AUTHORITY.)?SYSTEM$') { $p += ('runs as ' + $task.Principal.UserId + ', not SYSTEM') }
    if ([string]$task.Principal.LogonType -ne 'ServiceAccount') { $p += ('logon type is ' + $task.Principal.LogonType + ', not ServiceAccount (a stored password would show here as Password)') }
    if ([string]$task.Principal.RunLevel -ne 'Highest') { $p += ('run level is ' + $task.Principal.RunLevel) }
    $act = @($task.Actions)
    if ($act.Count -ne 1) { $p += ('the task has ' + $act.Count + ' actions, not 1') }
    else {
        if ($act[0].Execute -ine $PsExe) { $p += ('the task runs ' + $act[0].Execute + ', not ' + $PsExe) }
        if (([string]$act[0].Arguments).IndexOf($ScriptPath, [StringComparison]::OrdinalIgnoreCase) -lt 0) { $p += 'the task arguments do not name the backup script' }
    }
    if (@($task.Triggers).Count -ne 1) { $p += ('the task has ' + @($task.Triggers).Count + ' triggers, not 1') }
    if ($task.Settings.StartWhenAvailable -ne $true) { $p += 'StartWhenAvailable is off' }
    if ([string]$task.Settings.MultipleInstances -ne 'IgnoreNew') { $p += ('MultipleInstances is ' + $task.Settings.MultipleInstances) }
    return $p
}

function Wait-F7BackupRun([string]$Name, [datetime]$Since, [int]$Minutes) {
    $deadline = (Get-Date).AddMinutes($Minutes)
    $n = 0
    while ($true) {
        Start-Sleep -Seconds 5
        $t = Get-ScheduledTask -TaskName $Name
        $i = Get-ScheduledTaskInfo -TaskName $Name
        if (([string]$t.State -ne 'Running') -and ($i.LastRunTime -ge $Since.AddSeconds(-2))) { return $i }
        if ((Get-Date) -gt $deadline) { throw ('the backup did not finish within ' + $Minutes + ' minutes (the task is still running; look at the backup log)') }
        $n++
        if (($n % 12) -eq 0) { Say ('  still running (' + ($n * 5) + ' s)') }
    }
}

# ---------------------------------------------------------------- state report (step 0)

function Show-Step([string]$label, [scriptblock]$body) {
    try { & $body } catch { Say ($label + ': could not read (' + $_.Exception.Message + ')') }
}

function Show-State([string]$Dir, [string]$Default, [string]$Name) {
    Say '== state found (read-only)'
    Show-Step 'install' {
        $vf = Join-Path $Dir 'version.json'
        if (Test-Path -LiteralPath $vf) { Say ('  install   : ' + $Dir + ', version ' + (Get-Content -LiteralPath $vf -Raw | ConvertFrom-Json).version) }
        else { Say ('  install   : ' + $Dir + ' (no version.json)') }
    }
    Show-Step 'backup script' {
        $sp = Join-Path (Join-Path $Dir 'scripts') 'backup-f7five0.ps1'
        if (Test-Path -LiteralPath $sp) { Say ('  script    : ' + $sp + ', sha256 ' + (Get-Sha256Hex $sp)) }
        else { Say ('  script    : MISSING ' + $sp) }
    }
    Show-Step 'task' {
        $t = Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
        if (-not $t) { Say ('  task      : ' + $Name + ' is not registered') }
        else {
            $i = Get-ScheduledTaskInfo -TaskName $Name
            Say ('  task      : ' + $Name + ' ' + $t.State + ', runs as ' + $t.Principal.UserId + ' (' + $t.Principal.LogonType + ', ' + $t.Principal.RunLevel + ')')
            Say ('  action    : ' + $t.Actions[0].Execute + ' ' + $t.Actions[0].Arguments)
            Say ('  last run  : ' + $i.LastRunTime + ', result ' + $i.LastTaskResult + '; next run ' + $i.NextRunTime)
        }
    }
    $envPath = Join-Path $Dir '.env'
    Show-Step 'env file' {
        if (-not (Test-Path -LiteralPath $envPath)) { Say ('  env file  : MISSING ' + $envPath) }
        else {
            $k = Get-EnvKeyInfo $envPath 'BACKUP_DEST'
            if ($k.Count -eq 0) { Say '  BACKUP_DEST: not in the env file (unset)' }
            elseif ($k.Value -eq '') { Say '  BACKUP_DEST: empty (unset)' }
            elseif (Test-SamePath $k.Value $Default) { Say '  BACKUP_DEST: set to the default folder (value not shown)' }
            else { Say '  BACKUP_DEST: set to something other than the default folder (value not shown)' }
            if ($k.Count -gt 1) { Say ('  BACKUP_DEST: appears ' + $k.Count + ' times') }
        }
    }
    Show-Step 'backup folder' {
        $d = [IO.Path]::GetFullPath($Default)
        if (-not (Test-Path -LiteralPath $d)) { Say ('  folder    : ' + $d + ' does not exist') }
        else {
            Say ('  folder    : ' + $d + ' exists; ' + (Get-AclSummary $d))
            $db = Join-Path $d 'db'
            if (Test-Path -LiteralPath $db) {
                $fs = @(Get-ChildItem -LiteralPath $db -File | Sort-Object Name)
                Say ('  db folder : ' + $fs.Count + ' file(s)')
                foreach ($f in ($fs | Select-Object -Last 8)) { Say ('      ' + $f.Name + '  ' + [math]::Round($f.Length / 1MB, 1) + ' MB  ' + $f.LastWriteTime.ToString('yyyy-MM-dd HH:mm')) }
            } else { Say '  db folder : none' }
            $loose = @(Get-ChildItem -LiteralPath $d -File -Filter '*.dump')
            if ($loose.Count -gt 0) { Say ('  loose dumps in the folder root: ' + (($loose | ForEach-Object { $_.Name }) -join ', ')) }
            $sf = Join-Path $d 'backup-status.txt'
            if (Test-Path -LiteralPath $sf) { foreach ($l in @(Get-Content -LiteralPath $sf)) { Say ('  status    : ' + $l) } }
        }
    }
    Show-Step 'backup log' {
        $lp = Join-Path (Join-Path $Dir 'logs') 'f7five0-backup.log'
        if (-not (Test-Path -LiteralPath $lp)) { Say '  backup log: none yet' }
        else { foreach ($l in @(Get-Content -LiteralPath $lp | Select-Object -Last 4)) { Say ('  backup log: ' + $l) } }
    }
    Show-Step 'postgres tools' {
        $own = Join-Path (Join-Path (Join-Path $Dir 'runtime') 'pgsql') 'bin'
        $pgRoot = Join-Path (Join-Path $env:ProgramFiles 'PostgreSQL') '*'
        $sys = @(Get-ChildItem -Path $pgRoot -Directory -ErrorAction SilentlyContinue | ForEach-Object { Join-Path $_.FullName 'bin' } | Where-Object { Test-Path -LiteralPath (Join-Path $_ 'pg_dump.exe') })
        $ownYes = 'no'
        if (Test-Path -LiteralPath (Join-Path $own 'pg_dump.exe')) { $ownYes = 'yes' }
        Say ('  pg tools  : own runtime ' + $ownYes + '; system PostgreSQL bin folders with pg_dump: ' + $sys.Count)
    }
    Say '== end of state'
}

# ---------------------------------------------------------------- the run

function Invoke-F7BackupRegistration {
    $script:Rc = 1
    try {
        $logDir = Join-Path $InstallDir 'logs'
        if ($LogFile) { $script:LogPath = $LogFile }
        else {
            if (-not (Test-Path -LiteralPath $logDir)) { [void](New-Item -ItemType Directory -Path $logDir -Force) }
            $script:LogPath = Join-Path $logDir 'f7five0-register-backup.log'
        }
        Say ('Register-F7Backup ' + (Get-Date -Format 's') + ' as ' + [Security.Principal.WindowsIdentity]::GetCurrent().Name)

        Show-State $InstallDir $DefaultDest $TaskName

        # 1. what SYSTEM will run must not be changeable by a normal user
        $scriptPath = Join-Path (Join-Path $InstallDir 'scripts') 'backup-f7five0.ps1'
        if (-not (Test-Path -LiteralPath $scriptPath)) { throw ('the backup script is missing: ' + $scriptPath) }
        $tokens = $null; $errs = $null
        [void][System.Management.Automation.Language.Parser]::ParseFile($scriptPath, [ref]$tokens, [ref]$errs)
        if (@($errs).Count -gt 0) { throw ('the backup script does not parse (' + @($errs).Count + ' error(s); first: ' + $errs[0].Message + ')') }
        $guard = @($scriptPath, (Split-Path -Parent $scriptPath), $InstallDir)
        $ownBin = Join-Path (Join-Path (Join-Path $InstallDir 'runtime') 'pgsql') 'bin'
        if (Test-Path -LiteralPath $ownBin) { $guard += $ownBin }
        foreach ($g in $guard) {
            $f = @(Get-WriteFindings $g)
            if ($f.Count -gt 0) { throw ('REFUSED: ' + $g + ' is not admin-only (' + ($f -join ', ') + '); SYSTEM would run code a normal user can change. Nothing was changed.') }
        }
        Say '1. the backup script, its folder and the install folder are admin-only'

        # 2. the backup folder
        $dest = [IO.Path]::GetFullPath($DefaultDest)
        $existed = Test-Path -LiteralPath $dest
        if ($existed) {
            if (([IO.File]::GetAttributes($dest) -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw ('REFUSED: ' + $dest + ' is a reparse point. Nothing was changed.') }
            $mine = Get-OwnedByRunnerFinding $dest ([Security.Principal.WindowsIdentity]::GetCurrent().User.Value)
            if ($mine) { throw ('REFUSED: ' + $dest + ' already exists and is ' + $mine + '; something that is not elevated may still be able to change its ACL. Nothing was changed. Rename the folder as an administrator and run this again.') }
        } else { [void](New-Item -ItemType Directory -Path $dest); Say ('2. created ' + $dest) }
        if (([IO.File]::GetAttributes($dest) -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw ('REFUSED: ' + $dest + ' is a reparse point') }
        $removed = @(Set-AdminOnlyAcl $dest)
        if ($removed.Count -gt 0) { Say ('   removed these entries from the folder ACL: ' + ($removed -join ', ')) }
        $f = @(Get-WriteFindings $dest)
        if ($f -contains ('owner ' + ([Security.Principal.WindowsIdentity]::GetCurrent().User.Value))) {
            $r = Invoke-Native (Get-System32Exe 'icacls.exe') @($dest, '/setowner', '*S-1-5-32-544')
            if ($r.Code -ne 0) { throw ('could not set the owner of ' + $dest + ' to Administrators (exit ' + $r.Code + ')') }
            $f = @(Get-WriteFindings $dest)
        }
        if ($f.Count -gt 0) { throw ('the backup folder is still not admin-only (' + ($f -join ', ') + ')') }
        Say ('2. backup folder is admin-only: ' + (Get-AclSummary $dest))

        # 3. BACKUP_DEST
        $envPath = Join-Path $InstallDir '.env'
        if (-not (Test-Path -LiteralPath $envPath)) { throw ('the env file is missing: ' + $envPath) }
        $k = Get-EnvKeyInfo $envPath 'BACKUP_DEST'
        if ($k.Count -gt 1) { throw 'BACKUP_DEST appears more than once in the env file; fix that by hand first' }
        if ($k.Count -eq 1 -and $k.Value -ne '' -and -not (Test-SamePath $k.Value $DefaultDest)) {
            throw 'BACKUP_DEST is already set to a folder other than the default; this script only manages the default local folder. Nothing was changed in the env file.'
        }
        $res = Set-EnvKeyIfUnset $envPath 'BACKUP_DEST' $DefaultDest
        $k2 = Get-EnvKeyInfo $envPath 'BACKUP_DEST'
        if ($k2.Count -ne 1 -or -not (Test-SamePath $k2.Value $DefaultDest)) { throw 'BACKUP_DEST did not read back as the default after the edit' }
        Say ('3. BACKUP_DEST in the env file: ' + $res + ' (value not shown)')
        $psExe = Join-Path (Join-Path (Join-Path (Join-Path $env:SystemRoot 'System32') 'WindowsPowerShell') 'v1.0') 'powershell.exe'
        if ($LockdownScript) {
            if (-not (Test-Path -LiteralPath $LockdownScript)) { throw ('the lockdown check script is missing: ' + $LockdownScript) }
            # Add-Type in the check compiles C# with csc.exe and loads the result into this elevated run. Its temp files must
            # not sit in the signed-in user's TEMP (a normal process of that user could swap them), so the child gets a
            # TEMP inside the install folder's admin-only logs folder, checked here the same way as the folders above.
            $lockTmp = Get-AdminOnlyWorkDir (Join-Path (Join-Path $InstallDir 'logs') 'lockdown-tmp')
            $lr = Invoke-Native $psExe @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $LockdownScript, '-InstallDir', $InstallDir) @{ TEMP = $lockTmp; TMP = $lockTmp }
            foreach ($l in $lr.Output) { Say ('   lockdown: ' + $l) }
            if ($lr.Code -ne 0) { throw ('Test-EnvLockdown exit ' + $lr.Code) }
            Say '3. Test-EnvLockdown passed'
        } else { Say '3. Test-EnvLockdown was not run (no -LockdownScript given)' }

        # 4. the task
        $parts = New-F7BackupTaskParts $scriptPath $psExe $At
        [void](Register-ScheduledTask -TaskName $TaskName -Action $parts.Action -Trigger $parts.Trigger -Settings $parts.Settings -Principal $parts.Principal -Description 'Nightly F7FIVE0 pg_dump plus art and metadata-cache mirror to BACKUP_DEST. Runs as SYSTEM.' -Force)
        $task = Get-ScheduledTask -TaskName $TaskName
        $tp = @(Get-TaskProblems $task $scriptPath $psExe)
        if ($tp.Count -gt 0) { throw ('the registered task is not as intended: ' + ($tp -join '; ')) }
        Say ('4. task ' + $TaskName + ' registered: SYSTEM, ServiceAccount (no stored password), Highest, daily ' + $At + ', start when available, 2 h limit, IgnoreNew')

        # 5. run it once and check the layout
        if ($NoRunNow) { Say '5. skipped (-NoRunNow)' }
        else {
            $backupLog = Join-Path (Join-Path $InstallDir 'logs') 'f7five0-backup.log'
            $before = 0
            if (Test-Path -LiteralPath $backupLog) { $before = @(Get-Content -LiteralPath $backupLog).Count }
            $since = Get-Date
            Say '5. running the task now (the first run also mirrors art and metadata-cache; this can take a while)'
            Start-ScheduledTask -TaskName $TaskName
            $info = Wait-F7BackupRun $TaskName $since $WaitMinutes
            if (Test-Path -LiteralPath $backupLog) {
                foreach ($l in @(Get-Content -LiteralPath $backupLog | Select-Object -Skip $before)) { Say ('   log: ' + $l) }
            }
            if ($info.LastTaskResult -ne 0) { throw ('the backup task finished with result ' + $info.LastTaskResult + ' (the log lines above say why)') }
            $dump = Test-DumpLayout $dest $since.AddMinutes(-1)
            Say ('5. newest dump: ' + $dump.FullName + ', ' + [math]::Round($dump.Length / 1MB, 1) + ' MB, .sha256 matches')
            $sf = Join-Path $dest 'backup-status.txt'
            if (-not (Test-Path -LiteralPath $sf)) { throw 'backup-status.txt was not written' }
            $status = @(Get-Content -LiteralPath $sf)
            foreach ($l in $status) { Say ('   status: ' + $l) }
            if ($status -notcontains 'result=OK') { throw 'backup-status.txt does not say result=OK' }
            $all = @(Get-ChildItem -LiteralPath (Join-Path $dest 'db') -File -Filter '*.dump')
            Say ('   dumps in db: ' + $all.Count + '; retention: older than 14 days are pruned with their .sha256, the newest 3 always stay')
            $loose = @(Get-ChildItem -LiteralPath $dest -File -Filter '*.dump')
            if ($loose.Count -gt 0) {
                Say ('   NOTE: ' + $loose.Count + ' dump(s) sit loose in the folder root (pre-upgrade dumps): ' + (($loose | ForEach-Object { $_.Name }) -join ', '))
                Say '   Test-BackupRestore tests the newest dump by name across the folder; a root file named f7five0-<version>-before-... sorts after db/, so it may test that one instead of the nightly. The nightly itself was just checked here (table of contents and SHA-256).'
            }
        }
        Say 'ALL DONE'
        $script:Rc = 0
    } catch {
        Say ('STOPPED: ' + $_.Exception.Message)
        $script:Rc = 1
    }
}

# Dot-sourcing (the tests) loads the functions only.
if ($MyInvocation.InvocationName -eq '.') { return }

# Start in System32, not in the folder of whatever window launched this script (see Invoke-Native). Paths given on the
# command line are made absolute first, against the folder this process was started in.
foreach ($f7p in @('InstallDir', 'LockdownScript', 'LogFile')) {
    $f7v = [string](Get-Variable -Name $f7p -ValueOnly)
    if ($f7v) { Set-Variable -Name $f7p -Value ([string]$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($f7v)) }
}
Set-Location -LiteralPath ([Environment]::SystemDirectory)
[Environment]::CurrentDirectory = [Environment]::SystemDirectory

if (-not (Test-IsElevated)) {
    Write-Host 'REFUSED: run this from an elevated (administrator) PowerShell window. Nothing was changed.'
    exit 1
}
Invoke-F7BackupRegistration
exit $script:Rc

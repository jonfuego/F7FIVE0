# Helpers shared by install.ps1, remote-access.ps1, and update.ps1. Dot-source it:
#   . (Join-Path $PSScriptRoot "common.ps1")
# Functions read the caller's variables at call time: $EnvFile, $Nssm,
# $LogsDir, $ServiceUser, $ServicePassword, and $RunLog (when set, every
# Info/Ok/Warn line is also appended to that file).

function Write-RunLog([string]$line) {
    if (-not $script:RunLog) { return }
    $stamp = (Get-Date).ToString("HH:mm:ss")
    for ($i = 0; $i -lt 3; $i++) {
        try { [IO.File]::AppendAllText($script:RunLog, "$stamp $line`r`n"); return } catch { Start-Sleep -Milliseconds 100 }
    }
}
function Info([string]$msg) { Write-Host "    $msg" -ForegroundColor Gray; Write-RunLog $msg }
function Ok([string]$msg)   { Write-Host "    $msg" -ForegroundColor Green; Write-RunLog $msg }
function Warn([string]$msg) { Write-Host "    [!] $msg" -ForegroundColor Yellow; Write-RunLog "[!] $msg"; $script:LastWarn = $msg; if ($null -ne $script:Warnings) { $script:Warnings.Add($msg) } }
function Fail([string]$msg) {
    $prefix = if ($script:FailPrefix) { $script:FailPrefix } else { "F7FIVE0 setup stopped" }
    throw "${prefix}: $msg"
}

# Turns off QuickEdit for this script's own console window. With QuickEdit on,
# one click in the window starts a text selection ("Select" in the title bar)
# and Windows pauses the script until Esc or Enter: a Setup that looks hung
# for hours. Only this console changes, only for this run. No console (a
# scheduled task, redirected output) is fine: it returns $false.
function Disable-ConsoleQuickEdit {
    try {
        if (-not ("F7Five0.ConsoleMode" -as [type])) {
            Add-Type -Namespace F7Five0 -Name ConsoleMode -MemberDefinition @'
[DllImport("kernel32.dll", SetLastError = true)] public static extern IntPtr GetStdHandle(int nStdHandle);
[DllImport("kernel32.dll", SetLastError = true)] public static extern bool GetConsoleMode(IntPtr hConsoleHandle, out uint lpMode);
[DllImport("kernel32.dll", SetLastError = true)] public static extern bool SetConsoleMode(IntPtr hConsoleHandle, uint dwMode);
'@
        }
        $stdin = [F7Five0.ConsoleMode]::GetStdHandle(-10)
        $mode = [uint32]0
        if (-not [F7Five0.ConsoleMode]::GetConsoleMode($stdin, [ref]$mode)) { return $false }
        # Clear ENABLE_QUICK_EDIT_MODE (0x40); ENABLE_EXTENDED_FLAGS (0x80) makes it stick.
        $new = ($mode -band (-bnot [uint32]0x40)) -bor [uint32]0x80
        return [F7Five0.ConsoleMode]::SetConsoleMode($stdin, $new)
    } catch {
        return $false
    }
}

function Refresh-Path {
    $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $user = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = "$machine;$user"
}

# Reads installer\downloads.manifest.psd1 (next to this file) and returns the
# entry for $key: a hashtable with Name, Version, Url, Sha256, and Publisher.
# Every file Setup downloads is pinned there (SEC-P0-2). Cached per run.
function Get-DownloadSpec([string]$key) {
    if (-not $script:DownloadManifest) {
        $path = Join-Path $PSScriptRoot "downloads.manifest.psd1"
        if (-not (Test-Path $path)) { Fail "download manifest not found: $path" }
        $script:DownloadManifest = Import-PowerShellDataFile -Path $path
    }
    $spec = $script:DownloadManifest[$key]
    if (-not $spec) { Fail "no pinned download '$key' in downloads.manifest.psd1" }
    return $spec
}

# Downloads $url to $dest and verifies it against $expectedSha256 (SEC-P0-2).
# The hash is REQUIRED: a blank or missing expected hash is a hard error, so a
# call can never skip verification by accident. On mismatch the file is removed
# and the function throws, naming both the expected and the actual hash. When
# $publisher is given, the file must also carry a Valid Authenticode signature
# whose subject contains that string (used for signed exe/msi; leave blank for
# zips and unsigned binaries, which the SHA-256 already pins).
# One tiny encode through the same path a transcode uses (CUDA upload,
# scale_cuda, h264_nvenc). True only when ffmpeg exits 0 within 20 s. The
# last ffmpeg lines go to the install log on a failure. Mirrors
# backend/app/services/nvenc_check.py::probe_args; keep the two in step.
function Test-NvencEncode([string]$ffmpegExe) {
    if (-not (Test-Path $ffmpegExe)) { return $false }
    $errFile = Join-Path $env:TEMP "f7five0-nvenc-test.err.txt"
    $outFile = Join-Path $env:TEMP "f7five0-nvenc-test.out.txt"
    $argList = @(
        "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=black:s=320x240:r=25:d=0.4",
        "-vf", "format=nv12,hwupload_cuda,scale_cuda=-2:240",
        "-c:v", "h264_nvenc", "-frames:v", "5",
        "-f", "null", "-"
    )
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $p = Start-Process -FilePath $ffmpegExe -ArgumentList $argList -NoNewWindow -PassThru `
            -RedirectStandardError $errFile -RedirectStandardOutput $outFile
        $null = $p.Handle  # keeps ExitCode readable after WaitForExit(timeout)
        if (-not $p.WaitForExit(20000)) {
            try { $p.Kill() } catch { }
            Info "NVENC test encode did not finish in 20 s"
            return $false
        }
        if ($p.ExitCode -eq 0) { return $true }
        Info "NVENC test encode exit code $($p.ExitCode)"
        if (Test-Path $errFile) {
            foreach ($l in @(Get-Content $errFile | Select-Object -Last 6)) { Info "ffmpeg: $l" }
        }
        return $false
    } catch {
        Info "NVENC test encode could not run: $($_.Exception.Message)"
        return $false
    } finally {
        $ErrorActionPreference = $prev
        Remove-Item -Force -ErrorAction SilentlyContinue $errFile, $outFile
    }
}

function Download([string]$url, [string]$dest, [string]$expectedSha256, [string]$publisher = "") {
    if ([string]::IsNullOrWhiteSpace($expectedSha256)) {
        Fail "refusing to download $url without an expected SHA-256 (SEC-P0-2)."
    }
    $want = $expectedSha256.Trim().ToUpperInvariant()
    Info "downloading $url"
    $tmp = "$dest.partial"
    $downloaded = $false
    for ($i = 1; $i -le 3; $i++) {
        try {
            Invoke-WebRequest -Uri $url -OutFile $tmp -UseBasicParsing
            $downloaded = $true
            break
        } catch {
            if ($i -eq 3) { throw }
            Warn "download failed (attempt $i), retrying: $($_.Exception.Message)"
            Start-Sleep -Seconds (3 * $i)
        }
    }
    if (-not $downloaded) { throw "download of $url failed" }
    $got = (Get-FileHash -Path $tmp -Algorithm SHA256).Hash.ToUpperInvariant()
    if ($got -ne $want) {
        Remove-Item -Force $tmp -ErrorAction SilentlyContinue
        throw "SHA-256 mismatch for $url : expected $want, got $got. The file was removed."
    }
    if ($publisher) {
        $sig = Get-AuthenticodeSignature -FilePath $tmp
        $subject = if ($sig.SignerCertificate) { $sig.SignerCertificate.Subject } else { "" }
        if ($sig.Status -ne "Valid" -or $subject -notlike "*$publisher*") {
            Remove-Item -Force $tmp -ErrorAction SilentlyContinue
            throw "Authenticode check failed for $url : status '$($sig.Status)', subject '$subject' (expected a Valid signature from '$publisher'). The file was removed."
        }
    }
    Move-Item -Force $tmp $dest
}

# One line of winget output as it should land in the console and the log, or
# "" to drop it. Drops the progress bars (block characters, which the Setup
# transcript turned into mojibake like the Greek-capital-gamma runs seen in the
# 2026-10-21 VM log) with their size or percent tail, and the bare spinner
# characters; strips a spinner in front of a status ("- Cancelling operation"
# becomes "Cancelling operation", and the caller prints a repeat only once).
function Format-WingetLine([string]$raw) {
    $line = "$raw".Trim()
    if (-not $line) { return "" }
    $bar = '[\u2580-\u259F\u0393\u00FB\u00EA\u00C6]'
    $tail = '(\d+(\.\d+)?\s*[KMG]?B\s*/\s*\d+(\.\d+)?\s*[KMG]?B|\d+\s*%)'
    $barLine = '^(' + $bar + '|\s)+' + $tail + '?$'
    if ($line -match $barLine) { return "" }
    if ($line -match '^[-\\|/ ]+$') { return "" }
    return ($line -replace '^[-\\|/]\s+', '')
}

# Runs winget and returns its exit code. 0 = installed;
# -1978335189 (0x8A15002B) = already installed / no upgrade available.
# Callers decide what counts as success: winget sometimes reports failure
# for an install that worked (seen with PostgreSQL), so check the result
# on disk too.
function Invoke-WingetRaw([string]$id, [string[]]$extra = @()) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Fail "winget is not available. Install 'App Installer' from the Microsoft Store, then run Setup again."
    }
    Info "winget install $id"
    $wargs = @("install", "--id", $id, "-e", "--silent", "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity") + $extra
    # Send winget's text to the console and log, never to the pipeline:
    # anything left in the pipeline becomes part of this function's return
    # value, and the caller then sees "Found Python ... 0" instead of 0.
    # No 2>&1: under ErrorActionPreference Stop that turns stderr into errors.
    $script:WingetLastLine = ""
    & winget @wargs | ForEach-Object {
        $line = Format-WingetLine "$_"
        if ($line -and $line -ne $script:WingetLastLine) {
            Info $line
            $script:WingetLastLine = $line
        }
    }
    $rc = [int]$LASTEXITCODE
    Refresh-Path
    return $rc
}

function Invoke-Winget([string]$id, [string[]]$extra = @()) {
    $rc = Invoke-WingetRaw $id $extra
    if ($rc -ne 0 -and $rc -ne -1978335189) {
        Fail "winget could not install $id (exit $rc)."
    }
}

# ---------------------------------------------------------------------------
# Private files and folders (.env, the Cloudflare tunnel credential, cert.pem).
#
# Set-PrivateAcl used to run `icacls /inheritance:r /grant:r`, which only replaces the entries for
# the SIDs it names: any other explicit entry stayed. An account that once ran the services (or
# anything a person granted by hand) kept its access to .env for good, so every process running as
# that account could read the F7FIVE0 secrets after the services moved back to SYSTEM. Now the whole
# DACL is replaced in one write, on a handle opened without following links, and then read back.
#
# Who may read .env: Administrators and SYSTEM (full), plus the one account the services run as when
# it is not SYSTEM (read only, passed as a SID in $readers). Nothing else.
# ---------------------------------------------------------------------------
$script:F7AclSource = @'
using System;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;

public sealed class F7Pinned : IDisposable
{
    public string Path;
    public SafeFileHandle Handle;
    public bool IsDirectory;
    public bool IsReparse;
    public uint Links;
    public uint VolumeSerial;
    public ulong FileId;
    public string FinalPath;
    public void Dispose()
    {
        if (Handle != null) { Handle.Dispose(); Handle = null; }
    }
}

public static class F7Acl
{
    [StructLayout(LayoutKind.Sequential)]
    struct FILETIME { public uint Low; public uint High; }

    [StructLayout(LayoutKind.Sequential)]
    struct BY_HANDLE_FILE_INFORMATION
    {
        public uint FileAttributes;
        public FILETIME CreationTime;
        public FILETIME LastAccessTime;
        public FILETIME LastWriteTime;
        public uint VolumeSerialNumber;
        public uint FileSizeHigh;
        public uint FileSizeLow;
        public uint NumberOfLinks;
        public uint FileIndexHigh;
        public uint FileIndexLow;
    }

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern SafeFileHandle CreateFileW(string name, uint access, uint share, IntPtr security, uint disposition, uint flags, IntPtr template);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool GetFileInformationByHandle(SafeFileHandle h, out BY_HANDLE_FILE_INFORMATION info);

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern uint GetFinalPathNameByHandleW(SafeFileHandle h, StringBuilder buffer, uint length, uint flags);

    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool SetKernelObjectSecurity(SafeFileHandle h, uint info, byte[] descriptor);

    // Opens the entry itself (a link is opened as a link, never followed), asking only for the rights
    // to read and change its security, and letting others read it but not write or delete it.
    public static F7Pinned Open(string path, bool wantOwner)
    {
        // READ_CONTROL | WRITE_DAC | WRITE_OWNER | FILE_READ_ATTRIBUTES; FILE_SHARE_READ;
        // OPEN_EXISTING; FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT.
        SafeFileHandle h = CreateFileW(path, 0x20000u | 0x40000u | (wantOwner ? 0x80000u : 0u) | 0x80u, 1u, IntPtr.Zero, 3u, 0x02000000u | 0x00200000u, IntPtr.Zero);
        if (h.IsInvalid)
        {
            int e = Marshal.GetLastWin32Error();
            throw new IOException("cannot open " + path + " (Windows error " + e + ")");
        }
        F7Pinned p = new F7Pinned();
        p.Path = path;
        p.Handle = h;
        Refresh(p);
        return p;
    }

    // Re-reads what the handle really is: link or not, number of hard links, volume and file id, real path.
    public static void Refresh(F7Pinned p)
    {
        BY_HANDLE_FILE_INFORMATION i;
        if (!GetFileInformationByHandle(p.Handle, out i))
        {
            throw new IOException("cannot read " + p.Path + " (Windows error " + Marshal.GetLastWin32Error() + ")");
        }
        p.IsDirectory = (i.FileAttributes & 0x10u) != 0;
        p.IsReparse = (i.FileAttributes & 0x400u) != 0;
        p.Links = i.NumberOfLinks;
        p.VolumeSerial = i.VolumeSerialNumber;
        p.FileId = ((ulong)i.FileIndexHigh << 32) | i.FileIndexLow;
        StringBuilder sb = new StringBuilder(2048);
        uint n = GetFinalPathNameByHandleW(p.Handle, sb, 2048u, 0u);
        p.FinalPath = (n > 0 && n < 2048) ? sb.ToString() : "";
    }

    // Writes owner and/or DACL from a self-relative security descriptor, on the pinned handle.
    public static void Apply(F7Pinned p, uint info, byte[] descriptor)
    {
        if (!SetKernelObjectSecurity(p.Handle, info, descriptor))
        {
            throw new Win32Exception(Marshal.GetLastWin32Error());
        }
    }
}
'@

function Initialize-F7Acl {
    if ("F7Acl" -as [type]) { return }
    Add-Type -TypeDefinition $script:F7AclSource -Language CSharp
}

# \\?\C:\x -> C:\x ; \\?\UNC\h\s -> \\h\s
function Convert-FinalPath([string]$p) {
    if ($p.StartsWith("\\?\UNC\", [StringComparison]::OrdinalIgnoreCase)) { return "\\" + $p.Substring(8) }
    if ($p.StartsWith("\\?\")) { return $p.Substring(4) }
    return $p
}

function Test-SamePath([string]$a, [string]$b) {
    $x = [IO.Path]::GetFullPath($a).TrimEnd('\')
    $y = [IO.Path]::GetFullPath($b).TrimEnd('\')
    return ($x -ieq $y)
}

# The self-relative security descriptor of a private file or folder: owner Administrators, no
# inheritance, Administrators and SYSTEM full control, and read for each SID in $readers. A folder's
# entries inherit to what is created in it later (so a file written by cloudflared is private from
# its first moment). $writers (Caddy's own account, for the folder Caddy stores its certificates in)
# get modify: they can write and delete but cannot change permissions or take ownership.
function New-PrivateSecurityBytes([bool]$isDir, [string[]]$readers = @(), [string[]]$writers = @()) {
    $admins = New-Object System.Security.Principal.SecurityIdentifier("S-1-5-32-544")
    $system = New-Object System.Security.Principal.SecurityIdentifier("S-1-5-18")
    if ($isDir) { $sec = New-Object System.Security.AccessControl.DirectorySecurity }
    else { $sec = New-Object System.Security.AccessControl.FileSecurity }
    $sec.SetOwner($admins)
    $sec.SetAccessRuleProtection($true, $false)
    $inherit = [System.Security.AccessControl.InheritanceFlags]::None
    if ($isDir) { $inherit = [System.Security.AccessControl.InheritanceFlags]"ContainerInherit, ObjectInherit" }
    $none = [System.Security.AccessControl.PropagationFlags]::None
    $allow = [System.Security.AccessControl.AccessControlType]::Allow
    foreach ($sid in @($admins, $system)) {
        $sec.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule($sid, [System.Security.AccessControl.FileSystemRights]::FullControl, $inherit, $none, $allow)))
    }
    foreach ($r in $readers) {
        if (-not $r) { continue }
        $rsid = New-Object System.Security.Principal.SecurityIdentifier($r)
        if ($rsid.Value -eq "S-1-5-18" -or $rsid.Value -eq "S-1-5-32-544") { continue }
        $sec.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule($rsid, [System.Security.AccessControl.FileSystemRights]::ReadAndExecute, $inherit, $none, $allow)))
    }
    foreach ($w in $writers) {
        if (-not $w) { continue }
        $wsid = New-Object System.Security.Principal.SecurityIdentifier($w)
        if ($wsid.Value -eq "S-1-5-18" -or $wsid.Value -eq "S-1-5-32-544") { continue }
        $sec.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule($wsid, [System.Security.AccessControl.FileSystemRights]::Modify, $inherit, $none, $allow)))
    }
    return $sec.GetSecurityDescriptorBinaryForm()
}

# Security information flags for F7Acl.Apply: owner, DACL, and a protected DACL (no inheritance).
$script:PrivInfoOwnerDacl = [uint32]2147483653
$script:PrivInfoDacl      = [uint32]2147483652

# Replaces the whole DACL of one file with the private one (see above). $KeepOwner skips the owner
# change (tests that are not elevated). Fails loudly: a secret that stays readable must stop Setup.
function Set-PrivateAcl([string]$path, [string[]]$readers = @(), [switch]$KeepOwner) {
    if (-not (Test-Path -LiteralPath $path)) { return }
    Initialize-F7Acl
    $p = $null
    $err = $null
    try {
        $p = [F7Acl]::Open($path, (-not $KeepOwner))
        if ($p.IsReparse) { $err = "$path is a link; refusing to change its permissions" }
        elseif ($p.IsDirectory) { $err = "$path is a folder; use Protect-CloudflaredDir for folders" }
        elseif ($p.Links -ne 1) { $err = "$path has more than one hard link; refusing to change its permissions" }
        else {
            $info = if ($KeepOwner) { $script:PrivInfoDacl } else { $script:PrivInfoOwnerDacl }
            [F7Acl]::Apply($p, $info, (New-PrivateSecurityBytes $false $readers))
        }
    } catch {
        $err = "could not make $path private ($($_.Exception.Message))"
    } finally {
        if ($p) { $p.Dispose() }
    }
    if ($err) { Fail $err }
}

# Read-only check of one private file or folder. One line per problem, empty when private: any
# entry for a SID other than Administrators, SYSTEM, $readers and $Writers, any deny entry, any entry
# that is inherited, a readers entry that can write (generic write and generic all count: an entry that
# does not apply to the object itself, such as an inherit-only one, keeps its generic bits as written),
# a writers entry that can change permissions or take ownership, or an owner other than Administrators
# or SYSTEM. -AllowInherited is for the files under a folder whose own entries inherit (Caddy's data
# folder: what Caddy creates there inherits the private entries, and may be owned by Caddy's account
# when that is a $Writers SID); the folder itself is checked without it.
function Get-PrivateAclProblems([string]$path, [string[]]$readers = @(), [switch]$KeepOwner, [string[]]$Writers = @(), [switch]$AllowInherited) {
    $problems = New-Object System.Collections.Generic.List[string]
    if (-not (Test-Path -LiteralPath $path)) { return @() }
    $writerSids = @($Writers | Where-Object { $_ })
    $allowed = @("S-1-5-32-544", "S-1-5-18") + @($readers | Where-Object { $_ }) + $writerSids
    $owners = @("S-1-5-32-544", "S-1-5-18")
    if ($AllowInherited) { $owners = $owners + $writerSids }
    $acl = Get-Acl -LiteralPath $path
    if (-not $KeepOwner) {
        $owner = ""
        try { $owner = $acl.GetOwner([System.Security.Principal.SecurityIdentifier]).Value } catch { $owner = "" }
        if ($owners -notcontains $owner) { $problems.Add("$path : owner is $owner, not Administrators or SYSTEM") }
    }
    # WriteData, AppendData, Delete, ChangePermissions, TakeOwnership, GENERIC_WRITE, GENERIC_ALL
    $writeBits = [int]([System.Security.AccessControl.FileSystemRights]"WriteData, AppendData, Delete, ChangePermissions, TakeOwnership") -bor 0x50000000
    # ChangePermissions, TakeOwnership, GENERIC_ALL
    $controlBits = [int]([System.Security.AccessControl.FileSystemRights]"ChangePermissions, TakeOwnership") -bor 0x10000000
    foreach ($ace in $acl.Access) {
        $sid = $ace.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value
        if ($ace.AccessControlType -ne "Allow") { $problems.Add("$path : deny entry for $sid"); continue }
        if ($ace.IsInherited -and -not $AllowInherited) { $problems.Add("$path : inherited entry for $sid"); continue }
        if ($allowed -notcontains $sid) { $problems.Add("$path : $sid can reach it"); continue }
        $rights = [int]$ace.FileSystemRights
        if ($writerSids -contains $sid) {
            if (($rights -band $controlBits) -ne 0) { $problems.Add("$path : $sid can change its permissions or owner") }
            continue
        }
        $isReader = ($sid -ne "S-1-5-32-544" -and $sid -ne "S-1-5-18")
        if ($isReader -and (($rights -band $writeBits) -ne 0)) { $problems.Add("$path : $sid can write it") }
    }
    return @($problems)
}

function Get-PinnedFinalPath($pin) { return (Convert-FinalPath $pin.FinalPath) }

# Opens one entry and every entry under it without following a link, and pins each handle. Fills $pins;
# any link, hard-linked file or path surprise goes to $problems and nothing under it is entered.
function Add-PinnedEntry([string]$path, $pins, $seen, $problems, [bool]$wantOwner = $true) {
    $key = $path.ToLowerInvariant()
    if ($seen.ContainsKey($key)) { return }
    $p = $null
    try { $p = [F7Acl]::Open($path, $wantOwner) } catch { $problems.Add("$path : $($_.Exception.Message)"); return }
    $seen[$key] = $true
    if ($p.IsReparse) { $problems.Add("$path : is a link or reparse point"); $p.Dispose(); return }
    if (-not $p.IsDirectory -and $p.Links -ne 1) { $problems.Add("$path : has more than one hard link"); $p.Dispose(); return }
    if (-not (Test-SamePath (Get-PinnedFinalPath $p) $path)) { $problems.Add("$path : its real path is $(Get-PinnedFinalPath $p)"); $p.Dispose(); return }
    [void]$pins.Add($p)
    if ($p.IsDirectory) {
        foreach ($child in [IO.Directory]::EnumerateFileSystemEntries($path)) { Add-PinnedEntry $child $pins $seen $problems $wantOwner }
    }
}

function Close-Pins($pins) { foreach ($p in $pins) { $p.Dispose() } }

# Makes <InstallDir>\cloudflared private: Administrators and SYSTEM only, on the folder and on every
# file in it (cert.pem, config.yml, the tunnel credential), owner Administrators, inherited by
# anything created there later. Phase 0 creates a missing folder already private. Phase 1 opens and
# pins every entry (the install folder, the folder, everything under it) without following links:
# a link, a hard-linked file or a path that is not where it should be refuses the whole run before
# one change. Phase 2 changes the security of each pinned handle after re-reading on that same handle
# what it is. Phase 3 pins names that appeared in between (at most 3 walks). Never uses icacls /T or
# a path-based security call. $BetweenPhases is a test hook that runs after phase 1. $Writers (modify,
# inherited) is for Caddy's data folder, where Caddy's own account must keep writing; see
# Protect-CaddyDataDir.
function Protect-CloudflaredDir([string]$Dir, [scriptblock]$BetweenPhases = $null, [switch]$KeepOwner, [string[]]$Readers = @(), [string[]]$Writers = @()) {
    Initialize-F7Acl
    $Dir = [IO.Path]::GetFullPath($Dir).TrimEnd('\')
    $parent = Split-Path -Parent $Dir
    if (-not (Test-Path -LiteralPath $Dir)) {
        $sdBytes = New-PrivateSecurityBytes $true $Readers $Writers
        $dirSec = New-Object System.Security.AccessControl.DirectorySecurity
        $dirSec.SetSecurityDescriptorBinaryForm($sdBytes)
        $created = $false
        try { [void][IO.Directory]::CreateDirectory($Dir, $dirSec); $created = $true } catch { }
        if (-not $created) {
            try { [void][System.IO.FileSystemAclExtensions]::Create((New-Object IO.DirectoryInfo($Dir)), $dirSec); $created = $true } catch { }
        }
        if (-not $created) { New-Item -ItemType Directory -Path $Dir | Out-Null }
    }
    $pins = New-Object System.Collections.ArrayList
    $seen = @{}
    $problems = New-Object System.Collections.Generic.List[string]
    $info = if ($KeepOwner) { $script:PrivInfoDacl } else { $script:PrivInfoOwnerDacl }
    $done = @{}
    try {
        # The parent (the install folder) must be a real folder too.
        $pp = [F7Acl]::Open($parent, $false)
        try {
            if ($pp.IsReparse -or -not $pp.IsDirectory -or -not (Test-SamePath (Get-PinnedFinalPath $pp) $parent)) {
                Fail "$parent is not a plain folder; refusing to change $Dir"
            }
        } finally { $pp.Dispose() }
        Add-PinnedEntry $Dir $pins $seen $problems (-not $KeepOwner)
        if ($problems.Count -gt 0) { Fail ("refusing to protect $Dir before any change: " + ($problems -join "; ")) }
        if ($BetweenPhases) { & $BetweenPhases }
        for ($walk = 0; $walk -lt 3; $walk++) {
            foreach ($p in @($pins)) {
                if ($done.ContainsKey($p.Path.ToLowerInvariant())) { continue }
                $before = "{0}|{1}|{2}|{3}|{4}" -f $p.IsReparse, $p.Links, $p.VolumeSerial, $p.FileId, (Get-PinnedFinalPath $p)
                [F7Acl]::Refresh($p)
                $after = "{0}|{1}|{2}|{3}|{4}" -f $p.IsReparse, $p.Links, $p.VolumeSerial, $p.FileId, (Get-PinnedFinalPath $p)
                if ($before -ne $after) { Fail "$($p.Path) changed while it was being checked; nothing more was changed" }
                [F7Acl]::Apply($p, $info, (New-PrivateSecurityBytes $p.IsDirectory $Readers $Writers))
                $done[$p.Path.ToLowerInvariant()] = $true
            }
            # Phase 3: names that appeared since phase 1.
            $before = $pins.Count
            foreach ($p in @($pins)) {
                if ($p.IsDirectory) {
                    foreach ($child in [IO.Directory]::EnumerateFileSystemEntries($p.Path)) { Add-PinnedEntry $child $pins $seen $problems (-not $KeepOwner) }
                }
            }
            if ($problems.Count -gt 0) { Fail ("refusing to protect ${Dir}: " + ($problems -join "; ")) }
            if ($pins.Count -eq $before) { break }
            if ($walk -eq 2) { Fail "$Dir kept changing while it was being protected" }
        }
    } finally {
        Close-Pins $pins
    }
}

# Read-only: one line per problem under <Dir> (links, hard-linked files, and every entry that is not
# private), empty when the folder and everything in it is private. Never follows a link.
function Get-CloudflaredDirProblems([string]$Dir, [switch]$KeepOwner, [string[]]$Readers = @(), [string[]]$Writers = @(), [switch]$AllowInheritedBelow) {
    $problems = New-Object System.Collections.Generic.List[string]
    if (-not (Test-Path -LiteralPath $Dir)) { return @() }
    Initialize-F7Acl
    $pins = New-Object System.Collections.ArrayList
    $rootFull = [IO.Path]::GetFullPath($Dir).TrimEnd('\')
    try {
        Add-PinnedEntry $rootFull $pins @{} $problems $false
        foreach ($p in @($pins)) {
            $below = ($AllowInheritedBelow -and -not (Test-SamePath $p.Path $rootFull))
            foreach ($line in @(Get-PrivateAclProblems $p.Path $Readers -KeepOwner:$KeepOwner -Writers $Writers -AllowInherited:$below)) { $problems.Add($line) }
        }
    } finally { Close-Pins $pins }
    return @($problems)
}


# SID for a Windows account name, or $null when it can't be resolved.
function Get-AccountSid([string]$account) {
    if (-not $account) { return $null }
    if ($account.StartsWith(".\")) { $account = "$env:COMPUTERNAME\" + $account.Substring(2) }
    try { return (New-Object Security.Principal.NTAccount($account)).Translate([Security.Principal.SecurityIdentifier]).Value }
    catch { return $null }
}

# SID of the account the F7FIVE0 services run as: $ServiceUser when the caller
# set one, otherwise whatever F7FIVE0-API is registered with. $null for
# LocalSystem (SYSTEM already has full control everywhere).
function Get-ServiceAccountSid {
    $account = $ServiceUser
    if (-not $account) {
        $svc = Get-CimInstance Win32_Service -Filter "Name='F7FIVE0-API'" -ErrorAction SilentlyContinue
        if ($svc) { $account = $svc.StartName }
    }
    if (-not $account -or $account -match '^(LocalSystem|NT AUTHORITY\\)') { return $null }
    return Get-AccountSid $account
}

# ---------------------------------------------------------------------------
# Secrets that live outside .env.
#  - The NSSM settings of each F7FIVE0 service are registry values under
#    HKLM\SYSTEM\CurrentControlSet\Services\<name>\Parameters (AppEnvironmentExtra holds the
#    trusted-proxy secret for the web service, AppParameters holds the Cloudflare token in token
#    mode). That key inherits "Users can read" from the Services key, so every local account
#    could read them. Protect-ServiceParameters replaces its whole DACL and every subkey's.
#  - The Caddyfile carries the same proxy secret (header_up X-F7five0-Proxy). Protect-CaddyFile makes
#    it private like .env. Caddy's data folder (TLS keys, autosave.json) gets the same through
#    Protect-CaddyDataDir.
# Both are repaired on every Setup run, read back, and stop Setup when they are still readable.
# $Hive / $ServicesPath default to the real HKLM location; tests point them at a scratch HKCU key.
# ---------------------------------------------------------------------------
$script:F7ServiceNames = @("F7FIVE0-API", "F7FIVE0-Stream", "F7FIVE0-Web", "F7FIVE0-Tunnel", "F7FIVE0-Proxy")

function Get-RegHive([string]$Hive) {
    if ($Hive -eq "CurrentUser") { return [Microsoft.Win32.Registry]::CurrentUser }
    if ($Hive -eq "LocalMachine") { return [Microsoft.Win32.Registry]::LocalMachine }
    throw "unknown registry hive '$Hive'"
}

# True when the key exists, even one this account may not open (listed by its parent).
function Test-RegKeyExists([string]$Hive, [string]$Sub) {
    $i = $Sub.LastIndexOf([char]92)
    if ($i -lt 1) { return $false }
    $parent = $Sub.Substring(0, $i)
    $leaf = $Sub.Substring($i + 1)
    $pk = $null
    try { $pk = (Get-RegHive $Hive).OpenSubKey($parent, $false) } catch { return $false }
    if (-not $pk) { return $false }
    try { return (@($pk.GetSubKeyNames()) -contains $leaf) } finally { $pk.Close() }
}

# Windows PowerShell 5.1 (.NET Framework) has GetAccessControl/SetAccessControl on the key; pwsh 7
# (.NET) has them as extension methods. The instance-method branch below runs only under 5.1 (Setup and
# the VM check run there); under pwsh 7 it is skipped, so a pwsh run does not cover it. The 5.1 run of
# the Pester files does.
function Get-RegKeySecurity($key) {
    $sections = [System.Security.AccessControl.AccessControlSections]"Access, Owner"
    if ($key.GetType().GetMethod("GetAccessControl", [Type[]]@([System.Security.AccessControl.AccessControlSections]))) {
        return $key.GetAccessControl($sections)
    }
    return [System.Security.AccessControl.RegistryAclExtensions]::GetAccessControl($key, $sections)
}

function Set-RegKeySecurity($key, $sec) {
    if ($key.GetType().GetMethod("SetAccessControl", [Type[]]@([System.Security.AccessControl.RegistrySecurity]))) {
        $key.SetAccessControl($sec)
    } else {
        [System.Security.AccessControl.RegistryAclExtensions]::SetAccessControl($key, $sec)
    }
}

# The private security of a registry key: owner Administrators, no inheritance from the parent,
# Administrators and SYSTEM full control, read for each SID in $readers. The entries pass down to
# keys created under it later.
function New-PrivateRegistrySecurity([string[]]$readers = @(), [bool]$setOwner = $true) {
    $admins = New-Object System.Security.Principal.SecurityIdentifier("S-1-5-32-544")
    $system = New-Object System.Security.Principal.SecurityIdentifier("S-1-5-18")
    $sec = New-Object System.Security.AccessControl.RegistrySecurity
    if ($setOwner) { $sec.SetOwner($admins) }
    $sec.SetAccessRuleProtection($true, $false)
    $inherit = [System.Security.AccessControl.InheritanceFlags]::ContainerInherit
    $none = [System.Security.AccessControl.PropagationFlags]::None
    $allow = [System.Security.AccessControl.AccessControlType]::Allow
    foreach ($sid in @($admins, $system)) {
        $sec.AddAccessRule((New-Object System.Security.AccessControl.RegistryAccessRule($sid, [System.Security.AccessControl.RegistryRights]::FullControl, $inherit, $none, $allow)))
    }
    foreach ($r in $readers) {
        if (-not $r) { continue }
        $rsid = New-Object System.Security.Principal.SecurityIdentifier($r)
        if ($rsid.Value -eq "S-1-5-18" -or $rsid.Value -eq "S-1-5-32-544") { continue }
        $sec.AddAccessRule((New-Object System.Security.AccessControl.RegistryAccessRule($rsid, [System.Security.AccessControl.RegistryRights]::ReadKey, $inherit, $none, $allow)))
    }
    return $sec
}

# The key and every key under it, as paths below the hive (depth first, parent first), down to 10
# levels. Opens each key for listing only. A key that cannot be opened, or that has keys below the
# depth limit, is reported through $problems (when given).
function Get-RegKeyTree([string]$Hive, [string]$Sub, $problems = $null, [int]$Depth = 0) {
    $out = New-Object System.Collections.Generic.List[string]
    $out.Add($Sub)
    $h = Get-RegHive $Hive
    $names = @()
    $rights = [System.Security.AccessControl.RegistryRights]::ReadKey
    try {
        $k = $h.OpenSubKey($Sub, [Microsoft.Win32.RegistryKeyPermissionCheck]::ReadSubTree, $rights)
        if ($k) { try { $names = @($k.GetSubKeyNames()) } finally { $k.Close() } }
    } catch {
        if ($null -ne $problems) { $problems.Add("$Hive\$Sub : cannot list it ($($_.Exception.Message))") }
    }
    # Real NSSM trees are two levels deep. Keys below the limit are not walked: say so (the caller then
    # stops) instead of calling the tree private without having looked.
    if ($Depth -gt 8 -and $names.Count -gt 0) {
        if ($null -ne $problems) { $problems.Add("$Hive\$Sub : has keys below it that are not checked (deeper than 9 levels)") }
        $names = @()
    }
    foreach ($n in $names) {
        foreach ($p in @(Get-RegKeyTree $Hive "$Sub\$n" $problems ($Depth + 1))) { $out.Add($p) }
    }
    return @($out)
}

# Replaces the whole DACL of one registry key with the private one. Fails loudly.
function Set-PrivateRegistryKey([string]$Hive, [string]$Sub, [string[]]$Readers = @(), [switch]$KeepOwner) {
    $h = Get-RegHive $Hive
    $rights = [System.Security.AccessControl.RegistryRights]"ChangePermissions, ReadPermissions"
    if (-not $KeepOwner) { $rights = $rights -bor [System.Security.AccessControl.RegistryRights]::TakeOwnership }
    $k = $null
    try {
        $k = $h.OpenSubKey($Sub, [Microsoft.Win32.RegistryKeyPermissionCheck]::ReadWriteSubTree, $rights)
        if (-not $k) { Fail "registry key $Hive\$Sub is missing" }
        Set-RegKeySecurity $k (New-PrivateRegistrySecurity $Readers (-not $KeepOwner))
    } catch {
        Fail "could not make registry key $Hive\$Sub private ($($_.Exception.Message))"
    } finally {
        if ($k) { $k.Close() }
    }
}

# Read-only check of a registry key and every key under it. One line per problem, empty when private
# (same rules as Get-PrivateAclProblems): an entry for any SID other than Administrators, SYSTEM and
# $Readers, a deny entry, an inherited entry, a reader that can write, an owner that is not
# Administrators or SYSTEM. A missing key is not a problem (nothing to read).
function Get-PrivateRegistryProblems([string]$Sub, [string[]]$Readers = @(), [switch]$KeepOwner, [string]$Hive = "LocalMachine") {
    $problems = New-Object System.Collections.Generic.List[string]
    $h = Get-RegHive $Hive
    if (-not (Test-RegKeyExists $Hive $Sub)) { return @() }
    $allowed = @("S-1-5-32-544", "S-1-5-18") + @($Readers | Where-Object { $_ })
    $sid = [System.Security.Principal.SecurityIdentifier]
    # SetValue, CreateSubKey, CreateLink, Delete, ChangePermissions, TakeOwnership, GENERIC_WRITE, GENERIC_ALL
    # (the system keeps generic bits on an entry that does not apply to the key itself, for example an
    # inherit-only one, and the child that inherits it gets the mapped rights)
    $writeBits = [int]([System.Security.AccessControl.RegistryRights]"SetValue, CreateSubKey, CreateLink, Delete, ChangePermissions, TakeOwnership") -bor 0x50000000
    foreach ($p in @(Get-RegKeyTree $Hive $Sub $problems)) {
        $k = $null
        try {
            $k = $h.OpenSubKey($p, [Microsoft.Win32.RegistryKeyPermissionCheck]::ReadSubTree, [System.Security.AccessControl.RegistryRights]"ReadPermissions")
            if (-not $k) { continue }
            $sec = Get-RegKeySecurity $k
        } catch { $problems.Add("$Hive\$p : cannot read its permissions ($($_.Exception.Message))"); continue } finally { if ($k) { $k.Close() } }
        if (-not $KeepOwner) {
            $owner = ""
            try { $owner = $sec.GetOwner($sid).Value } catch { $owner = "" }
            if ($owner -ne "S-1-5-32-544" -and $owner -ne "S-1-5-18") { $problems.Add("$Hive\$p : owner is $owner, not Administrators or SYSTEM") }
        }
        foreach ($ace in $sec.GetAccessRules($true, $true, $sid)) {
            $s = $ace.IdentityReference.Value
            if ($ace.AccessControlType -ne "Allow") { $problems.Add("$Hive\$p : deny entry for $s"); continue }
            if ($ace.IsInherited) { $problems.Add("$Hive\$p : inherited entry for $s"); continue }
            if ($allowed -notcontains $s) { $problems.Add("$Hive\$p : $s can reach it"); continue }
            $isReader = ($s -ne "S-1-5-32-544" -and $s -ne "S-1-5-18")
            if ($isReader -and (([int]$ace.RegistryRights -band $writeBits) -ne 0)) { $problems.Add("$Hive\$p : $s can write it") }
        }
    }
    return @($problems)
}

# SIDs that must be able to read one F7FIVE0 service's own settings: the account that service runs as
# (NSSM, running as that account, reads them at start). None for LocalSystem or a service that is not
# registered.
function Get-ServiceReaderSids([string]$Name) {
    $svc = Get-CimInstance Win32_Service -Filter "Name='$Name'" -ErrorAction SilentlyContinue
    if (-not $svc -or -not $svc.StartName) { return @() }
    if ($svc.StartName -match '^(LocalSystem|NT AUTHORITY\\SYSTEM)$') { return @() }
    $sid = Get-AccountSid $svc.StartName
    if ($sid) { return @($sid) }
    return @()
}

# Makes <Services>\<Name>\Parameters (the NSSM settings, with any secret in them) readable only by
# Administrators, SYSTEM and $Readers, on that key and on every key under it, then reads it back and
# stops when anything is still readable. Returns $false when the service has no settings key.
function Protect-ServiceParameters([string]$Name, [string[]]$Readers = @(), [switch]$KeepOwner, [string]$Hive = "LocalMachine", [string]$ServicesPath = "SYSTEM\CurrentControlSet\Services") {
    $sub = "$ServicesPath\$Name\Parameters"
    if (-not (Test-RegKeyExists $Hive $sub)) { return $false }
    $done = @{}
    for ($pass = 0; $pass -lt 3; $pass++) {
        $found = 0
        foreach ($p in @(Get-RegKeyTree $Hive $sub)) {
            if ($done.ContainsKey($p.ToLowerInvariant())) { continue }
            Set-PrivateRegistryKey $Hive $p $Readers -KeepOwner:$KeepOwner
            $done[$p.ToLowerInvariant()] = $true
            $found++
        }
        # A second walk finds a key that appeared during the first (the parent is already locked).
        if ($found -eq 0) { break }
        if ($pass -eq 2) { Fail "$Hive\$sub kept changing while it was being protected" }
    }
    $left = @(Get-PrivateRegistryProblems $sub $Readers -KeepOwner:$KeepOwner -Hive $Hive)
    if ($left.Count -gt 0) { Fail ("the settings of service $Name are still readable: " + ($left -join "; ")) }
    return $true
}

# Read-only: problems with one service's settings key (empty when private or when it has none).
function Get-ServiceParametersProblems([string]$Name, [string[]]$Readers = @(), [switch]$KeepOwner, [string]$Hive = "LocalMachine", [string]$ServicesPath = "SYSTEM\CurrentControlSet\Services") {
    return @(Get-PrivateRegistryProblems "$ServicesPath\$Name\Parameters" $Readers -KeepOwner:$KeepOwner -Hive $Hive)
}

# The Caddyfile holds the trusted-proxy secret in clear. Private like .env: Administrators, SYSTEM and
# the account Caddy runs as. Created empty and locked before the secret is written, so the text never
# sits in a readable file. Returns $false when there is no Caddyfile and -Create was not given.
function Protect-CaddyFile([string]$Path, [string[]]$Readers = @(), [switch]$Create, [switch]$KeepOwner) {
    if (-not (Test-Path -LiteralPath $Path)) {
        if (-not $Create) { return $false }
        [IO.File]::WriteAllBytes($Path, [byte[]]@())
    }
    if ($KeepOwner) { Set-PrivateAcl $Path $Readers -KeepOwner } else { Set-PrivateAcl $Path $Readers }
    $left = @(Get-PrivateAclProblems $Path $Readers -KeepOwner:$KeepOwner)
    if ($left.Count -gt 0) { Fail ("the Caddyfile is not private: " + ($left -join "; ")) }
    return $true
}

# Caddy's data folder (<data>\caddy) holds the TLS private keys and caddy\autosave.json, the saved
# config with the proxy secret in it. Setup sets XDG_DATA_HOME and XDG_CONFIG_HOME to this folder.
# Private like the Caddyfile (Administrators and SYSTEM; owner Administrators; no inheritance from
# data\), on the folder and every file under it, plus modify for $Writers (the account the proxy
# service runs as, none for LocalSystem) because Caddy renews certificates and rewrites autosave.json
# there. Modify, never full control: that account cannot change permissions or take ownership. The
# entries inherit, so what Caddy creates later is private from its first moment. Same handle-based
# walk as the cloudflared folder: a link or a hard-linked file refuses the whole run. Returns $false
# when there is no folder and -Create was not given.
function Protect-CaddyDataDir([string]$Dir, [string[]]$Writers = @(), [switch]$Create, [switch]$KeepOwner) {
    if (-not (Test-Path -LiteralPath $Dir)) {
        if (-not $Create) { return $false }
    }
    Protect-CloudflaredDir $Dir -KeepOwner:$KeepOwner -Writers $Writers
    $left = @(Get-CaddyDataProblems $Dir $Writers -KeepOwner:$KeepOwner)
    if ($left.Count -gt 0) { Fail ("Caddy's data folder is not private: " + ($left -join "; ")) }
    return $true
}

# Read-only: problems under Caddy's data folder (empty when private or missing). The folder itself must
# carry its own entries; files below may inherit them (Caddy writes there after Setup).
function Get-CaddyDataProblems([string]$Dir, [string[]]$Writers = @(), [switch]$KeepOwner) {
    return @(Get-CloudflaredDirProblems $Dir -KeepOwner:$KeepOwner -Writers $Writers -AllowInheritedBelow)
}

# Locks the install folder. The services run code from it (as LocalSystem
# unless -ServiceUser), and C:\ lets any signed-in user change new subfolders,
# so: owner Administrators, no inherited rights, Administrators and SYSTEM
# full control, Users read and run. data\ and logs\ drop Users and give the
# service account (when there is one) modify. Code folders lose any explicit
# entries so a folder made before setup can't keep extra rights. Files that
# hold secrets (.env, data\remote-access) get their own ACLs afterwards.
#
# -Upgrade: the owner walk skips data\ and logs\. On a new install a folder
# made before Setup may hold files some other user owns, so the walk covers
# everything. On an upgrade those two folders were already locked by the last
# Setup (only Administrators, SYSTEM and the service account can create files
# there), and they hold the art copies, the transcode cache and the update
# backups, so walking them file by file made every update take minutes.
function Set-InstallAcl([string]$root, [string]$serviceSid, [switch]$Upgrade) {
    $admins = "*S-1-5-32-544"
    if ($Upgrade) {
        & icacls $root /setowner $admins /C /Q | Out-Null
        foreach ($item in Get-ChildItem $root -Force) {
            if ($item.PSIsContainer -and @("data", "logs") -contains $item.Name) {
                & icacls $item.FullName /setowner $admins /C /Q | Out-Null
            } elseif ($item.PSIsContainer) {
                & icacls $item.FullName /setowner $admins /T /C /Q | Out-Null
            } else {
                & icacls $item.FullName /setowner $admins /C /Q | Out-Null
            }
        }
    } else {
        & icacls $root /setowner $admins /T /C /Q | Out-Null
    }
    & icacls $root /reset /C /Q | Out-Null
    & icacls $root /inheritance:r /grant:r "${admins}:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-545:(OI)(CI)RX" /C /Q | Out-Null
    if ($LASTEXITCODE -ne 0) { Fail "could not set permissions on $root (icacls $LASTEXITCODE)" }
    foreach ($name in @("backend", "web", "runtime", "bin", "scripts", "installer", "android")) {
        $p = Join-Path $root $name
        if (Test-Path $p) { & icacls $p /reset /T /C /Q | Out-Null }
    }
    # Top-level files too (alembic.ini is read by a command run as admin);
    # .env keeps its private ACL.
    foreach ($f in Get-ChildItem $root -File -Force) {
        if ($f.Name -ne ".env") { & icacls $f.FullName /reset /C /Q | Out-Null }
    }
    foreach ($name in @("data", "logs")) {
        $p = Join-Path $root $name
        if (-not (Test-Path $p)) { New-Item -ItemType Directory -Path $p | Out-Null }
        $grants = @("${admins}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F")
        if ($serviceSid) { $grants += "*${serviceSid}:(OI)(CI)M" }
        & icacls $p /reset /C /Q | Out-Null
        & icacls $p /inheritance:r /grant:r @grants /C /Q | Out-Null
        if ($LASTEXITCODE -ne 0) { Fail "could not set permissions on $p (icacls $LASTEXITCODE)" }
    }
    # logs\: let Users open and list the folder so a non-elevated window can
    # reach Setup's own logs. This grant is on the folder object only, with no
    # (OI)/(CI), so new service log files (F7FIVE0-*.out/err.log) do not inherit
    # Users access and stay Administrators + SYSTEM + service account. Setup's
    # own files (install-*.log, setup-summary.txt) get Users read added by
    # Grant-SetupLogRead after they are written.
    $logsDir = Join-Path $root "logs"
    & icacls $logsDir /grant:r "*S-1-5-32-545:(RX)" /C /Q | Out-Null
    if ($LASTEXITCODE -ne 0) { Fail "could not grant Users list on $logsDir (icacls $LASTEXITCODE)" }
}

# Grants Users (BUILTIN\Users) read on one of Setup's own log files, with no
# inheritance (it is a file). Call it after the file exists. Service logs are
# never passed here, so they keep their Administrators + SYSTEM + service
# account ACL. Safe to call again on a re-run (icacls /grant replaces the
# existing Users entry).
function Grant-SetupLogRead([string]$path) {
    if (-not $path -or -not (Test-Path $path)) { return }
    & icacls $path /grant:r "*S-1-5-32-545:(R)" /C /Q | Out-Null
}

# The shape of a DuckDNS token (a lowercase GUID). Used to check a token typed
# into Admin > Remote access and one read back out of an old scheduled task.
$DuckPattern = '^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$'

# Pure parser for the old F7FIVE0-DuckDNS scheduled task. Its action arguments
# held the update URL:
#   ... 'https://www.duckdns.org/update?domains=<sub>&token=<token>&ip=' ...
# Returns an object with Domain (subdomain only) and Token, or $null when the
# text has no usable domain or the token does not look like a DuckDNS token.
# It never writes the token anywhere: the caller decides what to do with it.
function Get-DuckDnsFromTaskArgs([string]$argText) {
    if (-not $argText) { return $null }
    $m = [regex]::Match($argText, 'domains=([A-Za-z0-9][A-Za-z0-9-]{0,61})&token=([A-Za-z0-9-]+)')
    if (-not $m.Success) { return $null }
    $domain = $m.Groups[1].Value.ToLower()
    $token = $m.Groups[2].Value.ToLower()
    if ($domain.EndsWith("-")) { return $null }
    if ($token -notmatch $DuckPattern) { return $null }
    return [pscustomobject]@{ Domain = $domain; Token = $token }
}

function Get-EnvValue([string]$key) {
    if (-not (Test-Path $EnvFile)) { return "" }
    foreach ($line in Get-Content $EnvFile) {
        if ($line -match "^\s*$key\s*=(.*)$") { return $matches[1].Trim() }
    }
    return ""
}

# Setup's finish page: is a TMDB key missing? $Status is what `app.cli tmdb-key-status` printed on a
# rerun (it reads .env AND the key saved in Admin > Metadata), or $null when it was not asked or
# failed. A clear "set" or "none" decides. Anything else (the check failed, odd output) falls back to
# .env alone, so a missing key still gets its "Next: add a free TMDB key" line instead of the line
# silently dropping off a rerun.
function Resolve-TmdbMissing($Status, [string]$EnvKey) {
    $last = ""
    foreach ($l in @($Status)) {
        $t = "$l".Trim()
        if ($t) { $last = $t }
    }
    if ($last -eq "set") { return $false }
    if ($last -eq "none") { return $true }
    return (-not $EnvKey)
}

function Set-EnvKey([string]$key, [string]$value) {
    $lines = New-Object System.Collections.Generic.List[string]
    $found = $false
    if (Test-Path $EnvFile) {
        foreach ($line in Get-Content $EnvFile) {
            if ($line -match "^\s*$key\s*=") { $lines.Add("$key=$value"); $found = $true }
            else { $lines.Add($line) }
        }
    }
    if (-not $found) { $lines.Add("$key=$value") }
    [IO.File]::WriteAllLines($EnvFile, $lines, (New-Object Text.UTF8Encoding($false)))
}

# Registers (or re-registers) an NSSM service. Runs as $ServiceUser when the
# caller set one, otherwise as LocalSystem. When the caller set
# $script:KeepServiceAccount (an upgrade of an install whose services run as a
# Windows account), an existing service is changed in place instead of removed
# and re-created, so it keeps that account: Setup can't ask for the password again.
function Install-Svc([string]$Name, [string]$Exe, [string]$AppArgs, [string]$WorkDir, [string[]]$ExtraEnv, [string]$Desc) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $exists = [bool](Get-Service -Name $Name -ErrorAction SilentlyContinue)
    if ($exists -and $script:KeepServiceAccount -and -not $ServiceUser) {
        & $Nssm stop $Name *> $null
        & $Nssm set $Name Application $Exe *> $null
    } else {
        if ($exists) {
            & $Nssm stop $Name *> $null
            & $Nssm remove $Name confirm *> $null
        }
        & $Nssm install $Name $Exe *> $null
    }
    # The settings key is readable by every local account until it is locked, so lock it before any
    # value that can hold a secret (AppParameters, AppEnvironmentExtra) is written to it.
    $early = @()
    if ($ServiceUser) { $earlySid = Get-AccountSid $ServiceUser; if ($earlySid) { $early = @($earlySid) } }
    else { $early = @(Get-ServiceReaderSids $Name) }
    [void](Protect-ServiceParameters $Name $early)
    & $Nssm set $Name AppParameters $AppArgs *> $null
    & $Nssm set $Name AppDirectory $WorkDir *> $null
    & $Nssm set $Name DisplayName $Name *> $null
    & $Nssm set $Name Description $Desc *> $null
    & $Nssm set $Name Start SERVICE_AUTO_START *> $null
    & $Nssm set $Name AppStdout (Join-Path $LogsDir "$Name.out.log") *> $null
    & $Nssm set $Name AppStderr (Join-Path $LogsDir "$Name.err.log") *> $null
    & $Nssm set $Name AppRotateFiles 1 *> $null
    & $Nssm set $Name AppRotateOnline 1 *> $null
    & $Nssm set $Name AppRotateBytes 10485760 *> $null
    & $Nssm set $Name AppExit Default Restart *> $null
    & $Nssm set $Name AppRestartDelay 5000 *> $null
    if ($ServiceUser) {
        & $Nssm set $Name ObjectName $ServiceUser $ServicePassword *> $null
    }
    if ($ExtraEnv.Count) { & $Nssm set $Name AppEnvironmentExtra @ExtraEnv *> $null }
    $ErrorActionPreference = $prev
    if (-not (Get-Service -Name $Name -ErrorAction SilentlyContinue)) { Fail "could not register service $Name" }
    # Final lock and read-back with the account the service really runs as; any copy of a secret in
    # its settings that others can read stops Setup.
    if (-not (Protect-ServiceParameters $Name @(Get-ServiceReaderSids $Name))) { Fail "the settings of service $Name were not found in the registry" }
    Info "registered $Name"
}

function Remove-Svc([string]$Name) {
    if (-not (Get-Service -Name $Name -ErrorAction SilentlyContinue)) { return }
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    Stop-Service -Name $Name -Force -ErrorAction SilentlyContinue
    if ($Nssm -and (Test-Path $Nssm)) { & $Nssm remove $Name confirm *> $null } else { & sc.exe delete $Name | Out-Null }
    $ErrorActionPreference = $prev
    Info "removed $Name"
}

# The machine's LAN IPv4 addresses (no loopback / link-local).
function Get-LanIPv4 {
    return @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notmatch '^(127\.|169\.254\.)' -and $_.PrefixOrigin -ne "WellKnown" } |
        Select-Object -ExpandProperty IPAddress)
}

# ---------------------------------------------------------------------------
# Versions. Setup's versions are X.Y.Z, or X.Y.Z-label for a test build
# (0.1.0-batch4). Semantic versioning: a prerelease sorts below its release.
# ---------------------------------------------------------------------------
$script:SemVerRx = '^v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z.-]+)?$'

function Test-SemVer([string]$v) {
    if ([string]::IsNullOrEmpty($v)) { return $false }
    return [bool]($v -match $script:SemVerRx)
}

function ConvertTo-SemVerParts([string]$v) {
    if ([string]::IsNullOrEmpty($v) -or $v -notmatch $script:SemVerRx) { throw "not a version: '$v'" }
    $pre = @()
    if ($matches[4]) { $pre = @($matches[4] -split '\.') }
    return @{ Core = @([int]$matches[1], [int]$matches[2], [int]$matches[3]); Pre = $pre }
}

# -1, 0, or 1. Throws when either side isn't a version.
function Compare-SemVer([string]$a, [string]$b) {
    $pa = ConvertTo-SemVerParts $a
    $pb = ConvertTo-SemVerParts $b
    for ($i = 0; $i -lt 3; $i++) {
        if ($pa.Core[$i] -ne $pb.Core[$i]) {
            if ($pa.Core[$i] -lt $pb.Core[$i]) { return -1 }
            return 1
        }
    }
    if ($pa.Pre.Count -eq 0 -and $pb.Pre.Count -eq 0) { return 0 }
    if ($pa.Pre.Count -eq 0) { return 1 }
    if ($pb.Pre.Count -eq 0) { return -1 }
    $n = [Math]::Min($pa.Pre.Count, $pb.Pre.Count)
    for ($i = 0; $i -lt $n; $i++) {
        $x = [string]$pa.Pre[$i]
        $y = [string]$pb.Pre[$i]
        $xNum = $x -match '^\d+$'
        $yNum = $y -match '^\d+$'
        if ($xNum -and $yNum) {
            if ([decimal]$x -ne [decimal]$y) {
                if ([decimal]$x -lt [decimal]$y) { return -1 }
                return 1
            }
        } elseif ($xNum) { return -1 }
        elseif ($yNum) { return 1 }
        else {
            $c = [string]::CompareOrdinal($x, $y)
            if ($c -ne 0) { return [Math]::Sign($c) }
        }
    }
    return [Math]::Sign($pa.Pre.Count - $pb.Pre.Count)
}

# ---------------------------------------------------------------------------
# .env merge (install.ps1). Existing keys ALWAYS win, so an upgrade, including
# a silent one run by the updater, never blanks a setting: the contact email,
# the TMDB key, ports, library folders, secrets, anything added by hand. Keys in
# $Want that are missing get appended; the three port keys in $PortKeys are
# rewritten to the ports chosen for this run (the services are registered with
# them, so .env must match). Returns how many keys were added.
#
# $FillWhenBlank names generated secrets (ARR_WEBHOOK_SECRET, JWT_SECRET,
# STREAM_HMAC_SECRET): when the key is in .env but EMPTY (a blank line copied
# from .env.example) or still holds a CHANGE_ME placeholder, it gets the new
# value too. Any other value is never touched, so a token already pasted into
# Radarr/Sonarr/Lidarr and a real signing secret keep working across upgrades.
# ---------------------------------------------------------------------------
function Merge-EnvFile([string]$Path, $Want, [hashtable]$PortKeys, [string[]]$FillWhenBlank = @()) {
    $existing = @{}
    $lines = New-Object System.Collections.Generic.List[string]
    if (Test-Path $Path) {
        foreach ($line in Get-Content $Path) {
            $lines.Add($line)
            if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$') { $existing[$matches[1]] = $matches[2] }
        }
    } else {
        $lines.Add("# F7FIVE0 configuration. Written by setup; safe to edit.")
        $lines.Add("# Restart the F7FIVE0 services after changing anything here.")
        $lines.Add("# Every available key is documented in .env.example.")
        $lines.Add("")
    }
    for ($i = 0; $i -lt $lines.Count; $i++) {
        # $PortKeys: keys this run always writes (the ports, and DATABASE_URL on
        # a new install), whatever .env already holds.
        if ($lines[$i] -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=') {
            $key = $matches[1]
            if ($PortKeys.ContainsKey($key)) { $lines[$i] = "$key=$($PortKeys[$key])" }
        }
    }
    $added = 0
    foreach ($k in $FillWhenBlank) {
        if (-not $existing.ContainsKey($k) -or -not $Want.Contains($k) -or -not $Want[$k]) { continue }
        $current = "$($existing[$k])".Trim().Trim([char]34, [char]39)
        if ($current -ne "" -and $current -notmatch 'CHANGE_ME') { continue }
        for ($i = 0; $i -lt $lines.Count; $i++) {
            if ($lines[$i] -match ('^\s*' + [regex]::Escape($k) + '\s*=')) { $lines[$i] = "$k=$($Want[$k])"; $added++; break }
        }
    }
    foreach ($k in $Want.Keys) {
        if ($existing.ContainsKey($k)) { continue }
        if ($k -eq "DATABASE_URL" -and -not $Want[$k]) { Fail ".env has no DATABASE_URL and none could be created." }
        $lines.Add("$k=$($Want[$k])")
        $added++
    }
    [IO.File]::WriteAllLines($Path, $lines, (New-Object Text.UTF8Encoding($false)))
    return $added
}

# ---------------------------------------------------------------------------
# New install or upgrade (install.ps1; F7FIVE0.iss IsUpgrade makes the same
# test). .env alone is not enough: install.ps1 writes it partway through a first
# install, before the admin account exists, so a rerun after a first install
# that stopped must still be a new install (wizard pages, admin account).
# An install is complete when install.ps1 reached its end (it writes
# data\install-complete.json on every successful run, new install or upgrade),
# or, for installs made before that marker existed, when the F7FIVE0-API
# service is registered (install.ps1 registers it only after the admin
# account step, in every version). Uninstall removes the services; it keeps
# data\ unless -RemoveData, which deletes .env too.
# ---------------------------------------------------------------------------
$InstallCompleteMarker = "data\install-complete.json"

function Test-CompletedInstall([string]$Root, [bool]$ServiceRegistered) {
    if (-not (Test-Path -LiteralPath (Join-Path $Root ".env"))) { return $false }
    if (Test-Path -LiteralPath (Join-Path $Root $InstallCompleteMarker)) { return $true }
    return $ServiceRegistered
}

function Write-InstallComplete([string]$Root, [string]$Version) {
    $record = [ordered]@{ version = $Version; completed_at = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ") }
    [IO.File]::WriteAllText((Join-Path $Root $InstallCompleteMarker), ($record | ConvertTo-Json), (New-Object Text.UTF8Encoding($false)))
}

# The password of $User in a DATABASE_URL (postgresql+psycopg://user:pw@host/db),
# or "" when the URL is blank or is for another user. A rerun of a first install
# that stopped after .env was written reuses it: Merge-EnvFile never replaces an
# existing DATABASE_URL, so the role must keep the password .env already has.
function Get-DbUrlPassword([string]$Url, [string]$User) {
    $m = [regex]::Match("$Url".Trim().Trim([char]34, [char]39), '^postgres(?:ql)?(?:\+[A-Za-z0-9_]+)?://([^:@/]+):([^@/]*)@')
    if (-not $m.Success) { return "" }
    if ([Uri]::UnescapeDataString($m.Groups[1].Value) -ne $User) { return "" }
    return [Uri]::UnescapeDataString($m.Groups[2].Value)
}

# ---------------------------------------------------------------------------
# What is wrong with the signing secrets in an .env, as short sentences (empty
# when both are fine). The backend refuses to start in production on any of
# these (backend/app/config.py: secret_problems); Setup can only replace a blank
# or CHANGE_ME value without touching a real one, so for a short or shared
# secret it warns instead. Never returns a secret's value.
# ---------------------------------------------------------------------------
function Get-EnvSecretProblems([string]$Path) {
    $v = @{}
    if (Test-Path $Path) {
        foreach ($line in Get-Content $Path) {
            if ($line -match '^\s*(JWT_SECRET|STREAM_HMAC_SECRET)\s*=(.*)$') { $v[$matches[1]] = $matches[2].Trim().Trim([char]34, [char]39) }
        }
    }
    $problems = @()
    foreach ($k in @("JWT_SECRET", "STREAM_HMAC_SECRET")) {
        if (-not $v.ContainsKey($k) -or $v[$k] -eq "") { $problems += "$k is empty"; continue }
        if ($v[$k] -match 'CHANGE_ME') { $problems += "$k still holds the CHANGE_ME placeholder" }
        if ($v[$k].Length -lt 32) { $problems += "$k is shorter than 32 characters" }
    }
    if ($v.ContainsKey("JWT_SECRET") -and $v["JWT_SECRET"] -ne "" -and $v["JWT_SECRET"] -eq $v["STREAM_HMAC_SECRET"]) {
        $problems += "JWT_SECRET and STREAM_HMAC_SECRET are the same value"
    }
    return $problems
}

# ---------------------------------------------------------------------------
# Setup cache for rollback: <data>\updates\setup\F7FIVE0-Setup-<version>.exe.
# Setup copies itself there. Keep the installed version's copy and the newest
# one below it (the previous Setup); anything else goes. Never fatal.
# ---------------------------------------------------------------------------
function Prune-SetupCache([string]$CacheDir, [string]$InstalledVersion) {
    if (-not (Test-Path $CacheDir) -or -not (Test-SemVer $InstalledVersion)) { return }
    $copies = @()
    foreach ($f in Get-ChildItem $CacheDir -Filter "F7FIVE0-Setup-*.exe" -File -ErrorAction SilentlyContinue) {
        if ($f.Name -match '^F7FIVE0-Setup-(.+)\.exe$' -and (Test-SemVer $matches[1])) {
            $copies += [pscustomobject]@{ Version = $matches[1]; File = $f }
        }
    }
    $keep = @($InstalledVersion)
    $lower = @($copies | Where-Object { (Compare-SemVer $_.Version $InstalledVersion) -lt 0 })
    $previous = $null
    foreach ($c in $lower) {
        if ($null -eq $previous -or (Compare-SemVer $c.Version $previous.Version) -gt 0) { $previous = $c }
    }
    if ($previous) { $keep += $previous.Version }
    foreach ($c in $copies) {
        if ($keep -notcontains $c.Version) {
            Remove-Item -LiteralPath $c.File.FullName -Force -ErrorAction SilentlyContinue
            Info "removed cached Setup $($c.File.Name)"
        }
    }
}

# ---------------------------------------------------------------------------
# Leftovers of an uninstalled PostgreSQL.
#
# PostgreSQL's own uninstaller keeps the data folder on purpose, keeps the
# "postgres" Windows account, and can leave the postgresql-x64-NN service entry
# behind. A fresh install then trips over them: the installer asks for the old
# account's password (its default is the NEW superuser password, which does not
# match), cannot create a service whose name is taken, or meets a cluster it did
# not make (so the new superuser password does not work). Setup no longer runs
# that installer (F7FIVE0 unpacks its own PostgreSQL, see Get-PgPlan), so only
# Move-PgDataAside is still used (for an unfinished data\pgdata). The rest is
# kept, with its tests in installer\tests\update-verify.ps1, for diagnosing an
# install from 1.0.24 or older.
# ---------------------------------------------------------------------------
function Get-ServiceExePath([string]$PathName) {
    if (-not $PathName) { return "" }
    $p = $PathName.Trim()
    if ($p.StartsWith('"')) {
        $end = $p.IndexOf('"', 1)
        if ($end -gt 0) { return $p.Substring(1, $end - 1) }
        return $p.Trim('"')
    }
    $m = [regex]::Match($p, '^(.+?\.exe)(\s|$)', 'IgnoreCase')
    if ($m.Success) { return $m.Groups[1].Value }
    return ($p -split '\s+')[0]
}

function Test-ProgramExists([string]$Exe) {
    return [bool]($Exe -and (Test-Path -LiteralPath $Exe -PathType Leaf))
}

# Services named postgresql* whose program is gone: the PostgreSQL they ran was
# uninstalled. $Services has the Win32_Service shape (Name, PathName, StartName).
function Find-OrphanPgServices($Services) {
    return @($Services | Where-Object { $_.Name -like "postgresql*" } |
        Where-Object { -not (Test-ProgramExists (Get-ServiceExePath $_.PathName)) })
}

# True when no service whose program still exists logs on as $Account.
function Test-PgAccountOrphan($Services, [string]$Account = "postgres") {
    $pattern = '(^|\\)' + [regex]::Escape($Account) + '$'
    $live = @($Services | Where-Object { $_.StartName -match $pattern } |
        Where-Object { Test-ProgramExists (Get-ServiceExePath $_.PathName) })
    return ($live.Count -eq 0)
}

# <Root>\<version>\data folders that hold a cluster (a PG_VERSION file) with no
# psql.exe beside them in <version>\bin. Root is Program Files\PostgreSQL.
function Find-PgLeftoverDataDirs([string]$Root) {
    $found = @()
    foreach ($v in @(Get-ChildItem -LiteralPath $Root -Directory -ErrorAction SilentlyContinue)) {
        $data = Join-Path $v.FullName "data"
        if ((Test-Path -LiteralPath (Join-Path $data "PG_VERSION")) -and -not (Test-Path -LiteralPath (Join-Path $v.FullName "bin\psql.exe"))) {
            $found += $data
        }
    }
    return $found
}

# Rename (never delete) an old data folder to <data>.f7five0-old-<stamp>.
function Move-PgDataAside([string]$DataDir, [string]$Stamp) {
    $to = "$DataDir.f7five0-old-$Stamp"
    Move-Item -LiteralPath $DataDir -Destination $to -ErrorAction Stop
    return $to
}
# ---------------------------------------------------------------------------
# Fast first install: zips, the VC++ runtime, F7FIVE0's own PostgreSQL
# ---------------------------------------------------------------------------
# Unpacks a zip (or a .nupkg, which is a zip) into $dest with Windows' own
# tar.exe (bsdtar, in every Windows 10 1803 and later; Setup needs 1809). It is
# about 3x faster than Expand-Archive under Windows PowerShell 5.1, and it can
# unpack only some folders ($members, paths inside the zip such as
# "pgsql/bin"): the PostgreSQL zip holds 21,979 files and the server needs 1,636.
# Falls back to Expand-Archive (everything) when tar.exe is missing or fails.
function Expand-Zip([string]$zip, [string]$dest, [string[]]$members = @()) {
    if (-not (Test-Path -LiteralPath $dest)) { New-Item -ItemType Directory -Path $dest | Out-Null }
    $tar = Join-Path $env:SystemRoot "System32\tar.exe"
    if (Test-Path -LiteralPath $tar) {
        $prev = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            $out = & $tar -xf $zip -C $dest @members 2>&1
            $rc = $LASTEXITCODE
        } finally { $ErrorActionPreference = $prev }
        if ($rc -eq 0) { return }
        Warn ("tar.exe could not unpack {0} (exit {1}: {2}); unpacking it with Expand-Archive instead" -f (Split-Path $zip -Leaf), $rc, ("$out".Trim()))
    }
    # Expand-Archive only takes a .zip name.
    $src = $zip
    if ([IO.Path]::GetExtension($zip) -ne ".zip") {
        $src = Join-Path $env:TEMP ("f7five0-unzip-{0}.zip" -f [guid]::NewGuid().ToString("N"))
        Copy-Item -LiteralPath $zip $src -Force
    }
    try { Expand-Archive -Path $src -DestinationPath $dest -Force }
    finally { if ($src -ne $zip) { Remove-Item -Force $src -ErrorAction SilentlyContinue } }
}

# True when the Visual C++ 2015-2022 x64 runtime must be installed: it is not
# installed, or its version is older than $minVersion. $installedFlag and
# $version are the Installed and Version values of
# HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\X64 (Version looks
# like "v14.51.36247.00"). Pure; tested by tests\fast-install.Tests.ps1.
function Test-VcRuntimeNeeded([string]$installedFlag, [string]$version, [string]$minVersion) {
    if ("$installedFlag" -ne "1") { return $true }
    $v = "$version".Trim().TrimStart("v", "V")
    $have = $null
    $want = $null
    if (-not [version]::TryParse($v, [ref]$have)) { return $true }
    if (-not [version]::TryParse("$minVersion", [ref]$want)) { return $false }
    return ($have -lt $want)
}

# What Setup does about PostgreSQL. F7FIVE0 runs its own PostgreSQL: binaries
# in runtime\pgsql, the cluster in data\pgdata, the service F7FIVE0-Postgres on
# 127.0.0.1. Every new install uses it, even on a PC that already has another
# PostgreSQL (so Setup never needs that one's password). An install from before
# this (1.0.24 and older) used a system PostgreSQL from the EnterpriseDB
# installer; an upgrade of one of those keeps it ("legacy") and touches nothing.
# A data\pgdata folder means F7FIVE0's own cluster exists (also after an
# uninstall that kept data\, followed by a reinstall), so the binaries and the
# service are put back around it and initdb never runs over it.
# Returns @{ Mode = "private"|"legacy"; Extract; Init; Register } (booleans).
# Pure; tested by tests\fast-install.Tests.ps1.
function Get-PgPlan([bool]$isUpgrade, [bool]$hasPgData, [bool]$hasBinaries, [string]$binVersion, [string]$wantVersion, [bool]$hasService) {
    $private = (-not $isUpgrade) -or $hasPgData
    if (-not $private) { return @{ Mode = "legacy"; Extract = $false; Init = $false; Register = $false } }
    return @{
        Mode     = "private"
        Extract  = (-not $hasBinaries) -or ("$binVersion" -ne "$wantVersion")
        Init     = (-not $hasPgData)
        Register = (-not $hasService)
    }
}

# The folder that holds pg_dump.exe, pg_restore.exe and psql.exe for this
# install: F7FIVE0's own runtime\pgsql\bin first, else the newest
# Program Files\PostgreSQL\<version>\bin (installs from 1.0.24 and older), else
# "" (look on PATH).
function Find-PgBinDir([string]$installDir) {
    $own = Join-Path $installDir "runtime\pgsql\bin"
    if (Test-Path -LiteralPath (Join-Path $own "pg_dump.exe")) { return $own }
    $roots = @(Get-ChildItem "$env:ProgramFiles\PostgreSQL" -Directory -ErrorAction SilentlyContinue | Sort-Object { [int]($_.Name -replace '\D', '0') } -Descending)
    foreach ($r in $roots) {
        $b = Join-Path $r.FullName "bin"
        if (Test-Path -LiteralPath (Join-Path $b "pg_dump.exe")) { return $b }
    }
    return ""
}

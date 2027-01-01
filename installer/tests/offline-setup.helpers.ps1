# Helpers for offline-setup.Tests.ps1. Dot-source inside each It:
#   . (Join-Path $PSScriptRoot "offline-setup.helpers.ps1")
# ASCII only. PowerShell 5.1 compatible.

function Assert-That($cond, [string]$msg) {
    if (-not $cond) { throw "ASSERT FAILED: $msg" }
}

function New-TestWork {
    $w = Join-Path $env:TEMP ("f7-offline-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $w | Out-Null
    return $w
}

function New-TestFile([string]$path, [string]$text) {
    $dir = Split-Path -Parent $path
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
    [IO.File]::WriteAllText($path, $text, (New-Object Text.ASCIIEncoding))
    return (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToUpperInvariant()
}

function ConvertTo-FileUrl([string]$path) {
    return ([Uri]("file:///" + ($path -replace '\\', '/'))).AbsoluteUri
}

# A zip shaped like EnterpriseDB's PostgreSQL zip (a pgsql\ root with bin, lib,
# share and bulky folders the server does not need).
function New-FakePgZip([string]$zipPath, [string]$work) {
    $root = Join-Path $work "fakepg"
    $null = New-TestFile (Join-Path $root "pgsql\bin\postgres.exe") "fake postgres"
    $null = New-TestFile (Join-Path $root "pgsql\bin\initdb.exe") "fake initdb"
    $null = New-TestFile (Join-Path $root "pgsql\lib\libpq.dll") "fake libpq"
    $null = New-TestFile (Join-Path $root "pgsql\share\postgres.bki") "fake bki"
    $null = New-TestFile (Join-Path $root "pgsql\share\timezone\UTC") "fake tz"
    $null = New-TestFile (Join-Path $root "pgsql/doc/big.html") "docs nobody needs"
    # The zip root, where EnterpriseDB keeps its licence notices (the prefixes bin, lib and share drop them).
    $null = New-TestFile (Join-Path $root "pgsql/server_license.txt") "fake PostgreSQL License"
    $null = New-TestFile (Join-Path $root "pgsql/commandlinetools_3rd_party_licenses.txt") "fake third-party licences"
    $null = New-TestFile (Join-Path $root "pgsql/pgAdmin_license.txt") "pgadmin licence, not bundled"
    $null = New-TestFile (Join-Path $root "pgsql\pgAdmin 4\pgadmin.exe") "pgadmin"
    $null = New-TestFile (Join-Path $root "pgsql\StackBuilder\sb.exe") "stackbuilder"
    # Entry names with "/" like a real zip (Windows PowerShell 5.1's CreateFromDirectory writes backslashes).
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $rootFull = (Resolve-Path -LiteralPath $root).Path.TrimEnd("\") + "\"
    $fs = New-Object IO.FileStream($zipPath, [IO.FileMode]::CreateNew)
    try {
        $za = New-Object IO.Compression.ZipArchive($fs, [IO.Compression.ZipArchiveMode]::Create, $false)
        try {
            foreach ($f in Get-ChildItem -LiteralPath $root -Recurse -File) {
                $name = $f.FullName.Substring($rootFull.Length).Replace("\", "/")
                $e = $za.CreateEntry($name, [IO.Compression.CompressionLevel]::Optimal)
                $o = $e.Open()
                try { $b = [IO.File]::ReadAllBytes($f.FullName); $o.Write($b, 0, $b.Length) } finally { $o.Dispose() }
            }
        } finally { $za.Dispose() }
    } finally { $fs.Dispose() }
}

function Get-ZipNames([string]$zipPath) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $z = [IO.Compression.ZipFile]::OpenRead($zipPath)
    try { return @($z.Entries | Where-Object { -not $_.FullName.EndsWith("/") } | ForEach-Object { $_.FullName } | Sort-Object) }
    finally { $z.Dispose() }
}

# Parsed command names in a script, for the static checks.
function Get-ScriptCalls([string]$path, [string]$commandName) {
    $tokens = $null; $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($path, [ref]$tokens, [ref]$errors)
    if ($errors -and $errors.Count -gt 0) { throw "$path does not parse: $($errors[0].Message)" }
    return @($ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.CommandAst] -and $n.GetCommandName() -eq $commandName }, $true))
}

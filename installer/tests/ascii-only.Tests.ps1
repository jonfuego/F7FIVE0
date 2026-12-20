# Pester test: every .ps1, .psm1 and .psd1 under installer\ (tests\ included) and every scripts\*.ps1 is ASCII-only or starts
# with a UTF-8 BOM. Windows PowerShell 5.1 reads a BOM-less file as the ANSI
# code page, so a UTF-8 em dash inside a string ends the string and the file
# stops parsing (install.ps1 line 1092 in 2aa915d: 9 parse errors).
#
# Works in Pester 3 and Pester 5 (Describe / It / Should only). Reads bytes
# only; runs nothing. Needs no admin rights.
# Run: Invoke-Pester installer\tests\ascii-only.Tests.ps1
# Windows PowerShell 5.1 compatible, ASCII only.

function Get-NonAsciiReport([string]$path) {
    $bytes = [IO.File]::ReadAllBytes($path)
    if ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) { return @() }
    $line = 1
    $hits = @()
    foreach ($b in $bytes) {
        if ($b -eq 10) { $line++ }
        elseif ($b -gt 127 -and $hits -notcontains $line) { $hits += $line }
    }
    return $hits
}

$root = Join-Path $PSScriptRoot "..\.."
$files = @(Get-ChildItem -Path (Join-Path $root "installer") -Recurse -File -Include "*.ps1", "*.psm1", "*.psd1") + @(Get-ChildItem -Path (Join-Path $root "scripts\*.ps1") -File)

Describe "PowerShell scripts are safe for Windows PowerShell 5.1" {
    It "finds the installer and release scripts" {
        $files.Count | Should BeGreaterThan 10
    }
    foreach ($f in $files) {
        It "$($f.Name) has no non-ASCII bytes unless it starts with a BOM" {
            $hits = @(Get-NonAsciiReport $f.FullName)
            $msg = "$($f.FullName): non-ASCII on line(s) " + ($hits -join ",")
            if ($hits.Count -gt 0) { Write-Host $msg }
            $hits.Count | Should Be 0
        }
    }
}

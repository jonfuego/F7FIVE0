# Pester tests for Setup's finish-page TMDB line (Resolve-TmdbMissing in common.ps1 and how install.ps1
# uses it). A rerun used to drop "Next: add a free TMDB key" whenever the backend check could not
# answer; now .env decides in that case, and a clear "set" or "none" from the backend wins.
#
# Works in Pester 3 and Pester 5 (Describe / It / Should only). Loads the function from common.ps1's
# AST, so nothing runs the installer. Needs no admin rights.
# Run: Invoke-Pester installer\tests\tmdb-finish-line.Tests.ps1
# Windows PowerShell 5.1 compatible, ASCII only.

function Get-FunctionText([string]$file, [string]$name) {
    $path = Join-Path $PSScriptRoot ("..\" + $file)
    $tokens = $null; $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($path, [ref]$tokens, [ref]$errors)
    $fn = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name }, $true) | Select-Object -First 1
    if (-not $fn) { throw "function $name not found in $file" }
    return $fn.Extent.Text
}

Describe "Resolve-TmdbMissing" {
    It "a clear none from the backend means missing, even if .env has a stale value" {
        . ([scriptblock]::Create((Get-FunctionText "common.ps1" "Resolve-TmdbMissing")))
        (Resolve-TmdbMissing @("none") "") | Should Be $true
    }
    It "a clear set from the backend means present, even if .env is empty (a key saved in Admin > Metadata)" {
        . ([scriptblock]::Create((Get-FunctionText "common.ps1" "Resolve-TmdbMissing")))
        (Resolve-TmdbMissing @("set") "") | Should Be $false
    }
    It "reads the last non-empty line, so a stray line before it does not hide the answer" {
        . ([scriptblock]::Create((Get-FunctionText "common.ps1" "Resolve-TmdbMissing")))
        (Resolve-TmdbMissing @("some warning", "none", "") "") | Should Be $true
    }
    It "when the check could not answer, an empty .env still shows the line (the rerun bug)" {
        . ([scriptblock]::Create((Get-FunctionText "common.ps1" "Resolve-TmdbMissing")))
        (Resolve-TmdbMissing $null "") | Should Be $true
        (Resolve-TmdbMissing @() "") | Should Be $true
        (Resolve-TmdbMissing @("Traceback ...") "") | Should Be $true
    }
    It "when the check could not answer, a key in .env hides the line" {
        . ([scriptblock]::Create((Get-FunctionText "common.ps1" "Resolve-TmdbMissing")))
        (Resolve-TmdbMissing $null "abc123") | Should Be $false
    }
}

Describe "install.ps1 finish page" {
    $text = Get-Content (Join-Path $PSScriptRoot "..\install.ps1") -Raw
    It "decides through Resolve-TmdbMissing" {
        ($text -match 'Resolve-TmdbMissing \$tmdbStatus') | Should Be $true
    }
    It "no longer leaves the line out when the backend check fails" {
        ($text -match '\$tmdbMissing = \$false') | Should Be $false
    }
}

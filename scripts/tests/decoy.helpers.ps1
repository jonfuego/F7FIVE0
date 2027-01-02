# Planted-module fixtures for module-loading.Tests.ps1 (dot-sourced inside each It). Not a test file. ASCII only.
# Windows PowerShell 5.1 and pwsh 7, Pester 3.4 and 5.1.

# A folder of fake modules. $modules maps a module name to the function names it exports. Every fake function appends a
# line to the file named by the F7DECOY_MARKER environment variable and then throws, so a script that loaded one shows it
# twice: a marker line and a failure. Returns the folder to put FIRST on the child's PSModulePath.
function New-DecoyModules([string]$root, [hashtable]$modules) {
    $dir = Join-Path $root "decoy-modules"
    $tpl = @'
function __FN__ {
    [System.IO.File]::AppendAllText($env:F7DECOY_MARKER, 'decoy __MOD__ __FN__' + [Environment]::NewLine)
    throw 'decoy module __MOD__ was loaded'
}

'@
    foreach ($name in $modules.Keys) {
        $md = Join-Path $dir $name
        New-Item -ItemType Directory -Path $md -Force | Out-Null
        $body = ""
        foreach ($fn in $modules[$name]) { $body += $tpl.Replace("__FN__", $fn).Replace("__MOD__", $name) }
        $body += "Export-ModuleMember -Function *" + [Environment]::NewLine
        Set-Content -LiteralPath (Join-Path $md ($name + ".psm1")) -Value $body -Encoding ASCII
    }
    return $dir
}

# PSModulePath for a child: the fake modules first, then the Windows PowerShell 5.1 System32 folder.
function Get-DecoyModulePath([string]$decoyDir) {
    $sys = Join-Path (Join-Path (Join-Path ([Environment]::SystemDirectory) "WindowsPowerShell") "v1.0") "Modules"
    return ($decoyDir + ";" + $sys)
}

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$repository = Split-Path $PSScriptRoot -Parent
$testRoot = Join-Path ([IO.Path]::GetTempPath()) ("adam skills " + [guid]::NewGuid().ToString('N'))
$testCount = 0
[void][IO.Directory]::CreateDirectory($testRoot)

function Assert-Check {
    param([bool]$Condition, [string]$Label)
    if (!$Condition) { throw "Assertion failed: $Label" }
    $script:testCount++
}

function Assert-Rejected {
    param([scriptblock]$Action, [string]$Pattern)
    $message = ''
    try { $null = & $Action }
    catch { $message = $_.Exception.Message; $failure = $_.ScriptStackTrace }
    if ($message -and $message -notmatch $Pattern) { Write-Host $failure }
    if (!$message -or $message -notmatch $Pattern) { throw "Expected rejection /$Pattern/, got '$message'" }
    $script:testCount++
}

function Write-Fixture {
    param([string]$Path, [string]$Value)
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($Path))
    [IO.File]::WriteAllText($Path, $Value)
}

function New-TestSkill {
    param([string]$Repo, [string]$Name, [string]$Description = '测试包')
    $folder = Join-Path $Repo "skills/$Name"
    Write-Fixture (Join-Path $folder 'SKILL.md') "---`nname: $Name`ndescription: $Description`n---`n# $Name`n"
    return $folder
}

function Complete-Checks {
    param([string]$Suite)
    Write-Host "$Suite / PowerShell $($PSVersionTable.PSVersion): $script:testCount checks passed."
}

function Remove-Fixture {
    $full = [IO.Path]::GetFullPath($testRoot)
    $parent = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd([char[]]'\/')
    if ([IO.Path]::GetDirectoryName($full) -ne $parent -or
        [IO.Path]::GetFileName($full) -notmatch '^adam skills [0-9a-f]{32}$' -or
        ([IO.File]::GetAttributes($full) -band [IO.FileAttributes]::ReparsePoint)) { throw 'Unsafe test directory' }
    Remove-Item -LiteralPath $full -Recurse -Force
}

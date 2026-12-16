. (Join-Path $PSScriptRoot 'TestLib.ps1')
$previous = $env:USERPROFILE
try {
    $env:USERPROFILE = Join-Path $testRoot '测试用户'
    $target = Join-Path $env:USERPROFILE '.agents/skills'
    $repo = Join-Path $testRoot 'skills repo'
    $caller = Join-Path $testRoot 'outside'
    foreach ($dir in $caller,$repo,$env:USERPROFILE) { [void][IO.Directory]::CreateDirectory($dir) }
    foreach ($file in 'skills.cmd','install.ps1','update.ps1','scripts') {
        Copy-Item -LiteralPath (Join-Path $repository $file) -Destination $repo -Recurse
    }
    $null = New-TestSkill $repo 'first'
    $null = New-TestSkill $repo 'second'
    $null = New-TestSkill $repo 'third'
    $cli = Join-Path $repo 'skills.cmd'
    $shell = [Diagnostics.Process]::GetCurrentProcess().MainModule.FileName
    $launcher = Join-Path $repo 'scripts/Invoke-AdamCli.ps1'

    function Invoke-CheckCli {
        param([string[]]$Tokens, [switch]$ExpectError, [switch]$Native)
        $ErrorActionPreference='Continue'
        if ($Native) { $output = & $shell -NoLogo -NonInteractive -NoProfile -ExecutionPolicy Bypass -File $launcher @Tokens 2>&1 }
        else { $output = & $cli @Tokens 2>&1 }
        $code = $LASTEXITCODE
        Assert-Check (($code -ne 0) -eq [bool]$ExpectError) "Exit code $code for $Tokens. $output"
        return ($output -join "`n")
    }
    Push-Location $caller
    try {
        foreach ($command in 'help','--help','-h','/?') {
            Assert-Check ((Invoke-CheckCli $command) -match 'install') "Help $command"
        }
        Assert-Check ((Invoke-CheckCli) -match 'Adam Skills') 'Default help'
        $listing = Invoke-CheckCli list
        Assert-Check ($listing -match 'first' -and $listing -match 'second') 'List from outside repository'
        Assert-Check ((Invoke-CheckCli @('install','--preview','first') -Native) -match 'WouldInstall') 'Native preview'
        foreach ($case in @('no-such-command','list --preview','help name','update first','update --all',
                            'install','install missing','install --preview','install --force','install --all first',
                            'install --all --all','install --preview --preview first','install ../first','install FIRST')) {
            $null = Invoke-CheckCli ($case.Split(' ')) -ExpectError -Native
        }
        $null = Invoke-CheckCli @('install','--all','first') -ExpectError
        Assert-Check (!(Test-Path -LiteralPath $target)) 'No writes for help/list/preview/invalid invocations'
        $result = Invoke-CheckCli @('install','first','second')
        Assert-Check ($result -match 'first: Installed' -and $result -match 'second: Installed') 'Install multiple'
        Assert-Check (!(Test-Path (Join-Path $target 'third'))) 'Only requested skills'
        $result = Invoke-CheckCli @('install','--all') -Native
        Assert-Check ($result -match 'first: Skipped' -and $result -match 'third: Installed') 'Install all'
        Assert-Check (Test-Path (Join-Path $target 'third/.adam-install.json')) 'Receipt created'

        # Inject a module-local fake Git into this isolated fixture. Both the
        # initial launcher and the next PowerShell process use the same fixture.
        $mock = @'

function git {
    $script:LASTEXITCODE = 0
    $query = $args[3..($args.Count-1)] -join ' '
    switch ($query) {
        'rev-parse --show-toplevel' { $args[2] }
        'remote get-url origin' { 'https://github.com/AdamWen95/adam-skills.git' }
        'branch --show-current' { 'main' }
        'rev-parse --verify HEAD' { 'c' * 40 }
        'rev-parse --abbrev-ref --symbolic-full-name @{u}' { 'origin/main' }
        'status --porcelain --untracked-files=all' {}
        'rev-list --left-right --count HEAD...origin/main' { '0 0' }
        'fetch --no-tags origin refs/heads/main:refs/remotes/origin/main' {
            [IO.File]::AppendAllText((Join-Path $args[2] 'calls.txt'), 'fetch')
        }
        default { throw "Unexpected operation $query" }
    }
}
'@
        [IO.File]::AppendAllText((Join-Path $repo 'scripts/AdamUpdate.psm1'), $mock)
        $null = New-TestSkill $repo 'first' 'Version 2'
        $fetchLog = Join-Path $repo 'calls.txt'
        $installed = Join-Path $target 'first/SKILL.md'
        Assert-Check ((Invoke-CheckCli @('update','--preview')) -match 'WouldUpdate') 'Preview routes through update'
        Assert-Check (!(Test-Path -LiteralPath $fetchLog)) 'Preview never fetches'
        Assert-Check (![IO.File]::ReadAllText($installed).Contains('Version 2')) 'Preview never writes'
        Assert-Check ((Invoke-CheckCli update -Native) -match 'first: Updated') 'Fresh process returns sync status'
        Assert-Check ([IO.File]::ReadAllText($fetchLog) -eq 'fetch') 'Fetch only once'
        Assert-Check ([IO.File]::ReadAllText($installed).Contains('Version 2')) 'Reloaded script updates existing installation'
        Push-Location $repo
        try {
            $short = & .\skills list
            Assert-Check ($LASTEXITCODE -eq 0 -and ($short -join ' ') -match 'third') 'Short command resolves to skills.cmd'
        } finally { Pop-Location }
    } finally { Pop-Location }
    Complete-Checks 'Cli'
} finally {
    $env:USERPROFILE = $previous
    Remove-Fixture
}

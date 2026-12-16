. (Join-Path $PSScriptRoot 'TestLib.ps1')
try {
    $module = Import-Module (Join-Path $repository 'scripts/AdamSkills.psm1') -Force -PassThru
    $repo = Join-Path $testRoot '仓库'
    $target = Join-Path $testRoot 'profile/.agents/skills'
    $src = New-TestSkill $repo 'demo'
    $dst = Join-Path $target 'demo'
    $record = Join-Path $dst '.adam-install.json'
    $null = New-TestSkill (Join-Path $repo 'templates') 'not-installable'
    $null = New-TestSkill (Join-Path $repo 'skills/extra') 'nested'
    Assert-Check (@(Get-AdamSkillCatalog $repo).Count -eq 1) 'Only direct skills are installable'
    foreach ($example in @(
        @('"hash # text" # comment', 'hash # text'),
        @("'It''s here'", "It's here"),
        @('Plain text # comment', 'Plain text'),
        @("|-`n  甲`n  乙", "甲`n乙"),
        @(">`n  A`n  B", "A B`n"),
        @(">-`n  A`n`n  B", "A`nB")
    )) {
        $null = New-TestSkill $repo 'demo' $example[0]
        Assert-Check ((Get-AdamSkillCatalog $repo).Description -ceq $example[1]) "Scalar $($example[0])"
    }
    foreach ($bad in @('', 'null', 'true', '123', '[]', '{a: 1}', '*alias', '&a abc', '# missing',
                         '" "', '>-', '|2', 'abc: def', "ab`n  cd", "ab`ndescription: cd", "ab`nname: demo")) {
        $null = New-TestSkill $repo 'demo' $bad
        Assert-Rejected { Get-AdamSkillCatalog $repo } 'Invalid skill metadata'
    }
    $null = New-TestSkill $repo 'demo'
    Write-Fixture (Join-Path $src 'scripts/子目录/action.py') 'content'
    [void][IO.Directory]::CreateDirectory((Join-Path $src 'empty'))
    foreach ($bad in '..','/demo','Demo','a--b','demo\..\bad','aux','com1',('a' * 64)) {
        Assert-Rejected { Invoke-AdamInstall $repo $target $bad } 'Invalid skill name'
    }
    foreach ($path in $repo,(Join-Path $repo 'self'),$testRoot) {
        Assert-Rejected { Invoke-AdamInstall $repo $path demo } 'overlap'
    }
    Assert-Check ((Invoke-AdamInstall $repo $target demo -Preview).Status -eq 'WouldInstall') 'Preview status'
    Assert-Check (!(Test-Path $target)) 'Preview leaves target absent'
    Assert-Rejected { Invoke-AdamInstall $repo $target @('demo','missing') } 'Unknown skill'
    Assert-Check (!(Test-Path $target)) 'No partial install after preflight conflict'
    foreach ($badFile in '.adam-install.json','.env','scripts/__pycache__/module.pyc') {
        $path = Join-Path $src $badFile
        Write-Fixture $path 'unwanted'
        Assert-Rejected { Invoke-AdamInstall $repo $target demo } 'local or reserved'
        Remove-Item -LiteralPath $path
    }
    [IO.Directory]::Delete((Join-Path $src 'scripts/__pycache__'))
    $result = @(Invoke-AdamInstall $repo $target @('demo','demo'))
    Assert-Check ($result.Count -eq 1 -and $result[0].Status -ceq 'Installed') 'Install exactly once'
    $receipt = [IO.File]::ReadAllText($record)
    $state = $receipt | ConvertFrom-Json
    Assert-Check ($state.repository -ceq 'https://github.com/AdamWen95/adam-skills.git') 'GitHub ownership'
    Assert-Check ($state.skill -eq 'demo' -and $state.schemaVersion -eq 1) 'Receipt identity'
    Assert-Check ([IO.Directory]::Exists((Join-Path $dst 'empty'))) 'Empty folders preserved'
    $installedFile = Join-Path $dst 'scripts/子目录/action.py'
    Assert-Check ([IO.File]::ReadAllText($installedFile) -eq 'content') 'Nested file copied'
    Assert-Check ((Invoke-AdamInstall $repo $target demo).Status -eq 'Skipped') 'Identical install skipped'

    $unmanaged = Join-Path $target 'other'
    $null = New-TestSkill $repo 'other'
    Write-Fixture (Join-Path $unmanaged 'SKILL.md') 'mine'
    Assert-Rejected { Invoke-AdamInstall $repo $target other } 'Not managed'
    Assert-Check ([IO.File]::ReadAllText((Join-Path $unmanaged 'SKILL.md')) -eq 'mine') 'Unmanaged file unchanged'
    Assert-Check ((@(Get-AdamInstalledSkillNames $target) -join ',') -eq 'demo') 'Discover only owned skills'
    foreach ($bad in @('invalid-json','{}',$receipt.Replace('AdamWen95','elsewhere'),$receipt.Replace('action.py','../other'))) {
        Write-Fixture $record $bad
        Assert-Rejected { Invoke-AdamInstall $repo $target demo } 'record'
    }
    Write-Fixture $record $receipt
    $extra = Join-Path $dst 'added.txt'
    Write-Fixture $extra 'local'
    Assert-Rejected { Invoke-AdamInstall $repo $target demo } 'Local changes'
    Remove-Item -LiteralPath $extra
    Write-Fixture $installedFile 'changed'
    Assert-Rejected { Invoke-AdamInstall $repo $target demo -Preview } 'Local changes'
    Assert-Check ([IO.File]::ReadAllText($installedFile) -eq 'changed') 'No user change lost'
    Remove-Item -LiteralPath $installedFile
    Assert-Rejected { Invoke-AdamInstall $repo $target demo } 'Local changes'
    Write-Fixture $installedFile 'content'
    Remove-Item -LiteralPath (Join-Path $src 'scripts/子目录/action.py')
    Write-Fixture (Join-Path $src 'new.md') 'updated'
    Assert-Check ((Invoke-AdamInstall $repo $target demo -Preview).Status -eq 'WouldUpdate') 'Update preview'
    Assert-Check ([IO.File]::Exists($installedFile)) 'Update preview preserves files'
    Assert-Check ((Invoke-AdamInstall $repo $target demo).Status -eq 'Updated') 'Updated'
    Assert-Check (![IO.File]::Exists($installedFile)) 'Removed upstream file absent'
    Assert-Check ([IO.File]::ReadAllText((Join-Path $dst 'new.md')) -eq 'updated') 'Updated content'
    $null = New-TestSkill $repo 'demo' 'version 3'
    & $module {
        function script:Move-AdamDirectory($From,$To) {
            if ([IO.Path]::GetFileName($From) -eq 'new') { throw 'simulated rename failure' }
            [IO.Directory]::Move($From,$To)
        }
    }
    Assert-Rejected { Invoke-AdamInstall $repo $target demo } 'simulated rename failure'
    Assert-Check (![IO.File]::ReadAllText((Join-Path $dst 'SKILL.md')).Contains('version 3')) 'Previous version restored'
    $link = Join-Path $src 'linked'
    $null = New-Item -ItemType Junction -Path $link -Target $unmanaged
    try { Assert-Rejected { Invoke-AdamInstall $repo $target demo } 'Link' }
    finally { [IO.Directory]::Delete($link) }
    Complete-Checks 'Install'
} finally { Remove-Fixture }

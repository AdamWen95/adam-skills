. (Join-Path $PSScriptRoot 'TestLib.ps1')
try {
    Import-Module (Join-Path $repository 'scripts/AdamSkills.psm1') -Force
    Import-Module (Join-Path $repository 'scripts/AdamUpdate.psm1') -Force
    $target = Join-Path $testRoot 'home/skills'
    $repo = Join-Path $testRoot 'repo'
    $null = New-TestSkill $repo 'new-skill'
    $null = New-TestSkill $repo 'existing'
    $null = New-TestSkill $repo 'retired'
    $null = Invoke-AdamInstall $repo $target @('existing','retired')
    [IO.Directory]::Move((Join-Path $repo 'skills/retired'), (Join-Path $repo 'archived'))
    $null = New-TestSkill $repo 'existing' '第二版'
    Write-Fixture (Join-Path $target 'external/SKILL.md') 'outsider'
    $url = 'https://github.com/AdamWen95/adam-skills.git'
    foreach ($origin in $url,$url.Substring(0,$url.Length-4),'git@github.com:AdamWen95/adam-skills.git','ssh://git@github.com/AdamWen95/adam-skills') {
        Assert-Check (Test-AdamOrigin $origin) 'Expected GitHub URL'
    }
    foreach ($origin in 'https://github.com/other/adam-skills','https://example.org/AdamWen95/adam-skills.git',
                       'https://github.com/AdamWen95/adam-skills-other','file://unexpected') {
        Assert-Check (!(Test-AdamOrigin $origin)) 'Wrong remote rejected'
    }

    # No Git repository is created for these tests. Record every requested operation.
    function New-Scenario {
        $script:fixture = @{
            Root=$repo; Url=$url; Head='a'*40; Branch='main'; Track='origin/main'; Status=''
            Relation='0 0'; Fetched='0 1'; FetchError=''; MergeFails=$false; Stale=$false
            Calls=@(); Syncs=@(); Reload=$null
        }
    }
    $git = {
        param($root, $arguments)
        $request = $arguments -join ' '
        $fixture.Calls += $request
        $code = 0
        $reply = switch ($request) {
            'rev-parse --show-toplevel' { $fixture.Root }
            'remote get-url origin' { $fixture.Url }
            'branch --show-current' { $fixture.Branch }
            'rev-parse --verify HEAD' { if (!$fixture.Head) { $code=1 }; $fixture.Head }
            'rev-parse --abbrev-ref --symbolic-full-name @{u}' { $fixture.Track }
            'status --porcelain --untracked-files=all' { $fixture.Status }
            'rev-list --left-right --count HEAD...origin/main' { $fixture.Relation }
            'fetch --no-tags origin refs/heads/main:refs/remotes/origin/main' {
                if ($fixture.FetchError) { $code=1; $fixture.FetchError }
                else { $fixture.Relation=$fixture.Fetched }
            }
            'merge --ff-only --no-edit origin/main' {
                if ($fixture.MergeFails) { $code=1 }
                elseif (!$fixture.Stale) { $fixture.Relation='0 0'; $fixture.Head='b'*40 }
            }
            default { throw "Unexpected Git command $request" }
        }
        [pscustomobject]@{ExitCode=$code; Output=$reply}
    }
    $reload = { param($root,$dest,$head) $fixture.Reload=$head }
    $sync = { param($root,$dest,$preview) $fixture.Syncs += $preview }
    $params = @{RepositoryRoot=$repo; SkillsRoot=$target; GitRunner=$git; RestartRunner=$reload; SyncRunner=$sync}
    New-Scenario
    Invoke-AdamUpdate @params -Preview
    Assert-Check (!($fixture.Calls -match '^(fetch|merge)')) 'Preview never fetches or merges'
    Assert-Check ($fixture.Syncs.Count -eq 1 -and $fixture.Syncs[0] -and !$fixture.Reload) 'Preview only'
    foreach ($case in @(
        @('Root',$testRoot,'根目录'), @('Url','https://example.invalid/test','GitHub'),
        @('Track','fork/main','跟踪'), @('Branch','feature','main 分支'),
        @('Head','','尚无提交'), @('Head','wrong','标识'),
        @('Status','?? file','工作区'), @('Relation','1 0','未推送'),
        @('Relation','1 1','分叉'), @('Relation','bad','分支关系')
    )) {
        New-Scenario
        $fixture[$case[0]]=$case[1]
        Assert-Rejected { Invoke-AdamUpdate @params } $case[2]
        Assert-Check (!($fixture.Calls -match '^(fetch|merge)') -and !$fixture.Syncs.Count) "Preflight $($case[0])"
    }
    foreach ($case in @(
        @('authentication failed','认证失败'), @('Could not resolve host','无法连接'),
        @("couldn't find remote ref",'没有 main'), @('unclassified','获取 origin/main')
    )) {
        New-Scenario
        $fixture.FetchError = $case[0] + ' REDACTED-FIXTURE'
        try { Invoke-AdamUpdate @params; throw 'Unexpected fetch success' }
        catch {
            Assert-Check ($_.Exception.Message -match $case[1] -and $_.Exception.Message -notmatch 'REDACTED-FIXTURE') 'Redacted Git failure'
        }
        Assert-Check (!$fixture.Reload -and !($fixture.Calls -match '^merge')) 'No sync after fetch failure'
    }
    New-Scenario
    $fixture.Fetched='1 1'
    Assert-Rejected { Invoke-AdamUpdate @params } '分叉'
    Assert-Check (!($fixture.Calls -match '^merge')) 'Rechecked after fetch'
    New-Scenario
    $fixture.MergeFails=$true
    Assert-Rejected { Invoke-AdamUpdate @params } '快进失败'
    Assert-Check (!$fixture.Reload) 'Failed merge never restarts'
    New-Scenario
    $fixture.Stale=$true
    Assert-Rejected { Invoke-AdamUpdate @params } '尚未快进'
    New-Scenario
    Invoke-AdamUpdate @params
    Assert-Check ($fixture.Reload -eq ('b'*40)) 'Restart using new HEAD'
    Assert-Check ($fixture.Syncs.Count -eq 1 -and $fixture.Syncs[0]) 'Old code only preflights'
    New-Scenario
    $fixture.Fetched='0 0'
    Invoke-AdamUpdate @params
    Assert-Check (!($fixture.Calls -match '^merge') -and $fixture.Reload -eq ('a'*40)) 'Already current still syncs'

    function New-Receipt {
        $script:resumeId = [Guid]::NewGuid().ToString('N')
        $env:ADAM_SKILLS_RESUME = @{id=$resumeId; head=$fixture.Head; root=$repo; target=$target} | ConvertTo-Json -Compress
    }
    New-Scenario
    New-Receipt
    Invoke-AdamUpdate @params -Resume $resumeId
    Assert-Check ($fixture.Syncs.Count -eq 1 -and !$fixture.Syncs[0]) 'Reloaded script actually syncs'
    Assert-Rejected { Invoke-AdamUpdate @params -Resume $resumeId } '无效'
    New-Receipt
    $fixture.Head='b'*40
    Assert-Rejected { Invoke-AdamUpdate @params -Resume $resumeId } '分支已变化'
    New-Receipt
    Assert-Rejected { Invoke-AdamUpdate @params -Resume ('0'*32) } '不匹配'
    New-Receipt
    $params.Remove('SyncRunner')
    $preview = @(Invoke-AdamUpdate @params -Preview -WarningAction SilentlyContinue)
    Assert-Check ($preview.Count -eq 1 -and $preview[0].Status -eq 'WouldUpdate') 'Preview selects only installed skills'
    $synced = @(Invoke-AdamUpdate @params -Resume $resumeId -WarningAction SilentlyContinue)
    Assert-Check ($synced.Count -eq 1 -and $synced[0].Name -eq 'existing' -and $synced[0].Status -eq 'Updated') 'Sync existing only'
    Assert-Check (!(Test-Path (Join-Path $target 'new-skill'))) 'Never auto-install new skills'
    Assert-Check (Test-Path (Join-Path $target 'retired/SKILL.md')) 'Preserve retired skills'
    Assert-Check ([IO.File]::ReadAllText((Join-Path $target 'external/SKILL.md')) -eq 'outsider') 'Preserve other installations'
    New-Scenario
    Write-Fixture (Join-Path $target 'existing/change.txt') 'mine'
    Assert-Rejected { Invoke-AdamUpdate @params -WarningAction SilentlyContinue } 'Local changes'
    Assert-Check (!($fixture.Calls -match '^fetch')) 'Conflict detected before fetch'
    Complete-Checks 'Update'
} finally {
    Remove-Item Env:ADAM_SKILLS_RESUME -ErrorAction SilentlyContinue
    Remove-Fixture
}

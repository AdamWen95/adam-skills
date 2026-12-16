Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'AdamSkills.psm1') -Scope Local

function Invoke-AdamGit {
    param($Root, [string[]]$Arguments)
    # Git diagnostics may embed credentials. Only report the operation that failed.
    $ErrorActionPreference = 'Continue'
    $lines = @(& git --no-optional-locks -C $Root @Arguments 2>&1)
    [pscustomobject]@{ ExitCode=$LASTEXITCODE; Output=($lines -join "`n") }
}

function Read-AdamGit {
    param($Root, $Runner, [string[]]$Arguments, $Message)
    $result = & $Runner $Root $Arguments
    if (!$result -or $result.ExitCode -ne 0) { throw $Message }
    if ($null -eq $result.Output) { return '' }
    ([string]$result.Output).Trim()
}

function Get-AdamBranch {
    param([string]$Root, [scriptblock]$GitRunner)
    $top = Read-AdamGit $Root $GitRunner @('rev-parse','--show-toplevel') '当前目录不是 Git 仓库。'
    if ([IO.Path]::GetFullPath($top) -ne [IO.Path]::GetFullPath($Root)) { throw '仓库根目录不符。' }
    $url = Read-AdamGit $Root $GitRunner @('remote','get-url','origin') '未配置 origin。'
    if (!(Test-AdamOrigin $url)) { throw '只支持 GitHub 上的 AdamWen95/adam-skills，请检查 origin。' }
    $branch = Read-AdamGit $Root $GitRunner @('branch','--show-current') '无法识别分支。'
    if ($branch -cne 'main') { throw '仅支持 main 分支。' }
    $head = Read-AdamGit $Root $GitRunner @('rev-parse','--verify','HEAD') '本地尚无提交，首次发布后才能更新。'
    if ($head -cnotmatch '^[a-f0-9]{40}([a-f0-9]{24})?$') { throw '无效的提交标识。' }
    $track = Read-AdamGit $Root $GitRunner @('rev-parse','--abbrev-ref','--symbolic-full-name','@{u}') '请先让 main 跟踪 origin/main。'
    if ($track -cne 'origin/main') { throw 'main 必须跟踪 origin/main。' }
    $dirty = Read-AdamGit $Root $GitRunner @('status','--porcelain','--untracked-files=all') '无法检查本地改动。'
    if ($dirty) { throw '工作区有改动或未跟踪文件，已停止更新。' }
    $distance = Read-AdamGit $Root $GitRunner @('rev-list','--left-right','--count','HEAD...origin/main') '找不到可比较的 origin/main。'
    if ($distance -notmatch '^(\d+)\s+(\d+)$') { throw '无法确认分支关系。' }
    $ahead, $behind = [long]$Matches[1], [long]$Matches[2]
    if ($ahead -and $behind) { throw '分支已分叉，无法快进。' }
    if ($ahead) { throw 'main 有未推送的提交，已停止更新。' }
    [pscustomobject]@{Head=$head; Behind=$behind}
}

function Sync-AdamSelection {
    param($Root, $Target, [bool]$Preview)
    $managed = @(Get-AdamInstalledSkillNames $Target)
    $catalog = @(Get-AdamSkillCatalog $Root | ForEach-Object { $_.Name })
    $selected = @(foreach ($name in $managed) {
        if ($name -cin $catalog) { $name }
        else { Write-Warning "上游已移除 $name，已保留本地副本。" }
    })
    if (!$selected.Count) { Write-Host '没有需要同步的已安装技能。'; return }
    Invoke-AdamInstall $Root $Target $selected -Preview:$Preview
}

function Start-AdamSync {
    param($Root, $Target, $Head)
    # Reload from disk after a fast-forward. The child recomputes the destination
    # from its own profile and checks that the requested checkout is still current.
    $exe = [Diagnostics.Process]::GetCurrentProcess().MainModule.FileName
    $scriptPath = Join-Path $Root 'update.ps1'
    $marker = [guid]::NewGuid().ToString('N')
    $env:ADAM_SKILLS_RESUME = @{id=$marker; head=$Head; root=$Root; target=$Target} | ConvertTo-Json -Compress
    try {
        & $exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $scriptPath -Resume $marker | Out-Host
        if ($LASTEXITCODE -ne 0) { throw '仓库已更新，技能同步未完成。请处理上述错误后重新运行 .\skills update。' }
    } finally { Remove-Item Env:ADAM_SKILLS_RESUME -ErrorAction SilentlyContinue }
}

function Invoke-AdamUpdate {
    [CmdletBinding()]
    param(
        [string]$RepositoryRoot,
        [string]$SkillsRoot,
        [switch]$Preview,
        [string]$Resume,
        [scriptblock]$GitRunner = ${function:Invoke-AdamGit},
        [scriptblock]$SyncRunner = ${function:Sync-AdamSelection},
        [scriptblock]$RestartRunner = ${function:Start-AdamSync}
    )
    if ($Resume) {
        $json = $env:ADAM_SKILLS_RESUME
        Remove-Item Env:ADAM_SKILLS_RESUME -ErrorAction SilentlyContinue
        if ($Preview -or !$json -or $Resume -cnotmatch '^[a-f0-9]{32}$') { throw '无效的更新续接。' }
        $receipt = ConvertFrom-Json -InputObject $json
        if ($Resume -cne $receipt.id -or $receipt.root -ne $RepositoryRoot -or $receipt.target -ne $SkillsRoot) {
            throw '更新续接目录或标识不匹配。'
        }
        $state = Get-AdamBranch $RepositoryRoot $GitRunner
        if ($state.Behind -or $state.Head -cne $receipt.head) { throw '续接前分支已变化，请重新运行更新。' }
        & $SyncRunner $RepositoryRoot $SkillsRoot $false
        return
    }
    $before = Get-AdamBranch $RepositoryRoot $GitRunner
    if ($Preview) {
        Write-Host '预览基于本地内容，不访问远端。更新时仅快进到 origin/main，再同步已安装技能。'
        & $SyncRunner $RepositoryRoot $SkillsRoot $true
        return
    }
    $null = & $SyncRunner $RepositoryRoot $SkillsRoot $true
    $fetch = & $GitRunner $RepositoryRoot @('fetch','--no-tags','origin','refs/heads/main:refs/remotes/origin/main')
    if (!$fetch -or $fetch.ExitCode -ne 0) {
        switch -Regex ([string]$fetch.Output) {
            'couldn.t find remote ref|remote branch.*not found' { throw '远端没有 main 分支，请检查首次发布状态。' }
            'permission denied|authenticat|username|403|401' { throw 'GitHub 认证失败，请核对仓库读取权限。' }
            'resolve host|unable to access|connection|TLS|SSL' { throw '无法连接 GitHub，请检查网络和证书。' }
            default { throw '获取 origin/main 失败，请检查仓库访问权限与网络。' }
        }
    }
    $after = Get-AdamBranch $RepositoryRoot $GitRunner
    if ($before.Head -cne $after.Head) { throw '更新过程中本地 HEAD 已变化。' }
    if ($after.Behind) {
        $null = Read-AdamGit $RepositoryRoot $GitRunner @('merge','--ff-only','--no-edit','origin/main') '快进失败，未同步技能。'
        $after = Get-AdamBranch $RepositoryRoot $GitRunner
        if ($after.Behind) { throw '尚未快进到 origin/main，未同步技能。' }
    }
    & $RestartRunner $RepositoryRoot $SkillsRoot $after.Head
}

Export-ModuleMember -Function Invoke-AdamUpdate

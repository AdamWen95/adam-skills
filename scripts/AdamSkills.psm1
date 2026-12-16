Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$script:SourceUrl = 'https://github.com/AdamWen95/adam-skills.git'
$script:Receipt = '.adam-install.json'
. (Join-Path $PSScriptRoot 'Catalog.ps1')

function Get-AdamDefaultSkillsRoot {
    $profilePath = $env:USERPROFILE
    if ([string]::IsNullOrWhiteSpace($profilePath)) { $profilePath = [Environment]::GetFolderPath('UserProfile') }
    if ([string]::IsNullOrWhiteSpace($profilePath)) { throw 'User profile unavailable.' }
    Join-Path $profilePath '.agents\skills'
}

function Test-AdamOrigin {
    param([string]$Url)
    $remote = $Url.TrimEnd('/') -creplace '\.git$', ''
    $slug = $script:SourceUrl.Substring('https://github.com/'.Length) -creplace '\.git$', ''
    return $remote -cin "https://github.com/$slug", "git@github.com:$slug", "ssh://git@github.com/$slug"
}

function Assert-AdamName {
    param([string]$Name)
    if ($Name -cnotmatch '\A[a-z0-9]+(-[a-z0-9]+)*\z' -or $Name.Length -gt 63 -or
        $Name -match '^(aux|prn|con|nul|com\d|lpt\d)$') {
        throw "Invalid skill name: $Name"
    }
}

function Assert-AdamPath {
    param([string]$Path)
    $item = [IO.DirectoryInfo]::new($Path)
    while ($item) {
        if ($item.Attributes -ne -1 -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Link or reparse point: $($item.FullName)"
        }
        $item = $item.Parent
    }
}

function Test-AdamUnder {
    param([string]$Parent, [string]$Path)
    $prefix = [IO.Path]::GetFullPath($Parent).TrimEnd([char[]]'\/') + [IO.Path]::DirectorySeparatorChar
    return [IO.Path]::GetFullPath($Path).StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)
}

function Get-AdamDigest {
    param([string]$Path)
    $hash = [Security.Cryptography.SHA256]::Create()
    $inputFile = [IO.File]::OpenRead($Path)
    try { [BitConverter]::ToString($hash.ComputeHash($inputFile)).Replace('-', '').ToLowerInvariant() }
    finally { $inputFile.Dispose(); $hash.Dispose() }
}

function Get-AdamManifest {
    param([string]$Root, [switch]$Installed, [switch]$Source)
    Assert-AdamPath $Root
    $base = [IO.DirectoryInfo]::new($Root)
    $pending = [Collections.Generic.Stack[IO.DirectoryInfo]]::new()
    $pending.Push($base)
    $entries = [Collections.Generic.List[object]]::new()
    while ($pending.Count) {
        $dir = $pending.Pop()
        foreach ($entry in $dir.EnumerateFileSystemInfos()) {
            if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Link in skill: $($entry.FullName)" }
            $relative = $entry.FullName.Substring($base.FullName.Length + 1).Replace('\','/')
            if ($Installed -and $relative -eq $script:Receipt) { continue }
            if ($Source -and ($entry.Name -match '^(\.git|\.venv|__pycache__|\.env|.*\.py[co]d?|.*-install\.json)$')) {
                throw "Remove local or reserved files from the source skill: $relative"
            }
            if ($entry -is [IO.DirectoryInfo]) {
                $pending.Push($entry)
                $digest = 'directory'
            } else {
                $digest = Get-AdamDigest $entry.FullName
            }
            $entries.Add([pscustomobject]@{path=$relative; sha256=$digest})
        }
    }
    $entries | Sort-Object path
}

function Test-AdamSameTree {
    param([object[]]$Expected, [object[]]$Actual)
    if ($Expected.Count -ne $Actual.Count) { return $false }
    for ($i = 0; $i -lt $Actual.Count; $i++) {
        if ($Expected[$i].path -cne $Actual[$i].path -or $Expected[$i].sha256 -cne $Actual[$i].sha256) {
            return $false
        }
    }
    return $true
}

function Read-AdamReceipt {
    param([string]$Directory, [switch]$Discover)
    $file = Join-Path $Directory $script:Receipt
    Assert-AdamPath $file
    if (![IO.File]::Exists($file)) {
        if ($Discover) { return }
        throw "Not managed by adam-skills. Existing directory preserved: $Directory"
    }
    try {
        $state = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText($file))
        if ($state.repository -cne $script:SourceUrl) {
            if ($Discover) { return }
            throw 'Different source'
        }
        if ($state.schemaVersion -ne 1 -or $state.skill -cne [IO.Path]::GetFileName($Directory) -or
            $state.files -isnot [array] -or !$state.files.Count) { throw 'Invalid receipt' }
        $seen = @{}
        foreach ($item in $state.files) {
            if (!$item.path -or $item.path -match '(^/|:|\\|(^|/)\.\.?(/|$))' -or $seen.ContainsKey($item.path) -or
                $item.sha256 -cnotmatch '^(directory|[0-9a-f]{64})$') { throw 'Invalid entry' }
            $seen[$item.path] = $true
        }
        return $state
    } catch { throw "Invalid or foreign installation record. No overwrite: $file" }
}

function Get-AdamInstalledSkillNames {
    param([string]$SkillsRoot)
    Assert-AdamPath $SkillsRoot
    if (![IO.Directory]::Exists($SkillsRoot)) { return }
    foreach ($dir in (Get-ChildItem -LiteralPath $SkillsRoot -Directory -Force | Sort-Object Name)) {
        if (!(Test-Path -LiteralPath (Join-Path $dir.FullName $script:Receipt))) { continue }
        if (Read-AdamReceipt $dir.FullName -Discover) {
            Assert-AdamName $dir.Name
            $dir.Name
        }
    }
}

function Assert-AdamUnchanged {
    param([string]$Directory, $Receipt)
    $current = @(Get-AdamManifest $Directory -Installed)
    if (!(Test-AdamSameTree $Receipt.files $current)) {
        throw "Local changes detected. Back up the whole skill before updating: $Directory"
    }
}

function Move-AdamDirectory {
    param([string]$From, [string]$To)
    [IO.Directory]::Move($From, $To)
}

function Install-AdamTree {
    param($Entry, [string]$Target)
    # A sibling directory keeps both renames on one volume and out of skill discovery.
    $workRoot = Join-Path ([IO.Directory]::GetParent($Target).FullName) '.adam-skills-work'
    $work = Join-Path $workRoot ([guid]::NewGuid().ToString('N'))
    $new = Join-Path $work 'new'
    $old = Join-Path $work 'old'
    Assert-AdamPath $work
    [void][IO.Directory]::CreateDirectory($new)
    $keep = $false
    try {
        foreach ($item in $Entry.Files) {
            $destination = Join-Path $new $item.path
            if ($item.sha256 -eq 'directory') {
                [void][IO.Directory]::CreateDirectory($destination)
            } else {
                $src = Join-Path $Entry.Source $item.path
                Assert-AdamPath $src
                [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($destination))
                [IO.File]::Copy($src, $destination)
            }
        }
        if (!(Test-AdamSameTree $Entry.Files @(Get-AdamManifest $new))) { throw 'Source changed during copy.' }
        $state = [ordered]@{
            repository=$script:SourceUrl
            schemaVersion=1
            skill=$Entry.Name
            files=$Entry.Files
        }
        [IO.File]::WriteAllText((Join-Path $new $script:Receipt), ($state | ConvertTo-Json -Depth 5))
        Assert-AdamPath $Entry.Destination
        [void][IO.Directory]::CreateDirectory($Target)
        if ($Entry.Previous) {
            Assert-AdamUnchanged $Entry.Destination $Entry.Previous
            Move-AdamDirectory $Entry.Destination $old
        }
        try {
            if ($Entry.Previous) { Assert-AdamUnchanged $old $Entry.Previous }
            Move-AdamDirectory $new $Entry.Destination
        } catch {
            $failure = $_
            if ($Entry.Previous) {
                try { Move-AdamDirectory $old $Entry.Destination }
                catch {
                    $keep = $true
                    throw "Replacement and rollback failed. Restore the previous version from $old"
                }
            }
            throw $failure
        }
    } finally {
        if (!$keep -and (Test-AdamUnder $workRoot $work)) {
            $null = Get-AdamManifest $work
            Remove-Item -LiteralPath $work -Force -Recurse
        }
    }
}

function Invoke-AdamInstall {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$RepositoryRoot,
        [Parameter(Mandatory)][string]$SkillsRoot,
        [Parameter(Mandatory)][string[]]$Skill,
        [switch]$Preview
    )
    $repo = [IO.Path]::GetFullPath($RepositoryRoot).TrimEnd([char[]]'\/')
    $target = [IO.Path]::GetFullPath($SkillsRoot).TrimEnd([char[]]'\/')
    if ($repo -eq $target -or (Test-AdamUnder $repo $target) -or (Test-AdamUnder $target $repo)) {
        throw 'Installation and repository roots overlap.'
    }
    Assert-AdamPath $target
    if ([IO.File]::Exists($target)) { throw "Not a directory: $target" }
    $catalog = @(Get-AdamSkillCatalog $repo)
    $plan = foreach ($name in ($Skill | Select-Object -Unique)) {
        Assert-AdamName $name
        $match = @($catalog | Where-Object { $_.Name -ceq $name })
        if ($match.Count -ne 1) { throw "Unknown skill: $name. Use .\skills list" }
        $files = @(Get-AdamManifest $match[0].Path -Source)
        $destination = Join-Path $target $name
        Assert-AdamPath $destination
        if ([IO.File]::Exists($destination)) { throw "Not a directory: $destination" }
        $previous = $null
        $status = 'Installed'
        if ([IO.Directory]::Exists($destination)) {
            $previous = Read-AdamReceipt $destination
            Assert-AdamUnchanged $destination $previous
            $status = if (Test-AdamSameTree $files $previous.files) { 'Skipped' } else { 'Updated' }
        }
        [pscustomobject]@{
            Name=$name; Source=$match[0].Path; Destination=$destination
            Files=$files; Previous=$previous; Status=$status
        }
    }
    # Preflight the entire selection before performing the first installation.
    foreach ($entry in $plan) {
        $status = $entry.Status
        if ($status -ne 'Skipped') {
            if ($Preview) { $status = if ($entry.Previous) { 'WouldUpdate' } else { 'WouldInstall' } }
            else { Install-AdamTree $entry $target }
        }
        [pscustomobject]@{Name=$entry.Name; Status=$status}
    }
}

Export-ModuleMember -Function Get-AdamDefaultSkillsRoot,Get-AdamSkillCatalog,Get-AdamInstalledSkillNames,Invoke-AdamInstall,Test-AdamOrigin

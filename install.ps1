[CmdletBinding(DefaultParameterSetName='List', SupportsShouldProcess)]
param(
    [Parameter(ParameterSetName='List')][switch]$List,
    [Parameter(ParameterSetName='Install', Mandatory)][string[]]$Skill,
    [Parameter(ParameterSetName='All', Mandatory)][switch]$All
)
$ErrorActionPreference = 'Stop'
try {
    Import-Module (Join-Path $PSScriptRoot 'scripts/AdamSkills.psm1') -Force
    if ($List -or $All -or $PSCmdlet.ParameterSetName -eq 'List') {
        $items = @(Get-AdamSkillCatalog $PSScriptRoot)
        if (!$items.Count) { Write-Host 'No installable skills found.'; exit 0 }
        if (!$All) {
            foreach ($item in $items) { Write-Host "$($item.Name)  $($item.Description)" }
            Write-Host 'Usage: .\skills install <name> [--preview]'
            exit 0
        }
        $Skill = @($items | ForEach-Object { $_.Name })
    }
    $target = Get-AdamDefaultSkillsRoot
    if ($WhatIfPreference -or $PSCmdlet.ShouldProcess($target, 'Install Adam Skills')) {
        Invoke-AdamInstall $PSScriptRoot $target $Skill -Preview:$WhatIfPreference |
            ForEach-Object { Write-Host "$($_.Name): $($_.Status)" }
        Write-Host "Destination: $target"
    }
    exit 0
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
}

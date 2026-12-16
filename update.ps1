[CmdletBinding(SupportsShouldProcess)]
param([Parameter(DontShow)][string]$Resume)
$ErrorActionPreference = 'Stop'
try {
    Import-Module (Join-Path $PSScriptRoot 'scripts/AdamSkills.psm1') -Force
    Import-Module (Join-Path $PSScriptRoot 'scripts/AdamUpdate.psm1') -Force
    $target = Get-AdamDefaultSkillsRoot
    if ($Resume -or $WhatIfPreference -or $PSCmdlet.ShouldProcess($target, 'Update Adam Skills from origin/main')) {
        Invoke-AdamUpdate $PSScriptRoot $target -Preview:$WhatIfPreference -Resume $Resume |
            ForEach-Object { Write-Host "$($_.Name): $($_.Status)" }
    }
    exit 0
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
}

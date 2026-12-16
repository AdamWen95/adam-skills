$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$usage = @'
Adam Skills
  .\skills list
  .\skills install <name> [more-names...] [--preview]
  .\skills install --all [--preview]
  .\skills update [--preview]
  .\skills help

Example: .\skills install live-stage-mix --preview
'@

try {
    if (!$args.Count) { Write-Host $usage; exit 0 }
    $action = $args[0]
    $names = @()
    $options = @{}
    foreach ($arg in ($args | Select-Object -Skip 1)) {
        if ($arg -in '--all', '--preview') {
            if ($options.ContainsKey($arg)) { throw "Repeated option: $arg" }
            $options[$arg] = $true
        } elseif ($action -eq 'install' -and $arg -cmatch '^[a-z0-9]+(-[a-z0-9]+)*$') {
            $names += $arg
        } else { throw "Unexpected argument: $arg" }
    }
    $preview = $options.ContainsKey('--preview')
    $all = $options.ContainsKey('--all')
    if ($all -and $action -ne 'install') { throw '--all requires install.' }
    if ($preview -and $action -notin 'install','update') { throw '--preview requires install or update.' }
    $installer = Join-Path $root 'install.ps1'
    if ($action -in 'help','-h','--help','/?') { Write-Host $usage; exit 0 }
    switch ($action) {
        'list' { & $installer -List }
        'install' {
            if ($all -and $names.Count) { throw 'Choose names or --all.' }
            if ($all) { & $installer -All -WhatIf:$preview }
            elseif ($names.Count) { & $installer -Skill $names -WhatIf:$preview }
            else { throw 'Specify at least one skill name or --all.' }
        }
        'update' { & (Join-Path $root 'update.ps1') -WhatIf:$preview }
        default { throw "Unknown command: $action" }
    }
    exit $LASTEXITCODE
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    Write-Host $usage
    exit 2
}

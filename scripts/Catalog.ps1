# Read just the two discovery fields. Reject ambiguous YAML instead of guessing.
function Read-AdamScalar {
    param([string]$Value)
    $value = $Value.Trim()
    if ($value -match "^'((?:[^']|'')*)'(?:\s+#.*)?$") {
        return $Matches[1].Replace("''", "'")
    }
    if ($value -match '^("(?:[^"\\]|\\(?:["\\/bfnrt]|u[\da-fA-F]{4}))*")(?:\s+#.*)?$') {
        return ConvertFrom-Json -InputObject $Matches[1]
    }
    $plain = ($value -replace '(^|\s+)#.*$', '').Trim()
    if (!$plain -or $plain -match '^["''\[\]{}&*!|>%@`]|^[-:?](?:\s|$)|:(?:\s|$)' -or
        $plain -match '^(?:---|\.\.\.|null|~|yes|no|on|off|false|true)$' -or
        $plain -match '^[+-]?(?:(?:\d[\d_]*\.?[\d_]*|\.[\d_]+)(?:e[+-]?\d+)?|0x[\da-f_]+|0[bo][\d_]+|\.inf|\.nan)$') {
        throw 'Use a non-empty string. Quote text that resembles YAML syntax or a number.'
    }
    return $plain
}

function Read-AdamDescription {
    param([string]$Style, [string[]]$Lines)
    $first = $Lines | Where-Object { $_.Trim() } | Select-Object -First 1
    if (!$first) { throw 'Empty description.' }
    $indent = $first.Length - $first.TrimStart(' ').Length
    $result = [Text.StringBuilder]::new()
    $previous = ''
    foreach ($line in $Lines) {
        if ($line -match '^ *\t' -or ($line.Trim() -and !$line.StartsWith(' ' * $indent))) {
            throw 'Inconsistent indentation in description.'
        }
        $part = if ($line.Trim()) { $line.Substring($indent) } else { '' }
        if ($Style[0] -eq '|' -or !$part -or $previous.StartsWith(' ') -or $part.StartsWith(' ')) {
            if ($result.Length -or $previous -or !$part) { [void]$result.Append("`n") }
        } elseif ($previous) {
            [void]$result.Append(' ')
        }
        [void]$result.Append($part)
        $previous = $part
    }
    $value = $result.ToString()
    if ($Style.EndsWith('+')) { return $value + "`n" }
    $value = $value.TrimEnd([char]10)
    if ($Style.EndsWith('-')) { return $value }
    return $value + "`n"
}

function Read-AdamHeader {
    param([string]$Path)
    $lines = [IO.File]::ReadAllLines($Path, [Text.UTF8Encoding]::new($false, $true))
    if ($lines.Count -lt 4 -or $lines[0] -ne '---') { throw 'Missing YAML frontmatter.' }
    $fields = @{}
    $i = 1
    while ($i -lt $lines.Count -and $lines[$i] -ne '---') {
        $line = $lines[$i++]
        if ($line -cnotmatch '^(name|description):($|\s+.*)$') { continue }
        $key = $Matches[1]
        $raw = $Matches[2].Trim()
        if ($fields.ContainsKey($key)) { throw "Duplicate key $key." }
        $continuation = @()
        while ($i -lt $lines.Count -and $lines[$i] -match '^(?:\s|$)') {
            $continuation += $lines[$i++]
        }
        if ($key -eq 'description' -and $raw -match '^([|>][+-]?)(?:\s+#.*)?$') {
            $fields[$key] = Read-AdamDescription $Matches[1] $continuation
        } else {
            if ($continuation -match '^\s*[^#\s]') { throw "Use a block for multiline text in $key." }
            $fields[$key] = Read-AdamScalar $raw
        }
    }
    if ($i -eq $lines.Count) { throw 'Missing closing ---.' }
    foreach ($key in 'name','description') {
        if ([string]::IsNullOrWhiteSpace($fields[$key])) { throw "Missing or empty $key." }
    }
    return $fields
}

function Get-AdamSkillCatalog {
    param([Parameter(Mandatory)][string]$RepositoryRoot)
    $base = Join-Path $RepositoryRoot 'skills'
    Assert-AdamPath $base
    if (!(Test-Path -LiteralPath $base -PathType Container)) { return }
    foreach ($dir in (Get-ChildItem -LiteralPath $base -Directory -Force | Sort-Object Name)) {
        $path = Join-Path $dir.FullName 'SKILL.md'
        Assert-AdamPath $path
        if (!(Test-Path -LiteralPath $path -PathType Leaf)) { continue }
        Assert-AdamName $dir.Name
        try { $header = Read-AdamHeader $path }
        catch { throw "Invalid skill metadata in $path. $($_.Exception.Message)" }
        if ($header.name -cne $dir.Name) { throw "Name and directory do not match: $path" }
        [pscustomobject]@{Name=$dir.Name; Description=$header.description; Path=$dir.FullName}
    }
}

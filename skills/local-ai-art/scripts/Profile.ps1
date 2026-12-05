# Reads a per-user skill profile (same lookup as lart_profile.profile_dir()):
#   $env:LOCAL_ART_STUDIO_HOME, else ~/.claude/local-art-studio ; <skill>.json inside it.
# Falls back to the skill's legacy config.json. Returns a PSCustomObject, or $null when neither exists.
# -Raw + ConvertFrom-Json tolerates a UTF-8 BOM (Windows PowerShell 5.1 writes one).
function Get-LartProfile {
    param(
        [Parameter(Mandatory)][string]$Skill,
        [string]$LegacyConfig
    )
    $dir = $env:LOCAL_ART_STUDIO_HOME
    if (-not $dir) { $dir = Join-Path (Join-Path $HOME '.claude') 'local-art-studio' }
    $path = Join-Path $dir "$Skill.json"
    if (-not (Test-Path -LiteralPath $path) -and $LegacyConfig -and (Test-Path -LiteralPath $LegacyConfig)) {
        $path = $LegacyConfig
    }
    if (-not (Test-Path -LiteralPath $path)) { return $null }
    # -Encoding UTF8: without it Windows PowerShell 5.1 reads a BOM-less file (what Python and Save-LartProfile
    # write) as ANSI and garbles non-ASCII text such as accented user names. UTF8 still accepts and strips a BOM.
    return (Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json)
}

# The old config.json to migrate from (same rule as lart_profile.find_legacy), or $null: this skill's own
# <SkillDir>\config.json first, then the old zip install's ~\.claude\skills\<Skill>\config.json, but only
# when that is a different folder (a user who installs the plugin keeps the zip copy there).
function Get-LartLegacyConfig {
    param(
        [Parameter(Mandatory)][string]$SkillDir,
        [string]$Skill = 'local-ai-art',
        [string]$UserHome = $(if ($env:USERPROFILE) { $env:USERPROFILE } else { $HOME })
    )
    $own = Join-Path $SkillDir 'config.json'
    if (Test-Path -LiteralPath $own -PathType Leaf) { return $own }
    if (-not $UserHome) { return $null }
    $oldDir = Join-Path (Join-Path (Join-Path $UserHome '.claude') 'skills') $Skill
    $old = Join-Path $oldDir 'config.json'
    if (-not (Test-Path -LiteralPath $old -PathType Leaf)) { return $null }
    # The same folder (also through a junction) would have had $own: its config.json is the same file.
    $a = [IO.Path]::GetFullPath($oldDir).TrimEnd('\', '/')
    $b = [IO.Path]::GetFullPath($SkillDir).TrimEnd('\', '/')
    if ($a -eq $b) { return $null }
    return $old
}

# Writes a per-user skill profile (same location as lart_profile.save): UTF-8 WITHOUT a BOM (Python's json
# rejects one), atomically (temp file in the same folder, then replace). -Data: hashtable, [ordered] or
# PSCustomObject. Returns the profile path.
function Save-LartProfile {
    param(
        [Parameter(Mandatory)][string]$Skill,
        [Parameter(Mandatory)]$Data
    )
    $dir = $env:LOCAL_ART_STUDIO_HOME
    if (-not $dir) { $dir = Join-Path (Join-Path $HOME '.claude') 'local-art-studio' }
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $path = Join-Path $dir "$Skill.json"
    $json = ($Data | ConvertTo-Json -Depth 20) + "`n"
    $tmp = Join-Path $dir ("$Skill." + [guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [IO.File]::WriteAllText($tmp, $json, (New-Object Text.UTF8Encoding $false))
        # [NullString]: a plain $null becomes "" when passed to a .NET string parameter, and Replace rejects "".
        if (Test-Path -LiteralPath $path) { [IO.File]::Replace($tmp, $path, [NullString]::Value) }
        else { [IO.File]::Move($tmp, $path) }
    } finally {
        if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
    }
    return $path
}

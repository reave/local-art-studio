<#
.SYNOPSIS
  Read-only check that the wallpaper Wallpaper Engine will load is byte-for-byte the build you tested.

.DESCRIPTION
  Compares every file in -Source (the build output, e.g. dist) with the installed copy in
  <wallpaper_engine>\projects\myprojects\<Name> by SHA-256, and reports missing, extra and changed files. Files the wallpaper writes or
  that a helper owns after install can be ignored with -Ignore (relative paths, e.g. a cache file a helper writes;
  case and slash style don't matter). Without -Ignore it uses the profile's install_ignore (none when the
  profile or the key is missing). Finds Wallpaper Engine like Install-Wallpaper.ps1 unless -ProjectsRoot.
  Exit code 0 when they match, 1 when they differ, 2 when a folder is missing. Changes nothing.

  Why: in the reference project, more than one "it still looks wrong" report came from a stale installed
  copy (a different branch installed by a parallel thread, or a build that was never re-installed). Run
  this after every install and before asking the user to look at the desk.

.EXAMPLE
  pwsh -NoProfile -File Test-InstalledWallpaper.ps1 -Source dist -Name my-wallpaper
#>
[CmdletBinding()]
param(
    [string] $Source,
    [string] $Name,
    [string] $ProjectsRoot,
    [string] $WallpaperEngineDir,
    [string[]] $Ignore
)
if ($PSVersionTable.PSVersion.Major -lt 7) {
    [Console]::Error.WriteLine("wallpaper-engine-builder needs PowerShell 7 (pwsh). This is Windows PowerShell $($PSVersionTable.PSVersion): install PowerShell 7 (winget install Microsoft.PowerShell) and run this script with pwsh.")
    exit 2
}
$ErrorActionPreference = 'Stop'
if (-not $Source) { [Console]::Error.WriteLine('-Source is required.'); exit 2 }
if (-not $Name) { [Console]::Error.WriteLine('-Name is required.'); exit 2 }

. (Join-Path $PSScriptRoot 'WallpaperEngine.ps1')
# -Ignore defaults to the profile's install_ignore (an empty list when there is no profile or no such key).
try { $Ignore = @(if ($PSBoundParameters.ContainsKey('Ignore')) { ConvertTo-WeRelPath $Ignore } else { Get-WeInstallIgnore }) }
catch { [Console]::Error.WriteLine($_.Exception.Message); exit 2 }
if (-not $ProjectsRoot) {
    try { $ProjectsRoot = Get-WeProjectsRoot -WallpaperEngineDir $WallpaperEngineDir }
    catch { [Console]::Error.WriteLine("$($_.Exception.Message) Or pass -ProjectsRoot."); exit 2 }
    if (-not (Test-Path -LiteralPath $ProjectsRoot)) { [Console]::Error.WriteLine("No projects folder at $ProjectsRoot"); exit 2 }
}
$srcItem = Resolve-Path -LiteralPath $Source -ErrorAction SilentlyContinue
$src = if ($srcItem) { $srcItem.Path }
$dst = Join-Path $ProjectsRoot $Name
if (-not $src -or -not (Test-Path -LiteralPath $dst -PathType Container)) {
    [Console]::Error.WriteLine("Missing folder: $(if (-not $src) { $Source } else { $dst })"); exit 2
}

function Get-Manifest([string] $Root) {
    $m = @{}
    foreach ($f in Get-ChildItem -LiteralPath $Root -Recurse -File) {
        $rel = [IO.Path]::GetRelativePath($Root, $f.FullName).Replace('\', '/')
        if ($Ignore -contains $rel.ToLowerInvariant()) { continue }
        $m[$rel.ToLowerInvariant()] = [pscustomobject]@{ rel = $rel; size = $f.Length; hash = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash; time = $f.LastWriteTime }
    }
    $m
}
$a = Get-Manifest $src
$b = Get-Manifest $dst
$missing = @($a.Keys | Where-Object { -not $b.ContainsKey($_) } | ForEach-Object { $a[$_].rel })
$extra = @($b.Keys | Where-Object { -not $a.ContainsKey($_) } | ForEach-Object { $b[$_].rel })
$changed = @($a.Keys | Where-Object { $b.ContainsKey($_) -and $a[$_].hash -ne $b[$_].hash } | ForEach-Object {
    [ordered]@{ file = $a[$_].rel; buildSize = $a[$_].size; installedSize = $b[$_].size; buildTime = $a[$_].time.ToString('s'); installedTime = $b[$_].time.ToString('s') } })
$same = -not ($missing.Count + $extra.Count + $changed.Count)
[ordered]@{
    source = $src; target = $dst; files = $a.Count; same = $same
    missing = $missing; extra = $extra; changed = $changed; ignored = $Ignore
    note = if ($same) { 'Installed copy matches the build. Wallpaper Engine may still show the old page until the wallpaper is re-applied.' } else { 'Installed copy differs from the build: re-install, then re-apply the wallpaper.' }
} | ConvertTo-Json -Depth 5
exit ([int](-not $same))

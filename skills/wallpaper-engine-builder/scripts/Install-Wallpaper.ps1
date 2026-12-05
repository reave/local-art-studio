<#
.SYNOPSIS
  Mirrors a built web wallpaper folder into Wallpaper Engine's local projects folder.

.DESCRIPTION
  Copies -Source into <wallpaper_engine>\projects\myprojects\<Name>\ and removes files that are no longer
  in the source (except -Keep: files a helper owns after install, e.g. a feed cache). Finds the Wallpaper
  Engine folder through Steam (registry, library list, uninstall entry) unless -WallpaperEngineDir,
  -ProjectsRoot or the WALLPAPER_ENGINE_DIR environment variable says where it is. Refuses any target outside the
  projects folder. Never touches Wallpaper Engine's config.json and never stops or restarts the app.

  This WRITES to the user's Wallpaper Engine folder: get the user's OK the first time, run with -WhatIf
  first, then verify with Test-InstalledWallpaper.ps1. The user re-applies the wallpaper (or picks it under
  Installed > My Wallpapers) to load the new copy.

.EXAMPLE
  pwsh -NoProfile -File Install-Wallpaper.ps1 -Source dist -Name my-wallpaper -WhatIf
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [string] $Source,
    [string] $Name,
    [string] $ProjectsRoot,
    [string] $WallpaperEngineDir,
    [string[]] $Keep = @()
)
if ($PSVersionTable.PSVersion.Major -lt 7) {
    [Console]::Error.WriteLine("wallpaper-engine-builder needs PowerShell 7 (pwsh). This is Windows PowerShell $($PSVersionTable.PSVersion): install PowerShell 7 (winget install Microsoft.PowerShell) and run this script with pwsh.")
    exit 2
}
$ErrorActionPreference = 'Stop'
if (-not $Source) { throw '-Source is required.' }
if (-not $Name) { throw '-Name is required.' }
if ($Name -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]*$' -or $Name -match '\.\.') { throw "Invalid -Name '$Name': letters, digits, '.', '_' or '-' only." }
. (Join-Path $PSScriptRoot 'WallpaperEngine.ps1')
if (-not $ProjectsRoot) {
    # Wallpaper Engine not installed or not found: a plain message and exit 2 (or pass -ProjectsRoot).
    try { $ProjectsRoot = Get-WeProjectsRoot -WallpaperEngineDir $WallpaperEngineDir }
    catch { [Console]::Error.WriteLine("$($_.Exception.Message) Or pass -ProjectsRoot <Wallpaper Engine>\projects\myprojects. Nothing was installed."); exit 2 }
    if (-not (Test-Path -LiteralPath $ProjectsRoot)) { throw "No projects folder at $ProjectsRoot; create a wallpaper in Wallpaper Engine once, or pass -ProjectsRoot." }
}
$src = Resolve-Path -LiteralPath $Source -ErrorAction SilentlyContinue
if (-not $src -or -not (Test-Path -LiteralPath $src -PathType Container)) { throw "Source folder not found: $Source" }
if (-not (Test-Path -LiteralPath (Join-Path $src 'project.json'))) { throw "No project.json in ${Source}: Wallpaper Engine would not list it." }
$root = (Resolve-Path -LiteralPath $ProjectsRoot).Path.TrimEnd('\')
$target = [IO.Path]::GetFullPath((Join-Path $root $Name))
if (-not $target.StartsWith($root + '\', [StringComparison]::OrdinalIgnoreCase)) { throw "Target escapes the projects folder: $target" }

if ($PSCmdlet.ShouldProcess($target, "Mirror $($src.Path)")) {
    New-Item -ItemType Directory -Force -Path $target | Out-Null
    # Relative paths compare in one form (lower case, '/'), so -Keep works with either slash style.
    $keepSet = @{}; foreach ($k in (ConvertTo-WeRelPath $Keep)) { $keepSet[$k] = $true }
    $want = @{} + $keepSet
    $files = Get-ChildItem -LiteralPath $src -Recurse -File
    foreach ($f in $files) {
        $rel = [IO.Path]::GetRelativePath($src.Path, $f.FullName)
        $key = [string](ConvertTo-WeRelPath $rel)
        $want[$key] = $true
        $dest = Join-Path $target $rel
        if ($keepSet.ContainsKey($key) -and (Test-Path -LiteralPath $dest)) { continue }
        New-Item -ItemType Directory -Force -Path (Split-Path $dest) | Out-Null
        Copy-Item -LiteralPath $f.FullName -Destination $dest -Force
    }
    foreach ($f in Get-ChildItem -LiteralPath $target -Recurse -File) {
        $key = [string](ConvertTo-WeRelPath ([IO.Path]::GetRelativePath($target, $f.FullName)))
        if (-not $want.ContainsKey($key)) { Remove-Item -LiteralPath $f.FullName -Force }
    }
    Write-Host "Installed $($files.Count) files to $target. Verify with Test-InstalledWallpaper.ps1, then re-apply the wallpaper."
}

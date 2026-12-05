<#
.SYNOPSIS
  Puts a previously installed build of the wallpaper back, in one command (undo for Install-Guarded.ps1).
.DESCRIPTION
  With no -To: restores the build that the latest install replaced. -To <tag or backup folder name>
  restores that one (-List shows them). The build installed now is backed up first (under its own tag),
  so a restore can itself be undone. The profile's install_ignore files in the target are kept. Records the
  restore in current.json and log.jsonl beside the backups. Never touches Wallpaper Engine's config.json;
  reload the wallpaper in Wallpaper Engine to see the restored build.

  Defaults (the same as Install-Guarded.ps1): -BackupRoot is the profile's backup_root, else
  <the repo's parent>\installs, where -Repo defaults to the git root of the current folder, so inside the
  project neither is needed. -ProjectsRoot is <Wallpaper Engine>\projects\myprojects (found through
  -WallpaperEngineDir, else WALLPAPER_ENGINE_DIR, else Steam; pass one of them or -ProjectsRoot when it
  isn't found); -List doesn't need it.
.EXAMPLE
  pwsh -NoProfile -File Restore-Wallpaper.ps1 -Name my-wallpaper
.EXAMPLE
  pwsh -NoProfile -File Restore-Wallpaper.ps1 -Name my-wallpaper -List
.EXAMPLE
  pwsh -NoProfile -File Restore-Wallpaper.ps1 -Name my-wallpaper -To install/my-wallpaper/20260101-120000 -Repo <project>
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [string] $Name,
    [string] $To,
    [switch] $List,
    [string] $ProjectsRoot,    # default: Get-WeProjectsRoot
    [string] $WallpaperEngineDir,   # the Wallpaper Engine folder, when -ProjectsRoot isn't given and discovery fails
    [string] $BackupRoot,      # default: the profile's backup_root, else <Repo's parent>\installs
    [string] $Repo             # the project checkout, for the default backup root (default: the current git root)
)
if ($PSVersionTable.PSVersion.Major -lt 7) {
    [Console]::Error.WriteLine("wallpaper-engine-builder needs PowerShell 7 (pwsh). This is Windows PowerShell $($PSVersionTable.PSVersion): install PowerShell 7 (winget install Microsoft.PowerShell) and run this script with pwsh.")
    exit 2
}
$ErrorActionPreference = 'Stop'
if (-not $Name) { throw '-Name is required.' }
. (Join-Path $PSScriptRoot 'WallpaperEngine.ps1')
if ($Name -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]*$' -or $Name -match '\.\.') { throw "Invalid -Name '$Name': letters, digits, '.', '_' or '-' only." }
$BackupRoot = Resolve-WeBackupRoot -BackupRoot $BackupRoot -Repo $Repo
$store = Join-Path $BackupRoot $Name
$current = Join-Path $store 'current.json'
$cur = if (Test-Path -LiteralPath $current) { Get-Content -LiteralPath $current -Raw -Encoding UTF8 | ConvertFrom-Json } else { $null }
$backups = @(Get-ChildItem -LiteralPath $store -Directory -ErrorAction SilentlyContinue | Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'index.html') } | Sort-Object LastWriteTime)

if ($List) {
    Write-Host "Backups in ${store}:"
    Write-Host "Installed now: $(if ($cur) { "$($cur.tag) ($($cur.kind) $($cur.time))" } else { 'unrecorded' })"
    if (-not $backups) { Write-Host '  (none)' }
    foreach ($b in $backups) {
        $r = Join-Path $b.FullName 'install-record.json'
        $info = if (Test-Path -LiteralPath $r) { $x = Get-Content -LiteralPath $r -Raw -Encoding UTF8 | ConvertFrom-Json; "$($x.commit) $($x.branch), installed $($x.time)" } else { 'no record (installed before the guard)' }
        Write-Host ("  {0,-48} {1}" -f $b.Name, $info)
    }
    return
}
if (-not $backups) { throw "No backups for '$Name' in ${store}: nothing was changed. Backups are made by Install-Guarded.ps1; pass -BackupRoot (or -Repo) if they are elsewhere." }

# which backup: the one the latest install replaced, or the one named
$src = if ($To) {
    $want = $To -replace '[/\\:]', '_'
    $backups | Where-Object { $_.Name -eq $want -or $_.Name -eq $To } | Select-Object -Last 1
} elseif ($cur -and $cur.backup -and (Test-Path -LiteralPath $cur.backup)) {
    Get-Item -LiteralPath $cur.backup
} else { $backups[-1] }
if (-not $src) { throw "No backup named '$To' in ${store}: nothing was changed (see -List)." }

if (-not $ProjectsRoot) {
    try { $ProjectsRoot = Get-WeProjectsRoot -WallpaperEngineDir $WallpaperEngineDir }
    catch { [Console]::Error.WriteLine("$($_.Exception.Message) Or pass -ProjectsRoot <Wallpaper Engine>\projects\myprojects. Nothing was changed."); exit 2 }
}
if (-not (Test-Path -LiteralPath $ProjectsRoot -PathType Container)) { throw "No projects folder at ${ProjectsRoot}: pass -ProjectsRoot. Nothing was changed." }
$target = Join-Path $ProjectsRoot $Name
$keep = @(Get-WeInstallIgnore)
if (-not $PSCmdlet.ShouldProcess($target, "Restore $($src.Name)")) { return }

# back up what is installed now, so this restore can be undone
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$saved = $null
if (Test-Path -LiteralPath (Join-Path $target 'index.html')) {
    $label = if ($cur -and $cur.tag) { $cur.tag -replace '[/\\:]', '_' } else { "untracked-$stamp" }
    $saved = Join-Path $store $label
    $n = 1
    while (Test-Path -LiteralPath $saved) { $saved = Join-Path $store "$label-$stamp-$n"; $n++ }   # never overwrite a backup
    New-Item -ItemType Directory -Force -Path $saved | Out-Null
    Copy-Item -Path (Join-Path ([WildcardPattern]::Escape($target)) '*') -Destination $saved -Recurse -Force
    if ($cur) { $cur | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $saved 'install-record.json') -Encoding utf8NoBOM }
}

# mirror the backup in (install-record.json is the backup's own note, not part of the build)
$stage = Join-Path ([IO.Path]::GetTempPath()) ("wallpaper-restore-$stamp-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
Copy-Item -LiteralPath $src.FullName -Destination $stage -Recurse
Remove-Item -LiteralPath (Join-Path $stage 'install-record.json') -ErrorAction SilentlyContinue
try { & (Join-Path $PSScriptRoot 'Install-Wallpaper.ps1') -Source $stage -Name $Name -ProjectsRoot $ProjectsRoot -Keep $keep }
finally { Remove-Item -LiteralPath $stage -Recurse -Force }

$was = Join-Path $src.FullName 'install-record.json'
$orig = if (Test-Path -LiteralPath $was) { Get-Content -LiteralPath $was -Raw -Encoding UTF8 | ConvertFrom-Json } else { $null }
$rec = [ordered]@{
    kind = 'restore'; time = (Get-Date).ToString('o'); name = $Name; tag = $(if ($orig) { $orig.tag } else { $null }); commit = $(if ($orig) { $orig.commit } else { $null })
    branch = $(if ($orig) { $orig.branch } else { $null }); from = $src.FullName; replaced = $(if ($cur) { $cur.tag } else { $null }); backup = $saved; target = $target
}
New-Item -ItemType Directory -Force -Path $store | Out-Null
$rec | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $current -Encoding utf8NoBOM
Add-Content -LiteralPath (Join-Path $store 'log.jsonl') -Value ($rec | ConvertTo-Json -Depth 5 -Compress) -Encoding utf8NoBOM
Write-Host "Restored $($src.Name) to $target$(if ($saved) { "; the build it replaced is in $saved" }). Reload the wallpaper in Wallpaper Engine."

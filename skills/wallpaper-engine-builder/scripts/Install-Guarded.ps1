<#
.SYNOPSIS
  Installs the wallpaper only after the regression guard passes, backs up the build it replaces, tags the
  installed commit and records the install, so Restore-Wallpaper.ps1 can put the previous build back in
  one command.
.DESCRIPTION
  In order:
   1. Refuses a checkout with uncommitted changes, untracked files included (the tag must name exactly
      what is installed), unless -AllowDirty (recorded as dirty).
   2. Runs the guard (-Check, default npm run -s guard, in a child pwsh in the repo), unless -SkipChecks
      with a -Reason (recorded). A failure stops here: nothing is built or installed.
   3. Builds dist (npm run -s build), unless -NoBuild (use the repo's dist as it is) or -Dist (a build folder
      made elsewhere).
   4. Copies the installed build to <BackupRoot>\<Name>\<its tag> (the tag of the install that put it
      there, or untracked-<time> for a build installed some other way).
   5. Installs with Install-Wallpaper.ps1 (the profile's install_ignore files in the target are kept) and
      verifies that every installed file matches the build by SHA-256 (install_ignore files skipped).
   6. Tags the commit install/<Name>/<yyyyMMdd-HHmmss> (a lightweight tag, never signed) and writes
      <BackupRoot>\<Name>\current.json and a line in log.jsonl.
  Writes only to the Wallpaper Engine projects folder (the target), BackupRoot and the repo's tags. Never
  touches Wallpaper Engine's config.json and never stops or restarts Wallpaper Engine.

  Defaults: -Repo is the git root of the current folder. -ProjectsRoot is <Wallpaper Engine>\projects\myprojects
  (found like Install-Wallpaper.ps1: -WallpaperEngineDir, else WALLPAPER_ENGINE_DIR, else through Steam).
  -BackupRoot is the profile's backup_root, else <the repo's parent>\installs (shared by every worktree of
  the project). Backups are the size of a build and nothing prunes them. The restore commands it prints
  name -BackupRoot and -ProjectsRoot, so they work from any folder.
.EXAMPLE
  pwsh -NoProfile -File Install-Guarded.ps1 -Name my-wallpaper -Repo <project> -WhatIf
.EXAMPLE
  pwsh -NoProfile -File Install-Guarded.ps1 -Name my-wallpaper
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [string] $Name,
    [string] $Repo,            # the project checkout (default: the git root of the current folder)
    [string] $ProjectsRoot,    # default: Get-WeProjectsRoot
    [string] $WallpaperEngineDir,   # the Wallpaper Engine folder, when -ProjectsRoot isn't given and discovery fails
    [string] $BackupRoot,      # default: the profile's backup_root, else <Repo's parent>\installs
    [ValidateNotNullOrEmpty()] [string] $Check = 'npm run -s guard',   # the regression guard command, run in the repo
    [switch] $SkipChecks,
    [string] $Reason,
    [switch] $AllowDirty,
    [switch] $NoBuild,
    [switch] $NoTag,
    [string] $Dist             # the build folder (default: the repo's dist, built in step 3); tests pass their own
)
if ($PSVersionTable.PSVersion.Major -lt 7) {
    [Console]::Error.WriteLine("wallpaper-engine-builder needs PowerShell 7 (pwsh). This is Windows PowerShell $($PSVersionTable.PSVersion): install PowerShell 7 (winget install Microsoft.PowerShell) and run this script with pwsh.")
    exit 2
}
$ErrorActionPreference = 'Stop'
if (-not $Name) { throw '-Name is required.' }
. (Join-Path $PSScriptRoot 'WallpaperEngine.ps1')
if ($Name -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]*$' -or $Name -match '\.\.') { throw "Invalid -Name '$Name': letters, digits, '.', '_' or '-' only." }
if ($SkipChecks -and -not $Reason) { throw '-SkipChecks needs a -Reason (it is recorded with the install).' }
$repo = Resolve-WeRepo -Repo $Repo
$BackupRoot = Resolve-WeBackupRoot -BackupRoot $BackupRoot -Repo $repo
if (-not $ProjectsRoot) {
    try { $ProjectsRoot = Get-WeProjectsRoot -WallpaperEngineDir $WallpaperEngineDir }
    catch { [Console]::Error.WriteLine("$($_.Exception.Message) Or pass -ProjectsRoot <Wallpaper Engine>\projects\myprojects. Nothing was installed."); exit 2 }
}
if (-not (Test-Path -LiteralPath $ProjectsRoot -PathType Container)) {
    throw "No projects folder at ${ProjectsRoot}: create a wallpaper in Wallpaper Engine once, or pass -ProjectsRoot. Nothing was installed."
}
$ignore = @(Get-WeInstallIgnore)   # files a helper owns in the target after install

function Invoke-Git { param([string[]] $A) $o = & git -C $repo @A 2>&1; if ($LASTEXITCODE) { throw "git $($A -join ' '): $o" }; $o }
$commit = (Invoke-Git @('rev-parse', 'HEAD')).Trim()
$branch = (Invoke-Git @('rev-parse', '--abbrev-ref', 'HEAD')).Trim()
$dirty = @(Invoke-Git @('status', '--porcelain', '--untracked-files=normal')) | Where-Object { $_ }
if ($dirty -and -not $AllowDirty) { throw "Uncommitted changes (commit first, or -AllowDirty). Nothing was installed:`n$($dirty -join "`n")" }

$target = Join-Path $ProjectsRoot $Name
$store = Join-Path $BackupRoot $Name
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$tag = "install/$Name/$stamp"

# 2. the guard, in a child pwsh so a check that calls exit cannot end this script
$checks = 'skipped'
if (-not $SkipChecks) {
    Write-Host "== regression guard ($Check) =="
    $pwsh = (Get-Process -Id $PID).Path
    Push-Location -LiteralPath $repo
    try { & $pwsh -NoProfile -NonInteractive -Command $Check; $ok = ($LASTEXITCODE -eq 0) } finally { Pop-Location }
    if (-not $ok) { throw "The regression guard failed (exit $LASTEXITCODE): nothing was built or installed. Fix it, or record the change the user approved in the guard's approved list." }
    $checks = 'passed'
}

# 3. build
$dist = if ($Dist) { (Resolve-Path -LiteralPath $Dist).Path } else { Join-Path $repo 'dist' }
if (-not $NoBuild -and -not $Dist) { Push-Location -LiteralPath $repo; try { & npm run -s build; if ($LASTEXITCODE) { throw 'npm run build failed. Nothing was installed.' } } finally { Pop-Location } }
if (-not (Test-Path -LiteralPath (Join-Path $dist 'index.html'))) { throw "No build in $dist (no index.html). Nothing was installed." }

if (-not $PSCmdlet.ShouldProcess($target, "Back up, install $commit ($branch), tag $tag")) { return }

# 4. back up what is installed now, under the tag of the install that put it there
$current = Join-Path $store 'current.json'
$prev = if (Test-Path -LiteralPath $current) { Get-Content -LiteralPath $current -Raw -Encoding UTF8 | ConvertFrom-Json } else { $null }
$backup = $null
if (Test-Path -LiteralPath (Join-Path $target 'index.html')) {
    $label = if ($prev -and $prev.tag) { ($prev.tag -replace '[/\\:]', '_') } else { "untracked-$stamp" }
    $backup = Join-Path $store $label
    $n = 1
    while (Test-Path -LiteralPath $backup) { $backup = Join-Path $store "$label-$stamp-$n"; $n++ }   # never overwrite a backup
    New-Item -ItemType Directory -Force -Path $backup | Out-Null
    Copy-Item -Path (Join-Path ([WildcardPattern]::Escape($target)) '*') -Destination $backup -Recurse -Force
    if ($prev) { $prev | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $backup 'install-record.json') -Encoding utf8NoBOM }
    Write-Host "Backed up the installed build to $backup"
}

$restoreScript = Join-Path $PSScriptRoot 'Restore-Wallpaper.ps1'
# The printed restore commands name both roots as full paths, so they work from any folder.
$full = { param($p) $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($p) }
$restoreCmd = "pwsh -NoProfile -File `"$restoreScript`" -Name '$Name' -BackupRoot `"$(& $full $BackupRoot)`" -ProjectsRoot `"$(& $full $ProjectsRoot)`""
# Steps 5 and 6 can fail after the live build was backed up and before current.json names this install.
# current.json then still describes the previous install, so a plain Restore (no -To) would bring back the
# build from before the one that was live. On any failure here, name the backup just made instead.
try {
    # 5. install and verify
    & (Join-Path $PSScriptRoot 'Install-Wallpaper.ps1') -Source $dist -Name $Name -ProjectsRoot $ProjectsRoot -Keep $ignore
    $bad = foreach ($f in Get-ChildItem -LiteralPath $dist -Recurse -File) {
        $rel = [IO.Path]::GetRelativePath($dist, $f.FullName)
        if ($ignore -contains [string](ConvertTo-WeRelPath $rel)) { continue }
        $d = Join-Path $target $rel
        if (-not (Test-Path -LiteralPath $d) -or (Get-FileHash -LiteralPath $d).Hash -ne (Get-FileHash -LiteralPath $f.FullName).Hash) { $rel }
    }
    if ($bad) { throw "Installed files differ from the build: $($bad -join ', ')." }

    # 6. tag and record (tag.gpgSign=false: a lightweight tag must not turn into a signed one that opens an editor)
    if (-not $NoTag) { Invoke-Git @('-c', 'tag.gpgSign=false', 'tag', $tag, $commit) | Out-Null }
    $rec = [ordered]@{
        kind = 'install'; time = (Get-Date).ToString('o'); name = $Name; tag = $(if ($NoTag) { $null } else { $tag }); commit = $commit; branch = $branch
        dirty = [bool]$dirty; checks = $checks; reason = $Reason; replaced = $(if ($prev) { $prev.tag } else { $null }); backup = $backup; target = $target
    }
    New-Item -ItemType Directory -Force -Path $store | Out-Null
    $rec | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $current -Encoding utf8NoBOM
    Add-Content -LiteralPath (Join-Path $store 'log.jsonl') -Value ($rec | ConvertTo-Json -Depth 5 -Compress) -Encoding utf8NoBOM
} catch {
    $why = $_.Exception.Message
    if ($backup) {
        throw "Install of $commit failed after the live build was backed up: $why`nThe build that was live is in $backup. Put it back with:`n  $restoreCmd -To '$(Split-Path $backup -Leaf)'`n(not a plain Restore: current.json still describes the install before, so it would restore an older build)."
    }
    throw "Install of $commit failed: $why`nNo build was installed under $target before, so there is nothing to restore; fix the problem and install again."
}
Write-Host "Installed $commit ($branch)$(if (-not $NoTag) { " as $tag" }). Undo: $restoreCmd"

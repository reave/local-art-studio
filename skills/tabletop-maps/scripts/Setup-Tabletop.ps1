<#
.SYNOPSIS
  Setup for the tabletop-maps skill: finds a Python for it and writes the per-user profile
  (~\.claude\local-art-studio\tabletop-maps.json).

.DESCRIPTION
  -Plan (the default) only looks at the PC and prints what it found and what -Install would do.
  It writes and installs nothing. Show the plan to the user and get their OK before -Install.

  The Python is, in order: the one given with -Python; local-ai-art's embedded Python
  (<stack>\ComfyUI_windows_portable\python_embeded\python.exe, which already has numpy, Pillow and scipy);
  else a new venv at <profile folder>\tabletop-venv on a system Python 3.11+ (found with py -3) with the
  pinned packages installed from PyPI.

  -Install does that, runs the smoke test (tabletop.py version), then writes the profile. An existing
  profile keeps its grid, platforms, style defaults and rules. Safe to re-run.

  Blender (optional, for the 3D commands). -Plan always says whether one is found: the profile's `blender`, then
  `blender` on PATH, then the newest %ProgramFiles%\Blender Foundation\Blender <ver>\blender.exe. -Plan -Blender adds
  the download plan (zip, official mirror, size, licence, install folder) and offers it only when none is found.
  -Install -Blender records a found Blender in the profile (nothing downloaded), or else downloads the portable zip,
  checks its SHA256 against Blender's .sha256 file (a mismatch deletes the zip and exits 1), unblocks and extracts it,
  runs `blender.exe -b --version` and records the path. -Plan also reports node 22+, gltf-transform and ktx (KTX-Software 4.4+),
  which are optional and never installed by this script.

.EXAMPLE
  .\Setup-Tabletop.ps1 -Plan
  .\Setup-Tabletop.ps1 -Install
  .\Setup-Tabletop.ps1 -Install -Python <path to python.exe>
  .\Setup-Tabletop.ps1 -Plan -Blender
  .\Setup-Tabletop.ps1 -Install -Blender
#>
[CmdletBinding()]
param(
    [switch] $Plan,
    [switch] $Install,
    [string] $Python,
    [switch] $Blender
)
$ErrorActionPreference = 'Stop'
if ($Plan -and $Install) { Write-Host 'Use -Plan or -Install, not both.'; exit 1 }
. (Join-Path $PSScriptRoot 'SetupLogic.ps1')

$artProfile = Get-TabletopProfile -Name 'local-ai-art'
$existing = Get-TabletopProfile
$artSkill = Get-TabletopArtSkillDir $artProfile
$system = if ($Python) { $null } else { Find-TabletopSystemPython }
$choice = Get-TabletopPythonChoice -ArtProfile $artProfile -SystemPython $system -Python $Python
$packages = @(Get-TabletopPackages)
$profilePath = Join-Path (Get-TabletopProfileDir) 'tabletop-maps.json'

Write-Host 'tabletop-maps setup'
Write-Host ''
Write-Host ('local-ai-art:   ' + $(if ($artSkill) { "found at $artSkill (painting, tokens, props and animation will work)" }
                                   elseif ($artProfile) { 'its profile exists but its skill folder was not found (painting will exit 2 until it is)' }
                                   else { 'not set up (layout, guides, checks and exports still work; painting needs it)' }))
Write-Host ('Existing profile: ' + $(if ($existing) { $profilePath + ' (its settings are kept)' } else { 'none yet' }))
Write-Host ''
switch ($choice.Kind) {
    'none' {
        Write-Host "Python:         NOT FOUND - $($choice.Note)."
        Write-Host 'Install Python 3.11 or newer for Windows (python.org), or set up local-ai-art, then run -Plan again.'
    }
    default {
        Write-Host "Python:         $($choice.Python)"
        Write-Host "                $($choice.Note)"
    }
}
Write-Host ''
if ($choice.Kind -eq 'venv') {
    Write-Host 'Packages (pinned, verified on PyPI for cp311-cp313 win_amd64):'
    foreach ($p in $packages) { Write-Host ('  {0,-7} {1,-8} {2}' -f $p.Name, $p.Version, $p.License) }
    Write-Host ''
    Write-Host 'With -Install:'
    Write-Host "  1. python -m venv $($choice.VenvDir)   (base: $($choice.BasePython))"
    Write-Host "  2. pip install $(($packages | ForEach-Object { '{0}=={1}' -f $_.Name, $_.Version }) -join ' ')   (downloads from PyPI)"
} elseif ($choice.Kind -in @('embedded', 'given')) {
    $report = Get-TabletopPackageReport -Python $choice.Python
    if ($report.Error) {
        Write-Host "Packages:       $($report.Error); -Install will fail."
    } elseif ($report.Missing.Count -gt 0) {
        Write-Host ("Packages:       missing: {0}; -Install will fail (pick another Python with -Python)." -f ($report.Missing -join ', '))
    } else {
        Write-Host ('Packages:       verified: ' + ((@('numpy', 'Pillow', 'scipy') | ForEach-Object { '{0} {1}' -f $_, $report.Versions[$_] }) -join ', '))
    }
    Write-Host 'With -Install: nothing is downloaded; it checks the packages again.'
}
if ($choice.Kind -ne 'none') {
    Write-Host "  then the smoke test (tabletop.py version) and writing $profilePath"
}

# ---- Blender and optional tools ----
$blenderFound = Find-BlenderInstall -ProfileBlender (Get-TabletopValue $existing 'blender')
$blenderGone = $null
if ($blenderFound -and $blenderFound.Missing) { $blenderGone = $blenderFound.Path; $blenderFound = $null }
$blenderPlan = Get-BlenderPlan
Write-Host ''
if ($blenderFound) {
    $vtext = Get-BlenderVersionText -Exe $blenderFound.Path
    if (-not $vtext) { $vtext = $(if ($blenderFound.Version) { "Blender $($blenderFound.Version)" } else { 'Blender (version unknown)' }) }
    Write-Host ("Blender:        {0} found at {1} ({2})" -f $vtext, $blenderFound.Path, $blenderFound.Source)
    if ($Blender) {
        Write-Host '                No download is offered. With -Install -Blender the path is recorded in the profile.'
    }
} elseif ($blenderGone) {
    Write-Host "Blender:        configured but missing: $blenderGone"
    Write-Host '                The 3D commands exit 2 until the profile''s blender path is fixed (or set to null to search again);'
    Write-Host '                nothing else is searched. -Plan -Blender shows the download plan; -Install -Blender records the new install in its place.'
    if ($Blender) {
        $standard = Find-BlenderInstall -ProfileBlender $null -NoPath
        if ($standard) {
            Write-Host ("                Blender {0} is installed at {1}; to use it, set the profile's blender to null (or to that path) and run -Install -Blender." -f $standard.Version, $standard.Path)
        }
    }
} else {
    Write-Host 'Blender:        not found (optional; only the 3D commands need it).'
    if (-not $Blender) { Write-Host '                Run -Plan -Blender to see the download plan.' }
}
if ($Blender -and -not $blenderFound) {
    Write-Host ''
    Write-Host "Blender $($blenderPlan.Version) LTS, portable zip for Windows x64:"
    Write-Host "  file:     $($blenderPlan.ZipName)"
    Write-Host "  from:     $($blenderPlan.ZipUrl)   (an official Blender mirror)"
    Write-Host "  checksum: $($blenderPlan.ShaUrl)   (the zip is refused on a mismatch)"
    Write-Host "  size:     $(Format-BlenderSize $blenderPlan.SizeBytes) download"
    Write-Host "  licence:  $($blenderPlan.License)"
    Write-Host "  install:  $($blenderPlan.InstallDir)   (recorded in the profile as `"blender`")"
    Write-Host 'With -Install -Blender: download, check SHA256, unblock, extract, run blender.exe -b --version, record the path.'
}
Write-Host ''
Write-Host 'Optional tools (never installed by this script):'
foreach ($t in @(Get-OptionalToolReport)) {
    Write-Host ('  {0,-25} {1}' -f $t.Name, $(if ($t.Present) { "found: $($t.Detail)" } else { $t.Detail }))
    if (-not $t.Present) { Write-Host ('  {0,-25} {1}' -f '', $t.Install) }
}
if (-not $Install) {
    Write-Host ''
    Write-Host 'Plan only: nothing was installed or written. Run again with -Install after the user agrees.'
    exit 0
}

# ---- -Install ----
if ($choice.Kind -eq 'none') { Write-Host 'Cannot install: no usable Python (see above).'; exit 2 }
if ($choice.Kind -eq 'venv') {
    if (-not (Test-Path -LiteralPath $choice.Python)) {
        & $choice.BasePython -m venv $choice.VenvDir
        if ($LASTEXITCODE -ne 0) { Write-Host "Creating the venv failed (exit $LASTEXITCODE)."; exit 1 }
    }
    $pins = @($packages | ForEach-Object { '{0}=={1}' -f $_.Name, $_.Version })
    & $choice.Python -m pip install --disable-pip-version-check @pins
    if ($LASTEXITCODE -ne 0) { Write-Host "pip install failed (exit $LASTEXITCODE)."; exit 1 }
}
$missing = @(Get-TabletopMissingPackages -Python $choice.Python)
if ($missing.Count -gt 0) {
    Write-Host ("That Python cannot import: {0}. Pick another with -Python, or let the venv route install them." -f ($missing -join ', '))
    exit 1
}
$smoke = & $choice.Python -I (Join-Path $PSScriptRoot 'tabletop.py') version 2>&1 | Out-String
if ($LASTEXITCODE -ne 0) { Write-Host "Smoke test failed (tabletop.py version, exit $LASTEXITCODE):"; Write-Host $smoke; exit 1 }
Write-Host ('Smoke test: ' + $smoke.Trim())
$blenderPath = $null
if ($Blender) {
    if ($blenderFound) {
        $blenderPath = $blenderFound.Path
        Write-Host "Blender: using the one found at $blenderPath (nothing downloaded)."
        $bv = Get-BlenderVersionText -Exe $blenderPath
        if (-not $bv) { Write-Host "Blender: $blenderPath did not answer -b --version."; exit 1 }
        Write-Host "Blender smoke test: $bv"
    } else {
        $r = Install-BlenderPortable -Plan $blenderPlan -DownloadDir (Join-Path (Get-TabletopProfileDir) 'downloads')
        Write-Host $r.Message
        if (-not $r.Ok) { exit 1 }
        $blenderPath = $r.Path
    }
}
$path = Save-TabletopProfile -Data (New-TabletopProfile -Python $choice.Python -ArtSkillDir $artSkill -Existing $existing -Blender $blenderPath)
Write-Host "Profile written: $path"
exit 0

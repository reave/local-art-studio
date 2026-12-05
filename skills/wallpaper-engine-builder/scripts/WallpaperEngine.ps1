if ($PSVersionTable.PSVersion.Major -lt 7) {
    [Console]::Error.WriteLine("wallpaper-engine-builder needs PowerShell 7 (pwsh). This is Windows PowerShell $($PSVersionTable.PSVersion): install PowerShell 7 (winget install Microsoft.PowerShell) and run this script with pwsh.")
    exit 2
}
# Shared helpers for this skill's scripts. Dot-source it:  . (Join-Path $PSScriptRoot 'WallpaperEngine.ps1')
# Loading it only defines functions: it reads nothing, writes nothing and prints nothing.
#
#   Find-WallpaperEngineDir   the Wallpaper Engine install folder (the one holding wallpaper64.exe)
#   Get-WeProjectsRoot        <that folder>\projects\myprojects
#   Get-WebProfilePath        the per-user profile file of this skill
#   Get-WebProfile            the profile as an object, or $null when there is none
#   Save-WebProfile           writes the whole profile, replacing the file (UTF-8 without a BOM, atomically)
#   Update-WebProfile         sets some top-level keys and keeps the rest (read, merge, write like Save-WebProfile)
#   Get-WeInstallIgnore       the profile's install_ignore, normalised (lower case, '/' separators)
#   Resolve-WeRepo            a project checkout: -Repo, else the git root of the current folder
#   Resolve-WeBackupRoot      where guarded installs keep backups: -BackupRoot, profile backup_root, <repo parent>\installs
#   status (run it: pwsh WallpaperEngine.ps1 status)  read-only: is Wallpaper Engine installed and running; exit 2 with a plain message when not
#   Get-WeGpuBudgetVerdict    Measure-WallpaperGpuMemory's verdict against -BudgetMB or the profile's vram_cap_mb

# Read-only. Order: -WallpaperEngineDir, WALLPAPER_ENGINE_DIR, Steam's uninstall entry for app 431960, then
# every Steam library listed in libraryfolders.vdf (Steam found via HKCU SteamPath, HKLM WOW6432Node
# InstallPath, HKLM InstallPath). A folder named by the parameter or the variable must hold wallpaper64.exe:
# if it doesn't, this throws rather than quietly using another install. The two registry readers are
# script blocks so tests can replace them; each returns folder paths (strings, $null entries are skipped).
function Find-WallpaperEngineDir {
    [CmdletBinding()]
    param(
        [string] $WallpaperEngineDir,
        [scriptblock] $UninstallReader = {
            foreach ($k in 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Steam App 431960',
                           'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Steam App 431960') {
                (Get-ItemProperty -LiteralPath $k -Name InstallLocation -ErrorAction SilentlyContinue).InstallLocation
            }
        },
        [scriptblock] $SteamRootReader = {
            (Get-ItemProperty -LiteralPath 'HKCU:\Software\Valve\Steam' -Name SteamPath -ErrorAction SilentlyContinue).SteamPath
            (Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\WOW6432Node\Valve\Steam' -Name InstallPath -ErrorAction SilentlyContinue).InstallPath
            (Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Valve\Steam' -Name InstallPath -ErrorAction SilentlyContinue).InstallPath
        }
    )
    # [IO.File]::Exists: no throw for a missing drive or a malformed path.
    $isWe = { param($d) $d -and [IO.File]::Exists([IO.Path]::Combine([string]$d, 'wallpaper64.exe')) }
    $full = { param($d) [IO.Path]::GetFullPath([string]$d).TrimEnd('\', '/') }
    foreach ($named in @(@($WallpaperEngineDir, '-WallpaperEngineDir'), @($env:WALLPAPER_ENGINE_DIR, 'WALLPAPER_ENGINE_DIR'))) {
        if (-not $named[0]) { continue }
        if (& $isWe $named[0]) { return (& $full $named[0]) }
        throw "No wallpaper64.exe in '$($named[0])' (from $($named[1])). Point it at the Wallpaper Engine folder that holds wallpaper64.exe."
    }
    foreach ($d in @(& $UninstallReader)) { if (& $isWe $d) { return (& $full $d) } }
    $roots = @(& $SteamRootReader | Where-Object { $_ } | ForEach-Object { ([string]$_) -replace '/', '\' } | Select-Object -Unique)
    $libs = [System.Collections.Generic.List[string]]::new()
    foreach ($r in $roots) {
        $libs.Add($r)
        $vdf = Join-Path $r 'steamapps\libraryfolders.vdf'
        if (Test-Path -LiteralPath $vdf -PathType Leaf) {
            foreach ($m in [regex]::Matches((Get-Content -LiteralPath $vdf -Raw -Encoding UTF8), '"path"\s+"([^"]+)"')) {
                $libs.Add(($m.Groups[1].Value -replace '\\\\', '\'))
            }
        }
    }
    foreach ($l in ($libs | Select-Object -Unique)) {
        $d = Join-Path $l 'steamapps\common\wallpaper_engine'
        if (& $isWe $d) { return (& $full $d) }
    }
    throw 'Wallpaper Engine is not installed, or not found. Pass -WallpaperEngineDir or set WALLPAPER_ENGINE_DIR.'
}

# <Wallpaper Engine>\projects\myprojects (local projects: "Installed > My Wallpapers"). Not checked for
# existence: callers say what to do when it is missing.
function Get-WeProjectsRoot {
    [CmdletBinding()]
    param([string] $WallpaperEngineDir)
    Join-Path (Find-WallpaperEngineDir -WallpaperEngineDir $WallpaperEngineDir) 'projects\myprojects'
}

# $env:LOCAL_ART_STUDIO_HOME\wallpaper-engine-builder.json, else ~/.claude/local-art-studio/wallpaper-engine-builder.json
# (the same folder rule as local-ai-art's profile).
function Get-WebProfilePath {
    $dir = $env:LOCAL_ART_STUDIO_HOME
    if (-not $dir) { $dir = Join-Path (Join-Path $HOME '.claude') 'local-art-studio' }
    Join-Path $dir 'wallpaper-engine-builder.json'
}

# The profile as a PSCustomObject, or $null when the file is missing or empty. -Encoding UTF8 reads a
# BOM-less file correctly and still strips a BOM (Windows PowerShell 5.1 writes one).
function Get-WebProfile {
    $path = Get-WebProfilePath
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return $null }
    $text = Get-Content -LiteralPath $path -Raw -Encoding UTF8
    if (-not $text -or -not $text.Trim()) { return $null }
    try { return ($text | ConvertFrom-Json -ErrorAction Stop) }
    catch { throw "The profile $path is not valid JSON ($($_.Exception.Message)). Fix it, or save it again with Save-WebProfile." }
}

# Writes the profile: -Data is a hashtable, [ordered] or PSCustomObject. UTF-8 WITHOUT a BOM (Python's json
# rejects one), atomically (a temp file in the same folder, then replace). Returns the profile path.
function Save-WebProfile {
    param([Parameter(Mandatory)] $Data)
    $path = Get-WebProfilePath
    $dir = Split-Path -Parent $path
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $json = ($Data | ConvertTo-Json -Depth 20) + "`n"
    $tmp = Join-Path $dir ('wallpaper-engine-builder.' + [guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [IO.File]::WriteAllText($tmp, $json, (New-Object Text.UTF8Encoding $false))
        # [NullString]: a plain $null becomes "" when passed to a .NET string parameter, and Replace rejects "".
        if (Test-Path -LiteralPath $path) { [IO.File]::Replace($tmp, $path, [NullString]::Value) }
        else { [IO.File]::Move($tmp, $path) }
    } finally {
        if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
    }
    $path
}

# Sets some top-level keys of the profile and keeps every other key: reads the profile (a BOM is fine), sets
# each key of -Set (a key the profile lacks is added; $null is stored as null) and writes the result through
# Save-WebProfile (UTF-8 without a BOM, atomically). With no profile yet it creates one. Use it to save one
# fact, e.g.  Update-WebProfile -Set @{ vram_cap_mb = 900 }; Save-WebProfile replaces the whole file.
# Returns the profile path.
function Update-WebProfile {
    param([Parameter(Mandatory)] [Collections.IDictionary] $Set)
    $current = Get-WebProfile
    if ($null -ne $current -and $current -isnot [pscustomobject]) {
        throw "The profile $(Get-WebProfilePath) is not a JSON object. Fix it, or write a whole profile with Save-WebProfile."
    }
    $data = [ordered]@{}
    if ($current) { foreach ($p in $current.PSObject.Properties) { $data[$p.Name] = $p.Value } }
    foreach ($k in $Set.Keys) { $data[[string]$k] = $Set[$k] }
    Save-WebProfile -Data $data
}

# The profile's install_ignore (files a helper writes next to the page after install), lower case with '/'
# separators, so it compares with relative paths from either slash style. An empty list when absent.
function Get-WeInstallIgnore {
    $p = Get-WebProfile
    @(ConvertTo-WeRelPath @($p.install_ignore))
}
function ConvertTo-WeRelPath([string[]] $Paths) {
    @($Paths | Where-Object { $_ } | ForEach-Object { $_.Replace('\', '/').TrimStart('/').ToLowerInvariant() })
}

# A project checkout: -Repo when given (must exist), else the git root of the current folder.
function Resolve-WeRepo {
    [CmdletBinding()]
    param([string] $Repo)
    if ($Repo) {
        $r = Resolve-Path -LiteralPath $Repo -ErrorAction SilentlyContinue
        if (-not $r) { throw "Repo folder not found: $Repo" }
        return $r.Path
    }
    $top = & git rev-parse --show-toplevel 2>$null
    if ($LASTEXITCODE -or -not $top) { throw "Not inside a git repository: pass -Repo <project folder> (or run from inside the project)." }
    [IO.Path]::GetFullPath(($top | Select-Object -First 1).Trim())
}

# Where Install-Guarded and Restore-Wallpaper keep backups and records: -BackupRoot when not empty, else the
# profile's backup_root, else <the repo's parent>\installs (shared by every worktree of the project).
function Resolve-WeBackupRoot {
    [CmdletBinding()]
    param([string] $BackupRoot, [string] $Repo)
    if ($BackupRoot) { return $BackupRoot }
    $fromProfile = $null; $wp = Get-WebProfile; if ($wp) { $fromProfile = $wp.backup_root }
    if ($fromProfile) { return [string]$fromProfile }
    try { $r = Resolve-WeRepo -Repo $Repo }
    catch { throw "No backup root: pass -BackupRoot, set backup_root in the profile ($(Get-WebProfilePath)), or pass -Repo. $($_.Exception.Message)" }
    Join-Path (Split-Path -Parent $r) 'installs'
}

# The budget verdict for Measure-WallpaperGpuMemory.ps1, kept apart from the GPU counters so it can be
# tested. The cap is -BudgetMB when passed, else the profile's vram_cap_mb. With neither there is no
# verdict: the result has no budgetMB or withinBudget, only a budgetNote saying how to set the cap.
# Returns an ordered dictionary to merge into the report.
function Get-WeGpuBudgetVerdict {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)] [double] $WebPeakMB,
        [int] $BudgetMB
    )
    if ($PSBoundParameters.ContainsKey('BudgetMB')) {
        if ($BudgetMB -le 0) { throw "-BudgetMB must be a positive number of MB (got $BudgetMB)." }
        $cap = $BudgetMB; $source = '-BudgetMB'
    } else {
        $raw = $null; $wp = Get-WebProfile; if ($wp) { $raw = $wp.vram_cap_mb }
        if ($null -eq $raw -or "$raw" -eq '') {
            return [ordered]@{
                budgetNote = "No budget set, so no verdict. Pass -BudgetMB <MB>, or save the cap agreed with the user with Update-WebProfile -Set @{ vram_cap_mb = <MB> } (in this skill's scripts\WallpaperEngine.ps1; profile: $(Get-WebProfilePath))."
            }
        }
        $n = 0.0
        if (-not [double]::TryParse("$raw", [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref] $n) -or $n -le 0) {
            throw "vram_cap_mb in $(Get-WebProfilePath) must be a positive number of MB (got '$raw')."
        }
        $cap = $n; $source = 'profile vram_cap_mb'
    }
    [ordered]@{ budgetMB = $cap; budgetSource = $source; withinBudget = ($WebPeakMB -le $cap) }
}

# Run directly (not dot-sourced) with the word `status`: read-only report. Exit 0 when Wallpaper Engine is
# installed and running; exit 2 with a plain message when it is not installed or not running.
if ($MyInvocation.InvocationName -ne '.' -and $args.Count -gt 0 -and $args[0] -eq 'status') {
    $weDir = $null
    try { $weDir = Find-WallpaperEngineDir } catch { $weDir = $null }
    if (-not $weDir) { [Console]::Error.WriteLine('Wallpaper Engine is not installed (or not found). Pass -WallpaperEngineDir to the scripts or set WALLPAPER_ENGINE_DIR.'); exit 2 }
    $running = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -match '^(wallpaper32|wallpaper64)$' })
    if (-not $running.Count) { [Console]::Error.WriteLine("Wallpaper Engine is not running (it is installed at $weDir)."); exit 2 }
    Write-Output "Wallpaper Engine is installed at $weDir and running."
    exit 0
}

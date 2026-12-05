<#
.SYNOPSIS
  Clean-profile check of a built share zip: installs nothing, starts no ComfyUI, uses no GPU.

.DESCRIPTION
  .\check-share.ps1 -Zip <local-art-studio-x.y.z.zip> [-Package friend|full] [-Shell both|pwsh|powershell] [-Keep]

  Simulates the friend's fresh PC. Every step runs in a child process (pwsh 7 and powershell.exe 5.1, one
  after the other) whose environment is rebuilt from scratch:
    - USERPROFILE, HOME, HOMEDRIVE/HOMEPATH, APPDATA, LOCALAPPDATA, TEMP, TMP and LOCAL_ART_STUDIO_HOME all point
      into a fresh temp root whose name has a space and a non-ASCII letter;
    - PATH loses every entry under the repo, every .venv entry and every entry on the repo's drive when that is
      not the temp drive; VIRTUAL_ENV, PYTHON* and the skills' test hooks are removed.
  The legacy-config migration (a config.json in the skill folder, or ~\.claude\skills\local-ai-art\config.json
  under the user's home) cannot reach the owner's files: a zip holds no config.json and the home is the temp
  root. Both facts are asserted (steps "isolation" and "legacy config").

  Steps per shell: isolation, extract, legacy config, Install-Stack -Plan, comfy.ps1 status (exit 2, "not set
  up"), Setup-Tabletop -Plan, profile (a stand-in for `Setup-Tabletop.ps1 -Install -Python <system python>`,
  which would download packages when the system Python lacks them: the check writes the profile itself with
  Setup's own discovery), tabletop version, brief check, layout gen, guides, export --to all --allow-no-art,
  export --to glb (PASS, and glb\map.glb is written; the generic package of `export all` lists map.glb),
  claude plugin validate (when claude is on PATH).

  -Package full: the zip is the `full` share package (local-art-studio-full-x.y.z.zip), which also holds
  skills\wallpaper-engine-builder. The check then runs that skill's read-only steps (step names `wallpaper-engine
  status` and `wallpaper host info`: WallpaperEngine.ps1 and Get-WallpaperHostInfo.ps1) in the clean profile. The
  scripts are PowerShell 7 only, by design. In pwsh 7 (WALLPAPER_ENGINE_DIR pointing at an empty folder, as on a
  clean PC) `status` must exit 2 with "Wallpaper Engine is not installed" or "is not running", and the host probe
  must exit 0 and report found: false. In powershell.exe 5.1 each must exit 2
  with "wallpaper-engine-builder needs PowerShell 7 (pwsh)". Nothing is installed, started or written. With
  `friend` (the default) the zip must not hold the wallpaper skill.

  -InstallTabletop (off by default, so the check downloads nothing): when the system Python lacks numpy, Pillow or
  scipy, run the real `Setup-Tabletop.ps1 -Install` instead of the stand-in. It builds a venv inside the temp root and
  pip-installs three pinned packages from PyPI (about 150 MB). Without the switch those steps are SKIPped.

  -RequireFull: exit 3 when any map-pipeline step (profile, tabletop version, brief check, layout gen, guides,
  export all, export glb) is SKIPped. -InstallTabletop implies it. Without either, a run with those steps SKIPped exits 0 but the
  summary says "map pipeline NOT exercised".

  Every step is PASS, FAIL or SKIP with a reason. Output of every child, and the written profile, is scanned for
  repo paths, .venv and (when the temp root is not on it) the repo's drive. Exit code: 0 when nothing FAILed,
  1 otherwise, 3 for -RequireFull with a skipped map step, 2 for bad input.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string] $Zip,
    [ValidateSet('friend', 'full')] [string] $Package = 'friend',
    [ValidateSet('both', 'pwsh', 'powershell')] [string] $Shell = 'both',
    [int] $TimeoutSec = 300,
    [switch] $Keep,
    [switch] $InstallTabletop,
    [switch] $RequireFull
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).ProviderPath
if (-not (Test-Path -LiteralPath $Zip -PathType Leaf)) { Write-Host "bad input: zip not found"; exit 2 }
$zipFull = (Resolve-Path -LiteralPath $Zip).ProviderPath

$script:Rows = New-Object System.Collections.ArrayList
$script:Shared = @{}

function Add-Row {
    param([string] $Shell, [string] $Step, [string] $Status, [string] $Reason)
    [void]$script:Rows.Add([pscustomobject]@{ Shell = $Shell; Step = $Step; Status = $Status; Reason = $Reason })
    Write-Host ('{0,-5} {1,-11} {2,-34} {3}' -f $Status, $Shell, $Step, $Reason)
}

# One argument as CommandLineToArgvW will read it back.
function ConvertTo-CmdArg {
    param([AllowEmptyString()][string] $Argument)
    if ($Argument.Length -gt 0 -and $Argument -notmatch '[\s"]') { return $Argument }
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.Append('"')
    $bs = 0
    foreach ($ch in $Argument.ToCharArray()) {
        if ($ch -eq [char]'\') { $bs++; continue }
        if ($ch -eq [char]'"') { [void]$sb.Append('\', $bs * 2 + 1); [void]$sb.Append('"') }
        else { [void]$sb.Append('\', $bs); [void]$sb.Append($ch) }
        $bs = 0
    }
    [void]$sb.Append('\', $bs * 2); [void]$sb.Append('"')
    return $sb.ToString()
}

# ---- the isolated environment -------------------------------------------------------------------------------
$tempParent = [IO.Path]::GetTempPath()
$uni = [string][char]0x00FC
$root = Join-Path $tempParent ('check share ' + $uni + ' ' + [guid]::NewGuid().ToString('N').Substring(0, 8))
$helpers = Join-Path $root 'helpers'
New-Item -ItemType Directory -Force -Path $root, $helpers | Out-Null
$tempDrive = [IO.Path]::GetPathRoot($root).Substring(0, 2).ToUpperInvariant()
$repoDrive = $repo.Substring(0, 2).ToUpperInvariant()
# Per-shell folders (set by Initialize-ShellHome): every shell starts on a fresh PC.
$homeDir = $null; $lashHome = $null; $work = $null; $childEnv = $null

# The owner's real profile locations, captured before the environment is rewritten. The real home itself is not
# banned (the system Python lives under it); its .claude, AppData\Roaming, the non-Python parts of AppData\Local
# and a real LOCAL_ART_STUDIO_HOME are.
$realHome = $env:USERPROFILE
$realPaths = New-Object System.Collections.ArrayList
if ($realHome) { [void]$realPaths.Add((Join-Path $realHome '.claude')) }
if ($env:APPDATA) { [void]$realPaths.Add($env:APPDATA) }
if ($env:LOCAL_ART_STUDIO_HOME) { [void]$realPaths.Add($env:LOCAL_ART_STUDIO_HOME) }
if ($env:LOCALAPPDATA -and (Test-Path -LiteralPath $env:LOCALAPPDATA)) {
    foreach ($d in (Get-ChildItem -LiteralPath $env:LOCALAPPDATA -Directory -ErrorAction SilentlyContinue)) {
        if ($d.Name -in @('Programs', 'Temp', 'Microsoft')) { continue }   # Python installs; this check's temp root; PowerShell's own
        [void]$realPaths.Add($d.FullName)
    }
}

# Strings that must never show in a child's output or in the profile.
$forbidden = New-Object System.Collections.ArrayList
foreach ($p in @($repo, ($repo -replace '\\', '/'))) { [void]$forbidden.Add($p.ToLowerInvariant()) }
[void]$forbidden.Add('\.venv')
[void]$forbidden.Add('/.venv')
if ($repoDrive -ne $tempDrive) { [void]$forbidden.Add($repoDrive.ToLowerInvariant() + '\'); [void]$forbidden.Add($repoDrive.ToLowerInvariant() + '/') }
foreach ($p in $realPaths) {
    $p = $p.TrimEnd('\', '/')
    if ($p.Length -lt 4) { continue }
    [void]$forbidden.Add($p.ToLowerInvariant()); [void]$forbidden.Add(($p -replace '\\', '/').ToLowerInvariant())
}

function Initialize-ShellHome {
    param([string] $Name)
    $tag = ($Name -replace '[^A-Za-z0-9]', '')
    $script:homeDir = Join-Path $root ("home $tag " + $uni)
    $script:lashHome = Join-Path $root ("las home $tag " + $uni)
    $script:work = Join-Path $root ("work $tag " + $uni)
    foreach ($d in @($homeDir, $lashHome, $work, (Join-Path $homeDir 'AppData\Roaming'), (Join-Path $homeDir 'AppData\Local'), (Join-Path $homeDir 'Temp'))) {
        New-Item -ItemType Directory -Force -Path $d | Out-Null
    }
    $script:childEnv = New-ChildEnv
}

function Get-ForbiddenHit {
    param([string] $Text)
    $low = $Text.ToLowerInvariant()
    foreach ($f in $forbidden) { if ($low.Contains($f)) { return $f } }
    return $null
}

function New-ChildEnv {
    $drop = '^(VIRTUAL_ENV|PYTHON.*|LART_TEST_.*|COMFY.*|CLAUDE_CONFIG_DIR|CONDA.*|PIP_.*|LOCAL_ART_STUDIO_HOME|PSModulePath)$'
    $e = [ordered]@{}
    foreach ($kv in [Environment]::GetEnvironmentVariables().GetEnumerator()) {
        if ($kv.Key -match $drop) { continue }
        $e[[string]$kv.Key] = [string]$kv.Value
    }
    $keep = @()
    foreach ($entry in ([string]$e['PATH']).Split(';')) {
        if (-not $entry) { continue }
        $low = $entry.ToLowerInvariant()
        if ($low.Contains('.venv') -or $low.StartsWith($repo.ToLowerInvariant())) { continue }
        if ($repoDrive -ne $tempDrive -and $low.StartsWith($repoDrive.ToLowerInvariant())) { continue }
        $keep += $entry
    }
    $e['PATH'] = ($keep -join ';')
    $e['USERPROFILE'] = $homeDir
    $e['HOME'] = $homeDir
    $e['HOMEDRIVE'] = $homeDir.Substring(0, 2)
    $e['HOMEPATH'] = $homeDir.Substring(2)
    $e['APPDATA'] = Join-Path $homeDir 'AppData\Roaming'
    $e['LOCALAPPDATA'] = Join-Path $homeDir 'AppData\Local'
    $e['TEMP'] = Join-Path $homeDir 'Temp'
    $e['TMP'] = Join-Path $homeDir 'Temp'
    $e['LOCAL_ART_STUDIO_HOME'] = $lashHome
    return $e
}

# Runs an executable with the isolated environment. Returns Exit, Out (stdout + stderr) and TimedOut.
function Invoke-Child {
    param([string] $Exe, [string[]] $Arguments, [string] $Cwd = $work, [hashtable] $ExtraEnv = @{})
    $utf8 = New-Object System.Text.UTF8Encoding $false
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $Exe
    $psi.Arguments = (@($Arguments | ForEach-Object { ConvertTo-CmdArg $_ }) -join ' ')
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = $utf8
    $psi.StandardErrorEncoding = $utf8
    $psi.WorkingDirectory = $Cwd
    $psi.EnvironmentVariables.Clear()
    foreach ($k in $childEnv.Keys) { $psi.EnvironmentVariables[$k] = $childEnv[$k] }
    foreach ($k in $ExtraEnv.Keys) { $psi.EnvironmentVariables[$k] = [string]$ExtraEnv[$k] }
    $p = [System.Diagnostics.Process]::Start($psi)
    $so = $p.StandardOutput.ReadToEndAsync()
    $se = $p.StandardError.ReadToEndAsync()
    $timedOut = -not $p.WaitForExit($TimeoutSec * 1000)
    if ($timedOut) {   # only the child this function started, and its descendants
        try { & taskkill.exe /T /F /PID $p.Id 2>&1 | Out-Null } catch { }
        try { $p.Kill() } catch { }
    }
    [void]$p.WaitForExit(15000)
    [void]$so.Wait(15000); [void]$se.Wait(15000)
    $text = ''
    if ($so.IsCompleted) { $text += $so.Result }
    if ($se.IsCompleted) { $text += $se.Result }
    $code = 1
    if ($p.HasExited) { $code = $p.ExitCode }
    return [pscustomobject]@{ Exit = $code; Out = $text; TimedOut = $timedOut }
}

# ---- helper scripts (ASCII only; they run inside the isolated children) -------------------------------------
function Write-Helper {
    param([string] $Name, [string] $Text)
    $path = Join-Path $helpers $Name
    $prefix = "try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch { }
"
    [IO.File]::WriteAllText($path, ($prefix + $Text), (New-Object System.Text.UTF8Encoding $false))
    return $path
}
$probe = Write-Helper 'probe.ps1' @'
Write-Output ('HOME=' + $HOME)
Write-Output ('USERPROFILE=' + $env:USERPROFILE)
Write-Output ('APPDATA=' + $env:APPDATA)
Write-Output ('LOCALAPPDATA=' + $env:LOCALAPPDATA)
Write-Output ('TEMP=' + $env:TEMP)
Write-Output ('LASH=' + $env:LOCAL_ART_STUDIO_HOME)
'@
$legacy = Write-Helper 'legacy.ps1' @'
$ErrorActionPreference = 'Stop'
$skillDir = $env:LAS_CHECK_SKILL
. (Join-Path $skillDir 'scripts\Profile.ps1')
$l = Get-LartLegacyConfig -SkillDir $skillDir
Write-Output ('LEGACY_PS=' + $(if ($l) { 'FOUND' } else { 'none' }))
$cfg = Get-LartProfile -Skill 'local-ai-art' -LegacyConfig $l
Write-Output ('PROFILE_PS=' + $(if ($cfg) { 'FOUND' } else { 'none' }))
if ($env:LAS_CHECK_PY) {
    $code = "import sys; sys.path.insert(0, sys.argv[1]); import lart_profile as p; print('LEGACY_PY=' + ('FOUND' if p.find_legacy(sys.argv[2], 'local-ai-art') else 'none')); print('PROFILE_PY=' + ('FOUND' if p.load('local-ai-art', p.find_legacy(sys.argv[2], 'local-ai-art')) else 'none'))"
    & $env:LAS_CHECK_PY -I -c $code (Join-Path $skillDir 'scripts') $skillDir
}
'@
$profileHelper = Write-Helper 'profile.ps1' @'
$ErrorActionPreference = 'Stop'
. (Join-Path $env:LAS_CHECK_TT 'scripts\SetupLogic.ps1')
$py = Find-TabletopSystemPython
if (-not $py) { Write-Output 'NOPYTHON'; exit 3 }
Write-Output ('PYTHON=' + $py)
$missing = @(Get-TabletopMissingPackages -Python $py)
if ($missing.Count -gt 0) { Write-Output ('MISSING=' + ($missing -join ',')); exit 4 }
if ($env:LAS_CHECK_WRITE -eq '1') {
    $path = Save-TabletopProfile -Data (New-TabletopProfile -Python $py -ArtSkillDir $null -Existing $null)
    Write-Output 'PROFILE_WRITTEN'
}
'@

# ---- the steps ----------------------------------------------------------------------------------------------
function Test-Step {
    # Runs one child step and records PASS / FAIL. -Expect: exit codes that pass; -Match: regex the output needs.
    param([string] $ShellName, [string] $Exe, [string] $Step, [string[]] $Arguments, [int[]] $Expect = @(0),
          [string] $Match = '', [string] $Cwd = $work, [hashtable] $ExtraEnv = @{})
    try { $r = Invoke-Child -Exe $Exe -Arguments $Arguments -Cwd $Cwd -ExtraEnv $ExtraEnv }
    catch { Add-Row $ShellName $Step 'FAIL' ('could not start: ' + $_.Exception.GetType().Name); return $null }
    if ($r.TimedOut) { Add-Row $ShellName $Step 'FAIL' "timed out after $TimeoutSec s"; return $r }
    $hit = Get-ForbiddenHit $r.Out
    if ($hit) { Add-Row $ShellName $Step 'FAIL' 'output names a repo, .venv or owner-drive path (the friend has none)'; return $r }
    if ($Expect -notcontains $r.Exit) { Add-Row $ShellName $Step 'FAIL' ("exit $($r.Exit), expected " + ($Expect -join '/')); return $r }
    if ($Match -and $r.Out -notmatch $Match) { Add-Row $ShellName $Step 'FAIL' "exit $($r.Exit) but output lacks /$Match/"; return $r }
    Add-Row $ShellName $Step 'PASS' "exit $($r.Exit)"
    return $r
}

function Get-Line {
    param([string] $Text, [string] $Key)
    foreach ($l in ($Text -split "`r?`n")) { if ($l.StartsWith($Key + '=')) { return $l.Substring($Key.Length + 1).Trim() } }
    return $null
}

$stepNames = @('isolation', 'extract zip', 'legacy config', 'Install-Stack -Plan', 'Install-Stack wrote nothing', 'comfy.ps1 status',
               'Setup-Tabletop -Plan', 'profile', 'tabletop version', 'brief check', 'layout gen', 'guides', 'export all',
               'export glb', 'claude plugin validate')
# The steps that exercise the map pipeline from the share.
$mapSteps = @('profile', 'tabletop version', 'brief check', 'layout gen', 'guides', 'export all', 'export glb')

if ($Package -eq 'full') { $stepNames = @($stepNames | Where-Object { $_ -ne 'claude plugin validate' }) + @('wallpaper engine status', 'wallpaper host info', 'claude plugin validate') }

function Invoke-ShellSteps {
    param([string] $Name, [string] $Exe)
    Initialize-ShellHome $Name
    try { Invoke-ShellBody -Name $Name -Exe $Exe }
    catch { Add-Row $Name 'check crashed' 'FAIL' $_.Exception.GetType().Name }
    foreach ($s in $stepNames) {   # the table always has the same shape: a step that did not run is SKIP
        if (-not @($script:Rows | Where-Object { $_.Shell -eq $Name -and $_.Step -eq $s })) { Add-Row $Name $s 'SKIP' 'not run: an earlier step failed' }
    }
}

function Invoke-ShellBody {
    param([string] $Name, [string] $Exe)
    $ps = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File')
    $ext = Join-Path $root ("extract $Name " + $uni)
    $out = Join-Path $work $Name
    New-Item -ItemType Directory -Force -Path $out | Out-Null

    # isolation: the child's own view of home and temp
    $r = Invoke-Child -Exe $Exe -Arguments ($ps + $probe)
    $bad = @()
    $want = @{ HOME = $homeDir; USERPROFILE = $homeDir; APPDATA = (Join-Path $homeDir 'AppData\Roaming'); LOCALAPPDATA = (Join-Path $homeDir 'AppData\Local')
               TEMP = (Join-Path $homeDir 'Temp'); LASH = $lashHome }
    foreach ($k in $want.Keys) { if ((Get-Line $r.Out $k) -ne $want[$k]) { $bad += $k } }
    if ($bad.Count -gt 0) { Add-Row $Name 'isolation' 'FAIL' ('not isolated: ' + ($bad -join ',')) }
    else { Add-Row $Name 'isolation' 'PASS' 'HOME, USERPROFILE, APPDATA, LOCALAPPDATA, TEMP, LOCAL_ART_STUDIO_HOME are in the temp root' }

    # 1. extract (the friend's own shell does it)
    $r = Test-Step $Name $Exe 'extract zip' @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command',
        '$ProgressPreference = ''SilentlyContinue''; Expand-Archive -LiteralPath $env:LAS_CHECK_ZIP -DestinationPath $env:LAS_CHECK_EXT -Force') `
        -ExtraEnv @{ LAS_CHECK_ZIP = $zipFull; LAS_CHECK_EXT = $ext }
    $art = Join-Path $ext 'skills\local-ai-art'
    $tt = Join-Path $ext 'skills\tabletop-maps'
    if (-not ((Test-Path -LiteralPath (Join-Path $art 'scripts\comfy.ps1')) -and (Test-Path -LiteralPath (Join-Path $tt 'scripts\tabletop.ps1')))) {
        Add-Row $Name 'extract layout' 'FAIL' 'the zip lacks skills\local-ai-art or skills\tabletop-maps scripts'
        return
    }

    $wp = Join-Path $ext 'skills\wallpaper-engine-builder'
    $hasWp = Test-Path -LiteralPath $wp
    if ($Package -eq 'friend' -and $hasWp) { Add-Row $Name 'extract layout' 'FAIL' 'the friend package holds skills\wallpaper-engine-builder'; return }
    if ($Package -eq 'full' -and -not (Test-Path -LiteralPath (Join-Path $wp 'scripts\Get-WallpaperHostInfo.ps1'))) {
        Add-Row $Name 'extract layout' 'FAIL' 'the full package lacks skills\wallpaper-engine-builder scripts'
        return
    }

    # the python the friend's PC would find, as Setup's own discovery reports it
    $r = Invoke-Child -Exe $Exe -Arguments ($ps + $profileHelper) -ExtraEnv @{ LAS_CHECK_TT = $tt }
    $py = Get-Line $r.Out 'PYTHON'
    $profileOk = ($r.Exit -eq 0)

    # legacy config cannot be reached
    $cfgInZip = @(Get-ChildItem -LiteralPath $ext -Recurse -Filter 'config.json' -File -ErrorAction SilentlyContinue)
    $lr = Invoke-Child -Exe $Exe -Arguments ($ps + $legacy) -ExtraEnv @{ LAS_CHECK_SKILL = $art; LAS_CHECK_PY = $(if ($py) { $py } else { '' }) }
    $bits = @()
    if ($cfgInZip.Count -gt 0) { $bits += 'the zip holds a config.json' }
    if ((Get-Line $lr.Out 'LEGACY_PS') -ne 'none') { $bits += 'PowerShell found a legacy config' }
    if ((Get-Line $lr.Out 'PROFILE_PS') -ne 'none') { $bits += 'PowerShell loaded a profile' }
    if ($py) {
        if ((Get-Line $lr.Out 'LEGACY_PY') -ne 'none') { $bits += 'Python found a legacy config' }
        if ((Get-Line $lr.Out 'PROFILE_PY') -ne 'none') { $bits += 'Python loaded a profile' }
    }
    if (@(Get-ChildItem -LiteralPath $lashHome -Filter 'local-ai-art.json' -ErrorAction SilentlyContinue).Count -gt 0) { $bits += 'a local-ai-art profile appeared' }
    if ($bits.Count -gt 0) { Add-Row $Name 'legacy config' 'FAIL' ($bits -join '; ') }
    else { Add-Row $Name 'legacy config' 'PASS' ('no config.json in the zip; no legacy config or profile found by PowerShell' + $(if ($py) { ' or Python' } else { ' (Python half skipped: no Python)' })) }

    # 2. local-ai-art plan (read-only)
    $before = @(Get-ChildItem -LiteralPath $lashHome -Recurse -Force -ErrorAction SilentlyContinue).Count
    $r = Test-Step $Name $Exe 'Install-Stack -Plan' ($ps + (Join-Path $art 'scripts\Install-Stack.ps1') + '-Plan') -Match '== Plan'
    $after = @(Get-ChildItem -LiteralPath $lashHome -Recurse -Force -ErrorAction SilentlyContinue).Count
    if ($after -ne $before) { Add-Row $Name 'Install-Stack wrote nothing' 'FAIL' 'the plan wrote into the profile folder' }
    else { Add-Row $Name 'Install-Stack wrote nothing' 'PASS' 'profile folder unchanged' }

    # 3. comfy status: not set up, exit 2
    [void](Test-Step $Name $Exe 'comfy.ps1 status' ($ps + (Join-Path $art 'scripts\comfy.ps1') + 'status') -Expect @(2) -Match 'not set up')

    # 3b. full package: the wallpaper skill's read-only steps. pwsh 7 only by design; 5.1 must say so, never crash.
    if ($Package -eq 'full') {
        $we = Join-Path $wp 'scripts\WallpaperEngine.ps1'
        $hi = Join-Path $wp 'scripts\Get-WallpaperHostInfo.ps1'
        if ($Name -like 'ps 5*') {
            $m = 'wallpaper-engine-builder needs PowerShell 7 \(pwsh\)'
            [void](Test-Step $Name $Exe 'wallpaper engine status' ($ps + $we + 'status') -Expect @(2) -Match $m)
            [void](Test-Step $Name $Exe 'wallpaper host info' ($ps + $hi) -Expect @(2) -Match $m)
        } else {
            # A clean PC has no Wallpaper Engine; the owner's has. WALLPAPER_ENGINE_DIR points at a folder that
            # holds no wallpaper64.exe, so the scripts see "not installed" whatever this PC has (the registry and
            # Steam libraries are only consulted when it is unset).
            $none = @{ WALLPAPER_ENGINE_DIR = (Join-Path $work 'no wallpaper engine here') }
            [void](Test-Step $Name $Exe 'wallpaper engine status' ($ps + $we + 'status') -Expect @(2) -Match 'Wallpaper Engine is not (installed|running)' -ExtraEnv $none)
            # Get-WallpaperHostInfo exits 0 by design and reports found: false.
            [void](Test-Step $Name $Exe 'wallpaper host info' ($ps + $hi) -Expect @(0) -Match '"found":\s*false' -ExtraEnv $none)
        }
    }

    # 4. tabletop plan, and the interpreter it names
    $r = Test-Step $Name $Exe 'Setup-Tabletop -Plan' ($ps + (Join-Path $tt 'scripts\Setup-Tabletop.ps1') + '-Plan') -Match 'Plan only'
    if ($r -and $r.Out -notmatch 'Python:\s+NOT FOUND') {
        $pyAscii = [regex]::Match($py, '^[\x20-\x7E]*').Value   # a console may not show non-ASCII letters; match the part before them
        if ($py -and $r.Out -notmatch [regex]::Escape($pyAscii)) { Add-Row $Name 'plan names the PATH python' 'FAIL' 'the plan does not name the interpreter Setup discovers' }
        elseif ($py) { Add-Row $Name 'plan names the PATH python' 'PASS' 'the plan names the discovered interpreter' }
    }

    # profile: the stand-in for -Install -Python (see the header)
    if (-not $profileOk -and $py -and $InstallTabletop) {
        $r = Test-Step $Name $Exe 'Setup-Tabletop -Install' ($ps + (Join-Path $tt 'scripts\Setup-Tabletop.ps1') + '-Install') -Match 'Profile written'
        $profileOk = ($r -and $r.Exit -eq 0)
        if (-not $profileOk) { return }
    } elseif ($profileOk) {
        $w = Invoke-Child -Exe $Exe -Arguments ($ps + $profileHelper) -ExtraEnv @{ LAS_CHECK_TT = $tt; LAS_CHECK_WRITE = '1' }
        if ($w.Exit -ne 0) { Add-Row $Name 'profile' 'FAIL' "writing the profile exited $($w.Exit)"; return }
    }
    if (-not $profileOk) {
        $why = if (-not $py) { 'no system Python 3.11+ on PATH' } else { 'the system Python lacks numpy, Pillow or scipy; the real -Install would download them from PyPI, which this check never does (use -InstallTabletop to allow it)' }
        Add-Row $Name 'profile' 'SKIP' $why
        foreach ($s in 'tabletop version', 'brief check', 'layout gen', 'guides', 'export all', 'export glb') { Add-Row $Name $s 'SKIP' 'needs the profile step' }
    } else {
        $profText = ''
        $pf = Join-Path $lashHome 'tabletop-maps.json'
        if (Test-Path -LiteralPath $pf) { $profText = [IO.File]::ReadAllText($pf, [Text.Encoding]::UTF8) }
        $pyHit = Get-ForbiddenHit ($profText + ' ' + $py)
        if ($pyHit -or -not (Test-Path -LiteralPath $pf)) { Add-Row $Name 'profile' 'FAIL' 'no profile, or it names a repo, .venv or owner-drive path' }
        else { Add-Row $Name 'profile' 'PASS' 'written in the temp home; python from PATH, not a .venv or repo path' }

        $tabletop = Join-Path $tt 'scripts\tabletop.ps1'
        # 5. version
        [void](Test-Step $Name $Exe 'tabletop version' ($ps + $tabletop + 'version') -Match 'tabletop-maps \d')

        # 6. brief check on the shipped example brief
        $brief = Join-Path $tt 'assets\examples\crypt.brief.json'
        if (-not (Test-Path -LiteralPath $brief)) { Add-Row $Name 'brief check' 'FAIL' 'assets\examples\crypt.brief.json is not in the zip'; return }
        [void](Test-Step $Name $Exe 'brief check' ($ps + $tabletop + 'brief' + 'check' + $brief))

        # 7. layout gen -> guides -> export all
        $layout = Join-Path $out ('crypt ' + $uni + '.layout.json')
        $r = Test-Step $Name $Exe 'layout gen' ($ps + $tabletop + 'layout' + 'gen' + '--brief' + $brief + '--seed' + '1' + '--out' + $layout)
        if (-not (Test-Path -LiteralPath $layout)) { Add-Row $Name 'guides' 'SKIP' 'no layout'; Add-Row $Name 'export all' 'SKIP' 'no layout'; Add-Row $Name 'export glb' 'SKIP' 'no layout'; return }
        $guides = Join-Path $out ('guides ' + $uni)
        $r = Test-Step $Name $Exe 'guides' ($ps + $tabletop + 'guides' + $layout + '--out' + $guides)
        if ($r -and $r.Exit -eq 0 -and @(Get-ChildItem -LiteralPath $guides -Filter '*.png' -ErrorAction SilentlyContinue).Count -eq 0) { Add-Row $Name 'guides wrote images' 'FAIL' 'no guide PNG was written' }
        $exp = Join-Path $out ('export ' + $uni)
        $r = Test-Step $Name $Exe 'export all' ($ps + $tabletop + 'export' + $layout + '--to' + 'all' + '--allow-no-art' + '--out' + $exp)
        if ($r -and $r.Exit -eq 0) {
            $missing = @('uvtt', 'foundry', 'roll20', 'generic') | Where-Object { -not (Test-Path -LiteralPath (Join-Path $exp $_)) }
            if (@($missing).Count -gt 0) { Add-Row $Name 'export all wrote targets' 'FAIL' ('missing: ' + ($missing -join ',')) }
            else { Add-Row $Name 'export all wrote targets' 'PASS' 'uvtt, foundry, roll20, generic' }
        }

        # 8. the 3D scene: --to glb must PASS and write glb\map.glb, and the generic package of `export all` lists map.glb
        $glb = Join-Path $out ('glb ' + $uni)
        $r = Test-Step $Name $Exe 'export glb' ($ps + $tabletop + 'export' + $layout + '--to' + 'glb' + '--allow-no-art' + '--out' + $glb)
        if ($r -and $r.Exit -eq 0) {
            if (Test-Path -LiteralPath (Join-Path $glb 'glb\map.glb') -PathType Leaf) { Add-Row $Name 'export glb wrote map.glb' 'PASS' 'glb\map.glb' }
            else { Add-Row $Name 'export glb wrote map.glb' 'FAIL' 'glb\map.glb is missing' }
        }
        $generic = Join-Path $exp 'generic'
        $manifest = Join-Path $generic 'manifest.json'
        if ((Test-Path -LiteralPath $manifest) -and (Test-Path -LiteralPath (Join-Path $generic 'map.glb') -PathType Leaf) -and ((Get-Content -LiteralPath $manifest -Raw -Encoding UTF8) -match 'map\.glb')) {
            Add-Row $Name 'generic package lists map.glb' 'PASS' 'generic\map.glb is in manifest.json'
        } else {
            Add-Row $Name 'generic package lists map.glb' 'FAIL' 'generic\map.glb or its manifest entry is missing'
        }
    }

    # 9. claude plugin validate
    if ($script:Shared.Claude) {
        [void](Test-Step $Name $script:Shared.Claude 'claude plugin validate' @('plugin', 'validate', $ext) -Match '(?i)(pass|valid|success)')
    } else {
        Add-Row $Name 'claude plugin validate' 'SKIP' 'claude is not on PATH'
    }
}

# ---- run ----------------------------------------------------------------------------------------------------
$claude = Get-Command claude -ErrorAction SilentlyContinue | Select-Object -First 1
if ($claude) { $script:Shared.Claude = $claude.Source }

$shells = @()
if ($Shell -in @('both', 'pwsh')) {
    $pw = Get-Command pwsh -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($pw) { $shells += [pscustomobject]@{ Name = 'pwsh 7'; Exe = $pw.Source } }
    else { Add-Row 'pwsh 7' 'all steps' 'SKIP' 'pwsh is not installed' }
}
if ($Shell -in @('both', 'powershell')) {
    $win = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    if (Test-Path -LiteralPath $win) { $shells += [pscustomobject]@{ Name = 'ps 5.1'; Exe = $win } }
    else { Add-Row 'ps 5.1' 'all steps' 'SKIP' 'powershell.exe 5.1 not found' }
}

try {
    foreach ($s in $shells) { Invoke-ShellSteps -Name $s.Name -Exe $s.Exe }
} finally {
    if (-not $Keep -and (Test-Path -LiteralPath $root) -and $root.StartsWith($tempParent)) {
        Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
    }
}

$pass = @($script:Rows | Where-Object Status -eq 'PASS').Count
$fail = @($script:Rows | Where-Object Status -eq 'FAIL').Count
$skip = @($script:Rows | Where-Object Status -eq 'SKIP').Count
$mapSkips = @($script:Rows | Where-Object { $_.Status -eq 'SKIP' -and $mapSteps -contains $_.Step })
Write-Host ''
$perShell = @($script:Rows | Group-Object Shell | ForEach-Object { "$($_.Name)=$($_.Count)" }) -join ', '
Write-Host "check-share: $pass PASS, $fail FAIL, $skip SKIP (rows per shell: $perShell)"
$verified = @($script:Rows | Where-Object Status -eq 'PASS' | ForEach-Object { $_.Step } | Select-Object -Unique)
$skipped = @($script:Rows | Where-Object Status -eq 'SKIP' | ForEach-Object { $_.Step } | Select-Object -Unique)
Write-Host ('verified: ' + ($verified -join ', '))
Write-Host ('skipped:  ' + $(if ($skipped.Count) { $skipped -join ', ' } else { '(none)' }))
if ($mapSkips.Count -gt 0) { Write-Host "map pipeline NOT exercised ($($mapSkips.Count) tabletop step(s) SKIPped; the clean-PC route needs -InstallTabletop)" }
if ($fail -gt 0) { exit 1 }
if (($RequireFull -or $InstallTabletop) -and $mapSkips.Count -gt 0) { exit 3 }
exit 0

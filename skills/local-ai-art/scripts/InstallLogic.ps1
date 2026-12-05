# Decision helpers for Install-Stack.ps1. They download nothing and start nothing, so tests can call them.
# Dot-source after Profile.ps1 (Get-LartProfileForInstall uses Get-LartProfile).

# "a,b" / @('a','b') / @('a,b') -> unique, trimmed, non-empty names.
function Split-LartList {
    param([string[]] $Values)
    return @($Values | ForEach-Object { "$_".Split(',') } | ForEach-Object { $_.Trim() } | Where-Object { $_ } | Select-Object -Unique)
}

# Names of a hashtable / ordered dictionary / PSCustomObject (a profile's licenses_accepted), or @().
function Get-LartKeys {
    param($Map)
    if ($null -eq $Map) { return @() }
    if ($Map -is [System.Collections.IDictionary]) { return @($Map.Keys | ForEach-Object { "$_" }) }
    return @($Map.PSObject.Properties | ForEach-Object Name)
}

# Ids that are not catalogue model ids (an empty array when all are known).
function Get-LartUnknownModelIds {
    param([string[]] $Ids, [Parameter(Mandatory)] $Manifest)
    $known = @($Manifest.models | ForEach-Object id)
    return @($Ids | Where-Object { $known -notcontains $_ })
}

# Accepted licences after adding -AcceptLicenses ids with today's date. Existing entries (dates, "migrated")
# are kept as they are. Returns an ordered dictionary (ConvertTo-Json writes {} when empty).
function Add-LartAcceptedLicenses {
    param($Existing, [string[]] $Ids = @(), [string] $Date = (Get-Date -Format 'yyyy-MM-dd'))
    $out = [ordered]@{}
    foreach ($k in (Get-LartKeys $Existing)) {
        $out[$k] = if ($Existing -is [System.Collections.IDictionary]) { $Existing[$k] } else { $Existing.$k }
    }
    foreach ($id in $Ids) { if (-not $out.Contains($id)) { $out[$id] = $Date } }
    return , $out
}

# Value of one key of a hashtable / ordered dictionary / PSCustomObject, or $null.
function Get-LartValue {
    param($Map, [string] $Key)
    if ($null -eq $Map) { return $null }
    if ($Map -is [System.Collections.IDictionary]) { if ($Map.Contains($Key)) { return $Map[$Key] } else { return $null } }
    $p = $Map.PSObject.Properties[$Key]
    if ($p) { return $p.Value }
    return $null
}

# Is there a ComfyUI portable install in this folder? Recognised by its Python.
function Test-LartExistingInstall {
    param([Parameter(Mandatory)] [string] $StackDir)
    return [bool](Test-Path -LiteralPath (Join-Path $StackDir 'ComfyUI_windows_portable\python_embeded\python.exe') -PathType Leaf)
}

# Which folder the installer works on. An explicit -StackDir wins. Without one, the profile's stack_dir (so
# adding a group to an existing install doesn't start a fresh install in the default folder), else the default.
# Returns Path, Source ('parameter' / 'profile' / 'default'), Existing (a ComfyUI install is there) and Message
# (what the plan says about the choice, or '' when there is nothing to say).
function Resolve-LartStackDir {
    param([string] $StackDir, $LartProfile, [Parameter(Mandatory)] [string] $DefaultDir)
    $fromProfile = Get-LartValue $LartProfile 'stack_dir'
    if ($StackDir) { $path = $StackDir; $source = 'parameter' }
    elseif ($fromProfile) { $path = "$fromProfile"; $source = 'profile' }
    else { $path = $DefaultDir; $source = 'default' }
    $existing = Test-LartExistingInstall -StackDir $path
    $msg = ''
    if ($source -eq 'profile' -and $existing) {
        $msg = "Using the existing install at $path (stack_dir in the profile). Pass -StackDir to install somewhere else."
    } elseif ($source -eq 'profile') {
        $msg = "The profile names $path as the install folder, but there is no ComfyUI there (its Python is missing), so the plan installs it there. Pass -StackDir to pick another folder."
    } elseif ($existing) {
        $msg = "Using the existing install at $path."
    }
    return [pscustomobject]@{ Path = $path; Source = $source; Existing = $existing; Message = $msg }
}

# What the plan says about one model's licence, or $null for commercial-OK models. Text and Color for Say.
function Get-LartLicenceNote {
    param([Parameter(Mandatory)] $Model, $Accepted, [string[]] $AcceptIds = @())
    if ($Model.commercial_output -eq 'yes') { return $null }
    $id = $Model.id
    if ((Get-LartKeys $Accepted) -contains $id) {
        return [pscustomobject]@{ Text = ("Licence accepted ({0})" -f (Get-LartValue $Accepted $id)); Color = 'Gray' }
    }
    if ($AcceptIds -contains $id) {
        return [pscustomobject]@{ Text = ("Licence will be recorded as accepted on -Install (-AcceptLicenses {0})" -f $id); Color = 'Yellow' }
    }
    return [pscustomobject]@{ Text = ("Needs the user's OK before use: -AcceptLicenses {0} on -Install, or later: comfy license accept {0}" -f $id); Color = 'Yellow' }
}

# ------------------------------------------------------------------ "this PC can't run it" stops
# Each returns $null when fine, or ExitCode, Message (printed red) and Hint (printed yellow, may be '').
function New-LartStop {
    param([int] $ExitCode, [string] $Message, [string] $Hint = '')
    return [pscustomobject]@{ ExitCode = $ExitCode; Message = $Message; Hint = $Hint }
}

# The highest tier (full, offload, images) whose video memory AND RAM limits this PC meets, or $null.
function Select-LartTier {
    param([double] $VramGB, [double] $RamGB, [Parameter(Mandatory)] $Tiers)
    foreach ($t in 'full', 'offload', 'images') {
        if ($VramGB -ge $Tiers.$t.min_vram_gb -and $RamGB -ge $Tiers.$t.min_ram_gb) { return $t }
    }
    return $null
}

function Get-LartMemoryStop {
    param([double] $VramGB, [double] $RamGB, [Parameter(Mandatory)] $Tiers)
    if (Select-LartTier -VramGB $VramGB -RamGB $RamGB -Tiers $Tiers) { return $null }
    return New-LartStop 3 ("This GPU/RAM ($VramGB GB / $RamGB GB) is below the minimum for even image generation ({0} GB video memory, {1} GB RAM)." -f $Tiers.images.min_vram_gb, $Tiers.images.min_ram_gb)
}

function Get-LartDriverStop {
    param([bool] $HasNvidiaSmi)
    if ($HasNvidiaSmi) { return $null }
    return New-LartStop 3 'No NVIDIA GPU driver found (nvidia-smi is missing).' 'This skill needs an NVIDIA graphics card. AMD/Intel GPUs and Macs need a different ComfyUI install; see references/setup.md.'
}

# The ComfyUI build for the driver's CUDA version: the one with the highest min_cuda the driver meets, or $null.
function Select-LartComfyBuild {
    param([double] $Cuda, [Parameter(Mandatory)] $Builds)
    $best = $null; $bestMin = -1
    foreach ($p in $Builds.PSObject.Properties) {
        $min = [double]$p.Value.min_cuda
        if ($Cuda -ge $min -and $min -gt $bestMin) { $best = $p.Name; $bestMin = $min }
    }
    return $best
}

function Get-LartCudaStop {
    param([double] $Cuda, [Parameter(Mandatory)] $Builds)
    if (Select-LartComfyBuild -Cuda $Cuda -Builds $Builds) { return $null }
    return New-LartStop 3 "The NVIDIA driver is too old (CUDA $Cuda). Update it from nvidia.com or the NVIDIA app, then re-run."
}

# FullPath: the install folder, made absolute. DriveType: Win32_LogicalDisk.DriveType of its drive (3 = local
# fixed disk), $null when the drive wasn't found.
function Get-LartStackLocationStop {
    param([Parameter(Mandatory)] [string] $FullPath, $DriveType)
    if ($FullPath.StartsWith('\\')) { return New-LartStop 4 "The install folder must be on a local drive, not a network path ($FullPath)." }
    $drive = Split-Path -Qualifier $FullPath
    if ($null -eq $DriveType -or [int]$DriveType -ne 3) {
        return New-LartStop 4 "$drive is not a local fixed disk (network/removable). Models load far too slowly from there; pick a local drive with -StackDir."
    }
    return $null
}

function Get-LartFreeSpaceStop {
    param([double] $NeedGB, [double] $FreeGB, [string] $Drive)
    if ($NeedGB -le $FreeGB) { return $null }
    return New-LartStop 4 "Not enough free disk space on $Drive. Pick another local drive with -StackDir."
}

# Extra groups that have their own entry in the manifest's tiers (today: "image3d") and that this PC falls short of.
# One object per missed limit: Group, Limit ("video memory" / "RAM"), NeedGB, HaveGB, Message.
function Get-LartGroupShortfalls {
    param([string[]] $Groups = @(), [Parameter(Mandatory)] $Tiers, [double] $VramGB, [double] $RamGB)
    $out = @()
    foreach ($g in $Groups) {
        $t = $Tiers.PSObject.Properties[$g]
        if (-not $t) { continue }
        $limits = @(
            @{ Limit = 'video memory'; Need = [double]$t.Value.min_vram_gb; Have = $VramGB },
            @{ Limit = 'RAM'; Need = [double]$t.Value.min_ram_gb; Have = $RamGB }
        )
        foreach ($l in $limits) {
            if ($l.Have -lt $l.Need) {
                $out += [pscustomobject]@{
                    Group = $g; Limit = $l.Limit; NeedGB = $l.Need; HaveGB = $l.Have
                    Message = ("Group '{0}' needs at least {1} GB {2}; this PC has {3} GB." -f $g, $l.Need, $l.Limit, $l.Have)
                }
            }
        }
    }
    return $out  # unrolled; callers wrap it in @() for a count
}

# Should setup make its test image? Only when the test model's outputs are commercial-OK or the user accepted
# its licence. Otherwise Lines says what to tell the user: the licence, the accept command and the test command.
function Get-LartSmokeTest {
    param(
        [Parameter(Mandatory)] $Manifest,
        $Accepted,
        [Parameter(Mandatory)] [string] $Comfy,
        [Parameter(Mandatory)] [string] $StackDir,
        [string] $ModelId = 'noobai'
    )
    $out = Join-Path $StackDir 'outputs\setup-test'
    $prompt = '1girl, solo, short hair, smile, looking at viewer, upper body, simple background'
    $testArgs = @('txt2img', '--prompt', $prompt, '--size', '832x1216', '--seed', '1', '--out', $out, '--name', 'setup')
    $m = $Manifest.models | Where-Object id -eq $ModelId | Select-Object -First 1
    $run = (-not $m) -or ($m.commercial_output -eq 'yes') -or ((Get-LartKeys $Accepted) -contains $ModelId)
    $lines = @()
    if (-not $run) {
        $lines = @(
            ("Test image skipped: model {0} uses licence {1}: {2} ({3})" -f $m.id, $m.license, $m.license_summary, $m.license_url),
            ("If the user agrees to that licence, run: & '{0}' license accept {1}" -f $Comfy, $m.id),
            ("Then make the test image: & '{0}' txt2img --prompt '{1}' --size 832x1216 --seed 1 --out '{2}' --name setup" -f $Comfy, $prompt, $out)
        )
    }
    return [pscustomobject]@{ Run = [bool]$run; ModelId = $ModelId; Args = $testArgs; Lines = $lines }
}

# The profile to merge into on -Install. With no profile yet but an old skill-folder config.json, run the same
# one-time migration comfy.py does (lart_profile.load), so models installed under the old version keep their
# "migrated" acceptance. Then read it, falling back to the legacy file itself if the migration failed.
function Get-LartProfileForInstall {
    param(
        [Parameter(Mandatory)] [string] $Skill,
        [string] $LegacyConfig,
        [string] $Python,
        [string] $ScriptsDir
    )
    $hasLegacy = $LegacyConfig -and (Test-Path -LiteralPath $LegacyConfig)
    if (-not (Get-LartProfile -Skill $Skill) -and $hasLegacy -and $Python -and (Test-Path -LiteralPath $Python)) {
        $code = 'import sys, pathlib; sys.path.insert(0, sys.argv[1]); import lart_profile; lart_profile.load(sys.argv[2], pathlib.Path(sys.argv[3]))'
        # Discard stdout: inside a function anything printed would become part of the return value.
        & $Python -I -c $code $ScriptsDir $Skill $LegacyConfig | Out-Null
        if ($LASTEXITCODE -ne 0) { Write-Warning "Migrating $LegacyConfig failed (exit $LASTEXITCODE); its settings are copied without the migrated licences." }
    }
    return Get-LartProfile -Skill $Skill -LegacyConfig $LegacyConfig
}

# Optional pip packages (the manifest's python_packages) that are not installed at their pinned version.
# PipList is the output of `python -m pip list --format=freeze` ("name==version" lines) or of plain
# `pip list` ("name  version" columns; its header lines are ignored). Names match the way pip matches
# them (case, - _ . are the same). An empty or missing list means pip could not be asked or nothing is
# installed yet: every package is then missing.
function Get-LartMissingPackages {
    param($Packages, [string[]] $PipList = @())
    $have = @{}
    foreach ($line in $PipList) {
        $parts = @("$line".Trim() -split '==|\s+' | Where-Object { $_ })
        if ($parts.Count -ge 2) { $have[($parts[0] -replace '[-_.]+', '-').ToLowerInvariant()] = $parts[1] }
    }
    $out = @()
    foreach ($p in @($Packages | Where-Object { $_ })) {
        $key = ($p.name -replace '[-_.]+', '-').ToLowerInvariant()
        if ($have[$key] -ne "$($p.version)") { $out += $p }
    }
    return $out  # unrolled; callers wrap it in @() for a count
}

# ------------------------------------------------------------------ the "training" group (LoRA trainer)
# The group has no model files: the manifest lists it under "tools" (micromamba, sd-scripts, the trainer's
# Python packages). These functions only decide and describe; Install-Stack.ps1 does the work.

# Every group name the installer accepts: the models' groups plus the tools' groups (training), once each.
function Get-LartKnownGroups {
    param([Parameter(Mandatory)] $Manifest)
    $names = @($Manifest.models | ForEach-Object group)
    $tools = Get-LartValue $Manifest 'tools'
    if ($tools) { $names += @($tools | ForEach-Object group) }
    return @($names | Where-Object { $_ } | Select-Object -Unique)
}

# Where the trainer lives under a stack folder (the same layout as lart_art/lora/trainer.py paths()).
# The trainer's own Python is inside sd-scripts\env; it is never ComfyUI's python_embeded.
function Get-LartTrainingPaths {
    param([Parameter(Mandatory)] [string] $StackDir)
    $root = Join-Path $StackDir 'training'
    $sd = Join-Path $root 'sd-scripts'
    $env = Join-Path $sd 'env'
    $mm = Join-Path $root 'micromamba'
    return [pscustomobject]@{
        Root           = $root
        SdScripts      = $sd
        EnvDir         = $env
        EnvPython      = Join-Path $env 'python.exe'
        TokenizerCache = Join-Path $root 'tokenizer_cache'
        MicromambaDir  = $mm
        MicromambaExe  = Join-Path $mm 'micromamba.exe'
        MambaRoot      = Join-Path $mm 'root'
    }
}

function Format-LartSize {
    param([double] $Bytes)
    $inv = [Globalization.CultureInfo]::InvariantCulture
    if ($Bytes -ge 1e9) { return ('{0} GB' -f ($Bytes / 1e9).ToString('N1', $inv)) }
    return ('{0} MB' -f ($Bytes / 1e6).ToString('N0', $inv))
}

# True when the file exists and its SHA-256 equals Expected (hex, any case).
function Test-LartSha256 {
    param([Parameter(Mandatory)] [string] $Path, [Parameter(Mandatory)] [string] $Expected)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $false }
    return ((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -eq $Expected)
}

# What -Plan prints for the training group. Tools: one object per manifest tool (Id, Name, Version, Source,
# Licence, Bytes, Purpose, Present). PresentIds are the tools already in place: kept, and left out of
# TotalBytes. Lines: the text for the plan. DiskText: "about 7 GB" for what is still to install.
function Get-LartTrainingPlan {
    param([Parameter(Mandatory)] $Manifest, [string[]] $PresentIds = @())
    $tools = @((Get-LartValue $Manifest 'tools') | Where-Object { $_ -and $_.group -eq 'training' })
    $rows = @()
    foreach ($t in $tools) {
        $rows += [pscustomobject]@{
            Id = "$($t.id)"; Name = "$($t.name)"; Version = "$($t.version)"; Source = "$($t.source)"
            Licence = "$($t.licence)"; Bytes = [double]$t.bytes_approx; Purpose = "$($t.purpose)"
            Present = [bool]($PresentIds -contains $t.id)
        }
    }
    $total = [double](($rows | Where-Object { -not $_.Present } | Measure-Object Bytes -Sum).Sum)
    $gb = [math]::Round($total / 1e9)
    $diskText = if ($total -le 0) { 'nothing to install' } elseif ($gb -lt 1) { 'under 1 GB' } else { "about $gb GB" }
    $lines = @()
    if ($rows.Count) {
        $lines += 'Training tools (LoRA training with kohya-ss sd-scripts; its own Python environment, never ComfyUI''s):'
        foreach ($r in $rows) {
            $mark = if ($r.Present) { '  [present, kept]' } else { '' }
            $lines += ('  {0,-16} {1,9}  licence {2}  {3}{4}' -f $r.Id, (Format-LartSize $r.Bytes), $r.Licence, $r.Source, $mark)
            $lines += ('      {0} {1}: {2}' -f $r.Name, $r.Version, $r.Purpose)
        }
        if ($total -le 0) { $lines += '  Training tools: already installed, nothing to download.' }
        else { $lines += ('  Training tools: {0} on disk (Download + cache).' -f $diskText) }
    }
    return [pscustomobject]@{ Tools = $rows; TotalBytes = $total; DiskText = $diskText; Lines = $lines }
}

# The pip steps that install the trainer's pinned packages: one per package index (torch from its CUDA
# index first, then the rest from PyPI). Each step is Label plus Args for `python -m pip
# --disable-pip-version-check <Args>`. -Packages limits it to the missing ones (all when not given).
function Get-LartTrainerPipSteps {
    param([Parameter(Mandatory)] $Tool, $Packages)
    $pkgs = if ($PSBoundParameters.ContainsKey('Packages')) { @($Packages | Where-Object { $_ }) } else { @($Tool.packages) }
    $steps = @()
    $indexed = @($pkgs | Where-Object { Get-LartValue $_ 'index_url' })
    foreach ($url in @($indexed | ForEach-Object { $_.index_url } | Select-Object -Unique)) {
        $group = @($indexed | Where-Object { $_.index_url -eq $url })
        $stepArgs = @('install', '--index-url', $url) + @($group | ForEach-Object { '{0}=={1}' -f $_.name, $_.version })
        $steps += [pscustomobject]@{ Label = ($group | ForEach-Object name) -join ', '; Args = $stepArgs }
    }
    $plain = @($pkgs | Where-Object { -not (Get-LartValue $_ 'index_url') })
    if ($plain.Count) {
        $stepArgs = @('install') + @($plain | ForEach-Object { '{0}=={1}' -f $_.name, $_.version })
        $steps += [pscustomobject]@{ Label = ($plain | ForEach-Object name) -join ', '; Args = $stepArgs }
    }
    return $steps  # unrolled; callers wrap it in @() for a count
}

# Should Install-Stack.ps1 run `pip install -r requirements.txt` in sd-scripts? Its `-e .` writes library.egg-info
# into the checkout, so only when the pins step installed something, the checkout moved to a new commit, or the
# editable package is missing. A re-run on a matching install writes nothing in sd-scripts.
function Test-LartRequirementsNeeded {
    param([bool] $PinsInstalled, [bool] $CommitChanged, [bool] $EditablePresent)
    return [bool]($PinsInstalled -or $CommitChanged -or -not $EditablePresent)
}

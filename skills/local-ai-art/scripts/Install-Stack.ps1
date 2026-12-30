<#
.SYNOPSIS
  First-time setup for the local-ai-art skill: checks the PC, then installs ComfyUI (portable, NVIDIA)
  and the models for the right hardware tier, and writes the per-user profile
  (~\.claude\local-art-studio\local-ai-art.json, via Save-LartProfile in Profile.ps1).

.DESCRIPTION
  -Plan (the default) only inspects the PC and prints what would be downloaded and how big it is.
  Nothing is written. Show that to the user and get their OK before running -Install.

  -Install does the work. It is safe to re-run: finished downloads are kept and verified, and it
  resumes where it stopped. Takes ~5-60 minutes depending on tier and internet speed.

.EXAMPLE
  .\Install-Stack.ps1 -Plan
  .\Install-Stack.ps1 -Install -StackDir D:\ai-art
  .\Install-Stack.ps1 -Install -Tier images        # force the small image-only install
  .\Install-Stack.ps1 -Install -AnimeGen           # add the optional 57 GB anime video model
  .\Install-Stack.ps1 -Plan -Groups paint,control,upscale,cutout,image3d   # add catalogue groups (any group in models.json)
  .\Install-Stack.ps1 -Plan -Groups training            # LoRA training: sd-scripts + its own Python env, about 7 GB (needs git)
  .\Install-Stack.ps1 -Install -AcceptLicenses noobai   # only after the user's own typed yes to that licence in the plan

  Without -StackDir, an existing profile's stack_dir is used (adding groups to an existing install), else
  %USERPROFILE%\ai-art.
#>
[CmdletBinding()]
param(
    [string] $StackDir,   # default: the profile's stack_dir if there is one, else %USERPROFILE%\ai-art
    [switch] $Plan,
    [switch] $Install,
    [ValidateSet('auto', 'full', 'offload', 'images')] [string] $Tier = 'auto',
    [switch] $AnimeGen,
    [string[]] $Groups = @(),  # extra catalogue groups: -Groups paint,control,image3d or -Groups 'paint,control' (opt-in ones too, e.g. paint_dreamshaper)
    # Catalogue ids whose licence the user accepted in chat after reading the plan: -AcceptLicenses noobai,dinov3_vitl.
    # Recorded with today's date on -Install. Never pass an id the user didn't say yes to.
    [string[]] $AcceptLicenses = @(),
    [int] $Port = 8188,
    [string] $LocalCache,   # folder with an earlier install's files (re-installs / testing); avoids downloads
    [switch] $NoStart
)
$ErrorActionPreference = 'Stop'
$skillDir = Split-Path $PSScriptRoot -Parent
$manifest = Get-Content (Join-Path $skillDir 'assets\models.json') -Raw -Encoding UTF8 | ConvertFrom-Json
. (Join-Path $PSScriptRoot 'Profile.ps1')
. (Join-Path $PSScriptRoot 'InstallLogic.ps1')
function GB([double]$bytes) { '{0:N1} GB' -f ($bytes / 1e9) }
function Say($msg, $color = 'Gray') { Write-Host $msg -ForegroundColor $color }
# UTF-8 WITHOUT a byte-order mark: Windows PowerShell 5.1's Set-Content -Encoding utf8 adds one, and Python's json rejects it.
function WriteUtf8([string]$path, [string]$text) { [IO.File]::WriteAllText($path, $text, [Text.UTF8Encoding]::new($false)) }

# Extra groups: any group name in the catalogue (not only tier groups). Unknown names stop before anything else.
$knownGroups = @(Get-LartKnownGroups -Manifest $manifest)   # model groups plus the tools' group (training)
$extraGroups = Split-LartList $Groups
$unknownGroups = @($extraGroups | Where-Object { $knownGroups -notcontains $_ })
if ($unknownGroups.Count) {
    Say ("Unknown group(s): {0}. Catalogue groups: {1}." -f ($unknownGroups -join ', '), ($knownGroups -join ', ')) Red
    exit 2
}
# Licences the user accepted in chat. Unknown ids stop here, before anything is checked or downloaded.
$acceptIds = Split-LartList $AcceptLicenses
$unknownIds = Get-LartUnknownModelIds -Ids $acceptIds -Manifest $manifest
if ($unknownIds.Count) {
    Say ("Unknown model id(s) in -AcceptLicenses: {0}. Catalogue ids: {1}." -f ($unknownIds -join ', '), (($manifest.models | ForEach-Object id) -join ', ')) Red
    exit 2
}
if ($extraGroups -contains 'animegen') { $AnimeGen = $true; $extraGroups = @($extraGroups | Where-Object { $_ -ne 'animegen' }) }

# The existing profile (or an old config.json): its stack_dir is the default folder, and the plan shows its accepted licences.
$legacyConfig = Get-LartLegacyConfig -SkillDir $skillDir
$existingProfile = $null
try { $existingProfile = Get-LartProfile -Skill 'local-ai-art' -LegacyConfig $legacyConfig }
catch { Say "Could not read the existing profile ($($_.Exception.Message)); planning as if there were none." Yellow }
$accepted = Get-LartValue $existingProfile 'licenses_accepted'
$stackChoice = Resolve-LartStackDir -StackDir $StackDir -LartProfile $existingProfile -DefaultDir (Join-Path $env:USERPROFILE 'ai-art')
$StackDir = $stackChoice.Path

# Prints a stop decision from InstallLogic.ps1 and exits with its code (no-op for $null).
function Stop-LartIf($stop) {
    if (-not $stop) { return }
    Say $stop.Message Red
    if ($stop.Hint) { Say $stop.Hint Yellow }
    exit $stop.ExitCode
}

# ------------------------------------------------------------------ the training group (LoRA trainer)
# HEAD commit of a git checkout, or $null (no checkout, no git, or git failed). Read-only.
function Get-GitHead([string]$Dir) {
    if (-not (Test-Path -LiteralPath (Join-Path $Dir '.git'))) { return $null }
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) { return $null }
    $h = & git -C $Dir rev-parse HEAD 2>$null
    if ($LASTEXITCODE -ne 0) { return $null }
    return "$h".Trim()
}

function Get-TrainingTool([string]$Id) { return @($manifest.tools | Where-Object id -eq $Id)[0] }

# The pinned packages of the trainer's environment that are missing (all of them when there is no environment yet).
# Asks the trainer's own Python, read-only; never ComfyUI's.
function Get-TrainerMissingPackages($Paths) {
    $tool = Get-TrainingTool 'trainer_python'
    $listed = @()
    if (Test-Path -LiteralPath $Paths.EnvPython) {
        try {
            $out = @(& $Paths.EnvPython -m pip --disable-pip-version-check list --format=freeze)
            if ($LASTEXITCODE -eq 0) { $listed = $out }
        } catch { Say "Could not ask the trainer's Python for its packages ($($_.Exception.Message)); listing them all as missing." Yellow }
    }
    return @(Get-LartMissingPackages -Packages $tool.packages -PipList $listed)
}

# Ids of the training tools already in place (hash / commit / pins match). Read-only.
function Get-TrainerPresentIds($Paths) {
    $present = @()
    $mm = Get-TrainingTool 'micromamba'
    if ($mm -and (Test-LartSha256 -Path $Paths.MicromambaExe -Expected $mm.sha256)) { $present += 'micromamba' }
    $sd = Get-TrainingTool 'sd_scripts'
    if ($sd -and ((Get-GitHead $Paths.SdScripts) -eq $sd.commit)) { $present += 'sd_scripts' }
    $py = Get-TrainingTool 'trainer_python'
    if ($py -and (Test-Path -LiteralPath $Paths.EnvPython) -and -not @(Get-TrainerMissingPackages $Paths).Count) { $present += 'trainer_python' }
    return $present
}

# Installs the trainer (-Install -Groups training). Re-runnable: each step is skipped when it is already done.
# Fails (throws) when a step fails, and above all when the tokenizer cache does not load with 49,408 tokens.
# Never touches ComfyUI's python_embeded: the trainer has its own Python 3.10 environment.
function Install-LartTrainer([string]$StackFull) {
    $t = Get-LartTrainingPaths -StackDir $StackFull
    $mm = Get-TrainingTool 'micromamba'; $sd = Get-TrainingTool 'sd_scripts'; $pyTool = Get-TrainingTool 'trainer_python'
    New-Item -ItemType Directory -Force $t.Root, $t.MicromambaDir | Out-Null
    $saved = @{}
    foreach ($k in 'MAMBA_ROOT_PREFIX', 'PYTHONNOUSERSITE', 'PYTHONPATH', 'PIP_REQUIRE_VIRTUALENV') { $saved[$k] = [Environment]::GetEnvironmentVariable($k) }
    try {
        # Keep the trainer's Python away from the user's site-packages, PYTHONPATH and any other conda setup.
        $env:MAMBA_ROOT_PREFIX = $t.MambaRoot; $env:PYTHONNOUSERSITE = '1'; $env:PYTHONPATH = ''; $env:PIP_REQUIRE_VIRTUALENV = ''

        Say '[1/6] micromamba (portable, SHA-256 checked) ...' Cyan
        if (-not (Test-LartSha256 -Path $t.MicromambaExe -Expected $mm.sha256)) {
            $tmp = $t.MicromambaExe + '.download'
            & curl.exe -sS -L --fail --retry 5 --retry-delay 3 -o $tmp $mm.source
            if ($LASTEXITCODE -ne 0) { throw "micromamba download failed (curl exit $LASTEXITCODE). Re-run -Install to retry." }
            if (-not (Test-LartSha256 -Path $tmp -Expected $mm.sha256)) {
                Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
                throw "micromamba checksum mismatch (expected $($mm.sha256)); the download was discarded and nothing was installed."
            }
            Move-Item -LiteralPath $tmp -Destination $t.MicromambaExe -Force
        }

        Say "[2/6] sd-scripts $($sd.tag) ..." Cyan
        $commitChanged = $false
        if ((Get-GitHead $t.SdScripts) -ne $sd.commit) {
            $commitChanged = $true
            if (-not (Get-Command git -ErrorAction SilentlyContinue)) { throw 'git is needed to fetch sd-scripts and was not found on PATH. Install Git for Windows, then re-run -Install.' }
            if (Test-Path -LiteralPath (Join-Path $t.SdScripts '.git')) {
                & git -C $t.SdScripts fetch --depth 1 origin "refs/tags/$($sd.tag):refs/tags/$($sd.tag)"
                if ($LASTEXITCODE -ne 0) { throw "git fetch of $($sd.tag) failed (exit $LASTEXITCODE)." }
                & git -C $t.SdScripts -c advice.detachedHead=false checkout --detach $sd.commit
                if ($LASTEXITCODE -ne 0) { throw "git checkout of $($sd.commit) failed (exit $LASTEXITCODE)." }
            } else {
                if ((Test-Path -LiteralPath $t.SdScripts) -and @(Get-ChildItem -LiteralPath $t.SdScripts -Force).Count) {
                    throw "$($t.SdScripts) exists but is not a git checkout; move it away (or delete it) and re-run -Install."
                }
                & git -c advice.detachedHead=false clone --depth 1 --branch $sd.tag $sd.source $t.SdScripts
                if ($LASTEXITCODE -ne 0) { throw "git clone of sd-scripts failed (exit $LASTEXITCODE). Re-run -Install to retry." }
            }
            $head = Get-GitHead $t.SdScripts
            if ($head -ne $sd.commit) { throw "sd-scripts is at commit $head, but the catalogue pins $($sd.commit) (tag $($sd.tag)); refusing to continue." }
        }

        Say "[3/6] Python $($pyTool.python) environment (micromamba, conda-forge) ..." Cyan
        if (-not (Test-Path -LiteralPath $t.EnvPython)) {
            if (Test-Path -LiteralPath $t.EnvDir) {
                # A half-made environment from an interrupted run: ours, inside training\sd-scripts, safe to start over.
                Remove-Item -LiteralPath $t.EnvDir -Recurse -Force
            }
            & $t.MicromambaExe create --yes --no-rc --override-channels -c conda-forge -p $t.EnvDir "python=$($pyTool.python)"
            if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $t.EnvPython)) { throw "Creating the Python environment failed (micromamba exit $LASTEXITCODE). Re-run -Install to retry." }
        }

        Say '[4/6] Pinned packages (PyTorch from the CUDA 12.8 index) ...' Cyan
        $envPy = $t.EnvPython
        $missing = @(Get-TrainerMissingPackages $t)
        foreach ($step in @(Get-LartTrainerPipSteps -Tool $pyTool -Packages $missing)) {
            Say ("  pip install {0}" -f $step.Label)
            $stepArgs = $step.Args
            & $envPy -m pip --disable-pip-version-check @stepArgs
            if ($LASTEXITCODE -ne 0) { throw "pip could not install $($step.Label) (exit $LASTEXITCODE). Re-run -Install to resume." }
        }
        # requirements.txt ends in `-e .`, which writes library.egg-info into the checkout: only run it when something
        # changed (pins installed, a new commit) or the editable package is missing, so a re-run on a matching
        # install writes nothing inside sd-scripts\ (it may be shared with another project).
        $editable = Test-Path -LiteralPath (Join-Path $t.SdScripts 'library.egg-info')
        if (Test-LartRequirementsNeeded -PinsInstalled ($missing.Count -gt 0) -CommitChanged $commitChanged -EditablePresent $editable) {
            Say '  sd-scripts requirements (as listed upstream at the pinned commit)'
            Push-Location -LiteralPath $t.SdScripts
            try { & $envPy -m pip --disable-pip-version-check install -r requirements.txt } finally { Pop-Location }
            if ($LASTEXITCODE -ne 0) { throw "pip could not install sd-scripts' requirements.txt (exit $LASTEXITCODE). Re-run -Install to resume." }
        } else { Say '  sd-scripts requirements: already in place, left alone' }

        Say '[5/6] Tokenizer cache (from ComfyUI''s own comfy\sd1_tokenizer) ...' Cyan
        $src = Join-Path $StackFull 'ComfyUI_windows_portable\ComfyUI\comfy\sd1_tokenizer'
        if (-not (Test-Path -LiteralPath $src)) { throw "ComfyUI's tokenizer folder is missing ($src); the tokenizer cache is built from it." }
        $okCode = 'import sys; sys.path.insert(0, sys.argv[1]); from lart_art.lora import trainer as t; sys.exit(0 if t.cache_ok(dict(stack_dir=sys.argv[2])) else 1)'
        & $envPy -I -c $okCode $PSScriptRoot $StackFull
        if ($LASTEXITCODE -ne 0) {
            if (Test-Path -LiteralPath $t.TokenizerCache) {
                $aside = $t.TokenizerCache + '-broken-' + (Get-Date -Format 'yyyyMMddHHmmss')
                Say "  The existing cache does not hold the full 49,408-token vocabulary; kept aside as $aside" Yellow
                Move-Item -LiteralPath $t.TokenizerCache -Destination $aside
            }
            $buildCode = 'import sys; sys.path.insert(0, sys.argv[1]); from lart_art.lora import trainer as t; t.build_tokenizer_cache(dict(stack_dir=sys.argv[2]), sys.argv[3])'
            & $envPy -I -c $buildCode $PSScriptRoot $StackFull $src
            if ($LASTEXITCODE -ne 0) { throw 'Building the tokenizer cache failed: it must load with exactly 49,408 tokens, or training would learn no text.' }
        }

        Say '[6/6] Smoke checks (environment, sdxl_train_network.py --help, tokenizer vocabulary, CUDA and bf16) ...' Cyan
        $checkCode = 'import sys; sys.path.insert(0, sys.argv[1]); from lart_art.lora import trainer; sys.exit(trainer.cli_check(sys.argv[2]))'
        & $envPy -I -c $checkCode $PSScriptRoot $StackFull
        if ($LASTEXITCODE -ne 0) { throw 'The trainer smoke checks failed (see the problems above). Fix them and re-run -Install; nothing here touched ComfyUI.' }
        Say 'Trainer installed and checked.' Green
    } finally {
        foreach ($k in $saved.Keys) { [Environment]::SetEnvironmentVariable($k, $saved[$k]) }
    }
}

# ------------------------------------------------------------------ 1. inspect the PC
Say "== Checking this PC" Cyan
if (-not ($env:OS -eq 'Windows_NT')) { throw 'This installer supports Windows only (it uses the ComfyUI Windows portable build).' }
$smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
Stop-LartIf (Get-LartDriverStop -HasNvidiaSmi ([bool]$smi))
$gpuLine = (& nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader,nounits | Select-Object -First 1).Split(',') | ForEach-Object Trim
$gpuName, $vramGB, $driver = $gpuLine[0], [math]::Round([double]$gpuLine[1] / 1024, 1), $gpuLine[2]
$cudaText = (& nvidia-smi | Select-String -Pattern 'CUDA (?:UMD )?Version:\s*([\d.]+)' | Select-Object -First 1)
$cuda = if ($cudaText) { [double]$cudaText.Matches[0].Groups[1].Value } else { 0 }
$ramGB = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB)
$fullPath = [IO.Path]::GetFullPath($StackDir)
$drive = if (-not $fullPath.StartsWith('\\')) { Split-Path -Qualifier $fullPath }
$disk = if ($drive) { Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$drive'" }
Stop-LartIf (Get-LartStackLocationStop -FullPath $fullPath -DriveType $(if ($disk) { $disk.DriveType }))
$freeGB = [math]::Round($disk.FreeSpace / 1e9)
Say ("GPU: {0}, {1} GB video memory, driver {2} (CUDA up to {3})" -f $gpuName, $vramGB, $driver, $cuda)
Say ("RAM: {0} GB   Install folder: {1}   Free on {2} {3} GB" -f $ramGB, $fullPath, $drive, $freeGB)
$locals = Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | Sort-Object FreeSpace -Descending
Say ("Local drives (free): " + (($locals | ForEach-Object { '{0} {1} GB' -f $_.DeviceID, [math]::Round($_.FreeSpace / 1e9) }) -join ', '))
$vc = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64' -ErrorAction SilentlyContinue
$vcOk = [bool]($vc -and $vc.Installed -eq 1)
if (-not $vcOk) { Say 'Microsoft Visual C++ 2015-2022 runtime (x64) not found. ComfyUI needs it: https://aka.ms/vc14/vc_redist.x64.exe (install it first, or ComfyUI may fail with c10.dll errors).' Yellow }

# ------------------------------------------------------------------ 2. choose tier + build
$tiers = $manifest.tiers
$chosen = $Tier
if ($Tier -eq 'auto') {
    Stop-LartIf (Get-LartMemoryStop -VramGB $vramGB -RamGB $ramGB -Tiers $tiers)
    $chosen = Select-LartTier -VramGB $vramGB -RamGB $ramGB -Tiers $tiers
}
$tierInfo = $tiers.$chosen
# Explain the choice: which limit (video memory or RAM) kept this PC out of the tier above.
$reason = "$vramGB GB video memory, $ramGB GB RAM"
$order = @('full', 'offload', 'images')
$idx = [array]::IndexOf($order, $chosen)
if ($Tier -eq 'auto' -and $idx -gt 0) {
    $up = $order[$idx - 1]
    $why = @()
    if ($vramGB -lt $tiers.$up.min_vram_gb) { $why += "video memory below $($tiers.$up.min_vram_gb) GB" }
    if ($ramGB -lt $tiers.$up.min_ram_gb) { $why += "RAM below $($tiers.$up.min_ram_gb) GB" }
    $reason += "; not '$up' because " + ($why -join ' and ')
}
$groups = @($tierInfo.groups)
foreach ($g in $extraGroups) { if ($groups -notcontains $g) { $groups += $g } }
$animeOk = ($chosen -eq 'full' -and $vramGB -ge $manifest.animegen.min_vram_gb -and $ramGB -ge $manifest.animegen.min_ram_gb)
if ($AnimeGen) {
    if (-not $animeOk) {
        Say "AnimeGen needs the full tier with $($manifest.animegen.min_vram_gb) GB video memory and $($manifest.animegen.min_ram_gb) GB RAM; this PC doesn't qualify, so it will NOT be installed." Yellow
    } else { $groups += 'animegen' }
}
Stop-LartIf (Get-LartCudaStop -Cuda $cuda -Builds $manifest.comfyui.builds)
$buildKey = Select-LartComfyBuild -Cuda $cuda -Builds $manifest.comfyui.builds
$build = $manifest.comfyui.builds.$buildKey
$archiveUrl = $manifest.comfyui.url.Replace('{version}', $manifest.comfyui.version).Replace('{file}', $build.file)

$allModels = @($manifest.models | Where-Object { $groups -contains $_.group })
# manual_download entries (e.g. Meta-gated DINOv3) are never fetched: listed as a manual step, left out of totals.
$models = @($allModels | Where-Object { -not $_.manual_download })
$manual = @($allModels | Where-Object { $_.manual_download })
$haveComfy = $stackChoice.Existing
$need = 0; $download = 0
if (-not $haveComfy) { $need += $build.bytes + 4.6e9; $download += $build.bytes }   # archive + unpacked install
foreach ($m in $models) {
    $dest = Join-Path $StackDir ('models\' + $m.dest.Replace('/', '\'))
    if (-not ((Test-Path $dest) -and (Get-Item $dest).Length -eq $m.bytes)) { $need += $m.bytes; $download += $m.bytes }
}
# Optional Python packages (OpenCV for loop-repick): asked of ComfyUI's own Python, read-only. No install yet = all missing.
$packages = @($manifest.python_packages | Where-Object { $_ })
$pipList = @()
$existingPy = Join-Path $StackDir 'ComfyUI_windows_portable\python_embeded\python.exe'
if ($packages.Count -and (Test-Path -LiteralPath $existingPy)) {
    try {
        $listed = @(& $existingPy -I -m pip --disable-pip-version-check list --format=freeze)
        if ($LASTEXITCODE -eq 0) { $pipList = $listed }
    } catch { Say "Could not ask ComfyUI's Python for its packages ($($_.Exception.Message)); listing all of them as missing." Yellow }
}
$missingPackages = @(Get-LartMissingPackages -Packages $packages -PipList $pipList)
foreach ($p in $missingPackages) { $need += $p.bytes_approx * 3; $download += $p.bytes_approx }   # wheel + unpacked
# Training group (LoRA trainer): which of its tools are already in place (read-only), and what is left to install.
$wantTraining = $groups -contains 'training'
$trainPaths = Get-LartTrainingPaths -StackDir $fullPath
$trainPlan = $null
if ($wantTraining) {
    $trainPlan = Get-LartTrainingPlan -Manifest $manifest -PresentIds @(Get-TrainerPresentIds $trainPaths)
    $need += $trainPlan.TotalBytes; $download += $trainPlan.TotalBytes
}
$needGB = [math]::Ceiling($need / 1e9) + 5   # + working room
$animeBytes = ($manifest.models | Where-Object group -eq 'animegen' | Measure-Object bytes -Sum).Sum

Say "`n== Plan" Cyan
Say ("Tier: {0} - {1}" -f $chosen, $tierInfo.note) Green
Say ("  why: {0}" -f $reason)
if ($chosen -eq 'offload') { Say '  NOTE: the offload tier has not been tested on a real 12-16 GB card yet - tell the user video may be slow or fail, and images will work.' Yellow }
if ($stackChoice.Message) { Say $stackChoice.Message Green }
if ($haveComfy) { Say "ComfyUI: already installed in $fullPath (kept)" }
else { Say ("ComfyUI {0} portable ({1}): {2}  from github.com/Comfy-Org/ComfyUI" -f $manifest.comfyui.version, $buildKey, (GB $build.bytes)) }
Say ("Groups: {0}" -f ($groups -join ', '))
# Groups with their own memory limits in the manifest's tiers (e.g. image3d): warn here, refuse on -Install below.
$shortfalls = @(Get-LartGroupShortfalls -Groups $extraGroups -Tiers $tiers -VramGB $vramGB -RamGB $ramGB)
foreach ($s in $shortfalls) { Say ("  WARNING: {0} It will likely run out of memory." -f $s.Message) Red }
if ($shortfalls.Count) {
    $bad = ($shortfalls | ForEach-Object Group | Select-Object -Unique) -join ', '
    Say ("  -Install refuses these groups on this PC; re-run without them: {0}" -f $bad) Red
}
# On an existing install only the missing files are listed in full; the ones already there get one line.
$presentModels = @()
foreach ($m in $models) {
    $dest = Join-Path $StackDir ('models\' + $m.dest.Replace('/', '\'))
    $have = (Test-Path $dest) -and (Get-Item $dest).Length -eq $m.bytes
    if ($have -and $haveComfy) { $presentModels += $m; continue }
    Say ("  {0,-22} {1,9}  licence {2}  commercial_output: {3}  huggingface.co/{4}{5}" -f $m.id, (GB $m.bytes), $m.license, $m.commercial_output, $m.repo, $(if ($have) { '  [present, kept]' } else { '' }))
    Say ("      {0} ({1})" -f $m.license_summary, $m.license_url) DarkGray
    $note = Get-LartLicenceNote -Model $m -Accepted $accepted -AcceptIds $acceptIds
    if ($note) { Say ("      {0}" -f $note.Text) $note.Color }
}
if ($presentModels.Count) {
    Say ("  Already installed, kept (not in the totals): {0}" -f (($presentModels | ForEach-Object id) -join ', '))
    foreach ($m in $presentModels) {
        $note = Get-LartLicenceNote -Model $m -Accepted $accepted -AcceptIds $acceptIds
        if ($note) { Say ("      {0} ({1}): {2}" -f $m.id, $m.license, $note.Text) $note.Color }
    }
}
if ($haveComfy -and $presentModels.Count -eq $models.Count) { Say '  No model files to download: every file of these groups is already installed.' Green }
if ($packages.Count) {
    if ($missingPackages.Count) {
        Say 'Python packages (optional, added to ComfyUI''s own Python with pip --no-deps):' Yellow
        foreach ($p in $missingPackages) {
            Say ("  {0,-22} {1,9}  licence {2}  {3}" -f $p.name, ('{0:N0} MB' -f ($p.bytes_approx / 1e6)), $p.license, $p.purpose)
            Say ("      {0}  (pinned {1})" -f $p.license_url, $p.version) DarkGray
        }
    } else { Say ("Python packages: already installed ({0})" -f (($packages | ForEach-Object name) -join ', ')) }
}
if ($trainPlan) {
    foreach ($l in $trainPlan.Lines) { Say $l $(if ($l -like 'Training tools (*') { 'Yellow' } else { 'Gray' }) }
    $tt = $tiers.training
    Say ("  Needs about {0} GB video memory and {1} GB RAM{2}. Below {3} GB of video memory the training configs turn gradient checkpointing on (about 1.5 s/step, against 0.7 s/step measured on a 32 GB card)." -f $tt.min_vram_gb, $tt.min_ram_gb, $(if ($tt.estimate) { ' (an estimate, not an upstream figure)' } else { '' }), $tt.gradient_checkpointing_below_vram_gb) DarkGray
    if ($trainPlan.TotalBytes -gt 0 -and -not (Get-Command git -ErrorAction SilentlyContinue)) { Say '  git was not found on PATH: it is needed to fetch sd-scripts. Install Git for Windows first; -Install stops without it.' Red }
    Say '  -Install makes a separate Python environment (never ComfyUI''s), checks micromamba''s SHA-256 and the sd-scripts commit, builds the tokenizer cache from ComfyUI''s copy and runs smoke checks. Re-running it resumes.' DarkGray
}
if ($manual.Count) {
    $needFor = ($manual | ForEach-Object group | Select-Object -Unique | ForEach-Object { "'$_'" }) -join ', '
    Say ("Manual step (not downloaded, not in the totals; needed for the {0} group to work):" -f $needFor) Yellow
    foreach ($m in $manual) {
        $dest = Join-Path $StackDir ('models\' + $m.dest.Replace('/', '\'))
        # Present: the file at its dest with the catalogue size, or one of its aliases (another name for the same weights) in that folder.
        $alias = @($m.aliases | Where-Object { $_ -and (Test-Path -LiteralPath (Join-Path (Split-Path $dest) $_) -PathType Leaf) }) | Select-Object -First 1
        $state = if ((Test-Path $dest) -and (Get-Item $dest).Length -eq $m.bytes) { 'present' } elseif ($alias) { "present as $alias" } else { 'missing' }
        Say ("  {0,-22} {1,9}  licence {2}  commercial_output: {3}  [{4}]" -f $m.id, (GB $m.bytes), $m.license, $m.commercial_output, $state)
        Say ("      {0}" -f $m.license_summary) DarkGray
        $note = Get-LartLicenceNote -Model $m -Accepted $accepted -AcceptIds $acceptIds
        if ($note) { Say ("      {0}" -f $note.Text) $note.Color }
        if ($state -eq 'missing') { Say ("      {0}" -f $m.manual_note) }
        Say ("      Put the file at: {0}" -f $dest)
    }
}
Say ("Download: {0}   Disk needed: about {1} GB on {2} (free: {3} GB)" -f (GB $download), $needGB, $drive, $freeGB) Green
if ($chosen -eq 'full' -and -not $AnimeGen) {
    if ($animeOk) { Say ("Optional extra: -AnimeGen (this PC qualifies) adds an anime-tuned video model: +{0} download -> {1} total." -f (GB $animeBytes), (GB ($download + $animeBytes))) }
    else { Say "Optional AnimeGen model: this PC does not qualify (needs $($manifest.animegen.min_vram_gb) GB video memory and $($manifest.animegen.min_ram_gb) GB RAM)." }
}
Say 'Time: roughly 10 min per 50 GB on gigabit internet, ~1 hour per 50 GB at 100 Mbps.'
Stop-LartIf (Get-LartFreeSpaceStop -NeedGB $needGB -FreeGB $freeGB -Drive $drive)

if (-not $Install) {
    Say "`nNothing was changed. To install, re-run with -Install and the SAME options (e.g. the same -StackDir / -AnimeGen / -Groups), plus -AcceptLicenses <ids> only for licences the user said yes to." Yellow
    exit 0
}
if ($shortfalls.Count) {
    Say ("Not installing: this PC is below the memory limits of group(s) {0} (see the warnings above). Re-run without them." -f $bad) Red
    exit 2
}

if ($trainPlan -and $trainPlan.TotalBytes -gt 0 -and -not (Get-Command git -ErrorAction SilentlyContinue)) {
    Say 'Not installing: the training group needs git (to fetch sd-scripts) and it is not on PATH. Install Git for Windows, then re-run.' Red
    exit 2
}

# ------------------------------------------------------------------ 3. install
Say "`n== Installing into $StackDir" Cyan
foreach ($d in 'downloads', 'models', 'logs', 'outputs') { New-Item -ItemType Directory -Force (Join-Path $StackDir $d) | Out-Null }

if (-not $haveComfy) {
    $archive = Join-Path $StackDir "downloads\$($build.file)"
    $cached = if ($LocalCache) { Get-ChildItem $LocalCache -Recurse -Filter $build.file -File -ErrorAction SilentlyContinue | Where-Object Length -eq $build.bytes | Select-Object -First 1 }
    if (-not ((Test-Path $archive) -and (Get-Item $archive).Length -eq $build.bytes)) {
        if ($cached) { Say "Copying ComfyUI archive from $($cached.FullName)"; Copy-Item $cached.FullName $archive -Force }
        else {
            Say "Downloading ComfyUI ($(GB $build.bytes)) ..."
            & curl.exe -sS -L --fail --retry 10 --retry-delay 5 -C - -o $archive $archiveUrl
            if ($LASTEXITCODE -ne 0) { throw "ComfyUI download failed (curl exit $LASTEXITCODE). Re-run -Install to resume." }
        }
    }
    if ((Get-Item $archive).Length -ne $build.bytes) { throw "ComfyUI archive has the wrong size; delete $archive and re-run." }
    if ($build.sha256) {
        $h = (Get-FileHash $archive -Algorithm SHA256).Hash
        if ($h -ne $build.sha256) { throw "ComfyUI archive checksum mismatch ($h); delete $archive and re-run." }
    }
    Say 'Unpacking ComfyUI (Windows tar) ...'
    & tar.exe -xf $archive -C $StackDir
    if ($LASTEXITCODE -ne 0) { throw 'Unpacking failed. Install 7-Zip and extract the archive into the stack folder manually, then re-run.' }
}
$py = Join-Path $StackDir 'ComfyUI_windows_portable\python_embeded\python.exe'
if (-not (Test-Path $py)) { throw "ComfyUI's Python is missing after unpacking ($py)." }

# Models live outside the ComfyUI folder so updates/reinstalls keep them.
$modelsFwd = (Join-Path $StackDir 'models').Replace('\', '/') + '/'
@"
# Written by local-ai-art Install-Stack.ps1. Models live outside the ComfyUI folder.
local_ai_art:
    base_path: $modelsFwd
    is_default: true
    checkpoints: checkpoints/
    diffusion_models: |
        diffusion_models/
        unet/
    text_encoders: |
        text_encoders/
        clip/
    vae: vae/
    loras: loras/
    clip_vision: clip_vision/
    controlnet: controlnet/
    model_patches: model_patches/
    upscale_models: upscale_models/
    embeddings: embeddings/
    background_removal: background_removal/
"@ | ForEach-Object { WriteUtf8 (Join-Path $StackDir 'ComfyUI_windows_portable\ComfyUI\extra_model_paths.yaml') $_ }

# fetch_models.py only knows the catalogue's model groups; the training group has tools, not model files.
$modelGroups = @($manifest.models | ForEach-Object group | Select-Object -Unique)
$fetchGroups = @($groups | Where-Object { $modelGroups -contains $_ })
Say "Fetching models ($($fetchGroups -join ', ')) - one 'ok' line per file ..."
$env:HF_HUB_DISABLE_PROGRESS_BARS = '1'   # keep background logs small
$fetchArgs = @('-I', (Join-Path $PSScriptRoot 'fetch_models.py'), '--stack', $StackDir, '--groups', ($fetchGroups -join ','))
if ($LocalCache) { $fetchArgs += @('--local-cache', $LocalCache) }
& $py @fetchArgs
if ($LASTEXITCODE -ne 0) { throw 'Some model downloads failed; re-run -Install to resume.' }

# Optional Python packages. Not essential: a failure disables one feature and says which, it never aborts.
foreach ($p in $missingPackages) {
    Say ("Installing Python package {0}=={1} ..." -f $p.name, $p.version)
    $pipOk = $false
    try { & $py -m pip --disable-pip-version-check install --no-deps ("{0}=={1}" -f $p.name, $p.version); $pipOk = ($LASTEXITCODE -eq 0) }
    catch { Say $_.Exception.Message Yellow }
    if (-not $pipOk) {
        Say ("WARNING: could not install {0}=={1}; loop-repick (picking loop frames with optical flow) stays off. Everything else works. Re-run -Install to retry." -f $p.name, $p.version) Yellow
    }
}

# Per-user profile. Keys from an earlier profile (accepted licences, launch_args, ...) are kept.
$config = [ordered]@{}
$old = Get-LartProfileForInstall -Skill 'local-ai-art' -LegacyConfig $legacyConfig -Python $py -ScriptsDir $PSScriptRoot
if ($old) { foreach ($prop in $old.PSObject.Properties) { $config[$prop.Name] = $prop.Value } }
$fullStack = [IO.Path]::GetFullPath($StackDir)
$installed = [ordered]@{
    platform          = 'windows'
    stack_dir         = $fullStack
    skill_dir         = $skillDir
    python            = Join-Path $fullStack 'ComfyUI_windows_portable\python_embeded\python.exe'
    comfy_dir         = Join-Path $fullStack 'ComfyUI_windows_portable\ComfyUI'
    models_dir        = Join-Path $fullStack 'models'
    port              = $Port
    tier              = $chosen
    video_area        = $tierInfo.video_area
    comfyui_version   = $manifest.comfyui.version
    comfyui_build     = $buildKey
    gpu               = $gpuName
    installed         = (Get-Date -Format 'yyyy-MM-dd')
}
foreach ($k in $installed.Keys) { $config[$k] = $installed[$k] }
$config['licenses_accepted'] = Add-LartAcceptedLicenses -Existing $config['licenses_accepted'] -Ids $acceptIds
foreach ($id in $acceptIds) { Say ("Licence accepted for {0}: {1}" -f $id, $config['licenses_accepted'][$id]) }
$profilePath = Save-LartProfile -Skill 'local-ai-art' -Data $config
Say "Wrote $profilePath"
foreach ($m in $manual) {
    $dest = Join-Path $fullStack ('models\' + $m.dest.Replace('/', '\'))
    if (-not (Test-Path $dest)) { Say "Remaining manual step for '$($m.group)': $($m.id) -> put the file at $dest (see the plan)" Yellow }
}

# Training group: after the profile is written, so a trainer failure leaves a working ComfyUI install.
if ($wantTraining) { Install-LartTrainer -StackFull $fullStack }

if ($NoStart) { Say "`nInstalled. Start ComfyUI later with: comfy.ps1 start" Green; exit 0 }

# ------------------------------------------------------------------ 4. start + smoke test
Say "`n== Starting ComfyUI and making a test image" Cyan
$comfyPs1 = Join-Path $PSScriptRoot 'comfy.ps1'
& $comfyPs1 start
if ($LASTEXITCODE -ne 0) { throw "ComfyUI did not start; see $StackDir\logs\comfyui.err.log" }
# The test image uses NoobAI (restricted). Without the user's acceptance, skip it and say how to run it later:
# a licence the user hasn't accepted is not a failed install.
$smoke = Get-LartSmokeTest -Manifest $manifest -Accepted $config['licenses_accepted'] -Comfy $comfyPs1 -StackDir $fullStack
if (-not $smoke.Run) {
    foreach ($line in $smoke.Lines) { Say $line Yellow }
    Say "`nSetup complete (ComfyUI is running; no test image yet). Tier '$chosen'." Green
    exit 0
}
$smokeArgs = $smoke.Args
& $comfyPs1 @smokeArgs
if ($LASTEXITCODE -ne 0) { throw 'The test image failed; see references/troubleshooting.md.' }
Say "`nSetup complete. Tier '$chosen'. Look at the test image above, then ask Claude for art." Green

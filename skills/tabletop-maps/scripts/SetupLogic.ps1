# Decision helpers for Setup-Tabletop.ps1 and tabletop.ps1. They install nothing and start nothing, so tests can
# call them. Profile helpers follow local-ai-art's Profile.ps1 (same folder, UTF-8 without a BOM, atomic write).

# The folder that holds the per-user profiles: $env:LOCAL_ART_STUDIO_HOME, else ~\.claude\local-art-studio.
function Get-TabletopProfileDir {
    $dir = $env:LOCAL_ART_STUDIO_HOME
    if (-not $dir) { $dir = Join-Path (Join-Path $HOME '.claude') 'local-art-studio' }
    return $dir
}

# A profile file as an object, or $null when there is none. -Encoding UTF8 reads a BOM-less file correctly in
# Windows PowerShell 5.1 (it would read it as ANSI otherwise) and still accepts a BOM.
function Get-TabletopProfile {
    param([string] $Name = 'tabletop-maps')
    $path = Join-Path (Get-TabletopProfileDir) "$Name.json"
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return $null }
    return (Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json)
}

# Writes tabletop-maps.json (UTF-8, no BOM, via a temp file and a replace). Returns the path.
function Save-TabletopProfile {
    param([Parameter(Mandatory)] $Data)
    $dir = Get-TabletopProfileDir
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $path = Join-Path $dir 'tabletop-maps.json'
    $json = ($Data | ConvertTo-Json -Depth 20) + "`n"
    $tmp = Join-Path $dir ('tabletop-maps.' + [guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [IO.File]::WriteAllText($tmp, $json, (New-Object Text.UTF8Encoding $false))
        # [NullString]: a plain $null becomes "" for a .NET string parameter, and Replace rejects "".
        if (Test-Path -LiteralPath $path) { [IO.File]::Replace($tmp, $path, [NullString]::Value) }
        else { [IO.File]::Move($tmp, $path) }
    } finally {
        if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
    }
    return $path
}

# A property of a hashtable / PSCustomObject, or $null.
function Get-TabletopValue {
    param($Map, [string] $Key)
    if ($null -eq $Map) { return $null }
    if ($Map -is [System.Collections.IDictionary]) { if ($Map.Contains($Key)) { return $Map[$Key] } else { return $null } }
    $p = $Map.PSObject.Properties[$Key]
    if ($p) { return $p.Value }
    return $null
}

# The profile to write: the defaults, then whatever the user already set, then python and art_skill_dir.
# Existing keys (grid, platforms, style defaults, rules) survive a re-run of -Install.
function New-TabletopProfile {
    param([Parameter(Mandatory)][string] $Python, [string] $ArtSkillDir, $Existing, [string] $Blender)
    $d = [ordered]@{
        python         = $Python
        art_skill_dir  = $(if ($ArtSkillDir) { $ArtSkillDir } else { $null })
        blender        = $(if ($Blender) { $Blender } else { $null })
        default_grid   = [ordered]@{ type = 'square'; px = 70 }
        platforms      = @()
        style_defaults = [ordered]@{ 'tabletop-map' = 'sdxl_base'; 'tabletop-map-loras' = @() }
        rules          = @()
    }
    foreach ($key in @('default_grid', 'platforms', 'style_defaults', 'rules')) {
        $old = Get-TabletopValue $Existing $key
        if ($null -ne $old) { $d[$key] = $old }
    }
    # Optional or newer keys the defaults do not list (gltf_transform, anything a later version adds) survive too.
    if ($null -ne $Existing) {
        $names = if ($Existing -is [System.Collections.IDictionary]) { @($Existing.Keys) } else { @($Existing.PSObject.Properties.Name) }
        foreach ($key in $names) {
            if (-not $d.Contains($key)) { $d[$key] = Get-TabletopValue $Existing $key }
        }
    }
    if (-not $ArtSkillDir) {
        $oldArt = Get-TabletopValue $Existing 'art_skill_dir'
        if ($oldArt) { $d['art_skill_dir'] = $oldArt }
    }
    if (-not $Blender) {
        $oldBlender = Get-TabletopValue $Existing 'blender'
        if ($oldBlender) { $d['blender'] = $oldBlender }
    }
    return $d
}

# The pinned packages tabletop-maps needs, verified on PyPI for cp311-cp313 win_amd64 (2026-11-28).
# local-ai-art's embedded Python already has all three, so these pins matter only for a venv.
function Get-TabletopPackages {
    return @(
        [pscustomobject]@{ Name = 'numpy';  Version = '2.4.6';  License = 'BSD-3-Clause' }
        [pscustomobject]@{ Name = 'Pillow'; Version = '13.0.0'; License = 'MIT-CMU (HPND)' }
        [pscustomobject]@{ Name = 'scipy';  Version = '1.17.1'; License = 'BSD-3-Clause' }
    )
}

# A system Python 3.11+ (found through the py launcher, then python on PATH), or $null. Read-only: it only
# asks the interpreter for its own path and version.
function Find-TabletopSystemPython {
    $tries = @(
        @{ Cmd = 'py';     Args = @('-3', '-c', 'import sys;print(sys.executable);print(sys.version_info[0]*100+sys.version_info[1])') },
        @{ Cmd = 'python'; Args = @('-c', 'import sys;print(sys.executable);print(sys.version_info[0]*100+sys.version_info[1])') }
    )
    foreach ($t in $tries) {
        if (-not (Get-Command $t.Cmd -ErrorAction SilentlyContinue)) { continue }
        try {
            $lines = @(& $t.Cmd @($t.Args) 2>$null)
            if ($lines.Count -ge 2 -and [int]$lines[1] -ge 311 -and (Test-Path -LiteralPath $lines[0])) { return [string]$lines[0] }
        } catch { }
    }
    return $null
}

# Which interpreter runs tabletop.py. Kinds: 'given' (-Python), 'embedded' (local-ai-art's, which already has
# numpy, Pillow and scipy), 'venv' (a new venv on the system Python, packages pinned), 'none'.
function Get-TabletopPythonChoice {
    param($ArtProfile, [string] $SystemPython, [string] $Python, [string] $ProfileDir = (Get-TabletopProfileDir))
    $none = { param($note) [pscustomobject]@{ Kind = 'none'; Python = $null; BasePython = $null; VenvDir = $null; Note = $note } }
    if ($Python) {
        if (Test-Path -LiteralPath $Python -PathType Leaf) {
            return [pscustomobject]@{ Kind = 'given'; Python = $Python; BasePython = $null; VenvDir = $null; Note = 'the Python you named' }
        }
        return (& $none "-Python $Python was not found")
    }
    $stack = Get-TabletopValue $ArtProfile 'stack_dir'
    if ($stack) {
        $embedded = Join-Path $stack 'ComfyUI_windows_portable\python_embeded\python.exe'
        if (Test-Path -LiteralPath $embedded -PathType Leaf) {
            return [pscustomobject]@{ Kind = 'embedded'; Python = $embedded; BasePython = $null; VenvDir = $null
                                      Note = "local-ai-art's embedded Python" }
        }
    }
    if ($SystemPython) {
        $venv = Join-Path $ProfileDir 'tabletop-venv'
        return [pscustomobject]@{ Kind = 'venv'; Python = (Join-Path $venv 'Scripts\python.exe'); BasePython = $SystemPython; VenvDir = $venv
                                  Note = 'a new venv on your system Python, with pinned packages' }
    }
    return (& $none 'no local-ai-art embedded Python and no system Python 3.11+ was found')
}

# What a Python has of numpy, Pillow and scipy: Versions (name -> version, only the importable ones), Missing
# (names that do not import) and Error (set when the Python would not run at all). Read-only; never throws.
function Get-TabletopPackageReport {
    param([Parameter(Mandatory)][string] $Python)
    $names = @('numpy', 'Pillow', 'scipy')
    $code = "import importlib, importlib.metadata as m`n" +
            "for n, mod in (('numpy', 'numpy'), ('Pillow', 'PIL'), ('scipy', 'scipy')):`n" +
            "    try:`n        importlib.import_module(mod); print(n, m.version(n))`n" +
            "    except Exception:`n        print(n, '-')"
    $saved = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'   # stderr from a failing import is data here, not an error
    try {
        $lines = @(& $Python -I -c $code 2>&1 | ForEach-Object { "$_" })
        $exit = $LASTEXITCODE
    } catch {
        return [pscustomobject]@{ Versions = [ordered]@{}; Missing = $names; Error = "cannot run $Python" }
    } finally {
        $ErrorActionPreference = $saved
    }
    $versions = [ordered]@{}
    foreach ($l in $lines) {
        if ($l -match '^(numpy|Pillow|scipy) (\S+)$' -and $Matches[2] -ne '-') { $versions[$Matches[1]] = $Matches[2] }
    }
    if ($exit -ne 0 -or ($versions.Count -eq 0 -and -not ($lines -match '^(numpy|Pillow|scipy) -$'))) {
        return [pscustomobject]@{ Versions = [ordered]@{}; Missing = $names; Error = "cannot run $Python" }
    }
    return [pscustomobject]@{ Versions = $versions; Missing = @($names | Where-Object { -not $versions.Contains($_) }); Error = $null }
}

# Package names (of numpy, Pillow, scipy) that a Python cannot import. Read-only.
function Get-TabletopMissingPackages {
    param([Parameter(Mandatory)][string] $Python)
    return @((Get-TabletopPackageReport -Python $Python).Missing)
}

# local-ai-art's folder when its profile names one that still holds scripts\comfy.ps1, else $null.
function Get-TabletopArtSkillDir {
    param($ArtProfile)
    $dir = Get-TabletopValue $ArtProfile 'skill_dir'
    if ($dir -and (Test-Path -LiteralPath (Join-Path $dir 'scripts\comfy.ps1') -PathType Leaf)) { return [string]$dir }
    return $null
}

# ---- Blender and the optional 3D tools (nothing here installs; Setup-Tabletop.ps1 -Install -Blender does) ----

# The Blender release the skill offers to download: the current LTS, checked 2026-11-29 (see references\blender.md).
function Get-BlenderLtsVersion { return '5.2.5' }

# The files, URLs, size and install folder for one Blender version (the Windows x64 portable zip from an official mirror).
function Get-BlenderPlan {
    param([string] $Version = (Get-BlenderLtsVersion), [string] $ProfileDir = (Get-TabletopProfileDir))
    $parts = $Version.Split('.')
    $series = '{0}.{1}' -f $parts[0], $parts[1]
    $base = "https://mirror.blender.org/release/Blender$series"
    $zip = "blender-$Version-windows-x64.zip"
    $sha = "blender-$Version.sha256"
    $size = $null
    if ($Version -eq '5.2.5') { $size = 405726688 }   # Content-Length from the mirror, 2026-11-29
    return [pscustomobject]@{
        Version    = $Version
        ZipName    = $zip
        ShaName    = $sha
        ZipUrl     = "$base/$zip"
        ShaUrl     = "$base/$sha"
        SizeBytes  = $size
        License    = 'GPL (Blender is free software; what you make with it is yours)'
        InstallDir = (Join-Path $ProfileDir "blender-$Version")
    }
}

# "387 MiB (405.7 MB)" for a byte count, or 'size not checked' for $null.
function Format-BlenderSize {
    param($Bytes)
    if ($null -eq $Bytes) { return 'size not checked' }
    return ('{0:N0} MiB ({1:N1} MB)' -f ($Bytes / 1MB), ($Bytes / 1000000))
}

# Blender's own first version line ("Blender 5.3.0"), or $null. Runs blender.exe -b --factory-startup --version only.
function Get-BlenderVersionText {
    param([Parameter(Mandatory)][string] $Exe)
    $saved = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $first = @(& $Exe -b --factory-startup --version 2>$null | ForEach-Object { "$_" } | Where-Object { $_ -match '^Blender \d' }) | Select-Object -First 1
        if ($LASTEXITCODE -eq 0 -and $first -and ([string]$first -match '^Blender \d+(\.\d+)*')) { return $Matches[0] }
    } catch { } finally { $ErrorActionPreference = $saved }
    return $null
}

# An existing Blender: the profile's `blender`, then `blender` on PATH, then the newest
# <Program Files>\Blender Foundation\Blender <ver>\blender.exe. Returns @{ Path; Source; Version } or $null.
# Like tmaps.tools.blender(): a profile `blender` that is set but whose file is gone is NOT skipped. It comes back as
# @{ Path; Source = 'configured but missing'; Version = $null; Missing = $true } and nothing else is searched.
# -NoPath skips the PATH lookup and -ProgramFilesDirs overrides the folders searched (both for tests).
function Find-BlenderInstall {
    param($ProfileBlender, [string[]] $ProgramFilesDirs, [switch] $NoPath)
    if (-not $ProgramFilesDirs) { $ProgramFilesDirs = @($env:ProgramFiles, $env:ProgramW6432) | Where-Object { $_ } | Select-Object -Unique }
    if ($ProfileBlender) {
        if (Test-Path -LiteralPath ([string]$ProfileBlender) -PathType Leaf) {
            return [pscustomobject]@{ Path = [string]$ProfileBlender; Source = 'profile'; Version = $null; Missing = $false }
        }
        return [pscustomobject]@{ Path = [string]$ProfileBlender; Source = 'configured but missing'; Version = $null; Missing = $true }
    }
    if (-not $NoPath) {
        $cmd = Get-Command blender -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($cmd) { return [pscustomobject]@{ Path = [string]$cmd.Source; Source = 'PATH'; Version = $null } }
    }
    $found = @()
    foreach ($root in $ProgramFilesDirs) {
        $base = Join-Path $root 'Blender Foundation'
        if (-not (Test-Path -LiteralPath $base -PathType Container)) { continue }
        foreach ($d in (Get-ChildItem -LiteralPath $base -Directory -ErrorAction SilentlyContinue)) {
            if ($d.Name -notmatch '^Blender (\d+(\.\d+)*)$') { continue }
            $ver = $Matches[1]
            $exe = Join-Path $d.FullName 'blender.exe'
            if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { continue }
            if ($ver -notmatch '\.') { $ver = "$ver.0" }
            try { $sortKey = [version]$ver } catch { continue }   # a folder name that is not a usable version is skipped
            $found += [pscustomobject]@{ Path = $exe; Source = 'standard install folder'; Version = $ver; Sort = $sortKey }
        }
    }
    if ($found.Count -eq 0) { return $null }
    $best = $found | Sort-Object Sort -Descending | Select-Object -First 1
    return [pscustomobject]@{ Path = $best.Path; Source = $best.Source; Version = $best.Version }
}

# $true when the zip's SHA256 matches its line in a Blender .sha256 file ("<hash>  <file name>", other files listed
# too). On a mismatch, or when the file has no line for the zip, the zip is deleted and $false returned.
function Confirm-BlenderZip {
    param([Parameter(Mandatory)][string] $Zip, [Parameter(Mandatory)][string] $ShaFile)
    $name = Split-Path $Zip -Leaf
    $expected = $null
    foreach ($line in (Get-Content -LiteralPath $ShaFile -Encoding UTF8)) {
        if ($line -match '^\s*([0-9a-fA-F]{64})\s+\*?(.+?)\s*$' -and $Matches[2] -eq $name) { $expected = $Matches[1]; break }
    }
    $actual = $null
    if (Test-Path -LiteralPath $Zip -PathType Leaf) { $actual = (Get-FileHash -LiteralPath $Zip -Algorithm SHA256).Hash }
    if ($expected -and $actual -and ($actual -ieq $expected)) { return $true }
    if (Test-Path -LiteralPath $Zip) { Remove-Item -LiteralPath $Zip -Force -ErrorAction SilentlyContinue }
    return $false
}

# $true for node versions 22 or newer ("v22.11.0" or "22.11.0").
function Test-NodeVersionOk {
    param([string] $VersionText)
    if ($VersionText -match '^v?(\d+)\.') { return ([int]$Matches[1] -ge 22) }
    return $false
}

# The "4.4.0" in `ktx --version` output ("ktx version: v4.4.0", or with a build suffix), or $null.
function Get-KtxVersion {
    param([string] $VersionText)
    if ($VersionText -match '(\d+\.\d+\.\d+)') { return $Matches[1] }
    return $null
}

# $true for KTX-Software 4.4.0 or newer.
function Test-KtxVersionOk {
    param([string] $VersionText)
    $v = Get-KtxVersion $VersionText
    if (-not $v) { return $false }
    return ([version]$v -ge [version]'4.4.0')
}

# The optional tools the 3D commands can use. Read-only: it asks each tool for its version and nothing else (npx runs
# with --no-install, so it never downloads). Returns objects with Name, Present, Detail and Install.
function Get-OptionalToolReport {
    $report = @()
    $nodeText = $null
    $node = Get-Command node -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($node) { try { $nodeText = (& $node.Source --version 2>$null | Out-String).Trim() } catch { } }
    $nodeOk = Test-NodeVersionOk $nodeText
    $nodeDetail = 'not found'
    if ($nodeOk) { $nodeDetail = "$nodeText at $($node.Source)" } elseif ($nodeText) { $nodeDetail = "$nodeText found, too old" }
    $report += [pscustomobject]@{
        Name = 'node (22+)'; Present = $nodeOk; Detail = $nodeDetail
        Install = 'Install Node.js 22 or newer from nodejs.org (or: winget install OpenJS.NodeJS.LTS).'
    }
    # gltf-transform: the same lookup order as `optimise`: a command on PATH, the profile's gltf_transform path, then
    # npx --no-install (only works from the npx cache; it asks the registry for metadata, so it needs the network).
    $gltf = $null
    $gt = Get-Command gltf-transform -CommandType Application, ExternalScript -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($gt) { $gltf = "$($gt.Source) (on PATH)" }
    if (-not $gltf) {
        $mine = $null
        try { $prof = Get-TabletopProfile; if ($prof -and $prof.PSObject.Properties['gltf_transform']) { $mine = [string]$prof.gltf_transform } } catch { }
        if ($mine -and (Test-Path -LiteralPath $mine -PathType Leaf)) { $gltf = "$mine (profile gltf_transform)" }
    }
    if (-not $gltf -and $nodeOk) {
        $npx = Get-Command npx -CommandType Application, ExternalScript -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($npx) {
            $saved = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            try {
                $out = (& $npx.Source --no-install '@gltf-transform/cli' --version 2>$null | Out-String).Trim()
                if ($LASTEXITCODE -eq 0 -and $out -match '^\d') { $gltf = "npx --no-install @gltf-transform/cli $out (from the npx cache)" }
            } catch { } finally { $ErrorActionPreference = $saved }
        }
    }
    $report += [pscustomobject]@{
        Name = 'gltf-transform'; Present = [bool]$gltf; Detail = $(if ($gltf) { $gltf } else { 'not found' })
        Install = 'npm install --global @gltf-transform/cli   (MIT; shrinks and compresses GLB files)'
    }
    # ktx (KTX-Software 4.4 or newer): what gltf-transform 4.x calls for KTX2 textures. toktx alone is not enough.
    $ktxText = $null
    $ktx = Get-Command ktx -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($ktx) {
        $saved = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try { $ktxText = ((& $ktx.Source --version 2>&1 | Out-String)).Trim() } catch { } finally { $ErrorActionPreference = $saved }
    }
    $ktxVer = Get-KtxVersion $ktxText
    $ktxOk = Test-KtxVersionOk $ktxText
    $ktxDetail = 'not found'
    if ($ktxOk) { $ktxDetail = "$ktxVer at $($ktx.Source)" }
    elseif ($ktx -and $ktxVer) { $ktxDetail = "$ktxVer found, too old (4.4.0 or newer needed)" }
    elseif ($ktx) { $ktxDetail = 'found, but its version could not be read (4.4.0 or newer needed)' }
    $report += [pscustomobject]@{
        Name = 'ktx (4.4+)'; Present = $ktxOk; Detail = $ktxDetail
        Install = 'Install KTX-Software 4.4 or newer for Windows from github.com/KhronosGroup/KTX-Software/releases (Apache-2.0; installs ktx and toktx; GPU texture compression).'
    }
    return $report
}

# Downloads $Url to $OutFile (the default download step of Install-BlenderPortable).
function Invoke-BlenderDownload {
    param([string] $Url, [string] $OutFile)
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $Url -OutFile $OutFile -UseBasicParsing
}

# Installs the portable Blender zip described by a Get-BlenderPlan object. Steps: reuse a working install folder;
# else fetch the .sha256 and the zip (a zip kept by an earlier failed run is reused if its hash still matches);
# check SHA256; extract to <InstallDir>.extracting; smoke-test the STAGED blender.exe; only then move it into place.
# A hash mismatch or an unusable zip deletes the zip. A failed smoke test keeps the zip, so a re-run does not download again.
# -Download { param($Url, $OutFile) } and -SmokeTest { param($Exe) -> version text or $null } are injectable for tests.
# Returns @{ Ok; Path; Message }; it never exits and never touches the profile.
function Install-BlenderPortable {
    param(
        [Parameter(Mandatory)] $Plan,
        [Parameter(Mandatory)][string] $DownloadDir,
        [scriptblock] $Download = { param($Url, $OutFile) Invoke-BlenderDownload -Url $Url -OutFile $OutFile },
        [scriptblock] $SmokeTest = { param($Exe) Get-BlenderVersionText -Exe $Exe }
    )
    $result = { param($ok, $path, $msg) [pscustomobject]@{ Ok = $ok; Path = $path; Message = $msg } }
    $dest = [string]$Plan.InstallDir
    $destExe = Join-Path $dest 'blender.exe'
    if (Test-Path -LiteralPath $dest) {
        if (Test-Path -LiteralPath $destExe -PathType Leaf) {
            $v = & $SmokeTest $destExe
            if ($v) { return (& $result $true $destExe "Blender: $dest already holds a working $v; using it (nothing downloaded).") }
            return (& $result $false $null "Blender: $destExe exists but did not answer -b --version, so it is broken. Remove or rename $dest and run again.")
        }
        return (& $result $false $null "Blender: $dest already exists but holds no blender.exe. Remove or rename it and run again.")
    }
    $zip = Join-Path $DownloadDir $Plan.ZipName
    $shaFile = Join-Path $DownloadDir $Plan.ShaName
    $stage = $dest + '.extracting'
    $oldProgress = $ProgressPreference
    $ProgressPreference = 'SilentlyContinue'   # Windows PowerShell 5.1 crawls with the progress bar on
    try {
        New-Item -ItemType Directory -Force -Path $DownloadDir | Out-Null
        try { & $Download $Plan.ShaUrl $shaFile } catch { return (& $result $false $null "Blender: downloading the checksum file failed: $($_.Exception.Message)") }
        $kept = Test-Path -LiteralPath $zip -PathType Leaf
        $verified = $false
        if ($kept) {
            Write-Host "Blender: checking the zip kept from an earlier run ($($Plan.ZipName)) ..."
            $verified = Confirm-BlenderZip -Zip $zip -ShaFile $shaFile   # deletes it when the hash differs
        }
        if (-not $verified) {
            Write-Host "Downloading $($Plan.ZipUrl) ..."
            try { & $Download $Plan.ZipUrl $zip } catch {
                Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
                return (& $result $false $null "Blender: download failed: $($_.Exception.Message)")
            }
            if (-not (Confirm-BlenderZip -Zip $zip -ShaFile $shaFile)) {
                return (& $result $false $null "Blender: the SHA256 of $($Plan.ZipName) does not match $($Plan.ShaName). The zip was deleted. Nothing was installed.")
            }
        }
        Write-Host 'SHA256 matches. Extracting ...'
        $inner = $null
        try {
            Unblock-File -LiteralPath $zip
            if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
            Add-Type -AssemblyName System.IO.Compression.FileSystem
            [IO.Compression.ZipFile]::ExtractToDirectory($zip, $stage)
            $dirs = @(Get-ChildItem -LiteralPath $stage -Directory)
            if ($dirs.Count -ne 1 -or -not (Test-Path -LiteralPath (Join-Path $dirs[0].FullName 'blender.exe') -PathType Leaf)) {
                throw 'the zip did not hold one folder with blender.exe'
            }
            $inner = $dirs[0].FullName
        } catch {
            Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
            Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
            return (& $result $false $null "Blender: extracting failed ($($_.Exception.Message)). The zip was deleted; run again to download it afresh.")
        }
        $v = & $SmokeTest (Join-Path $inner 'blender.exe')
        if (-not $v) {
            Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
            return (& $result $false $null "Blender: the extracted blender.exe did not answer -b --version. Nothing was installed; the verified zip was kept at $zip, so running again will not download it twice.")
        }
        try { Move-Item -LiteralPath $inner -Destination $dest } catch {
            Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
            return (& $result $false $null "Blender: moving it into $dest failed: $($_.Exception.Message). The zip was kept.")
        }
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
        return (& $result $true $destExe "Blender smoke test: $v")
    } finally {
        $ProgressPreference = $oldProgress
    }
}

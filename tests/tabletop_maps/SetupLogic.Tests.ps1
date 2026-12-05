# Setup-Tabletop.ps1 decision logic and the tabletop.ps1 launcher. Nothing here installs anything.
# Run in pwsh 7 and Windows PowerShell 5.1:  Invoke-Pester tests\tabletop_maps\SetupLogic.Tests.ps1
BeforeDiscovery {
    $HasDevVenv = Test-Path (Join-Path $PSScriptRoot '..\..\.venv\Scripts\python.exe')
    # `tabletop.py version` needs only the standard library, so any Python will do: the dev venv if this
    # checkout has one (a worktree may not), else the first python on PATH.
    $venv = Join-Path $PSScriptRoot '..\..\.venv\Scripts\python.exe'
    $found = if (Test-Path $venv) { (Resolve-Path $venv).Path } else { (Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source) }
    $HasPython = [bool]$found
}
BeforeAll {
    $script:Scripts = Join-Path $PSScriptRoot '..\..\skills\tabletop-maps\scripts'
    . (Join-Path $script:Scripts 'SetupLogic.ps1')
    $script:Root = Join-Path ([IO.Path]::GetTempPath()) ("tmaps setup " + [guid]::NewGuid())
    New-Item -ItemType Directory -Path $script:Root | Out-Null
    $venvPython = Join-Path $PSScriptRoot '..\..\.venv\Scripts\python.exe'
    $script:Python = if (Test-Path $venvPython) { (Resolve-Path $venvPython).Path } else { (Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source) }
    $script:Exe = (Get-Process -Id $PID).Path
    $script:SavedHome = $env:LOCAL_ART_STUDIO_HOME
    $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root 'home (default)'
    # A made-up local-ai-art stack: <stack>\ComfyUI_windows_portable\python_embeded\python.exe
    function New-FakeStack([bool] $WithPython) {
        $stack = Join-Path $script:Root ("stack " + [guid]::NewGuid())
        $dir = Join-Path $stack 'ComfyUI_windows_portable\python_embeded'
        New-Item -ItemType Directory -Path $dir | Out-Null
        if ($WithPython) { Set-Content -LiteralPath (Join-Path $dir 'python.exe') -Value 'x' }
        return $stack
    }
    function Invoke-Script([string] $Script, [string[]] $ScriptArgs, [string] $HomeDir) {
        $env:LOCAL_ART_STUDIO_HOME = $HomeDir
        $out = & $script:Exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $script:Scripts $Script) @ScriptArgs 2>&1 | Out-String
        return [pscustomobject]@{ Out = $out; Code = $LASTEXITCODE }
    }
}
AfterAll {
    Remove-Item -Recurse -Force $script:Root -ErrorAction SilentlyContinue
    $env:LOCAL_ART_STUDIO_HOME = $script:SavedHome
}

Describe 'Get-TabletopPythonChoice' {
    It 'prefers the embedded Python when local-ai-art points at a stack that has it' {
        $stack = New-FakeStack $true
        $art = [pscustomobject]@{ stack_dir = $stack; skill_dir = 'x' }
        $c = Get-TabletopPythonChoice -ArtProfile $art -SystemPython 'C:\Python313\python.exe' -ProfileDir (Join-Path $script:Root 'p')
        $c.Kind | Should -Be 'embedded'
        $c.Python | Should -Be (Join-Path $stack 'ComfyUI_windows_portable\python_embeded\python.exe')
    }
    It 'uses a venv on the system Python when the stack has no embedded Python' {
        $art = [pscustomobject]@{ stack_dir = (New-FakeStack $false) }
        $c = Get-TabletopPythonChoice -ArtProfile $art -SystemPython 'C:\Python313\python.exe' -ProfileDir (Join-Path $script:Root 'p')
        $c.Kind | Should -Be 'venv'
        $c.BasePython | Should -Be 'C:\Python313\python.exe'
        $c.VenvDir | Should -Be (Join-Path (Join-Path $script:Root 'p') 'tabletop-venv')
        $c.Python | Should -Be (Join-Path $c.VenvDir 'Scripts\python.exe')
    }
    It 'uses a venv when local-ai-art is not set up at all' {
        $c = Get-TabletopPythonChoice -ArtProfile $null -SystemPython 'C:\Python313\python.exe' -ProfileDir (Join-Path $script:Root 'p')
        $c.Kind | Should -Be 'venv'
    }
    It 'says none when there is neither' {
        $c = Get-TabletopPythonChoice -ArtProfile $null -SystemPython $null -ProfileDir (Join-Path $script:Root 'p')
        $c.Kind | Should -Be 'none'
        $c.Python | Should -BeNullOrEmpty
    }
    It 'takes an explicit -Python first, when it exists' {
        $stack = New-FakeStack $true
        $mine = Join-Path $script:Root 'my python.exe'
        Set-Content -LiteralPath $mine -Value 'x'
        $c = Get-TabletopPythonChoice -ArtProfile ([pscustomobject]@{ stack_dir = $stack }) -Python $mine -ProfileDir (Join-Path $script:Root 'p')
        $c.Kind | Should -Be 'given'
        $c.Python | Should -Be $mine
    }
    It 'rejects an explicit -Python that does not exist' {
        $c = Get-TabletopPythonChoice -ArtProfile $null -Python (Join-Path $script:Root 'nope.exe') -ProfileDir (Join-Path $script:Root 'p')
        $c.Kind | Should -Be 'none'
        $c.Note | Should -Match 'not found'
    }
}

Describe 'Get-TabletopPackages' {
    It 'pins numpy, Pillow and scipy with a version and a licence' {
        $pk = @(Get-TabletopPackages)
        ($pk | ForEach-Object Name) | Should -Be @('numpy', 'Pillow', 'scipy')
        foreach ($p in $pk) {
            $p.Version | Should -Match '^\d+\.\d+\.\d+$'
            $p.License | Should -Not -BeNullOrEmpty
        }
    }
}

Describe 'Get-TabletopPackageReport' {
    It 'says "cannot run" for a Python that does not exist, without throwing' {
        $r = Get-TabletopPackageReport -Python (Join-Path $script:Root 'nope.exe')
        $r.Error | Should -Match 'cannot run'
        @($r.Missing).Count | Should -Be 3
    }
    It 'says "cannot run" for a file that is not a Python' {
        $fake = Join-Path $script:Root 'fake python.exe'
        Set-Content -LiteralPath $fake -Value 'x'
        (Get-TabletopPackageReport -Python $fake).Error | Should -Match 'cannot run'
        { Get-TabletopMissingPackages -Python $fake } | Should -Not -Throw
    }
    It 'reports versions and missing names for a real Python' -Skip:(-not $HasPython) {
        $r = Get-TabletopPackageReport -Python $script:Python
        $r.Error | Should -BeNullOrEmpty
        (@($r.Versions.Keys) + @($r.Missing) | Sort-Object) | Should -Be @('Pillow', 'numpy', 'scipy' | Sort-Object)
    }
    It 'finds all three, with versions, in the dev venv' -Skip:(-not $HasDevVenv) {
        $r = Get-TabletopPackageReport -Python (Resolve-Path (Join-Path $PSScriptRoot '..\..\.venv\Scripts\python.exe')).Path
        @($r.Missing).Count | Should -Be 0
        $r.Versions['numpy'] | Should -Match '^\d+\.\d+'
    }
}

Describe 'the profile helpers' {
    It 'write UTF-8 without a BOM and read it back, BOM or not' {
        $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root ("h " + [guid]::NewGuid())
        $data = New-TabletopProfile -Python 'C:\p\python.exe' -ArtSkillDir $null
        $path = Save-TabletopProfile -Data $data
        (Split-Path $path -Leaf) | Should -Be 'tabletop-maps.json'
        $bytes = [IO.File]::ReadAllBytes($path)
        ($bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB) | Should -BeFalse
        (Get-TabletopProfile).python | Should -Be 'C:\p\python.exe'
        $name = "caf$([char]0xE9).exe"
        [IO.File]::WriteAllText($path, "{`"python`":`"$name`"}", (New-Object Text.UTF8Encoding $true))
        (Get-TabletopProfile).python | Should -Be $name
    }
    It 'return $null when there is no profile' {
        $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root ("h " + [guid]::NewGuid())
        Get-TabletopProfile | Should -BeNullOrEmpty
    }
    It 'New-TabletopProfile has the documented keys and defaults' {
        $d = New-TabletopProfile -Python 'p' -ArtSkillDir 'a'
        ($d.Keys -join ',') | Should -Be 'python,art_skill_dir,blender,default_grid,platforms,style_defaults,rules'
        $d.default_grid.type | Should -Be 'square'
        $d.default_grid.px | Should -Be 70
        $d.style_defaults['tabletop-map'] | Should -Be 'sdxl_base'
        @($d.style_defaults['tabletop-map-loras']).Count | Should -Be 0
        $d.style_defaults.Contains('use') | Should -BeFalse
        (($d | ConvertTo-Json -Depth 5) -match '"tabletop-map-loras":\s*\[\s*\]') | Should -BeTrue
    }
    It 'New-TabletopProfile keeps optional keys it does not list, such as gltf_transform' {
        $existing = [pscustomobject]@{ python = 'old'; gltf_transform = 'C:	ools\gltf-transform.cmd'; future_key = 3 }
        $d = New-TabletopProfile -Python 'new' -ArtSkillDir $null -Existing $existing
        $d.gltf_transform | Should -Be 'C:	ools\gltf-transform.cmd'
        $d.future_key | Should -Be 3
        $d.python | Should -Be 'new'
        $d2 = New-TabletopProfile -Python 'new' -Existing @{ gltf_transform = 'g' }
        $d2.gltf_transform | Should -Be 'g'
    }
    It 'New-TabletopProfile keeps what the user already set' {
        $existing = [pscustomobject]@{ python = 'old'; default_grid = [pscustomobject]@{ type = 'hex'; px = 100 }; rules = @('no trees') }
        $d = New-TabletopProfile -Python 'new' -ArtSkillDir $null -Existing $existing
        $d.python | Should -Be 'new'
        $d.default_grid.type | Should -Be 'hex'
        $d.rules | Should -Be @('no trees')
    }
}

Describe 'tabletop.ps1 launcher' {
    It 'exits 2 and points at -Plan when there is no profile' {
        $r = Invoke-Script 'tabletop.ps1' @('version') (Join-Path $script:Root ("empty " + [guid]::NewGuid()))
        $r.Code | Should -Be 2
        $r.Out | Should -Match 'Setup-Tabletop\.ps1 -Plan'
    }
    It 'exits 2 when the profile names a Python that is gone' {
        $h = Join-Path $script:Root ("gone " + [guid]::NewGuid())
        New-Item -ItemType Directory -Path $h | Out-Null
        [IO.File]::WriteAllText((Join-Path $h 'tabletop-maps.json'), '{"python":"Z:\\nowhere\\python.exe"}', (New-Object Text.UTF8Encoding $false))
        $r = Invoke-Script 'tabletop.ps1' @('version') $h
        $r.Code | Should -Be 2
        $r.Out | Should -Match 'Python was not found'
    }
    It 'runs tabletop.py with the profile Python and forwards the exit code' -Skip:(-not $HasPython) {
        $h = Join-Path $script:Root ("ok " + [guid]::NewGuid())
        New-Item -ItemType Directory -Path $h | Out-Null
        $json = @{ python = [string]$script:Python } | ConvertTo-Json
        [IO.File]::WriteAllText((Join-Path $h 'tabletop-maps.json'), $json, (New-Object Text.UTF8Encoding $false))
        $ok = Invoke-Script 'tabletop.ps1' @('version') $h
        $ok.Code | Should -Be 0
        $ok.Out | Should -Match 'tabletop-maps '
        $bad = Invoke-Script 'tabletop.ps1' @('frobnicate') $h
        $bad.Code | Should -Be 1
    }
}

Describe 'Setup-Tabletop.ps1 -Plan' {
    It 'prints the plan and writes nothing' {
        $h = Join-Path $script:Root ("plan " + [guid]::NewGuid())
        $r = Invoke-Script 'Setup-Tabletop.ps1' @('-Plan') $h
        $r.Code | Should -Be 0
        $r.Out | Should -Match 'numpy'
        $r.Out | Should -Match 'Pillow'
        $r.Out | Should -Match 'scipy'
        Test-Path -LiteralPath $h | Should -BeFalse
    }
    It 'verifies the packages of an explicit -Python' -Skip:(-not $HasDevVenv) {
        $py = (Resolve-Path (Join-Path $PSScriptRoot '..\..\.venv\Scripts\python.exe')).Path
        $r = Invoke-Script 'Setup-Tabletop.ps1' @('-Plan', '-Python', $py) (Join-Path $script:Root ("v " + [guid]::NewGuid()))
        $r.Out | Should -Match 'verified: numpy \d+\.\d+\S*, Pillow \d+\S*, scipy \d+\S*'
        $r.Out | Should -Not -Match 'pip install'
    }
    It 'says cannot run, not a raw exception, for a Python that will not start' {
        $fake = Join-Path $script:Root 'broken python.exe'
        Set-Content -LiteralPath $fake -Value 'x'
        $r = Invoke-Script 'Setup-Tabletop.ps1' @('-Plan', '-Python', $fake) (Join-Path $script:Root ("b " + [guid]::NewGuid()))
        $r.Code | Should -Be 0
        $r.Out | Should -Match 'cannot run .*broken python\.exe; -Install will fail'
    }
    It 'prints the pinned table only for the venv choice' {
        $r = Invoke-Script 'Setup-Tabletop.ps1' @('-Plan') (Join-Path $script:Root ("t " + [guid]::NewGuid()))
        if ($r.Out -match 'pip install') { $r.Out | Should -Match 'Packages \(pinned' }
        else { $r.Out | Should -Not -Match 'Packages \(pinned' }
    }
    It 'refuses -Plan and -Install together' {
        $r = Invoke-Script 'Setup-Tabletop.ps1' @('-Plan', '-Install') (Join-Path $script:Root ("both " + [guid]::NewGuid()))
        $r.Code | Should -Not -Be 0
    }
}

Describe 'Get-BlenderPlan' {
    It 'builds the file and URL names for a version' {
        $p = Get-BlenderPlan -Version '5.2.5' -ProfileDir 'C:\prof'
        $p.ZipName | Should -Be 'blender-5.2.5-windows-x64.zip'
        $p.ShaName | Should -Be 'blender-5.2.5.sha256'
        $p.ZipUrl | Should -Be 'https://mirror.blender.org/release/Blender5.2/blender-5.2.5-windows-x64.zip'
        $p.ShaUrl | Should -Be 'https://mirror.blender.org/release/Blender5.2/blender-5.2.5.sha256'
        $p.InstallDir | Should -Be 'C:\prof\blender-5.2.5'
        $p.SizeBytes | Should -Be 405726688
    }
    It 'follows the version for a different series' {
        $p = Get-BlenderPlan -Version '6.0.1' -ProfileDir 'C:\prof'
        $p.ZipUrl | Should -Be 'https://mirror.blender.org/release/Blender6.0/blender-6.0.1-windows-x64.zip'
        $p.InstallDir | Should -Be 'C:\prof\blender-6.0.1'
        $p.SizeBytes | Should -BeNullOrEmpty
    }
    It 'never points at the download site that blocks automated fetches' {
        (Get-BlenderPlan).ZipUrl | Should -Not -Match 'download\.blender\.org|www\.blender\.org'
    }
}

Describe 'Confirm-BlenderZip' {
    BeforeAll {
        function New-ZipPair([string] $Content, [string] $ListedHash) {
            $d = Join-Path $script:Root ("zip " + [guid]::NewGuid())
            New-Item -ItemType Directory -Path $d | Out-Null
            $zip = Join-Path $d 'blender-9.9.9-windows-x64.zip'
            [IO.File]::WriteAllText($zip, $Content)
            $sha = Join-Path $d 'blender-9.9.9.sha256'
            $hash = if ($ListedHash) { $ListedHash } else { (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLower() }
            $other = 'a' * 64
            [IO.File]::WriteAllText($sha, "$other  blender-9.9.9-windows-arm64.zip`n$hash  blender-9.9.9-windows-x64.zip`n")
            return [pscustomobject]@{ Zip = $zip; Sha = $sha }
        }
    }
    It 'accepts a matching hash and keeps the zip' {
        $f = New-ZipPair 'fake zip bytes' $null
        Confirm-BlenderZip -Zip $f.Zip -ShaFile $f.Sha | Should -BeTrue
        Test-Path -LiteralPath $f.Zip | Should -BeTrue
    }
    It 'refuses a mismatch and deletes the zip' {
        $f = New-ZipPair 'fake zip bytes' ('0' * 64)
        Confirm-BlenderZip -Zip $f.Zip -ShaFile $f.Sha | Should -BeFalse
        Test-Path -LiteralPath $f.Zip | Should -BeFalse
    }
    It 'refuses (and deletes) when the sha file has no line for the zip' {
        $f = New-ZipPair 'fake zip bytes' $null
        [IO.File]::WriteAllText($f.Sha, ('b' * 64) + "  something-else.zip`n")
        Confirm-BlenderZip -Zip $f.Zip -ShaFile $f.Sha | Should -BeFalse
        Test-Path -LiteralPath $f.Zip | Should -BeFalse
    }
}

Describe 'Find-BlenderInstall' {
    BeforeAll {
        function New-FakeBlender([string] $Root, [string] $Folder) {
            $d = Join-Path (Join-Path $Root 'Blender Foundation') $Folder
            New-Item -ItemType Directory -Path $d -Force | Out-Null
            $exe = Join-Path $d 'blender.exe'
            Set-Content -LiteralPath $exe -Value 'x'
            return $exe
        }
    }
    It 'returns $null when nothing is installed' {
        $pf = Join-Path $script:Root ("pf " + [guid]::NewGuid())
        New-Item -ItemType Directory -Path $pf | Out-Null
        Find-BlenderInstall -ProgramFilesDirs @($pf) -NoPath | Should -BeNullOrEmpty
    }
    It 'picks the newest standard install by number, not by text' {
        $pf = Join-Path $script:Root ("pf " + [guid]::NewGuid())
        New-FakeBlender $pf 'Blender 4.5' | Out-Null
        $want = New-FakeBlender $pf 'Blender 5.10'
        New-FakeBlender $pf 'Blender 5.3' | Out-Null
        New-FakeBlender $pf 'Blender Beta' | Out-Null
        $r = Find-BlenderInstall -ProgramFilesDirs @($pf) -NoPath
        $r.Path | Should -Be $want
        $r.Version | Should -Be '5.10'
        $r.Source | Should -Be 'standard install folder'
    }
    It 'prefers the profile entry, and reports a configured path that is gone instead of falling through' {
        $pf = Join-Path $script:Root ("pf " + [guid]::NewGuid())
        $std = New-FakeBlender $pf 'Blender 5.3'
        $mine = Join-Path $script:Root ("mine " + [guid]::NewGuid() + '.exe')
        Set-Content -LiteralPath $mine -Value 'x'
        (Find-BlenderInstall -ProfileBlender $mine -ProgramFilesDirs @($pf) -NoPath).Path | Should -Be $mine
        $gone = Join-Path $script:Root 'gone.exe'
        $r = Find-BlenderInstall -ProfileBlender $gone -ProgramFilesDirs @($pf) -NoPath
        $r.Path | Should -Be $gone
        $r.Source | Should -Be 'configured but missing'
        $r.Missing | Should -BeTrue
        $r.Path | Should -Not -Be $std
        (Find-BlenderInstall -ProfileBlender $mine -ProgramFilesDirs @($pf) -NoPath).Missing | Should -BeFalse
    }
}

Describe 'Test-NodeVersionOk' {
    It 'wants 22 or newer' {
        Test-NodeVersionOk 'v22.0.0' | Should -BeTrue
        Test-NodeVersionOk 'v26.12.1' | Should -BeTrue
        Test-NodeVersionOk '22.11.0' | Should -BeTrue
        Test-NodeVersionOk 'v20.18.0' | Should -BeFalse
        Test-NodeVersionOk '' | Should -BeFalse
        Test-NodeVersionOk 'garbage' | Should -BeFalse
    }
}

Describe 'ktx and gltf-transform in Get-OptionalToolReport' {
    BeforeEach {
        $script:KtxSavedPath = $env:PATH
        $script:KtxSavedHome = $env:LOCAL_ART_STUDIO_HOME
        $script:Bin = Join-Path $script:Root ("bin " + [guid]::NewGuid())
        New-Item -ItemType Directory -Path $script:Bin -Force | Out-Null
        $env:PATH = $script:Bin + ';' + (Join-Path $env:SystemRoot 'System32')
    }
    AfterEach {
        $env:PATH = $script:KtxSavedPath
        $env:LOCAL_ART_STUDIO_HOME = $script:KtxSavedHome
    }
    It 'reads the version out of ktx --version' {
        Get-KtxVersion 'ktx version: v4.4.0' | Should -Be '4.4.0'
        Get-KtxVersion 'ktx version: v4.3.2~12' | Should -Be '4.3.2'
        Get-KtxVersion 'nothing' | Should -BeNullOrEmpty
        Test-KtxVersionOk 'ktx version: v4.4.0' | Should -BeTrue
        Test-KtxVersionOk 'ktx version: v4.10.1' | Should -BeTrue
        Test-KtxVersionOk 'ktx version: v4.3.2' | Should -BeFalse
        Test-KtxVersionOk '' | Should -BeFalse
    }
    It 'reports a ktx of 4.4 or newer with its version' {
        Set-Content -LiteralPath (Join-Path $script:Bin 'ktx.cmd') -Value "@echo off`r`necho ktx version: v4.4.1" -Encoding ASCII
        $k = Get-OptionalToolReport | Where-Object { $_.Name -like 'ktx*' }
        $k.Present | Should -BeTrue
        $k.Detail | Should -Match '^4\.4\.1 at '
    }
    It 'reports an old ktx as too old, not present' {
        Set-Content -LiteralPath (Join-Path $script:Bin 'ktx.cmd') -Value "@echo off`r`necho ktx version: v4.3.2" -Encoding ASCII
        $k = Get-OptionalToolReport | Where-Object { $_.Name -like 'ktx*' }
        $k.Present | Should -BeFalse
        $k.Detail | Should -Match '4\.3\.2 found, too old'
    }
    It 'does not count toktx alone' {
        Set-Content -LiteralPath (Join-Path $script:Bin 'toktx.cmd') -Value "@echo off`r`necho toktx version: v4.4.1" -Encoding ASCII
        (Get-OptionalToolReport | Where-Object { $_.Name -like 'ktx*' }).Present | Should -BeFalse
    }
    It 'says which source found gltf-transform when it is on PATH' {
        Set-Content -LiteralPath (Join-Path $script:Bin 'gltf-transform.cmd') -Value '@echo off' -Encoding ASCII
        $g = Get-OptionalToolReport | Where-Object { $_.Name -eq 'gltf-transform' }
        $g.Present | Should -BeTrue
        $g.Detail | Should -Match '\(on PATH\)'
        Remove-Item -LiteralPath (Join-Path $script:Bin 'gltf-transform.cmd') -Force
    }
    It 'finds gltf-transform through the profile gltf_transform key' {
        $home2 = Join-Path $script:Root ("ph " + [guid]::NewGuid())
        New-Item -ItemType Directory -Path $home2 -Force | Out-Null
        $exe = Join-Path $script:Bin 'my-gt.cmd'
        Set-Content -LiteralPath $exe -Value '@echo off' -Encoding ASCII
        $json = @{ gltf_transform = $exe } | ConvertTo-Json
        [IO.File]::WriteAllText((Join-Path $home2 'tabletop-maps.json'), $json, (New-Object Text.UTF8Encoding($false)))
        $env:LOCAL_ART_STUDIO_HOME = $home2
        $g = Get-OptionalToolReport | Where-Object { $_.Name -like '*gltf-transform*' }
        $g.Present | Should -BeTrue
        $g.Detail | Should -Match 'profile gltf_transform'
    }
}

Describe 'New-TabletopProfile blender key' {
    It 'defaults blender to null and keeps an existing one on a re-run' {
        (New-TabletopProfile -Python 'C:\p\python.exe').Contains('blender') | Should -BeTrue
        (New-TabletopProfile -Python 'C:\p\python.exe')['blender'] | Should -BeNullOrEmpty
        $old = [pscustomobject]@{ blender = 'C:\B\blender.exe' }
        (New-TabletopProfile -Python 'C:\p\python.exe' -Existing $old)['blender'] | Should -Be 'C:\B\blender.exe'
        (New-TabletopProfile -Python 'C:\p\python.exe' -Existing $old -Blender 'D:\new\blender.exe')['blender'] | Should -Be 'D:\new\blender.exe'
    }
}

Describe 'Setup-Tabletop.ps1 -Plan -Blender' {
    BeforeEach {
        $script:SavedPf = $env:ProgramFiles
        $script:SavedPf6 = $env:ProgramW6432
        $script:SavedPath = $env:PATH
        $env:PATH = Join-Path $env:SystemRoot 'System32'
    }
    AfterEach {
        $env:ProgramFiles = $script:SavedPf
        $env:ProgramW6432 = $script:SavedPf6
        $env:PATH = $script:SavedPath
    }
    It 'offers the download (zip, mirror, size, licence, folder) when no Blender is found, and writes nothing' {
        $pf = Join-Path $script:Root ("pf " + [guid]::NewGuid())
        New-Item -ItemType Directory -Path $pf | Out-Null
        $env:ProgramFiles = $pf; $env:ProgramW6432 = $pf
        $h = Join-Path $script:Root ("bp " + [guid]::NewGuid())
        $r = Invoke-Script 'Setup-Tabletop.ps1' @('-Plan', '-Blender') $h
        $r.Code | Should -Be 0
        $r.Out | Should -Match 'Blender:\s+not found'
        $r.Out | Should -Match 'blender-5\.2\.5-windows-x64\.zip'
        $r.Out | Should -Match 'https://mirror\.blender\.org/release/Blender5\.2/'
        $r.Out | Should -Match 'blender-5\.2\.5\.sha256'
        $r.Out | Should -Match '387 MiB'
        $r.Out | Should -Match 'GPL'
        $r.Out | Should -Match 'blender-5\.2\.5'
        Test-Path -LiteralPath $h | Should -BeFalse
    }
    It 'says "found at" and offers no download when a standard install exists' {
        $pf = Join-Path $script:Root ("pf " + [guid]::NewGuid())
        $d = Join-Path $pf 'Blender Foundation\Blender 5.3'
        New-Item -ItemType Directory -Path $d -Force | Out-Null
        Set-Content -LiteralPath (Join-Path $d 'blender.exe') -Value 'x'
        $env:ProgramFiles = $pf; $env:ProgramW6432 = $pf
        $h = Join-Path $script:Root ("bf " + [guid]::NewGuid())
        $r = Invoke-Script 'Setup-Tabletop.ps1' @('-Plan', '-Blender') $h
        $r.Code | Should -Be 0
        $r.Out | Should -Match 'Blender 5\.3 found at .*Blender 5\.3\\blender\.exe'
        $r.Out | Should -Match 'No download is offered'
        $r.Out | Should -Not -Match 'mirror\.blender\.org'
        Test-Path -LiteralPath $h | Should -BeFalse
    }
    It 'reports a profile blender path that is gone as configured but missing, with no fallback to a standard install' {
        $pf = Join-Path $script:Root ("pf " + [guid]::NewGuid())
        $d = Join-Path $pf 'Blender Foundation\Blender 5.3'
        New-Item -ItemType Directory -Path $d -Force | Out-Null
        Set-Content -LiteralPath (Join-Path $d 'blender.exe') -Value 'x'
        $env:ProgramFiles = $pf; $env:ProgramW6432 = $pf
        $h = Join-Path $script:Root ("bg " + [guid]::NewGuid())
        New-Item -ItemType Directory -Path $h -Force | Out-Null
        $gone = Join-Path $script:Root 'gone-blender.exe'
        $json = @{ blender = $gone } | ConvertTo-Json
        [IO.File]::WriteAllText((Join-Path $h 'tabletop-maps.json'), $json, (New-Object Text.UTF8Encoding($false)))
        $r = Invoke-Script 'Setup-Tabletop.ps1' @('-Plan', '-Blender') $h
        $r.Code | Should -Be 0
        $r.Out | Should -Match 'configured but missing: '
        $r.Out | Should -Match 'gone-blender\.exe'
        $r.Out | Should -Not -Match 'Blender 5\.3 found at'
        $r.Out | Should -Match 'exit 2'
        $r.Out | Should -Match 'Blender 5\.3 is installed at .*Blender 5\.3[\\/]blender\.exe; to use it, set the profile''s blender to null'
        $r.Out | Should -Not -Match 'mirror\.blender\.org/release/Blender5\.3'
    }
    It 'reports node, gltf-transform and ktx with how to install the missing ones' {
        $pf = Join-Path $script:Root ("pf " + [guid]::NewGuid())
        New-Item -ItemType Directory -Path $pf | Out-Null
        $env:ProgramFiles = $pf; $env:ProgramW6432 = $pf
        $r = Invoke-Script 'Setup-Tabletop.ps1' @('-Plan') (Join-Path $script:Root ("ot " + [guid]::NewGuid()))
        $r.Code | Should -Be 0
        $r.Out | Should -Match 'node \(22\+\)\s+not found'
        $r.Out | Should -Match 'npm install --global @gltf-transform/cli'
        $r.Out | Should -Match 'ktx \(4\.4\+\)\s+not found'
        $r.Out | Should -Match 'KTX-Software 4\.4 or newer'
    }
}

Describe 'Install-BlenderPortable' {
    BeforeAll {
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        # Spaces and non-ASCII (e-acute, a CJK character) in every path; built from code points so this file stays ASCII.
        $script:Odd = 'odd dir ' + [char]0xE9 + [char]0x5730 + ' x'
        function New-InstallCase([bool] $WithExe = $true, [string] $ListedHash = $null) {
            $case = Join-Path (Join-Path $script:Root ("inst " + [guid]::NewGuid())) $script:Odd
            $src = Join-Path $case 'src'
            $inner = Join-Path $src 'blender-9.9.9-windows-x64'
            New-Item -ItemType Directory -Path $inner -Force | Out-Null
            Set-Content -LiteralPath (Join-Path $inner $(if ($WithExe) { 'blender.exe' } else { 'readme.txt' })) -Value 'x'
            $zip = Join-Path $case 'source.zip'
            [IO.Compression.ZipFile]::CreateFromDirectory($src, $zip)
            $hash = if ($ListedHash) { $ListedHash } else { (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLower() }
            $state = @{ Zips = 0; Shas = 0 }
            $dl = {
                param($Url, $OutFile)
                if ($Url -like '*.sha256') {
                    $state.Shas++
                    [IO.File]::WriteAllText($OutFile, ("$hash  blender-9.9.9-windows-x64.zip`n"))
                } else {
                    $state.Zips++
                    Copy-Item -LiteralPath $zip -Destination $OutFile
                }
            }.GetNewClosure()
            return [pscustomobject]@{
                Plan = (Get-BlenderPlan -Version '9.9.9' -ProfileDir $case); Dir = (Join-Path $case 'downloads'); State = $state; Download = $dl
            }
        }
        $script:Good = { param($Exe) 'Blender 9.9.9' }
        $script:Bad = { param($Exe) $null }
    }
    It 'installs on a hash match: smoke-tests, moves into place, removes the zip and staging folder' {
        $c = New-InstallCase
        $before = $ProgressPreference
        $r = Install-BlenderPortable -Plan $c.Plan -DownloadDir $c.Dir -Download $c.Download -SmokeTest $script:Good
        $r.Ok | Should -BeTrue
        $r.Path | Should -Be (Join-Path $c.Plan.InstallDir 'blender.exe')
        Test-Path -LiteralPath $r.Path | Should -BeTrue
        Test-Path -LiteralPath ($c.Plan.InstallDir + '.extracting') | Should -BeFalse
        Test-Path -LiteralPath (Join-Path $c.Dir $c.Plan.ZipName) | Should -BeFalse
        $ProgressPreference | Should -Be $before
        $c.Plan.InstallDir | Should -Match 'odd dir .* x'
    }
    It 'refuses a hash mismatch: zip deleted, nothing installed' {
        $c = New-InstallCase $true ('0' * 64)
        $r = Install-BlenderPortable -Plan $c.Plan -DownloadDir $c.Dir -Download $c.Download -SmokeTest $script:Good
        $r.Ok | Should -BeFalse
        $r.Message | Should -Match 'does not match'
        Test-Path -LiteralPath (Join-Path $c.Dir $c.Plan.ZipName) | Should -BeFalse
        Test-Path -LiteralPath $c.Plan.InstallDir | Should -BeFalse
    }
    It 'deletes the zip and says so when it holds no blender.exe' {
        $c = New-InstallCase $false
        $r = Install-BlenderPortable -Plan $c.Plan -DownloadDir $c.Dir -Download $c.Download -SmokeTest $script:Good
        $r.Ok | Should -BeFalse
        $r.Message | Should -Match 'extracting failed.*zip was deleted'
        Test-Path -LiteralPath (Join-Path $c.Dir $c.Plan.ZipName) | Should -BeFalse
        Test-Path -LiteralPath $c.Plan.InstallDir | Should -BeFalse
        Test-Path -LiteralPath ($c.Plan.InstallDir + '.extracting') | Should -BeFalse
    }
    It 'a failed smoke test leaves no install folder and keeps the zip, and the re-run succeeds without downloading it again' {
        $c = New-InstallCase
        $r1 = Install-BlenderPortable -Plan $c.Plan -DownloadDir $c.Dir -Download $c.Download -SmokeTest $script:Bad
        $r1.Ok | Should -BeFalse
        $r1.Message | Should -Match 'did not answer'
        Test-Path -LiteralPath $c.Plan.InstallDir | Should -BeFalse
        Test-Path -LiteralPath ($c.Plan.InstallDir + '.extracting') | Should -BeFalse
        Test-Path -LiteralPath (Join-Path $c.Dir $c.Plan.ZipName) | Should -BeTrue
        $c.State.Zips | Should -Be 1
        $r2 = Install-BlenderPortable -Plan $c.Plan -DownloadDir $c.Dir -Download $c.Download -SmokeTest $script:Good
        $r2.Ok | Should -BeTrue
        $c.State.Zips | Should -Be 1
        Test-Path -LiteralPath (Join-Path $c.Plan.InstallDir 'blender.exe') | Should -BeTrue
    }
    It 'a tampered kept zip fails its hash, is deleted and downloaded again, and the install succeeds' {
        $c = New-InstallCase
        New-Item -ItemType Directory -Path $c.Dir -Force | Out-Null
        $kept = Join-Path $c.Dir $c.Plan.ZipName
        [IO.File]::WriteAllText($kept, 'not the zip the checksum file lists')
        $r = Install-BlenderPortable -Plan $c.Plan -DownloadDir $c.Dir -Download $c.Download -SmokeTest $script:Good
        $r.Ok | Should -BeTrue
        $c.State.Zips | Should -Be 1
        Test-Path -LiteralPath (Join-Path $c.Plan.InstallDir 'blender.exe') | Should -BeTrue
        Test-Path -LiteralPath $kept | Should -BeFalse
    }
    It 'reuses an existing install folder whose blender.exe works, without downloading' {
        $c = New-InstallCase
        New-Item -ItemType Directory -Path $c.Plan.InstallDir -Force | Out-Null
        Set-Content -LiteralPath (Join-Path $c.Plan.InstallDir 'blender.exe') -Value 'x'
        $r = Install-BlenderPortable -Plan $c.Plan -DownloadDir $c.Dir -Download $c.Download -SmokeTest $script:Good
        $r.Ok | Should -BeTrue
        $r.Path | Should -Be (Join-Path $c.Plan.InstallDir 'blender.exe')
        $c.State.Zips | Should -Be 0
        $c.State.Shas | Should -Be 0
    }
    It 'says accurately when an existing install folder is broken or holds no blender.exe' {
        $c = New-InstallCase
        New-Item -ItemType Directory -Path $c.Plan.InstallDir -Force | Out-Null
        $r0 = Install-BlenderPortable -Plan $c.Plan -DownloadDir $c.Dir -Download $c.Download -SmokeTest $script:Good
        $r0.Ok | Should -BeFalse
        $r0.Message | Should -Match 'holds no blender\.exe'
        Set-Content -LiteralPath (Join-Path $c.Plan.InstallDir 'blender.exe') -Value 'x'
        $r1 = Install-BlenderPortable -Plan $c.Plan -DownloadDir $c.Dir -Download $c.Download -SmokeTest $script:Bad
        $r1.Ok | Should -BeFalse
        $r1.Message | Should -Match 'is broken'
        $c.State.Zips | Should -Be 0
    }
    It 'reports a failed download without leaving a zip' {
        $c = New-InstallCase
        $dl = { param($Url, $OutFile) if ($Url -like '*.sha256') { Set-Content -LiteralPath $OutFile -Value 'x' } else { throw 'network down' } }
        $r = Install-BlenderPortable -Plan $c.Plan -DownloadDir $c.Dir -Download $dl -SmokeTest $script:Good
        $r.Ok | Should -BeFalse
        $r.Message | Should -Match 'download failed: network down'
        Test-Path -LiteralPath (Join-Path $c.Dir $c.Plan.ZipName) | Should -BeFalse
    }
}

Describe 'Find-BlenderInstall tolerance' {
    It 'skips a folder whose version cannot be parsed' {
        $pf = Join-Path $script:Root ("pf " + [guid]::NewGuid())
        foreach ($n in @('Blender 1.2.3.4.5', 'Blender 4.5')) {
            $d = Join-Path (Join-Path $pf 'Blender Foundation') $n
            New-Item -ItemType Directory -Path $d -Force | Out-Null
            Set-Content -LiteralPath (Join-Path $d 'blender.exe') -Value 'x'
        }
        (Find-BlenderInstall -ProgramFilesDirs @($pf) -NoPath).Version | Should -Be '4.5'
    }
}

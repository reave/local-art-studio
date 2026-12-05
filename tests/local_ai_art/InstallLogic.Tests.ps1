# Install-Stack.ps1 decision logic (R10). Nothing here downloads, installs or starts ComfyUI.
# Run in pwsh 7 and Windows PowerShell 5.1:  Invoke-Pester tests\local_ai_art\InstallLogic.Tests.ps1
BeforeDiscovery {
    $HasPython = Test-Path (Join-Path $PSScriptRoot '..\..\.venv\Scripts\python.exe')
}
BeforeAll {
    $script:Scripts = Join-Path $PSScriptRoot '..\..\skills\local-ai-art\scripts'
    . (Join-Path $script:Scripts 'Profile.ps1')
    . (Join-Path $script:Scripts 'InstallLogic.ps1')
    $script:ManifestPath = Join-Path $script:Scripts '..\assets\models.json'
    $script:Manifest = Get-Content $script:ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $script:Root = Join-Path ([IO.Path]::GetTempPath()) ("lart install " + [guid]::NewGuid())
    New-Item -ItemType Directory -Path $script:Root | Out-Null
    $script:Python = Join-Path $PSScriptRoot '..\..\.venv\Scripts\python.exe'
    # Keep the developer's own LOCAL_ART_STUDIO_HOME (if any) and restore it afterwards; tests use temp folders.
    $script:SavedHome = $env:LOCAL_ART_STUDIO_HOME
    $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root 'home (default)'
}
AfterAll {
    Remove-Item -Recurse -Force $script:Root -ErrorAction SilentlyContinue
    $env:LOCAL_ART_STUDIO_HOME = $script:SavedHome
}

Describe 'Split-LartList' {
    It 'splits comma lists, trims and de-duplicates' {
        $r = Split-LartList @('noobai, dinov3_vitl', 'noobai', '')
        $r -join '|' | Should -Be 'noobai|dinov3_vitl'
    }
    It 'returns an empty array for nothing' {
        @(Split-LartList @()).Count | Should -Be 0
    }
}

Describe 'Get-LartUnknownModelIds' {
    It 'names ids that are not in the catalogue' {
        $r = Get-LartUnknownModelIds -Ids @('noobai', 'not_a_model') -Manifest $script:Manifest
        @($r) -join '|' | Should -Be 'not_a_model'
    }
    It 'is empty when every id is known' {
        @(Get-LartUnknownModelIds -Ids @('noobai', 'dinov3_vitl') -Manifest $script:Manifest).Count | Should -Be 0
    }
}

Describe 'Install-Stack.ps1 -AcceptLicenses validation' {
    It 'rejects an unknown id with exit code 2 before checking the PC' {
        $exe = (Get-Process -Id $PID).Path
        $out = & $exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $script:Scripts 'Install-Stack.ps1') `
            -Plan -StackDir (Join-Path $script:Root 'stack') -AcceptLicenses 'noobai,not_a_model' 2>&1 | Out-String
        $LASTEXITCODE | Should -Be 2
        $out | Should -Match 'Unknown model id\(s\) in -AcceptLicenses: not_a_model'
        $out | Should -Not -Match 'Checking this PC'
    }
}

Describe 'Get-LartGroupShortfalls (image3d memory limits)' {
    BeforeAll {
        $script:Need3dVram = [double]$script:Manifest.tiers.image3d.min_vram_gb
        $script:Need3dRam = [double]$script:Manifest.tiers.image3d.min_ram_gb
    }
    It 'names the video-memory limit and the PC value' {
        $r = @(Get-LartGroupShortfalls -Groups @('paint', 'image3d') -Tiers $script:Manifest.tiers -VramGB 16 -RamGB 128)
        $r.Count | Should -Be 1
        $r[0].Group | Should -Be 'image3d'
        $r[0].Limit | Should -Be 'video memory'
        $r[0].NeedGB | Should -Be $script:Need3dVram
        $r[0].Message | Should -Be ("Group 'image3d' needs at least {0} GB video memory; this PC has 16 GB." -f $script:Need3dVram)
    }
    It 'names the RAM limit' {
        $r = @(Get-LartGroupShortfalls -Groups @('image3d') -Tiers $script:Manifest.tiers -VramGB 48 -RamGB 16)
        $r.Count | Should -Be 1
        $r[0].Limit | Should -Be 'RAM'
        $r[0].Message | Should -Match 'this PC has 16 GB'
    }
    It 'reports both limits when both are missed' {
        @(Get-LartGroupShortfalls -Groups @('image3d') -Tiers $script:Manifest.tiers -VramGB 8 -RamGB 16).Count | Should -Be 2
    }
    It 'is empty when the PC meets the limits exactly' {
        @(Get-LartGroupShortfalls -Groups @('image3d') -Tiers $script:Manifest.tiers -VramGB $script:Need3dVram -RamGB $script:Need3dRam).Count | Should -Be 0
    }
    It 'ignores groups without their own tier entry, and no groups at all' {
        @(Get-LartGroupShortfalls -Groups @('paint', 'control', 'cutout') -Tiers $script:Manifest.tiers -VramGB 6 -RamGB 16).Count | Should -Be 0
        @(Get-LartGroupShortfalls -Groups @() -Tiers $script:Manifest.tiers -VramGB 6 -RamGB 16).Count | Should -Be 0
    }
    It 'Install-Stack.ps1 refuses a short group with exit 2 after the plan and before installing' {
        # Static wiring check: the real -Install path can't be run in a test.
        $text = Get-Content (Join-Path $script:Scripts 'Install-Stack.ps1') -Raw
        $planEnd = $text.IndexOf('if (-not $Install) {')
        $refuse = $text.IndexOf("if (`$shortfalls.Count) {`r`n    Say (`"Not installing")
        if ($refuse -lt 0) { $refuse = $text.IndexOf("if (`$shortfalls.Count) {`n    Say (`"Not installing") }
        $install = $text.IndexOf('# ------------------------------------------------------------------ 3. install')
        $planEnd | Should -BeGreaterThan 0
        $refuse | Should -BeGreaterThan $planEnd
        $install | Should -BeGreaterThan $refuse
        $text.Substring($refuse, $install - $refuse) | Should -Match 'exit 2'
    }
}

Describe 'Add-LartAcceptedLicenses' {
    It 'adds ids with the date and keeps existing values such as migrated' {
        $existing = [pscustomobject]@{ noobai = 'migrated'; wan_high = '2026-01-02' }
        $r = Add-LartAcceptedLicenses -Existing $existing -Ids @('noobai', 'dinov3_vitl') -Date '2026-11-27'
        $r['noobai'] | Should -Be 'migrated'
        $r['wan_high'] | Should -Be '2026-01-02'
        $r['dinov3_vitl'] | Should -Be '2026-11-27'
        @($r.Keys).Count | Should -Be 3
    }
    It "uses today's ISO date by default" {
        $r = Add-LartAcceptedLicenses -Existing $null -Ids @('noobai')
        $r['noobai'] | Should -Be (Get-Date -Format 'yyyy-MM-dd')
    }
    It 'accepts a hashtable and writes {} when nothing is accepted' {
        $r = Add-LartAcceptedLicenses -Existing @{} -Ids @()
        $r | Should -BeOfType [System.Collections.Specialized.OrderedDictionary]
        ([pscustomobject]@{ licenses_accepted = $r } | ConvertTo-Json -Compress) | Should -Be '{"licenses_accepted":{}}'
    }
    It 'round-trips through Save-LartProfile' {
        $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root ([guid]::NewGuid())
        $lic = Add-LartAcceptedLicenses -Existing ([pscustomobject]@{ noobai = 'migrated' }) -Ids @('dreamshaper_lightning') -Date '2026-11-27'
        Save-LartProfile -Skill 'local-ai-art' -Data ([ordered]@{ stack_dir = 'X:/a b'; licenses_accepted = $lic }) | Out-Null
        $p = Get-LartProfile -Skill 'local-ai-art'
        $p.licenses_accepted.noobai | Should -Be 'migrated'
        $p.licenses_accepted.dreamshaper_lightning | Should -Be '2026-11-27'
    }
}

Describe 'Get-LartSmokeTest' {
    BeforeAll {
        $script:Stack = Join-Path $script:Root 'stack with space'
        $script:Comfy = 'C:\skill dir\scripts\comfy.ps1'
    }
    It 'skips the test image when NoobAI is not accepted, and says what to run' {
        $s = Get-LartSmokeTest -Manifest $script:Manifest -Accepted ([pscustomobject]@{}) -Comfy $script:Comfy -StackDir $script:Stack
        $s.Run | Should -BeFalse
        $text = $s.Lines -join "`n"
        $text | Should -Match 'fair-ai-public-license'
        $text | Should -Match ([regex]::Escape("& '$($script:Comfy)' license accept noobai"))
        $text | Should -Match ([regex]::Escape("& '$($script:Comfy)' txt2img --prompt"))
        $text | Should -Match ([regex]::Escape((Join-Path $script:Stack 'outputs\setup-test')))
    }
    It 'skips when nothing is accepted at all ($null)' {
        (Get-LartSmokeTest -Manifest $script:Manifest -Accepted $null -Comfy $script:Comfy -StackDir $script:Stack).Run | Should -BeFalse
    }
    It 'runs when NoobAI is accepted (a date or migrated)' {
        foreach ($v in '2026-11-27', 'migrated') {
            $s = Get-LartSmokeTest -Manifest $script:Manifest -Accepted ([ordered]@{ noobai = $v }) -Comfy $script:Comfy -StackDir $script:Stack
            $s.Run | Should -BeTrue
            @($s.Lines).Count | Should -Be 0
            $s.Args[0] | Should -Be 'txt2img'
            $s.Args | Should -Contain (Join-Path $script:Stack 'outputs\setup-test')
        }
    }
    It 'runs without acceptance when the test model is commercial-OK' {
        (Get-LartSmokeTest -Manifest $script:Manifest -Accepted $null -Comfy $script:Comfy -StackDir $script:Stack -ModelId 'sdxl_base').Run | Should -BeTrue
    }
}

Describe 'Get-LartProfileForInstall (legacy config.json)' {
    BeforeEach {
        $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root ("home " + [guid]::NewGuid())
        $script:Skill = Join-Path $script:Root ("old skill " + [guid]::NewGuid())
        $script:OldStack = Join-Path $script:Root ("old stack " + [guid]::NewGuid())
        New-Item -ItemType Directory -Force (Join-Path $script:Skill 'assets') | Out-Null
        Copy-Item $script:ManifestPath (Join-Path $script:Skill 'assets\models.json')
        $noob = $script:Manifest.models | Where-Object id -eq 'noobai'
        $dest = Join-Path $script:OldStack ('models\' + $noob.dest.Replace('/', '\'))
        New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
        Set-Content -LiteralPath $dest -Value 'x'
        $script:Legacy = Join-Path $script:Skill 'config.json'
        $legacyJson = [pscustomobject]@{ stack_dir = $script:OldStack; port = 8190; launch_args = @('--lowvram') } | ConvertTo-Json
        # Windows PowerShell 5.1 style: UTF-8 with a BOM.
        [IO.File]::WriteAllText($script:Legacy, $legacyJson, (New-Object Text.UTF8Encoding $true))
    }
    It 'migrates the old config so installed models keep their migrated acceptance' -Skip:(-not $HasPython) {
        $p = Get-LartProfileForInstall -Skill 'local-ai-art' -LegacyConfig $script:Legacy -Python $script:Python -ScriptsDir $script:Scripts
        $p.port | Should -Be 8190
        @($p.launch_args) | Should -Be @('--lowvram')
        $p.licenses_accepted.noobai | Should -Be 'migrated'
        $p.skill_dir | Should -Be $script:Skill
        Test-Path (Join-Path $env:LOCAL_ART_STUDIO_HOME 'local-ai-art.json') | Should -BeTrue
        # Merged the way Install-Stack.ps1 does it: the migrated value survives -AcceptLicenses.
        $lic = Add-LartAcceptedLicenses -Existing $p.licenses_accepted -Ids @('noobai', 'dinov3_vitl') -Date '2026-11-27'
        $lic['noobai'] | Should -Be 'migrated'
        $lic['dinov3_vitl'] | Should -Be '2026-11-27'
    }
    It 'leaves an existing profile alone (the profile wins over config.json)' -Skip:(-not $HasPython) {
        Save-LartProfile -Skill 'local-ai-art' -Data ([ordered]@{ stack_dir = 'X:/new'; licenses_accepted = [ordered]@{ wan_high = '2026-02-03' } }) | Out-Null
        $p = Get-LartProfileForInstall -Skill 'local-ai-art' -LegacyConfig $script:Legacy -Python $script:Python -ScriptsDir $script:Scripts
        $p.stack_dir | Should -Be 'X:/new'
        $p.licenses_accepted.wan_high | Should -Be '2026-02-03'
        $p.PSObject.Properties.Name | Should -Not -Contain 'migrated_from'
    }
    It "returns only the profile when the migration step prints to stdout" {
        # Stub "python" that prints junk and migrates nothing; its output must not leak into the result.
        $stub = Join-Path $script:Root ("noisy python " + [guid]::NewGuid() + '.cmd')
        Set-Content -LiteralPath $stub -Value "@echo off`r`necho stray output line`r`nexit /b 0" -Encoding ASCII
        $p = Get-LartProfileForInstall -Skill 'local-ai-art' -LegacyConfig $script:Legacy -Python $stub -ScriptsDir $script:Scripts
        @($p).Count | Should -Be 1
        $p | Should -BeOfType [pscustomobject]
        $p.port | Should -Be 8190
    }
    It 'falls back to reading config.json when no Python is available yet' {
        $p = Get-LartProfileForInstall -Skill 'local-ai-art' -LegacyConfig $script:Legacy -Python (Join-Path $script:Root 'missing\python.exe') -ScriptsDir $script:Scripts
        $p.port | Should -Be 8190
    }
}

Describe '-Groups parsing (the image3d name)' {
    It 'binds paint,control,upscale,cutout,image3d to five strings' {
        # Same parameter type as Install-Stack.ps1's -Groups, called the way a user types it.
        function Bind-Groups { param([string[]] $Groups = @()) Split-LartList $Groups }
        $r = @(Bind-Groups -Groups paint,control,upscale,cutout,image3d)
        $r.Count | Should -Be 5
        $r -join '|' | Should -Be 'paint|control|upscale|cutout|image3d'
        foreach ($g in $r) { $g | Should -BeOfType [string] }
    }
    It 'shows why 3d was renamed: a bare 3d in a comma list is the number 3' {
        function Bind-Groups { param([string[]] $Groups = @()) Split-LartList $Groups }
        @(Bind-Groups -Groups paint,3d)[1] | Should -Be '3'
    }
    It 'Install-Stack.ps1 accepts all five names when typed in PowerShell (only the bad one is unknown)' {
        $exe = (Get-Process -Id $PID).Path
        $script = Join-Path $script:Scripts 'Install-Stack.ps1'
        # -Command, not -File: -File passes the list as one string, which hides the parsing problem.
        $out = & $exe -NoProfile -ExecutionPolicy Bypass -Command "& '$script' -Plan -Groups paint,control,upscale,cutout,image3d,nope; exit `$LASTEXITCODE" 2>&1 | Out-String
        $LASTEXITCODE | Should -Be 2
        $out | Should -Match 'Unknown group\(s\): nope\.'
        $out | Should -Not -Match 'Checking this PC'
    }
    It 'the catalogue has no group called 3d any more' {
        @($script:Manifest.models | Where-Object group -eq '3d').Count | Should -Be 0
        $script:Manifest.tiers.PSObject.Properties.Name | Should -Not -Contain '3d'
        @($script:Manifest.models | Where-Object group -eq 'image3d').Count | Should -Be 4
    }
}

Describe 'Resolve-LartStackDir (default install folder)' {
    BeforeAll {
        $script:Default = Join-Path $script:Root 'default ai-art'
        $script:Existing = Join-Path $script:Root ("existing stack " + [guid]::NewGuid())
        $py = Join-Path $script:Existing 'ComfyUI_windows_portable\python_embeded\python.exe'
        New-Item -ItemType Directory -Force (Split-Path $py) | Out-Null
        Set-Content -LiteralPath $py -Value 'x'
        $script:Empty = Join-Path $script:Root ("no install here " + [guid]::NewGuid())
    }
    It 'uses the profile''s stack_dir when -StackDir is not passed, and says so' {
        $r = Resolve-LartStackDir -StackDir '' -LartProfile ([pscustomobject]@{ stack_dir = $script:Existing }) -DefaultDir $script:Default
        $r.Path | Should -Be $script:Existing
        $r.Source | Should -Be 'profile'
        $r.Existing | Should -BeTrue
        $r.Message | Should -Be "Using the existing install at $($script:Existing) (stack_dir in the profile). Pass -StackDir to install somewhere else."
    }
    It 'reads a hashtable profile too' {
        (Resolve-LartStackDir -LartProfile @{ stack_dir = $script:Existing } -DefaultDir $script:Default).Path | Should -Be $script:Existing
    }
    It 'an explicit -StackDir wins over the profile' {
        $r = Resolve-LartStackDir -StackDir $script:Empty -LartProfile ([pscustomobject]@{ stack_dir = $script:Existing }) -DefaultDir $script:Default
        $r.Path | Should -Be $script:Empty
        $r.Source | Should -Be 'parameter'
        $r.Existing | Should -BeFalse
        $r.Message | Should -Be ''
    }
    It 'an explicit -StackDir pointing at an install is recognised by its python' {
        $r = Resolve-LartStackDir -StackDir $script:Existing -LartProfile $null -DefaultDir $script:Default
        $r.Existing | Should -BeTrue
        $r.Message | Should -Match 'Using the existing install'
    }
    It 'falls back to the default with no profile, or a profile without stack_dir' {
        foreach ($p in @($null, [pscustomobject]@{ tier = 'full' })) {
            $r = Resolve-LartStackDir -LartProfile $p -DefaultDir $script:Default
            $r.Path | Should -Be $script:Default
            $r.Source | Should -Be 'default'
        }
    }
    It 'says so when the profile''s folder has no ComfyUI (python missing)' {
        $r = Resolve-LartStackDir -LartProfile ([pscustomobject]@{ stack_dir = $script:Empty }) -DefaultDir $script:Default
        $r.Path | Should -Be $script:Empty
        $r.Existing | Should -BeFalse
        $r.Message | Should -Match 'its Python is missing'
    }
    It 'Install-Stack.ps1 has no hard-coded -StackDir default and uses Resolve-LartStackDir' {
        $text = Get-Content (Join-Path $script:Scripts 'Install-Stack.ps1') -Raw
        $text | Should -Not -Match '\[string\]\s*\$StackDir\s*='
        $text | Should -Match 'Resolve-LartStackDir -StackDir \$StackDir -LartProfile \$existingProfile'
        $text | Should -Match '\$haveComfy = \$stackChoice\.Existing'
    }
}

Describe 'Get-LartLicenceNote (plan licence lines)' {
    BeforeAll {
        $script:Noob = $script:Manifest.models | Where-Object id -eq 'noobai'
        $script:Wan = $script:Manifest.models | Where-Object id -eq 'wan_high'
    }
    It 'shows an accepted licence with its date or migrated' {
        (Get-LartLicenceNote -Model $script:Noob -Accepted ([pscustomobject]@{ noobai = 'migrated' })).Text | Should -Be 'Licence accepted (migrated)'
        (Get-LartLicenceNote -Model $script:Noob -Accepted ([ordered]@{ noobai = '2026-11-27' })).Text | Should -Be 'Licence accepted (2026-11-27)'
    }
    It 'an accepted licence wins over -AcceptLicenses' {
        (Get-LartLicenceNote -Model $script:Noob -Accepted @{ noobai = 'migrated' } -AcceptIds @('noobai')).Text | Should -Match '^Licence accepted'
    }
    It 'says it will be recorded when the id is passed' {
        (Get-LartLicenceNote -Model $script:Noob -Accepted $null -AcceptIds @('noobai')).Text | Should -Match 'will be recorded as accepted'
    }
    It "otherwise says it needs the user's OK" {
        $n = Get-LartLicenceNote -Model $script:Noob -Accepted ([pscustomobject]@{ wan_high = 'migrated' })
        $n.Text | Should -Match "Needs the user's OK before use: -AcceptLicenses noobai"
        $n.Color | Should -Be 'Yellow'
    }
    It 'is $null for commercial-OK models' {
        Get-LartLicenceNote -Model $script:Wan -Accepted $null | Should -BeNullOrEmpty
    }
}

Describe 'Stop decisions (unsuitable PC)' {
    It 'no NVIDIA driver: exit 3 with the hint' {
        $s = Get-LartDriverStop -HasNvidiaSmi $false
        $s.ExitCode | Should -Be 3
        $s.Message | Should -Be 'No NVIDIA GPU driver found (nvidia-smi is missing).'
        $s.Hint | Should -Match 'needs an NVIDIA graphics card'
        Get-LartDriverStop -HasNvidiaSmi $true | Should -BeNullOrEmpty
    }
    It 'picks the build for the driver''s CUDA version' {
        $b = $script:Manifest.comfyui.builds
        Select-LartComfyBuild -Cuda 13.5 -Builds $b | Should -Be 'cu130'
        Select-LartComfyBuild -Cuda 13.0 -Builds $b | Should -Be 'cu130'
        Select-LartComfyBuild -Cuda 12.9 -Builds $b | Should -Be 'cu126'
        Select-LartComfyBuild -Cuda 12.6 -Builds $b | Should -Be 'cu126'
        Select-LartComfyBuild -Cuda 12.4 -Builds $b | Should -BeNullOrEmpty
    }
    It 'CUDA below the minimum build: exit 3; fine otherwise' {
        $s = Get-LartCudaStop -Cuda 12.4 -Builds $script:Manifest.comfyui.builds
        $s.ExitCode | Should -Be 3
        $s.Message | Should -Be 'The NVIDIA driver is too old (CUDA 12.4). Update it from nvidia.com or the NVIDIA app, then re-run.'
        Get-LartCudaStop -Cuda 12.6 -Builds $script:Manifest.comfyui.builds | Should -BeNullOrEmpty
        Get-LartCudaStop -Cuda 0 -Builds $script:Manifest.comfyui.builds | Should -Not -BeNullOrEmpty  # no CUDA line at all
    }
    It 'a network (UNC) path: exit 4' {
        $s = Get-LartStackLocationStop -FullPath '\\nas\share\ai-art' -DriveType $null
        $s.ExitCode | Should -Be 4
        $s.Message | Should -Be 'The install folder must be on a local drive, not a network path (\\nas\share\ai-art).'
    }
    It 'a mapped network, removable or missing drive: exit 4; a local fixed disk is fine' {
        foreach ($type in @(4, 2, 5, $null)) {
            $s = Get-LartStackLocationStop -FullPath 'Z:\ai-art' -DriveType $type
            $s.ExitCode | Should -Be 4
            $s.Message | Should -Match '^Z: is not a local fixed disk'
        }
        Get-LartStackLocationStop -FullPath 'D:\ai art' -DriveType 3 | Should -BeNullOrEmpty
    }
    It 'too little free disk: exit 4; enough (or exactly enough) is fine' {
        $s = Get-LartFreeSpaceStop -NeedGB 57 -FreeGB 40 -Drive 'D:'
        $s.ExitCode | Should -Be 4
        $s.Message | Should -Be 'Not enough free disk space on D:. Pick another local drive with -StackDir.'
        Get-LartFreeSpaceStop -NeedGB 57 -FreeGB 57 -Drive 'D:' | Should -BeNullOrEmpty
    }
    It 'too little video memory or RAM for any tier: exit 3; picks the highest tier met' {
        $s = Get-LartMemoryStop -VramGB 4 -RamGB 64 -Tiers $script:Manifest.tiers
        $s.ExitCode | Should -Be 3
        $s.Message | Should -Be 'This GPU/RAM (4 GB / 64 GB) is below the minimum for even image generation (6 GB video memory, 16 GB RAM).'
        Get-LartMemoryStop -VramGB 6 -RamGB 16 -Tiers $script:Manifest.tiers | Should -BeNullOrEmpty
        Select-LartTier -VramGB 32 -RamGB 128 -Tiers $script:Manifest.tiers | Should -Be 'full'
        Select-LartTier -VramGB 16 -RamGB 64 -Tiers $script:Manifest.tiers | Should -Be 'offload'
        Select-LartTier -VramGB 16 -RamGB 32 -Tiers $script:Manifest.tiers | Should -Be 'images'  # RAM held it back
    }
    It 'Install-Stack.ps1 uses each decision (static wiring check)' {
        $text = Get-Content (Join-Path $script:Scripts 'Install-Stack.ps1') -Raw
        foreach ($fn in 'Get-LartDriverStop', 'Get-LartStackLocationStop', 'Get-LartCudaStop', 'Get-LartFreeSpaceStop', 'Get-LartMemoryStop') {
            $text | Should -Match ("Stop-LartIf \({0} " -f $fn)
        }
        $text | Should -Not -Match 'exit 3'   # every exit 3 / 4 now comes from a decision function
        $text | Should -Not -Match 'exit 4'
    }
}
Describe 'Get-LartMissingPackages (optional Python packages)' {
    BeforeAll {
        $script:Pkgs = @(
            [pscustomobject]@{ name = 'opencv-python-headless'; version = '5.1.0.95' },
            [pscustomobject]@{ name = 'other-thing'; version = '1.2' }
        )
    }
    It 'returns only the packages that are absent (freeze format)' {
        $r = @(Get-LartMissingPackages -Packages $script:Pkgs -PipList @('numpy==2.1.0', 'opencv-python-headless==5.1.0.95'))
        $r.Count | Should -Be 1
        $r[0].name | Should -Be 'other-thing'
    }
    It 'reads the column format of pip list too, and ignores its header' {
        $list = @('Package                  Version', '------------------------ -----------', 'numpy                    2.1.0', 'opencv-python-headless 5.1.0.95', 'other-thing 1.2')
        @(Get-LartMissingPackages -Packages $script:Pkgs -PipList $list).Count | Should -Be 0
    }
    It 'matches names the way pip does (case, - _ .)' {
        @(Get-LartMissingPackages -Packages $script:Pkgs -PipList @('Opencv_Python.Headless==5.1.0.95', 'Other_Thing==1.2')).Count | Should -Be 0
    }
    It 'counts a different version as missing, because the pin is exact' {
        $r = @(Get-LartMissingPackages -Packages $script:Pkgs -PipList @('opencv-python-headless==4.9.0.80', 'other-thing==1.2'))
        $r.Count | Should -Be 1
        $r[0].name | Should -Be 'opencv-python-headless'
    }
    It 'everything is missing when there is no pip list (no install yet)' {
        @(Get-LartMissingPackages -Packages $script:Pkgs -PipList @()).Count | Should -Be 2
        @(Get-LartMissingPackages -Packages $script:Pkgs).Count | Should -Be 2
    }
    It 'no packages in the manifest: nothing missing' {
        @(Get-LartMissingPackages -Packages @() -PipList @('numpy==2.1.0')).Count | Should -Be 0
        @(Get-LartMissingPackages -Packages $null -PipList @()).Count | Should -Be 0
    }
    It 'the real manifest lists opencv-python-headless' {
        $r = @(Get-LartMissingPackages -Packages $script:Manifest.python_packages -PipList @())
        $r[0].name | Should -Be 'opencv-python-headless'
    }
}

Describe 'Install-Stack.ps1 wires the Python packages (static check)' {
    It 'plans them and installs with --no-deps as a warning, not an abort' {
        $text = Get-Content (Join-Path $script:Scripts 'Install-Stack.ps1') -Raw
        $text | Should -Match 'Get-LartMissingPackages'
        $text | Should -Match 'Python packages'
        $text | Should -Match '--no-deps'
        $text | Should -Match 'loop-repick'
    }
}

Describe 'Install-Stack.ps1 pip calls' {
    It 'every pip call passes --disable-pip-version-check (no "new release of pip" notice in the install log)' {
        # Static check: the real -Install path can't be run in a test.
        $calls = @(Get-Content (Join-Path $script:Scripts 'Install-Stack.ps1') | Where-Object { $_ -match '-m pip ' })
        $calls.Count | Should -BeGreaterThan 1
        foreach ($c in $calls) { $c | Should -Match '-m pip --disable-pip-version-check ' }
    }
}


Describe 'Get-LartKnownGroups' {
    It 'lists the model groups and the tool groups (training) once each' {
        $r = @(Get-LartKnownGroups -Manifest $script:Manifest)
        $r | Should -Contain 'images'
        $r | Should -Contain 'training'
        ($r | Group-Object | Where-Object Count -gt 1).Count | Should -Be 0
    }
    It 'a manifest without tools has only the model groups' {
        $m = [pscustomobject]@{ models = @([pscustomobject]@{ group = 'g' }) }
        @(Get-LartKnownGroups -Manifest $m) -join '|' | Should -Be 'g'
    }
}

Describe 'Get-LartTrainingPaths' {
    It 'puts the trainer under <stack>\training, with its Python inside sd-scripts\env' {
        $p = Get-LartTrainingPaths -StackDir 'D:\ai-art'
        $p.Root | Should -Be 'D:\ai-art\training'
        $p.SdScripts | Should -Be 'D:\ai-art\training\sd-scripts'
        $p.EnvDir | Should -Be 'D:\ai-art\training\sd-scripts\env'
        $p.EnvPython | Should -Be 'D:\ai-art\training\sd-scripts\env\python.exe'
        $p.TokenizerCache | Should -Be 'D:\ai-art\training\tokenizer_cache'
        $p.MicromambaExe | Should -Be 'D:\ai-art\training\micromamba\micromamba.exe'
    }
    It 'never points into ComfyUI''s embedded Python' {
        $p = Get-LartTrainingPaths -StackDir 'D:\ai-art'
        ($p.PSObject.Properties.Value -join '|') | Should -Not -Match 'python_embeded'
    }
}

Describe 'Get-LartTrainingPlan' {
    It 'lists the three tools with source, size and licence' {
        $plan = Get-LartTrainingPlan -Manifest $script:Manifest
        @($plan.Tools).Count | Should -Be 3
        (@($plan.Tools) | ForEach-Object Id) -join '|' | Should -Be 'micromamba|sd_scripts|trainer_python'
        foreach ($t in $plan.Tools) {
            $t.Bytes | Should -BeGreaterThan 0
            $t.Source | Should -Match '^https://|conda-forge'
            $t.Licence | Should -Not -BeNullOrEmpty
        }
        $text = $plan.Lines -join "`n"
        $text | Should -Match 'micromamba'
        $text | Should -Match 'sd-scripts'
        $text | Should -Match 'Apache-2.0'
        $text | Should -Match 'github.com/kohya-ss/sd-scripts'
        $text | Should -Match '11\.7 MB|12 MB'    # the micromamba download, in MB
    }
    It 'states about 7 GB on disk when nothing is installed' {
        $plan = Get-LartTrainingPlan -Manifest $script:Manifest
        $plan.DiskText | Should -Be 'about 7 GB'
        ($plan.Lines -join "`n") | Should -Match 'about 7 GB on disk'
        $plan.TotalBytes | Should -BeGreaterThan 6.5e9
    }
    It 'tools already present are kept and left out of the total' {
        $plan = Get-LartTrainingPlan -Manifest $script:Manifest -PresentIds @('sd_scripts', 'trainer_python')
        $plan.TotalBytes | Should -BeLessThan 1e8
        (@($plan.Tools) | Where-Object Present | ForEach-Object Id) -join '|' | Should -Be 'sd_scripts|trainer_python'
        ($plan.Lines -join "`n") | Should -Match 'present, kept'
    }
    It 'everything present: nothing to install' {
        $plan = Get-LartTrainingPlan -Manifest $script:Manifest -PresentIds @('micromamba', 'sd_scripts', 'trainer_python')
        $plan.TotalBytes | Should -Be 0
        ($plan.Lines -join "`n") | Should -Match 'already installed'
    }
    It 'a manifest without tools gives an empty plan' {
        $plan = Get-LartTrainingPlan -Manifest ([pscustomobject]@{ models = @() })
        @($plan.Tools).Count | Should -Be 0
        $plan.TotalBytes | Should -Be 0
    }
}

Describe 'Get-LartTrainerPipSteps' {
    BeforeAll { $script:PyTool = @($script:Manifest.tools | Where-Object id -eq 'trainer_python')[0] }
    It 'installs torch and torchvision from the cu128 index, pinned' {
        $steps = @(Get-LartTrainerPipSteps -Tool $script:PyTool)
        $torch = @($steps | Where-Object { $_.Args -contains 'torch==2.11.0+cu128' })
        $torch.Count | Should -Be 1
        $torch[0].Args | Should -Contain 'torchvision==0.26.0+cu128'
        $i = [array]::IndexOf($torch[0].Args, '--index-url')
        $torch[0].Args[$i + 1] | Should -Be 'https://download.pytorch.org/whl/cu128'
        $torch[0].Args[0] | Should -Be 'install'
    }
    It 'installs the other pins from PyPI (no extra index)' {
        $steps = @(Get-LartTrainerPipSteps -Tool $script:PyTool)
        $rest = @($steps | Where-Object { $_.Args -contains 'transformers==5.17.0' })
        $rest.Count | Should -Be 1
        foreach ($p in 'diffusers==0.40.0', 'accelerate==1.15.0', 'bitsandbytes==0.50.2') { $rest[0].Args | Should -Contain $p }
        $rest[0].Args | Should -Not -Contain '--index-url'
    }
    It 'torch comes first, so its CUDA build wins over a PyPI one' {
        $steps = @(Get-LartTrainerPipSteps -Tool $script:PyTool)
        $steps[0].Args | Should -Contain 'torch==2.11.0+cu128'
    }
    It 'only the missing packages get a step' {
        $missing = @($script:PyTool.packages | Where-Object name -eq 'accelerate')
        $steps = @(Get-LartTrainerPipSteps -Tool $script:PyTool -Packages $missing)
        $steps.Count | Should -Be 1
        $steps[0].Args | Should -Contain 'accelerate==1.15.0'
        $steps[0].Args | Should -Not -Contain 'torch==2.11.0+cu128'
    }
    It 'nothing missing: no steps' {
        @(Get-LartTrainerPipSteps -Tool $script:PyTool -Packages @()).Count | Should -Be 0
    }
    It 'Get-LartMissingPackages sees local versions such as +cu128' {
        $r = @(Get-LartMissingPackages -Packages $script:PyTool.packages -PipList @('torch==2.11.0+cu128', 'torchvision==0.26.0+cu128', 'transformers==5.17.0'))
        (@($r | ForEach-Object name) | Sort-Object) -join '|' | Should -Be 'accelerate|bitsandbytes|diffusers'
        $r2 = @(Get-LartMissingPackages -Packages $script:PyTool.packages -PipList @('torch==2.11.0'))
        $r2.Count | Should -Be 6
    }
}

Describe 'Test-LartSha256' {
    It 'true for a matching file (case-insensitive), false otherwise' {
        $f = Join-Path $script:Root 'hash me.bin'
        [IO.File]::WriteAllBytes($f, [byte[]](1, 2, 3, 4))
        $h = (Get-FileHash $f -Algorithm SHA256).Hash
        Test-LartSha256 -Path $f -Expected $h.ToLowerInvariant() | Should -BeTrue
        Test-LartSha256 -Path $f -Expected ('0' * 64) | Should -BeFalse
    }
    It 'false for a missing file' {
        Test-LartSha256 -Path (Join-Path $script:Root 'nope.bin') -Expected ('0' * 64) | Should -BeFalse
    }
}

Describe 'The training tier (memory limits)' {
    It 'is an estimate with 12 GB video memory and 32 GB RAM' {
        $t = $script:Manifest.tiers.training
        $t.min_vram_gb | Should -Be 12
        $t.min_ram_gb | Should -Be 32
        $t.estimate | Should -BeTrue
    }
    It 'warns for a PC below it, through the same shortfall check as image3d' {
        $r = @(Get-LartGroupShortfalls -Groups @('training') -Tiers $script:Manifest.tiers -VramGB 8 -RamGB 16)
        $r.Count | Should -Be 2
        $r[0].Group | Should -Be 'training'
        @(Get-LartGroupShortfalls -Groups @('training') -Tiers $script:Manifest.tiers -VramGB 12 -RamGB 32).Count | Should -Be 0
    }
    It 'does not change which of full / offload / images a PC gets' {
        Select-LartTier -VramGB 32 -RamGB 64 -Tiers $script:Manifest.tiers | Should -Be 'full'
        Select-LartTier -VramGB 12 -RamGB 32 -Tiers $script:Manifest.tiers | Should -Be 'images'
    }
}

Describe 'Install-Stack.ps1 wires the training group (static check)' {
    BeforeAll { $script:Text = Get-Content (Join-Path $script:Scripts 'Install-Stack.ps1') -Raw }
    It 'plans it, hash-checks micromamba and verifies the sd-scripts commit' {
        $script:Text | Should -Match 'Get-LartTrainingPlan'
        $script:Text | Should -Match 'Test-LartSha256'
        $script:Text | Should -Match 'rev-parse HEAD'
        $script:Text | Should -Match 'Get-LartTrainerPipSteps'
    }
    It 'builds the tokenizer cache from ComfyUI''s own copy and runs the trainer checks' {
        $script:Text | Should -Match 'sd1_tokenizer'
        $script:Text | Should -Match 'build_tokenizer_cache'
        $script:Text | Should -Match 'cli_check'
    }
    It 'accepts the training group name and keeps it away from fetch_models.py' {
        $script:Text | Should -Match 'Get-LartKnownGroups'
        $script:Text | Should -Match 'fetchGroups'
    }
    It 'runs the trainer''s pip with the trainer environment''s Python, never ComfyUI''s ($py)' {
        $calls = @($script:Text -split "`n" | Where-Object { $_ -match 'pip --disable-pip-version-check' -and $_ -match 'Get-LartTrainerPipSteps|\$step|requirements\.txt' })
        $calls.Count | Should -BeGreaterThan 0
        foreach ($c in $calls) { $c | Should -Not -Match '& \$py ' }
    }
}


Describe 'Test-LartRequirementsNeeded (pip install -r requirements.txt writes into sd-scripts)' {
    It 'a fully matching install needs nothing: no writes inside sd-scripts' {
        Test-LartRequirementsNeeded -PinsInstalled $false -CommitChanged $false -EditablePresent $true | Should -BeFalse
    }
    It 'runs when the pins step installed something' {
        Test-LartRequirementsNeeded -PinsInstalled $true -CommitChanged $false -EditablePresent $true | Should -BeTrue
    }
    It 'runs when the checkout moved to another commit' {
        Test-LartRequirementsNeeded -PinsInstalled $false -CommitChanged $true -EditablePresent $true | Should -BeTrue
    }
    It 'runs when the editable package (library.egg-info) is missing' {
        Test-LartRequirementsNeeded -PinsInstalled $false -CommitChanged $false -EditablePresent $false | Should -BeTrue
    }
}

Describe 'Install-Stack.ps1 python -c snippets survive Windows PowerShell 5.1' {
    BeforeAll {
        $script:Text = Get-Content (Join-Path $script:Scripts 'Install-Stack.ps1') -Raw
        $script:Snippets = @([regex]::Matches($script:Text, '(?m)^\s*\$(\w+Code) = ''(.*)''\s*$') | ForEach-Object { [pscustomobject]@{ Name = $_.Groups[1].Value; Code = $_.Groups[2].Value } })
    }
    It 'finds the three snippets' {
        ($script:Snippets | ForEach-Object Name) -join '|' | Should -Be 'okCode|buildCode|checkCode'
    }
    It 'none contains a double quote (5.1 drops embedded double quotes in native arguments)' {
        foreach ($s in $script:Snippets) { $s.Code | Should -Not -Match '"' }
    }
    It 'the cache check snippet really runs through a native call, exit 0 for a full cache and 1 for a 2-token one' {
        $py = if (Test-Path $script:Python) { $script:Python } else { (Get-Command python -ErrorAction SilentlyContinue).Source }
        if (-not $py) { Set-ItResult -Skipped -Because 'no python on PATH'; return }
        $stack = Join-Path $script:Root 'snip stack'
        $cache = Join-Path $stack 'training\tokenizer_cache'
        $names = 'openai_clip-vit-large-patch14', 'laion_CLIP-ViT-bigG-14-laion2B-39B-b160k'
        $ok = ($script:Snippets | Where-Object Name -eq 'okCode').Code
        foreach ($n in $names) {
            New-Item -ItemType Directory -Force (Join-Path $cache $n) | Out-Null
            $vocab = (0..49407 | ForEach-Object { '"t' + $_ + '":' + $_ }) -join ','
            [IO.File]::WriteAllText((Join-Path $cache "$n\tokenizer.json"), '{"model":{"vocab":{' + $vocab + '}}}')
        }
        & $py -I -c $ok $script:Scripts $stack
        $LASTEXITCODE | Should -Be 0
        [IO.File]::WriteAllText((Join-Path $cache "$($names[0])\tokenizer.json"), '{"model":{"vocab":{"a":0,"b":1}}}')
        & $py -I -c $ok $script:Scripts $stack
        $LASTEXITCODE | Should -Be 1
    }
}

BeforeAll {
    . (Join-Path $PSScriptRoot '..\..\skills\local-ai-art\scripts\Profile.ps1')
    $script:Root = Join-Path ([IO.Path]::GetTempPath()) ("lart pester " + [guid]::NewGuid())
    New-Item -ItemType Directory -Path $script:Root | Out-Null
    $script:SavedHome = $env:LOCAL_ART_STUDIO_HOME   # restored afterwards, not cleared
}
AfterAll {
    Remove-Item -Recurse -Force $script:Root -ErrorAction SilentlyContinue
    $env:LOCAL_ART_STUDIO_HOME = $script:SavedHome
}
Describe 'Get-LartProfile' {
    BeforeEach {
        $script:Lh = Join-Path $script:Root ([guid]::NewGuid())
        New-Item -ItemType Directory -Path $script:Lh | Out-Null
        $env:LOCAL_ART_STUDIO_HOME = $script:Lh
        $script:Skill = Join-Path $script:Root ("skill " + [guid]::NewGuid())
        New-Item -ItemType Directory -Path $script:Skill | Out-Null
    }
    It 'returns $null with no files' {
        Get-LartProfile -Skill 'demo' -LegacyConfig (Join-Path $script:Skill 'config.json') | Should -BeNullOrEmpty
    }
    It 'reads a profile with a BOM' {
        $json = '{"stack_dir":"X:/a b","port":9000}'
        [IO.File]::WriteAllText((Join-Path $script:Lh 'demo.json'), $json, (New-Object Text.UTF8Encoding $true))
        $p = Get-LartProfile -Skill 'demo'
        $p.stack_dir | Should -Be 'X:/a b'
        $p.port | Should -Be 9000
    }
    It 'prefers the profile over the legacy file' {
        Set-Content (Join-Path $script:Lh 'demo.json') '{"stack_dir":"profile"}'
        $legacy = Join-Path $script:Skill 'config.json'
        Set-Content $legacy '{"stack_dir":"legacy"}'
        (Get-LartProfile -Skill 'demo' -LegacyConfig $legacy).stack_dir | Should -Be 'profile'
    }
    It 'falls back to the legacy file (BOM tolerated)' {
        $legacy = Join-Path $script:Skill 'config.json'
        [IO.File]::WriteAllText($legacy, '{"stack_dir":"legacy"}', (New-Object Text.UTF8Encoding $true))
        (Get-LartProfile -Skill 'demo' -LegacyConfig $legacy).stack_dir | Should -Be 'legacy'
    }
    It 'works with a home path containing a space' {
        $script:Lh | Should -Match ' '
        Set-Content (Join-Path $script:Lh 'demo.json') '{"stack_dir":"ok"}'
        (Get-LartProfile -Skill 'demo').stack_dir | Should -Be 'ok'
    }
}

Describe 'Save-LartProfile' {
    BeforeEach {
        $script:Lh = Join-Path $script:Root ("save home " + [guid]::NewGuid())
        $env:LOCAL_ART_STUDIO_HOME = $script:Lh   # does not exist yet: Save-LartProfile creates it
    }
    It 'writes UTF-8 without a BOM and round-trips' {
        $data = [ordered]@{
            stack_dir         = 'C:\Users\First Last\ai art'
            port              = 8188
            video_area        = 518400
            gpu               = 'NVIDIA GeForce RTX 4090'
            licenses_accepted = @{ noobai = '2026-11-27' }
            launch_args       = @('--lowvram')
            note              = 'caf' + [char]0xE9
        }
        $path = Save-LartProfile -Skill 'demo' -Data $data
        $path | Should -Be (Join-Path $script:Lh 'demo.json')
        $bytes = [IO.File]::ReadAllBytes($path)
        ($bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) | Should -BeFalse
        $p = Get-LartProfile -Skill 'demo'
        $p.stack_dir | Should -Be 'C:\Users\First Last\ai art'
        $p.port | Should -Be 8188
        $p.video_area | Should -Be 518400
        $p.licenses_accepted.noobai | Should -Be '2026-11-27'
        @($p.launch_args) | Should -Be @('--lowvram')
        $p.note | Should -Be ('caf' + [char]0xE9)
        # and Python's strict json reader (no BOM allowed) agrees
        $text = [IO.File]::ReadAllText($path, (New-Object Text.UTF8Encoding $false))
        $text.StartsWith('{') | Should -BeTrue
    }
    It 'replaces an existing profile atomically and leaves no temp files' {
        Save-LartProfile -Skill 'demo' -Data @{ a = 1 } | Out-Null
        Save-LartProfile -Skill 'demo' -Data @{ a = 2 } | Out-Null
        (Get-LartProfile -Skill 'demo').a | Should -Be 2
        @(Get-ChildItem -LiteralPath $script:Lh -Filter '*.tmp').Count | Should -Be 0
    }
    It 'accepts a PSCustomObject (a profile read back) as data' {
        Save-LartProfile -Skill 'demo' -Data ([pscustomobject]@{ stack_dir = 'X:/a b'; licenses_accepted = [pscustomobject]@{} }) | Out-Null
        $p = Get-LartProfile -Skill 'demo'
        $p.stack_dir | Should -Be 'X:/a b'
        $raw = [IO.File]::ReadAllText((Join-Path $script:Lh 'demo.json'))
        $raw | Should -Match '"licenses_accepted":\s*\{\s*\}'
    }
}

Describe 'Get-LartLegacyConfig (upgrading from the zip)' {
    BeforeEach {
        $script:UserHome = Join-Path $script:Root ("user home " + [guid]::NewGuid())
        $script:OldDir = Join-Path $script:UserHome '.claude\skills\local-ai-art'
        New-Item -ItemType Directory -Force $script:OldDir | Out-Null
        $script:Plugin = Join-Path $script:Root ("plugin cache " + [guid]::NewGuid() + '\skills\local-ai-art')
        New-Item -ItemType Directory -Force $script:Plugin | Out-Null
    }
    It "prefers this skill's own config.json" {
        Set-Content (Join-Path $script:OldDir 'config.json') '{"stack_dir":"old zip"}'
        Set-Content (Join-Path $script:Plugin 'config.json') '{"stack_dir":"own"}'
        Get-LartLegacyConfig -SkillDir $script:Plugin -UserHome $script:UserHome | Should -Be (Join-Path $script:Plugin 'config.json')
    }
    It 'falls back to the old zip folder in ~\.claude\skills when this skill has none' {
        Set-Content (Join-Path $script:OldDir 'config.json') '{"stack_dir":"old zip"}'
        $legacy = Get-LartLegacyConfig -SkillDir $script:Plugin -UserHome $script:UserHome
        $legacy | Should -Be (Join-Path $script:OldDir 'config.json')
        # and Get-LartProfile reads it when there is no profile yet
        $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root ("empty home " + [guid]::NewGuid())
        (Get-LartProfile -Skill 'local-ai-art' -LegacyConfig $legacy).stack_dir | Should -Be 'old zip'
    }
    It 'is $null when this skill is the old folder itself, or nothing exists' {
        Get-LartLegacyConfig -SkillDir $script:OldDir -UserHome $script:UserHome | Should -BeNullOrEmpty
        Get-LartLegacyConfig -SkillDir $script:Plugin -UserHome $script:UserHome | Should -BeNullOrEmpty
    }
}

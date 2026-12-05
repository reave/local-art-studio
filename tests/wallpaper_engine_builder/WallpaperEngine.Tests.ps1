# Pester tests for scripts/WallpaperEngine.ps1 (discovery, profile, budget verdict, backup root) and the
# scripts that use it. Everything runs against throwaway folders under the temp directory: the registry
# readers are injected, WALLPAPER_ENGINE_DIR and LOCAL_ART_STUDIO_HOME point at temp folders (restored
# afterwards), and nothing here can reach the real Wallpaper Engine or the real profile.
#   pwsh -NoProfile -c "Invoke-Pester -Path tests/wallpaper_engine_builder -Output Detailed"
if ($PSVersionTable.PSVersion.Major -lt 7) {
    # The scripts are PowerShell 7 only (#Requires -Version 7.0), so under Windows PowerShell 5.1 skip, don't fail.
    Describe 'wallpaper-engine-builder scripts (PowerShell 7 only)' { It 'run under pwsh 7' -Skip { } }
    return
}
BeforeAll {
    # Saved first, so AfterAll restores them even when setup fails part-way.
    $script:SavedWe = $env:WALLPAPER_ENGINE_DIR
    $script:SavedHome = $env:LOCAL_ART_STUDIO_HOME
    $script:Scripts = Join-Path $PSScriptRoot '..\..\skills\wallpaper-engine-builder\scripts'
    . (Join-Path $script:Scripts 'WallpaperEngine.ps1')
    $script:TempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\') + '\'
    function Assert-UnderTemp([string] $Path) {
        # Fail closed: every folder a test writes to must be a throwaway one under the temp directory.
        $full = [IO.Path]::GetFullPath($Path)
        if (-not $full.StartsWith($script:TempRoot, [StringComparison]::OrdinalIgnoreCase)) { throw "Test safety: $full is not under $($script:TempRoot)" }
    }
    $script:Root = Join-Path $script:TempRoot ("we helper test " + [guid]::NewGuid().ToString('N').Substring(0, 8))
    Assert-UnderTemp $script:Root
    New-Item -ItemType Directory -Path $script:Root | Out-Null
    $env:WALLPAPER_ENGINE_DIR = $null
    $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root 'no profile home'

    function New-FakeWe([string] $Dir) {
        New-Item -ItemType Directory -Force -Path (Join-Path $Dir 'projects\myprojects') | Out-Null
        [IO.File]::WriteAllBytes((Join-Path $Dir 'wallpaper64.exe'), [byte[]]@())
        [IO.Path]::GetFullPath($Dir)
    }
    $script:None = { @() }
}
AfterAll {
    $env:WALLPAPER_ENGINE_DIR = $script:SavedWe
    $env:LOCAL_ART_STUDIO_HOME = $script:SavedHome
    if ($script:Root) { Remove-Item -LiteralPath $script:Root -Recurse -Force -ErrorAction SilentlyContinue }
}

Describe 'the scripts parse' {
    It '<_> has no syntax errors' -ForEach @('WallpaperEngine.ps1', 'Get-WallpaperHostInfo.ps1', 'Install-Wallpaper.ps1', 'Test-InstalledWallpaper.ps1',
                                            'Measure-WallpaperGpuMemory.ps1', 'Install-Guarded.ps1', 'Restore-Wallpaper.ps1') {
        $errors = $null
        [Management.Automation.Language.Parser]::ParseFile((Join-Path $script:Scripts $_), [ref] $null, [ref] $errors) | Out-Null
        @($errors).Count | Should -Be 0 -Because ($errors | Out-String)
    }
    It 'dot-sourcing WallpaperEngine.ps1 does nothing but define functions' {
        $out = & { . (Join-Path $script:Scripts 'WallpaperEngine.ps1') }
        $out | Should -BeNullOrEmpty
        Get-Command Find-WallpaperEngineDir, Get-WeProjectsRoot, Get-WebProfile, Save-WebProfile, Update-WebProfile -ErrorAction Stop | Should -HaveCount 5
    }
}

Describe 'Find-WallpaperEngineDir' {
    BeforeEach {
        $env:WALLPAPER_ENGINE_DIR = $null
        $script:Case = Join-Path $script:Root ([guid]::NewGuid().ToString('N').Substring(0, 8))
    }
    AfterEach { $env:WALLPAPER_ENGINE_DIR = $null }

    It 'the parameter wins over the environment variable and the registry' {
        $a = New-FakeWe (Join-Path $script:Case 'param we'); $b = New-FakeWe (Join-Path $script:Case 'env we'); $c = New-FakeWe (Join-Path $script:Case 'uninstall we')
        $env:WALLPAPER_ENGINE_DIR = $b
        Find-WallpaperEngineDir -WallpaperEngineDir $a -UninstallReader { $c }.GetNewClosure() -SteamRootReader $script:None | Should -Be $a
    }
    It 'uses WALLPAPER_ENGINE_DIR when no parameter is given' {
        $b = New-FakeWe (Join-Path $script:Case 'env we'); $c = New-FakeWe (Join-Path $script:Case 'uninstall we')
        $env:WALLPAPER_ENGINE_DIR = $b
        Find-WallpaperEngineDir -UninstallReader { $c }.GetNewClosure() -SteamRootReader $script:None | Should -Be $b
    }
    It 'finds it through the Steam uninstall entry alone' {
        $c = New-FakeWe (Join-Path $script:Case 'uninstall we')
        Find-WallpaperEngineDir -UninstallReader { $null; $c }.GetNewClosure() -SteamRootReader $script:None | Should -Be $c
    }
    It 'finds it in a second Steam library under a path with spaces (Steam path with forward slashes)' {
        $steam = Join-Path $script:Case 'Program Files\Steam'
        $lib1 = Join-Path $script:Case 'Games one'
        $lib2 = Join-Path $script:Case 'Second Library\Steam Games'
        New-Item -ItemType Directory -Force -Path (Join-Path $steam 'steamapps'), $lib1 | Out-Null
        $we = New-FakeWe (Join-Path $lib2 'steamapps\common\wallpaper_engine')
        $vdf = "`"libraryfolders`"`n{`n`t`"0`"`n`t{`n`t`t`"path`"`t`t`"$($lib1.Replace('\', '\\'))`"`n`t}`n`t`"1`"`n`t{`n`t`t`"path`"`t`t`"$($lib2.Replace('\', '\\'))`"`n`t}`n}`n"
        Set-Content -LiteralPath (Join-Path $steam 'steamapps\libraryfolders.vdf') -Value $vdf
        $stale = Join-Path $script:Case 'uninstalled long ago'
        $found = Find-WallpaperEngineDir -UninstallReader { $stale }.GetNewClosure() -SteamRootReader { $steam.Replace('\', '/') }.GetNewClosure()
        $found | Should -Be $we
        $found | Should -Match ' '
    }
    It 'throws the documented message when nothing matches' {
        { Find-WallpaperEngineDir -UninstallReader { Join-Path $script:Case 'nope' } -SteamRootReader $script:None } |
            Should -Throw -ExpectedMessage 'Wallpaper Engine is not installed, or not found. Pass -WallpaperEngineDir or set WALLPAPER_ENGINE_DIR.'
    }
    It 'a -WallpaperEngineDir without wallpaper64.exe fails closed instead of falling through' {
        $c = New-FakeWe (Join-Path $script:Case 'uninstall we')
        $empty = Join-Path $script:Case 'empty'; New-Item -ItemType Directory -Force -Path $empty | Out-Null
        { Find-WallpaperEngineDir -WallpaperEngineDir $empty -UninstallReader { $c }.GetNewClosure() -SteamRootReader $script:None } | Should -Throw '*-WallpaperEngineDir*'
    }
    It 'a WALLPAPER_ENGINE_DIR without wallpaper64.exe fails closed instead of falling through' {
        $c = New-FakeWe (Join-Path $script:Case 'uninstall we')
        $env:WALLPAPER_ENGINE_DIR = Join-Path $script:Case 'missing'
        { Find-WallpaperEngineDir -UninstallReader { $c }.GetNewClosure() -SteamRootReader $script:None } | Should -Throw '*WALLPAPER_ENGINE_DIR*'
    }
    It 'Get-WeProjectsRoot is projects\myprojects under the install' {
        $a = New-FakeWe (Join-Path $script:Case 'param we')
        Get-WeProjectsRoot -WallpaperEngineDir $a | Should -Be (Join-Path $a 'projects\myprojects')
    }
}

Describe 'Get-WebProfile and Save-WebProfile' {
    BeforeEach { $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root ("profile home " + [guid]::NewGuid().ToString('N').Substring(0, 8)) }
    AfterEach { $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root 'no profile home' }

    It 'returns $null when there is no profile' {
        Get-WebProfile | Should -BeNullOrEmpty
    }
    It 'round-trips, writes UTF-8 without a BOM and creates the folder' {
        $path = Save-WebProfile -Data ([ordered]@{ vram_cap_mb = 900; install_ignore = @('helper.json'); backup_root = 'C:\Some Where\installs'; note = 'caf' + [char]0xE9 })
        $path | Should -Be (Join-Path $env:LOCAL_ART_STUDIO_HOME 'wallpaper-engine-builder.json')
        $bytes = [IO.File]::ReadAllBytes($path)
        ($bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) | Should -BeFalse
        $p = Get-WebProfile
        $p.vram_cap_mb | Should -Be 900
        @($p.install_ignore) | Should -Be @('helper.json')
        $p.backup_root | Should -Be 'C:\Some Where\installs'
        $p.note | Should -Be ('caf' + [char]0xE9)
    }
    It 'replaces an existing profile and leaves no temp files' {
        Save-WebProfile -Data @{ vram_cap_mb = 1 } | Out-Null
        Save-WebProfile -Data ([pscustomobject]@{ vram_cap_mb = 2 }) | Out-Null
        (Get-WebProfile).vram_cap_mb | Should -Be 2
        @(Get-ChildItem -LiteralPath $env:LOCAL_ART_STUDIO_HOME).Name | Should -Be @('wallpaper-engine-builder.json')
    }
    It 'reads a profile written with a BOM' {
        New-Item -ItemType Directory -Force -Path $env:LOCAL_ART_STUDIO_HOME | Out-Null
        [IO.File]::WriteAllText((Join-Path $env:LOCAL_ART_STUDIO_HOME 'wallpaper-engine-builder.json'), '{"vram_cap_mb":750}', (New-Object Text.UTF8Encoding $true))
        (Get-WebProfile).vram_cap_mb | Should -Be 750
    }
    It 'names the file when the profile is not valid JSON' {
        New-Item -ItemType Directory -Force -Path $env:LOCAL_ART_STUDIO_HOME | Out-Null
        Set-Content -LiteralPath (Join-Path $env:LOCAL_ART_STUDIO_HOME 'wallpaper-engine-builder.json') -Value '{ not json'
        { Get-WebProfile } | Should -Throw '*wallpaper-engine-builder.json*'
    }
}

Describe 'Update-WebProfile (one key at a time, the rest kept)' {
    BeforeEach { $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root ("update home " + [guid]::NewGuid().ToString('N').Substring(0, 8)) }
    AfterEach { $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root 'no profile home' }

    It 'changes one key and keeps every other key, rules and backup_root included' {
        Save-WebProfile -Data ([ordered]@{
            vram_cap_mb = 600; rules = @('ask before installing'); install_ignore = @('helper.json')
            wallpapers = @([ordered]@{ name = 'wp'; repo = 'C:\Some Where\wp'; installed_build = $null })
            backup_root = 'C:\Some Where\installs'; span = [ordered]@{ width = 100; height = 50; screens = @(); dpr = 1 }
        }) | Out-Null
        $path = Update-WebProfile -Set @{ vram_cap_mb = 900 }
        $path | Should -Be (Get-WebProfilePath)
        $p = Get-WebProfile
        $p.vram_cap_mb | Should -Be 900
        @($p.rules) | Should -Be @('ask before installing')
        @($p.install_ignore) | Should -Be @('helper.json')
        $p.backup_root | Should -Be 'C:\Some Where\installs'
        $p.wallpapers[0].name | Should -Be 'wp'
        $p.span.width | Should -Be 100
    }
    It 'adds a key the profile did not have' {
        Save-WebProfile -Data @{ rules = @('one') } | Out-Null
        Update-WebProfile -Set @{ harness_cap_mb = 450 } | Out-Null
        $p = Get-WebProfile
        $p.harness_cap_mb | Should -Be 450
        @($p.rules) | Should -Be @('one')
    }
    It 'creates the profile when there is no file' {
        Test-Path -LiteralPath (Get-WebProfilePath) | Should -BeFalse
        Update-WebProfile -Set @{ backup_root = 'C:\Backups' } | Out-Null
        (Get-WebProfile).backup_root | Should -Be 'C:\Backups'
    }
    It 'reads a BOM profile and writes it back without a BOM, leaving no temp file' {
        New-Item -ItemType Directory -Force -Path $env:LOCAL_ART_STUDIO_HOME | Out-Null
        [IO.File]::WriteAllText((Get-WebProfilePath), '{"rules":["keep me"],"vram_cap_mb":1}', (New-Object Text.UTF8Encoding $true))
        Update-WebProfile -Set @{ vram_cap_mb = 2 } | Out-Null
        $bytes = [IO.File]::ReadAllBytes((Get-WebProfilePath))
        ($bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) | Should -BeFalse
        $p = Get-WebProfile
        $p.vram_cap_mb | Should -Be 2
        @($p.rules) | Should -Be @('keep me')
        @(Get-ChildItem -LiteralPath $env:LOCAL_ART_STUDIO_HOME).Name | Should -Be @('wallpaper-engine-builder.json')
    }
    It 'a $null value is written as null (not dropped)' {
        Save-WebProfile -Data @{ vram_cap_mb = 600; rules = @('r') } | Out-Null
        Update-WebProfile -Set @{ vram_cap_mb = $null } | Out-Null
        $text = Get-Content -LiteralPath (Get-WebProfilePath) -Raw
        $text | Should -Match '"vram_cap_mb":\s*null'
        @((Get-WebProfile).rules) | Should -Be @('r')
    }
    It "Measure's no-budget note points at Update-WebProfile" {
        (Get-WeGpuBudgetVerdict -WebPeakMB 1).budgetNote | Should -Match 'Update-WebProfile -Set @\{ ?vram_cap_mb'
    }
}

Describe 'Get-WeGpuBudgetVerdict (the Measure-WallpaperGpuMemory decision, no GPU counters)' {
    BeforeEach { $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root ("budget home " + [guid]::NewGuid().ToString('N').Substring(0, 8)) }
    AfterEach { $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root 'no profile home' }

    It 'gives no verdict and says how to set the cap with no profile and no -BudgetMB' {
        $v = Get-WeGpuBudgetVerdict -WebPeakMB 500
        $v.Contains('withinBudget') | Should -BeFalse
        $v.Contains('budgetMB') | Should -BeFalse
        $v.budgetNote | Should -Match '-BudgetMB'
        $v.budgetNote | Should -Match 'vram_cap_mb'
    }
    It 'gives no verdict when the profile exists without vram_cap_mb' {
        Save-WebProfile -Data @{ install_ignore = @() } | Out-Null
        (Get-WeGpuBudgetVerdict -WebPeakMB 500).Contains('withinBudget') | Should -BeFalse
    }
    It 'gives no verdict for a null vram_cap_mb (profile.example.json used as the profile)' {
        New-Item -ItemType Directory -Force -Path $env:LOCAL_ART_STUDIO_HOME | Out-Null
        $example = Join-Path $script:Scripts '..\profile.example.json'
        Copy-Item -LiteralPath $example -Destination (Join-Path $env:LOCAL_ART_STUDIO_HOME 'wallpaper-engine-builder.json')
        $p = Get-WebProfile
        $p.vram_cap_mb | Should -BeNullOrEmpty
        $v = Get-WeGpuBudgetVerdict -WebPeakMB 500
        $v.Contains('withinBudget') | Should -BeFalse
        $v.budgetNote | Should -Match 'vram_cap_mb'
        @(Get-WeInstallIgnore) | Should -Be @('runtime-file.txt')
    }
    It "uses the profile's vram_cap_mb" {
        Save-WebProfile -Data @{ vram_cap_mb = 600 } | Out-Null
        $v = Get-WeGpuBudgetVerdict -WebPeakMB 500
        $v.budgetMB | Should -Be 600
        $v.withinBudget | Should -BeTrue
        $v.budgetSource | Should -Match 'vram_cap_mb'
    }
    It '-BudgetMB overrides the profile' {
        Save-WebProfile -Data @{ vram_cap_mb = 600 } | Out-Null
        $v = Get-WeGpuBudgetVerdict -WebPeakMB 500 -BudgetMB 400
        $v.budgetMB | Should -Be 400
        $v.withinBudget | Should -BeFalse
    }
    It 'refuses a cap that is not a positive number' {
        Save-WebProfile -Data @{ vram_cap_mb = 'lots' } | Out-Null
        { Get-WeGpuBudgetVerdict -WebPeakMB 500 } | Should -Throw '*vram_cap_mb*'
        { Get-WeGpuBudgetVerdict -WebPeakMB 500 -BudgetMB 0 } | Should -Throw '*-BudgetMB*'
    }
    It 'Measure-WallpaperGpuMemory.ps1 has no built-in -BudgetMB default' {
        $ast = [Management.Automation.Language.Parser]::ParseFile((Join-Path $script:Scripts 'Measure-WallpaperGpuMemory.ps1'), [ref] $null, [ref] $null)
        $p = $ast.ParamBlock.Parameters | Where-Object { $_.Name.VariablePath.UserPath -eq 'BudgetMB' }
        $p | Should -Not -BeNullOrEmpty
        $p.DefaultValue | Should -BeNullOrEmpty
    }
}

Describe 'Resolve-WeBackupRoot' {
    BeforeEach { $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root ("backup home " + [guid]::NewGuid().ToString('N').Substring(0, 8)) }
    AfterEach { $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root 'no profile home' }

    It 'an explicit -BackupRoot wins' {
        Save-WebProfile -Data @{ backup_root = 'from profile' } | Out-Null
        Resolve-WeBackupRoot -BackupRoot 'explicit' -Repo $script:Root | Should -Be 'explicit'
    }
    It "an empty -BackupRoot takes the profile's backup_root" {
        Save-WebProfile -Data @{ backup_root = 'from profile' } | Out-Null
        Resolve-WeBackupRoot -BackupRoot '' -Repo $script:Root | Should -Be 'from profile'
    }
    It "with neither, it is the installs folder beside the repo" {
        $repo = Join-Path $script:Root 'some repo'; New-Item -ItemType Directory -Force -Path $repo | Out-Null
        Resolve-WeBackupRoot -BackupRoot '' -Repo $repo | Should -Be (Join-Path $script:Root.TrimEnd('\') 'installs')
    }
    It 'outside a git repository with no -Repo it says what to pass' {
        $plain = Join-Path $script:Root 'not a repo'; New-Item -ItemType Directory -Force -Path $plain | Out-Null
        Push-Location -LiteralPath $plain
        try { { Resolve-WeBackupRoot -BackupRoot '' } | Should -Throw '*-Repo*' } finally { Pop-Location }
    }
}

Describe 'the existing scripts use the shared discovery and profile' {
    BeforeAll {
        $script:We = New-FakeWe (Join-Path $script:Root 'fake wallpaper engine')
        $script:Src = Join-Path $script:Root 'a build'
        New-Item -ItemType Directory -Force -Path $script:Src | Out-Null
        Set-Content -LiteralPath (Join-Path $script:Src 'index.html') -Value '<html>x</html>'
        Set-Content -LiteralPath (Join-Path $script:Src 'project.json') -Value '{"type":"web","file":"index.html","title":"t"}'
        Set-Content -LiteralPath (Join-Path $script:Src 'Helper State.json') -Value 'build copy'
    }
    BeforeEach {
        $env:WALLPAPER_ENGINE_DIR = $script:We
        $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root ("scripts home " + [guid]::NewGuid().ToString('N').Substring(0, 8))
        # Fail closed: the default projects root these scripts will use must be the fake one.
        Assert-UnderTemp (Get-WeProjectsRoot)
    }
    AfterEach { $env:WALLPAPER_ENGINE_DIR = $null; $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root 'no profile home' }

    It 'Install-Wallpaper finds the projects folder through WALLPAPER_ENGINE_DIR' {
        & (Join-Path $script:Scripts 'Install-Wallpaper.ps1') -Source $script:Src -Name 'found-by-env' 6>$null
        Test-Path -LiteralPath (Join-Path $script:We 'projects\myprojects\found-by-env\index.html') | Should -BeTrue
    }
    It "Test-InstalledWallpaper skips the profile's install_ignore by default (any case, either slash)" {
        & (Join-Path $script:Scripts 'Install-Wallpaper.ps1') -Source $script:Src -Name 'ignore-test' 6>$null
        Set-Content -LiteralPath (Join-Path $script:We 'projects\myprojects\ignore-test\Helper State.json') -Value 'written at run time'
        $test = Join-Path $script:Scripts 'Test-InstalledWallpaper.ps1'
        $out = & pwsh -NoProfile -File $test -Source $script:Src -Name 'ignore-test' | Out-String
        $LASTEXITCODE | Should -Be 1 -Because $out
        Save-WebProfile -Data @{ install_ignore = @('helper state.JSON') } | Out-Null
        $out = & pwsh -NoProfile -File $test -Source $script:Src -Name 'ignore-test' | Out-String
        $LASTEXITCODE | Should -Be 0 -Because $out
        ($out | ConvertFrom-Json).same | Should -BeTrue
    }
    It 'Test-InstalledWallpaper with no profile ignores nothing' {
        & (Join-Path $script:Scripts 'Install-Wallpaper.ps1') -Source $script:Src -Name 'no-profile' 6>$null
        $out = & pwsh -NoProfile -File (Join-Path $script:Scripts 'Test-InstalledWallpaper.ps1') -Source $script:Src -Name 'no-profile' | Out-String
        $LASTEXITCODE | Should -Be 0 -Because $out
        @(($out | ConvertFrom-Json).ignored).Count | Should -Be 0
    }
}

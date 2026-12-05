# Pester tests for what a friend sees without PowerShell 7 or without Wallpaper Engine: a plain message and
# exit 2, never a crash. Runs in both shells: the 5.1 part starts powershell.exe, the rest needs pwsh 7.
#   pwsh -NoProfile -c "Invoke-Pester -Path tests/wallpaper_engine_builder -Output Detailed"
BeforeDiscovery {
    $script:EntryScripts = @('Get-WallpaperHostInfo.ps1', 'Install-Guarded.ps1', 'Install-Wallpaper.ps1', 'Measure-WallpaperGpuMemory.ps1',
                             'Restore-Wallpaper.ps1', 'Test-InstalledWallpaper.ps1', 'WallpaperEngine.ps1')
    $script:HavePs51 = [bool](Get-Command powershell.exe -ErrorAction SilentlyContinue)
}
BeforeAll {
    $script:Scripts = Join-Path $PSScriptRoot '..\..\skills\wallpaper-engine-builder\scripts'
    $script:TempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\') + '\'
}

Describe 'under Windows PowerShell 5.1 every script says it needs PowerShell 7 and exits 2' -Skip:(-not $script:HavePs51) {
    # No arguments on purpose: a mandatory parameter must not prompt before the message.
    It '<_> exits 2 with the PowerShell 7 message' -ForEach $script:EntryScripts {
        $out = & powershell.exe -NoProfile -NonInteractive -File (Join-Path $script:Scripts $_) 2>&1 | Out-String
        $LASTEXITCODE | Should -Be 2 -Because $out
        $out | Should -Match 'wallpaper-engine-builder needs PowerShell 7 \(pwsh\)'
    }
}

Describe 'without Wallpaper Engine (PowerShell 7)' -Skip:($PSVersionTable.PSVersion.Major -lt 7) {
    BeforeAll {
        $script:Root = Join-Path $script:TempRoot ('we portable ' + [guid]::NewGuid().ToString('N').Substring(0, 8))
        if (-not $script:Root.StartsWith($script:TempRoot, [StringComparison]::OrdinalIgnoreCase)) { throw 'Test safety: not under temp.' }
        $script:Copy = Join-Path $script:Root 'scripts'
        New-Item -ItemType Directory -Force -Path $script:Root | Out-Null
        Copy-Item -LiteralPath $script:Scripts -Destination $script:Copy -Recurse
        # A copy whose registry readers find nothing, and whose process filter matches no real process, so
        # this PC's own Wallpaper Engine is neither found nor measured.
        $helper = Join-Path $script:Copy 'WallpaperEngine.ps1'
        $text = Get-Content -LiteralPath $helper -Raw
        $patched = $text.Replace('[scriptblock] $UninstallReader = {', '[scriptblock] $UninstallReader = { return @();').Replace('[scriptblock] $SteamRootReader = {', '[scriptblock] $SteamRootReader = { return @();')
        if (([regex]::Matches($patched, 'return @\(\);')).Count -ne 2) { throw 'Test safety: could not stub the registry readers.' }
        $patched = $patched.Replace('^(wallpaper32|wallpaper64)$', '^no-such-process-for-this-test$')
        if (-not $patched.Contains('no-such-process-for-this-test')) { throw 'Test safety: could not stub the status process filter.' }
        Set-Content -LiteralPath $helper -Value $patched -NoNewline
        $measure = Join-Path $script:Copy 'Measure-WallpaperGpuMemory.ps1'
        $mt = Get-Content -LiteralPath $measure -Raw
        $mp = $mt.Replace('^(wallpaper32|wallpaper64|webwallpaper32|webwallpaper64)$', '^no-such-process-for-this-test$')
        if ($mp -eq $mt) { throw 'Test safety: could not stub the process filter.' }
        Set-Content -LiteralPath $measure -Value $mp -NoNewline
        $script:Build = Join-Path $script:Root 'a build'
        New-Item -ItemType Directory -Force -Path $script:Build | Out-Null
        Set-Content -LiteralPath (Join-Path $script:Build 'index.html') -Value '<html></html>'
        Set-Content -LiteralPath (Join-Path $script:Build 'project.json') -Value '{"type":"web","file":"index.html","title":"t"}'
        # Restore looks at its backups before it looks for Wallpaper Engine, so give it one.
        $bkDir = Join-Path $script:Root 'backups\portable-test\20260101-000000'
        New-Item -ItemType Directory -Force -Path $bkDir | Out-Null
        Set-Content -LiteralPath (Join-Path $bkDir 'index.html') -Value '<html></html>'
        $script:SavedWe = $env:WALLPAPER_ENGINE_DIR
        $script:SavedHome = $env:LOCAL_ART_STUDIO_HOME
        $env:WALLPAPER_ENGINE_DIR = $null
        $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root 'no profile home'
        function Invoke-Child([string] $Script, [string[]] $Arguments) {
            $out = & pwsh -NoProfile -NonInteractive -File (Join-Path $script:Copy $Script) @Arguments 2>&1 | Out-String
            [pscustomobject]@{ Code = $LASTEXITCODE; Text = $out }
        }
    }
    AfterAll {
        $env:WALLPAPER_ENGINE_DIR = $script:SavedWe
        $env:LOCAL_ART_STUDIO_HOME = $script:SavedHome
        if ($script:Root -and $script:Root.StartsWith($script:TempRoot, [StringComparison]::OrdinalIgnoreCase)) { Remove-Item -LiteralPath $script:Root -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'Measure-WallpaperGpuMemory says Wallpaper Engine is not running and exits 2' {
        $r = Invoke-Child 'Measure-WallpaperGpuMemory.ps1' @('-Seconds', '2')
        $r.Code | Should -Be 2 -Because $r.Text
        $r.Text | Should -Match 'Wallpaper Engine is not running'
    }
    It '<Script> says Wallpaper Engine is not installed and exits 2' -ForEach @(
        @{ Script = 'Install-Wallpaper.ps1'; Argv = @('-Source', 'BUILD', '-Name', 'portable-test') }
        @{ Script = 'Test-InstalledWallpaper.ps1'; Argv = @('-Source', 'BUILD', '-Name', 'portable-test') }
        @{ Script = 'Restore-Wallpaper.ps1'; Argv = @('-Name', 'portable-test', '-BackupRoot', 'BACKUP') }
        @{ Script = 'Install-Guarded.ps1'; Argv = @('-Name', 'portable-test', '-SkipChecks', '-Reason', 'test', '-AllowDirty', '-NoTag', '-Dist', 'BUILD', '-BackupRoot', 'BACKUP', '-Repo', 'BUILD') }
    ) {
        $a = @($Argv | ForEach-Object { if ($_ -eq 'BUILD') { $script:Build } elseif ($_ -eq 'BACKUP') { Join-Path $script:Root 'backups' } else { $_ } })
        $r = Invoke-Child $Script $a
        $r.Code | Should -Be 2 -Because $r.Text
        $r.Text | Should -Match 'Wallpaper Engine is not installed'
    }
    It 'WallpaperEngine.ps1 status says Wallpaper Engine is not installed and exits 2' {
        $r = Invoke-Child 'WallpaperEngine.ps1' @('status')
        $r.Code | Should -Be 2 -Because $r.Text
        $r.Text | Should -Match 'Wallpaper Engine is not installed'
    }
    It 'WallpaperEngine.ps1 status says Wallpaper Engine is not running and exits 2 when it is installed but closed' {
        $fake = Join-Path $script:Root 'fake wallpaper engine'
        New-Item -ItemType Directory -Force -Path $fake | Out-Null
        [IO.File]::WriteAllBytes((Join-Path $fake 'wallpaper64.exe'), [byte[]]@())
        $env:WALLPAPER_ENGINE_DIR = $fake
        try { $r = Invoke-Child 'WallpaperEngine.ps1' @('status') } finally { $env:WALLPAPER_ENGINE_DIR = $null }
        $r.Code | Should -Be 2 -Because $r.Text
        $r.Text | Should -Match 'Wallpaper Engine is not running'
    }
    It 'a required parameter that is missing is a plain message, not a prompt' {
        $r = Invoke-Child 'Install-Wallpaper.ps1' @()
        $r.Text | Should -Match '-Source is required'
        $r.Code | Should -Not -Be 0
    }
}

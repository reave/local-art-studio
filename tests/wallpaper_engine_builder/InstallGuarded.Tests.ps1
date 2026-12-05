# Pester tests for Install-Guarded.ps1 and Restore-Wallpaper.ps1, ported from the guard copy's
# Install-Guarded.Tests.ps1 (install twice, restore once, restore the restore) plus the refusal cases.
# Everything runs against throwaway folders under the temp directory: a temp git repo, a fake Wallpaper
# Engine folder (WALLPAPER_ENGINE_DIR), a temp profile home (LOCAL_ART_STUDIO_HOME), and explicit
# -ProjectsRoot / -BackupRoot on every call. Nothing here can reach the real Wallpaper Engine.
#   pwsh -NoProfile -c "Invoke-Pester -Path tests/wallpaper_engine_builder -Output Detailed"
if ($PSVersionTable.PSVersion.Major -lt 7) {
    # The scripts are PowerShell 7 only (#Requires -Version 7.0), so under Windows PowerShell 5.1 skip, don't fail.
    Describe 'guarded install and restore (PowerShell 7 only)' { It 'run under pwsh 7' -Skip { } }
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
        $full = [IO.Path]::GetFullPath($Path)
        if (-not $full.StartsWith($script:TempRoot, [StringComparison]::OrdinalIgnoreCase)) { throw "Test safety: $full is not under $($script:TempRoot)" }
    }
    $script:tmp = Join-Path $script:TempRoot ("we guard test " + [guid]::NewGuid().ToString('N').Substring(0, 8))
    $script:we = Join-Path $tmp 'wallpaper engine'
    $script:proj = Join-Path $we 'projects\myprojects'
    $script:bk = Join-Path $tmp 'installs'
    $script:repo = Join-Path $tmp 'repo'
    $script:lh = Join-Path $tmp 'profile home'
    foreach ($p in $tmp, $we, $proj, $bk, $repo, $lh) { Assert-UnderTemp $p }
    New-Item -ItemType Directory -Force -Path $proj, $bk, $repo | Out-Null
    [IO.File]::WriteAllBytes((Join-Path $we 'wallpaper64.exe'), [byte[]]@())

    $env:WALLPAPER_ENGINE_DIR = $we          # so even a default projects root is the fake one
    $env:LOCAL_ART_STUDIO_HOME = $lh
    Assert-UnderTemp (Get-WeProjectsRoot)
    # Files a helper owns after install: kept by the install and the restore, skipped by the hash check.
    Save-WebProfile -Data @{ install_ignore = @('helper-cache.json') } | Out-Null

    # A throwaway git repo. Its own local config only: no signing for its test commits, never global config.
    function Invoke-TestGit { & git -C $script:repo @args 2>&1 | Out-Null; if ($LASTEXITCODE) { throw "git $args failed" } }
    Invoke-TestGit init -q
    Invoke-TestGit config user.name 'Test'
    Invoke-TestGit config user.email 'test@example.invalid'
    Invoke-TestGit config commit.gpgsign false
    Invoke-TestGit config tag.gpgsign false
    Set-Content -LiteralPath (Join-Path $repo 'README.md') -Value 'fixture'
    Set-Content -LiteralPath (Join-Path $repo '.gitignore') -Value 'dist/'
    Invoke-TestGit add -A
    Invoke-TestGit commit -q -m fixture

    function New-Build([string] $dir, [string] $mark) {
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
        Set-Content -LiteralPath (Join-Path $dir 'index.html') -Value "<html>$mark</html>"
        Set-Content -LiteralPath (Join-Path $dir 'main.js') -Value "// $mark"
        Set-Content -LiteralPath (Join-Path $dir 'project.json') -Value '{"type":"web","file":"index.html","title":"test"}'
    }
    New-Build (Join-Path $tmp 'A') 'build A'
    New-Build (Join-Path $tmp 'B') 'build B'
    Set-Content -LiteralPath (Join-Path $tmp 'B\helper-cache.json') -Value 'default from the build'
    $script:inst = Join-Path $script:Scripts 'Install-Guarded.ps1'
    $script:rest = Join-Path $script:Scripts 'Restore-Wallpaper.ps1'
    $script:common = @{ Name = 'wp'; ProjectsRoot = $proj; BackupRoot = $bk; Repo = $repo }
    $script:installed = { param($n = 'wp') Get-Content -LiteralPath (Join-Path $proj "$n\index.html") -Raw }
}
AfterAll {
    $env:WALLPAPER_ENGINE_DIR = $script:SavedWe
    $env:LOCAL_ART_STUDIO_HOME = $script:SavedHome
    if ($script:tmp) { Remove-Item -LiteralPath $script:tmp -Recurse -Force -ErrorAction SilentlyContinue }
}

Describe 'guarded install and one-command restore (the guard copy scenarios)' {
    It 'refuses to skip the checks without a reason' {
        { & $inst @common -SkipChecks -Dist $tmp } | Should -Throw '*-Reason*'
    }
    It 'installs A, then B (backing up A), records both' {
        & $inst @common -SkipChecks -Reason test -AllowDirty -NoTag -Dist (Join-Path $tmp 'A') 6>$null | Out-Null
        Set-Content -LiteralPath (Join-Path $proj 'wp\helper-cache.json') -Value 'kept'
        & $inst @common -SkipChecks -Reason test -AllowDirty -NoTag -Dist (Join-Path $tmp 'B') 6>$null | Out-Null
        (& $installed) | Should -Match 'build B'
        Get-Content -LiteralPath (Join-Path $proj 'wp\helper-cache.json') -Raw | Should -Match 'kept'
        (Get-Content -LiteralPath (Join-Path $bk 'wp\log.jsonl')).Count | Should -Be 2
        $cur = Get-Content -LiteralPath (Join-Path $bk 'wp\current.json') -Raw | ConvertFrom-Json
        $cur.backup | Should -Not -BeNullOrEmpty
        Get-Content -LiteralPath (Join-Path $cur.backup 'index.html') -Raw | Should -Match 'build A'
    }
    It 'puts A back in one command, keeping the helper file, and backs up B' {
        & $rest @common 6>$null | Out-Null
        (& $installed) | Should -Match 'build A'
        Get-Content -LiteralPath (Join-Path $proj 'wp\helper-cache.json') -Raw | Should -Match 'kept'
        Test-Path -LiteralPath (Join-Path $proj 'wp\install-record.json') | Should -BeFalse
        $cur = Get-Content -LiteralPath (Join-Path $bk 'wp\current.json') -Raw | ConvertFrom-Json
        $cur.kind | Should -Be 'restore'
        Get-Content -LiteralPath (Join-Path $cur.backup 'index.html') -Raw | Should -Match 'build B'
    }
    It 'can undo the restore by naming the saved build' {
        $cur = Get-Content -LiteralPath (Join-Path $bk 'wp\current.json') -Raw | ConvertFrom-Json
        & $rest @common -To (Split-Path $cur.backup -Leaf) 6>$null | Out-Null
        (& $installed) | Should -Match 'build B'
    }
    It 'lists the backups' {
        (& $rest @common -List 6>&1 | Out-String) | Should -Match 'untracked-'
    }
}

Describe 'Install-Guarded refuses and installs nothing' {
    It 'refuses a dirty tree (an untracked file)' {
        $junk = Join-Path $repo 'untracked.txt'
        Set-Content -LiteralPath $junk -Value 'not committed'
        try {
            { & $inst -Name 'dirty' -ProjectsRoot $proj -BackupRoot $bk -Repo $repo -Check 'exit 0' -Dist (Join-Path $tmp 'A') 6>$null } | Should -Throw '*Uncommitted*'
        } finally { Remove-Item -LiteralPath $junk -Force }
        Test-Path -LiteralPath (Join-Path $proj 'dirty') | Should -BeFalse
        Test-Path -LiteralPath (Join-Path $bk 'dirty') | Should -BeFalse
    }
    It 'a failing -Check installs nothing and exits non-zero' {
        $out = & pwsh -NoProfile -File $inst -Name 'failing' -ProjectsRoot $proj -BackupRoot $bk -Repo $repo -Check 'exit 3' -Dist (Join-Path $tmp 'A') 2>&1 | Out-String
        $LASTEXITCODE | Should -Not -Be 0 -Because $out
        $out | Should -Match 'guard failed'
        Test-Path -LiteralPath (Join-Path $proj 'failing') | Should -BeFalse
        Test-Path -LiteralPath (Join-Path $bk 'failing') | Should -BeFalse
        @(& git -C $repo tag --list 'install/failing/*').Count | Should -Be 0
    }
    It 'a missing build installs nothing' {
        { & $inst -Name 'nobuild' -ProjectsRoot $proj -BackupRoot $bk -Repo $repo -Check 'exit 0' -NoBuild 6>$null } | Should -Throw '*No build*'
        Test-Path -LiteralPath (Join-Path $proj 'nobuild') | Should -BeFalse
    }
    It "an empty -Check can't record the checks as passed" {
        { & $inst -Name 'emptycheck' -ProjectsRoot $proj -BackupRoot $bk -Repo $repo -Check '' -Dist (Join-Path $tmp 'A') 6>$null } | Should -Throw '*Check*'
        Test-Path -LiteralPath (Join-Path $proj 'emptycheck') | Should -BeFalse
        Test-Path -LiteralPath (Join-Path $bk 'emptycheck') | Should -BeFalse
    }
    It 'a missing projects folder installs nothing' {
        $nowhere = Join-Path $tmp 'no projects here'
        { & $inst -Name 'noroot' -ProjectsRoot $nowhere -BackupRoot $bk -Repo $repo -Check 'exit 0' -Dist (Join-Path $tmp 'A') 6>$null } | Should -Throw '*projects folder*'
        Test-Path -LiteralPath $nowhere | Should -BeFalse
    }
}

Describe 'Install-Guarded on a clean tree with a passing check' {
    It 'installs into the throwaway projects root, backs up and tags' {
        $out = & pwsh -NoProfile -File $inst -Name 'tagged' -ProjectsRoot $proj -BackupRoot $bk -Repo $repo -Check 'exit 0' -Dist (Join-Path $tmp 'A') 2>&1 | Out-String
        $LASTEXITCODE | Should -Be 0 -Because $out
        (& $installed 'tagged') | Should -Match 'build A'
        $first = Get-Content -LiteralPath (Join-Path $bk 'tagged\current.json') -Raw | ConvertFrom-Json
        $first.kind | Should -Be 'install'
        $first.checks | Should -Be 'passed'
        $first.tag | Should -Match '^install/tagged/\d{8}-\d{6}$'
        (& git -C $repo tag --list 'install/tagged/*') | Should -Be $first.tag

        Start-Sleep -Milliseconds 1100   # a different second, so the second tag differs
        & $inst -Name 'tagged' -ProjectsRoot $proj -BackupRoot $bk -Repo $repo -Check 'exit 0' -Dist (Join-Path $tmp 'B') 6>$null | Out-Null
        (& $installed 'tagged') | Should -Match 'build B'
        $second = Get-Content -LiteralPath (Join-Path $bk 'tagged\current.json') -Raw | ConvertFrom-Json
        $second.replaced | Should -Be $first.tag
        Split-Path $second.backup -Leaf | Should -Be ($first.tag -replace '/', '_')
        Get-Content -LiteralPath (Join-Path $second.backup 'index.html') -Raw | Should -Match 'build A'
        @(& git -C $repo tag --list 'install/tagged/*').Count | Should -Be 2
    }
}

Describe 'Restore-Wallpaper refusals and the backup-root default' {
    It 'with no backups: a clear message and no change' {
        New-Build (Join-Path $proj 'lonely') 'live build'
        { & $rest -Name 'lonely' -ProjectsRoot $proj -BackupRoot $bk -Repo $repo 6>$null } | Should -Throw '*No backups*'
        (& $installed 'lonely') | Should -Match 'live build'
        Test-Path -LiteralPath (Join-Path $bk 'lonely') | Should -BeFalse
    }
    It 'a -To that names no backup errors and changes nothing' {
        $before = @(Get-ChildItem -LiteralPath (Join-Path $bk 'wp') -Directory).Count
        $was = & $installed
        { & $rest @common -To 'install/wp/19990101-000000' 6>$null } | Should -Throw "*No backup named*"
        (& $installed) | Should -Be $was
        @(Get-ChildItem -LiteralPath (Join-Path $bk 'wp') -Directory).Count | Should -Be $before
    }
    It "an empty -BackupRoot uses -Repo's parent (the undeclared `$Repo fix)" {
        Split-Path $repo | Should -Be (Split-Path $bk)   # the fixture: <tmp>\repo and <tmp>\installs
        (& $rest -Name 'wp' -ProjectsRoot $proj -BackupRoot '' -Repo $repo -List 6>&1 | Out-String) | Should -Match 'untracked-'
    }
    It 'with no -BackupRoot and no -Repo inside the repo it uses the git root' {
        Push-Location -LiteralPath $repo
        try { (& $rest -Name 'wp' -ProjectsRoot $proj -List 6>&1 | Out-String) | Should -Match 'untracked-' } finally { Pop-Location }
    }
    It 'restore-the-restore through the default backup root' {
        & $rest -Name 'tagged' -ProjectsRoot $proj -BackupRoot '' -Repo $repo 6>$null | Out-Null
        (& $installed 'tagged') | Should -Match 'build A'
        $cur = Get-Content -LiteralPath (Join-Path $bk 'tagged\current.json') -Raw | ConvertFrom-Json
        & $rest -Name 'tagged' -ProjectsRoot $proj -BackupRoot '' -Repo $repo -To (Split-Path $cur.backup -Leaf) 6>$null | Out-Null
        (& $installed 'tagged') | Should -Match 'build B'
    }
}

Describe 'Install-Guarded names the right backup when the install fails' {
    BeforeAll {
        # A build that passes the index.html check but that Install-Wallpaper refuses (no project.json),
        # so the failure comes after the live build was backed up.
        $script:broken = Join-Path $tmp 'C broken'
        New-Item -ItemType Directory -Force -Path $broken | Out-Null
        Set-Content -LiteralPath (Join-Path $broken 'index.html') -Value '<html>build C</html>'
        $script:once = @{ SkipChecks = $true; Reason = 'test'; AllowDirty = $true; ProjectsRoot = $proj; BackupRoot = $bk; Repo = $repo }
        function Get-Hint([string] $Message) {
            $m = [regex]::Match($Message, "-To '([^']+)'")
            if (-not $m.Success) { throw "No -To hint in: $Message" }
            $m.Groups[1].Value
        }
    }
    It 'after a failed install (third install onward) the hint restores the build that was live, not the one before it' {
        & $inst @once -Name 'hint' -NoTag -Dist (Join-Path $tmp 'A') 6>$null | Out-Null
        & $inst @once -Name 'hint' -NoTag -Dist (Join-Path $tmp 'B') 6>$null | Out-Null   # live: B; current.backup: A
        $msg = $null
        try { & $inst @once -Name 'hint' -NoTag -Dist $broken 6>$null | Out-Null } catch { $msg = $_.Exception.Message }
        $msg | Should -Match 'project\.json'
        $leaf = Get-Hint $msg
        Get-Content -LiteralPath (Join-Path $bk "hint\$leaf\index.html") -Raw | Should -Match 'build B'
        # The trap the hint avoids: current.json still names the install before, whose backup is A.
        $cur = Get-Content -LiteralPath (Join-Path $bk 'hint\current.json') -Raw | ConvertFrom-Json
        Get-Content -LiteralPath (Join-Path $cur.backup 'index.html') -Raw | Should -Match 'build A'
        Set-Content -LiteralPath (Join-Path $proj 'hint\index.html') -Value '<html>half installed</html>'   # as if the mirror stopped part-way
        & $rest -Name 'hint' -ProjectsRoot $proj -BackupRoot $bk -To $leaf 6>$null | Out-Null
        (& $installed 'hint') | Should -Match 'build B'
    }
    It 'when tagging fails after a good install, the hint restores the build that was live' {
        & $inst @once -Name 'hint2' -NoTag -Dist (Join-Path $tmp 'A') 6>$null | Out-Null
        # A tag named install/hint2 blocks every install/hint2/<time> tag (a ref can't be both file and folder).
        & git -C $repo tag 'install/hint2' 2>&1 | Out-Null
        try {
            $msg = $null
            try { & $inst @once -Name 'hint2' -Dist (Join-Path $tmp 'B') 6>$null | Out-Null } catch { $msg = $_.Exception.Message }
            $msg | Should -Match 'git .*tag'
            (& $installed 'hint2') | Should -Match 'build B'   # the install itself went through
            & $rest -Name 'hint2' -ProjectsRoot $proj -BackupRoot $bk -To (Get-Hint $msg) 6>$null | Out-Null
            (& $installed 'hint2') | Should -Match 'build A'
        } finally { & git -C $repo tag -d 'install/hint2' 2>&1 | Out-Null }
    }
    It 'a failed first install says there is nothing to restore' {
        { & $inst @once -Name 'hint3' -NoTag -Dist $broken 6>$null } | Should -Throw '*nothing to restore*'
    }
}

Describe 'the printed restore commands work as printed, from anywhere' {
    BeforeAll {
        # Not a Wallpaper Engine folder: a printed command that still relies on discovery fails closed here.
        $script:notWe = Join-Path $tmp 'not a wallpaper engine'
        Assert-UnderTemp $notWe
        New-Item -ItemType Directory -Force -Path $notWe | Out-Null
        $script:twice = @{ SkipChecks = $true; Reason = 'test'; AllowDirty = $true; NoTag = $true; ProjectsRoot = $proj; BackupRoot = $bk; Repo = $repo }
        function Invoke-Printed([string] $Line) {
            $saved = $env:WALLPAPER_ENGINE_DIR
            $env:WALLPAPER_ENGINE_DIR = $script:notWe
            try {
                $o = & pwsh -NoProfile -NonInteractive -Command $Line 2>&1 | Out-String
                [pscustomobject]@{ Code = $LASTEXITCODE; Out = $o }
            } finally { $env:WALLPAPER_ENGINE_DIR = $saved }
        }
    }
    It 'the undo line after a good install names -ProjectsRoot and a quoted -Name' {
        & $inst @twice -Name 'undo' -Dist (Join-Path $tmp 'A') 6>$null | Out-Null
        $out = & $inst @twice -Name 'undo' -Dist (Join-Path $tmp 'B') 6>&1 | Out-String
        (& $installed 'undo') | Should -Match 'build B'
        $line = [regex]::Match($out, 'Undo: (.+)').Groups[1].Value.Trim()
        $line | Should -Match "-Name 'undo'"
        $line | Should -Match ([regex]::Escape("-ProjectsRoot `"$proj`""))
        $r = Invoke-Printed $line
        $r.Code | Should -Be 0 -Because $r.Out
        (& $installed 'undo') | Should -Match 'build A'
    }
    It 'the hint after a failed install names -ProjectsRoot and a quoted -Name' {
        $broken = Join-Path $tmp 'D broken'
        New-Item -ItemType Directory -Force -Path $broken | Out-Null
        Set-Content -LiteralPath (Join-Path $broken 'index.html') -Value '<html>build D</html>'   # no project.json: Install-Wallpaper refuses it
        & $inst @twice -Name 'hintcmd' -Dist (Join-Path $tmp 'A') 6>$null | Out-Null
        $msg = $null
        try { & $inst @twice -Name 'hintcmd' -Dist $broken 6>$null | Out-Null } catch { $msg = $_.Exception.Message }
        $line = [regex]::Match($msg, '(?m)^\s+(pwsh .+)$').Groups[1].Value.Trim()
        $line | Should -Match "-Name 'hintcmd'"
        $line | Should -Match ([regex]::Escape("-ProjectsRoot `"$proj`""))
        Set-Content -LiteralPath (Join-Path $proj 'hintcmd\index.html') -Value '<html>half installed</html>'
        $r = Invoke-Printed $line
        $r.Code | Should -Be 0 -Because $r.Out
        (& $installed 'hintcmd') | Should -Match 'build A'
    }
}

Describe 'Wallpaper Engine discovery: errors name parameters the scripts have, and -WallpaperEngineDir passes through' {
    BeforeAll {
        # A copy of the scripts whose registry readers return nothing, so the "not found" path runs without
        # reading the registry (the real readers would find this PC's own Wallpaper Engine).
        $script:copy = Join-Path $tmp 'scripts without registry'
        Assert-UnderTemp $copy
        Copy-Item -LiteralPath $script:Scripts -Destination $copy -Recurse
        $helper = Join-Path $copy 'WallpaperEngine.ps1'
        $text = Get-Content -LiteralPath $helper -Raw
        $patched = $text.Replace('[scriptblock] $UninstallReader = {', '[scriptblock] $UninstallReader = { return @();').Replace('[scriptblock] $SteamRootReader = {', '[scriptblock] $SteamRootReader = { return @();')
        if (([regex]::Matches($patched, 'return @\(\);')).Count -ne 2) { throw 'Test safety: could not stub the registry readers in the copy.' }
        Set-Content -LiteralPath $helper -Value $patched -NoNewline
        $saved = $env:WALLPAPER_ENGINE_DIR
        $env:WALLPAPER_ENGINE_DIR = $null
        try {
            $probe = $null
            try { & { . $helper; Find-WallpaperEngineDir } | Out-Null } catch { $probe = $_.Exception.Message }
            if ($probe -notlike 'Wallpaper Engine is not installed*') { throw "Test safety: the stubbed copy still finds an install ($probe)." }
        } finally { $env:WALLPAPER_ENGINE_DIR = $saved }

        $script:emptyDir = Join-Path $tmp 'empty folder'
        $script:otherWe = Join-Path $tmp 'other wallpaper engine'
        $script:otherProj = Join-Path $otherWe 'projects\myprojects'
        foreach ($p in $emptyDir, $otherWe) { Assert-UnderTemp $p }
        New-Item -ItemType Directory -Force -Path $emptyDir, $otherProj | Out-Null
        [IO.File]::WriteAllBytes((Join-Path $otherWe 'wallpaper64.exe'), [byte[]]@())
        $script:guardArgs = @{ SkipChecks = $true; Reason = 'test'; AllowDirty = $true; NoTag = $true; BackupRoot = $bk; Repo = $repo }

        function Assert-OwnParameters([string] $Message, [string] $Script) {
            $declared = @((Get-Command -Name $Script).Parameters.Keys)
            $named = @([regex]::Matches($Message, '(?<![\w-])-([A-Za-z]+)\b') | ForEach-Object { $_.Groups[1].Value } | Select-Object -Unique)
            $named | Should -Not -BeNullOrEmpty
            foreach ($n in $named) { $declared | Should -Contain $n -Because "the message names -${n}: $Message" }
        }
        # The script runs in a child pwsh: not finding Wallpaper Engine is a plain message on stderr and exit 2.
        function Get-Error([string] $Script, [string[]] $Arguments) {
            $out = & pwsh -NoProfile -NonInteractive -File $Script @Arguments 2>&1 | Out-String
            $LASTEXITCODE | Should -Be 2 -Because $out
            $out
        }
    }
    BeforeEach { $env:WALLPAPER_ENGINE_DIR = $null }
    AfterEach { $env:WALLPAPER_ENGINE_DIR = $we }

    It 'both scripts declare -WallpaperEngineDir' {
        (Get-Command -Name $inst).Parameters.Keys | Should -Contain 'WallpaperEngineDir'
        (Get-Command -Name $rest).Parameters.Keys | Should -Contain 'WallpaperEngineDir'
    }
    It 'Install-Guarded with nothing discoverable names -WallpaperEngineDir and -ProjectsRoot, both its own' {
        $copyInst = Join-Path $copy 'Install-Guarded.ps1'
        $msg = Get-Error $copyInst @('-SkipChecks', '-Reason', 'test', '-AllowDirty', '-NoTag', '-BackupRoot', $bk, '-Repo', $repo, '-Name', 'nowe', '-Dist', (Join-Path $tmp 'A'))
        $msg | Should -Match 'not installed, or not found'
        $msg | Should -Match '-WallpaperEngineDir'
        $msg | Should -Match '-ProjectsRoot'
        Assert-OwnParameters $msg $copyInst
        Test-Path -LiteralPath (Join-Path $bk 'nowe') | Should -BeFalse
    }
    It 'Restore-Wallpaper with nothing discoverable names -WallpaperEngineDir and -ProjectsRoot, both its own' {
        $copyRest = Join-Path $copy 'Restore-Wallpaper.ps1'
        $was = & $installed
        $before = @(Get-ChildItem -LiteralPath (Join-Path $bk 'wp') -Directory).Count
        $msg = Get-Error $copyRest @('-Name', 'wp', '-BackupRoot', $bk, '-Repo', $repo)
        $msg | Should -Match 'not installed, or not found'
        $msg | Should -Match '-WallpaperEngineDir'
        $msg | Should -Match '-ProjectsRoot'
        Assert-OwnParameters $msg $copyRest
        (& $installed) | Should -Be $was
        @(Get-ChildItem -LiteralPath (Join-Path $bk 'wp') -Directory).Count | Should -Be $before
    }
    It 'a WALLPAPER_ENGINE_DIR or -WallpaperEngineDir without wallpaper64.exe: each script names only its own parameters' {
        $ga = @('-SkipChecks', '-Reason', 'test', '-AllowDirty', '-NoTag', '-BackupRoot', $bk, '-Repo', $repo)
        $env:WALLPAPER_ENGINE_DIR = $emptyDir
        $m1 = Get-Error $inst (@($ga) + @('-Name', 'badenv', '-Dist', (Join-Path $tmp 'A')))
        $m1 | Should -Match 'WALLPAPER_ENGINE_DIR'
        Assert-OwnParameters $m1 $inst
        $m2 = Get-Error $rest @('-Name', 'wp', '-BackupRoot', $bk, '-Repo', $repo)
        $m2 | Should -Match 'WALLPAPER_ENGINE_DIR'
        Assert-OwnParameters $m2 $rest
        $env:WALLPAPER_ENGINE_DIR = $we
        $m3 = Get-Error $inst (@($ga) + @('-Name', 'badparam', '-WallpaperEngineDir', $emptyDir, '-Dist', (Join-Path $tmp 'A')))
        $m3 | Should -Match '-WallpaperEngineDir'
        Assert-OwnParameters $m3 $inst
        $m4 = Get-Error $rest @('-Name', 'wp', '-BackupRoot', $bk, '-Repo', $repo, '-WallpaperEngineDir', $emptyDir)
        $m4 | Should -Match '-WallpaperEngineDir'
        Assert-OwnParameters $m4 $rest
        Test-Path -LiteralPath (Join-Path $proj 'badenv') | Should -BeFalse
        Test-Path -LiteralPath (Join-Path $proj 'badparam') | Should -BeFalse
    }
    It '-WallpaperEngineDir picks the projects folder for both scripts (over WALLPAPER_ENGINE_DIR)' {
        $env:WALLPAPER_ENGINE_DIR = $we
        & $inst @guardArgs -Name 'viaparam' -WallpaperEngineDir $otherWe -Dist (Join-Path $tmp 'A') 6>$null | Out-Null
        & $inst @guardArgs -Name 'viaparam' -WallpaperEngineDir $otherWe -Dist (Join-Path $tmp 'B') 6>$null | Out-Null
        Get-Content -LiteralPath (Join-Path $otherProj 'viaparam\index.html') -Raw | Should -Match 'build B'
        Test-Path -LiteralPath (Join-Path $proj 'viaparam') | Should -BeFalse
        & $rest -Name 'viaparam' -BackupRoot $bk -Repo $repo -WallpaperEngineDir $otherWe 6>$null | Out-Null
        Get-Content -LiteralPath (Join-Path $otherProj 'viaparam\index.html') -Raw | Should -Match 'build A'
        Test-Path -LiteralPath (Join-Path $proj 'viaparam') | Should -BeFalse
    }
}

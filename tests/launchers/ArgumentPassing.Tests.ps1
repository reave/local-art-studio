# comfy.ps1 and tabletop.ps1 must hand every argument to Python byte-identical, in pwsh 7 and Windows PowerShell 5.1.
# The launchers run tests\launchers\echo_argv.py (through LART_TEST_SCRIPT, a test-only hook) instead of the real engines.
# Run in both shells:  Invoke-Pester tests\launchers\ArgumentPassing.Tests.ps1
BeforeDiscovery {
    function Find-DevPython {
        foreach ($rel in '..\..\.venv', '..\..\..\..\.venv') {   # this checkout's venv, else the main checkout's (a worktree has none)
            $p = Join-Path $PSScriptRoot "$rel\Scripts\python.exe"
            if (Test-Path $p) { return (Resolve-Path $p).Path }
        }
        $c = Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($c) { return $c.Source }
        return $null
    }
    $HasPython = [bool](Find-DevPython)
    $values = [ordered]@{
        'embedded quotes'                    = 'a "quoted" word'
        'an empty string'                    = ''
        'a trailing backslash after a space' = 'C:\path with space\'
        'a backslash-escaped quote'          = '--prompt=a\"b'
        'a bare quote'                       = '"'
        'backslashes before a quote'         = 'x\\"y'
        'unicode'                            = "$([char]0xFC)n$([char]0xEF)c$([char]0xF6)d$([char]0xE9) $([char]0x65E5)$([char]0x672C)"
        'a percent sign'                     = '50%'
        'shell metacharacters'               = '&|<>^'
    }
    $ArgCases = foreach ($l in 'comfy', 'tabletop') { foreach ($k in $values.Keys) { @{ L = $l; Name = $k; Value = $values[$k] } } }
    $OnePerLauncher = @(@{ L = 'comfy' }, @{ L = 'tabletop' })
    $ExitCases = foreach ($l in 'comfy', 'tabletop') { foreach ($c in 0, 1, 2, 5) { @{ L = $l; Code = $c } } }
}
BeforeAll {
    $script:Python = $null
    foreach ($rel in '..\..\.venv', '..\..\..\..\.venv') {
        $p = Join-Path $PSScriptRoot "$rel\Scripts\python.exe"
        if (-not $script:Python -and (Test-Path $p)) { $script:Python = (Resolve-Path $p).Path }
    }
    if (-not $script:Python) { $script:Python = (Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source) }
    $script:Echo = (Resolve-Path (Join-Path $PSScriptRoot 'echo_argv.py')).Path
    $script:Exe = (Get-Process -Id $PID).Path
    $script:Root = Join-Path ([IO.Path]::GetTempPath()) ('lart args ' + [guid]::NewGuid())
    New-Item -ItemType Directory -Path $script:Root | Out-Null
    $script:Saved = @{ Home = $env:LOCAL_ART_STUDIO_HOME; Script = $env:LART_TEST_SCRIPT; Mode = $env:LART_TEST_MODE }
    $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root 'home'
    New-Item -ItemType Directory -Path $env:LOCAL_ART_STUDIO_HOME | Out-Null
    $script:NoBom = New-Object Text.UTF8Encoding $false
    [IO.File]::WriteAllText((Join-Path $env:LOCAL_ART_STUDIO_HOME 'local-ai-art.json'),
        (@{ platform = 'windows'; stack_dir = $script:Root; python = $script:Python } | ConvertTo-Json -Compress), $script:NoBom)
    [IO.File]::WriteAllText((Join-Path $env:LOCAL_ART_STUDIO_HOME 'tabletop-maps.json'),
        (@{ python = $script:Python } | ConvertTo-Json -Compress), $script:NoBom)
    $env:LART_TEST_SCRIPT = $script:Echo
    $env:LART_TEST_MODE = '1'   # the launchers honour LART_TEST_SCRIPT only with this set
    $script:Launcher = @{
        comfy    = (Resolve-Path (Join-Path $PSScriptRoot '..\..\skills\local-ai-art\scripts\comfy.ps1')).Path
        tabletop = (Resolve-Path (Join-Path $PSScriptRoot '..\..\skills\tabletop-maps\scripts\tabletop.ps1')).Path
    }

    # Starts a launcher in a fresh shell of the same kind. The arguments travel as a JSON file and are splatted
    # inside that shell, so this test never depends on the quoting it is checking.
    function Start-Launcher([string] $Which, [string[]] $LauncherArgs, [hashtable] $Env = @{}, [string] $Form = '& $l @a') {
        $argFile = Join-Path $script:Root ([guid]::NewGuid().ToString('N') + '.json')
        [IO.File]::WriteAllText($argFile, (@{ args = @($LauncherArgs) } | ConvertTo-Json -Compress), $script:NoBom)
        $cmd = "`$a = @((Get-Content -LiteralPath '$argFile' -Raw -Encoding UTF8 | ConvertFrom-Json).args); `$l = '$($script:Launcher[$Which])'; `$f = '$($script:Root)\form.txt'; $Form; exit `$LASTEXITCODE"
        $psi = New-Object Diagnostics.ProcessStartInfo
        $psi.FileName = $script:Exe
        $psi.Arguments = '-NoProfile -ExecutionPolicy Bypass -EncodedCommand ' + [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($cmd))
        $psi.UseShellExecute = $false
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $psi.StandardOutputEncoding = [Text.Encoding]::UTF8
        $psi.StandardErrorEncoding = [Text.Encoding]::UTF8
        foreach ($k in $Env.Keys) { $psi.EnvironmentVariables[$k] = [string]$Env[$k] }
        return [Diagnostics.Process]::Start($psi)
    }
    function Invoke-Launcher([string] $Which, [string[]] $LauncherArgs, [hashtable] $Env = @{}, [string] $Form = '& $l @a') {
        $p = Start-Launcher $Which $LauncherArgs $Env $Form
        $errTask = $p.StandardError.ReadToEndAsync()
        $out = $p.StandardOutput.ReadToEnd()
        $p.WaitForExit()
        return [pscustomobject]@{ Out = $out; Err = $errTask.Result; Code = $p.ExitCode }
    }
}
AfterAll {
    $env:LOCAL_ART_STUDIO_HOME = $script:Saved.Home
    $env:LART_TEST_SCRIPT = $script:Saved.Script
    $env:LART_TEST_MODE = $script:Saved.Mode
    Remove-Item -Recurse -Force $script:Root -ErrorAction SilentlyContinue
}

Describe 'launchers pass arguments to Python intact' -Skip:(-not $HasPython) {
    It '<L>.ps1 passes <Name> byte-identical' -ForEach $ArgCases {
        $r = Invoke-Launcher $L @('first', $Value, 'last')
        $r.Code | Should -Be 0
        $got = @((($r.Out -split "`r?`n")[0] | ConvertFrom-Json))
        $got.Count | Should -Be 3
        $got[0] | Should -BeExactly 'first'
        $got[1] | Should -BeExactly $Value
        $got[2] | Should -BeExactly 'last'
    }
    It '<L>.ps1 passes no arguments as no arguments' -ForEach $OnePerLauncher {
        $r = Invoke-Launcher $L @()
        $r.Code | Should -Be 0
        $r.Out.Trim() | Should -Be '[]'
    }
    It '<L>.ps1 passes the exit code <Code> through' -ForEach $ExitCases {
        $r = Invoke-Launcher $L @('x') @{ ECHO_EXIT = $Code }
        $r.Code | Should -Be $Code
    }
    It '<L>.ps1 keeps stderr on stderr and stdout on stdout' -ForEach $OnePerLauncher {
        $r = Invoke-Launcher $L @('x') @{ ECHO_STDERR = 'problem line' }
        $r.Err | Should -Match 'problem line'
        $r.Out | Should -Not -Match 'problem line'
    }
    It '<L>.ps1 streams output while Python is still running' -ForEach $OnePerLauncher {
        $p = Start-Launcher $L @('x') @{ ECHO_STREAM = '1' }
        try {
            $null = $p.StandardOutput.ReadLine()    # the argv line
            $tick = $p.StandardOutput.ReadLine()    # "tick one", printed 1.5 s before the process ends
            $p.HasExited | Should -BeFalse
            $tick | Should -Be 'tick one'
        } finally { $p.WaitForExit(); $p.Dispose() }
    }
    It '<L>.ps1 streams plain print() lines (no flush) while Python is still running' -ForEach $OnePerLauncher {
        # Timed, not "has the shell exited yet": the outer shell takes a while to exit even after a buffered Python
        # has dumped all its lines at once.
        $p = Start-Launcher $L @('x') @{ ECHO_STREAM_PLAIN = '1' }
        try {
            $null = $p.StandardOutput.ReadLine()    # the argv line (flushed)
            $sw = [Diagnostics.Stopwatch]::StartNew()
            $line = $p.StandardOutput.ReadLine()    # "plain one", printed without a flush, then 1.5 s of sleep
            $sw.Stop()
            $line | Should -Be 'plain one'
            $sw.ElapsedMilliseconds | Should -BeLessThan 1000
        } finally { $p.WaitForExit(); $p.Dispose() }
    }
    It '<L>.ps1 collapses 20 carriage-return progress frames on stdout into one line' -ForEach $OnePerLauncher {
        $r = Invoke-Launcher $L @('x') @{ ECHO_FRAMES = '20' }
        $lines = @($r.Out -split "`r?`n" | Where-Object { $_ -ne '' })
        $lines.Count | Should -Be 3    # the argv line, the last frame, "after bar"
        $lines[1] | Should -BeExactly 'frame 19'
        $lines[2] | Should -BeExactly 'after bar'
    }
    It '<L>.ps1 collapses carriage-return progress frames on stderr into one line' -ForEach $OnePerLauncher {
        $r = Invoke-Launcher $L @('x') @{ ECHO_FRAMES = '20'; ECHO_FRAMES_ERR = '1' }
        # Windows PowerShell 5.1 adds its own "#< CLIXML" lines to a redirected stderr; only the frames matter here.
        $lines = @($r.Err -split "`r?`n" | Where-Object { $_ -match 'frame' })
        $lines.Count | Should -Be 1
        $lines[0] | Should -BeExactly 'frame 19'
    }
    It '<L>.ps1 output is captured by $x = & launcher' -ForEach $OnePerLauncher {
        $r = Invoke-Launcher $L @('hello', 'a "b"') @{} '$x = & $l @a; "CAPTURED=" + (@($x).Count) + ":" + @($x)[0]'
        $r.Out | Should -Match 'CAPTURED=1:'
        $r.Out | Should -Match 'hello'
    }
    It '<L>.ps1 output goes to a file with >' -ForEach $OnePerLauncher {
        $r = Invoke-Launcher $L @('hello') @{} '& $l @a > $f; "FILE=" + (Get-Content -LiteralPath $f -Raw)'
        $r.Out | Should -Match 'FILE=\["hello"\]'
    }
    It '<L>.ps1 output flows through Tee-Object and Select-String' -ForEach $OnePerLauncher {
        $r = Invoke-Launcher $L @('hello') @{} '& $l @a | Tee-Object -FilePath $f | Select-String hello | ForEach-Object { "MATCH=" + $_.Line }; "TEE=" + (Get-Content -LiteralPath $f -Raw)'
        $r.Out | Should -Match 'MATCH=\["hello"\]'
        $r.Out | Should -Match 'TEE=\["hello"\]'
    }
    It '<L>.ps1 keeps the exit code when the output is captured' -ForEach $ExitCases {
        $r = Invoke-Launcher $L @('x') @{ ECHO_EXIT = $Code } '$x = & $l @a'
        $r.Code | Should -Be $Code
    }
    It '<L>.ps1 prints the first line before Python ends (1 s gap)' -ForEach $OnePerLauncher {
        $p = Start-Launcher $L @('x') @{ ECHO_STREAM = '1' }
        try {
            $sw = [Diagnostics.Stopwatch]::StartNew()
            $null = $p.StandardOutput.ReadLine()
            $p.HasExited | Should -BeFalse
        } finally { $p.WaitForExit(); $p.Dispose() }
    }
}

Describe 'ConvertTo-WindowsArgument' {
    BeforeAll { . (Join-Path $PSScriptRoot '..\..\skills\local-ai-art\scripts\Launch.ps1') }
    It 'follows CommandLineToArgvW rules' {
        ConvertTo-WindowsArgument 'plain' | Should -BeExactly 'plain'
        ConvertTo-WindowsArgument '' | Should -BeExactly '""'
        ConvertTo-WindowsArgument 'a b' | Should -BeExactly '"a b"'
        ConvertTo-WindowsArgument 'C:\p q\' | Should -BeExactly '"C:\p q\\"'
        ConvertTo-WindowsArgument 'say "hi"' | Should -BeExactly '"say \"hi\""'
        ConvertTo-WindowsArgument 'C:\plain\' | Should -BeExactly 'C:\plain\'
        ConvertTo-WindowsArgument 'x\\"y' | Should -BeExactly '"x\\\\\"y"'
    }
}

Describe 'the two Launch.ps1 copies' {
    It 'are byte-identical' {
        $a = Get-FileHash (Join-Path $PSScriptRoot '..\..\skills\local-ai-art\scripts\Launch.ps1')
        $b = Get-FileHash (Join-Path $PSScriptRoot '..\..\skills\tabletop-maps\scripts\Launch.ps1')
        $a.Hash | Should -Be $b.Hash
    }
}

# Train-Lora.ps1 (the detached launcher for `comfy lora train`). A fake "Python" (a .cmd file) stands in for the
# trainer, so nothing here trains, starts ComfyUI or touches a GPU.
# Run in pwsh 7 and Windows PowerShell 5.1:  Invoke-Pester tests\local_ai_art\TrainLora.Tests.ps1
BeforeAll {
    $script:Script = Join-Path $PSScriptRoot '..\..\skills\local-ai-art\scripts\Train-Lora.ps1'
    $script:Root = Join-Path ([IO.Path]::GetTempPath()) ("lart train " + [guid]::NewGuid())
    New-Item -ItemType Directory -Path $script:Root | Out-Null
    $script:Exe = (Get-Process -Id $PID).Path
    # Records its arguments and the two environment variables, writes a line to stderr, exits with FAKE_EXIT.
    $script:Fake = Join-Path $script:Root 'fake python.cmd'
    $lines = @('@echo off',
               'echo %* > "%FAKE_OUT%"',
               'echo %PYTHONIOENCODING% %HF_HUB_OFFLINE% >> "%FAKE_OUT%"',
               'echo a warning on stderr 1>&2',
               'exit /b %FAKE_EXIT%')
    [IO.File]::WriteAllText($script:Fake, ($lines -join "`r`n") + "`r`n", (New-Object Text.ASCIIEncoding))
    $script:Comfy = Join-Path $script:Root 'comfy.py'
    Set-Content -LiteralPath $script:Comfy -Value '# not run'
    function Invoke-Train([string[]] $Extra, [int] $Exit = 0) {
        $env:FAKE_OUT = Join-Path $script:Root ("out " + [guid]::NewGuid() + '.txt')
        $env:FAKE_EXIT = [string]$Exit
        $out = & $script:Exe -NoProfile -ExecutionPolicy Bypass -File $script:Script -Name hero -Python $script:Fake -Comfy $script:Comfy @Extra 2>&1 | Out-String
        return [pscustomobject]@{ Out = $out; Code = $LASTEXITCODE; Recorded = $env:FAKE_OUT }
    }
}
AfterAll {
    Remove-Item -Recurse -Force $script:Root -ErrorAction SilentlyContinue
    Remove-Item Env:\FAKE_OUT, Env:\FAKE_EXIT -ErrorAction SilentlyContinue
}

Describe 'Train-Lora.ps1 in the foreground' {
    It 'runs comfy.py lora train NAME with the trainer environment and returns its exit code' {
        $r = Invoke-Train -Exit 7
        $r.Code | Should -Be 7
        $text = Get-Content -LiteralPath $r.Recorded -Raw
        $text | Should -Match '-I "?[^"]*comfy\.py"? lora train hero'
        $text | Should -Match 'utf-8 1'
    }
    It 'does not die on native stderr output (5.1 turns it into an error with ErrorActionPreference Stop)' {
        $r = Invoke-Train -Exit 0
        $r.Code | Should -Be 0
    }
    It 'with -PidFile, keeps what the trainer printed in train.launch.log next to it' {
        $pidFile = Join-Path (Join-Path $script:Root 'ds hero') 'train.pid'
        New-Item -ItemType Directory -Force -Path (Split-Path $pidFile) | Out-Null
        $r = Invoke-Train -Extra @('-PidFile', $pidFile) -Exit 0
        $r.Code | Should -Be 0
        Get-Content -LiteralPath (Join-Path (Split-Path $pidFile) 'train.launch.log') -Raw | Should -Match 'a warning on stderr'
    }
    It 'keeps non-ASCII output readable in train.launch.log (read as UTF-8, not the console code page)' {
        # comfy.py writes UTF-8 (PYTHONIOENCODING); a path or caption with an accent must not turn into mojibake.
        $text = 'caf' + [char]0xE9 + ' ' + [char]0x5B66 + [char]0x7FD2
        $utf8 = Join-Path $script:Root 'utf8 line.txt'
        [IO.File]::WriteAllText($utf8, $text + "`r`n", (New-Object Text.UTF8Encoding $false))
        $fake = Join-Path $script:Root 'fake utf8 python.cmd'
        [IO.File]::WriteAllText($fake, "@echo off`r`ntype `"$utf8`"`r`nexit /b 0`r`n", (New-Object Text.ASCIIEncoding))
        $pidFile = Join-Path (Join-Path $script:Root 'ds utf8') 'train.pid'
        New-Item -ItemType Directory -Force -Path (Split-Path $pidFile) | Out-Null
        # The console of a fresh window is usually an OEM code page (437, 850...), whatever this test runner has.
        $cmd = "[Console]::OutputEncoding = [Text.Encoding]::GetEncoding(437); " +
               "& '$($script:Script)' -Name hero -Python '$fake' -Comfy '$($script:Comfy)' -PidFile '$pidFile'; exit `$LASTEXITCODE"
        $saved = [Console]::OutputEncoding
        try {
            & $script:Exe -NoProfile -ExecutionPolicy Bypass -Command $cmd 2>&1 | Out-Null
            $LASTEXITCODE | Should -Be 0
        } finally {
            try { [Console]::OutputEncoding = $saved } catch { }
        }
        $log = [IO.File]::ReadAllText((Join-Path (Split-Path $pidFile) 'train.launch.log'), [Text.Encoding]::UTF8)
        $log | Should -Match ([regex]::Escape($text))
    }
    It 'passes a failing exit code through' {
        (Invoke-Train -Exit 3).Code | Should -Be 3
    }
}

Describe 'Train-Lora.ps1 -Detach' {
    It 'writes the new process id to the PID file and returns at once' {
        $pidFile = Join-Path (Join-Path $script:Root 'ds detach') 'train.pid'
        $r = Invoke-Train -Extra @('-PidFile', $pidFile, '-Detach') -Exit 0
        $r.Code | Should -Be 0
        $r.Out | Should -Match 'started Train-Lora.ps1 for hero \(PID \d+\)'
        $rec = Get-Content -LiteralPath $pidFile -Raw | ConvertFrom-Json
        $rec.pid | Should -BeGreaterThan 0
        $rec.created | Should -BeGreaterThan 0
        $rec.image | Should -Match '\.exe$'
        $rec.dataset | Should -Be 'hero'
    }
    It 'the detached process runs the same command' {
        $pidFile = Join-Path (Join-Path $script:Root 'ds detach2') 'train.pid'
        $r = Invoke-Train -Extra @('-PidFile', $pidFile, '-Detach') -Exit 0
        $deadline = (Get-Date).AddSeconds(60)
        while (-not (Test-Path -LiteralPath $r.Recorded) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 300 }
        Test-Path -LiteralPath $r.Recorded | Should -BeTrue
        Get-Content -LiteralPath $r.Recorded -Raw | Should -Match 'lora train hero'
    }
}

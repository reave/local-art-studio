# comfy.ps1 (the launcher) before it hands over to comfy.py. Nothing here starts ComfyUI.
# Run in pwsh 7 and Windows PowerShell 5.1:  Invoke-Pester tests\local_ai_art\Launcher.Tests.ps1
BeforeAll {
    $script:Comfy = Join-Path $PSScriptRoot '..\..\skills\local-ai-art\scripts\comfy.ps1'
    $script:Root = Join-Path ([IO.Path]::GetTempPath()) ("lart launcher " + [guid]::NewGuid())
    New-Item -ItemType Directory -Path $script:Root | Out-Null
    $script:SavedHome = $env:LOCAL_ART_STUDIO_HOME
    $script:Exe = (Get-Process -Id $PID).Path
    function Invoke-Launcher([string] $ProfileJson) {
        $env:LOCAL_ART_STUDIO_HOME = Join-Path $script:Root ("home " + [guid]::NewGuid())
        New-Item -ItemType Directory -Path $env:LOCAL_ART_STUDIO_HOME | Out-Null
        [IO.File]::WriteAllText((Join-Path $env:LOCAL_ART_STUDIO_HOME 'local-ai-art.json'), $ProfileJson, (New-Object Text.UTF8Encoding $false))
        $out = & $script:Exe -NoProfile -ExecutionPolicy Bypass -File $script:Comfy status 2>&1 | Out-String
        return [pscustomobject]@{ Out = $out; Code = $LASTEXITCODE }
    }
}
AfterAll {
    Remove-Item -Recurse -Force $script:Root -ErrorAction SilentlyContinue
    $env:LOCAL_ART_STUDIO_HOME = $script:SavedHome
}

Describe 'comfy.ps1 with a non-Windows profile' {
    It 'says this version supports Windows only, before looking for Python' {
        $r = Invoke-Launcher '{"platform":"linux","stack_dir":"/home/me/ai-art","python":"/home/me/ai-art/venv/bin/python"}'
        $r.Code | Should -Be 2
        $r.Out | Should -Match "platform 'linux', but this version supports Windows only"
        $r.Out | Should -Not -Match 'Python was not found'
    }
    It 'a Windows profile with a missing Python still gets the Python message' {
        $r = Invoke-Launcher ('{"platform":"windows","stack_dir":"' + ((Join-Path $script:Root 'no stack') -replace '\\', '\\') + '"}')
        $r.Code | Should -Be 2
        $r.Out | Should -Match 'Python was not found'
    }
    It 'a profile without platform (legacy) is treated as Windows' {
        $r = Invoke-Launcher ('{"stack_dir":"' + ((Join-Path $script:Root 'no stack') -replace '\\', '\\') + '"}')
        $r.Out | Should -Not -Match 'supports Windows only'
        $r.Out | Should -Match 'Python was not found'
    }
}

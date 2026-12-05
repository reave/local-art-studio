# Builds the share folder and zip: .\tools\build-share.ps1 [--out DIR] [--no-zip] [--package friend|full] [--claude-ai]
# Thin launcher for tools\build_share.py (works in Windows PowerShell 5.1 and PowerShell 7).
# Python: $env:LAS_BUILD_PYTHON if set (a missing file there exits 2, with no fallback), else .venv\Scripts\python.exe in the repo, else python.exe on PATH.
# The leak scan reads image metadata through Pillow, so that Python must be able to `import PIL` (in isolated
# mode, as the build runs it); otherwise this script stops with exit code 2 instead of building a share that was
# not fully checked.
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$py = $env:LAS_BUILD_PYTHON
if ($py -and -not (Test-Path -LiteralPath $py -PathType Leaf)) {
    # an explicit choice that points nowhere is a mistake to report, not a cue to fall back to another Python
    Write-Host "build-share: LAS_BUILD_PYTHON is set but is not a file: $py"
    exit 2
}
if (-not $py) { $py = Join-Path $repo '.venv\Scripts\python.exe' }
if (-not (Test-Path -LiteralPath $py)) {
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if (-not $cmd) { Write-Error 'No Python found (looked for LAS_BUILD_PYTHON, .venv\Scripts\python.exe, then python.exe on PATH).'; exit 2 }
    $py = $cmd.Source
}
$ErrorActionPreference = 'Continue'   # Windows PowerShell 5.1 turns a native command's stderr into an error under 'Stop'
& $py -I -c 'import PIL' 2>$null
$pilExit = $LASTEXITCODE
$ErrorActionPreference = 'Stop'
if ($pilExit -ne 0) {
    Write-Host "build-share: this Python cannot import Pillow (PIL), which the leak scan needs to read image metadata: $py"
    Write-Host 'Use a Python that has it: the repo''s .venv, or set LAS_BUILD_PYTHON to one, or run: pip install Pillow'
    exit 2
}
& $py -I (Join-Path $PSScriptRoot 'build_share.py') build @args
exit $LASTEXITCODE

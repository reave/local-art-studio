# Runs comfy.py with the stack's Python, found through the per-user profile
# (~\.claude\local-art-studio\local-ai-art.json; a legacy config.json is migrated on first run, from this
# skill's folder or from an older zip install of this skill).
# Usage: & "<skill>\scripts\comfy.ps1" <command> [args]
# (No param block on purpose: arguments like --prompt / --loop pass straight through in $args.)
. (Join-Path $PSScriptRoot 'Profile.ps1')
. (Join-Path $PSScriptRoot 'Launch.ps1')
$skill = Split-Path $PSScriptRoot -Parent
$cfg = Get-LartProfile -Skill 'local-ai-art' -LegacyConfig (Get-LartLegacyConfig -SkillDir $skill)
if (-not $cfg) {
    Write-Host "local-ai-art is not set up on this PC yet (no profile)."
    Write-Host "Follow 'Setup' in $skill\SKILL.md (start with: Install-Stack.ps1 -Plan)."
    exit 2
}
# Same message as comfy.py, before looking for a Windows Python that a Linux/macOS profile wouldn't name.
if ($cfg.platform -and $cfg.platform -ne 'windows') {
    Write-Host ("This local-ai-art profile is for platform '{0}', but this version supports Windows only " -f $cfg.platform) -NoNewline
    Write-Host "(Linux and macOS come in a later version). Set up on a Windows PC with Install-Stack.ps1 -Plan."
    exit 2
}
$py = $cfg.python
if (-not $py) { $py = Join-Path $cfg.stack_dir 'ComfyUI_windows_portable\python_embeded\python.exe' }
if (-not (Test-Path -LiteralPath $py)) {
    Write-Host "ComfyUI's Python was not found at $py. The stack may have moved; re-run Install-Stack.ps1."
    exit 2
}
Invoke-SkillPython -Python $py -Script (Join-Path $PSScriptRoot 'comfy.py') -Arguments $args
exit $script:LartExit

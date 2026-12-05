# Runs tabletop.py with the Python named in the per-user profile (~\.claude\local-art-studio\tabletop-maps.json).
# Usage: & "<skill>\scripts\tabletop.ps1" <command> [args]
# (No param block on purpose: arguments like --out pass straight through in $args.)
. (Join-Path $PSScriptRoot 'SetupLogic.ps1')
. (Join-Path $PSScriptRoot 'Launch.ps1')
$skill = Split-Path $PSScriptRoot -Parent
$cfg = Get-TabletopProfile
if (-not $cfg -or -not $cfg.python) {
    Write-Host "tabletop-maps is not set up on this PC yet (no profile)."
    Write-Host "Run: $PSScriptRoot\Setup-Tabletop.ps1 -Plan"
    exit 2
}
$py = [string]$cfg.python
if (-not (Test-Path -LiteralPath $py)) {
    Write-Host "tabletop-maps' Python was not found at $py. It may have moved; run Setup-Tabletop.ps1 -Plan again."
    exit 2
}
Invoke-SkillPython -Python $py -Script (Join-Path $PSScriptRoot 'tabletop.py') -Arguments $args
exit $script:LartExit

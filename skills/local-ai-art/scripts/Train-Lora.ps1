# Thin launcher for `comfy lora train NAME --detach`. The checks, the command line, the resume logic, the log and
# the timing line all live in comfy.py (lart_art\lora\train.py); this script only gives training a fresh process of
# its own, so it keeps running after the agent session that asked for it has gone.
#   -Detach   start this script again through Start-Process (a fresh process, never a long-lived hidden runner:
#             those can fail to start Python with 0xC0000142), write that process's PID to -PidFile, and return.
#             `comfy lora train` then replaces the PID with the trainer's own once it is running, and
#             `comfy lora stop NAME` kills the recorded process tree, but only if its creation time and image still match.
#   (no -Detach)  run `python comfy.py lora train NAME` in this process and wait for it.
# Windows PowerShell 5.1 turns anything a native program writes to stderr (tqdm bars, library warnings) into an
# error record, and with ErrorActionPreference 'Stop' the first such line would kill the run. So this script
# uses 'Continue' and judges the run by the exit code alone.
# This file is plain ASCII on purpose: 5.1 reads a file without a byte-order mark in the ANSI code page.
param(
    [Parameter(Mandatory)][string]$Name,
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$Comfy,
    [string]$PidFile,
    [switch]$Detach
)
$ErrorActionPreference = 'Continue'
$env:PYTHONIOENCODING = 'utf-8'
$env:HF_HUB_OFFLINE = '1'

if ($Detach) {
    $self = (Get-Process -Id $PID).Path   # the PowerShell that is running this: 5.1 or 7
    # Start-Process joins -ArgumentList with spaces and quotes nothing, so quote every value (paths have spaces).
    $argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"",
                 '-Name', "`"$Name`"", '-Python', "`"$Python`"", '-Comfy', "`"$Comfy`"")
    if ($PidFile) { $argList += @('-PidFile', "`"$PidFile`"") }
    # Minimized, not Hidden: a window station-less child is what failed to start Python in an earlier use's runs.
    $p = Start-Process -FilePath $self -ArgumentList $argList -WindowStyle Minimized -PassThru
    if ($PidFile) {
        New-Item -ItemType Directory -Force -Path (Split-Path $PidFile -Parent) | Out-Null
        # The record carries the creation time and image name, so a PID that Windows later hands to another
        # program is never mistaken for this run (comfy lora stop checks both before it kills anything).
        $created = 0; $image = ''
        try { $created = $p.StartTime.ToFileTimeUtc(); $image = ($p.ProcessName + '.exe').ToLower() } catch { }
        $rec = '{{"pid":{0},"created":{1},"image":"{2}","dataset":"{3}"}}' -f $p.Id, $created, $image, $Name
        [IO.File]::WriteAllText($PidFile, $rec, (New-Object Text.UTF8Encoding $false))
    }
    Write-Output "started Train-Lora.ps1 for $Name (PID $($p.Id))"
    exit 0
}

# comfy.py treats this PID as its own (it is the wrapper), not as another run.
$env:LART_TRAIN_WRAPPER_PID = [string]$PID
# What comfy.py prints (and any crash before it reaches its own log) goes to train.launch.log next to the PID file.
if ($PidFile) {
    $launchLog = Join-Path (Split-Path $PidFile -Parent) 'train.launch.log'
    # comfy.py writes UTF-8 (PYTHONIOENCODING), and PowerShell reads a native program's output in
    # [Console]::OutputEncoding, an OEM code page in a fresh window: without this a path with an accent is garbled.
    try { [Console]::OutputEncoding = New-Object Text.UTF8Encoding $false } catch { }
    & $Python -I $Comfy lora train $Name 2>&1 | ForEach-Object { "$_" } | Add-Content -LiteralPath $launchLog -Encoding UTF8
} else {
    & $Python -I $Comfy lora train $Name
}
exit $LASTEXITCODE

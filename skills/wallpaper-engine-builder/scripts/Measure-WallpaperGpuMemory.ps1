<#
.SYNOPSIS
  Read-only: samples the dedicated GPU memory of Wallpaper Engine's processes on the real desk.

.DESCRIPTION
  Reads Windows' "GPU Process Memory" counters (the numbers Task Manager shows as Dedicated GPU memory)
  for wallpaper32/64 and every webwallpaper32/64 (CEF) process, every -IntervalSec for -Seconds, and
  reports peak and mean per process and in total. For a web wallpaper, nearly all of it sits in the one
  webwallpaper64 process started as the CEF GPU process (--type=gpu-process).

  The verdict (withinBudget) compares the web processes' peak with -BudgetMB, else with the profile's
  vram_cap_mb (~/.claude/local-art-studio/wallpaper-engine-builder.json, or under LOCAL_ART_STUDIO_HOME).
  With neither, the report has the peaks and means but no verdict, and budgetNote says how to set the cap.
  There is no built-in cap: agree one with the user after measuring the real desk. The decision itself is
  Get-WeGpuBudgetVerdict in WallpaperEngine.ps1 (tested without GPU counters).

  webPeakMB, the budget figure, is the summed peak of the web wallpaper's CEF processes (webwallpaper32/64),
  without wallpaper64 itself (the app, a few tens of MB). The counters are Windows' own and work on any
  GPU (nvidia-smi is NVIDIA-only and not needed here).

  Measure with the wallpaper applied, the desktop visible (no full-screen app, or Wallpaper Engine pauses
  it), after it has been idle for ~10 s, and once per scene/setting you care about (switch, wait, measure).
  Measure first, then agree the real-desk cap with the user (vram_cap_mb); never guess one. The browser
  test harness reads lower than Wallpaper Engine for the same page (about 75 MB lower on the reference
  project's multi-screen span): measure that gap on your desk and set the harness cap (harness_cap_mb)
  to the real cap minus about twice the gap.

.EXAMPLE
  pwsh -NoProfile -File Measure-WallpaperGpuMemory.ps1 -Seconds 30
.EXAMPLE
  pwsh -NoProfile -File Measure-WallpaperGpuMemory.ps1 -Seconds 30 -BudgetMB <MB>
#>
[CmdletBinding()]
param(
    [int] $Seconds = 20,
    [int] $IntervalSec = 2,
    [int] $BudgetMB     # default: the profile's vram_cap_mb; with neither, no verdict
)
if ($PSVersionTable.PSVersion.Major -lt 7) {
    [Console]::Error.WriteLine("wallpaper-engine-builder needs PowerShell 7 (pwsh). This is Windows PowerShell $($PSVersionTable.PSVersion): install PowerShell 7 (winget install Microsoft.PowerShell) and run this script with pwsh.")
    exit 2
}
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'WallpaperEngine.ps1')
$budgetArgs = @{}; if ($PSBoundParameters.ContainsKey('BudgetMB')) { $budgetArgs.BudgetMB = $BudgetMB }
$null = Get-WeGpuBudgetVerdict -WebPeakMB 0 @budgetArgs   # a bad cap fails now, not after sampling
$procs = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -match '^(wallpaper32|wallpaper64|webwallpaper32|webwallpaper64)$' })
if (-not $procs.Count) { [Console]::Error.WriteLine('Wallpaper Engine is not running.'); exit 2 }

$data = @{}
$totals = [System.Collections.Generic.List[double]]::new()
$n = [math]::Max(1, [math]::Floor($Seconds / [math]::Max(1, $IntervalSec)))
for ($i = 0; $i -lt $n; $i++) {
    $sum = 0
    foreach ($p in $procs) {
        $s = (Get-Counter "\GPU Process Memory(pid_$($p.Id)_*)\Dedicated Usage" -ErrorAction SilentlyContinue).CounterSamples
        $mb = (($s | Measure-Object CookedValue -Sum).Sum) / 1MB
        if (-not $data.ContainsKey($p.Id)) { $data[$p.Id] = [System.Collections.Generic.List[double]]::new() }
        $data[$p.Id].Add($mb); $sum += $mb
    }
    $totals.Add($sum)
    if ($i -lt $n - 1) { Start-Sleep -Seconds $IntervalSec }
}
$rows = @(foreach ($p in $procs) {
    $v = $data[$p.Id]
    $peak = ($v | Measure-Object -Maximum).Maximum
    if ($peak -lt 1) { continue }   # helper processes without GPU memory
    [ordered]@{ name = $p.ProcessName; id = $p.Id; peakMB = [math]::Round($peak, 1); meanMB = [math]::Round(($v | Measure-Object -Average).Average, 1) }
})
$totalPeak = [math]::Round(($totals | Measure-Object -Maximum).Maximum, 1)
# The budget is the web wallpaper's own (CEF) processes; wallpaper64 itself (~65 MB) is the app, there either way.
$webPeak = [math]::Round((($rows | Where-Object { $_.name -like 'webwallpaper*' } | ForEach-Object { $_.peakMB }) | Measure-Object -Sum).Sum, 1)
$report = [ordered]@{
    samples      = $n
    intervalSec  = $IntervalSec
    perProcess   = $rows
    webPeakMB    = $webPeak
    totalPeakMB  = $totalPeak
    totalMeanMB  = [math]::Round(($totals | Measure-Object -Average).Average, 1)
}
$verdict = Get-WeGpuBudgetVerdict -WebPeakMB $webPeak @budgetArgs
foreach ($k in $verdict.Keys) { $report[$k] = $verdict[$k] }
$report | ConvertTo-Json -Depth 4

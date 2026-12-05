<#
.SYNOPSIS
  Read-only host probe for building a Wallpaper Engine web wallpaper: monitors, GPU, OS, theme, locale and
  the Wallpaper Engine install, as one JSON document.

.DESCRIPTION
  Gathers what a web wallpaper cannot see from inside its page:
    - every active monitor: Windows position and size in physical pixels, work area (where the taskbar is),
      scale (effective DPI), refresh rate, rotation, friendly name, HDR (advanced colour) on/off and the
      SDR content brightness, plus the span canvas they form (bounding box, each screen's rect in it,
      bezel x positions, vertical stagger);
    - GPU model, driver, dedicated VRAM (from the driver's registry entry, not Win32_VideoController's
      32-bit AdapterRAM), and nvidia-smi's live memory use when present;
    - CPU, RAM, OS build, dark mode, accent colour, transparency, hardware GPU scheduling;
    - locale, time and date formats, time zone, UI language;
    - Wallpaper Engine: install path (Steam registry, libraries or uninstall entry), version, bundled CEF version, selected settings
      from config.json (fps, layout, resolution, media and audio options...), local projects, and whether
      it is running; optionally the GPU memory its processes use right now.

  It changes nothing: no settings, no files except -OutFile, no registry writes. config.json is only read.
  It never prints monitor serial numbers, the PC name or the Windows user name on its own (paths can still
  contain the user name, e.g. a Steam library under the user's profile).

.PARAMETER OutFile
  Also write the JSON to this file (UTF-8). Without it the JSON goes to stdout only.

.PARAMETER IncludeGpuMemory
  Sample Windows' "GPU Process Memory" counters for Wallpaper Engine's processes (wallpaper32/64 and its
  CEF/web helpers). Takes a few seconds.

.PARAMETER IncludeActiveWallpaper
  Ask the running Wallpaper Engine for the active wallpaper per monitor with its documented read-only
  command `wallpaper64.exe -control getWallpaper -monitor N`. Skipped when Wallpaper Engine is not running.

.PARAMETER WallpaperEngineDir
  Wallpaper Engine's install folder (the one holding wallpaper64.exe), when it isn't found through Steam.
  The WALLPAPER_ENGINE_DIR environment variable works too.
.EXAMPLE
  pwsh -NoProfile -File Get-WallpaperHostInfo.ps1 -OutFile "$env:TEMP\we-host.json"

.EXAMPLE
  pwsh -NoProfile -File Get-WallpaperHostInfo.ps1 -IncludeGpuMemory | Set-Clipboard
#>
[CmdletBinding()]
param(
    [string] $OutFile,
    [switch] $IncludeGpuMemory,
    [switch] $IncludeActiveWallpaper,
    [string] $WallpaperEngineDir
)
if ($PSVersionTable.PSVersion.Major -lt 7) {
    [Console]::Error.WriteLine("wallpaper-engine-builder needs PowerShell 7 (pwsh). This is Windows PowerShell $($PSVersionTable.PSVersion): install PowerShell 7 (winget install Microsoft.PowerShell) and run this script with pwsh.")
    exit 2
}
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'WallpaperEngine.ps1')
$warnings = [System.Collections.Generic.List[string]]::new()
function Try-Get([scriptblock] $Block, [string] $What) {
    try { & $Block } catch { $warnings.Add("${What}: $($_.Exception.Message)"); $null }
}
function Get-RegValue([string] $Path, [string] $Name) {
    try { (Get-ItemProperty -LiteralPath $Path -Name $Name -ErrorAction Stop).$Name } catch { $null }
}

# ---------------------------------------------------------------------------------------------------
# Native display APIs (all read-only): EnumDisplayMonitors / GetMonitorInfo / GetDpiForMonitor for the
# physical rects and scale, QueryDisplayConfig + DisplayConfigGetDeviceInfo for names, refresh, HDR.
# ---------------------------------------------------------------------------------------------------
if (-not ('WeProbe.Displays' -as [type])) {
    Add-Type -Language CSharp -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
namespace WeProbe {
  public class Monitor {
    public string Device; public bool Primary;
    public int X, Y, Width, Height, WorkX, WorkY, WorkWidth, WorkHeight;
    public uint DpiX, DpiY;
  }
  public class Target {
    public string Device; public string FriendlyName; public string DevicePath; public ushort EdidManufacturer, EdidProduct;
    public uint OutputTechnology, Rotation; public double RefreshHz;
    public bool AdvancedColorSupported, AdvancedColorEnabled, WideColorEnforced, AdvancedColorForceDisabled;
    public uint BitsPerColorChannel, ColorEncoding; public double SdrWhiteNits;
  }
  public static class Displays {
    [StructLayout(LayoutKind.Sequential)] struct RECT { public int L, T, R, B; }
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct MONITORINFOEX { public int cbSize; public RECT rcMonitor; public RECT rcWork; public uint dwFlags;
      [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string szDevice; }
    delegate bool MonitorEnumProc(IntPtr h, IntPtr hdc, ref RECT r, IntPtr data);
    [DllImport("user32.dll")] static extern bool EnumDisplayMonitors(IntPtr hdc, IntPtr clip, MonitorEnumProc cb, IntPtr data);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern bool GetMonitorInfo(IntPtr h, ref MONITORINFOEX mi);
    [DllImport("shcore.dll")] static extern int GetDpiForMonitor(IntPtr h, int type, out uint x, out uint y);
    [DllImport("user32.dll")] static extern IntPtr SetThreadDpiAwarenessContext(IntPtr ctx);

    public static List<Monitor> Monitors() {
      // Per-monitor-v2 awareness for this thread only, so rects come back in physical pixels.
      IntPtr old = IntPtr.Zero;
      try { old = SetThreadDpiAwarenessContext(new IntPtr(-4)); } catch { }
      var list = new List<Monitor>();
      try {
        EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, (IntPtr h, IntPtr hdc, ref RECT r, IntPtr d) => {
          var mi = new MONITORINFOEX(); mi.cbSize = Marshal.SizeOf(typeof(MONITORINFOEX));
          if (GetMonitorInfo(h, ref mi)) {
            uint dx = 0, dy = 0; try { GetDpiForMonitor(h, 0, out dx, out dy); } catch { }
            list.Add(new Monitor { Device = mi.szDevice, Primary = (mi.dwFlags & 1) != 0,
              X = mi.rcMonitor.L, Y = mi.rcMonitor.T, Width = mi.rcMonitor.R - mi.rcMonitor.L, Height = mi.rcMonitor.B - mi.rcMonitor.T,
              WorkX = mi.rcWork.L, WorkY = mi.rcWork.T, WorkWidth = mi.rcWork.R - mi.rcWork.L, WorkHeight = mi.rcWork.B - mi.rcWork.T,
              DpiX = dx, DpiY = dy });
          }
          return true;
        }, IntPtr.Zero);
      } finally { if (old != IntPtr.Zero) SetThreadDpiAwarenessContext(old); }
      return list;
    }

    [StructLayout(LayoutKind.Sequential)] struct LUID { public uint Low; public int High; }
    [StructLayout(LayoutKind.Sequential)] struct RATIONAL { public uint N, D; }
    [StructLayout(LayoutKind.Sequential)] struct PATH_SOURCE { public LUID adapter; public uint id, modeIdx, status; }
    [StructLayout(LayoutKind.Sequential)] struct PATH_TARGET { public LUID adapter; public uint id, modeIdx, tech, rotation, scaling;
      public RATIONAL refresh; public uint scanline; public int available; public uint status; }
    [StructLayout(LayoutKind.Sequential)] struct PATH_INFO { public PATH_SOURCE src; public PATH_TARGET tgt; public uint flags; }
    [StructLayout(LayoutKind.Sequential)] struct MODE_INFO { public uint type, id; public LUID adapter;
      [MarshalAs(UnmanagedType.ByValArray, SizeConst = 48)] public byte[] data; }
    [StructLayout(LayoutKind.Sequential)] struct HEADER { public int type; public uint size; public LUID adapter; public uint id; }
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] struct SOURCE_NAME { public HEADER h;
      [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string gdi; }
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] struct TARGET_NAME { public HEADER h; public uint flags, tech;
      public ushort edidMan, edidProd; public uint connector;
      [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 64)] public string friendly;
      [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string path; }
    [StructLayout(LayoutKind.Sequential)] struct ADV_COLOR { public HEADER h; public uint value, encoding, bits; }
    [StructLayout(LayoutKind.Sequential)] struct SDR_WHITE { public HEADER h; public uint level; }
    [DllImport("user32.dll")] static extern int GetDisplayConfigBufferSizes(uint flags, out uint np, out uint nm);
    [DllImport("user32.dll")] static extern int QueryDisplayConfig(uint flags, ref uint np, [Out] PATH_INFO[] p, ref uint nm, [Out] MODE_INFO[] m, IntPtr topo);
    [DllImport("user32.dll")] static extern int DisplayConfigGetDeviceInfo(ref SOURCE_NAME r);
    [DllImport("user32.dll")] static extern int DisplayConfigGetDeviceInfo(ref TARGET_NAME r);
    [DllImport("user32.dll")] static extern int DisplayConfigGetDeviceInfo(ref ADV_COLOR r);
    [DllImport("user32.dll")] static extern int DisplayConfigGetDeviceInfo(ref SDR_WHITE r);

    public static List<Target> Targets() {
      const uint QDC_ONLY_ACTIVE_PATHS = 2;
      uint np, nm;
      var res = new List<Target>();
      if (GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS, out np, out nm) != 0) return res;
      var paths = new PATH_INFO[np]; var modes = new MODE_INFO[nm];
      if (QueryDisplayConfig(QDC_ONLY_ACTIVE_PATHS, ref np, paths, ref nm, modes, IntPtr.Zero) != 0) return res;
      for (int i = 0; i < np; i++) {
        var p = paths[i]; var t = new Target();
        var sn = new SOURCE_NAME(); sn.h.type = 1; sn.h.size = (uint)Marshal.SizeOf(typeof(SOURCE_NAME)); sn.h.adapter = p.src.adapter; sn.h.id = p.src.id;
        if (DisplayConfigGetDeviceInfo(ref sn) == 0) t.Device = sn.gdi;
        var tn = new TARGET_NAME(); tn.h.type = 2; tn.h.size = (uint)Marshal.SizeOf(typeof(TARGET_NAME)); tn.h.adapter = p.tgt.adapter; tn.h.id = p.tgt.id;
        if (DisplayConfigGetDeviceInfo(ref tn) == 0) { t.FriendlyName = tn.friendly; t.DevicePath = tn.path; t.EdidManufacturer = tn.edidMan; t.EdidProduct = tn.edidProd; }
        t.OutputTechnology = p.tgt.tech; t.Rotation = p.tgt.rotation;
        t.RefreshHz = p.tgt.refresh.D == 0 ? 0 : Math.Round((double)p.tgt.refresh.N / p.tgt.refresh.D, 3);
        var ac = new ADV_COLOR(); ac.h.type = 9; ac.h.size = (uint)Marshal.SizeOf(typeof(ADV_COLOR)); ac.h.adapter = p.tgt.adapter; ac.h.id = p.tgt.id;
        if (DisplayConfigGetDeviceInfo(ref ac) == 0) {
          t.AdvancedColorSupported = (ac.value & 1) != 0; t.AdvancedColorEnabled = (ac.value & 2) != 0;
          t.WideColorEnforced = (ac.value & 4) != 0; t.AdvancedColorForceDisabled = (ac.value & 8) != 0;
          t.BitsPerColorChannel = ac.bits; t.ColorEncoding = ac.encoding;
        }
        var sw = new SDR_WHITE(); sw.h.type = 11; sw.h.size = (uint)Marshal.SizeOf(typeof(SDR_WHITE)); sw.h.adapter = p.tgt.adapter; sw.h.id = p.tgt.id;
        if (DisplayConfigGetDeviceInfo(ref sw) == 0) t.SdrWhiteNits = Math.Round(sw.level / 1000.0 * 80.0, 1);
        res.Add(t);
      }
      return res;
    }
  }
}
'@
}

$rotationName = @{ 1 = 'none'; 2 = '90'; 3 = '180'; 4 = '270' }
$techName = @{ '0' = 'VGA'; '4' = 'DVI'; '5' = 'HDMI'; '6' = 'LVDS'; '10' = 'DisplayPort'; '11' = 'DisplayPort (embedded)'; '13' = 'UDI'; '15' = 'Miracast'; '16' = 'Indirect wired'; '17' = 'Indirect virtual'; '2147483648' = 'Internal' }

# ---- Monitors and the span canvas ------------------------------------------------------------------
$monitors = Try-Get { [WeProbe.Displays]::Monitors() } 'monitors'
$targets = Try-Get { [WeProbe.Displays]::Targets() } 'display config'
$screens = @()
if ($monitors) {
    $screens = @(foreach ($m in $monitors) {
        $t = $targets | Where-Object { $_.Device -eq $m.Device } | Select-Object -First 1
        $taskbarEdge = if ($m.WorkHeight -lt $m.Height) { if ($m.WorkY -gt $m.Y) { 'top' } else { 'bottom' } }
                       elseif ($m.WorkWidth -lt $m.Width) { if ($m.WorkX -gt $m.X) { 'left' } else { 'right' } }
                       else { 'none or auto-hide' }
        [ordered]@{
            device       = $m.Device
            name         = if ($t -and $t.FriendlyName) { $t.FriendlyName } else { $null }
            edid         = if ($t) { '{0:X4}:{1:X4}' -f $t.EdidManufacturer, $t.EdidProduct } else { $null }
            primary      = $m.Primary
            windowsRect  = [ordered]@{ x = $m.X; y = $m.Y; w = $m.Width; h = $m.Height }
            orientation  = if ($m.Height -gt $m.Width) { 'portrait' } else { 'landscape' }
            rotation     = if ($t) { $rotationName[[int]$t.Rotation] } else { $null }
            workArea     = [ordered]@{ x = $m.WorkX; y = $m.WorkY; w = $m.WorkWidth; h = $m.WorkHeight }
            taskbarEdge  = $taskbarEdge
            taskbarPx    = [math]::Max($m.Height - $m.WorkHeight, $m.Width - $m.WorkWidth)
            scalePercent = if ($m.DpiX) { [math]::Round($m.DpiX / 96 * 100) } else { $null }
            refreshHz    = if ($t) { $t.RefreshHz } else { $null }
            connection   = if ($t) { $(if ($techName["$($t.OutputTechnology)"]) { $techName["$($t.OutputTechnology)"] } else { "type $($t.OutputTechnology)" }) } else { $null }
            hdr          = if ($t) { [ordered]@{ supported = $t.AdvancedColorSupported; enabled = $t.AdvancedColorEnabled; wideColorEnforced = $t.WideColorEnforced; forceDisabled = $t.AdvancedColorForceDisabled; bitsPerChannel = $t.BitsPerColorChannel; sdrContentWhiteNits = $t.SdrWhiteNits } } else { $null }
        }
    })
}
$span = $null
if ($screens.Count -gt 0) {
    $minX = ($screens | ForEach-Object { $_.windowsRect.x } | Measure-Object -Minimum).Minimum
    $minY = ($screens | ForEach-Object { $_.windowsRect.y } | Measure-Object -Minimum).Minimum
    $maxX = ($screens | ForEach-Object { $_.windowsRect.x + $_.windowsRect.w } | Measure-Object -Maximum).Maximum
    $maxY = ($screens | ForEach-Object { $_.windowsRect.y + $_.windowsRect.h } | Measure-Object -Maximum).Maximum
    $rects = @(foreach ($s in ($screens | Sort-Object { $_.windowsRect.x })) {
        [ordered]@{ device = $s.device; name = $s.name; x = $s.windowsRect.x - $minX; y = $s.windowsRect.y - $minY; w = $s.windowsRect.w; h = $s.windowsRect.h }
    })
    $area = ($rects | ForEach-Object { $_.w * $_.h } | Measure-Object -Sum).Sum
    $box = ($maxX - $minX) * ($maxY - $minY)
    $span = [ordered]@{
        note         = 'Expected "Stretch single wallpaper" canvas in physical px, origin at the bounding box top-left. Confirm with the probe wallpaper (page px x DPR) before building on it.'
        boundingBox  = [ordered]@{ w = $maxX - $minX; h = $maxY - $minY }
        screens      = $rects
        bezelX       = @(for ($i = 1; $i -lt $rects.Count; $i++) { $rects[$i].x })
        visibleShare = if ($box) { [math]::Round($area / $box, 3) } else { $null }
        staggered    = (@($rects | ForEach-Object { $_.y } | Sort-Object -Unique).Count -gt 1) -or (@($rects | ForEach-Object { $_.h } | Sort-Object -Unique).Count -gt 1)
        mixedScale   = @($screens | ForEach-Object { $_.scalePercent } | Sort-Object -Unique).Count -gt 1
    }
}

# ---- GPU --------------------------------------------------------------------------------------------
$gpuClass = 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}'
$gpuReg = Try-Get {
    Get-ChildItem -LiteralPath $gpuClass -ErrorAction SilentlyContinue | Where-Object { $_.PSChildName -match '^\d{4}$' } | ForEach-Object {
        $p = Get-ItemProperty -LiteralPath $_.PSPath -ErrorAction SilentlyContinue
        if ($p.DriverDesc) {
            $mem = $p.'HardwareInformation.qwMemorySize'
            if (-not $mem) { $raw = $p.'HardwareInformation.MemorySize'; if ($raw -is [byte[]]) { $mem = [BitConverter]::ToUInt32($raw, 0) } elseif ($raw) { $mem = $raw } }
            [pscustomobject]@{ name = $p.DriverDesc; vramBytes = $mem }
        }
    }
} 'gpu registry'
$gpus = Try-Get {
    Get-CimInstance Win32_VideoController | ForEach-Object {
        $n = $_.Name
        $reg = $gpuReg | Where-Object { $_.name -eq $n } | Select-Object -First 1
        [ordered]@{
            name            = $n
            driverVersion   = $_.DriverVersion
            driverDate      = if ($_.DriverDate) { $_.DriverDate.ToString('yyyy-MM-dd') } else { $null }
            dedicatedVramMB = if ($reg -and $reg.vramBytes) { [math]::Round([double]$reg.vramBytes / 1MB) } else { $null }
            status          = $_.Status
        }
    }
} 'gpus'
$nvidia = $null
$smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
if ($smi) {
    $nvidia = Try-Get {
        $line = & $smi.Source --query-gpu=name,driver_version,memory.total,memory.used,memory.free,utilization.gpu,power.draw --format=csv,noheader,nounits 2>$null | Select-Object -First 1
        $f = $line -split ',\s*'
        [ordered]@{ name = $f[0]; driver = $f[1]; memoryTotalMB = [int]$f[2]; memoryUsedMB = [int]$f[3]; memoryFreeMB = [int]$f[4]; utilizationPercent = [int]$f[5]; powerW = $f[6] }
    } 'nvidia-smi'
}

# ---- System, theme, locale --------------------------------------------------------------------------
$os = Try-Get { Get-CimInstance Win32_OperatingSystem } 'os'
$cv = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
$cpu = Try-Get { Get-CimInstance Win32_Processor | Select-Object -First 1 } 'cpu'
$cs = Try-Get { Get-CimInstance Win32_ComputerSystem } 'computer'
$pers = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize'
$accentAbgr = Get-RegValue 'HKCU:\Software\Microsoft\Windows\DWM' 'AccentColor'
$accentHex = $null
if ($null -ne $accentAbgr) {   # stored as 0xAABBGGRR
    $v = [uint32]([int64]$accentAbgr -band 0xFFFFFFFF)
    $accentHex = '#{0:X2}{1:X2}{2:X2}' -f ($v -band 0xFF), (($v -shr 8) -band 0xFF), (($v -shr 16) -band 0xFF)
}
$culture = Get-Culture
$hags = Get-RegValue 'HKLM:\SYSTEM\CurrentControlSet\Control\GraphicsDrivers' 'HwSchMode'
$tz = Get-TimeZone

$system = [ordered]@{
    os = [ordered]@{
        caption        = $os.Caption
        version        = $os.Version
        build          = $os.BuildNumber
        ubr            = Get-RegValue $cv 'UBR'
        displayVersion = Get-RegValue $cv 'DisplayVersion'
        architecture   = $os.OSArchitecture
    }
    cpu = if ($cpu) { [ordered]@{ name = $cpu.Name.Trim(); cores = $cpu.NumberOfCores; threads = $cpu.NumberOfLogicalProcessors } } else { $null }
    ramGB = if ($cs) { [math]::Round($cs.TotalPhysicalMemory / 1GB, 1) } else { $null }
    theme = [ordered]@{
        appsDark        = (Get-RegValue $pers 'AppsUseLightTheme') -eq 0
        systemDark      = (Get-RegValue $pers 'SystemUsesLightTheme') -eq 0
        transparency    = (Get-RegValue $pers 'EnableTransparency') -eq 1
        accentColor     = $accentHex
        accentOnTaskbar = (Get-RegValue $pers 'ColorPrevalence') -eq 1
    }
    hardwareGpuScheduling = if ($null -eq $hags) { $null } else { $hags -eq 2 }
    locale = [ordered]@{
        culture        = $culture.Name
        uiCulture      = (Get-UICulture).Name
        shortTime      = $culture.DateTimeFormat.ShortTimePattern
        longTime       = $culture.DateTimeFormat.LongTimePattern
        shortDate      = $culture.DateTimeFormat.ShortDatePattern
        firstDayOfWeek = $culture.DateTimeFormat.FirstDayOfWeek.ToString()
        uses24h        = $culture.DateTimeFormat.ShortTimePattern -cmatch 'H'
        timeZone       = $tz.Id
        utcOffset      = $tz.BaseUtcOffset.ToString()
    }
    batteryOrUps = Try-Get { [bool](Get-CimInstance Win32_Battery -ErrorAction Stop) } 'battery'   # a UPS on USB also reports as a battery
}

# ---- Wallpaper Engine -------------------------------------------------------------------------------
# Find-WallpaperEngineDir (WallpaperEngine.ps1) throws when nothing is found: Try-Get turns that into a
# warning that names the parameter and variable to set, and the report says found: false.
$weInfo = [ordered]@{ found = $false }
$weFound = Try-Get {
    $d = Find-WallpaperEngineDir -WallpaperEngineDir $WallpaperEngineDir
    if ($d) {
        # The Steam library is two levels above steamapps\common\wallpaper_engine; Workshop and the app manifest live there.
        [pscustomobject]@{ dir = $d; library = (Split-Path (Split-Path (Split-Path $d -Parent) -Parent) -Parent) }
    }
} 'wallpaper engine search'
if ($weFound) {
    $dir = $weFound.dir
    $exe = Join-Path $dir 'wallpaper64.exe'
    $cef = Get-ChildItem -LiteralPath $dir -Filter libcef.dll -Recurse -Depth 2 -ErrorAction SilentlyContinue | Select-Object -First 1
    $acf = Join-Path $weFound.library 'steamapps\appmanifest_431960.acf'
    $buildId = if (Test-Path -LiteralPath $acf) { ([regex]::Match((Get-Content -LiteralPath $acf -Raw), '"buildid"\s+"(\d+)"')).Groups[1].Value } else { $null }
    $myProjects = Join-Path $dir 'projects\myprojects'
    $projects = @(); if (Test-Path -LiteralPath $myProjects) { $projects =
        @(Get-ChildItem -LiteralPath $myProjects -Directory | ForEach-Object {
            $pj = Join-Path $_.FullName 'project.json'
            $meta = if (Test-Path -LiteralPath $pj) { Try-Get { Get-Content -LiteralPath $pj -Raw | ConvertFrom-Json } "project.json $($_.Name)" }
            [ordered]@{ folder = $_.Name; title = $meta.title; type = $meta.type; file = $meta.file; modified = $_.LastWriteTime.ToString('s') }
        })
    }
    $workshop = Join-Path $weFound.library 'steamapps\workshop\content\431960'
    # config.json: read only, and only the keys a wallpaper build cares about.
    $cfgPath = Join-Path $dir 'config.json'
    $cfg = $null
    if (Test-Path -LiteralPath $cfgPath) {
        $cfg = Try-Get {
            $c = Get-Content -LiteralPath $cfgPath -Raw | ConvertFrom-Json -AsHashtable
            $profileKey = $c.Keys | Where-Object { $c[$_] -is [hashtable] -and $c[$_].general } | Select-Object -First 1
            $g = $c[$profileKey].general; $u = $g.user
            $pick = 'fps', 'resolution', 'msaa', 'preset', 'postprocessing', 'language', 'mediaintegration', 'audioinputvolume', 'audioinputthreshold',
                    'playbackfullscreen', 'playbackmaximized', 'playbackfocus', 'playbackonbattery', 'playbacksleep', 'pausevram', 'monitordetection',
                    'overridewallpaper', 'overridelockscreen', 'adjustdwmcolormode', 'cefcommandline', 'highprecisiontimer', 'processpriority',
                    'videohardwareacceleration', 'safemode'
            $sel = [ordered]@{}
            foreach ($k in $pick) { if ($u.ContainsKey($k)) { $sel[$k] = $u[$k] } }
            $sel['appRuleCount'] = @($u.apprules).Count
            $sel['audioInputDeviceSet'] = [bool]$u.audioinputdevice
            # The CEF devtools port's key name is not documented; report any key that looks like one.
            $sel['devtoolsLikeKeys'] = @($u.Keys | Where-Object { $_ -match 'devtools|debug|cefport' })
            $wc = $g.wallpaperconfig
            [ordered]@{
                path               = $cfgPath
                settings           = $sel
                layout             = $wc.layout
                layoutNote         = 'Raw value, not documented. Observed on one desk: 1 while "Stretch single wallpaper" was in use, 0 earlier with "Wallpaper per display". Confirm in the app.'
                selectedWallpapers = $wc.selectedwallpapers
            }
        } 'config.json'
    }
    $procs = @(Get-Process -ErrorAction SilentlyContinue | Where-Object {
        $_.ProcessName -match '^(wallpaper32|wallpaper64|webwallpaper32|webwallpaper64|wallpaperservice32|ui32)$' -or
        ($_.Path -and $_.Path.StartsWith($dir, [StringComparison]::OrdinalIgnoreCase)) })
    $weInfo = [ordered]@{
        found         = $true
        installDir    = $dir
        steamLibrary  = $weFound.library
        version       = (Get-Item -LiteralPath $exe).VersionInfo.ProductVersion
        fileVersion   = (Get-Item -LiteralPath $exe).VersionInfo.FileVersion
        steamBuildId  = $buildId
        cef           = if ($cef) { [ordered]@{ path = $cef.FullName; version = $cef.VersionInfo.ProductVersion } } else { $null }
        projectsDir   = $myProjects
        localProjects = $projects
        workshopItems = if (Test-Path -LiteralPath $workshop) { @(Get-ChildItem -LiteralPath $workshop -Directory).Count } else { 0 }
        config        = $cfg
        running       = [bool]($procs | Where-Object { $_.ProcessName -match '^wallpaper(32|64)$' })
        processes     = @($procs | ForEach-Object {
            $p = $_
            $cmd = Try-Get { (Get-CimInstance Win32_Process -Filter "ProcessId=$($p.Id)").CommandLine } "command line $($p.Id)"
            $flags = @(); if ($cmd) { $flags = @([regex]::Matches($cmd, '(?<=\s)--?[A-Za-z][\w-]*') | ForEach-Object Value | Select-Object -Unique -First 25) }
            [ordered]@{
                name = $p.ProcessName; id = $p.Id
                workingSetMB = [math]::Round($p.WorkingSet64 / 1MB); privateMB = [math]::Round($p.PrivateMemorySize64 / 1MB)
                flags = $flags
            }
        })
    }

    if ($IncludeGpuMemory -and $procs.Count) {
        $weInfo['gpuMemory'] = Try-Get {
            $rows = @(foreach ($p in $procs) {
                $s = (Get-Counter "\GPU Process Memory(pid_$($p.Id)_*)\Dedicated Usage", "\GPU Process Memory(pid_$($p.Id)_*)\Shared Usage" -ErrorAction SilentlyContinue).CounterSamples
                $d = ($s | Where-Object { $_.Path -like '*dedicated usage' } | Measure-Object CookedValue -Sum).Sum
                $h = ($s | Where-Object { $_.Path -like '*shared usage' } | Measure-Object CookedValue -Sum).Sum
                [ordered]@{ name = $p.ProcessName; id = $p.Id; dedicatedMB = [math]::Round($d / 1MB, 1); sharedMB = [math]::Round($h / 1MB, 1) }
            })
            [ordered]@{
                note             = 'Windows GPU Process Memory counters (Task Manager''s Dedicated GPU memory column).'
                perProcess       = $rows
                dedicatedTotalMB = [math]::Round((($rows | ForEach-Object { $_.dedicatedMB }) | Measure-Object -Sum).Sum, 1)
            }
        } 'gpu memory counters'
    }

    if ($IncludeActiveWallpaper -and $weInfo.running) {
        $weInfo['activeWallpaper'] = Try-Get {
            # Documented read-only command (help.wallpaperengine.io/en/functionality/cli.html). On WE 2.8.42 it printed
            # nothing to a console or a redirected stdout; config.json's selectedWallpapers above is the reliable source.
            @(for ($i = 0; $i -lt [math]::Max(1, $screens.Count); $i++) {
                $out = & $exe -control getWallpaper -monitor $i 2>&1 | Out-String
                [ordered]@{ monitor = $i; output = $out.Trim() }
            })
        } 'getWallpaper'
    }
}

$result = [ordered]@{
    probe           = 'Get-WallpaperHostInfo'
    probeVersion    = 1
    collectedAt     = (Get-Date).ToString('o')
    displays        = [ordered]@{ count = $screens.Count; screens = $screens; span = $span }
    gpus            = @($gpus)
    nvidiaSmi       = $nvidia
    system          = $system
    wallpaperEngine = $weInfo
    warnings        = @($warnings)
}
$json = $result | ConvertTo-Json -Depth 8
if ($OutFile) { Set-Content -LiteralPath $OutFile -Value $json -Encoding utf8NoBOM; Write-Host "Wrote $OutFile" -ForegroundColor DarkGray }
$json

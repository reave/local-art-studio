# Environment probe: what comes from where

Three read-only sources, plus the user for what none of them can see. Prefer them in this order: host
script (no install needed), probe wallpaper (needs the user to apply it), docs, then ask.

- **Host** = `scripts/Get-WallpaperHostInfo.ps1` (PowerShell 7, Windows APIs, registry, WMI, nvidia-smi,
  Wallpaper Engine's files, all read-only).
- **Page** = the probe wallpaper in `probe/` running inside Wallpaper Engine (on screen, or
  `scripts/Read-ProbeOverCdp.mjs` over the CEF devtools port).
- **Docs** = docs.wallpaperengine.io / help.wallpaperengine.io (see `we-web-api.md`).

Tested in 2026-11 on a Windows 11 PC with Wallpaper Engine 2.8.42 (CEF 146): the host script, the
CDP reader, and the probe page in a test browser with a fake Wallpaper Engine API. This probe page has not
yet run inside Wallpaper Engine itself; the older, smaller project probe it extends (built for the reference
project) has, and its readings are under "Observed" below.

## Contents

- Value matrix
- What a web wallpaper cannot reach at all
- Reading the probe
- Example: what a staggered multi-screen desk reported
- Setup sheet template (keep in the project, e.g. `docs/setup.md`)

## Value matrix

| Value | Source | Notes |
|---|---|---|
| Monitor count, Windows position and size (physical px) | Host | `EnumDisplayMonitors`/`GetMonitorInfo` on a per-monitor-DPI-aware thread |
| Span canvas: bounding box, each screen's rect in it, bezel x, stagger | Host (expected), **Page confirms** | Host computes it from Windows positions; the page's `innerWidth x devicePixelRatio` is what the wallpaper really gets. On the reference desk (three staggered screens) both agreed exactly, stagger included. Field by field: `span-and-layout.md` |
| Where each screen lands inside the page | Page (grid) + user | The probe draws a device-pixel grid with labels and corner markers; the user says which labels sit at each screen's corners. No API tells the page this |
| Per-display page sizes (Wallpaper per display mode) | Page | Two copies of the same size (left and right portrait) are indistinguishable from inside the page: the wallpaper needs a `screen` setting the user sets per copy |
| devicePixelRatio | Page | Was 2 on a 100%-scale desk inside Wallpaper Engine (WE launches CEF with `--force-device-scale-factor`); never assume it equals Windows scaling |
| Windows scale per monitor | Host | effective DPI / 96 |
| Refresh rate per monitor | Host | DisplayConfig target refresh (e.g. 143.981, 59.940) |
| rAF rate inside the page | Page | Which monitor drives rAF in span mode is unverified |
| Wallpaper Engine FPS cap | Host (`config.json` `fps`), Page (`applyGeneralProperties` `fps`) | Docs: the wallpaper must enforce it itself |
| HDR on/off per monitor, bits per channel, SDR content brightness (nits) | Host | DisplayConfig advanced colour + SDR white level. The page's `(dynamic-range: high)` query is not a per-screen answer in span mode |
| Whether a web wallpaper outputs HDR | Nobody | Unverified; assume SDR, give a per-screen brightness setting, test by eye |
| Rotation / portrait | Host | |
| Taskbar edge and thickness per screen | Host | Work area vs monitor rect; auto-hide shows as none |
| Monitor model names, EDID ids | Host | Serial numbers are deliberately not read |
| GPU model, driver | Host, Page | Page: unmasked WebGL renderer string (ANGLE ... Direct3D11) |
| Dedicated VRAM size | Host | Driver registry `HardwareInformation.qwMemorySize` (Win32_VideoController.AdapterRAM caps at 4 GB) |
| VRAM in use now, in total and per WE process | Host (`-IncludeGpuMemory`), `Measure-WallpaperGpuMemory.ps1`, nvidia-smi | Windows "GPU Process Memory" counters = Task Manager's column |
| WebGL2 limits: max texture, samples, float render targets, anisotropy, extensions, highp | Page | |
| WebGPU adapter | Page | Reported, never assumed |
| CPU cores, RAM | Host (exact); Page (`hardwareConcurrency`; `deviceMemory` is capped by the browser) | |
| OS version and build | Host | |
| Dark mode, accent colour, transparency | Host (registry); Page (`prefers-color-scheme` only) | A web wallpaper can't read the accent colour: make it a setting with the host's value as default |
| Locale, 12/24 h, date format, time zone | Host (Windows formats); Page (`Intl`) | The page's `Intl` follows CEF's `--lang`, which can differ from Windows' regional format |
| Wallpaper Engine install path, version, Steam build, CEF/Chromium version | Host | `wallpaper64.exe` file version, `bin\libcef.dll` version |
| WE settings: layout mode, render resolution, MSAA, playback rules, media integration, audio input volume, app-rule count | Host (`config.json`, read only) | `layout` values are undocumented (observed: 1 = stretch, 0 = per display) |
| Active wallpaper per monitor | Host (`config.json` `selectedwallpapers`) | The documented `wallpaper64.exe -control getWallpaper` printed nothing on 2.8.42 |
| WE process flags (e.g. `-halfresolution`) | Host | From process command lines |
| Local projects, Workshop item count | Host | |
| Audio listener: available, array length, calls/s, level of the user's real music | Page | Ask the user to play music; a peak near 0.03 means WE's recording volume is low |
| Which app's audio reaches WE | User + Page | WE records one input device; per-app audio routers (virtual devices from gaming or streaming audio suites) can hide players. Fixed in the reference project by choosing the right recording device in WE |
| Media integration: enabled, fields, playback constants, timeline support per player | Page | Ask the user to play from each player they use |
| Property keys WE sends, including its own extras | Page | WE added `schemecolor`, `wec_brs`, `alignmentfliph`, `audioprocessing`...: ignore unknown keys |
| setPaused events, game stop rules | Page (events), Host (rule count) | Whether a stop unloads or freezes the page: watch the probe's log after a game |
| Local `fetch` of a file in the project | Page | Worked (`file://`) |
| Cross-origin network fetch | Page, only when the user turns on "Test a network fetch" | Off by default, so the probe makes no network traffic. The reference project's Atom feed fetch worked |
| localStorage / IndexedDB / quota | Page | |
| RGB plugins (LED, iCUE) | Page | `wallpaperPluginListener.onPluginLoaded` |
| Monitor physical size, bezel width | User or the spec sheet | Only needed to hide content exactly behind bezels; usually unnecessary |
| Which copy is "left" in per-display mode, taste, goals | User | |

## What a web wallpaper cannot reach at all

From inside the page: the monitor layout and positions, the Windows accent colour, HDR state per screen,
GPU memory and VRAM size, the OS build, Wallpaper Engine's install path and settings (other than fps), the
PC or user name, other apps, and the file system beyond its own folder and files the user picks through a
`file`/`directory` property. It cannot write files. The host script covers the first group. A value the
wallpaper needs at run time (e.g. the PC's name on a sign) can be written next to it by the installer
(for example a small `host.json` or `.txt` file) and fetched locally.

## Reading the probe

- On screen: the panel repeats across the page so each screen shows one. Set **Show > Full JSON** in the
  wallpaper's settings to see everything (raise **Text size** if needed).
- Over CDP: the user sets **CEF devtools port** (Settings > General, bottom; e.g. 8080) once. Then
  `node scripts/Read-ProbeOverCdp.mjs --port 8080 --out probe.json`. `--list` shows the pages; `--expr`
  evaluates any read-only expression in any wallpaper (e.g. your own build's debug handle).
- Console: lines starting `WE_PROBE ` carry the JSON.
- The probe keeps its last result in `localStorage['we-probe']`.

## Example: what a staggered multi-screen desk reported

The span page matched the Windows bounding box exactly, with each screen at its
Windows offset; taskbar on every screen; WebGL2 with `EXT_color_buffer_float`, anisotropic 16, `MAX_SAMPLES`
8; ANGLE on Direct3D 11; local fetch worked; audio 128 values about 30 times a second; media constants
`PLAYBACK_STOPPED: 0, PLAYBACK_PLAYING: 1, PLAYBACK_PAUSED: 2`. Wallpaper Engine ran the web process with
`-halfresolution` (its `resolution: half` setting) while the page still reported full-size device px;
what that flag changes for web wallpapers is unverified.

## Setup sheet template (keep in the project, e.g. `docs/setup.md`)

```markdown
# Desk setup (Get-WallpaperHostInfo <date>, probe <date>)
| Screen | Model | Mode | HDR | Windows rect | Canvas rect | Taskbar |
|---|---|---|---|---|---|---|
Span canvas: <w>x<h> device px (page <css w>x<css h> at DPR <n>). Bezels at x = ... Visible share <n>%.
GPU: <model>, <VRAM> GB, driver <v>. Budget for this wallpaper: <MB> dedicated.
Wallpaper Engine <version>, CEF <version>, fps cap <n>, layout <mode>, projects folder <path>.
Theme: dark <yes/no>, accent <#hex>. Locale <culture>, <12/24> h, time zone <id>.
Audio: device <name>, peak with music <n>. Media: players that report <list>.
Unverified: <list, each with the test that settles it>.
```

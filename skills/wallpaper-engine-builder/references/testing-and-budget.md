# Testing, budget, install and real-desk checks

## Contents

- Test layers
- Budget (the reference project, all features on, High)
- Calibrating the guard's thresholds
- Install and verify
- Real-desk checklist (give the user the rows that apply)
- Multi-monitor and OLED rules

## Test layers

| Layer | Tool | What it covers |
|---|---|---|
| Unit | Vitest (+ jsdom where needed) | layout/view selection, loop clock and seam maths, property schema and parsing, audio processor (AGC, beat, silence), media state machine, feed parsing (RSS + Atom fixtures), time formats, mover paths, figure registry |
| Browser | Playwright on a Chromium already on the PC (ask before downloading a browser) | boot with zero console errors, the WE API fake (all listeners), every setting live, loop seam, each scene's rendering, context loss + restore, scene-switch hitches, no per-frame allocation, calm zones (taskbar; OLED if a screen is OLED), perf |
| Opt-in VRAM | Playwright + Windows counters (`VRAM=1`) | real dedicated GPU memory of the test browser's GPU process at the span size |
| Pester | Pester 5/6 | install and feed-cache PowerShell scripts |
| Real desk | the user, with a checklist | what a browser can't: true layout, HDR, real audio and media, WE's overhead, driver reset, game rules |

Run browser tests at the **real span size**: viewport = the page's CSS size, `deviceScaleFactor` = the
probe's DPR (at DPR 2 the viewport is half the span's device size each way). Give each worktree its own `PORT`
so parallel threads don't collide (another checkout's server answering on the default port runs your
tests against the wrong build), and rebuild the harness bundle before Playwright.

### Tests that paid for themselves

- **Loop seam**: render frame 0 and frame LOOP with frozen clocks: identical; frame LOOP-1 vs 0 differs no
  more than any neighbouring pair.
- **Frozen frame**: freeze the wall and performance clocks, switch audio reactions, visualizer and media off
  (they hold state), draw the same instant ~240 times so smoothed levels settle, then `readPixels`. Use it
  for crops, before/after diffs and quality checks of memory cuts.
- **Calm zones** (taskbar, and OLED if a screen is OLED): mean luminance of the bottom 48 px of each
  screen and, on an OLED, its ~200 px next to a bezel stays under a threshold, with and without full audio.
- **OLED static check** (if a screen is OLED): over a loop, no bright block on it holds one brightness.
- **Placement**: figures and movers never overlap boards or text; figures stay 40 px from bezels.
- **Context loss**: `WEBGL_lose_context` lose + restore brings the scene back with no console errors.
- **Switch hitch**: worst frame while switching scenes < 50 ms.
- **The regression guard** (`regression-guard.md`): an approved list per scene with frozen frames, asset
  checks on every cut, one motion check per smooth-motion technique, and the video memory budget, all run
  by `npm run guard`. It catches what the tests above can't: the user's approved details coming back
  broken in a later art round.

### Flaky timing tests

First-frame, cold-start and switch-hitch tests failed under load (a game running,
other threads' builds and browsers, CPU near 80%), and the untouched baseline failed them too (first frame
4.7-5.0 s vs < 3 s quiet; worst switch frame 70 ms vs < 50 ms). Before treating a timing failure as real,
rerun it alone on a quiet machine and compare with the previous commit in the same session; note the load
in the report. GPU timing at 30 fps reads high because the GPU clocks down: assert the GPU budget on a
60 fps run.

## Budget (the reference project, all features on, High)

| Measure | Budget | Achieved |
|---|---|---|
| Dedicated GPU memory, web process (`webPeakMB`, Task Manager's column) | the cap agreed with the user after measuring (`vram_cap_mb`) | harness 570-690 MB per scene; real desk 426-717 MB |
| GPU time per frame | ~4 ms | 0.8-3.4 ms |
| CPU main thread per frame | 3 ms | ~0.25 ms |
| First frame | 3 s | ~1.8-2.4 s on a quiet PC |
| Scene switch, worst frame | 50 ms | 18-46 ms on a quiet PC |
| Heap growth over 600 frames | ~0 | < 0.05 MB |
| Paused or stopped | no work | rAF returns at once |

**The harness reads lower than the real desk.** Wallpaper Engine's CEF adds its own overhead: on a
multi-screen span with a high-end GPU, the harness read about 75 MB less than the real desk for the same
page. Measure the gap on your own desk (the same build and scene in the harness and on the desk with
`scripts/Measure-WallpaperGpuMemory.ps1`), then set the harness cap `harness_cap_mb` = `vram_cap_mb`
minus about twice that gap (that project's came out about 10% under the real cap). Budget against the
desk reading, not the harness.

### Choosing the cap

Measure before picking a number, and pick it from headroom, not habit. No script assumes a cap: until
one is agreed, the profile's `vram_cap_mb` stays `null` and Measure-WallpaperGpuMemory reports peaks with
no verdict.

1. Total VRAM: Get-WallpaperHostInfo's `gpus[].dedicatedVramMB` (from the driver registry, any GPU). On
   NVIDIA, `nvidia-smi --query-gpu=name,memory.total,memory.used --format=csv` also shows what is in use
   (nvidia-smi is NVIDIA-only).
2. Desktop baseline with the wallpaper running: the per-process `\GPU Process Memory(*)\Dedicated Usage`
   counters (Windows' own, on any GPU; dwm alone can be several GB on a large multi-monitor span), plus
   an allowance for a browser playing video (roughly 0.5-1.5 GB).
3. What else shares the card: games do not compete when "Other application fullscreen" pauses the wallpaper
   and per-game Application rules stop it (check `apprules` in WE's config.json, read-only). Local AI tools
   (ComfyUI) can fill the whole card while they render.
4. Keep the cap a small share of what is left (the reference project's cap was about 6% of the memory
   left free on a high-end card). Agree the number with the user and save it with
   `Update-WebProfile -Set @{ vram_cap_mb = <MB> }` (it keeps the profile's other keys); scripts never
   assume one.
5. Measure the harness-to-desk gap and set `harness_cap_mb` = `vram_cap_mb` minus about twice the gap
   (`Update-WebProfile -Set @{ harness_cap_mb = <MB> }`).

**How the caps relate.** `vram_cap_mb` is checked on the real desk against Measure-WallpaperGpuMemory's
`webPeakMB`. `harness_cap_mb` is the same limit for harness readings. The guard's per-scene budgets in
`approved/budget.json` are harness readings recorded per scene, each under `harness_cap_mb`; the guard
fails a scene that reads above its budget + 5% (`regression-guard.md`).

What a bigger cap buys: 2x plates (a full-span RGBA layer is width x height x 4 bytes at 1x, about 4 MB per
megapixel of bounding box, and four times that at 2x), longer
animation cycles, and the next scene kept resident so a switch does not rebake. What it costs: more to decode
after a game's stop rule ends (watch first frame), and more decoded image data in system memory.

### Where video memory goes (a large multi-screen span)

~63 MB is the browser before the page; ~250 MB the page's own canvas surfaces (about four page-sized
buffers); the rest is yours: the HDR scene target (RGBA16F, 108 MB as an atlas), the emissive target
(54 MB), bloom (18 MB), layer textures (~145 MB), the figure atlas and signs. Cuts that worked, largest
first: half-resolution glow with mips only where needed (-118 MB), no depth/stencil on the context
(-79 MB), plates as their own slices instead of a bake canvas (~-70 MB), the screen atlas for the scene
target (-18 MB), trimmed slices (-17 MB). Cuts that did nothing: `alpha: true`; lazily uploading textures
that are never drawn (ANGLE allocates on first draw anyway); keeping ImageBitmaps instead of textures
(bitmaps are GPU-resident too).

### Measuring

- Harness: Windows `\GPU Process Memory(pid_<gpu pid>_*)\Dedicated Usage` for the test browser's GPU
  process (pid from CDP `SystemInfo.getProcessInfo`), idle on a scene ~8 s, max of 3 samples.
- Real desk: `scripts/Measure-WallpaperGpuMemory.ps1 -Seconds 30`. Its `webPeakMB` is the budget figure:
  the summed peak of the web wallpaper's CEF processes (`webwallpaper32`/`webwallpaper64`; the CEF GPU
  process holds nearly all of it), without `wallpaper64`'s own few tens of MB. Measure each scene and the
  heaviest settings.
- A GPU memory ledger in the harness (bytes noted at allocation, dropped at free) explains where it goes.

## Calibrating the guard's thresholds

A checker that cries wolf gets ignored, so calibrate before you trust it:

1. **Run every check on the real assets and look at every flag on the frames** before setting or
   believing a threshold. The reference project's first pass flagged a cyan rim light as green spill, a
   nod's turnaround as a glitch and a red jacket as the lit headphone ring; each was a checker bug, fixed
   by measuring the right thing (a spike is a cell against its neighbours' mean, so a turnaround passes;
   jitter is the step-to-step change, so easing passes; a ring is found by its own colour).
2. **Baseline, don't fail everything.** Record the current assets as a baseline with their open failures
   as known (`guard baseline`), so the guard blocks new regressions without blocking every re-cut. A known
   failure stays non-blocking only while it gets no worse.
3. **Approve only on the user's words.** Switch an asset to approved (`guard approve ... --by --said`)
   only on the user's own typed words in chat; that approved version is what later cuts are compared with.
4. **Tighten freely, loosen only with the user's OK.** Record a known flake rather than loosening a limit.
5. **Prove a refactor by identical output.** A change that should not alter the picture must leave every
   walker position over the loop and every frozen frame identical.
6. **Watch for checks that can't fail.** A part missing from every cell passes a per-cell consistency
   check; duplicate cells (two identical frames, then a big step) read as a bob that holds and jumps and
   need the step-pattern checks (jitter, pop); grain left on makes every "still" check fail. Add the
   comparison or turn the noise off rather than loosening the limit.

## Install and verify

From a scene's first recorded approval (`approved/`), install only through the guard. Run every command
here from the project folder; `<skill>\scripts\` is this skill's scripts folder:

1. `npm run guard` (must pass; failures the user hasn't approved block).
2. `pwsh -NoProfile -File <skill>\scripts\Install-Guarded.ps1 -Name <folder> -Repo <project>`: refuses
   uncommitted changes, reruns the guard, builds, backs up the installed build, installs, hash-checks
   every file, tags the commit.
3. Undo with `pwsh -NoProfile -File <skill>\scripts\Restore-Wallpaper.ps1 -Name <folder>` (`-List` shows kept
   builds; `-Repo <project>` is optional and defaults to the current git root, which sets the default
   backup root, as for Install-Guarded). After a **failed** guarded install, run the exact `-To '<folder>'`
   command the error prints instead (it names `-BackupRoot` and `-ProjectsRoot`, so it runs from any
   folder): a plain Restore would bring back an older build.
4. The user re-applies the wallpaper (WE keeps the old page until then): select it in Wallpaper Engine's
   main window under Installed (local projects: My Wallpapers; wording may differ on your build).
5. One owner installs; parallel threads don't install different branches over each other.

Before a scene's first recorded approval (or for the probe), from the project folder: build,
`pwsh <skill>\scripts\Install-Wallpaper.ps1 -Source dist -Name <folder> -WhatIf`, then for real (the user's
OK the first time), then `pwsh <skill>\scripts\Test-InstalledWallpaper.ps1 -Source dist -Name <folder>` must
say `same: true`. The plain
installer mirrors (files not in the build are deleted unless listed in `-Keep`, so pass the profile's
`install_ignore`) and keeps no backup: there is no undo without the guarded flow.

## Real-desk checklist (give the user the rows that apply)

| Check | How | Pass when |
|---|---|---|
| Probe | Probe wallpaper in span and per-display | sizes and DPR recorded; the grid shows where screens land |
| Alignment | Horizon and rooflines across bezels | lines meet; nothing important behind a bezel |
| Seam | Watch two loop seams (even minutes at :00) with audio off | no pop |
| Settings | Every setting in WE's panel | right labels and defaults, conditions hide/show, all live without reload |
| Audio | Silence, quiet and loud music, bass, a sine sweep, each player the user uses | rest in silence, gentle pulse, AGC evens levels, every player drives it |
| Media | Each player; pause, stop, long and Japanese titles, no cover, media off | the board follows each state |
| HDR (if a screen has HDR) | HDR on and off for that screen | brightness value recorded for each |
| Memory | `Measure-WallpaperGpuMemory.ps1` over 10 min, each scene | within budget and flat |
| Game rules | Start and quit a game on the stop list | stops (GPU 0), returns within 3 s at the right loop point |
| Recovery | Lock/unlock, sleep/wake, monitor off/on | recovers by itself |
| Driver reset | Win+Ctrl+Shift+B | rebuilds itself without re-applying |
| OLED (if a screen is OLED) | 5 min of silence on the OLED | nothing bright static; calm zones calm |
| Clock | Minute change, midnight, 12/24 h, locale | correct |
| Endurance | Overnight | memory flat, no drift |

## Multi-monitor and OLED rules

- Span: the page covers the Windows bounding box; on a staggered desk part of it is never seen (24% in
  the reference project). Don't render the unseen parts.
- Per-display: each copy needs its `screen` setting; the wall clock keeps copies in step.
- Mixed SDR/HDR: SDR content on the HDR screen is placed at Windows' SDR content brightness; provide a
  per-screen brightness setting and record the user's value.
- LCD screens glow in large flat dark areas: give dark areas texture or a gradient, not flat black.
- OLED (if a screen is OLED): nothing bright and static; widgets on the other screens by default, or
  drifting slowly; keep true black black (grain and dither skip zero); calm the ~200 px next to a bezel
  and the taskbar band.

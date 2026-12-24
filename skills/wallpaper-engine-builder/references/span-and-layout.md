# Span and screen layout

How a spanning web wallpaper sees the user's screens, how to read that layout without screenshots, how to
lay art out across staggered screens and bezels, and how to repair a span Wallpaper Engine has lost.
"Observed" lines come from one multi-screen desk on Wallpaper Engine 2.8.x; verify them on your build.

## Contents

- Reading the span
- Span or per display
- Staggered screens, bezels and mixed screens
- Span lost: what it looks like and the fix
- Verifying the span

## Reading the span

Run the read-only host probe and read two parts of its JSON:

```powershell
pwsh -NoProfile -File scripts/Get-WallpaperHostInfo.ps1 -OutFile <scratch>\host.json
```

- `displays.screens[]`: one entry per active monitor, with `windowsRect` `{x, y, w, h}` in Windows'
  virtual-screen coordinates (physical px, origin at the primary screen's top-left, so screens left of
  or above it have negative x or y), plus `scalePercent`, `refreshHz`, `rotation`, `orientation`,
  `taskbarEdge`/`taskbarPx` and `hdr`.
- `displays.span`: the canvas a "Stretch single wallpaper" page is expected to get:
  - `boundingBox` `{w, h}`: the smallest rectangle round every screen, in physical px;
  - `screens[]` `{x, y, w, h}`: each screen's rect inside that canvas (origin at the bounding box's
    top-left, sorted left to right);
  - `bezelX`: the canvas x where each screen after the first begins;
  - `visibleShare`: the share of the bounding box any screen shows (below 1 on a staggered desk);
  - `staggered` (screens at different y or of different heights) and `mixedScale` (different Windows
    scale per screen).

The canvas origin in Windows coordinates is the top-left of the screens' `windowsRect`s: the smallest x
and the smallest y over all screens. Keep that point; the span-lost check below compares against it.

**Reconcile with the probe.** The host numbers are what Windows reports; the probe wallpaper (`probe/`)
reports what the page really gets. Page CSS size x `devicePixelRatio` should equal `boundingBox`. If they
differ, the probe wins. `devicePixelRatio` can be 2 at 100% Windows scale inside Wallpaper Engine (it starts
CEF with `--force-device-scale-factor`), so read it from the probe and never derive it from Windows
scaling. Save the result as the profile's `span` (`{width, height, screens: [{x, y, w, h, rotation}],
dpr}`, with `Update-WebProfile -Set @{ span = ... }`) and in the project's setup sheet.

Wallpaper Engine's own state for the span is in its `config.json`, which the host probe reports read-only
as `wallpaperEngine.config.layout` (the raw value, with a `layoutNote`) and
`wallpaperEngine.config.selectedWallpapers` (one entry per monitor). See **Span lost** below.

## Span or per display

- **Stretch single wallpaper** (span): one page covers the bounding box, each screen at its Windows
  offset. Observed `layout` value: 1.
- **Wallpaper per display**: each screen runs its own copy of the page at that screen's size. Observed
  `layout` value: 0. Copies stay in step only if time comes from the wall clock, and two copies of the
  same size can't tell themselves apart, so the wallpaper needs a `screen` setting the user sets per copy
  (Auto, Span, then one value per screen, e.g. Left/Center/Right on a three-screen desk).
- Both `layout` values are undocumented: confirm in the app which mode is in use before relying on them.

| State | `layout` | `selectedwallpapers` | What the desk shows |
|---|---|---|---|
| Span (Stretch single wallpaper) | `1` (observed) | `Monitor0`..`MonitorN`, every one the same `index.html` (observed) | one page across every screen |
| Wallpaper per display | `0` (observed) | per screen (not recorded; verify on your build) | each screen its own copy; if only one screen shows it, the others may just have nothing applied (not a lost span): apply it to them in the app |
| Span lost | `null` (observed) | a single `Monitor1` (observed) | one screen shows the wallpaper, the others Windows' picture or the old wallpaper |

## Staggered screens, bezels and mixed screens

Wallpaper Engine lays a span out by **pixel resolution, not physical size**. Everything below follows from
that.

- **Staggered screens.** On a desk where one screen sits lower or is shorter than its neighbours (for
  example a wide landscape screen between two tall portrait screens, its top some way below theirs), the
  bounding box is as tall as the tallest stack and parts of it are never seen (`visibleShare` below 1).
  Draw only the screen rects (`span.screens`) and never render the unseen parts; an atlas of just the
  screens' rects saves memory and stops bloom bleeding between screens.
- **Bezels.** The canvas has no gap where the bezels are: a line that crosses a bezel continues on the next
  screen at the next pixel, while the eye expects it to have travelled the bezel's width. Level lines
  survive; slanted lines look broken. Keep horizons, rooflines and waterlines level where they cross a
  bezel, and keep faces, text, the clock and figures (40+ px) clear of bezels. Bezels are good places to
  hide a mover's wrap-around. If the design needs bezel compensation, leave a strip of the art unused at
  each `bezelX` by design (the user measures the bezel width; nothing reports it).
- **Vertical alignment.** A horizon at one canvas y lines up physically only if Windows' display
  arrangement matches the desk. Ask the user to drag the screens in Windows' display settings to match the
  real desk (their change, not yours; rule 2), then re-run the host probe.
- **Mixed pixel density or scale.** The span is in physical px whatever the Windows scale, so the same
  canvas size looks larger on a lower-density screen. Keep anything that must read as one object inside
  one screen, and size text per screen.
- **Taskbars.** `taskbarEdge`/`taskbarPx` per screen: keep a calm band there (the bottom 48 px on a
  bottom taskbar) and keep widgets out of it.
- **Seams between plates.** Generate one plate per screen rect and remap each so shared lines (horizon,
  waterline, parapet) meet at the same canvas y either side of a bezel (`art-pipeline.md`).

## Span lost: what it looks like and the fix

**Symptom:** with a spanning wallpaper applied, only one screen shows it and the others show Windows'
own picture or the old wallpaper. If **every** screen shows Windows' picture instead, it is not a lost
span: a stop rule has paused Wallpaper Engine (while a stop rule pauses WE, the desktop shows Windows' own
wallpaper; `pitfalls.md`).

**First confirm in the app which mode is in use** (the table above): one screen showing in per-display
mode is not this problem.

**Where the span lives.** Wallpaper Engine's `config.json` (in its install folder, the one
Find-WallpaperEngineDir finds; Get-WallpaperHostInfo reports the file as `wallpaperEngine.config.path`)
has one top-level key per Windows user, holding that user's `general` settings. The span is at
`<windows user>.general.wallpaperconfig`. The shape observed on a working multi-screen span:

```json
"wallpaperconfig": {
  "layout": 1,
  "profile": {},
  "selectedwallpapers": {
    "Monitor0": { "file": "<wallpaper_engine>/projects/myprojects/<folder>/index.html" },
    "Monitor1": { "file": "<wallpaper_engine>/projects/myprojects/<folder>/index.html" },
    "Monitor2": { "file": "<wallpaper_engine>/projects/myprojects/<folder>/index.html" }
  }
}
```

Each `selectedwallpapers.MonitorN` entry is an object whose `file` is the absolute path of the project's
`index.html` (observed with forward slashes). In span mode every monitor key names the same file. Keys
are numbered from `Monitor0`, one per screen; which number is which screen is not documented, and in span
mode it doesn't matter. Other keys may appear in an entry on other builds: keep whatever is there.

**The broken state observed:** Wallpaper Engine saved `layout: null` with a single
`selectedwallpapers.Monitor1` entry, and only one screen showed the wallpaper. The cause was probably a
re-apply in Wallpaper Engine's window with one monitor selected (no script had written that block);
unconfirmed.

**Read first, change nothing.** Run Get-WallpaperHostInfo and compare `wallpaperEngine.config.layout` and
`selectedWallpapers` with the shape above, and `span.boundingBox` with the screens.

**Try the app first.** Ask the user to choose **Stretch single wallpaper** at the top of Wallpaper
Engine's main window and apply the wallpaper again. If that brings the span back, stop here.

**The repair** (only with the user's OK for this case; rule 3):

1. Tell the user what will change and that Wallpaper Engine will be stopped for a minute.
2. **Stop Wallpaper Engine** first (the user quits it from the tray icon, or, with their OK, stop
   `wallpaper64`), and check that no `wallpaper32`/`wallpaper64` process is left. **Never edit
   `config.json` while Wallpaper Engine runs**: it rewrites the file from memory when it exits, so the
   edit is lost, or worse, half of it is.
3. **Back up `config.json`** beside itself with a timestamp (`config.json.bak-<yyyyMMdd-HHmmss>`) and tell
   the user where it is.
4. Edit only `<windows user>.general.wallpaperconfig`: set `layout: 1` (span), and give every screen a
   `selectedwallpapers.Monitor0` to `MonitorN` entry (N = screen count - 1) with the same `file` as the
   one entry that is left. Leave every other key in the file exactly as it was (the user's app rules live
   there). Check that the file still parses as JSON (`Get-Content config.json -Raw | ConvertFrom-Json`)
   before going on; if it doesn't, put the backup back.
5. Start Wallpaper Engine again (or ask the user to).
6. Verify (below). If it is still wrong, stop Wallpaper Engine, put the backup back, and tell the user.
   If it works, keep the backup and tell the user where it is; it is the only way back to the old file.

## Verifying the span

- **The window.** Wallpaper Engine draws a spanning web wallpaper in a window observed as
  `WPEDesktopCEFWindow` (name and rect unconfirmed on other builds; verify on yours). Its window rect
  should equal the span: origin at the canvas origin above (the
  smallest x and y of the screens' `windowsRect`s), size `span.boundingBox`. Get-WallpaperHostInfo does
  not report this window, so read it with this read-only snippet (it only enumerates windows and reads
  their rects; it matches the name as a class or a title, because which one it is hasn't been confirmed):

```powershell
Add-Type -Language CSharp -TypeDefinition @'
using System; using System.Collections.Generic; using System.Runtime.InteropServices; using System.Text;
public static class WeCefRect {
    public delegate bool EnumProc(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc f, IntPtr l);
    [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr p, EnumProc f, IntPtr l);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] static extern IntPtr SetThreadDpiAwarenessContext(IntPtr ctx);
    public struct RECT { public int Left, Top, Right, Bottom; }
    public static List<string> Find(string name) {
        var found = new List<string>();
        IntPtr old = SetThreadDpiAwarenessContext(new IntPtr(-4));   // per-monitor aware: physical px
        try {
            EnumProc check = (h, l) => {
                var c = new StringBuilder(256); var t = new StringBuilder(256);
                GetClassName(h, c, 256); GetWindowText(h, t, 256);
                if (c.ToString() == name || t.ToString() == name) {
                    RECT r; GetWindowRect(h, out r);
                    found.Add(String.Format("class={0} title={1} x={2} y={3} w={4} h={5}",
                        c, t, r.Left, r.Top, r.Right - r.Left, r.Bottom - r.Top));
                }
                return true;
            };
            EnumWindows((h, l) => { check(h, l); EnumChildWindows(h, check, IntPtr.Zero); return true; }, IntPtr.Zero);
        } finally { if (old != IntPtr.Zero) SetThreadDpiAwarenessContext(old); }
        return found;
    }
}
'@
[WeCefRect]::Find('WPEDesktopCEFWindow')
```

  No output means no such window: Wallpaper Engine isn't running, the wallpaper isn't a web wallpaper, or
  your build names the window differently (then look for a large window owned by a `wallpaper64` or web
  helper process with any window inspector).
- **The page.** With the probe (or your build's debug handle over the CEF devtools port), page CSS size x
  `devicePixelRatio` equals `span.boundingBox`.
- **The desk.** Every screen shows its part of the wallpaper, lines meet across bezels, and the probe's
  device-pixel grid labels sit where the setup sheet says.

# wallpaper-engine-builder (a Claude skill)

A skill that teaches Claude how to design, build, install and test a **Wallpaper Engine web wallpaper**
(one HTML page with WebGL2, audio and media reactions, user settings, multi-monitor layouts). It covers
the whole path: learning your screens and PC, mockups, the engine, generated art, the budget, installing
the wallpaper and testing it on your real desk. It was distilled from a real multi-monitor wallpaper
project.

What you get (it teaches the engine; `starter/` is a small working wallpaper to copy into your own project repo):

- `SKILL.md`: the workflow, hard rules and the Wallpaper Engine API facts Claude codes against.
- `references/`:
  - `we-web-api.md` (API facts with doc links), `environment-probe.md` (where each fact about your PC
    comes from, and a setup sheet template), `span-and-layout.md` (screens, bezels, the span-lost fix);
  - `engine-architecture.md`, `art-pipeline.md` (art routes and generator options), `ground-map.md`
    (measuring a painting before anything moves over it), `smooth-motion.md` (how smooth Workshop
    wallpapers animate painted art: mesh-warp rigs, soft masks, desynced loops, fixing frame jumps);
  - `regression-guard.md` (keeping approved details from coming back broken: approved lists, asset
    checks, frozen frames, motion checks, guarded install with undo), `testing-and-budget.md` (tests,
    the GPU memory budget, the real-desk checklist), `pitfalls.md`, and `glossary.md` (terms).
- `probe/`: a small read-only wallpaper that shows what Wallpaper Engine gives a web wallpaper on your PC
  (page size, pixel ratio, WebGL limits, audio, media, settings).
- `scripts/`: PowerShell 7 scripts for Windows: `WallpaperEngine.ps1` (shared discovery and profile
  helpers), `Get-WallpaperHostInfo.ps1` (host probe), `Measure-WallpaperGpuMemory.ps1`,
  `Test-InstalledWallpaper.ps1`, `Install-Wallpaper.ps1`, `Install-Guarded.ps1` and
  `Restore-Wallpaper.ps1`; plus `Read-ProbeOverCdp.mjs`, a Node script that reads the probe over
  Wallpaper Engine's devtools port.
- `profile.example.json`: the keys of your per-user profile, with placeholder values.

## Requirements

- **Wallpaper Engine** (Steam, Windows only) to run and test the result.
- **PowerShell 7** (`pwsh`) on that Windows PC for the scripts.
- **Node 22+** for the probe reader and for building a wallpaper (esbuild, Vitest, Playwright).
- Building and browser testing also work on macOS and Linux; installing and real-desk testing need the
  Windows PC.

Nothing in the skill costs money, and its first rule is that nothing may: art and animation are made
locally and free through the local-ai-art skill (ComfyUI on your GPU), a sibling skill in the same
local-art-studio plugin, when it is installed (install the plugin, then follow local-ai-art's Setup).
Without it you get code-drawn art only: no generated plates, sprites or walker clips, and your project
has to provide its own asset checker for the regression guard. A hosted
generator is used only if you pick one and it costs nothing: if it could bill, Claude doesn't use it, and
it asks only when it can't tell.

## Install the skill

**As a Claude Code plugin** (if you got the whole `local-art-studio` repository): in Claude Code run
`/plugin marketplace add <path or git URL of the repository>`, then
`/plugin install local-art-studio@local-art-studio`. That installs this skill and its sibling local-ai-art
(the free local art route) together.

**Claude apps (claude.ai, desktop):** Settings > Capabilities (or Features) > Skills > upload
`wallpaper-engine-builder.zip`. The zip contains one folder, `wallpaper-engine-builder/`, with `SKILL.md`
inside it, which is the layout the upload expects. Code execution must be enabled for Claude to run the
scripts.

**Claude Code:** unzip so the folder sits at `~/.claude/skills/wallpaper-engine-builder/` (all your
projects) or `<project>/.claude/skills/wallpaper-engine-builder/` (one project). Claude picks it up the
next session; ask for a Wallpaper Engine wallpaper, or type `/wallpaper-engine-builder`.

**Keep only one copy.** If you used a zip copy before and move to the plugin, delete the old
`~/.claude/skills/wallpaper-engine-builder/` folder once the plugin works (and the same for any project
copy). Don't keep both: Claude Code loads the old folder and the plugin at the same time, as two skills
with the same name, and either may answer. Your profile
(`~/.claude/local-art-studio/wallpaper-engine-builder.json`) stays either way.

## Run the probe yourself

From the skill folder, on the Windows PC with Wallpaper Engine:

```powershell
pwsh -NoProfile -File scripts/Get-WallpaperHostInfo.ps1 -IncludeGpuMemory -OutFile host.json
```

That reads (never changes) your monitors, span canvas, HDR state, GPU and VRAM, theme, locale and the
Wallpaper Engine install and settings, and writes them as JSON. If Wallpaper Engine isn't found through
Steam, add `-WallpaperEngineDir "<folder with wallpaper64.exe>"` or set `WALLPAPER_ENGINE_DIR`.

To see what a wallpaper sees from inside Wallpaper Engine, install the probe wallpaper (preview with
`-WhatIf` first):

```powershell
pwsh -NoProfile -File scripts/Install-Wallpaper.ps1 -Source probe -Name we-probe -WhatIf
pwsh -NoProfile -File scripts/Install-Wallpaper.ps1 -Source probe -Name we-probe
```

The scripts need the projects folder Wallpaper Engine creates for its own wallpapers
(`projects\myprojects`): if it doesn't exist yet, create one wallpaper in Wallpaper Engine first, or pass
`-ProjectsRoot`. Then pick "WE environment probe" under Installed in Wallpaper Engine. Its panel shows the
readings; the wallpaper's settings switch to the full JSON. To read it from a terminal, set **CEF devtools port** in
Wallpaper Engine (Settings > General) to e.g. 8080 and run:

```powershell
node scripts/Read-ProbeOverCdp.mjs --port 8080 --out probe.json
```

The probe makes no network requests unless you turn on its "Test a network fetch" setting. Delete the
`we-probe` folder from Wallpaper Engine's `projects\myprojects` when you're done.

## Profile

Facts about your PC (screens, VRAM cap, installed wallpapers, standing rules) live in one per-user file,
`~/.claude/local-art-studio/wallpaper-engine-builder.json`, never in the skill. Setup writes it after the
first measurements; `profile.example.json` shows every key with placeholder values, and SKILL.md ("The
profile") says what each one does.

## Safety

- Read-only: `Get-WallpaperHostInfo.ps1`, `Measure-WallpaperGpuMemory.ps1`, `Test-InstalledWallpaper.ps1`,
  `Read-ProbeOverCdp.mjs` and the probe wallpaper.
- Scripts that write, all supporting `-WhatIf`, none touching Wallpaper Engine's `config.json` or stopping
  it, none pushing anything:
  - `Install-Wallpaper.ps1` writes only inside Wallpaper Engine's `projects\myprojects\<Name>` folder and
    refuses any other target. It mirrors the build: files in the folder are overwritten, and files that
    aren't in the build are deleted unless listed with `-Keep`. It keeps **no backup**, so there is no
    undo.
  - `Install-Guarded.ps1` writes that projects folder, a backup folder (`-BackupRoot`, the profile's
    `backup_root`, or `installs` beside the project repo) and a local git tag in your project. It backs
    up the installed build first, so `Restore-Wallpaper.ps1` can undo it.
  - `Restore-Wallpaper.ps1` writes the projects folder and the same backup folder (it backs up the current
    build before putting an old one back).
- Use the guarded pair whenever you want undo. If a guarded install fails, run the exact restore command
  its error prints, not a plain restore.
- The host probe does not read monitor serial numbers, the PC name or the user name. Paths in its output
  (e.g. a Steam library under your user folder) can still contain your user name: check the JSON before
  you share it.

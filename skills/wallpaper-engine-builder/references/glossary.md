# Glossary

Short definitions of terms the skill uses; the reference named after each says more.

| Term | Meaning |
|---|---|
| AGC | Automatic gain control: each audio band is divided by its recent peak (falling over ~8 s, with a floor), so quiet and loud music move the scene alike (`engine-architecture.md`, Audio) |
| approved (scene, item) | An item in `approved/<scene>.json` the user approved in their own typed words, recorded with who, when and the words. A scene counts as approved from its first recorded approval; from then on every install is guarded (SKILL.md rule 12, `regression-guard.md`) |
| atlas | One texture or render target holding several rects packed side by side (e.g. only the screens' rects of a span, with gutters) instead of the whole bounding box |
| bake | Drawing static art once (canvas 2D, or from painted plates) into textures when a scene loads, one screen rect at a time; the frame loop only samples them |
| calm zone | An area kept dim and nearly still: the taskbar band of each screen and, on an OLED screen, the strip next to a bezel |
| cell, strip | A strip is one PNG holding a walk or loop cycle as a row of frames; each frame is a cell |
| crossers | Ground-map walkers that cross side to side along one floor line (e.g. a pavement across every screen) instead of walking through the perspective. The reference project's keys: `feetY` (the line), `k` (their scale), `speedPx` (px a second), `gait` (stride cycles a second), `x0`..`x1` (off-screen start and end) and `trips` (`dir` 1 left to right or -1, `t0`, `kind`) |
| `far`, `fade` | `far.z` is the depth where walkers appear and vanish; they fade into the haze over the last `fade` depth units before it, never in the open street |
| frozen frame | A frame drawn through the engine's own draw at a fixed loop time with clocks frozen, compared pixel by pixel with a saved PNG |
| ground map | The measured perspective, floors, doors and occluders of one painted plate, as data (`ground-map.md`) |
| guard | The project's `npm run guard`: every check (asset checks, approved list, unit tests, frozen frames, motion, video memory). It must exit non-zero on any failure |
| harness | The same bundle in a desktop browser with a fake Wallpaper Engine API, for tests and debugging |
| `harness_cap_mb` | The video memory cap for harness readings: `vram_cap_mb` minus about twice the harness-to-desk gap you measured (`testing-and-budget.md`) |
| `install_ignore` | Files the wallpaper (or a helper) writes in its installed folder at run time. Each entry is a path relative to the wallpaper folder, one file per entry, no wildcards; `\` and `/` and letter case don't matter (`Data\State.json` = `data/state.json`). The guarded installer keeps them, the installed-copy check skips them; pass the same list to the plain installer's `-Keep` |
| k (`perPxBelowHorizon`) | The ground map's height scale: a standing person is k x (feet y - horizon y) px tall |
| `kind` | In a ground map's `floors` and `occluders`, the entry type (`ground-map.md`, Format). On a path or a crosser trip, which walker makes the trip: the values are your engine's own (the reference project used indices 0, 1, 2... into its walker list) |
| mesh-warp rig | A figure's one painting on a grid mesh moved by a few weighted bones, instead of generated frames (`smooth-motion.md`) |
| MRT | Multiple render targets: one draw writes two targets at once (here the HDR scene colour and the emissive target bloom is made from) |
| plate | A painted background image, normally one per screen rect, plus a half-size glow plate |
| `polish-loop` | A local-ai-art command that drops a clip's duplicate last frame and blends its tail into frame 0 to hide a loop seam (seconds, no GPU) |
| projection constant 1000 | In `x = vp.x + X * 1000 / z`, 1000 acts as a fixed focal length in px. X, z, `worldHeight` and `camera` share one world unit you choose (only ratios matter); depth z is in that unit, and lanes and `far.z` are too |
| slice | A layer texture trimmed to its painted pixels plus a small margin |
| span | "Stretch single wallpaper": one page over the bounding box of every screen, each at its Windows offset (`span-and-layout.md`) |
| stand cell | A real standing frame from a walker's own clip, shown when the walker stops (never a mid-stride cell); local-ai-art's `cut-cycle` records it as `stand_cell` in the strip's map |
| `vram_cap_mb` | The real-desk video memory cap, agreed with the user after measuring; compared with Measure-WallpaperGpuMemory's `webPeakMB`. `null` until then (no verdict) |
| `webPeakMB` | Measure-WallpaperGpuMemory's budget figure: the summed peak dedicated GPU memory of the web wallpaper's CEF processes (`webwallpaper32`/`webwallpaper64`), excluding `wallpaper64` itself (the app, a few tens of MB) |
| `wind(t)` | One shared, loop-exact, bounded function that drives every sway so things lean together |
| `zOf`, `dz` | A ground-map path point `{ lane, zOf: place, dz }`: on that lane, at the named place's depth plus `dz` depth units |

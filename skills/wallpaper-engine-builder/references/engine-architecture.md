# Engine architecture

What worked in a real multi-scene, audio-reactive reference project, generalised. Numbers are from its
large multi-screen span on a high-end desktop GPU; scale them to your desk.

## Contents

- Stack
- Page, canvas and screens
- Time and loops
- Scenes
- Layers (static art) and baking
- Frame pipeline
- Sprites and figures
- Reactive lights, signs and boards
- Water and weather
- Audio processing
- Media and feed
- Settings
- Resilience
- Harness
- Motion components (from the smooth-motion study)

## Stack

Plain ES modules bundled with esbuild into `dist/main.js`, one WebGL2 context, no framework (three.js adds
weight the design doesn't use). Vitest for unit tests, Playwright for browser tests. A `__HARNESS__`
build flag compiles debug handles and memory bookkeeping out of the production bundle.

```
src/core      layout (screens, span vs single view), loop clock, props schema, seeded rng, time formats
src/gl        context, programs (parallel compile), textures, render targets, memory ledger
src/render    pipeline (HDR scene + emissive targets, bloom, finish), layers, sprites, particles, water, signs
src/bake      canvas baking helpers, painted plates, figure/sprite baking, cel shading, normals
src/audio     processor (bands, AGC, beat), simulator for the harness
src/media     now-playing state machine
src/feed      RSS/Atom parse + source
src/figures   figure registry (+ pose variants), people/vehicle sprites
src/scenes    registry + manager; one folder per scene: world.js (geometry), bake.js, draw.js, boards.js, index.js
harness/      index.html + we-fake.js (fake WE API), panel.js (settings), test pages per subsystem
tools/        build.mjs, gen-project-json.mjs, serve.mjs, install/feed scripts, plates/*.py (art processing)
```

## Page, canvas and screens

- Size the canvas backing store in **device pixels** (`innerWidth * devicePixelRatio`); CSS size 100%.
  Debounce resize 150 ms (a monitor rearrangement fires dozens of resizes).
- Context `{ depth: false, stencil: false }` saved 79 MB of video memory on that span. `alpha: true`
  changed nothing. `desynchronized: true` saved ~100 MB in a test page but may tear and is untested in CEF.
- Define the world in canvas coordinates of the span (Get-WallpaperHostInfo's `span.boundingBox`,
  confirmed by the probe; `span-and-layout.md`) with a `SCREENS` list of rects from the setup sheet.
  `viewFromPage(pageW, pageH, screenSetting)` returns span or single-screen views: the exact span size
  means span, one screen's size means that screen, anything else fits the main screen. A `screen` setting
  (Auto, Span, then one value per screen, e.g. Left/Center/Right on a three-screen desk) is needed for
  per-display mode, where two same-size copies can't tell themselves apart.
- Draw only the screen rects. The reference project packed its screens into one HDR target as an atlas (128 px
  gutters, about 12% fewer pixels than the bounding box), which also stopped bloom bleeding across bezels.
- Bezels: slanted lines that cross a bezel look broken (the bezel hides a strip the picture doesn't skip);
  level lines survive. Keep faces, text and the clock off bezels.

## Time and loops

- One master loop (120 s worked) driven by the **wall clock**: `t = (Date.now() % LOOP) / LOOP`. Copies
  in per-display mode, a resume after a game stop rule and a reload all land on the same frame; the seam
  falls on every even minute.
- Everything periodic completes a whole number of cycles per loop. Movers (boats, cars, trains, walkers)
  cross once (or n times) per loop; hide each wrap-around behind an occluder, a bezel or off-screen, and
  fade near calm zones and bezels so nothing pops.
- No run-time randomness: seeded streams (mulberry32) for generation and motion, so frames 0 and LOOP are
  identical (a browser test checks it).
- FPS: read `fps` from `applyGeneralProperties` and return early from rAF callbacks that aren't due.
  While paused, draw nothing.

## Scenes

- A registry of scene modules, each `{ id, label, bake(ctx), init(gl, baked), draw(frame), dispose() }`;
  the `scene` combo is built from the registry. A new scene is one folder plus one registry line.
- The manager owns switching: bake the next scene in steps that yield (`await ctx.yield()` between
  layers), compile shaders with `KHR_parallel_shader_compile`, upload textures in chunks, cross-fade, then
  dispose the old scene. Every frame of a switch stayed under 50 ms on a quiet PC.
- Hand `bake()` the current properties so the first bake already has the user's choices. Settings that
  only change a sprite (e.g. which figure) swap live without re-baking.
- An epoch counter cancels in-flight bake/init/fade work when a rebuild starts (a context restore
  mid-switch).

## Layers (static art) and baking

- Each static depth layer (sky, far city, mid, near, foreground) is baked once per scene per screen rect,
  from code (canvas 2D) or from painted plates (a PNG per screen rect), into textures.
- Bake one screen at a time: a full-span 2x bake would have needed ~520 MB.
- Upload, then close the ImageBitmaps (`bitmap.close()`, `retain: false`): keeping sources for a context
  restore held ~325 MB of system memory, and keeping ImageBitmaps instead of textures saved no video
  memory, because bitmaps are GPU-resident too. On a context restore, re-bake instead.
- Glow (emissive) layers at half resolution, stored 0-1 in 8 bit and multiplied by a `glowGain` uniform to
  become HDR (an 8-bit canvas can't hold values above 1).
- Mipmaps only where a layer is sampled minified (e.g. the far city reflected in water).
- Trim slices to their painted pixels plus a 4 px margin.
- Painted plates: load each as its own slice (`createImageBitmap(blob, { premultiplyAlpha: 'none' })`);
  never replay them through a bake canvas (that cost ~70 MB more in the GPU process).

## Frame pipeline

1. Scene pass into an RGBA16F target plus an emissive R11F_G11F_B10F target (MRT: multiple render
   targets, one draw writes both): layers back to front,
   custom geometry through one `drawCustom` hook (water, weather, signs, sprites, movers).
2. Bloom from the emissive target: a down/up-sample chain from quarter resolution; composite gain
   normalised over the levels so it doesn't blow out.
3. Finish: tone map, grade, vignette, light grain and dither that **skip pure black** (OLED true black),
   per-screen brightness trim (SDR content on an HDR screen can look dimmer; the reference project exposed
   `centerbrightness`).
4. No per-frame allocation in steady state (preallocated typed arrays, reused buffers).

## Sprites and figures

- Figures, people and vehicles are baked sprites with an anchor (feet or waterline at `ax, ay`), drawn as
  quads. A registry lists figures; pose variants per scene (`figurePose(id, 'desk' | 'ledge' | 'bench')`)
  let the same character sit differently. The figure setting is built from the registry so more can be
  added (the reference project shipped two figures to choose from).
- Idle motion without re-drawing: hair sway as a UV shift in the sprite shader, weighted from 0 at the hair
  root to 1 at the tip (a shear would slide bangs across the face); headphone rings or small lights that
  pulse with the bass. A head "nod" bob squashed painted faces; the ring glow carries the beat instead.
- Walkers: see `art-pipeline.md` (real frames, not bending tricks).

## Reactive lights, signs and boards

- Collect lights from the art: for painted plates a script finds lit windows, neon strips, signs and lamps
  (emissive = bright and saturated pixels) and writes them to a JSON next to the plates; the engine
  animates those, not invented positions.
- Window switching over the loop; treble sparkle on ~3% of windows.
- Audio blinks: a seeded 10-20% of lit windows each follow one smoothed equaliser bin and flash past their
  own threshold, at most a quarter at once, scaled by a "neon reacts" setting; exactly as baked in silence.
- Neon side lines: dim at rest, swell with their bin, breathe ±10% at 1-2 cycles per loop in silence (on
  an OLED screen, if there is one, nothing bright may stay static). Soft halo sprites around strips read
  as blobs: avoid them.
- Clock, feed and now playing are **part of the scene** (a rooftop board, a billboard, a wall clock),
  drawn into small sign canvases that re-render only when the minute, track or line changes.
- Limits that kept it calm: nothing larger than 5% of a screen changes brightness by more than 35%; beat
  pulses at most ~5 a second.

## Water and weather

- Water: reflect the baked city (sampled from its mip chain), ripple distortion, scrolling flow; the bass
  adds ripple strength. Puddles: masked reflection plus rain ripples.
- A weather combo (rain, snow, dust, clear) plus an amount slider, all live. Particles in a shader (three
  depths and sway for snow; fast near-horizontal grit for dust; streaks for rain). Snow caps only while it
  snows (they follow scene geometry, so turn them off for painted plates unless the plate has masks).
  Frost on glass: a mask per pane from the art, drawn over the room through the glass, from each pane's
  sill up, kept light. Turning a feature off must remove its work, not just hide it.

## Audio processing

Register once at load even if the features are off; return at once when unused. The callback only stores
each packet with a timestamp; the render loop draws audio one packet behind real time, cosine-eased
between the two nearest packets, so ~30 packets a second move smoothly at 60 fps. Steps: clamp; mono =
(L+R)/2; bands (bass 0-3, low-mid 4-11, mid 12-31, treble 32-63, level); automatic gain control (AGC) per
band (recent peak falling over 8 s, with a floor); envelopes (rise 40 ms, fall 150-300 ms); beat when bass
passes 1.35x its 1 s average, at most every 180 ms; ease to zero in silence. The reference project had to
lower the silence level to 0.0005 and the AGC floor to 0.01, because real music peaked at ~0.035 with WE's
recording volume at 50, and to detect beats on the normalised bass. Levels depend on the recording device
Wallpaper Engine listens to and its volume: measure the user's level with the probe before tuning, and if
a player doesn't move the audio, check WE's recording device first (`environment-probe.md`).

## Media and feed

- Now playing: a small state machine over the five media listeners. Pause dims, stop hides or dims per a
  setting, no timeline means no bar, long and CJK titles render, missing art shows a neutral tile, media
  off shows an unlit sign, and turning media off clears the last track.
- Feed: RSS/Atom parse; direct fetch first, a local cache file (written by a scheduled PowerShell task) as
  the fallback; user lines from a text setting; offline never shows an error.

## Settings

- One schema module lists every property (key, label, type, default, range/options, condition, order). It
  generates `project.json`, parses incoming values, and drives the harness settings panel and URL
  parameters (`?weather=snow`). Unknown keys are ignored.
- A typical set: scene, figure (+ style), weather + amount, puddles, water, bloom + strength, grain, clock
  (+ 12/24 h, date), visualizer (+ style), audio reactive + sensitivity, neon reacts / breathes, now
  playing (+ idle behaviour, album colours), feed (+ lines, addresses), accent colour, screen, per-screen
  brightness, OLED care, render quality.

## Resilience

- On `webglcontextlost`, call `preventDefault()`; on `webglcontextrestored`, rebuild the scene. Deleting a
  program whose parallel compile was still running made Chrome's GPU process raise GL_INVALID_VALUE
  later: wait for the compile before deleting.
- Hold no state a stop or reload would lose (time comes from the clock; settings arrive again at load).
- Test a real driver reset (Win+Ctrl+Shift+B) on the desk; the browser can only simulate it with
  `WEBGL_lose_context`.

## Harness

`harness/index.html` loads the same bundle with `we-fake.js`: fake property listener calls (from URL
parameters and a settings panel toggled with S), simulated audio (bands, beats, a sweep), a media loop,
and a debug handle (a `ready` promise, `drawAt(wall, perf)` for frozen frames, the GPU memory ledger,
manager state). Serve on a configurable `PORT` so parallel worktrees don't collide.

## Motion components (from the smooth-motion study)

- `src/render/rig.js`: a figure's painting as a ~48x48 grid mesh; the vertex shader samples a weights
  texture (R head, G chest, B eye mask) and applies the bones (head rotation about a neck pivot plus a
  drop for a nod; chest lift about the seat line for breath); weight 0 never moves; the fragment shader
  cross-fades an eyes-closed image through the eye mask. Drawn through the pipeline's MRT path like
  sprites. A loop-exact blink schedule from a seeded random.
- Masked warps in the layer shader: an `opts.warp` mask (R sway, G water) at half resolution; sway uses
  the shared `wind(t)`, water a three-phase flow scroll.
- One audio follower (`audFollow`: k 14, floor 0.04) whose smoothed bass/mid/bins feed lanterns, bands,
  blinks, LEDs and steam density; `state.audioSmooth` exposes it for the motion checks.
- Weather extras that cost nothing when off: rain beads on glass and splash rings (`state.stats.splashes`
  counts them), light shafts from the plate's lamp list, grain in the finish pass.
- Parallax is a property that defaults to off.
- Every one of these exposes what the guard needs (`docs/motion-contract.md`): a counter, a property, a
  rig file or an exported function.

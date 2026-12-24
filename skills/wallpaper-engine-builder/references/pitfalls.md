# Pitfalls (each one happened in the reference project)

Check this list before you call anything done. Format: what went wrong → what fixed it.

## Contents

- Art and composition
- Regression guard
- Engine
- Process

## Art and composition

- **Walkers trading places with a doppelganger**: two separately generated stride frames never match →
  one image-to-video clip per walker, walking in place on green, cut into a 12-20 cell strip
  (`art-pipeline.md`).
- **Feet backwards**: mirrored legs for the second step turned the shoes round → don't mirror parts of a
  body; mirror a whole strip only for walkers going the other way.
- **Bending one pose into a stride** read as a trick, and at 16% width the legs became a stalk → real
  frames; if you must narrow, never below ~45%.
- **Feet sliding, frantic legs**: the leg cycle ran ~4x faster than the ground covered → pace one stride
  cycle to the distance moved.
- **Floating feet**: a sliver of gap between soles and the walkway → remove empty rows under the feet and
  sink them ~5 px into the surface; screenshot the feet at 1:1.
- **Pose doesn't fit the seat**: a floor-sitting figure on a ledge had its feet hovering in front of the
  wall → a pose made for that seat.
- **Wrong scale**: figures too big, walkers too small beside a seated figure → size against something in
  the scene (a door, a lamp post, customers); standing ≈ 1.37x seated; show 3 options; one scale per scene.
- **A head bob squashed painted faces** → don't move hard cut-out heads; rig the figure or carry the beat
  in a light.
- **Seams between plates**: horizon, rail or parapet at different heights either side of a bezel → remap
  each plate so shared lines meet; check both bezel edges at 1:1.
- **Black glass round monitors and a dark band under a window**: the window was keyed with box cut-outs and
  only down to a guessed line → key to the painted sill with tight cut-outs; a glass mask per pane.
- **Frost that read as a filter** → a faint even haze plus thin edge blooms, drawn only through the glass
  mask, rising from each pane's own sill.
- **Black or fringed rims on cut-outs** → clear colour under zero alpha, bleed edges, consistent
  premultiplication, padded cells; inspect over bright green.
- **Halo sprites on neon strips read as blobs** → crisp strips that react in brightness, no soft halos.
- **Neon reaction invisible**: +20% on lines already saturated by tone mapping and bloom showed nothing →
  rest the lines lower and swell from there; expose the amount as a setting.
- **Code-drawn figures and buildings looked "voxel" and vector next to painted references** → decide the
  art route early and show a generated sample first.
- **Background people that don't match the hero figure** → the same style block, generated after the hero
  is approved.

- **Walkers floating, changing size, clipping signs** in a painted scene → they used the code-drawn
  perspective; measure a ground map on the painting first (horizon, height scale, floors, doors,
  occluders) and check every path in a frame strip (`art-pipeline.md`, "Ground map first").
- **People popping in and out in the open, zooming in from the screen edge** → appear and vanish only
  far off in haze, behind a wall edge or through a door; never a fade mid-street.
- **Vanishing mid-shop** → walk them to the back and round a real wall edge; redraw props in front of them.
- **A cut-out head slid up and down, or a body scaled to breathe** → not generated nod frames either
  (they ghosted over the body hole and showed black edges): a mesh-warp rig on the one painting, weight 0
  on the bench and legs, feathered weights, underlap at joins (`smooth-motion.md`).
- **Loops that visibly repeat or seam** → 2-3 desynced loops per figure, ping-pong for breath and sway,
  periods that divide the wallpaper loop.
- **Everything swaying independently** → one shared `wind(t)` drives every sway.
- **A head bob locked to raw audio jittered** → audio drives lights and particles through one smoothed
  follower (k 12-16, with a floor); a bob gets only a small accent behind a slider.
- **Walk strips with a jump, spike or seam** → re-pick the loop from the source clip and even the timing
  with local optical-flow in-betweens; regenerate only if no cut passes.
- **A mesh bend on walkers' upper bodies** added distortion → dropped; the generated strip already moves.
- **Approved details regressing between art rounds** (a prop's shape, a ring, floating feet) → the regression
  guard: an approved list per scene, asset checks on every cut, frozen frames, `npm run guard` before every
  install, guarded install with undo (`regression-guard.md`).
- **An approval taken from a relayed message** → only the user's own typed words count; ask them.

## Regression guard

- **A checker that cries wolf gets ignored**: the first asset checks flagged a cyan rim light as green
  spill, a nod's turnaround as a glitch and a red jacket as the lit headphone ring → look at every flag on
  the frames before setting a threshold; baseline today's known failures instead of failing everything
  (`testing-and-budget.md`, calibrating).
- **A part missing in every cell** (a prop that lost the same piece in each frame of a re-cut) passes a
  per-cell consistency check → only the comparison with an approved, whole version catches it; approve
  assets on the user's words so that comparison exists.
- **Another worktree's test server** answered the browser tests on the default port (Playwright's
  `reuseExistingServer`) → a port per checkout (derive one from the folder path).
- **Duplicate cells in a nod strip** (two identical frames, then a big step) read as a bob that holds and
  jumps → check the step pattern (jitter, pop) before installing a strip.
- **Film grain made every "still" check fail**: grain changes every pixel every frame → turn it off in any
  comparison across time, and test grain separately (pure black stays black, calm zones calm).
- **A breathing patch that carried part of the bench**: a figure's breathing frames included slices of the
  bench back, so the bench shimmered and a thin gap opened at the patch's edge at the breath peak → keep
  moving parts inside the figure (a mask, or a rig with weight 0 on the bench) and test that the furniture
  stays pixel-still.

## Engine

- **See-through head**: hair and head in one Path2D with opposite winding → one path per part, own fill.
- **Lines and signs showing through nearer towers**: drawn later in GL without occlusion → record opaque
  fills as occluders and clip, or bake signs per layer.
- **Bloom blew out windows and pushed the brightest billboard over the OLED limit**: a literal port of a
  mockup whose look already included glow → lower glow strengths, normalise the bloom gain.
- **Glow layers can't be HDR in an 8-bit canvas** → 0-1 glow plus a gain uniform.
- **A full-span 2x bake would need ~520 MB** → bake per screen rect.
- **System memory held by kept bitmaps (~325 MB)** → close bitmaps after upload; re-bake on restore.
- **GL_INVALID_VALUE after a context restore**: a program deleted while its parallel compile ran → wait.
- **Resize storms**: every resize reallocated the targets → debounce 150 ms.
- **Debug handles in the production bundle** → behind a build flag.
- **A mover pops at a bezel or at the loop wrap** → hide wraps behind occluders, fade near bezels.
- **Audio "dead" with real music**: a silence threshold of 0.02 on a raw mean, when real peaks were
  ~0.035 → silence level 0.0005, AGC floor 0.01, beat on the normalised bass; check WE's recording device
  and volume with the probe.
- **Only one app drove the audio**: WE's saved recording device no longer existed and an audio router
  split apps over virtual devices → the user picks the right device in WE (their setting, not ours).
- **A 128 MB bundle** from inlined PNG plates → separate files fetched locally.

## Process

- **"Still broken" after a fix**: the installed copy was another branch or an old build →
  `Test-InstalledWallpaper.ps1` after every install; one owner installs.
- **Timing tests failing**: the PC was running a game and other threads → rerun quiet, compare with the
  previous commit.
- **Parallel threads colliding**: the same harness port, one checkout switching branches → an own clone
  or worktree and own `PORT` per thread; never switch branches in the shared checkout; merge one at a time.
- **Unverified assumptions in the spec** (HDR output, span sizing, `||` in conditions, CORS) → a probe or
  a named real-desk test for each, and the result written back into the spec.
- **Spending without asking**: image credits were paused mid-project until the user confirmed they were
  free → nothing may cost money: check before the first generation, and make art locally through
  local-ai-art by default (`art-pipeline.md`).
- **Editing WE's `config.json`** to set a test up → never; it is rewritten on exit and holds the user's
  app rules.
- **Only one screen showing a spanning wallpaper** (the span lost: WE saved `layout: null` with a single
  monitor entry) → re-apply with Stretch single wallpaper; if that fails, the documented repair with the
  user's OK, Wallpaper Engine stopped and `config.json` backed up first (`span-and-layout.md`).
- **Windows' own wallpaper showing while a game stop rule pauses WE** (the old desktop picture) → offer a
  static spanned desktop image rendered from the wallpaper; setting it changes Windows, so only with the
  user's OK.

# Art pipeline: generated art for a wallpaper

**Money rule:** nothing may cost money. Free only: no paid plans, credits, overages, paid models, partner
or API nodes, cloud GPUs or stock licences. If you can't tell whether a step bills, don't run it: ask.

## Contents

- Why generated art
- Route: local by default, through local-ai-art
- Map every generated asset (assets.json)
- Style prompt approach
- Cut-outs
- Grounding, scale and placement
- Ground map first (default for anything that moves)
- Head bobs, breathing and blinks on painted figures: rig them
- Walk cycles (the hardest lesson)
- Background plates
- Review before showing

## Why generated art

The reference project started fully code-drawn (canvas-2D cel shading). Next to the user's painted anime
references the code-drawn figures read as "voxel" and the cities as clean vector. Generated painted art
(figures, people, vehicles, then per-screen background plates) is what the user approved. Code still owns
everything that moves or reacts: lights, water, weather, movers, boards, audio.

## Route: local by default, through local-ai-art

Art is **local by default via local-ai-art**, a sibling skill in the same local-art-studio plugin that
runs ComfyUI on the user's own GPU for free. Find it through its profile, never a fixed install path:

1. Read `~/.claude/local-art-studio/local-ai-art.json` (or `$LOCAL_ART_STUDIO_HOME\local-ai-art.json`
   when that variable is set) and take its `skill_dir`.
2. The launcher is `<skill_dir>\scripts\comfy.ps1`; run `& $comfy <command>`. Read local-ai-art's own
   SKILL.md first and follow its rules: licences (a restricted model that hasn't been accepted stops with
   exit code 5, and only the user accepts one, in their own words), `status` before a batch (a game in the
   foreground or someone else's queue means ask first), `free` after a batch, and its exit codes.
3. If `comfy.ps1` isn't at `skill_dir`, the path is stale (a plugin update moves the skill, because the
   plugin cache is versioned). local-ai-art's launcher points `skill_dir` back at its own folder each
   time it starts, so run the sibling in this plugin, `<skill>\..\local-ai-art\scripts\comfy.ps1 status`
   (`<skill>` = this skill's folder), once, and read the profile again.
4. If the profile is missing, or the launcher is still missing after step 3, local-ai-art isn't usable on
   this PC. Offer two routes: code-drawn art, or installing it (install the local-art-studio plugin, then
   follow local-ai-art's own Setup section). The wallpaper profile's `local_ai_art` key is only a cached
   hint; this live check decides.

```powershell
$dir = if ($env:LOCAL_ART_STUDIO_HOME) { $env:LOCAL_ART_STUDIO_HOME } else { Join-Path $HOME '.claude\local-art-studio' }
$artProfile = Join-Path $dir 'local-ai-art.json'
function Get-Comfy { Join-Path (Get-Content -LiteralPath $artProfile -Raw -Encoding UTF8 | ConvertFrom-Json).skill_dir 'scripts\comfy.ps1' }
if (-not (Test-Path -LiteralPath $artProfile)) {
    # Not installed on this PC: offer the two routes (step 4).
} else {
    $comfy = Get-Comfy
    if (-not (Test-Path -LiteralPath $comfy)) {
        # Stale skill_dir (step 3): run the sibling launcher once; it refreshes skill_dir. <skill> = this skill's folder.
        & (Join-Path '<skill>' '..\local-ai-art\scripts\comfy.ps1') status
        $comfy = Get-Comfy
    }
    if (Test-Path -LiteralPath $comfy) { & $comfy status } # else: offer the two routes (step 4)
}
```

**What is lost without it:** generated painted plates and sprites, walker clips (`animate`, `cut-cycle`,
`loop-repick`) and the `local-ai-art guard` asset checks (the project then writes and owns its own
checker; `regression-guard.md`). Code-drawn art (canvas 2D, shaders) still covers plates, props, lights,
weather and simple procedural figures, not painted walkers.

**A hosted generator only by the user's choice**, when they name one, and the money rule still holds: it
must cost nothing. If it could bill (paid credits, overage, a paid model), don't use it; if you can't tell,
ask. Never pick a hosted generator yourself, and offer the local route first.

| Need | local-ai-art command |
|---|---|
| New image (style block + subject) | `txt2img --prompt "<tags>"` / `img2img --image P --prompt "<tags>"` with `--model <id>`; guide it with `--control MODEL=IMAGE[:STRENGTH[:END[:TYPE]]]`, MODEL a catalogue id: `cn_openpose` (pose), `cn_depth`, `cn_canny` (edges, lineart), or `cn_union` with a TYPE (`cn_union=IMAGE:0.6:0.6:lineart`) |
| Painted plate, or harmonising a plate at 2x | `repaint --image P --prompt T --out <asset path in the project> --guard` (tiled; `--keep x0,y0,x1,y1` or `--keep-text` for lettering). Without `--out` the result goes to local-ai-art's outputs folder, where `--guard` finds no `artguard.json` |
| Sprite restyle keeping its alpha | `repaint-sprite --image P --prompt T --out <asset path in the project> --guard` |
| Cut a figure or prop out | `cutout --image P --clean` |
| Upscale | `upscale --image P` |
| Idle loop (steam, rain, flicker) | `animate --image P --prompt "<motion>" --loop` (then `polish-loop`, which blends the loop's seam, if it reports a hitch) |
| Walk cycle from a clip | `cut-cycle CLIP --out STRIP.png --cells 16 --guard` |
| Fix frame jumps in a strip | `loop-repick CLIP --like STRIP.png --out STRIP.png --guard` |
| Many variants to choose from | `batch JOBS.json --out DIR --manifest M.json`, then `review --manifest M.json --selection S.json --out review.html` |
| Asset checks and approvals | `guard check PATH`, `guard baseline PATH`, `guard approve PATH --by NAME --said "<words>"` |
| Look before showing | `sheet "<dir>\*.png" --out sheet.jpg` (contact sheet), `inspect CLIP` (frame grid and motion numbers) |

Run `& $comfy <command> -h` for every flag. Model notes:

- Images: anime SDXL models such as NoobAI-XL want Danbooru-style tags (subject, hair, outfit, pose,
  framing, setting, lighting); `img2img` denoise ~0.5 restyles while keeping pose and outfit, ~0.35 for
  small paint-overs such as closed eyes. NoobAI's licence restricts commercial use of what it makes: say
  so when the wallpaper may be sold or published, and offer a commercial-safe model from local-ai-art's
  catalogue.
- Video: Wan 2.2 / AnimeGen want plain English about motion. Wan moves visibly but opens mouths and
  "sings"; AnimeGen keeps a calm face and barely moves in loop mode.
- Known quirks: "breathes" draws breath or smoke puffs; hands near the face can sprout an extra hand
  mid-loop. Re-seed rather than ship a flaw.
- One GPU: `free` after a batch, and never generate while the user is gaming without asking (SKILL.md rule 8).
- Video sprites (decoded `<video>` textures) were never needed: rigs, masks and strips cover it. Measure
  one against the VRAM budget before relying on it.
- Smooth-motion settings and the frame-jump fix: `smooth-motion.md`.

## Map every generated asset (assets.json)

**Rule: anything generated, painting or sprite, is mapped** so it can be reused or animated later.
`art/assets.json` is the project's own map: list each file there (kind `plate`, `glow`, `sprite`,
`cycle`, `nod`, `rig`; for a plate, its ground map too). local-ai-art does not read it: its `guard`
registers files through the `kinds` globs in the project's `artguard.json` and checks only the paths it
is given, so the project's guard step enumerates `art/assets.json`, passes those paths to `guard check`, and fails
any file under `art/` that isn't listed. A producing command run with `--guard` writes
`<asset>.map.json` beside the asset with size, hash, anchors (feet, crown, torso per cell), bounding
boxes, occluder cutouts, walkable regions, usable frames, the standing cell, and the generation settings
and source clip (`regression-guard.md`).

## Style prompt approach

Write one **style block** and reuse it verbatim for every image in the wallpaper, so figures, background
people, vehicles and plates look like one world. Add a **subject block** and a **technical block**.

```
STYLE   anime cel-shaded illustration in the spirit of <reference style> (style only: no characters,
        logos or text from it); thin ink lines, hard two-tone shadows, saturated rim light from
        <key colours>; night; <palette>.
SUBJECT original character: <age/build>, <hair>, <outfit>, <pose, e.g. sitting on a ledge, legs hanging,
        hands on knees>, <view: side profile, three-quarter back>, <props>.
TECH    full body, whole figure in frame with margin, transparent background, no text, no watermark,
        no border, single subject, <size/aspect>.
```

The block above is anime; the method is the same for any style. A painterly example:

```
STYLE   gouache landscape painting, visible brush texture, soft edges, muted <season> palette with
        <accent colour> highlights, low evening sun, light haze in the distance (style only: no artist
        names, logos or text).
SUBJECT <the subject>, <pose or arrangement>, <view>.
TECH    <as above>.
```

- Plates: describe the approved mockup's composition exactly (what is where, horizon height, vanishing
  point, which buildings and signs) and add "no people, no lanterns, no steam" for everything the engine
  draws live on top.
- Keep a log of each prompt, seed and output file next to the art (`art/<kind>/raw/`).
- Background figures take their cue from the foreground figure's final style: generate them with the
  same style block, after the hero figure is approved.

## Cut-outs

- Ask for a transparent background, then check the alpha: draw the image over bright green at 3x and look
  at the edges. Generated cut-outs often keep a faint fringe or a dark rim.
- **Dark or black rims** come from dark colour under partly transparent edge pixels (a dark matte), or
  from premultiplied colour filtered as straight colour. Fixes: clear RGB where alpha is 0; bleed edge
  colour outward a few px before uploading; keep premultiplication consistent (upload with
  `premultiplyAlpha: 'none'` and blend straight alpha, or premultiply once and blend premultiplied); pad
  sprite cells (the reference project used 18 px) so mipmaps don't pull in neighbours. Glow plates: no colour under
  zero alpha.
- With local-ai-art, `cutout --image P --clean` cuts a subject out and cleans its edges, and
  `repaint-sprite` restyles a cut-out while keeping its original alpha; add `--guard` so a bad cut is
  refused (`regression-guard.md`).
- Split sheets into subjects by columns of empty alpha and crop each to its painted bounds + 4 px.
- Downscale in halving steps with high-quality smoothing, never in one big jump.

## Grounding, scale and placement

- Anchor every standing or walking sprite at the soles (bottom centre). Measure and remove the empty rows
  under the feet, then place the feet a few px **into** the surface line (the reference project's walkers stood 5 px
  into the quay's concrete; exactly on the line, a sliver of gap showed).
- Seated figures: the pose must fit the seat. A floor-sitting pose on a ledge left the feet hovering in
  front of the wall; it needed a generated ledge pose (thighs on the top, shins down the wall).
- Scale against something real in the scene: a doorway (the figure should fit through it), a lamp post,
  seated customers. A standing adult is ~1.37x the height of the same person seated. Show 3 scale options
  as crops before choosing. Every figure in a scene shares that scale, so the figure could get up and
  walk into the café.
- Keep figures 40+ px clear of bezels and clear of boards and text; test it.

## Ground map first (default for anything that moves)

**Rule:** before any animation moves across painted art (walkers, shoppers, boats,
cars), measure a ground map on the art and drive positions, sizes and occlusion from it. Never reuse the
code-drawn scene's perspective or hand-tune places: in the reference project's street scene that made
shoppers float in a shop, change size beside the vending machines and clip through a sign, round after
round. The format, the projection formulas and the measuring procedure are in `ground-map.md`; this is
the short version.

The map holds:
- **The painting's own perspective:** its horizon y and vanishing point x (from converging floor and road
  edges). Generated plates rarely match the code's camera.
- **A height scale:** a standing person is `K x (feet y - horizon y)` px. Calibrate K on two or more real
  objects in the art (shelves ~2.1 m, a vending machine ~1.8 m, a door ~2 m), then check that they agree.
  Walkers then project with that horizon and scale (`at(x, y)` turns a canvas floor point into world
  X and depth z, and back).
- **Walkable floor, measured:** where each floor really is and how deep (a shop's visible floor may be a
  20 px strip between the step and the shelves' base; a walker "deeper inside" above that line floats).
- **Entrances and exits:** where people appear and vanish without fading in the open: far off in haze,
  behind a wall edge (a vertical clip at the wall's x), through a doorway.
- **Occluders:** walls as clip lines; foreground props (an A-frame sign) cut out of the plate with a
  polygon mask and drawn again in depth order with the walkers (behind it: covered; in front: not).
- **Facing:** front/back views along the street, profiles when turning to a shop, a stall or a machine.

Nothing pops in or out: people enter and leave through doors, behind occluders or far down the street in
haze. The map is data (`art/plates/<scene>/ground-map.json`, format in `ground-map.md`), read by the
engine and the unit tests, never constants in code.

Then render a **frame strip of every path** (8 frames across it, cropped on the area) and look at feet,
size against the props, the occluders and the exit before installing. Simulate the whole loop for walkers
overlapping each other.

## Head bobs, breathing and blinks on painted figures: rig them

Use a mesh-warp rig on the figure's one painting (details and numbers: `references/smooth-motion.md`).
What failed first: a hard cut-out head slid up and down (read as a cut-out), the whole image scaled to
breathe (stretched the bench), and generated nod/breath frame loops patched over a hole in the body
(ghosting, black edges, smear at the collar, held-then-jumping bobs). A rig with feathered weights,
weight 0 on everything fixed and underlap at joins has none of those.

- Paint fixed parts (a lit headphone ring) into the art before rigging, so they ride with the head.
- Carry the beat in light; a nod is a steady loop plus a small bass accent behind a slider.
- Blinks: an eyes-closed face made locally (img2img ~0.35), colour-matched, faded through a soft eye mask,
  every 3 to 7 s on a seeded, loop-exact schedule. Sleeping figures don't blink.

## Walk cycles (the hardest lesson)

What failed, in order:
1. Swapping two separately generated stride frames: no two generations share proportions, bag side or
   props, so the walker seemed to trade places with a doppelganger.
2. Mirroring the legs for the second step: it turned the shoes round (the feet pointed backwards).
3. Bending one pose into a stride in the shader: it still read as a trick, and at strong narrowing the
   legs became one thin stalk.

What the user first accepted: the walker's painted upper body (legs cut away under a feathered waist line) over
an **8-frame legs-only walk cycle generated as one sheet** (so the frames match each other), each frame
scaled so waist-to-sole matches the walker, with the upper body settling slightly at each contact pose.
Better, and what the reference project ships now: **one image-to-video clip per walker**, walking in place over flat
green ("walks in place on the spot ... stays in the centre of the frame"), keyed and cut into a full-body
cycle strip (period found on the whole figure, soles pinned to one baseline, torso to one column). One clip
means one person, so no doppelganger and no pasted legs. 12-20 frames read smooth; 8 read choppy. A
see-through prop (clear plastic, glass) keys out with the green: composite it over a pale frost tint
before animating. With local-ai-art, `animate` makes the clip and `cut-cycle --guard` cuts and checks the
strip.

Then **pace the stride to the ground covered**: one cycle every ~1.5-3 s at the walker's speed (legs
cycling 4x too fast made the feet slide and looked frantic). The crossing must be quick enough to be a
walk (the reference project: 4.4 s across a pavement instead of 8.5). Mirrored walkers use a mirrored strip, and
each walker faces the way it walks.

A strip that jumps (one step well over the median), spikes or seams: **re-pick the loop from its source
clip and even the timing with local optical-flow in-betweens** before regenerating (`loop-repick`;
`smooth-motion.md`).
Walkers that stop must stop in a real standing frame from the clip (a stand cell; `cut-cycle` records it
as `stand_cell` in the strip's map), not a mid-stride cell. Terms: `glossary.md`.

## Background plates

- One plate per screen rect at 1x (plus a half-size glow plate), generated from the approved composition:
  keep the same elements, buildings and composition as the approved mockup, rendered in the figures'
  painted style. To harmonise a plate with the figures, or to take it to 2x, use `repaint` (tiled
  img2img; `--keep`/`--keep-text` protect lettering the model can't write), and `upscale` for a plain
  enlargement.
- Seams between plates: generate each screen's plate for its own rect, then remap it (piecewise vertical
  remap) so shared lines (horizon, waterline, parapet, rail deck) sit at the same canvas y on both sides
  of a bezel; compare the bezel edges side by side at 1:1. Repaint a whole screen rather than patching.
- Taskbar band: darken the bottom 48 px of each plate toward a calm near-black.
- Extract what the engine animates (windows, neon strips, signs, lamps, beacons, the moon, board recesses)
  from each plate into a JSON the engine reads.
- Glass and frost on interiors: key the window down to its painted sill, with tight cut-outs round frames
  and monitors, and write a glass mask per pane. Box-shaped cut-outs left black glass round the monitors
  and a dark band under the glass. Draw glass and frost after the room, through the masks.
- Inlined plates made a 128 MB bundle: ship them as separate files.

## Review before showing

Look at every output yourself at 1:1 (`sheet` for a contact sheet of many images, `inspect` for a clip's
frames and motion numbers; for many variants, `batch` then `review` builds a page to choose from): hands
and fingers, faces (same identity across poses), extra
limbs, scribbles that look like text on signs (have real sign text checked by someone who reads the
language), fringes, feet, scale, seams at bezels. Regenerate rather than ship a flaw, and show the user
2-3 options when it's a matter of taste.

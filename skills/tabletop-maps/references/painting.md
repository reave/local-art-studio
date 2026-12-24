# Painting: guides, modes, prompts and the wall check

`tabletop.ps1 guides LAYOUT.json [--level ID] --out DIR` writes the ControlNet inputs for one level (the first
level by default). Each image is exactly the grid's pixel size. Every file is printed as an `output <path>` line.

| File | Mode | What it is | Used by |
|---|---|---|---|
| `seg.png` | RGB | flat segmentation colour per cell (palette below) | `cn_union` segment mode |
| `colour.png` | RGB | each material's `guide_color` plus light value noise (about +-6 % luminance, seeded from the layout name and level id, so reruns are identical) | the pre-coloured plate the paint step starts from |
| `lines.png` | L | white on black: walls 255, doors 160, secret doors 96, windows 200 (thinner), terrain walls 128 (half width); open doors still draw. Line width is `max(1, round(3 * px / 70))`; a wall or secret door with floor on both sides (an interior wall) is drawn `INTERIOR_WALL_SCALE` (3) times as wide, here and in `colour.png` | canny / lineart guide |
| `depth.png` | L | height in feet, -5 ft..+15 ft mapped linearly to 0..255 (floor 0 ft is about 64, water lower, walls higher; `heights` digits add 5 ft per step), blurred by about px/16 | `cn_depth` |
| `wallmask.png` | L | 255 on wall, door, secret and window lines (terrain excluded) at the plain line width (interior walls are not widened here), 0 elsewhere | the wall-alignment check |

`void` cells (no floor, such as outside a building footprint on an upper level) are black in seg, colour and depth.
There is no anti-aliasing, so `seg.png` holds only the layout's segmentation colours plus black.

`tabletop.ps1 layout show LAYOUT.json [--level ID] --out preview.png` draws a diagram for the user to read before
painting: material colours, thin grid lines, thick black walls, doors brown, windows light blue, secret doors
dashed, terrain walls green, lights as yellow dots with a translucent radius, and prop boxes with labels. A map
whose long side is over 2048 px is drawn scaled down to fit; the command says so.

## Contents

- Segmentation palette
- How `paint` works
- One look across tiles (the first pass)
- Modes and denoise
- Prompts
- Guide strengths and what drifts
- The wall check
- When walls drift

## Segmentation palette

`seg_color` in `assets/materials.json` is the colour of the nearest class in the ADE20K 150-class palette that
ControlNet segmentation models (lllyasviel's seg annotator and the union ControlNet's segment mode) are trained on.
Source: `ade_classes()` / `ade_palette()` in
https://raw.githubusercontent.com/lllyasviel/ControlNet/main/annotator/uniformer/mmseg/core/evaluation/class_names.py
(the 150-entry list, fetched 2026-11-28). The colours are distinct per material.

| Material | ADE20K class (index) | RGB |
|---|---|---|
| stone-floor | floor (3) | 80, 50, 50 |
| wood-floor | stage (101) | 82, 0, 255 |
| dirt | earth (13) | 120, 120, 70 |
| grass | grass (9) | 4, 250, 7 |
| sand | sand (46) | 160, 150, 20 |
| water | water (21) | 61, 230, 250 |
| deep-water | sea (26) | 9, 7, 230 |
| lava | hill (68) | 255, 102, 0 |
| rubble | rock (34) | 255, 41, 10 |
| wall-mass | wall (0) | 120, 120, 120 |
| void | none (ADE "other") | 0, 0, 0 |
| roof | house (25); ADE20K has no roof class | 255, 9, 224 |
| road | road (6) | 140, 140, 140 |
| plaza | sidewalk (11) | 235, 255, 7 |

Classes were picked so every pair of non-void colours is at least 40 RGB units apart (a test checks this), with one
exception: `wall-mass` (wall, 120,120,120) and `road` (road, 140,140,140) are 20 apart. Meaning beats colour
distance here, since the segmentation guide exists for ControlNet and the wall check uses `wallmask.png`, not seg;
a different class such as `runway` would push the painter toward an airfield. ADE20K has no lava class, so lava uses
`hill`, a hot orange that stays far from `rock` (rubble). `wood-floor` uses `stage`, a raised wooden platform, to stay distinct from `floor`.
Walls drawn exactly on the map border are clipped to the image, so they show half their width (an odd width differs by one pixel between sides).

## How `paint` works

`paint` pads the colour guide up to a multiple of 8 and hands it to local-ai-art's `repaint` as the starting image (scale 1, no tiling change), with two ControlNet guides: `cn_canny` on `lines.png` (strength 0.8, end 0.8) and `cn_union` in segment mode on `seg.png` (strength 0.5, end 0.6). The two numbers after each guide image are local-ai-art's `STRENGTH:END` (see its `references/repaint-recipes.md`). The result is cropped back to the grid's exact pixel size. `depth.png` is written by `guides` but `paint` does not use it today; it is there for hand-run `--guide cn_depth=...` experiments. The default model is `sdxl_base` unless the profile's `style_defaults["tabletop-map"]` names another.

## One look across tiles (the first pass)

local-ai-art's `repaint` cuts a big image into 1024-pixel tiles and paints each one on its own, so the tiles can drift apart. On the live check (a 30x20 dungeon at 70 px, 2100x1400, saved control-mode map), the empty rock outside the rooms differed from tile to tile: mean Lab lightness 28 to 42 and b* 10 to 21, a largest tile-to-tile colour distance (Delta E) of about 14.5; one tile came out flat grey while others had rubble and moss. To fix it, a map longer than 1024 pixels gets a **whole-map first pass**: the colour plate and the guides are shrunk so the long side is 1024 (each side padded to a multiple of 8; lines are thickened before shrinking so thin walls survive, and the segmentation guide is shrunk without blending), one `repaint` runs on that, and the result is scaled back up with Lanczos. The tiled pass then starts from a blend of the plate (40%) and the first pass (60%, `PREPASS_BLEND`), so every tile begins from the same palette and texture. Both passes use the same model, prompt, negative, LoRAs, seed, denoise and guides. The first pass costs one extra 1024-pixel repaint. `--no-prepass` turns it off; maps of 1024 pixels or less always do one pass. `roof` follows the same size rule. The layout's `paint` record keeps the tiled pass in `command` and the first pass in `prepass_command` (absent when none ran).

## Modes and denoise

| Mode | Denoise | Use it when |
|---|---|---|
| `control` (default) | 0.9 | Most maps. The ControlNet guides hold the walls while the model paints real stonework, grass and rubble. |
| `colour` (default on building levels) | 0.65 | Building levels (below), or when the layout's own colours must stay exactly (floors where floors are, water where water is), or control mode drifts on a map. The art is flatter and looks closer to a coloured diagram. |

On the live check (a 30x20 dungeon, same seed), both modes passed `check` with no weak walls: `colour` scored 8.96 and `control` 3.18. By eye, `colour` gave flat, blotchy floors, while `control` gave a finished-looking map. Hence the default.

**Building levels default to `colour`.** A level where some `wall` or `secret` segment has floor on both sides (not void, not a solid material such as `wall-mass`, not the map edge) is a building level: its interior walls exist only as strokes, with nothing either side to paint against. When `--mode` is not given, such a level paints in `colour` mode, and every other level (dungeons and caves, whose walls face rock; outdoor maps; roofs) in `control`. The `paint` record keeps the mode that ran. On a two-storey house (16x12 at 70 px, seed 42), comparing side by side:

| Tried (l0 / l1, wall check) | Interior walls by eye |
|---|---|
| the earlier defaults (control, plain width): 1.26 fails / 3.57 | painted over as plank seams on both levels |
| (a) canny 1.0:1.0 or 1.3:1.0: 1.09 / 3.91, 0.92 / 4.10 | not painted |
| (b) the seg guide's wall class drawn as a strip, 1x or 2x the line width: 1.36 / 5.57, 1.34 / 4.83 | not painted |
| (c) a second pass in colour mode at 0.5 under canny 1.0 over the result: 1.06 / 2.01 | not painted; adds blotches |
| (d) colour mode, plain width: 2.56 / 9.79 | faint lines only |
| interior walls 3x wide, control mode: 1.39 / 3.18 | not reliably painted |
| **interior walls 3x wide, colour mode: 2.95 / 10.98** | **painted on both levels** |

The 3x stroke in `colour.png` and `lines.png` is what carries the wall; colour mode is what keeps it through the paint. The dungeon, cave and outdoor maps have no wall with floor on both sides, so their guides and their mode are unchanged. On the house's ground floor the remaining weak segments are the top and left outside walls, where the paint puts the building's shadow on the grass a third of a cell away: the interior walls all pass.

`--denoise N` (above 0, at most 1) overrides the mode's value. Lower keeps the colour plate more; higher invents more. Between 0.55 and 0.8 is the useful range in `colour` mode; try 0.55 when walls drift and 0.8 when the art looks like a coloured diagram. These ranges are guidance, not measured limits.

## Prompts

The prompt is built from, in order: `--style` (or the brief's `style`), the brief's `mood` and `place`, "featuring" plus the names of the materials on the level (void excluded), and a fixed ending: `top-down map, orthographic view`. Notes:

- **Keep "battle map" out of the style words.** The model draws a grid for that phrase (see below); write "top-down map" or describe the look instead.
- **Style words go in as typed.** Write what the map should look like: "hand-painted watercolour, muted earth tones, soft shadows". Don't use an artist's name or a publisher's art style (D&D Beyond, Wizards of the Coast); the skill never adds one, and you must not either.
- `sdxl_base` wants plain sentences or comma phrases, not Danbooru tags.
- Say the light (torchlit, overcast) and the mood; leave object lists to the layout and `prop`.
- **The prompt never says "battle map".** That phrase was what put a faint grid into the paint: with it, the dungeon's floors and surrounds and the cave's dirt carried straight lines about 1.5 to 2.5 cells apart, which match neither the cells nor the plate's noise. Taking the noise out of the plate, or moving its lattice off the cell size, left the lines; a stronger negative (`(grid, grid lines, ...:1.5)`) and a lower segmentation strength (0.3:0.5) made them stronger; a higher one (0.7:0.8) only weakened them. With `top-down map, orthographic view` they are gone on both maps, and the wall check rose on every judged map at seed 42: dungeon 4.21 to 5.38, outdoor 1.86 to 3.18, a 16x12 hex river 2.33 to 2.68, the house's two levels (colour mode) 2.95 with 27% of the wall length weak (a fail) to 2.87 with 13% (a pass), and 10.98 to 19.27. The house's lawn in colour mode still shows blocks about a cell wide, from colour mode itself (they stay with the plate's noise moved off the cell size).
- **The negative prompt keeps the grid and text out.** The prompt never says "grid" or "text" (a diffusion model reads them as a request for them). `paint` passes `--negative` with `grid, grid lines, square grid, hex grid, text, letters, numbers, watermark, signature, frame, border, isometric, perspective`; the VTT draws its own grid, and a baked-in one fights it. Set `style_defaults["tabletop-map-negative"]` in the profile to replace it (an empty string means no negative). With a NoobAI model this replaces local-ai-art's default quality negative. The command recorded in `meta.paint` includes it; records made before this have no `--negative` and still load.
- **Walls are in the colour plate.** `colour.png`, the image the paint starts from, has the `wall` and `secret` segments drawn over the floors in the `wall-mass` guide colour, doors in brown and windows in a light tone, so an interior wall between two rooms starts as a visible dark stroke and does not rely on the canny lines alone. A wall with floor on both sides is stroked 3 times as wide (`INTERIOR_WALL_SCALE`), as it is in `lines.png`: at the plain width (3 px at 70 px per cell) the paint turned interior walls into plank seams. The segmentation guide's wall strokes are unchanged. A wall with void (or the map's edge) on one side gets no stroke: the stroke would merge with the near-black void, the paint then draws a rim 16 to 24 px wide inside the line, and the wall check falls (measured on a 24x18 hex outdoor map: 4.8 to 1.3). Doors and windows keep theirs.
- **A roof level has its own prompt.** When every non-void cell of the level is `roof`, the prompt is the style words plus `roof seen from directly above, roof tiles or shingles following the ridge, eaves overhanging the walls, top-down orthographic` (no "featuring" list), the negative adds `floor plan, furniture, room interior`, and its guides draw only the footprint's outline, never interior walls. `roof` uses the same path. The outline is left out of `colour.png` on a roof level, so the cut-out roofs get no dark rim.

## Guide strengths and what drifts

The canny strength is what holds walls to the layout; the segmentation guide only suggests materials. `paint` has no flag for either strength, so there are three routes, cheapest first: a new `--seed`, `--mode colour` with a lower `--denoise` (for example `paint LAYOUT --mode colour --denoise 0.5 --seed 12 --out map-b.png`), and, last, a hand-run `repaint` with a stronger canny guide (see "When walls drift"). A very high canny strength gives hard, stencil-like walls; lower values paint more naturally but wander. Lower segmentation strength gives mixed floors, higher gives flat, uniform ones (not measured here).

## The wall check

`check` verifies two things:

1. **Size.** The art must be exactly the grid's `size_px`. Anything else fails (exit 1).
2. **Wall alignment.** For every `wall` and `secret` segment away from the map border, it measures the edge strength of the art on the wall compared with the same measure on two copies shifted either side. A flat or noise-only image scores about 1.0.
   - **Square grids** score each segment on its own, with the copies a third of a cell away. The wall score is the median of the segments.
   - **Hex grids** join the segments of one boundary run (edges meeting at a hex corner, same kind) and score the run as one unit: sampled along the whole zigzag, on its path smoothed over about a cell, with the copies 0.6 of a cell away. Every segment of a run shares its score. The wall score is the median of the runs, each weighted by its length.

It passes when the size is exact, the wall score is at least `WALL_PASS_SCORE` (1.5), and at most `MAX_WEAK_FRACTION` (0.15) of the wall *length* is weak (below `WEAK_SEGMENT_SCORE`, 1.2). Measuring by length means a long drifted wall counts for more than a short one, and many short pieces do not swamp it. Doors, windows and terrain are reported in notes but not counted. Art whose strongest edges are very faint (a low-contrast painting) is reported as too faint to check.

Some maps pass on size alone, with `"walls_judged": false` in `--json`:
- **No countable walls.**
- **Too few walls:** under `MIN_COUNTED_CELLS` (12) cells of counted wall, or under `MIN_SCORED_SEGMENTS` (8) counted wall segments. Reported as `walls: too few to judge (...)`. A single room drawn as four long walls lands here: with four segments, each one moves the weak share by a quarter.
- **Hex-pointy grids**, reported as `walls: can't judge hex-pointy walls`. See below.

The score is still printed for these, marked "not judged", without a weak-segment list; `overlay` draws their walls without weak halos (the list stays in `--json`). Wrong-size art fails on size whatever the walls say.

**What this proves and does not.** The thresholds were first tuned on synthetic art, then set on real paint. Measured on real paint (score / weak share of the wall length). This table is the earlier paint (the old prompt ending with "battle map", control mode on every level, interior walls at the plain width):

| Map | aligned | 1/4 cell axis | 1/4 cell diagonal | 1/2 cell axis | 1/2 cell diagonal | left 30% shifted 1/2 cell |
|---|---|---|---|---|---|---|
| dungeon, colour | 8.96 / 0% passes | 1.48 / 48% | 0.29 / 100% | 1.07 / 48% | 0.28 / 100% | 8.59 / 13.5% **passes** |
| dungeon, control | 3.18 / 0% passes | 1.05 / 49% | 0.46 / 99% | 0.97 / 49% | 0.60 / 100% | 3.05 / 13.5% **passes** |
| dungeon, two more paintings | 20.0 / 0% and 3.41 / 0%, both pass | | | | | |
| large dungeon (196 walls) | 2.06 / 13.4% passes | | | | | |
| outdoor, hex-flat | 4.80 / 0% passes | 1.23 / 29% | 1.25 / 42% | 0.88 / 96% | 0.63 / 94% | 4.80 / 35% fails |
| cave, hex-pointy | 1.22, not judged | 1.07 | 0.99 | 0.93 | 1.11 | 1.07 |
| crypt (4 walls, 26 cells) | 1.26, too few to judge | 0.97 | 0.86 | 1.48 | 1.35 | 1.28 |
| house, two levels | 1.27 / 49% and 3.93 / 19%, both fail | | | | | |

Every quarter- and half-cell shift of a whole map fails on the square and hex-flat maps, where aligned art scores 3x to 6x the best shifted copy. The house failed rightly then: its interior walls were never painted.

With the current paint (prompt ending `top-down map, orthographic view`, building levels in colour mode with interior walls 3x wide), aligned maps at seed 42 score: house 2.87 / 13% and 19.27 / 0%, both pass; dungeon 5.38 / 0%; outdoor (hex-flat) 3.18 / 2%; a 16x12 hex-flat river 2.68 / 0%.

Its limits:
- **Hex-pointy is not judged.** The paint rounds the hex zigzag, and cave rock is itself painted as hex tiles, so the neighbourhood of a wall is as edgy as the wall. Aligned and shifted caves scored within 1.25x of each other however the runs were scored, so a pass or fail would mean nothing.
- **A single room is not judged.** A room of four walls, like the crypt, has too few walls for the score to mean anything; its aligned art scored lower than a shifted copy. Check it with the overlay.
- **A partial shift of about 30% of a map is not caught.** Shifting the dungeon's left 30% breaks 13.5% of the wall length, but aligned art on a busy large map already reaches 13.4% (weak walls that sit on the layout, beside textured rock), so no limit separates them. On synthetic art, shifting 45% of the map fails (26% or more of the length weak).

Treat the number as a screen, and **`overlay` is the way to see where walls drift**: it draws the layout's walls over the art, marking the weak ones. A passing score on art you can see is misaligned is still a failure; a failing score on art that looks right is worth an overlay before you re-paint. For a map that was not judged, the overlay is the check.

## When walls drift

1. Run `overlay` and open it. Note whether the drift is everywhere (scale or shift), in one region, or only on one kind of wall.
2. Re-seed: `paint ... --seed N` with a few seeds is the cheapest fix. The seed is printed and recorded in `meta.paint`.
3. Switch from `--mode control` (the default outside building levels) to `--mode colour`, which keeps the guide colours so walls hold harder, and if needed lower `--denoise` (try `--denoise 0.55`).
4. Make walls easier to follow: simplify the layout around the problem (fewer short wall pieces), or give the walls room by using a larger `px`.
5. Hand-run a stronger canny guide. `meta.paint.command` in the layout is the exact `repaint` argument list `paint` used (its guide paths point into a work folder that is removed after the run). Make the guides with `guides`, then run local-ai-art's launcher (`$comfy` as in its SKILL.md) with the same arguments but a higher canny strength, for example:

```powershell
$g = 'my-maps\crypt\guides'
& $comfy repaint --image "$g\colour.png" --model sdxl_base --prompt "<the prompt from meta.paint.command>" `
  --denoise 0.9 --scale 1 `
  --guide "cn_canny=$g\lines.png:0.95:0.9" --guide "cn_union:segment=$g\seg.png:0.5:0.6" `
  --seed 11 --out my-maps\crypt\map-b.png
& $tm check LAYOUT --art my-maps\crypt\map-b.png
```

The `paint` run pads the guides up to a multiple of 8 first; the files from `guides` are exactly the map size, so if the map's width or height is not a multiple of 8, pad them (extend with edge pixels for `colour.png`, black for the others) or give the grid a `px` that makes both multiples of 8, and crop the result back to the exact size before `check`. If it passes, record it by hand (the `"map"` edit in `pipeline.md`); this route does not update `meta.paint`.
6. Last resort: paint the guide image yourself or retouch the map, keep it exactly the grid's size, and re-run `check`.
7. If the art is right and the layout is wrong, edit the layout and say so; don't move walls to match accidental art without telling the user.

Never ship a map whose `check` fails without telling the user which walls are off (use the overlay) and letting them decide.


# Pipeline: idea to export

The whole path with exact commands. `$tm` is the launcher (`<skill>\scripts\tabletop.ps1`, see SKILL.md). Paths use `my-maps\marsh-crossing\` as a made-up project folder; use the user's. Every step that writes a file prints `output <path>`; read those lines instead of guessing names. Every command takes `-h` (or `--help`) and prints its exact flags; when this page and `-h` disagree, `-h` wins. Every command that writes a file creates the missing parent folders (`tokens\`, `export\`, ...), and a failed `token`, `prop`, `roof`, `anim` or `export` removes the folders it created.

    idea -> brief -> layout -> guides -> paint -> assets -> check -> export

Look at the picture at each step that makes one (open it with the Read tool). A command that exits 0 is not a map the user will like.

**Exit code 2 means a set-up or a tool is missing, and the message says which:** this skill is not set up ("not set up on this PC yet": run `Setup-Tabletop.ps1 -Plan`); something painting needs is missing ("painting needs the local-ai-art skill...", local-ai-art not set up, or `anim` without local-ai-art's video models); or a 3D tool is missing (**no Blender**, or a profile `blender` path that no longer exists, which the message names; no Node, gltf-transform or `ktx` for `optimise`). Everything else that fails is exit 1; a licence refusal is exit 5. The 3D commands also use exit 3 and 7 (`prop3d` only); step 8 has the table.

## Contents

- 1. Idea to brief
- 2. Brief to layout
- 3. Layout to guides
- 4. Paint
- 5. Assets
- 6. Check
- 7. Export
- 8. 3D (optional)
- When something fails

## 1. Idea to brief

A brief is one file, JSON or Markdown with `key: value` front matter between two `---` lines (the text after the second `---` becomes `notes`). It is local-ai-art's brief format (its `references/brief-format.md`) plus map fields.

```json
{
  "subject": "a ruined watchtower on a marsh road, two stories, collapsed roof",
  "use": "tabletop-map",
  "kind": "outdoor",
  "place": "Marsh Road Crossing",
  "mood": "grey morning, low mist, a flooded ditch",
  "style": "painted top-down map, muted colours",
  "grid": {"type": "hex-pointy", "px": 64},
  "size": {"cols": 24, "rows": 18},
  "levels": 1,
  "scale": "5 ft",
  "encounter": {"cover": ["fallen masonry", "reeds"], "chokepoints": "the plank bridge", "elevation": "the tower base"},
  "platforms": ["foundry", "roll20"],
  "commercial": true
}
```

The same brief as Markdown. Plain text fields (`subject`, `place`, `mood`, `style`, `scale`, `notes`, `use`) are written as they are; every other value is JSON on one line, so the nested ones are written like this:

```
---
subject: a ruined watchtower on a marsh road
use: tabletop-map
kind: outdoor
place: Marsh Road Crossing
mood: grey morning, low mist, a flooded ditch
grid: {"type": "hex-pointy", "px": 64}
size: {"cols": 24, "rows": 18}
levels: 1
encounter: {"cover": ["fallen masonry", "reeds"], "chokepoints": "the plank bridge"}
platforms: ["foundry"]
commercial: true
---
Anything after the closing line is added to the notes.
```

| Field | Meaning and default |
|---|---|
| `subject` | Required. What the map shows. |
| `use` | `tabletop-map` (the default). |
| `kind` | `dungeon`, `cave`, `outdoor`, `building` or `district`. Picks the generator for `layout gen` (the `--kind` flag overrides it). |
| `place`, `mood`, `style`, `notes` | Text. `place` names the first level; `place`, `mood` and `style` feed the paint prompt. `subject`, `mood` and `place` are also what the cave and outdoor generators read for water words and the dungeon and building generators read for a room count. |
| `grid` | `{type, px}` and optionally `offset` (`odd` or `even`). Missing: the profile's `default_grid`, else `square` at 70 px. |
| `size` | `{cols, rows}` **in cells**, not pixels. Required. |
| `levels` | Whole number, default 1. Only the building generator makes more than one level. |
| `scale` | Text like `5 ft`, default `5 ft` (one cell). |
| `encounter` | `{cover, chokepoints, elevation}`, each a text or a list of texts. The generators read only whether each is present. |
| `platforms` | `foundry`, `roll20`, `talespire`, `generic`. A note for people: nothing reads it, and `export` always needs `--to`. The profile's `platforms` is the same kind of note. |
| `commercial` | `true` or `false`, **default true** for maps. See "Licences and `--personal`" below. |
| `loras` | Optional list of `{name, strength}`. |

Ask the user only what changes the result: what the place is, square or hex, how big in cells, how many levels, and which VTT they use (this decides `px`: see `scale.md`). Say which defaults you used. Then:

```powershell
& $tm brief check my-maps\marsh-crossing\brief.json
```

It prints one line per problem, each starting with the field (`/size/cols: ...`), and exits 1 if there are any.

## 2. Brief to layout

```powershell
& $tm layout gen --brief my-maps\marsh-crossing\brief.json --seed 7 --out my-maps\marsh-crossing\marsh.layout.json
& $tm layout check my-maps\marsh-crossing\marsh.layout.json
& $tm layout show  my-maps\marsh-crossing\marsh.layout.json --out my-maps\marsh-crossing\preview.png
```

- The same brief, seed and code give the same layout. Try a few seeds (`--seed 1`, `2`, ...) and show the previews. The default seed is 0.
- `--kind` overrides the brief's `kind`. `--roof` (building) adds a top `roof` level. `--interiors` (district) gives each building rooms and doors. A building needs at least 9 by 8 cells and a district at least 10 by 10; smaller exits 1 with the minimum.
- **Show the preview to the user and get a yes before painting.** Painting takes GPU time; fixing a layout is free.

### What each generator makes

All five work on `square`, `hex-flat` and `hex-pointy` grids. Walls are generated once, from the cells, and stored in the layout; there is no command to regenerate them after you edit `cells`.

| `kind` | Level ids | Materials | Notes |
|---|---|---|---|
| `dungeon` | `l0` | `stone-floor`, `wall-mass` | Rooms, corridors, doors, a light per room. Never water. A room count in the brief (see below) sets how many rooms. |
| `cave` | `l0` | `wall-mass`, `dirt`; `water` and `deep-water` only when the brief's `subject`, `mood` or `place` has a water word | The water words are water (anywhere in a word: "underwater", "saltwater"; not "watercolour"), wet, damp, flood, river, lake, marsh, drip, pool, creek, stream, brook, sea and pond. Apart from water they match at the start of a word with any ending ("flooded", "marshes"), but "sea", "stream", "brook" and "pond" take only their own endings ("seaside", "seabed", "seaport", "seacliff", "millpond"), so "season", "streamer", "Brooklyn" and "ponder" are not water. "marshal", "marshmallow", "floodlit", "damper" and "wether" are not water either; "whirlpool", "millstream" and "undersea" are. A brief that says "no water" still gets water: edit the layout. Pools get a deep core when 3 or more cells across. |
| `outdoor` | `l0` | `grass`, `dirt`, `sand`, `wood-floor` (a bridge, one run of cells for each place the path crosses water; the path takes the shortest way over a river instead of wading along it), `water` and `deep-water` with the same water words | A path from one edge to another, tree and rock props, a cliff plateau (`heights`) when `encounter.elevation` is given. Deep water gets `terrain` walls. |
| `building` | `l0` (ground floor), `l1`, `l2`, ... (one per `levels`), then `roof` when `--roof` | `wood-floor`, `grass` on the ground level; `void` outside the footprint on upper levels; `roof` on the roof level | Rooms with doors and windows, one set of stairs shared by all floors, a light per room. A room count in the brief sets how many rooms each floor has. |
| `district` | `l0` | `road`, `plaza`, `grass`, `dirt`, and `void` (a footprint with no interior) or `wood-floor` with `--interiors` | A street grid, one building per lot, one outside door per building. |

A single-level map's level is named from `place`, else "Level 1" ("District" for a district). Building floors are "Ground floor", "Floor 2", ...; the roof is "Roof".

**Room count.** The `dungeon` and `building` generators read a count from the brief's `subject`, `mood` and `place`: a number word (one to twelve) or digits (1 to 12) right before "room", "rooms", "chamber" or "chambers", with at most one word between ("three small rooms"); "single room" is one, and the first match wins. A bare "a room" sets no count, and neither does a number above twelve, a hyphenated form ("a two-room cottage", "3-room") or "one more room" / "one other room". The generator cuts the map until it has that many rooms. When the map is too small, it makes as many as fit ("got N rooms (the brief asked for M)"), and says so as `meta.notes` in the layout and as a `note:` line from `layout gen`. Without a count the layout is the same as before. A building with several levels gives every level the count; cave, outdoor and district ignore it.

To add something a generator will not make (a flooded crypt: the dungeon never has water), edit the layout: add the material to `legend` (`"water": "~"`), change characters in `cells`, add `terrain` walls where a deep pool should block movement, and run `layout check` and `layout show`. The layout format is in `layout-format.md`. Or choose `kind: cave` with a water word in its `subject`, `mood` or `place`.

## 3. Layout to guides

```powershell
& $tm guides my-maps\marsh-crossing\marsh.layout.json --out my-maps\marsh-crossing\guides
```

Writes `seg.png`, `colour.png`, `lines.png`, `depth.png` and `wallmask.png`, each exactly the grid's pixel size (`painting.md` says what each is). `paint` makes its own copies, so run `guides` yourself when the user will paint the guide image, or to look at what the painter sees. `colour.png` is a ready-made blockout.

## 4. Paint

```powershell
& $tm paint my-maps\marsh-crossing\marsh.layout.json --seed 11 --out my-maps\marsh-crossing\map.png
```

- Needs local-ai-art. Exit 2 means it is missing or not set up; exit 5 a licence refusal (relay the message; never accept a licence yourself).
- It reads the brief named in the layout's `meta.brief` (or `--brief`) for `style`, `mood`, `place` and `commercial`. A layout made by `layout gen` has `meta.brief` null, so pass `--brief BRIEF` (or `--style WORDS`) to use the brief's words. `--style WORDS` overrides the style as typed. It never adds an artist's name.
- Defaults: `--model sdxl_base`, `--mode control` (denoise 0.9), except a building level (a wall with floor on both sides), which defaults to `--mode colour`. `--mode colour` keeps more of the guide colours (denoise 0.65); `--denoise N` overrides either. `--lora NAME[:S]` (repeatable) adds LoRAs; the profile's `tabletop-map-loras` are added too. See `painting.md` for choosing between them. `paint` also passes a negative prompt (profile `style_defaults["tabletop-map-negative"]` replaces it), draws walls into the colour plate, and paints a roof level with a roof prompt; `painting.md` has the details. A map longer than 1024 px first gets a whole-map first pass so the tiles share one look (`--no-prepass` skips it; the paint record then has no `prepass_command`).
- The image is padded to a multiple of 8 for the model and cropped back, so the result is exactly the grid's size even when `px` is not a multiple of 8.
- On success the layout records the painted level's `paint` and a copy in `meta.paint` (model, mode, seed, LoRAs, denoise, style, the engine command with relative paths) and the level's `map`. Nothing is written when painting fails.
- Several levels: `--level ID` paints one level at a time; run it per level, each with its own `--out`. A building's ids are `l0`, `l1`, ... (see "What each generator makes").

Open `map.png`. If the art is wrong in style or content, change `--style`, the seed or the mode; if only the walls are off, go to step 6.

### Licences and `--personal`

- A job is non-commercial when the brief says `commercial: false` **or** `--personal` is passed: either is enough, and neither can be undone by the other. `token` and `prop` have no brief, so only `--personal` applies to them.
- Neither is recorded in the `paint` record (it records the model, seed, mode and LoRAs). Note the choice for the user yourself; the generic package's manifest lists each model with its catalogue `commercial_output`.
- Non-commercial only lets a LoRA that is not cleared for commercial output run. It never changes a model licence: a restricted model still exits 5 until the user accepts it in local-ai-art, whatever `--personal` or `commercial` say.
- local-ai-art puts a LoRA's trigger words in front of the prompt, and uses the strength registered for it (0.85 unless it was registered with another) when you give `--lora NAME` without `:S`. `NAME:0.6` overrides it for one job. An unregistered LoRA passes this skill's gate and is reported by local-ai-art.

### Painting without local-ai-art, or with your own art

Any image exactly the grid's pixel size works (the size comes from `layout check` or `guides`; it is `cols x px` by `rows x px` on a square grid). Tell the layout about it with a hand edit of the level, the path relative to the layout file:

```json
"levels": [{"id": "l0", "name": "Level 1", "elevation_ft": 0, "map": "my-art\\crypt.png", "cells": ["..."]}]
```

The level's `map` is what `check`, `overlay` and `export` read. For the **first** level only, `art.map` is read as a fallback when the level has no `map`, so you can set either; `paint` sets both. Then run `check` and `overlay`. (`check --art FILE` and `overlay --art FILE` test a file without editing the layout.) Without any art, `export --allow-no-art` writes a blockout from the guide colours.

## 5. Assets

```powershell
& $tm token --prompt "weathered half-orc scout, short green cloak" --ring gold --size 1 --grid hex-pointy:64 --seed 3 --out my-maps\marsh-crossing\tokens\scout.png
& $tm prop  --prompt "a rotten wooden rowing boat" --kind boat --cells 2x1 --place my-maps\marsh-crossing\marsh.layout.json --at 8,6 --label "Old boat" --out my-maps\marsh-crossing\props\boat.png
& $tm roof  my-maps\marsh-crossing\tower.layout.json --out-dir my-maps\marsh-crossing\roof
& $tm anim  my-maps\marsh-crossing\marsh.layout.json --material water --out my-maps\marsh-crossing\layers\water.webm
```

All of these need local-ai-art. Tokens and props are made with `txt2img` on `sdxl_base` (plus `--lora` if given), then cut out; they use no ControlNet.

- **Which grid sizes the asset.** A token has no layout: its pixel size comes from `--grid TYPE:PX`, and without `--grid` from the profile's `default_grid`, else `square:70`. Give it the same grid and `px` as the map. The token is a circle `--size` cells across (0.25 to 20; a large creature is 2 or 3), `diameter = round(size x px)`; on a hex grid the canvas is the hex's bounding box with the circle centred. A prop **with `--place`** takes `px` from the layout and ignores `--grid`; **without `--place`** it takes `px` from `--grid`, else the profile's default grid. The prop's footprint is `--cells WxH` times that `px`.
- **Tokens.** `--ring none` for no ring; `--backdrop none` for a transparent disc. `--image FILE` makes a token from art the user supplies; the command still needs local-ai-art installed, but runs no model when the image already has real transparency (otherwise it removes the background with one). The user's own art only, never publisher art; never a render of their own STL mini, see `handoffs.md`. The same `--lora` and `--personal` rules as `paint` apply; for a recurring NPC, train a character LoRA with local-ai-art so every token looks the same.
- **Props.** `--kind` is free text (furniture, tree, rock, barrel, crate, table, chest, statue, bush are common). Without `--place` it only writes the PNG. With `--place LAYOUT --at COL,ROW` the prop is added to that level's `props` (`--level ID`, default the first), with `--rot DEG` and `--label TEXT` (default the kind). `--at` is a 0-based column and row, and the footprint box is **centred on the centre of the cell**. On an axis where the footprint is an odd number of cells (1 or 3) that lines the prop up with whole cells. On an axis where it is **even** (the 2 in a 2x1 table) the box is centred on the middle of a cell, so it straddles into the neighbouring cell by half a cell: after placing, move the prop's `x` (or `y`, the box's left or top edge) in the layout by half a cell (`px / 2`) so it covers whole cells: add `px / 2` to cover cells `c` and `c+1` (or `r` and `r+1`), subtract it to cover `c-1` and `c`. The command refuses a prop that would not fit inside the map, before spending a generation.
- **Roofs** need a `roof` level (`layout gen --kind building --roof`). `roof` paints that level (a level you name with `--level` is the roof: every non-void cell counts, whatever its id or legend; without `--level`, the level `roof`; elsewhere a level counts as a roof by its `roof` material, or by its id `roof` when the legend has no `roof` entry). It takes `paint`'s options: `--style`, `--model`, `--lora`, `--mode`, `--denoise`, `--seed`, `--brief`, `--personal`) and cuts each roof into `roof-N.png`. In `--out-dir` it writes `roof-map.png` (the painted roof level), `roof-1.png`, `roof-2.png`, ... and `roofs.json`. In the layout it adds one `art.layers` entry of kind `roof` per roof (path and pixel box), sets the roof level's `map` to `roof-map.png`, and records the painting as the roof level's `paint` and as `meta.paint_roof` (the ground level's own `paint` and `meta.paint` are untouched). `roofs.json` lists each file with its `bytes` and `sha256`. **Use one `--out-dir` per layout.** The names are fixed, so two layouts sharing a folder overwrite each other's `roof-map.png`, `roof-N.png` and `roofs.json`. A re-run deletes only the `roof-N.png` files the previous `roofs.json` in that folder lists and whose size and sha256 still match; any other file there (your own `roof-9.png`, a roof you edited) is left alone.
- **The roof level is a roof layer source, not a playable level.** `export` without `--level` skips a level with id `roof` (or whose cells are only `roof` and `void`) and prints a note saying so; its roofs travel in the generic package's `layers\` folder. `export --level roof` still exports it as a map if asked.
- **Animations** need local-ai-art's video models (exit 2 when they are not installed). `--material` is `water`, `lava`, `fog` or `torch`. The level must already be painted. A VTT shows these as separate layers; see `platforms.md` for what each tool accepts.
- Tokens and props go through the project's `artguard.json` afterwards when there is one: local-ai-art's asset-guard settings file (it stops a worse version replacing a better one; see local-ai-art's `references/animation-recipes.md`), looked for in the output file's folder and the folders above it, nearest one wins. When one is found the skill runs local-ai-art's `guard check` on the finished file, and a rejection rolls the file back and exits 1. With no `artguard.json` nothing happens.

## 6. Check

```powershell
& $tm check   my-maps\marsh-crossing\marsh.layout.json
& $tm overlay my-maps\marsh-crossing\marsh.layout.json --out my-maps\marsh-crossing\overlay.png
```

`check` prints `size ok`, the wall score and its pass mark, and any weak segment numbers (the index of the wall in the level's `walls` list, counting from 0), then `ok` or `check: failed` (exit 1). A map whose walls are not judged (hex-pointy, or too few walls) prints its score as `(not judged)`, with no weak segments, and passes on size; `--json` says `"walls_judged": false`. For a not-judged map, such as any hex-pointy map, the overlay is the check. `--json` prints one JSON object instead. `overlay` draws the layout's grid, walls (red), doors (green), windows (blue) and lights over the art, with weak walls marked, so a human can see where the art drifted. **Always open the overlay** when the walls are not judged, the score is under about 3 or any segment is weak (the pass mark is 1.5, but a score just over it deserves a look). `painting.md` explains the pass rule, its limits and what to do when walls drift.

## 7. Export

```powershell
& $tm export my-maps\marsh-crossing\marsh.layout.json --to all --out my-maps\marsh-crossing\export
```

`--to` is `uvtt`, `foundry`, `roll20`, `generic`, `glb`, `stl` or `all` (`all` is the first four; `glb` and `stl` are the 3D targets in step 8); it is always required. `--level ID` exports one level; without it every level with a painted map is exported, except a roof source (above). `--allow-no-art` exports a level that has no painted map using its guide colours (a blockout; `colour.png` now has the walls, doors and windows drawn in). Each target writes into its own subfolder. Then follow `platforms.md` for the user's VTT. Tell the user what to do by hand: uploading the map image to Foundry, setting hex on Roll20, adding roof tiles.

Name the files you produced, the seed and model used (from each level's `paint`), and anything unverified (see `formats.md`).

## 8. 3D (optional)

Everything here is optional; the 2D path above never needs it. Blender is needed for `prop3d`, `render3d` and, only for a tile that fails its closed-solid check, the repair step of `--to stl`; Node tools only for `optimise`. Setup: `blender.md`. `$tm` as above.

```powershell
# a scratch export: render3d needs a GLB, so export first, into a folder you can throw away
& $tm export  my-maps\marsh-crossing\marsh.layout.json --to glb --level all --out my-maps\marsh-crossing\scratch
& $tm render3d preview my-maps\marsh-crossing\scratch\glb\map.glb --view iso --out my-maps\marsh-crossing\preview3d.png
& $tm render3d preview my-maps\marsh-crossing\scratch\glb\map.glb --view top --hide-roof --out my-maps\marsh-crossing\preview3d-top.png
& $tm export  my-maps\marsh-crossing\marsh.layout.json --to stl --level l0 --cell-mm 25.4 --bed 220x220 --clearance-mm 0.2 --out my-maps\marsh-crossing\export
& $tm prop3d  --prompt "a stone altar with a cracked top" --cells 2x1 --faces 20000 --out my-maps\marsh-crossing\props\altar.glb
& $tm optimise my-maps\marsh-crossing\export\glb\map.glb --ktx2 --meshopt --lod 0.5,0.25 --out my-maps\marsh-crossing\export\map.small.glb
& $tm render3d stl-token my-maps\minis\scout.stl --ring gold --view front --out my-maps\marsh-crossing\tokens\scout-3d.png
```

- **The scene.** `export --to glb` writes a textured glTF (metres, Y up) into `DIR\glb`; `--to generic` (and `--to all`) carries the same scene as one stacked `map.glb` of every level, described by the manifest's `scene` block (`m_per_px`, `cell_m`, `origin`, `axes`), so a custom app can place tokens and lights (the recipe is in `platforms.md`, "A custom app"). `--to glb` is the standalone 3D-only target; `--level all` there stacks every level in one file. Pick `generic` when the app also wants the layout and the manifest, and `glb` when you only want the model. Details: `formats.md`.
- **Roofs in the scene.** A roof appears in the GLB only through `art.layers` entries of `kind: roof`. `roof` writes them from AI-painted art. For a roof you painted yourself, add them by hand: one entry per roof piece, `{"kind": "roof", "path": "roofs/roof-1.png", "x": PX, "y": PX, "w": PX, "h": PX, "level": "l1"}` (a transparent PNG; the pixel box in the map's frame; `level` is the storey it caps; `assets\layout.schema.md` has the fields). `roof` itself always paints the roof level through local-ai-art and has no option to take an existing image, so hand-painted roofs are always the hand-edit route. Then export again.
- **Previewing.** `render3d preview` takes a GLB, not a layout, so export to a scratch folder first (above). It shows roofs; `--hide-roof` removes every node named `roof ...` so the picture looks into the rooms (a top view otherwise shows only the roof). Cycles on the CPU took about 6 s for a small map at 1600x1000 in testing; a big, busy map takes longer, so `--size 800x500 --samples 16` is a quick look.
- **3D geometry choices.** Outdoor and district maps (the generators' own layouts) have only a **low lip (0.5 m)** where a plain wall runs along the map border, so a meadow is not fenced in; dungeon, cave, building and hand-made layouts keep full-height border walls. **Walls reach the next storey**: a level with another level above it gets walls one storey high, so a stacked building has no see-through slit. **Roofs are a hideable node** (`roof <id>`), separate from the floors and walls, so a viewer can hide them to look into the rooms. Doors are gaps under a lintel and windows have a sill; stairs become stepped ramps between levels.
- **Printing.** `--to stl` writes closed tiles that fit the bed; see `print.md`. Find the level ids in the layout JSON (`levels[].id`); a wrong `--level` is refused with "known levels: ..."; a generated building's are `l0`, `l1`, ... and `roof`.
- **Renders** use Cycles on the **CPU** by default (no GPU needed). `--engine eevee` is faster and uses the GPU.

### `prop3d`: what it needs, in order

`prop3d` makes the picture and the mesh through local-ai-art, so it needs more than the 2D skill:

1. **The `image3d` group.** In local-ai-art's skill folder: `<art skill>\scripts\Install-Stack.ps1 -Plan -Groups paint,control,upscale,cutout,image3d` first (it shows the sizes and the licences), then the same command with `-Install` after the user agrees. A PC below the group's limits (at least 24 GB video memory and 32 GiB RAM, from local-ai-art's `assets\models.json`) is refused at install with exit 2.
2. **The DINOv3 encoder, by hand.** Meta gates it; the installer never fetches it. After reading the DINOv3 licence the user gets the file themselves (ComfyUI's converted copy `clip_vision/dino_v3_vit_l.safetensors`, or Meta's own repository; links are in local-ai-art's `references/models.md`) and puts it at `<stack>\models\clip_vision\dino_v3_vit_l.safetensors`. `comfy.ps1 status` in local-ai-art lists it as `present` or `missing`.
3. **The licence, by the user's own typed yes:** `comfy.ps1 license accept dinov3_vitl`. Nothing here runs it.
4. **ComfyUI running** (`comfy.ps1 start`; the memory check asks it).
5. **Blender**, for the decimation (`blender.md`).

The checks fire in local-ai-art's order, so the first exit you see is the first thing missing: **7** (encoder file missing), then **5** (licence not accepted), then 1 (a missing or fully transparent picture), then 2 (a group missing, or no local-ai-art), then 1 (ComfyUI not running), and only then **3**: this PC has under 24 GB video memory or 32 GiB RAM. `prop3d` also exits 2 for no Blender, but only after the GPU work is done; the raw mesh is kept for that case (next).

- **Finishing without redoing the GPU work.** With no Blender, or any failure after image3d (decimate, the size check, the face-budget check, fitting, placing) `prop3d` keeps `PROP.raw.glb` and `PROP.raw.glb.json` (the models, prompt and seed) next to `--out`. After fixing Blender: `prop3d --from-raw PROP.raw.glb --cells WxH --out PROP.glb [--place LAYOUT --at COL,ROW ...]` decimates (a stalled collapse falls back to a guarded voxel remesh that ignores inner shells, and to the best voxel result with a warning if none passes; see `blender.md`), fits, records and places it, with no local-ai-art step, no GPU and no new seed. If `PROP.raw.glb.json` is missing, only image3d's own models are recorded, with a note. On any failure the layout is left unchanged and the raw file is kept.
- **Footprint.** `--cells WxH` (default **1x1**) is a box the prop must fit inside: it is scaled uniformly, so the **tighter** of width and depth governs, and the other dimension and the height follow its proportions (a barrel in a 1x1 box is at most 1.524 m across; its height is not limited and follows its shape). It is recentred on its base. With `--place`, `--at COL,ROW` is the 0-based cell the footprint is centred on.
- **Placing and 2D.** `--place` changes the layout, not the exported scene, so **export again** to see the prop in the GLB. A GLB prop has no flat picture: `layout show` draws it as a labelled box, `guides`, `check`, `overlay` and the UVTT, Foundry and Roll20 exports ignore props, and the generic package copies the GLB into `props\` and lists it in `layout.json`. A GLB that `optimise` compressed is not a usable prop asset (see `optimise.md`).
- **A seed** is printed and recorded only for `--prompt`; image3d ignores it for `--image`.
- **The licence.** image3d's DINOv3 encoder is a restricted licence (Meta), recorded in `PROP.glb.json`, in the placed prop's `models` and in the manifests; see `licences-output.md`.

### 3D exit codes

Exit code 2 reads the same everywhere (SKILL.md has the same sentence): it means a set-up or a tool is missing, and the message says which.

| Code | Meaning | Where |
|---|---|---|
| 0 | done | all |
| 1 | a failed check or bad input: a tile that cannot be made watertight (names the tile; a tile that needs repair with no Blender is this too), a failed render (no PNG is left), a user-STL file given to an AI step, a decimate that changed the size by more than 2x, a decimate that stays over twice `--faces` | `export --to stl`, `render3d`, `token --image`, `prop3d`, `anim` |
| 2 | **no Blender**: "this step needs Blender; run Setup-Tabletop.ps1 -Plan -Blender". The same code when the profile's `blender` path is configured but missing (the message names the path). Also no Node, no gltf-transform or (with `--ktx2`) no `ktx` 4.4+ for `optimise`; and local-ai-art missing or not set up for `prop3d` | `prop3d`, `render3d`, `optimise` |
| 3 | this PC is below image3d's hardware tier (24 GB video memory or 32 GiB RAM), passed through from local-ai-art | `prop3d` |
| 5 | a restricted licence is not accepted yet (the user's own typed yes runs `license accept`), passed through unchanged | `prop3d`, `paint` and the other painting commands |
| 7 | the DINOv3 encoder is not in place (a manual download). It is **7, not 2** | `prop3d` |

## When something fails

| Symptom | Likely cause and fix |
|---|---|
| Exit 2 with "not set up on this PC yet" | Run `Setup-Tabletop.ps1 -Plan`. |
| Exit 2 with "painting needs the local-ai-art skill..." | local-ai-art is missing. Install it, or paint the guide image yourself and set the level's `map` (above); layout, check and export still work. |
| Exit 5 | A model or LoRA licence is not accepted or not cleared for commercial output. Relay the message and ask the user; see `licences-output.md`. |
| `layout check` errors | Each line starts with its place in the file (`/levels/0/walls/3: ...`). Fix and re-run. |
| `check: failed`, `size wrong` | The art is not exactly the grid's pixel size. Re-paint, or re-export from the right file; never resize to hide it. |
| `check: failed` with a low wall score | `painting.md`, "When walls drift". |
| Exit 2 with "this step needs Blender" | No Blender, or the profile's `blender` path is gone (the message says which). `blender.md`. |
| Exit 7 from `prop3d` | The DINOv3 encoder is not placed; it is a manual download, see `licences-output.md`. |
| Foundry export fails for a small `px` | Foundry's minimum grid size is 20 px; use a larger `px`. |

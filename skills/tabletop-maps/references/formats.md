# Export formats

What `tabletop.ps1 export` writes, and the facts about each target format it relies on. Researched 2026-11-28. Anything marked **unverified** could not be confirmed from a public source on that date. Step-by-step import instructions per tool, and TaleSpire, Owlbear Rodeo and custom apps, are in `platforms.md`; this page holds the format facts behind them.

    tabletop.ps1 export LAYOUT.json --to uvtt|foundry|roll20|generic|glb|stl|all [--level ID] [--allow-no-art] --out DIR
    tabletop.ps1 export LAYOUT.json --to stl [--cell-mm 25.4] [--bed 220x220] [--step-mm MM] [--clearance-mm 0.2] [--level ID] --out DIR

Each target writes into its own folder, `DIR\uvtt`, `DIR\foundry`, `DIR\roll20` and `DIR\generic`, and prints `output <path>` for every file. A target is written all or nothing: when anything fails, its folder is left as it was (a new one is removed). Exit 0 when every target worked, 1 on bad input or when any target failed (an unexpected error in one target is reported as `<target>: export failed (...)` and the other targets still run).

**Re-exporting into the same folder** replaces the earlier export exactly: files the earlier export wrote that are not part of the new one (another level, an old map name) are removed, in the same all-or-nothing step. Only files an export wrote, and that are still exactly as it wrote them, are ever removed. `generic\` knows them from its `manifest.json`, and the other folders from a small `.tmaps-export.json` listing; both record each file's size and sha256. A stale file whose size or hash no longer matches (you edited it in Dungeondraft, or retouched `map-L2.png`), or that the listing has no hash for, is kept, with a note `kept <file>: changed since the last export`, and it is left out of the new manifest or listing, so later exports leave it alone too. Overwriting a file the new export writes again under the same name is ordinary export behaviour. Your own files in these folders, and anything else in `DIR`, are never touched.

## Contents

- Levels and art
- Walls
- Universal VTT (`.dd2vtt`)
- Foundry VTT scene (`*.foundry-scene.json`)
- Roll20
- Generic package
- 3D scene (`--to glb`)
- Printable tiles (`--to stl`)

## Levels and art

- `--level ID` exports one level. Without it every level that has a painted map is exported. A level with no painted map is skipped, with a note. So is a roof source (a level with id `roof`, or whose cells are only `roof` and `void`) when more than one level is exported: the note says it is a roof layer source, and `--level roof` exports it anyway.
- The painted map is the level's `map`, or `art.map` for the first level, relative to the layout file. It must be exactly the grid's `size_px`.
- Every 2D target (`uvtt`, `foundry`, `roll20`, and the maps in `generic`) needs an image. With no painted map the target fails ("paint the level first") unless `--allow-no-art`: the guide colour image (`guides` → `colour.png`) is then rendered on the fly and used instead, so a blockout can go to the table. That image now has the layout's walls, doors and windows drawn into it (as in the colour plate `paint` starts from), so a blockout shows its walls. The 3D scene needs no image: a level with no painted map gets each cell's guide colour as a vertex colour (and a note), with or without the flag, so `--to glb` never exits 1 for a missing map. In `generic`, the scene covers the same levels as the maps (a level skipped for want of art is skipped there too).
- File names carry the level id when the layout has more than one level (`Crypt-ground.dd2vtt`, `map-ground.webp`).
- File names come from the map name, made safe for Windows: NFKC-normalised; format characters (Unicode category Cf, such as zero-width spaces) and the line and paragraph separators (U+2028, U+2029) removed; `< > : " / \ | ? *` and control characters become `-`; leading and trailing dots and spaces are trimmed; dots inside the name become `-` (dd-import takes everything before the first dot as the map's name and its uploaded image's name, so `St. Mary's Crypt` would upload as `St.png`); a reserved device name (CON, PRN, AUX, NUL, COM1-9, LPT1-9, CONIN$, CONOUT$) gets a trailing `_`; at most 80 characters; `map` when only `-`, dots or spaces are left. Letters in any script are kept. The unchanged name stays in the scene name, the manifest and `layout.json`.

## Walls

Walls are exported as stored in the layout. Every target first removes exact and reversed duplicates and segments under 0.5 px (after rounding to the target's units), so no export holds a degenerate wall.

| Layout `kind` | Universal VTT | Foundry VTT (v14) |
|---|---|---|
| `wall` | `line_of_sight` | door NONE, sight/light/sound/move NORMAL |
| `door` | portal, `closed: true`, also when `open` (see below) | door DOOR, `ds` CLOSED (OPEN when `open`) |
| `secret` | portal, `closed: true` (UVTT cannot say "secret") | door SECRET, `ds` CLOSED (OPEN when `open`) |
| `window` | portal, `closed: false` | door NONE, sight/light/sound PROXIMITY, `threshold: {sight: 10, light: 10, sound: 10, attenuation: true}`, move NORMAL |
| `terrain` | `objects_line_of_sight` | door NONE, sight LIMITED, light LIMITED, sound NORMAL, move NORMAL |

In Foundry, `move: NORMAL` means the wall blocks movement. Windows follow Foundry's v14 convention (walls article: windows "block movement, and only block sight and sound beyond a certain distance"): PROXIMITY with a 10 ft threshold, the same values dd-import 6.1.2 writes for windows (`threshold: {attenuation: true, light: 10, sight: 10}`), plus the same distance for sound.

**Doors start closed in UVTT.** Every UVTT reader treats `closed: false` as a window (Roll20 imports it as a closed window; dd-import writes it as a non-door Proximity wall), so a door that is open in the layout is still written `closed: true`, with a note: open it in the VTT. The Foundry scene keeps it open (`ds` OPEN).

## Universal VTT (`.dd2vtt`)

The Universal VTT format (`.dd2vtt`, `.uvtt` and `.df2vtt` are the same JSON) has no public specification. The fields below are taken from two readers and a real Dungeondraft file:

- dd-import ("Universal Battlemap Importer" for Foundry), `ddimport.js`, module version 6.1.2 (Foundry 14): https://github.com/moo-man/FVTT-DD-Import
- uvtt2fgu (UVTT to Fantasy Grounds), `uvtt2fgu.py` and its sample `exampleMaps/sampleMap.dd2vtt` (written by Dungeondraft, `"format": 0.3`): https://github.com/Imagix/uvtt2fgu
- Roll20 blog, "New Page Options, Including UVTT Uploads!" (2026-07-16): https://blog.roll20.net/posts/page-menu-updates/
- Roll20 help, "Universal Virtual Tabletop (UVTT) Support" (updated 2026-11-12; page read on 2026-11-28): https://help.roll20.net/hc/en-us/articles/41643201127831-Universal-Virtual-Tabletop-UVTT-Support

| Field | What we write | Source |
|---|---|---|
| `format` | `0.3` | sample file |
| `resolution.map_origin` | `{x: 0, y: 0}` | sample (Dungeondraft writes the crop origin); both readers subtract it |
| `resolution.map_size` | `{x: width/px, y: height/px}` in grid units at full float precision (not whole numbers on hex), nudged up by an ulp or two when needed so that `map_size × pixels_per_grid` is the pixel size or a hair above it, never below | dd-import: scene and canvas width = `map_size.x * pixels_per_grid`, and the canvas truncates (670.9999999999999 would lose a column) |
| `resolution.pixels_per_grid` | `px` | both readers |
| `line_of_sight` | list of polylines `[{x, y}, ...]` in grid units; segments that share an end (within 0.01 px) are joined | both readers |
| `objects_line_of_sight` | the `terrain` walls, as polylines | Roll20 help (verified, below): imported as transparent Dynamic Lighting barriers that block movement but let sight pass, which is our terrain. Dungeondraft writes "Block Light" object outlines here. **dd-import 6.1.2's single-file import ignores this field** (`_handleImport` → `_addLevelData` → `GetWalls` reads only `line_of_sight`); only its legacy multi-file modes read it, with "Object Walls" on, and then as ordinary opaque walls. Foundry users should import our Foundry scene instead, which keeps terrain LIMITED. The export prints a note when terrain walls go to UVTT. |
| `portals[]` | `position` = midpoint, `bounds` = the two ends, `rotation` = `atan2(dy, dx)` in radians, `closed`, `freestanding: false` | sample: a vertical door from (7, 2.5) to (7, 3.5) has position (7, 3) and rotation 1.570796. dd-import reads only `bounds` and `closed`; uvtt2fgu also reads `rotation` |
| `environment` | `{baked_lighting: false, ambient_light: "ffffffff"}` | sample |
| `lights[]` | `position` (grid units), `range` = `radius_px / px` (grid units), `intensity` (0 to 1), `color` = `"ff" + rrggbb`, `shadows: true` | sample (`"color": "ffeccd8b"`); dd-import reads the colour as `"#" + color.substring(2)`, so the first byte is alpha |
| `image` | base64 PNG of the map, exactly `size_px` | sample is PNG; dd-import sniffs PNG, WebP (`RIFF`) and JPEG. PNG is the safe choice for other importers; Roll20's WebP support is not stated (**unverified**) |

Notes:

- dd-import's light import sets `dim = range × grid distance`, `bright = dim / 2` and `alpha = 0.05 × intensity`. Our Foundry export uses the same `dim`/`bright` rule.
- dd-import drops cave-wall points closer than 0.3 grid units at low "Fidelity". Our wall pieces are a hex edge (0.577 grid units) or longer, so nothing is dropped.
- **Hex grids.** UVTT has no grid type. `pixels_per_grid` is our `px` (the flat-to-flat size, as in Foundry), and the export writes a `*.hex-grid.txt` note beside the `.dd2vtt`. After importing, set the scene or page to the right hex type yourself: in Foundry the type from the table in `grids.md` (2 to 5); in Roll20 a hex page in the matching orientation, then check that the cells line up. Roll20's help page does not mention hex grids, so whether Roll20 keeps walls exactly where they were after you switch a page to hex is **unverified** (walls are free lines on the Dynamic Lighting layer, so they should not move).
- Layers (`art.layers`: roofs and animations) are not part of UVTT and are left out, with a note.
- A large map makes a large file: an 8400×5600 map is roughly 4/3 of its PNG size. The export streams the image, so memory stays small (about 12 MB of Python memory for a 50 MB PNG).

## Foundry VTT scene (`*.foundry-scene.json`)

Version: **Foundry VTT 14.370** (stable). The scene records `_stats.coreVersion: "14.370"`. Sources, read 2026-11-28:

- API docs v14 (footer "14.370 Stable"): https://foundryvtt.com/api/v14/modules/CONST.html, `CONST.GRID_TYPES`, `CONST.WALL_DOOR_TYPES`, `CONST.WALL_DOOR_STATES`, `CONST.WALL_MOVEMENT_TYPES`, `CONST.EDGE_SENSE_TYPES`, `CONST.OCCLUSION_MODES`; interfaces `SceneData`, `LevelData`, `WallData`, `AmbientLightData`, `TileData` under https://foundryvtt.com/api/v14/interfaces/
- League of Foundry Developers' type definitions, package `@league-of-foundry-developers/foundry-vtt-types` version 14.370.0, `src/foundry/client/documents/{scene,level,wall,ambient-light,tile}.d.mts`, `src/foundry/common/documents/scene.d.mts`, `src/foundry/common/data/data.d.mts`, `src/foundry/common/constants.d.mts`: https://github.com/League-of-Foundry-Developers/foundry-vtt-types
- Walls article (v14.369): https://foundryvtt.com/article/walls/

### Constants

| Constant | Values |
|---|---|
| `GRID_TYPES` | GRIDLESS 0, SQUARE 1, HEXODDR 2, HEXEVENR 3, HEXODDQ 4, HEXEVENQ 5 |
| `WALL_DOOR_TYPES` | NONE 0, DOOR 1, SECRET 2 |
| `WALL_DOOR_STATES` | CLOSED 0, OPEN 1, LOCKED 2 |
| `EDGE_SENSE_TYPES` (v14 name; `WALL_SENSE_TYPES` is a deprecated alias since v14) | NONE 0, LIMITED 10, NORMAL 20, PROXIMITY 30, DISTANCE 40 |
| `WALL_MOVEMENT_TYPES` | NONE 0, NORMAL 20 |
| `EDGE_DIRECTIONS` | BOTH 0, LEFT 1, RIGHT 2 |
| `GRID_MIN_SIZE` | 20 |

Grid type per layout grid: see `grids.md` (square 1; hex-pointy odd 2, even 3; hex-flat odd 4, even 5). `grid.size` is `px` (flat-to-flat on hex). **Foundry's minimum grid size is `CONST.GRID_MIN_SIZE` = 20 px** (`grid.size` "must be an integer number of pixels, 20 or greater"): with a smaller `px` the `foundry` target fails, and the generic package is written without its Foundry scene (with a note).

### What the scene holds

- `name` (the map name, plus the level name when the layout has several levels), `width`, `height` = `size_px` (integers), `padding: 0`, `shiftX: 0`, `shiftY: 0`. Padding 0 keeps scene coordinates equal to image pixels, so walls and lights need no offset.
- `grid`: `{type, size: px, distance: 5, units: "ft"}`.
- **v14 levels.** In v14 the background image lives on a Level, not on the Scene (`Scene#background` is a deprecated read-only shim; `BaseScene._LEVELS_PROPERTY_MAP` maps `background.src` to the level's `background.src`). The scene has one level, `_id: "defaultLevel0000"` (the id Foundry's `BaseScene.metadata.defaultLevelId` names), `name`, `elevation: {bottom: 0}`, `background: {src}`, and `initialLevel` points at it. Walls and lights carry `levels: ["defaultLevel0000"]`.
- The scene also carries the pre-v14 `background: {src}`, for older Foundry versions. The v14 Scene schema has no `background` field (only a deprecated getter shimmed from `levels[0]`), so v14 drops it at worst; the level's own `background.src` is what v14 reads. dd-import 6.1.2 (verified for Foundry 14) builds the same `levels: [{_id: "defaultLevel0000", name, background: {src}}]` shape. A live import into Foundry has not been tried.
- `background.src` is the image file name next to the scene (`foundry`) or `map.webp` (`generic`). Foundry resolves it against its user Data folder: upload the image (for example to `worlds/<world>/maps/`) and fix the path in the level's background if it is not at the Data root.
- `walls[]`: `{_id, c: [x0, y0, x1, y1], light, sight, sound, move, door, ds, dir: 0, levels}`, plus `threshold` on windows. v14 requires **integer** wall coordinates ("must be a length-4 array of integer coordinates"), so ends are rounded to whole pixels. On hex grids a wall therefore moves by up to 0.5 px.
- `lights[]`: `{_id, x, y, elevation: 0, walls: true, vision: false, levels, config: {dim, bright, color, alpha, angle: 360}}`. `x`, `y` are integers (rounded). `dim` = `radius_px / px × 5` (feet), `bright` = `dim / 2`, `color` = the layout's `#rrggbb`, `alpha` = `0.5 × intensity` (0.5 is Foundry's default light alpha; intensity 1 gives the default). `LightData` field names (`alpha`, `angle`, `bright`, `color`, `dim`, `luminosity`, ...) are from the v14 `LightData.defineSchema()` page and the 14.370 types.
- `tiles[]`: one per roof and animation layer: `{_id, texture: {src, anchorX: 0, anchorY: 0, fit: "fill"}, x, y, width, height, elevation, sort, rotation, alpha, hidden, locked: true, occlusion: {modes, alpha: 0}, restrictions: {light: false, weather}, levels}`, plus `video: {loop: true, autoplay: true, volume: 0}` on a clip. A roof has `elevation: 10`, `occlusion.modes: [1]` (`CONST.OCCLUSION_MODES.FADE`: the whole roof fades over a token under it) and keeps weather out; an animation lies on the floor (`elevation: 0`, no occlusion). Roofs cut from the `roof` level go on the top playable level's scene.
  - `occlusion.modes` is a set of numbers in v14: 1 fade, 2 surface, 4 radial, 8 vision; `[]` is none. The API's `TileOcclusionData` page still shows the old `mode`, but the 14.371 client turns `mode: 1` into `modes: [1]`.
  - `x`, `y` is where the tile's anchor sits, and the default anchor is 0.5 (the centre), so the export always writes the anchor as (0, 0), the top-left corner.
  - Checked 2026-12-29: an exported scene with walls, doors, lights, a roof and a clip passes strict validation by the 14.371 client's own `BaseScene`, which keeps every field except the pre-v14 `background`. An import into a running world has not been tried.
  - A clip without transparency (an MP4 with a separate mask) is left out with a note: it would cover the map around the water.
- `_id`s are 16 letters and digits, derived from the map name, level and index, so a re-export gives the same ids.

### Importing

1. Create an empty scene in Foundry (Scenes tab, Create Scene).
2. Right-click it in the Scenes sidebar, **Import Data**, pick the `.foundry-scene.json`.
3. Upload the map image and set the level background path if needed (see above).

## Roll20

Verified against Roll20's help page "Universal Virtual Tabletop (UVTT) Support" (https://help.roll20.net/hc/en-us/articles/41643201127831-Universal-Virtual-Tabletop-UVTT-Support, updated 2026-11-12, read 2026-11-28) and the Roll20 blog (https://blog.roll20.net/posts/page-menu-updates/, 2026-07-16).

`--to roll20` writes the same `.dd2vtt` as `uvtt` plus `ROLL20.md` with these steps:

1. Open the game and go to the **Page Menu**.
2. Click **Create Page**.
3. Choose **Upload Background**.
4. Pick the file. Roll20 accepts `.uvtt`, `.dd2vtt` and `.df2vtt`.

What lands where:

- The map image goes on the Map layer; walls, doors, windows and lights go on the Dynamic Lighting layer.
- A portal with `closed: true` imports as a closed door; `closed: false` imports as a closed window (sight passes, movement is blocked).
- `objects_line_of_sight` imports as transparent barriers that block movement but let sight pass.
- Secret, Locked and Opened are set after the upload, by right-clicking the portal. That is also where an open door from the layout gets opened (it arrives closed, see "Doors start closed").

Limits: one level per file (a multi-level layout gives one file per level, one page each); animated content does not carry over; only the image counts toward storage; the upload size limit depends on the subscription tier. Dynamic Lighting needs a subscription; free accounts see the static map.

Hex: the help page does not mention hex grids. After the upload, set the page to hex yourself (Page Settings) and check the alignment; see the hex note above.

## Generic package

`--to generic` writes a folder another tool (or a person) can use without this skill:

| File | What |
|---|---|
| `map.webp` | the map, lossless WebP |
| `map.png` | the map, PNG |
| `map.dd2vtt` | Universal VTT, as above |
| `map.hex-grid.txt` | hex grids only: the grid type to set after a UVTT import |
| `foundry-scene.json` | Foundry scene referencing `map.webp` (left out, with a note, when `px` is under Foundry's minimum of 20) |
| `map.glb` | the 3D scene: every exported level stacked, textured with the painted maps (see "3D scene" below); a level with no art gets vertex colours |
| `layout.json` | the layout, with `map`, layer and prop paths rewritten to the package's own files |
| `layers/...` | `art.layers` files (and their masks), keeping their paths relative to the layout |
| `props/...` | prop `asset` images, keeping their paths relative to the layout |

A layer or prop file outside the layout's folder (an absolute path, or one with `..`) goes under `layers/external/<hash>/` or `props/external/<hash>/`, the hash taken from its full source path, so two different files called `tree.png` never overwrite each other. Any remaining clash (names differing only in case) gets a `-2` suffix.
| `manifest.json` | see below |

With more than one level, the map, `.dd2vtt` and scene names carry the level id (`map-ground.webp`).

`manifest.json`: `{version: 1, name, grid: {type, px, cols, rows, offset}, size_px: [w, h], levels: [{id, name, elevation_ft, art: "painted" | "guide", files: {...}}], skipped_levels, files: {path: {bytes, sha256}}, scene: {file, format, units, up, m_per_px, cell_m, origin, axes, levels: [{id, y_m, art, nodes}], texture_px, texture_scale}, models: [{id, kind, used_by, commercial_output}], created}`. `models` lists every checkpoint and LoRA recorded in each level's `paint` (and in `meta.paint` / `meta.paint_roof` when they differ), plus the video model of each `anim` layer (`kind` is `checkpoint`, `lora` or `video`), once each with the level ids (or `anim`) in `used_by`; `commercial_output` comes from local-ai-art's model catalogue (`assets/models.json`) or a LoRA's `lora.json`, and is `"unknown"` when neither can be found. `files` lists every file in the package except `manifest.json` itself. Only the map image formats hold the picture: the scene and the manifest reference files, and only the `.dd2vtt` embeds it.

Memory: the map is decoded once for both `map.webp` and `map.png` and freed before the `.dd2vtt` is written. Lossless WebP is the expensive step: for an 8400×5600 map the process peaked at about 1.07 GB, of which libwebp's lossless encoder alone takes about 850 MB (measured 2026-11-28 by encoding the decoded image on its own; the encoder settings change it little). Allow about 1.1 GB of free memory for a generic export of a map that size.

## 3D scene (`--to glb`)

`--to glb` writes `DIR\glb\map.glb` (a glTF 2.0 binary: metres, Y up) and `DIR\glb\manifest.json`. `--to all` does not write this folder: it carries the 3D scene through `generic` instead (see "In the generic package" below). It follows the rules above for re-exports (the folder's `manifest.json` lists the files it owns, with size and sha256; stale files are removed only when unchanged) and is written all or nothing.

- **Files.** No `--level`: one file per level (`map-<level id>.glb`, or `map.glb` for a one-level layout), a roof source skipped as in the other targets. `--level ID`: that level only. `--level all`: every non-roof level in one `map.glb`, stacked by `elevation_ft` x 0.3048 (the level's index x 3.2 m when it has none); the lowest level in a file sits at y = 0.
- **Coordinates.** Pixel (x, y) is (x, elevation, y) x `scale / px` metres, one cell = 1.524 m. The map's top-left corner is the origin and +Z runs down the image.
- **Nodes.** `level <id>` (the floor), `level <id> walls`, `level <id> prop <prop id>`, `stairs <lower>-<upper>`, `roof <id>`. Each level's nodes carry its elevation as their translation, so a viewer can hide or move a level, and the roof nodes can be hidden to look into the rooms.
- **Floors.** One mesh of every cell that is neither solid nor `void` (square or hex), textured with the level's painted map (`map`, else `art.map` for the first level): UV = pixel / `size_px`. glTF's UV origin is the top-left of the image with V pointing down, the same as image rows, so V is not flipped (checked by importing the file in Blender 5.3: the map's top-left corner lands on Blender's UV (0, 1), which is the top-left of its bottom-origin images). A map over 8192 px on a side is downscaled with the factor recorded in the manifest (`textures`) and in a note; the UVs are fractions, so nothing else changes. With no painted map the floor takes each cell's `guide_color` as a vertex colour and a note says so.
- **Heights.** A `heights` digit raises its cell by 5 ft per step (1.524 m); vertical faces fill the sides of a raised cell down to its lower neighbour (or down to the level floor at a void, a solid cell or the map's edge), so the floor has no gaps.
- **Walls.** A box centred on each wall segment, 0.2 m thick, one plain light stone-grey material. Height: 3 m on the top level; a level with another level above it is one storey high (the gap to the next floor, 3.048 m for the generators' 10 ft storeys), so a stacked building has no see-through slit. A given `wall_height_m` overrides both. A wall stands on the higher of the two cells beside it, so on a raised cell (`heights`) it sits on the cell's top and a terrain lip stays on top of its step. On layouts made by the `outdoor` and `district` generators (`meta.generator`), a plain wall on the map border is only a 0.5 m lip, so a meadow is not fenced in by 3 m stone; dungeon, cave, building and hand-made layouts keep full-height border walls. Walls are not textured in v1. A segment's ends are not extended, so two walls meeting at a corner leave a 0.1 m notch on the outside of the corner. `secret` is built as a wall; a closed `door` leaves a gap exactly its length under a lintel (above 2.1 m); an `open` door is left fully open (no lintel); a `window` has a 0.9 m sill and the same lintel; `terrain` is a 0.5 m lip.
- **Stairs.** A `stairs` region whose cells repeat exactly on the next level up becomes a stepped ramp (about 0.2 m a step) rising from the side that opens onto the lower level's floor. Each tread is the region's own cell polygons clipped to the step, so a hex stairwell is filled exactly; the stairwell cells have no floor on the upper level, so nothing overlaps the top tread. A stairs region that no adjacent level repeats exactly builds nothing and gets a note.
- **Props.** A prop whose `asset` ends in `.glb` has its meshes copied into the file (read by the scene builder's own reader, node transforms and `KHR_texture_transform` applied), scaled uniformly to fit its footprint, stood on the floor and turned by `rot_deg`; every primitive of every mesh becomes its own node (each keeps its material), and images are read from the GLB itself or from a file next to it (never outside the prop's folder; a data-URI image is skipped with a note and the part stays untextured). A file that cannot be used (compressed with Draco or meshopt, sparse accessors, malformed) becomes a placeholder box with a plain note. A PNG, WebP or JPEG `asset` (a top-down cut-out) becomes a flat alpha-blended quad of the footprint 2 cm above the floor. A prop with no asset, or whose file is missing, is a 0.9 m box of its footprint in one warm colour.
- **Roofs.** Each `art.layers` entry of kind `roof` is a separate textured quad (transparent where the cut-out is) at the level's floor + 3 m, named for the level in its `level` field; a layer whose level is the roof source, or that names none, caps the layout's top building level.
- **Material `height` is not used in v1.** Water, lava and rubble are flat at the level floor; only `heights` digits raise a cell (the 2D depth guide does add the material height, so the two differ there).
- **The level id `all` is reserved** (`layout check` refuses it): `--level all` always means every level.
- **Big maps.** A painted map over 200 MP (megapixels) still builds: the scene adds a note, and the texture is shrunk to the writer's cap (8192 px on the long side) with Lanczos, which is slow at that size. A map over 400 MP is refused with exit 1 ("over the 400 MP limit"); paint a smaller one.
- **In the generic package.** `--to generic` (so `--to all`) also writes `map.glb`: every exported level stacked in one file, built exactly as above. The generic manifest lists it in `files`, adds `levels[i].files.glb`, and has a `scene` block: `{file: "map.glb", format: "glb", units: "m", up: "Y", levels: [{id, y_m, art, nodes: [node names]}], texture_px, texture_scale}`. `--to glb` stays a standalone 3D-only target that owns only its own `glb\` folder and never edits `generic\`.
- **Manifest.** `glb\manifest.json` has the generic package's shape (`files` with `{bytes, sha256}`, `models` with the licence status of every model behind the art) plus `format: "glb"`, `units`, `levels` (`y_m`, the file, `art`: painted or guide) and `textures` (`texture_px`, `texture_scale` per file).

## Printable tiles (`--to stl`)

    tabletop.ps1 export LAYOUT.json --to stl [--cell-mm 25.4] [--bed 220x220] [--step-mm MM] [--clearance-mm 0.2] [--level ID] --out DIR

`--to stl` writes one level as binary STL tiles, `tile_<r>_<c>.stl` (1-based tile row and column), plus `PRINT.md` (the settings, print settings, a tile map laid out as the map is seen from above, and each tile's cells, size and place). It is not part of `--to all`. Everything goes in `DIR\stl`: the tiles themselves for a one-level layout, and `DIR\stl\<level>` for each level of a several-level one. One level is printed per run (`--level ID`; the default is the first level that is not a roof source, with a note naming the others). One `.tmaps-export.json` listing in `DIR\stl` owns every level's files: a run carries the other levels' unchanged files forward, so the levels' runs sit side by side. A layout that goes from one level to several, or back, has the old layout's files removed by the rules at the top of this page (hash-gated: a file you changed is kept, with a note). Re-exports and all-or-nothing writing follow those rules too, and `PRINT.md` lists any stale file that was kept under "Kept from an earlier export (changed by you)", so it is not printed by mistake.

- **Units.** Millimetres, Z up, X to the right of the image and Y up the image (the print seen from above looks like the map). Each tile's own corner is at (0, 0, 0). One cell is `--cell-mm` (default 25.4: the side of a square cell, or a hex's flat-to-flat width).
- **Sizes scale with the cell.** At 25.4 mm the base is 3 mm, walls 25 mm high and 4 mm thick; another `--cell-mm` scales all three in proportion (12.7 mm cells: 1.5 mm base, 12.5 mm walls, 2 mm thick), so the model shrinks as a whole. `heights` steps raise the floor by `--step-mm` each (default: the cell size, as one step is 5 ft like one cell). The API (`tmaps.print3d.build_print_tiles`) can set each one explicitly.
- **What is built.** A base under every cell that is not `void`. Walls are centred on their segment and stand on the higher cell beside them: `wall` and `secret` at full height, doors (open or closed) a gap, a `window` cut down to the sill (0.3 x the wall height, as 0.9 m of a 3 m wall), and `terrain` a lip (0.5 m of 3 m). On outdoor and district maps a plain wall on the map border is a lip too, as in the 3D scene. Solid cells are a full-height block only within one cell of a floor (the 8 around on a square grid, the 6 on hex); deeper rock is the base only, to save plastic. Material heights (water, rubble) print flat.
- **Closed solids.** Each tile is a closed heightfield solid on a raster of about 0.5 mm (`cell_mm / n` with `n` even, so square cell edges fall on raster lines): merged top and bottom faces and vertical sides, each split wherever another face's corner touches its edge, so every edge is shared by exactly two faces and the normals face out. Each tile is one connected piece: a piece of a tile under 4 mm² (a pin a hex zigzag left on the wrong side of a seam) goes to the tile it touches, and so does a bigger stray piece when that tile still fits the bed. Only a piece cut off by void and touching no other tile stays apart (two rooms with void between them); PRINT.md gives the piece count for such a tile.
- **Checks and repair.** Every tile is checked before anything is written. A tile that fails is repaired with Blender when one is found (`scripts\blender\repair_stl.py`: holes filled, loose parts unioned, a 0.25 mm voxel remesh, flat areas merged and triangulated; a few seconds and about 1 GB of memory for a whole 205 x 178 mm tile). The repair is used only when it is closed, has at most 200,000 triangles, keeps the volume within 0.5 % and the bounds within one voxel. Otherwise, or when Blender is missing (also when the profile names a Blender that no longer exists), the export exits 1 naming the tile and writes nothing.
- **Tiles.** Split along whole cells by column and row ranges (on hex, every tile edge follows the hex zigzag) into the fewest tiles that each fit `--bed` (default 220x220) minus a 5 mm margin on every side, walls included, without rotating. The cells are spread evenly over the tiles, so there is no sliver. Every cell is in exactly one tile. A wall on the line between two tiles is built once, by the tile that comes first in reading order (the upper or left one): it stands half over the neighbour's edge, and the neighbour's floor is cut back by half the wall's thickness. A tile with only `void` cells is not written, and a note says so.
- **Seam clearance.** Each tile's edges along a seam with its neighbour are set back by `--clearance-mm` (default 0.2, so neighbours have a 0.4 mm gap and seat without sanding; it must stay under half the raster, about 0.25 mm). The map's own edges are not set back.
- **PRINT.md.** Cell ranges are the layout's column and row numbers, from 0. "From the map's top-left" is where the tile's corner is, in mm right and down from the map's top-left corner; a negative value means the tile reaches past the map's edge (half a wall's thickness, where a wall stands on the edge). Print settings: flat on the base, no supports (nothing overhangs), 0.2 mm layers, a brim optional.

# Platforms: getting a map into the table

Five targets, plus a 3D scene and printable tiles (below). Run `export` once (`--to all` writes every package), then follow the section for the user's tool. This skill installs and buys nothing; Foundry and Roll20 need the user's own licence or account, and what a free Roll20 account can do is noted below. Format facts, field tables and what is verified are in `formats.md`; hex handling is in `grids.md`.

    tabletop.ps1 export LAYOUT --to uvtt|foundry|roll20|generic|glb|stl|all [--level ID] [--allow-no-art] --out DIR

| Target | Folder | Main file |
|---|---|---|
| Foundry VTT | `DIR\foundry` | `<name>.foundry-scene.json` + the map image |
| Roll20 | `DIR\roll20` | `<name>.dd2vtt` + `ROLL20.md` |
| Universal VTT (any reader) | `DIR\uvtt` | `<name>.dd2vtt` (+ `.hex-grid.txt` on hex) |
| Owlbear Rodeo and other image-plus-grid VTTs | `DIR\generic` | `map.png` or `map.webp` + `manifest.json` |
| A custom app | `DIR\generic` | `manifest.json` + `layout.json` (+ `map.glb` for 3D) |

TaleSpire has no folder: see below.

## Contents

- Foundry VTT (v14)
- Roll20
- TaleSpire
- Other 3D routes (researched 2026-11-29, nothing tried)
- Owlbear Rodeo and other image-plus-grid VTTs
- A custom app
- Quick check after any import
- 3D previews and miniatures you own

## Foundry VTT (v14)

The scene export targets Foundry VTT 14 (`_stats.coreVersion` 14.370). In v14 the background image belongs to a level, so the scene JSON puts it in `levels[0].background.src`, and walls and lights carry that level's id.

1. In Foundry, create an empty scene (Scenes tab, Create Scene) and close the settings window that opens.
2. Right-click it in the Scenes sidebar, **Import Data**, and pick `<name>.foundry-scene.json`.
3. Upload the map image into Foundry's Data folder (for example `worlds/<world>/maps/`). The export writes it next to the scene file with the map's name and its own extension (`<name>.png`, or `<name>-<level id>.png` on a multi-level layout), and the scene's background path is just that file name, which Foundry resolves from the Data root. So either upload the image to the Data root, or edit the level's background path (in v14 the background image belongs to the level, not the scene) to where you uploaded it. A scene with the right grid but no picture has the wrong background path.
4. Check the grid: the scene carries the grid type, `px` as the grid size, 5 ft per cell, and padding 0, so walls and lights sit in image pixels with no offset.

- **What comes across:** walls (wall, door, secret door, window as a proximity wall, terrain as limited), doors with their closed or open state, and lights (dim and bright radius from the layout). Hex: the scene's hex type is set for you; wall ends are whole pixels in v14, so a wall on a hex grid is up to 0.5 px off.
- **Roofs and animated layers come across as tiles.** A roof fades when a token walks under it; an animated layer loops silently. Their files are in the export's `layers\` folder: upload that folder next to the map image, and if the map is not at the Data root, fix the tiles' image paths the same way as the background's. An animated layer without transparency (MP4 plus mask) is left out with a note; run `anim` again with a `.webm` `--out` and ffmpeg installed. `export` skips the `roof` level as a map (its roofs are the tiles; `--level roof` exports it anyway).
- **Minimum grid size is 20 px.** v14's `CONST.GRID_MIN_SIZE` is 20, and a smaller `px` fails the `foundry` target. An older Foundry help article names 50 px; if the user's Foundry complains, use a larger `px`.
- **Several levels: one scene per level.** `foundry` writes one scene file per level with a painted map (`<name>-l0.foundry-scene.json`, `<name>-l1...`), each with its own image. Import each as its own scene. Foundry v14 can hold several levels in one scene, but the export does not build that; linking the floors (a journal note, a stairs tile, or a module) is up to the user and not covered here. The `stairs` region in a generated building's layout says where the stairs are. The `roof` level is skipped unless asked for (see below).
- **Alternative route (UVTT).** The free `dd-import` module ("Universal Battlemap Importer") reads the `.dd2vtt`. It reads `line_of_sight` and portals but ignores `objects_line_of_sight` in a single-file import, so terrain walls are lost, and the grid type is not carried, so set the hex type by hand. Prefer the scene JSON unless the user already works with dd-import.
- **After importing:** right-click the scene and choose **Activate**, or players aren't taken to it. A new world starts paused, and players can't move until the Gamemaster unpauses. As Gamemaster, a roof fades only while the token under it is selected.
- **Tested** by a real import into Foundry 14.371 (2026-12-29, one single-level square map with guide colours): walls, doors, a secret door, lights, sight, a fading roof and a looping transparent clip all worked. Hex and multi-level maps have not been imported. If the picture is missing, check the background path first (the scene's **Basics** tab, **Initial Level > Background Image**), then the tiles' image paths.

## Roll20

Roll20 reads UVTT natively; `--to roll20` writes the `.dd2vtt` and a `ROLL20.md` with these steps (verified against Roll20's own help page, see `formats.md`):

1. Open the game and go to the **Page Menu**.
2. Click **Create Page**, then **Upload Background**.
3. Pick the `.dd2vtt` file (Roll20 also accepts `.uvtt` and `.df2vtt`).

- **What lands where:** the image on the Map layer; walls, doors, windows and lights on the Dynamic Lighting layer. Doors import **closed** (an open door in the layout is exported closed too, so open it in Roll20). Windows import as windows. Terrain imports as transparent barriers that block movement but let sight pass. Secret, Locked and Opened are set after the upload by right-clicking the portal.
- **Hex:** the file carries no grid type, and this project has not verified Roll20's hex menu labels, so go by what the cells look like. `hex-flat` maps have flat-top cells (a flat edge at the top and bottom, hexes in columns); `hex-pointy` maps have pointy-top cells (a point at the top and bottom, hexes in rows). In Page Settings, choose the Roll20 hex option whose cells look like the image's, and set the cell size so one hex matches `px`, which in our files is the **flat-to-flat** distance (across the cell between two parallel edges), not the point-to-point one. Then check the alignment at the top-left, centre and bottom-right. Whether Roll20 keeps walls in place after the switch is unverified; they are free lines, so they should not move. The `.hex-grid.txt` next to the file says the type, offset and `px` for this map.
- **One level per file.** A multi-level layout gives one `.dd2vtt` per level (the level id is in the name); make one page per level.
- **Free tier:** Dynamic Lighting needs a Roll20 subscription; a free account sees the static map. Only the image counts toward storage, and the upload size limit depends on the subscription tier. Animated layers (`anim`) and roofs do not carry over: the roof level is skipped by `export` (a layer source), so a Roll20 page shows the floor plan only; a roof or an animation there is a manual job (unverified: put the roof PNG from the generic package's `layers\` on the Map or Token layer by hand, or leave it out).

## TaleSpire

TaleSpire has no map import: it builds scenes in-game from its own 3D tiles and props, so a painted 2D map and its walls cannot be loaded into it, and nothing this skill exports opens in it. Do not promise otherwise.

The research, with URLs and what is unverified, is in `talespire.md` (read 2026-11-29).

- **Route chosen: reference only.** Use the painted map and the `layout show` preview as a reference for building the scene by hand, or share them outside the game.
- **Scale.** One map cell is 5 ft; build one TaleSpire tile per cell (an assumption, see `talespire.md`). A brief's `platforms` field is informational only.
- **Manual and optional: a single 3D prop** (`prop3d`'s `PROP.glb`) as a custom asset. That needs Unity (the version is unknown) and a community plugin, both the user's own manual steps at their own risk. The skill runs and installs none of it.
- 3D scenes (`map.glb`), a preview render of one and printable STL tiles are in `formats.md` and `print.md`; `render3d preview` shows a scene without a VTT. Miniatures from Hero Forge or similar sellers are covered below.

## Other 3D routes (researched 2026-11-29, nothing tried)

Package pages were read, not run. None is a route this skill supports; they are what the user could try by hand.

| Tool | Finding | Source |
|---|---|---|
| Foundry module "3D Canvas" (package id `levels-3d-preview`) | Listed as "Foundry Versions 11 to 14 (Verified 14)"; says it can "turn your maps into true 3D" and "load in 3D models". The page links a Patreon and does **not** say whether it is free or whether a GLB can serve as the map. **Unverified: price, GLB maps.** | https://foundryvtt.com/packages/levels-3d-preview |
| Foundry module "3D to Isometric" | Imports GLB/GLTF models and renders them as isometric **sprites for tokens or tiles**. Verified for Foundry 14 (release 0.5.0). Not a map loader. Price not stated. | https://foundryvtt.com/packages/3d-to-iso |
| Owlbear Rodeo | Described as a 2D map-and-token tool; no 3D map support was found. Its documentation site refused an automated fetch, so this rests on search results. **Unverified.** | https://docs.owlbear.rodeo |
| Roll20 | No Roll20 page naming 3D map support was found. It takes images and UVTT. **Unverified.** | search only |

So no free Foundry v14 module was **confirmed** to load a GLB as a map. A user who wants to try 3D Canvas checks its page for the price and its own documentation for the model formats first. The skill's `map.glb` is for custom apps, other 3D viewers (three.js, Blender, Godot, Unity) and `render3d preview`.

## Owlbear Rodeo and other image-plus-grid VTTs

Many virtual tabletops only need an image and a grid size. Use the generic package: `map.png` (lossless, safe everywhere) or `map.webp` (lossless, smaller), and read the grid from `manifest.json`: `grid.type` (`square`, `hex-flat` or `hex-pointy`), `grid.px` (cell size in pixels; flat-to-flat on a hex) and `size_px`.

1. Upload `map.png` or `map.webp` as the map.
2. Set the grid to the manifest's `grid.px` and type (use the tool's own grid editor to align or auto-detect, then check a corner and the far edge).
3. Walls, doors and lights are **not** carried by an image-plus-grid import. If a tool reads UVTT, use the `uvtt` package instead. Whether Owlbear Rodeo itself reads UVTT or has its own wall and lighting tools is not verified here; check its current help.

Which of these tools accept `.webp`, how large a map they allow and how they scale the grid depends on their current versions: not verified here; check the tool's own help.

## A custom app

A custom app (a GM tool, a player app, a script) reads the **generic package** and needs nothing from this skill at run time:

- `manifest.json`: `{version, name, grid: {type, px, cols, rows, offset}, size_px, levels: [{id, name, elevation_ft, art, files}], skipped_levels, files: {path: {bytes, sha256}}, scene: {file, format, units, up, m_per_px, cell_m, origin, axes, levels, texture_px, texture_scale}, models, created}`. `files` lists every file with its size and hash; `models` records which checkpoint and LoRAs painted the map and whether their output is commercial.
- `layout.json`: the layout with `map`, layer and prop paths rewritten to the package's own files. The cell grid, walls, doors, lights, regions and props are all in pixels in the map image's frame (`assets/layout.schema.md`).
- `map.glb`: the same map as a 3D scene (floors textured with the painted map, walls, stairs, props and roofs as separate nodes; metres, Y up), described by the manifest's `scene` block (`{file, format, units, up, m_per_px, cell_m, origin, axes, levels: [{id, y_m, art, nodes}], texture_px, texture_scale}`; `levels[i].files.glb` names the same file). Load it with any glTF 2.0 loader (three.js, Babylon, Unity, Godot, Blender) and hide the `roof ...` nodes to look into the rooms. `export --to glb` writes the same kind of scene on its own into `DIR\glb`.

  **Placing a token or light from `layout.json` (pixels) in the scene.** The scene block says, in these words: `origin` = "top-left of the map image at (0, y_m, 0)" and `axes` = `{"x": "+X = image right", "z": "+Z = image down", "y": "up"}`, with `m_per_px` = `cell_m` / `grid.px` (1.524 / `px` for the default 5 ft cell). For cell (c, r) on level L, with `px` = `grid.px`:

  | Grid | Cell centre in pixels (x, y) |
  |---|---|
  | `square` | `((c + 0.5) * px, (r + 0.5) * px)` |
  | `hex-flat` | `w = 2 / sqrt(3) * px`; `x = w / 2 + 0.75 * w * c`; `y = px / 2 + px * r`, plus `px / 2` when column `c` is shifted |
  | `hex-pointy` | `h = 2 / sqrt(3) * px`; `x = px / 2 + px * c`, plus `px / 2` when row `r` is shifted; `y = h / 2 + 0.75 * h * r` |

  A hex column (flat) or row (pointy) is shifted when its index is even for `grid.offset` "odd" (the default; index 0, 2, 4, ...) and odd for "even" (1, 3, 5, ...). This is `Grid.center` in `tmaps/grid.py`; the manifest has no per-cell field.

  World position = `(x * m_per_px, y_m + rise, y * m_per_px)`, where `y_m` is the level's `y_m` in the manifest and `rise` is the cell's `heights` digit (from `layout.json`, `levels[].heights`, 0 where there is none) times **1.524 m**: one step is 5 ft, whatever `px` is. Stairs are ramps with about 0.2 m treads between two levels; a token on one needs the ramp's own height, which the manifest does not give. A map over 8192 px a side has its texture downscaled (`texture_scale`), which changes nothing in these coordinates.
- `map.png` and `map.webp` (the image), `map.dd2vtt` (UVTT with the image embedded), `foundry-scene.json` (a Foundry scene that refers to `map.webp`; absent when `px` is under Foundry's minimum), `map.hex-grid.txt` (hex grids only), `layers\` (roof and animation files) and `props\` (prop images and 3D prop GLBs; a prop already under the layout's own `props\` folder is not nested twice, and two names that clash get `-2`). With several levels the map, `.dd2vtt`, scene and hex-note names carry the level id.

Check `size_px` against the image you load and each file against its `sha256`. Don't hard-code a file name: read it from `manifest.json` (names carry the level id on multi-level maps). The package names no tool or person.

## Quick check after any import

Open the map in the VTT and confirm: the grid lines up with the art at the top-left, centre and bottom-right; a closed door blocks sight; a window lets sight through; a light has the right reach. If the grid is off by a fraction of a cell, the `px` or the grid type was set wrong in the VTT, not in the layout.

## 3D previews and miniatures you own

`render3d preview MAP.glb --out P.png` renders a map's 3D scene (the `map.glb` from `export --to glb` or from the generic package) as an isometric or top-down picture. It uses Blender with Cycles on the CPU (32 samples, denoised) by default, so it needs no GPU; `--engine eevee` is faster and uses the GPU. It is a picture to look at or share, not an import for any VTT. It takes a GLB, so export to a scratch folder first; `--hide-roof` removes the roof nodes so the picture looks into the rooms.

Miniatures from Hero Forge or similar sellers are third-party content, and the rules do not change here:

- **Personal use only.** `render3d stl-token MINI.stl --view front --out TOKEN.png` renders the plain STL the user owns in neutral grey into a token for their own tables (`--view front` for a miniature, `--size 2` for a large creature). Using it in their own game for their own group is personal use; selling, posting or handing it to others is not (`handoffs.md`).
- **Coloured minis go through the platforms their sellers support.** A coloured or painted mini is used in the seller's own tools or on a VTT the seller supports, not through this skill.
- **Never unpack their coloured 3D files.** Nothing here extracts colours, textures or models from a seller's coloured or protected files.
- Such tokens are marked (a `.source.json` file and a text chunk in the PNG) and never sent to local-ai-art. A copy keeps the chunk, but an editor's re-save may drop it, so keep them out of AI steps yourself too (`handoffs.md`).

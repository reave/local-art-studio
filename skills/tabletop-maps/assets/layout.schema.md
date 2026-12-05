# Layout file, version 1

The layout file (`*.layout.json`, UTF-8, no BOM) is the ground truth of a map. Walls, guides, painting, checks and exports all read it. Edit it by hand or with Claude; then run

    tabletop.ps1 layout check PATH

It prints one line per problem, each starting with its location (`/levels/0/walls/3: ...`), then `ok` or a count. Exit 0 when there are no errors (lines that start with `warning:` do not fail it), 1 otherwise. Two finished examples sit in `examples/`.

All coordinates are **pixels**, origin at the top-left corner of the map image, y down, unless a field is named `c` / `r` (cell column and row, 0-based). The image is exactly `size_px` of the grid, so a coordinate can sit exactly on the width or height.

## Top level

| Field | Type | Meaning |
|---|---|---|
| `version` | `1` | Required. |
| `name` | text | Required. Any characters (accents, CJK, spaces). |
| `grid` | object | Required. See Grid. |
| `legend` | `{material id: character}` | Required. Which character stands for which material in the `cells` rows. |
| `levels` | list | Required, at least one. See Level. |
| `art` | object | Optional. See Art. |
| `meta` | object | Optional. See Meta. |

Unknown top-level keys are kept and ignored.

## Grid

`{"type": "square" | "hex-flat" | "hex-pointy", "px": int, "cols": int, "rows": int, "offset": "odd" | "even"}` (`offset` defaults to `odd`; it only matters on hex). This maps one to one onto `tmaps.grid.Grid`: `px` is the side of a square, or the distance between two opposite flat sides of a hex (Foundry's `grid.size`). The image size is `Grid.size_px`. See `references/grids.md`.

## Legend and materials

`legend` keys are material ids from `materials.json`; each value is one visible character, used by at most one material:

    "legend": {"stone-floor": ".", "wall-mass": "#", "water": "~"}

Known materials: `stone-floor`, `wood-floor`, `dirt`, `grass`, `sand`, `water`, `deep-water`, `lava`, `rubble`, `wall-mass`, `void`, `roof`, `road`, `plaza`. Each has `name`, `seg_color` (a distinct colour for the segmentation guide), `guide_color` (the colour in the painting guide), `solid` (blocks movement and sight as a mass) and `height` (feet relative to the level floor; negative is below it).

## Level

`levels` is a list; each level is an object:

| Field | Type | Meaning |
|---|---|---|
| `id` | text | Required, unique in the file. |
| `name` | text | Required. |
| `elevation_ft` | number | Required. Floor elevation of the level. |
| `cells` | list of text | Required. Exactly `grid.rows` strings of exactly `grid.cols` characters; the character at index `c` of row `r` is the material of cell `(c, r)`, a character from `legend`. Hex grids use the same offset coordinates as `Grid`: `(c, r)` is the cell `Grid.center(c, r)` describes, however the rows are shifted on screen. |
| `walls` | list | Wall segments. See below. |
| `lights` | list | Lights. See below. |
| `regions` | list | Named groups of cells. See below. |
| `props` | list | Placed objects. See below. |
| `map` | path or null | Optional. The painted image of this level, set by `paint`. `art.map` mirrors the first level's. |
| `paint` | object or null | Optional. How this level was painted, written by `paint` (and by `roof` for the roof level): the same record as `meta.paint` (see Meta). Each level keeps its own, so painting another level does not erase it. |
| `heights` | list of text | Optional. Same shape as `cells`. Each character is a digit `0`-`9`: elevation steps above the level floor for that cell. |

### walls

`{"a": [x, y], "b": [x, y], "kind": "wall" | "door" | "window" | "secret" | "terrain", "open": false}`

- Both ends must be inside the map (on the edge counts). A wall whose ends are the same point is an error.
- `door` and `window` should lie on a cell edge shared by two cells (the segment from one vertex of the edge to the other). One that does not gets a `warning:` (free-standing). It is allowed.
- `secret` is a door players cannot see; `terrain` is a low obstacle such as a ledge or hedge.
- `open` (default false) is for doors: an open door does not block.

### lights

`{"x": px, "y": px, "radius_px": number > 0, "color": "#rrggbb", "intensity": 0..1}`

### regions

`{"name": text, "cells": [[c, r], ...]}`. Every cell must exist on the grid.

### props

`{"id": text, "kind": text, "label": text, "x": px, "y": px, "w": px > 0, "h": px > 0, "rot_deg": number, "asset": path | null}`

`x, y` is the top-left corner of the box before rotation; the box turns about its centre by `rot_deg`. The turned box must lie inside the map. `id` is unique within the level. `asset` is a path to a cut-out image, or null while the prop is only a placeholder. `asset` may also be a GLB (a 3D prop from `prop3d`); the optional `models` is a list of `{id, commercial_output}` recording the models behind that prop, and the export manifests carry it.

## Art

`{"map": path | null, "layers": [{"kind": "anim" | "roof", "path": path, "x": px, "y": px, "w": px, "h": px, "level": text}]}`

`map` is the painted image once there is one. Each layer is an image or clip placed by pixel box (paths are relative to the layout file). Kinds:

- Every layer written by `roof` or `anim` carries an optional `level`: the id of the level it belongs to (a custom app uses it to show a layer with the right floor). Layers from older layouts have none.
- `anim`: an animated overlay written by `anim`. Extra fields: `model` (the video model, `wan` or `animegen`), `material` (water, lava, fog or torch) and, when no alpha WebM could be made, `mask` (a PNG, white where the material is; `path` is then an unmasked MP4).
- `roof`: one roof cut-out written by `roof`, a transparent PNG; a VTT hides it to show the rooms below.

## Meta

`{"seed": int | null, "generator": text | null, "brief": path | null, "created": text | null, "paint": object}`

`paint` is optional and written by `paint` after a successful run: `{"model": id, "mode": "colour" | "control", "seed": int, "loras": [NAME[:S]], "denoise": number, "style": text, "command": [engine arguments, paths relative to the layout where possible; `.paint-tmp/...` is the removed work folder], "painted": ISO time}`. `seed` is always recorded (chosen at random when `--seed` is omitted). The same record is stored on the painted level as `levels[i].paint` (the per-level provenance the manifest reads), and `meta.paint` is a copy of the latest one, kept for older readers. The painted level's `map` is set; `art.map` is set only when that level is the first. Both are paths relative to the layout file when on the same drive. `paint_roof` is the same record for the roof level, written by `roof` (which also sets the roof level's `paint`); the ground's own record survives.

## What `layout check` checks

- Row count equals `grid.rows`; each row's length equals `grid.cols`; every character is in the legend (one message per bad row).
- Legend keys are known materials; values are single, unique, visible characters.
- Walls are inside the map and not zero-length; kinds are known.
- Doors and windows sit on a shared edge (else a warning).
- Light radius is above 0, colour is `#rrggbb`, intensity is 0 to 1.
- Prop boxes (turned by `rot_deg`) are inside the map; ids are unique.
- Region cells exist; level ids are unique; `heights` rows match the grid.

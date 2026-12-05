# The layout file in short

The layout (`*.layout.json`, UTF-8 without a BOM) is the ground truth of a map: guides, painting, checks and exports all read it. The full field-by-field schema is `assets/layout.schema.md`; read that before writing one by hand. This page is the quick orientation.

    tabletop.ps1 layout check LAYOUT        # one line per problem, each starting with its place in the file

Two finished examples sit in `assets/examples/`: a square-grid dungeon with doors, lights and props, and a hex-grid marsh crossing with terrain heights.

## Shape

```json
{
  "version": 1,
  "name": "Crypt of the Pale Lamp",
  "grid": {"type": "square", "px": 70, "cols": 20, "rows": 14},
  "legend": {"stone-floor": ".", "wall-mass": "#"},
  "levels": [
    {"id": "ground", "name": "Crypt", "elevation_ft": 0,
     "cells": ["####...", "..."],
     "walls":  [{"a": [140, 70], "b": [210, 70], "kind": "door", "open": false}],
     "lights": [{"x": 175, "y": 105, "radius_px": 210, "color": "#ffd8a0", "intensity": 0.6}],
     "regions": [], "props": []}
  ]
}
```

(abbreviated; a real layout has `rows` strings of exactly `cols` characters in `cells`.)

- **Everything is pixels**, origin top-left of the map image, y down, except cell addresses (`c`, `r`, 0-based). The image is exactly the grid's `size_px`, so a coordinate can sit on the right or bottom edge.
- **Cells** are rows of characters, one per cell, mapped to materials by `legend`. Materials: `stone-floor`, `wood-floor`, `dirt`, `grass`, `sand`, `water`, `deep-water`, `lava`, `rubble`, `wall-mass`, `void`, `roof`, `road`, `plaza`. `void` is "no floor" (outside a building on an upper level).
- **Walls** are straight pixel segments with a `kind`: `wall`, `door`, `window`, `secret` or `terrain`. A zero-length wall is an error; a door or window not on a shared cell edge is a warning. Doors and windows should be cut exactly onto a cell edge so exports line up.
- **Hex grids** use the same offset coordinates as `Grid`, so `cells[r][c]` is the cell `Grid.center(c, r)` describes however rows are shifted on screen (`grids.md`).
- **Several levels** each have their own `cells`, `walls`, `lights` and `props`, and their own painted `map`. The first level's map is mirrored in `art.map`.
- **`art.layers`** holds roof and animation layers, written by `roof` and `anim`. A generated building's levels are `l0`, `l1`, ... and (with `--roof`) `roof`; `roof` also sets the roof level's `map` and `paint` and records `meta.paint_roof`. Each layer carries the `level` it belongs to. The roof level is a layer source: `export` skips it unless asked with `--level roof`.
- **Your own art:** set a level's `"map"` to the image's path relative to the layout (for the first level `art.map` is read as a fallback); see `pipeline.md`.
- **`meta`** records the seed, generator, brief path and (after painting) `meta.paint` (the latest paint; every painted level also keeps its own as `levels[i].paint`): the model, mode, seed, LoRAs, denoise, style and the engine command. `meta.notes` (a list of text) holds what a generator wants to tell you, such as a room count the map was too small for. Keep it; it is how a map can be repainted or credited.

## Editing rules

- Edit by hand or ask Claude, then run `layout check` and `layout show`, and **look at the preview**.
- Keep coordinates on the grid's lattice. Walls that end mid-cell are legal but draw badly and make the wall check noisy.
- A level's `map` and `art.map` are paths relative to the layout file; don't point them at a file that is not exactly the grid's pixel size.
- Unknown top-level keys are kept and ignored, so a calling skill can add its own notes.
- Re-running `paint` on a painted level replaces its `map` and `paint` (and `meta.paint`).

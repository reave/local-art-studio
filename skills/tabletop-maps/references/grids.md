# Grids

How tabletop-maps lays out square and hex grids, and how that maps onto Foundry VTT, plus the drawing convention for polygons and lines that the guides, the wall check and the exports share. Pick the grid from the table below before you write a brief.

Researched 2026-11-28.

## Contents

- What `px` means
- Foundry VTT facts
- Pixel coordinate convention
- Our own conventions
- Choosing a grid
- Odd and even offset
- Drawing convention

## What `px` means

| Grid | `px` |
|---|---|
| `square` | side length of a cell |
| `hex-flat`, `hex-pointy` | distance between two opposite **flat sides** of a hex (the short diagonal). This is Foundry's `grid.size` for hex scenes, so exports pass it through unchanged. |

For a hex with `s = px`: the point-to-point (long) diagonal is `2s/sqrt(3)` (about 1.1547 s).

- `hex-flat` (flat-topped, cells form columns): cell width `1.1547 s`, height `s`, column stride `0.75 * 1.1547 s`.
- `hex-pointy` (pointy-topped, cells form rows): cell width `s`, height `1.1547 s`, row stride `0.75 * 1.1547 s`.

`Grid.size_px` is the tight bounding box of all cells, rounded up to whole pixels. The half-cell the shifted columns/rows add is part of the size: it is always there for `odd` (row/column 0 is shifted) and for `even` only when there are at least two rows/columns.

## Foundry VTT facts

Sources:

- Foundry v14 API docs, read 2026-11-28:
  - https://foundryvtt.com/api/v14/classes/foundry.grid.HexagonalGrid.html
  - https://foundryvtt.com/api/v14/classes/foundry.grid.BaseGrid.html
  - https://foundryvtt.com/api/v14/variables/CONST.GRID_TYPES.html
  - https://foundryvtt.com/api/v14/interfaces/foundry.grid.types.HexagonalGridConfiguration.html
  - https://foundryvtt.com/article/scenes/
- Foundry client source, **v13.351** (package.json `"version": "13.351.0"`), from a third-party GitHub mirror, `umplacable/foundryVTT`, files `foundryvtt/common/grid/hexagonal.mjs`, `foundryvtt/common/grid/base.mjs` and `foundryvtt/common/constants.mjs`. Found with `gh search code`. No v14 source was available.

### Grid types (`CONST.GRID_TYPES`; v14 docs, and v13 source for the descriptions)

| Value | Name | Meaning (0-based indices) | Our `Grid` |
|---|---|---|---|
| 0 | GRIDLESS | no grid | not used |
| 1 | SQUARE | `size` = cell width = cell height | `square` |
| 2 | HEXODDR | rows, pointy-topped, odd-numbered rows offset | `hex-pointy`, `offset="odd"` |
| 3 | HEXEVENR | rows, pointy-topped, even-numbered rows offset | `hex-pointy`, `offset="even"` |
| 4 | HEXODDQ | columns, flat-topped, odd-numbered columns offset | `hex-flat`, `offset="odd"` |
| 5 | HEXEVENQ | columns, flat-topped, even-numbered columns offset | `hex-flat`, `offset="even"` |

The v14 doc pages list the values 2 to 5 but give no per-value description. The descriptions are from the v13 source comments. The offset direction (rows shift right, columns shift down) is from the v13 `getCenterPoint`. The v14 constructor takes `columns` (true is flat-topped) and `even`, consistent with the table.

The Scenes article (https://foundryvtt.com/article/scenes/) words the hex options the other way round ("Hexagonal Columns, Odd: ... Odd-numbered rows are offset"). That text contradicts the source: the source and `CONST.GRID_TYPES` comments say columns. We follow the source. The tests pin our layout to a transcription of the v13 centre formula.

### `size` for hex grids

v13 `HexagonalGrid` constructor (the v14 doc page lists only "The size of a grid space in pixels" and does not say):

- `columns` (flat-topped): `sizeX = size * 2/sqrt(3)`, `sizeY = size`.
- rows (pointy-topped): `sizeX = size`, `sizeY = size * 2/sqrt(3)`.

`calculateDimensions` comments in the same file: "The grid size is equal to the short diagonal of the hexagon." So `size` is the distance between opposite **flat** sides, as above. The v14 docs are silent on this, so for v14 it is **unverified by the v14 docs**. The class surface (`size`, `sizeX`, `sizeY`, `columns`, `even`) is identical in v14.

### Offset parity

From v13 `getCenterPoint` for offset `{i: row, j: col}`, with `s = size`, `even` the grid flag:

- pointy: `x = (j + (even === (i odd) ? 0 : 0.5)) * s`, `y = (2/sqrt(3)) * (0.75 i + 0.5) * s`.
- flat: `y = (i + (even === (j odd) ? 0 : 0.5)) * s`, `x = (2/sqrt(3)) * (0.75 j + 0.5) * s`.

So in Foundry's own frame with `even = false` (HEXODDR/Q), cell `(0,0)` of an unshifted row is centred on `x = 0` (pointy) or `y = 0` (flat), half off the scene's top-left edge, and the **odd**-indexed rows or columns sit half a cell further right or down. With `even = true` it is the other way round. "Odd-numbered rows are offset" in the constants therefore describes the lattice, not the pixel frame.

### Coordinate frame (matters for the scene export)

With the scene origin at the image's top-left corner and **padding 0**, `Grid` centres lie *exactly* on Foundry's lattice for `Grid.foundry_type`. There is no translation and nothing to correct in the export.

- `offset="odd"` (type 2 or 4): row/column 0 is the shifted one (half a cell right or down). The image carries a half-hex notch at the top-left.
- `offset="even"` (type 3 or 5): row/column 1 is the shifted one.
- The reverse mapping (`odd` = shifted index 1) lands on the *other* type's lattice and cannot be repaired in Foundry: v13 `Scene` has no `shiftX`/`shiftY`, and `background.offsetX`/`offsetY` are integers.

Padded scenes also match. `calculateDimensions` places the scene rectangle at `(x, y)`, a whole number of strides (plus a half cell on the main axis when the cross-axis count is odd), and that preserves the lattice. `test_centres_lie_exactly_on_foundrys_lattice` ports `getCenterPoint` and the padded `calculateDimensions` and checks every cell, for all four hex types, px 37, 83 and 100, several sizes (including 1xN and Nx1), at padding 0 and 0.25.

`Grid.offset` is never rewritten: it is what the caller asked for, and `foundry_type` is computed from it. A single row or column with `offset="odd"` keeps its half-hex notch (the image is half a cell wider or taller than the cells alone) because that is where Foundry's lattice puts it.

## Pixel coordinate convention

Geometry is in continuous coordinates: pixel `i` covers `[i, i+1)`, and vertices may sit exactly on `x == width` or `y == height`. Pillow's `ImageDraw.polygon` uses the same convention (pixel `i` is filled when `i + 0.5` is inside; measured: a polygon on `[10.5, 19.5]` fills pixels 10..19), so polygons are drawn with these points unshifted. Only `ellipse` and 1 px `line`, which Pillow centres on integer coordinates, need the -0.5 shift.

## Our own conventions

- Cells are `(col, row)`, 0-based, row-major from the top-left.
- `neighbours(c, r, diagonal=False)` are edge-adjacent cells on the map: 4 for square, 6 for hex. `diagonal=True` gives the 8-cell Moore set on square grids and is ignored on hex.
- `px`, `cols` and `rows` must be ints (bools and floats are rejected).
- `edges(c, r)` gives each polygon edge with the cell across it, or `None` on the map border.
- `cell_at` returns `None` outside the map, and also inside the empty half-cell notch beside a shifted row or column.

## Choosing a grid

| Want | Grid | Notes |
|---|---|---|
| Dungeons, buildings, towns, most D&D 5e play | `square` | Walls and doors fall on cell edges, so the wall check and every export are exact. |
| Overland, hexcrawl, or a system that counts hexes | `hex-pointy` (rows) or `hex-flat` (columns) | Match what the VTT's hex type is (below). Integer-wall exports (Foundry) move a hex wall by up to 0.5 px. |

`px` is the cell size in image pixels (see "What `px` means"); choose it from the VTT's own scale (`scale.md`). The map's image size is `size_px` and is **not** simply `cols * px` on hex: shifted rows or columns add half a cell, so always read the size from `layout check`, the guides or the manifest rather than computing it.

## Odd and even offset

`offset` (`odd` by default) decides which rows (`hex-pointy`) or columns (`hex-flat`) are the shifted ones, and maps to the Foundry grid type in the table above. `odd` makes row or column 0 the shifted one, so the image has a half-hex notch at the top-left. Keep `offset` as the user set it, and never change it on an existing layout: it re-seats every cell. With the scene padding at 0 the cells sit exactly on Foundry's own lattice, so the export needs no offset correction. After a Universal VTT import (Roll20, or Foundry's dd-import) the grid type is **not** carried, so set the matching hex type by hand.

## Drawing convention

Geometry is in continuous pixel coordinates: pixel `i` covers `[i, i+1)`, so a vertex can sit exactly on the width or height. This is how walls, light centres and prop boxes are stored in the layout.

- **Polygons** (cell fills in `guides`, hexes, prop boxes) are drawn with their points unshifted, because Pillow's polygon fill uses the same convention.
- **Lines** (walls) are drawn as thick polygons of width `max(1, round(3 * px / 70))` in `lines.png`, centred on the segment. A wall exactly on the map border is clipped to the image, so only half its width shows.
- **A cell edge** is a polygon edge shared by two cells; doors and windows sit exactly on one, from vertex to vertex.
- **No anti-aliasing** in the guides, so `seg.png` holds only the palette colours plus black.
- **Walls are straight segments**; a curved wall is several short ones. Duplicate and reversed duplicate segments are merged on export, and segments under 0.5 px are dropped, so a layout can overlap itself without writing a degenerate wall.


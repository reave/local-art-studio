# Printing the map: STL tiles

`export LAYOUT --to stl --out DIR` writes one level as closed tiles for a hobby printer. The numbers below are the code's own; `tabletop.ps1 export --help` lists the flags.

    tabletop.ps1 export LAYOUT.json --to stl [--cell-mm 25.4] [--bed 220x220] [--step-mm MM] [--clearance-mm 0.2] [--level ID] --out DIR

It writes `tile_<r>_<c>.stl` (millimetres) and `PRINT.md` into `DIR\stl` (`DIR\stl\<level>` for each level of a several-level layout). One level per run. It is not part of `--to all`.

**Which level.** `--level ID` takes a level's id. Find them in the layout JSON (`levels[].id`); a wrong `--level` is refused with "known levels: ..."; a generated building's are `l0`, `l1`, ... and `roof`. Without `--level` the first level that is not a roof source is printed, and a note names the others.

## Cell size, bed size and how many tiles

- `--cell-mm` is one cell: a square cell's side, or a hex's flat-to-flat width. The default 25.4 mm is the usual 1 inch miniature scale (25 mm bases fit). 12.7 mm gives a half-size map; the base, walls and wall thickness scale with it.
- `--bed WIDTHxDEPTH` is the printer's usable bed in mm (default 220x220). Every tile fits it with a 5 mm margin on every side, walls included, without rotating, so the room for a tile is the bed minus 10 mm each way.
- **Cells per tile** is at most that room divided by `--cell-mm`, rounded down: at 25.4 mm cells, **8 across on a 220 mm bed** (210 mm of room) and **6 across on a 180 mm bed** (170 mm of room). The map is cut along whole cells into the fewest tiles that fit, spread evenly, so no tile is a sliver. `PRINT.md` has the real ranges.
- `--step-mm` is the rise of one `heights` step (default: one cell).
- A 30 x 20 map at 25.4 mm is 762 x 508 mm: 4 x 3 tiles on a 220 mm bed, 5 x 4 on a 180 mm one.
- **Numbering.** Tile files are numbered from **1** (`tile_1_1.stl` is the top-left tile) and `PRINT.md`'s cell ranges from **0** (the layout's own column and row numbers). They are different counts; `PRINT.md` says so and has a tile map.

## What a tile is

- **One closed piece each.** Each tile is a watertight solid: every edge is shared by exactly two faces. It is checked before anything is written. A tile that fails is repaired with Blender automatically when one is found (a 0.25 mm voxel remesh, capped; a few seconds and about 1 GB of memory). The repair is used only when the result is closed, has at most 200,000 triangles, keeps the volume within 0.5 % and keeps its bounds within 0.25 mm. Otherwise the export exits 1, names the tile and writes nothing. With no Blender (or a profile `blender` path that no longer exists) there is no repair: that is exit 1 too, not 2.
- **Walls** are full height. Doors are gaps (open or closed). Windows are walls cut down to sill height. Terrain, and on outdoor and district maps the map border, is a low lip.
- **Rock.** Only rock next to a floor cell is full height (the 8 cells around on a square grid, the 6 on hex). Deeper rock is the base only, to save plastic.
- Water, rubble and other material heights print flat. `heights` digits do raise the floor, one `--step-mm` each.
- **What does not print:** props (a prop's box or GLB), stairs (a stairs region is just floor), lights and roofs. A print is the floor, the walls, the rock and the height steps.
- **`PRINT.md` does not record models.** The tiles hold no painted art and no props, so no model licence reaches them; the licence record for a map's art is in the layout and the export manifests (`licences-output.md`).
- Very small cells warn: a base or wall thinner than 0.8 mm (below about 7 mm for the base, 5 mm for the walls, at the default proportions) and a map of more than 100 tiles each give a note in the export and in `PRINT.md`. A `--cell-mm` under 5 or over 100 gives a note too, which says the print raster is rounded to a whole number of pixels per cell (about 0.5 mm each). Lengths in `PRINT.md` are rounded to 0.1 mm.

## How tiles join

- Tiles are separate pieces that sit edge to edge. Seams are inset by `--clearance-mm` (default 0.2) on each side, so neighbours have a 0.4 mm gap and seat without sanding. The map's own outer edges are not inset. Raise it for a loose printer; it must stay under about 0.25 mm.
- A wall that falls on a seam is built once, by the upper or left tile. It stands half over the neighbour's edge, and the neighbour's floor is cut back to make room, so both tiles together close the wall.
- There are no pegs or magnets. Use tack or a flat backing board if tiles shift.
- On hex maps the seams follow the hex zigzag, so tiles interlock; handle them gently.

## PRINT.md

`PRINT.md` lists every tile with its **cell range** (**0-based**), its size in mm and where its corner sits from the map's top-left, plus a tile map seen from above and the print settings. A negative offset means the tile reaches past the map's edge by half a wall's thickness. A tile with pieces cut off by void gives its piece count. Files kept from an earlier export that you changed are listed so you do not print them by mistake.

## Slicer tips

- Print **flat on the base**. Nothing overhangs, so **no supports** (walls included).
- 0.2 mm layers; a brim is optional.
- Walls are 4 mm thick at 25.4 mm cells (2 mm at 12.7 mm), which is several perimeters for a 0.4 mm nozzle.
- Print one tile first and test it against a miniature base.
- A door gap is open on purpose; do not let a slicer's repair tool bridge it.

## Not the same as paper

STL tiles carry no paint. To print the painted picture on paper, see `scale.md`. STL files from Hero Forge or similar sellers are a different matter: see `handoffs.md`.

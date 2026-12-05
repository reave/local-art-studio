# Scale: feet, cells, pixels and paper

## The rule

One cell is **5 ft** (the brief's `scale`, default `5 ft`; a `m` scale is allowed in a brief for systems that use metres). A creature the size of a person fills one cell, a horse about two cells long, and a 30-ft room is 6 cells across. Foundry's scene export records 5 ft per grid unit, and light radii are converted from pixels to feet with it (`radius_px / px * 5`).

A map's size is given in **cells** (`size: {cols, rows}`); its pixel size is `px` times that on a square grid, and the tight bounding box on hex (`grids.md`). Choose `px` first, from where the map will be used.

## Pixels per cell

| Use | `px` | Notes |
|---|---|---|
| Roll20 | 70 | Roll20's own standard cell is 70 px. Common; not re-verified by this project. |
| Foundry VTT | 100 | Foundry's default grid size is 100 px. Must be at least 20; any whole number works. Common; not re-verified by this project. |
| Owlbear Rodeo and similar | any | They are told the grid size at import. 70 to 140 is usual. Not verified here. |
| Print at 1 inch per cell, 150 dpi | 150 | Good enough for the table. |
| Print at 1 inch per cell, 300 dpi | 300 | Large files; see below. |
| This skill's default | 70 | `default_grid` in the profile (`square`, 70). |

Rules of thumb:

- **Pick the VTT's scale** so the image is not resampled there. A map painted at 70 px and imported into a 100-px grid is stretched by 1.43; set the grid size in the VTT to match the image instead, or choose `px` 100 up front.
- **Bigger `px` costs more** in paint time and memory (it grows with `px` squared) but gives finer texture. The paint step caps at local-ai-art's 200-megapixel limit.
- `px` does **not** need to be a multiple of 8: paint pads up to a multiple of 8 and crops back. The result is exactly the grid's size.
- A hex cell's `px` is flat-to-flat. A hex of `px` 64 is 64 px across its flats and about 74 px point to point.
- The wall check blocks the art down for cells of 140 px or more, so large maps check quickly.

## Sizes worth knowing

| Map | Cells | `px` | Image | Megapixels |
|---|---|---|---|---|
| A tavern | 20 x 14 | 70 | 1400 x 980 | 1.4 |
| A dungeon level | 30 x 20 | 100 | 3000 x 2000 | 6 |
| A large battlefield | 60 x 40 | 140 | 8400 x 5600 | 47 |

A generic export of the biggest one needs about 1.1 GB of free memory for the lossless WebP step (`formats.md`).

## Printing

A cell of 1 inch is the usual miniature scale (25 mm bases fit it).

- **Image pixels = cells x dpi.** A 30 x 20 map at 1 inch per cell is 30 x 20 inches. At 150 dpi that is 4500 x 3000 px (13.5 megapixels); at 300 dpi it is 9000 x 6000 px (54 megapixels), above what is sensible to paint in one go. Paint at 100 to 150 px per cell, then upscale with local-ai-art's `upscale` (a 4x Real-ESRGAN pass; check the layout still lines up with `check` on the upscaled file's size, which no longer matches the grid unless `px` is changed in a copy of the layout).
- **Tile it across sheets.** A letter or A4 page holds about 7 to 8 cells across at 1 inch per cell. Print a 30 x 20 map as a grid of pages and overlap the edges. Print and paper handling is the user's tool of choice; this skill does not tile or print.
- **Hide the grid.** Painted maps carry no grid lines (the negative prompt says so); for a printed map the user usually wants a light grid. Draw it in the printing tool, or take the grid from `overlay` on a copy.
- Check the scale with a ruler against one printed cell before printing the whole map.

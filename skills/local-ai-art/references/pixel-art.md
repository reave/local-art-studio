# Pixel art

A model paints a picture of pixel art: squares of uneven size, soft edges and hundreds of near-identical colours. `pixelate` turns that into real pixel art, with one colour per art pixel, one palette for the whole clip and hard edges. `pixel-export` turns finished frames into an MP4, a GIF, a still and a frame sheet without softening a single pixel. Both run on the CPU in seconds and need no model and no licence. `<comfy>` is the launcher (`comfy.ps1`).

## Contents

- `pixelate`
- Checking the grid
- The same grid for every clip
- Animating a pixel sprite
- `pixel-export`
- Limits

## `pixelate`

```powershell
& $comfy pixelate my-project/art/pop_bounce_loop.mp4 --key green --palette my-project/src/brand.hex `
  --outline 6B4530 --out my-project/art/frames/bounce
& $comfy pixelate my-project/art/tile.png --colors 12 --scale 8 --out my-project/art/tile_px.png
```

The input is one image, a clip, or a folder of frames (sorted by name). The command does four things, in this order:

1. **Finds the grid.** It measures how many source pixels one art pixel covers, and where the grid starts. The size need not be a whole number (a 592 px wide clip of a 69-pixel sprite gives 8.54). On a clip it tries eight frames spread over it and keeps the clearest. Then it checks the answer by a round trip (see "Checking the grid"). `--cell N`, `--grid WxH` or `--grid-from` skips the search.
2. **Cuts the figure out** when asked (`--key`), and drops stray specks.
3. **Averages each cell to one colour**, counting the middle of the cell most, so the soft border between two cells does not muddy either.
4. **Snaps every cell to one palette** shared by all frames: yours (`--palette`) or one it picks (`--colors`).

| Option | Default | What it does |
|---|---|---|
| `--cell N` | detect | Source pixels per art pixel, such as `8` or `8.54`. Use `--cell 1` for art that is already one pixel per art pixel and only needs a new palette or a larger copy. |
| `--grid WxH` | detect | The whole picture in art pixels, such as `64x64`. Use it instead of `--cell`. |
| `--grid-from REF` | detect | Take the grid from an earlier run or from a small image. See "The same grid for every clip". |
| `--strict` | off | Stop (exit 1, nothing written) when the grid is in doubt, instead of warning. |
| `--show-grid` | off | Also write the grid picture. It is written anyway when the grid is in doubt. |
| `--palette FILE` | none | Snap to these colours. `.hex` or `.txt` with one `RRGGBB` per line (the Lospec format; `;` starts a comment), a GIMP `.gpl`, an image, whose distinct colours are taken (at most 256), or the `frames.json` or `<stem>.pixel.json` of an earlier run. |
| `--colors N` | 16 | Without `--palette`: how many colours to pick, from all frames together. A colour already in the art that needs no merging is kept exactly. |
| `--key` | `auto` | `green`: the figure stands on a flat green screen. `alpha`: use the input's own transparency. `none`: keep the whole picture. `auto` means `alpha` when the input has transparency, else `none`. |
| `--outline` | off | Repaint every edge cell of the figure: `auto` (the darkest palette colour) or `RRGGBB`. Needs a cut-out figure. |
| `--min-piece N` | 4 | Cut-out figures only: pieces of fewer than N art pixels are dropped. `0` keeps everything. |
| `--tidy` | off | Also remove one-pixel-wide whiskers sticking out of the figure. It removes real one-pixel lines too (an antenna, a wand), so look at the result. |
| `--scale N` | 1 | Enlarge the result by a whole number. At 1, one art pixel is one pixel in the file. |

**`--out` depends on the input.** For one image it is a **file** ending in `.png`; a `<stem>.pixel.json` goes beside it. For a clip or a folder of frames it is a **folder**, which receives `f000.png`, `f001.png` and so on, `frames.json`, and `sheet.png` (every frame on one sheet; open it with the Read tool). A wrong kind of `--out` stops the command before the input is read.

`frames.json` and `<stem>.pixel.json` hold `grid` (art pixels, `[w, h]`), `cell` and `phase` (source pixels), `source_size`, `detected`, `score`, `mixed` (the share of cells that hold more than one colour), `clean` (a grid gives the picture back exactly; only when the grid was searched for), `comb` (what the edge search read, when the round trip replaced it), `palette` (a list of `#RRGGBB`), `key`, `scale`, `size`, `source` and one entry per frame with `file`, `bbox` (`[x0, y0, x1, y1]` in art pixels, or `null` for an empty frame) and `colours`.

Every frame of a clip keeps the full canvas, so the figure's position in the frame is its position in the clip. Crop by `bbox` when you want cells of equal size.

## Checking the grid

The first line the command prints says what it found, for example `grid 69x101 art pixels, cell 8.54x8.546 source px (found on frame 0, score 0.609)`. The score is the share of the picture's edges that sit on the grid: 1.0 for clean art, about 0.6 for a Wan clip of a pixel sprite.

The second line is the **round-trip check**. On the right grid the middle of every cell is one flat colour; a grid that is too coarse or shifted puts a second colour inside some cells. The check counts those cells.

- `grid check: this grid gives the picture back exactly` means no cell is mixed. This happens for clean pixel art that was only enlarged, or softened a little. In that case the command does not trust the edge search alone: it takes the coarsest grid that loses nothing, on every sampled frame of a clip. A figure with few edges (a plain box, a ball on a stick with one eye) is read right this way, where the edge search alone reads a multiple of the true cell with full confidence. When the two disagree the line says what the edge search read.
- `grid check: 1.4% of the cells hold more than one colour` is normal for art a model painted: no grid gives it back exactly, so the edge search's answer stands. Painted art read correctly stayed under 8% in tests. A wrong cell size gave 40% and more.

A plain shape with no detail at all is read at the coarsest grid that loses nothing, which may be coarser than the grid it was drawn on. A 10x14 box with no eye comes back as 5x7. Nothing is lost, but pass `--cell` or `--grid-from` if the size matters.

When the grid is in doubt the command prints a warning and writes a **grid picture**: the source with the grid drawn over it in magenta (`<stem>.grid.png` beside a single image, `grid.png` in a frames folder). Open it with the Read tool. Every art pixel should fill one box. `--show-grid` writes it every time.

- **"no pixel grid found"** (exit 1): the picture has no repeating edges. A photo, a soft painting or a flat colour ends here. Give the size with `--cell` or `--grid`.
- **"WARNING: the grid is faint"** (score under 0.4, and the round trip did not confirm it): the result may have split or merged squares.
- **"WARNING: N% of the cells hold more than one colour"** (over 25%): the grid is wrong, or the picture is very soft (enlarged with smoothing). The grid picture tells which.
- **Art that is already 1:1** has no grid to find. Pass `--cell 1`.

`--strict` turns both warnings into a stop: exit 1 and nothing is written. Use it in a script or a batch, where nobody reads a warning. A grid you give yourself (`--cell`, `--grid`, `--grid-from`) is checked the same way.

The search covers cells of 3 to 64 source pixels. Cells under about 4 source pixels are too small for the round trip to confirm.

## The same grid for every clip

Two clips of one figure can be read with slightly different grids (8.54 and 8.57), and then their frames do not line up. Read the best clip first, then hand its grid to the others:

```powershell
& $comfy pixelate my-project/art/idle.mp4 --key green --colors 12 --out my-project/art/frames/idle
& $comfy pixelate my-project/art/hop.mp4 --key green --out my-project/art/frames/hop `
  --grid-from my-project/art/frames/idle --palette my-project/art/frames/idle/frames.json
```

`--grid-from` takes a `frames.json`, a `<stem>.pixel.json`, or the folder that holds `frames.json`. It reuses the cell size and the grid's position. The new input must have the same pixel size as the one the reference was read from; a different size stops the command and names the `--grid WxH` to pass instead. `--palette` takes the same files, so both clips share one palette too.

`--grid-from` also takes a small image: the sprite a picture was made from. One art pixel then covers one pixel of that image, so a 720x960 picture with a 45x60 sprite gets a 45x60 grid. The two must have the same shape.

## Animating a pixel sprite

This sequence was run on one mascot clip (a 45x60 sprite, Wan 2.2, 80 frames). Treat the numbers as a starting point.

1. **Start from a real sprite.** Enlarge it by a whole number with nearest-neighbour resizing (never a smooth resize) and paste it low on a flat green canvas (`0,177,64`), with room above for a jump. A sprite at 12x on a canvas 832 wide worked.
2. **Animate it.** `animate --image INIT.png --prompt "<motion>, pixel art, static camera" --loop`. Wan keeps the pixel look roughly but not exactly: the squares drift in size and the colours multiply. The clip comes out smaller than the canvas, so the cell size is no longer a whole number.
3. **Snap it.** `pixelate CLIP --key green --palette SPRITE_COLOURS.hex --outline RRGGBB --out FRAMES`. Write the palette file from the sprite's own colours, so the frames cannot leave them. For a second clip of the same figure add `--grid-from FRAMES`.
4. **Read `sheet.png`** and note the frames that went wrong. Typical faults are a head merged with the thing under it, a face redrawn off-model, and a stray whisker.

Three techniques made the result usable. The first two are not commands; script them for the project. The third is what `pixel-export` does.

- **Keep fixed details fixed.** A model redraws a small face differently in every frame. Find the head in each frame, erase the model's face and stamp the sprite's own face there. The same holds for a logo or lettering on the figure.
- **Use the frames as poses and write the motion yourself.** The model's timing is floaty. Pick the good frames (stretch, squash, mouth open), anchor each at a fixed point such as the bottom of the stick or the feet, and move them along arcs computed in code. A hop that follows a real parabola reads as weight.
- **Never resize by a fraction.** Compose on a small canvas in art pixels and enlarge once, by a whole number, at export. A 240x135 canvas at 8x is 1920x1080.

## `pixel-export`

```powershell
& $comfy pixel-export my-project/art/frames/final --out my-project/out --name logo --fps 15
& $comfy pixel-export my-project/art/frames/final --out my-project/out --name logo-post --size 1080x1350 --bg FFF4E6
```

The input is a folder of frames at native size: one art pixel is one pixel. That is what `pixelate` writes at `--scale 1`, and what a script that draws frames in code should save. A folder with a `frames.json` is read in that file's order (its `sheet.png` and `grid.png` are not frames); any other folder is read by the numbers in the file names, so `2.png` comes before `10.png`. Every frame must have the same size.

It writes five files into `--out`, each starting with `--name` (default: the folder's name):

| File | What it is |
|---|---|
| `NAME-WxH.mp4` | H.264, `yuv420p`, tagged BT.709, index at the front so it plays while it downloads. Each art frame is written two or more times so the file reaches 24 frames a second: 15 fps art becomes a 30 fps video. |
| `NAME-WxH.gif` | One palette for every frame and no dithering. With 256 colours or fewer in the frames, the colours are the art's own. Loops for ever. |
| `NAME-still-WxH.png` | One frame at the video's size (the last, or `--still N`). |
| `NAME-sheet.png` | Every frame on one sheet. Open it with the Read tool to check the order. |
| `NAME.export.json` | What was made: frame count, sizes, scales, frame rate, seconds. |

| Option | Default | What it does |
|---|---|---|
| `--fps N` | 15 | Art frames a second, 1 to 60. A GIF plays at most 50. |
| `--scale N` | fit full HD | Screen pixels per art pixel, a whole number. The default is the largest that fits 1920x1080 or 1080x1920: 8 for a 240x135 canvas, 5 for 216x216 or 216x384. |
| `--size WxH` | off | A fixed canvas, such as `1080x1350`. The art takes the largest whole scale that fits and sits in the middle; the border is `--bg`. Use it instead of `--scale`. |
| `--bg RRGGBB` | none | The colour behind transparent frames and around a centred picture. Frames with transparency need it, because a video has none. |
| `--hold N` | to reach 24 fps | Video frames per art frame. |
| `--crf N` | 10 | H.264 quality, 0 to 51; lower is better and larger. Flat colour compresses well, so 10 stays small. |
| `--gif-scale N` | about 0.75 megapixel | Pixels per art pixel in the GIF. A GIF grows fast with size. |
| `--gif-colors N` | 256 | The most colours in the GIF's palette. Only matters when the frames hold more. |
| `--still N` | -1 | Frame number for the still; negative counts from the end. |
| `--no-mp4`, `--no-gif` | off | Skip that file. |

Three rules are built in:

- **Whole numbers only.** There is no option to resize by a fraction. A size the art does not divide gets a border, not a stretch.
- **Use an even scale for video when you can.** A video stores brightness for every pixel but colour once per 2x2 pixels. At an even scale every 2x2 block lies inside one art pixel, so nothing blends. At an odd scale (5x for a 216-wide canvas at 1080) colour edges soften by one pixel; brightness stays sharp. The command prints a note. A canvas of 270 or 135 art pixels reaches 1080 at an even scale.
- **An MP4 needs even sides.** An odd width or height stops the command; pass an even `--scale` or a `--size` with even numbers. `--no-mp4` still writes the GIF.

A GIF counts time in hundredths of a second, so 15 fps (66.7 ms a frame) cannot be said exactly per frame. The frame times alternate (70, 60, 70 ms) so the total stays right.

The MP4 is written with PyAV, which the stack's own Python has. Without it the command says so; `--no-mp4` writes the rest.

## Limits

- `pixelate` cleans what is there. It does not invent detail, and it cannot fix a figure the model drew off-model.
- The round-trip check only overrules the edge search for art that some grid gives back exactly. For a simple figure a model painted, the edge search can still read the wrong cell; the warning and the grid picture are the safety net, and `--cell` or `--grid-from` the fix.
- `pixel-export` does not compose or time anything. It enlarges and encodes the frames it is given.
- The green key reads greenness as `g - max(r, b)`, so a green figure on a green screen is cut away. Use a clip with transparency (`--key alpha`) or another backdrop colour and cut it out first.
- The palette is picked once for all frames, so colours cannot flicker. It also means a colour that appears in one frame only may be merged into a neighbour; give `--palette` when a colour must survive.
- No model in the catalogue is tuned for pixel art. The steps above lean on a real sprite as the start image.

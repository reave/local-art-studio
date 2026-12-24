# Repaint recipes

Re-render art you already have without losing its design: a big plate, a cut-out sprite, a face, a mask area. Also upscaling and cut-outs, which prepare art for repainting. `<comfy>` is the launcher (`comfy.ps1`).

## Contents

- The denoise map
- A big plate: `repaint`
- A cut-out sprite: `repaint-sprite`
- Upscale and cut-out
- Gotchas
- Guarding a repaint

## The denoise map

Denoise is how much of the source is thrown away before painting. These are the values that held up in practice. All of them go through `img2img --denoise`, `repaint --denoise` or `repaint-sprite --denoise`; the commands' defaults are marked.

| Denoise | Use | Notes |
|---|---|---|
| 0.30-0.32 | Harmonize a composite: several pieces pasted into one picture, one pass to make light and colour agree | At 0.4 and above the designs drift. |
| 0.35 | Edit a face or small area (a blink, an eye colour) with `img2img --mask M.png` (the white or red part of the mask is repainted) | Fill the area with plain skin tone first, draw the new detail, then repaint at 0.35. |
| **0.38** | Tiled repaint of a big plate (`repaint` default) | Keeps composition and signs, cleans the detail. |
| **0.45** | Repaint a sprite (`repaint-sprite` default) | The sprite is small, so it needs more freedom. |
| 0.5 | Restyle and keep pose, outfit and colours (`img2img` default) | |
| 0.55-0.66 | Start from a clay render, a blockout or an earlier pick, with ControlNet guides | Lower keeps the guide's shapes; higher repaints more. |
| 0.3-0.4 | The hi-res second pass (`--hires 1.5 --hires-denoise 0.4`; use 0.3 when the first pass was painted from a guide) | The first pass sets the picture; this pass only adds detail. |

Tag what is in the source image, or the model fights it. For a model other than `noobai`, `--prompt` is a sentence, not tags.

## A big plate: `repaint`

```powershell
& $comfy repaint --image my-project/art/plate.png --prompt "<style tags>" `
  --scale 2 --denoise 0.38 --out my-project/art/plate_repaint.png
```

What it does: scales the plate by `--scale` (default 2), cuts it into `--tile` 1024 px tiles that overlap by `--overlap` 256 px, repaints each tile as one img2img job at `--denoise` (default 0.38), then feathers the tiles together. Composition is kept, so anchors measured on the source scale by exactly `--scale`.

- **`--out` is a file**, such as `plate.png` (`.png` or `.webp`, which keep transparency), not a folder. Default: `<image>_repaint.png` in the outputs folder. Next to it the command writes `<stem>.tiles.png` (the blended repaint before any pasting) and, with `--keep-text`, `<stem>.textmask.png`. Under `--guard` these sidecars travel with the result.
- Prints `tile n/total at x,y` as it goes. Each tile is a separate ComfyUI job.
- **No resume.** A plate that dies half-way (ComfyUI stopped, a game started) starts again from tile 1. Keep plates to what finishes in one sitting, or repaint a crop.
- **Limits.** The scaled canvas may be at most 200 megapixels (memory is about 16 bytes per output pixel). A bigger one stops with a message before any job runs ("lower --scale or repaint a crop"). The source must be at least 3x3 pixels and not fully transparent.
- `--control-tile` guides every tile with the union ControlNet's tile mode. It is commercial-safe and gives fewer seams between tiles. It needs the `control` group.
- `--scale 1` is allowed: the plate is repainted at its own size (any scale above 0 works, as long as the result is at least 8x8 and at most 200 megapixels). Use it with `--denoise 0.3`, the lowest value in the map above, for a light clean-up that changes little. Values under about 0.25 were not tried.
- `--model` follows `style_defaults["repaint"]` in the profile, else `noobai`. For commercial work pass `--model sdxl_base`.
- `--seed` sets the seed used for every tile.

### Tiled guides

`--guide MODEL[:TYPE]=IMAGE[:STRENGTH[:END]]` (repeatable) steers every tile with the matching crop of a guide image: a segmentation map, a line drawing, a depth map. Use it to paint a whole map tile by tile while each tile still follows the layout.

- `MODEL` is a catalogue ControlNet id (`cn_union`, `cn_canny`, `cn_depth`). `TYPE` is the union type (`segment`, `canny`, `depth`, `lineart`, `tile`, ...; the same names `--control` takes) and only goes with `cn_union`.
- Each guide must be **the same size as `--image`**. A different size stops the command with exit 1 naming both sizes, before anything is staged and before any licence question.
- A guide is resized exactly as the plate is (`--scale`), then cut at each tile's offset. `segment` guides use nearest-neighbour resizing so no blended colours reach the segmentation; every other guide uses the plate's Lanczos resizing. **Pass segmentation maps with `:segment`** (for example `cn_union:segment=...`): without it the map is resized with Lanczos, which blends the class colours.
- Strength and end default to what `--control` uses (0.6 and 0.6); give them as the trailing numbers. They are peeled off the right-hand end, so `C:\...` paths keep their colon, and paths with spaces work when quoted.
- Every guide model goes through the licence check first. A restricted model you have not accepted exits 5 and nothing is submitted. `--control-tile` still works next to `--guide`.
- Without `--guide` nothing changes: the graphs are the same as before.

```powershell
& $comfy repaint --image my-maps\tavern\base.png --prompt "<style>" --model sdxl_base `
  --scale 1 --tile 1024 --overlap 256 --denoise 0.55 `
  --guide "cn_union:segment=my-maps\tavern\seg.png:0.7:0.8" `
  --guide "cn_union:canny=my-maps\tavern\lines.png:0.5:0.7" `
  --guide "cn_depth=my-maps\tavern\depth.png:0.4:0.6" `
  --out my-maps\tavern\painted.png
```

### Text paste-back

A model cannot write lettering. Keep the source's own.
- `--keep x0,y0,x1,y1` takes that box, in **source** pixels, from the source as it is, feathered 4 px at the edge. Repeat the flag for more boxes. Draw the box tight: everything inside it, background too, is the source's.
- `--keep-text` finds bright, saturated lettering (neon signs) automatically and pastes it back. Check `<stem>.textmask.png` to see what it caught. Dim or desaturated text is not found; use `--keep` boxes for that.

### Plates with transparency

A plate with a cut-out (a city with no sky, a room with the window removed) is painted over a flat tone, then given back its own alpha, scaled to match. The edge colours are un-mixed from the tone, so no dark rim appears.
- `--tone r,g,b` is that flat tone (default `14,12,30`). Pick one close to what sits behind the plate where it is used.
- Fully transparent plates are refused. A non-RGBA source (RGB, grey, palette) is fine and treated as opaque.

## A cut-out sprite: `repaint-sprite`

```powershell
& $comfy repaint-sprite --image my-project/art/sprite.png --prompt "<style tags>" `
  --denoise 0.45 --out my-project/art/sprite_repaint.png
```

The sprite is put over `--tone`, scaled to about 1 MP, repainted once, scaled back, and given its **original alpha** again. The silhouette cannot change. Edge pixels take the colour of the body just inside them, and RGB is cleared where alpha is 0. The result has the same size as the input. `--out` is a file here too. The image must be at least 3x3 pixels and not fully transparent.

Re-run with another `--seed` instead of a higher denoise when a face goes wrong.

## Upscale and cut-out

```powershell
& $comfy upscale --image art/pick.png --out art\up        # 4x, Real-ESRGAN (group `upscale`)
& $comfy cutout  --image art/pick.png --clean --out art\cut   # BiRefNet (group `cutout`)
```

- `upscale` and `cutout` take `--out` as a **folder** (they copy ComfyUI's output files there). `repaint`, `repaint-sprite`, `cut-cycle` and `loop-repick` take `--out` as a **file**.
- **Order: upscale first, then cut out.** `upscale` drops transparency: the graph reads the image as RGB and saves RGB only, so an RGBA cut-out comes back opaque. Run `upscale`, then `cutout --clean` on the result.
- `upscale` always multiplies by 4. A result over 200 megapixels is refused before submitting ("shrink the input or upscale a crop"). For a smaller step (1.5x or 2x), use `repaint --scale 1.5`, which also repaints detail.
- `cutout` expects an **opaque** photo or painting and returns an RGBA PNG. Give it a plain, flat backdrop for the cleanest edge. `--clean` also writes `NAME_clean.png`: only the largest connected piece stays (stray specks go) and edge colours are taken from deeper inside. The `NAME_clean.png` path is the **last** `output` line.
- Keep a transparent source out of `cutout`: it is already cut.

## Gotchas

- **Premultiply before any warp or resize of RGBA.** In a straight-alpha image, clear pixels still carry a colour (often black or green), and warping blends it into the edge: a dark or green fringe. Multiply RGB by alpha, warp, then divide by alpha. The strip metrics and the guard already measure on premultiplied colour.
- **Paste without a mask copies the transparent pixels too.** With Pillow, `plate.paste(patch, pos)` writes the patch's clear pixels over the plate, usually as a black box. Use `plate.paste(patch, pos, patch)` (the patch's own alpha as the mask) or `Image.alpha_composite`.
- **Alpha plates need the same tone in and out.** If you repaint a transparent plate yourself, flatten and un-mix with one tone. `repaint` does this for you.
- **Look at the seams.** Open the result at 100% where tiles meet, and `<stem>.tiles.png` beside it. Visible seams: try `--control-tile`, a larger `--overlap`, or a lower `--denoise`.
- **Do not trust repainted lettering.** The model draws letter-like shapes, not words. Paste the source's lettering back (see above).

## Guarding a repaint

`--guard` checks the result against the project's `artguard.json` before it replaces `--out` (plates: not empty, and the same canvas size and colours as the approved version; sprites: no green left on the edge, a warning for a dark rim). A failure leaves `--out` as it was, keeps the new image as `<stem>.rejected.png` and exits with code 1. The rules, files and the approval step are in `references/animation-recipes.md`, "The asset guard".

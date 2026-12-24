# Brief format

A brief is a short file that says what art to make. Other skills (a tabletop skill, or any other skill that calls local-ai-art) and the user write one. Claude reads it and runs the commands in SKILL.md. No command reads a brief: the table below is how Claude turns one into commands. If a field is missing, use the default in the table and say so in the report. Ask only when a missing field would change the licence or the cost (for example `commercial`).

## Contents

- Two ways to write it
- Fields
- How `use` picks the recipe and the model
- One example per use
- What Claude reports back

## Two ways to write it

**JSON.** A `.json` file with one object:

```json
{
  "subject": "a lighthouse keeper's cottage on a cliff, storm coming in",
  "use": "paint",
  "style": "oil painting, muted blues, warm window light",
  "references": ["my-project/art/refs/cliff-sketch.png"],
  "size": "1216x832",
  "transparent": false,
  "commercial": true,
  "notes": "no people. Leave the sky calm on the left for a title."
}
```

**Markdown with front matter.** A `.md` file. Between two `---` lines, one `key: value` line per field (lists and objects in JSON form, on one line). Everything after the second `---` is `notes`.

```markdown
---
subject: a hooded merchant behind a market stall
use: tabletop-token
style: painted, thick outlines, readable at 1 inch
references: []
size: 1024x1024
transparent: true
commercial: true
---
Round token. Face and shoulders only. Plain grey backdrop so the cut-out is clean.
```

Relative paths in `references` are relative to the folder the brief is in.

## Fields

| Field | Type | Meaning |
|---|---|---|
| `subject` | text, required | What is in the picture. Plain words. |
| `use` | one of nine words, required | What the art is for. Picks the recipe and the default model (next table). |
| `style` | text | The look: medium, palette, mood. Goes into the prompt. |
| `references` | list of paths | Images to work from: a sketch, a pose sheet, a depth guide, an earlier pick to repaint, a style sample. Claude says in the report how each one was used (init image, `--control` guide, or style only). |
| `size` | `"WxH"` or `[w, h]` | The size of the final file in pixels. If it is far above 1 MP, Claude generates at about 1 MP in the same shape, then raises it with `upscale` or `repaint --scale`. |
| `transparent` | true or false | The result must be an RGBA PNG with a clean cut-out. Default false, except `sprite`, `tabletop-token`, `tabletop-prop` and `model3d`, where it is true. |
| `grid` | object; any use (maps and tokens/props) | `{"type": "square" or "hex-flat" or "hex-pointy", "px": number}`. The grid cell size in pixels of the final map. The image skill does not draw the grid (the calling skill does). It uses `px` to check that `size` is a whole number of cells (if not, say so, and let the calling skill crop or resize) and prompts for a map without drawn grid lines. |
| `commercial` | true or false | True means: use only models whose `commercial_output` is `yes`. Default false. See below. |
| `loras` | list of objects `{"name": "hero", "strength": 0.85}` (`strength` optional; not bare strings) | Registered LoRAs to keep a character, outfit, object or style consistent (`comfy lora list`; the recipe is in `references/lora.md`). Claude passes each as `--lora NAME[:STRENGTH]`, or as `loras` in a `batch` job, and reports which ones it used. A LoRA that is not registered, or has no picked checkpoint, is not guessed at: Claude stops and says what is missing. |
| `notes` | text | Anything else: things to avoid, where the art will sit, text the art must leave room for. |

**`grid` is only a hint; no command reads it.** It is allowed on any use, not just maps. For `tabletop-token` and `tabletop-prop`, `grid.px` is the cell size of the table the piece will sit on: the calling skill decides how many cells the piece covers (one cell for a medium creature), scales the cut-out to that many cells times `px`, leaves a small margin inside the cell, and adds any round shape or base ring itself. The image skill makes a square image with the subject centred and a clean cut-out (`cutout --clean`); it draws no ring, shape or grid.

A brief may also say what it wants kept consistent in `notes` or `references` (a character sheet, a style sample). That is a cue to check `lora list` for an existing LoRA, or to offer training one (`references/lora.md`); it never trains anything by itself, because training needs the user's approval of the set.

Unknown keys are kept and ignored. Never put secrets or personal data in a brief.

## How `use` picks the recipe and the model

| `use` | Recipe (commands) | Default model | Default size | Transparent |
|---|---|---|---|---|
| `anime` | `txt2img`; `img2img` to restyle a reference | `noobai` | 832x1216 | no |
| `paint` | `txt2img --model sdxl_base`; add `--control` guides and `--hires 1.5` | `sdxl_base` | 1216x832 | no |
| `tabletop-map` | `txt2img --model sdxl_base` top-down, then `upscale` or `repaint --control-tile` for size | `sdxl_base` | 1216x832, then scaled | no |
| `tabletop-token` | `txt2img --model sdxl_base`, then `cutout --clean` | `sdxl_base` | 1024x1024 | yes |
| `tabletop-prop` | as the token; `image3d` if a 3D model is wanted | `sdxl_base` | 1024x1024 | yes |
| `wallpaper-plate` | `txt2img`, then `repaint` or `upscale` to the screen size | `noobai` | ~1 MP, then scaled | no |
| `sprite` | `txt2img` on a plain backdrop, `cutout --clean`; `repaint-sprite` to restyle | `noobai` | 832x1216 | yes |
| `loop` | `animate --loop`; for a walk, `cut-cycle` and `loop-repick` | `wan` (video) | the image's shape | no |
| `model3d` | `cutout --clean`, then `image3d` | `trellis2` | the cut-out | yes |

The model rule, in order:
1. A model the user named in the brief or chat.
2. `style_defaults[<use>]` from the profile (`local-ai-art.json`), if set. `batch` jobs do this on their own. `txt2img` and `img2img` keep `noobai` unless `--model` is given, so pass `--model` yourself.
3. `sdxl_base` for `paint` and every `tabletop-*` use.
4. `noobai` for everything else.

`repaint` and `repaint-sprite` read `style_defaults["repaint"]` and `style_defaults["repaint-sprite"]`, else `noobai`.

**Why `sdxl_base` is the commercial-safe default for tabletop and paint work.** It is the only painterly candidate whose licence file, in its own repo, lets the user sell what it makes. The ControlNets in the catalogue (`cn_depth`, `cn_canny`, `cn_openpose`, `cn_union`) were built for it. No ControlNet tuned for NoobAI is catalogued, because their licence was unclear. `references/model-picks.md` has the full reasoning and the rejected candidates.

**`commercial: true`.** Claude passes only catalogue models with `commercial_output: yes` (`license list` shows them). That rules out `noobai`, `dreamshaper_lightning` and `dinov3_vitl`.
- `anime`, `sprite` and `wallpaper-plate` then have no commercial-safe anime model. Say so, offer `sdxl_base` with a painterly or flat-colour `style`, and let the user decide. Do not swap silently.
- Any `image3d` step (the `model3d` use, or a `tabletop-prop` that asks for a 3D model) needs `dinov3_vitl`, which is restricted. Report that `image3d` needs the user's licence OK (exit code 5) and the hand-placed encoder, and do not run it under `commercial: true` without that OK.
- A LoRA is never more commercial than the model it was trained on. A LoRA trained on NoobAI is `restricted`, so `commercial: true` (and every `tabletop-*` brief, which defaults to commercial) refuses it with exit code 5 naming the LoRA and its base. Use a LoRA trained on `sdxl_base`, or drop the LoRA, and say which. Never register a LoRA as `--commercial yes` on your own (`references/lora.md`, "Licences").
- `commercial: false` does not skip the licence gate. A restricted model still stops with exit code 5 until the user accepts it in chat.

## One example per use

Each shows the brief, then the commands Claude runs from it. `<comfy>` is the launcher (`comfy.ps1`).

**`anime`**
```json
{"subject": "a silver-haired swordswoman on a rooftop at dusk", "use": "anime", "style": "clean cel shading, warm rim light", "size": "832x1216", "commercial": false}
```
`<comfy> txt2img --prompt "1girl, solo, silver hair, katana, rooftop, dusk, from side, safe" --size 832x1216 --count 4`

**`paint`**
```json
{"subject": "a misty pine forest road, a signpost at a bend", "use": "paint", "style": "painterly, soft light, muted greens", "size": "1216x832", "commercial": true}
```
`<comfy> txt2img --model sdxl_base --prompt "misty pine forest road, signpost at a bend, painterly, soft light, muted greens" --size 1216x832 --hires 1.5 --count 4`

**`tabletop-map`**
```json
{"subject": "a ruined chapel in a forest clearing, top-down", "use": "tabletop-map", "style": "painted top-down map, muted colours, soft shadows", "size": "2432x1664", "grid": {"type": "square", "px": 64}, "commercial": true}
```
`<comfy> txt2img --model sdxl_base --prompt "top-down battle map, ruined stone chapel, forest clearing, painted, no grid, no text" --size 1216x832 --count 6`, then `<comfy> repaint --image pick.png --model sdxl_base --control-tile --scale 2 --prompt "..." --out my-project/art/map.png` (see `references/repaint-recipes.md`).

**`tabletop-token`**
```json
{"subject": "a dwarf blacksmith, face and shoulders", "use": "tabletop-token", "style": "painted, thick outline", "size": "1024x1024", "transparent": true, "commercial": true}
```
`<comfy> txt2img --model sdxl_base --prompt "dwarf blacksmith, face and shoulders, painted, thick outline, plain grey background" --size 1024x1024 --count 4`, then `<comfy> cutout --image pick.png --clean` (the last `output` line is `NAME_clean.png`).

**`tabletop-prop`**
```json
{"subject": "an iron-banded treasure chest, closed", "use": "tabletop-prop", "style": "painted, three-quarter view", "size": "1024x1024", "transparent": true, "commercial": true}
```
Same as the token. Add `<comfy> image3d --image NAME_clean.png` only if the brief asks for a model (`references/guided-3d.md`).

**`wallpaper-plate`**
```json
{"subject": "a neon street in rain, wide view, no people", "use": "wallpaper-plate", "style": "anime background art, teal and magenta", "size": "2688x1536", "commercial": false}
```
`<comfy> txt2img --prompt "no humans, neon street, rain, wide shot, teal and magenta" --size 1344x768 --count 6`, then `<comfy> repaint --image pick.png --scale 2 --denoise 0.38 --prompt "..." --out my-project/art/plate.png`.

**`sprite`**
```json
{"subject": "a hooded traveller, full body, side view", "use": "sprite", "style": "anime coloring, flat green background", "size": "832x1216", "transparent": true}
```
`<comfy> txt2img --prompt "1girl, solo, hooded cloak, full body, from side, standing, simple background, green background, safe"`, then `<comfy> cutout --image pick.png --clean`. To restyle a sprite that already exists: `<comfy> repaint-sprite --image sprite.png --prompt "..." --out my-project/art/sprite.png`.

**`loop`**
```json
{"subject": "a seated figure nodding gently to music", "use": "loop", "references": ["my-project/art/figure.png"], "notes": "static camera, plain background"}
```
`<comfy> animate --image my-project/art/figure.png --prompt "nods her head gently to the beat" --loop` (`references/animation-recipes.md`).

**`model3d`**
```json
{"subject": "a small fantasy lighthouse", "use": "model3d", "references": ["my-project/art/lighthouse.png"], "transparent": true}
```
`<comfy> cutout --image my-project/art/lighthouse.png --clean`, then `<comfy> image3d --image NAME_clean.png`. The result is a vertex-coloured GLB without a texture (`references/guided-3d.md`).

## What Claude reports back

The files written (the `output` lines), the model and seeds used, anything it changed from the brief (a size scaled, a model not used because of `commercial`), and what it looked at to check the result (SKILL.md, "Look at what you made"). Never claim a result Claude has not opened.

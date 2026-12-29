# Guided painting and image-to-3D

Two things that need a guide: painting from a rough 3D shape or a pose (so the result keeps its shape), and making a 3D model from an image. `<comfy>` is the launcher (`comfy.ps1`). Guides come from the `control` group (ControlNets that match `sdxl_base`); models come from the `image3d` group.

## Contents

- Painting from a blockout
- Pose guides for characters
- Image to 3D: `image3d`

## Painting from a blockout

A blockout is a rough mesh (boxes, cylinders, or a generated GLB from `image3d`) that fixes the shape. Blender renders passes of it; the passes steer the paint. The result keeps the silhouette and proportions, and the model supplies colour, material and detail.

**1. Render the guides: `render-guides`.** It needs Blender (exit code 2 without it) and nothing else: no ComfyUI, no GPU.

```powershell
& $comfy render-guides my-project/blockouts/ship.blend --out my-project/passes
```

It takes a `.glb`, `.gltf`, `.blend` or `.obj` file and never changes it. For each view it writes six images of the same size, and one `guides.json` for the run:

| File | What it is | Used for |
|---|---|---|
| `<view>_clay.png` | Plain grey shading of the shape | The `img2img` start, so the paint keeps the silhouette |
| `<view>_depthguide.png` | Depth on black, near = white | `cn_depth` |
| `<view>_lineart.png` | Outline, depth steps and creases | `cn_union` with type `canny` |
| `<view>_mask.png` | The silhouette (alpha channel) | `check-guided` |
| `<view>_depth.png`, `<view>_normal.png` | The raw passes, with alpha | Your own scripts |

| Flag | Default | Meaning |
|---|---|---|
| `--views` | all five | A comma list of `side`, `front`, `rear`, `top`, `threequarter`. The first four are orthographic, the last is a perspective view. `lora expand --headings` reads the folder as it is. |
| `--size` | `1216x832` | Multiples of 16, about 1 MP. The painting gets the same size. Use a portrait size for a tall model. |
| `--rotate X,Y,Z` | `0,0,0` | Turn the model by these degrees first. Write `270`, not `-90`: a value that starts with a minus needs the form `--rotate=-90,0,0`. |
| `--object NAME` | everything visible | Render only this object and its children. Repeatable. |

- **Which way it faces.** The front of the model must point along +X with Z up; `side` then shows its length, with the front on the right. A character that faces -Y in Blender (a usual pose, and how a glTF model that faces its own front is imported) needs `--rotate 0,0,90`. A mesh from `image3d` has an arbitrary orientation: render `--views side,top` first, look, then pick the angles.
- **Look at the images before painting** (`sheet "my-project\passes\*_clay.png" --out sheet.jpg`).
- **Floating parts.** It prints a `WARNING` that names objects whose bounding box is not joined to the ground through other boxes. It cannot see a gap inside one joined mesh, or a part hovering inside another part's box, and a part that is meant to fly is listed too. With `--object` the check is off.
- **`guides.json`** holds each view's `metres_per_pixel` (`null` for `threequarter`; the porthole step below needs it) and `coverage`, and each object's lowest and highest corner after `--rotate`. A metre is one unit of the model file, so a model at the wrong scale gives the wrong number.
- **Never an STL miniature the user bought.** `.stl` files and files marked as made from one are refused, because the guides steer an AI model. It cannot tell when a `.blend` holds such a miniature, so ask if it looks like one.
- **How Blender is found:** `blender` in this skill's profile, then in the tabletop-maps profile, then on PATH, then the newest one under Program Files. A profile path that no longer exists stops with exit code 2 and names the path. It runs with the user's add-ons, settings and `.blend` scripts switched off.

**2. Paint one view per image.** Start from the clay render, and give two ControlNets: depth strongly, lines a little less.

```powershell
& $comfy img2img --image my-project/passes/side_clay.png --model sdxl_base `
  --prompt "<the same subject and style words for every view>, from side, profile view" `
  --control cn_depth=my-project/passes/side_depthguide.png:0.9:0.85 `
  --control cn_union=my-project/passes/side_lineart.png:0.75:0.8:canny `
  --denoise 0.66 --hires 1.5 --hires-denoise 0.3 --seed 4101 --out my-project/art/views
```

- The numbers after the guide path are `STRENGTH:END` (the share of the sampling the guide steers) and, for `cn_union`, the guide type last. `canny` is the union's type for line guides (it covers lineart too); the other names are `auto`, `openpose`, `depth`, `scribble`, `hed`, `lineart`, `mlsd`, `normal`, `segment`, `tile` and `repaint`.
- **`--control` syntax:** `MODEL=IMAGE[:STRENGTH[:END[:TYPE]]]`, repeatable. The command splits at the first `=`, then peels `TYPE`, `END` and `STRENGTH` off the right-hand end (only while the last piece is a number or a union type name), so a Windows drive path keeps its colon: `--control "cn_depth=C:\my art\side_depth.png:0.9:0.85"` and `--control "cn_union=C:\my art\lines.png:0.75:0.8:canny"` both parse. Quote the whole argument when the path has spaces. `TYPE` goes last and only for `cn_union`. A path that ends in a bare number after a colon would be misread; rename the file.
- **Guide size:** the skill does not resize a guide. ComfyUI resizes it to the canvas itself (by stretching or cropping; not checked here), so a guide of another shape may be distorted or cut. Give each guide the same size and shape as the canvas: for `img2img` that is the `--image` size (snapped to a multiple of 16), for `txt2img` it is `--size` (also snapped to 16). `render-guides` makes them all one size.
- **Denoise 0.66** repaints more than 0.55; lower keeps the clay's shapes. Stay within 0.55-0.66.
- **One view per image.** Do not ask the model for a whole turnaround or a multi-view sheet in one picture; the views disagree. Use the same prompt and the same seed for every view of one design, and lay the views out afterwards.
- For other models: `cn_depth` and the others are SDXL ControlNets built for `sdxl_base`. They load with `noobai` too but follow it less closely (lower the strengths a little and look at the result). No ControlNet tuned for NoobAI is catalogued; `references/model-picks.md` says why.
- **`--out` here is a folder** (`img2img` copies ComfyUI's output files into it).

**3. The porthole trick (draw scale detail into the guide).** Text prompts alone never give a 100 m ship windows at a believable size: the model paints a few big ones or none. Draw the detail into the line guide, at true scale, and the ControlNet paints it. This adds rows of small circles inside the silhouette:

```python
import sys
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

# python portholes.py LINEART.png MASK.png METRES_PER_PIXEL [rows=3] [pitch_m=2.6] [radius_m=0.55]
lin_path, mask_path, mpp = sys.argv[1], sys.argv[2], float(sys.argv[3])
rows = int(sys.argv[4]) if len(sys.argv) > 4 else 3
pitch = float(sys.argv[5]) if len(sys.argv) > 5 else 2.6
rad = float(sys.argv[6]) if len(sys.argv) > 6 else 0.55
lin = Image.open(lin_path).convert("L")
draw = ImageDraw.Draw(lin)
inside = np.asarray(Image.open(mask_path).convert("RGBA"))[..., 3] > 127
inside = ndimage.binary_erosion(inside, iterations=max(2, int(1.5 / mpp)))     # stay off the outline
r, step = max(1.5, rad / mpp), max(4, int(pitch / mpp))
for x in range(0, inside.shape[1], step):
    ys = np.nonzero(inside[:, x])[0]
    if len(ys) < 2:
        continue
    top, bottom = ys.min(), ys.max()
    height_m = (bottom - top) * mpp
    if height_m < 5:
        continue
    n = rows if height_m > 12 else 1                                           # a low hull gets one row
    for i in range(n):
        y = top + (bottom - top) * ((0.3 + 0.4 * i / (n - 1)) if n > 1 else 0.45)
        draw.ellipse([x - r, y - r, x + r, y + r], outline=255, width=2)
lin.save(lin_path)
```

Keep a copy of the plain guide first. The same idea works for anything with a known scale: door rows on a wall, a grid of tiles, a rail's rivets.

**4. Check the painted view against its guide: `check-guided`.**

```powershell
& $comfy check-guided --image my-project/art/views/side.png --mask my-project/passes/side_mask.png
# example output
# coverage 0.142  iou 0.812  fill 0.934  spill 0.081  PASS (needs iou>=0.70 fill>=0.80 spill<=0.20 coverage>=0.03)
```

The painted subject is whatever differs from the image's own border colour, so a dark hull on a dark backdrop still counts. `--mask` is the guide silhouette: its alpha channel, or white = subject. `iou` is overlap over union; `fill` is the share of the guide that got painted; `spill` is the share of the paint outside the guide; `coverage` is the guide's share of the frame (under 0.03 means the guide is too small to judge). A painted image of another size is scaled to the mask's. `--json` prints the numbers and `pass`. **It exits with code 1 when any limit fails**, so a loop can regenerate with a new seed until it passes. It checks the silhouette, not whether the art is good: open the image.

## Pose guides for characters

`make-pose-sheet` draws a four-view (front, three-quarter, side, back) skeleton on black in the colours the OpenPose ControlNet expects:

```powershell
& $comfy make-pose-sheet --out my-project/guides/pose.png --size 1536x768 --build female
```

`--size` is the whole sheet (default `1536x768`); `--build` is `female`, `male` or `neutral` (the default). `--out` is a PNG **file**. Paint a turnaround on the same size so the guide lines up:

```powershell
& $comfy txt2img --model sdxl_base --size 1536x768 `
  --prompt "character turnaround, front view, three-quarter view, side view, back view, full body, plain light background, <the character>" `
  --control cn_openpose=my-project/guides/pose.png:0.8:0.6 --hires 1.5 --count 8
```

Strength 0.8 with the guide ending at 0.6 locks the layout and leaves the clothing free. Use 0.7 / 0.5 for a humanoid robot and 0.85 / 0.7 when the pose itself matters (sitting, holding something). A batch job's `"pose"` field does the 0.8 / 0.6 for you (`references/batch-and-queue.md`).

## Image to 3D: `image3d`

```powershell
& $comfy cutout --image my-project/art/lighthouse.png --clean --out my-project/cut
& $comfy image3d --image my-project/cut/lighthouse_clean.png --out my-project/models
```

**The output** is a GLB file: a **vertex-coloured, untextured** mesh of about **700k faces** (the mesh is reduced to that count; there is no UV unwrap and no texture bake). The geometry is the useful part. For a game or print model, retopologize and texture it elsewhere. It prints an `output <path>.glb` line; `--out` is a folder.

**Input rules.**
- Give it a **clean RGBA cut-out**: one subject, plain edges. Use `cutout --clean`, which keeps only the largest piece. Weak background removal on a busy picture gives slab-like meshes.
- If the image has no transparency at all, `image3d` cuts it out first (BiRefNet) and writes that cut-out into `--out` too. Do the cut-out yourself when you want to look at it first. A fully transparent image is refused.
- Choose a **side or three-quarter** view. A head-on view shows no length.
- One subject per image, whole, not cropped by the frame.

**The order the checks fire in:** exit 7 (encoder file missing) first, then exit 5 (licence), then exit 1 for a missing or fully transparent input image, then exit 2 (a group missing), then exit 1 if ComfyUI is not running, and only then exit 3, because the memory check asks the running ComfyUI. So exit 3 needs ComfyUI up (`start` it first); on a PC that cannot run it you may reach exit 3 only after fixing the others.

**Limits and exit codes.**
- **Exit code 3: this PC is below the `image3d` tier**: at least 24 GB of video memory and 32 GB of RAM. Nothing is submitted. (Checked once ComfyUI is up.)
- **Exit code 7: the DINOv3 encoder is not in place.** It is a **manual download**: the installer never fetches it, because Meta gates the weights behind the DINOv3 License and this skill never bypasses a gated repo. The user either requests access on Meta's repo, or reads the DINOv3 License and fetches ComfyUI's converted copy themselves, then puts it at `<stack>\models\clip_vision\dino_v3_vit_l.safetensors` (`references/setup.md`, "Manual downloads"). Tell the user; never download it for them.
- **Exit code 5: the DINOv3 licence is not accepted.** It is restricted. Ask the user, and run `license accept dinov3_vitl` only on their own yes in chat.
- **Exit code 2:** a group is missing (`image3d`, or `cutout` when the input needs cutting out). The message names it.
- The first run after a start loads several GB of models and is slow. Run `status` first, and `free` afterwards.

**Using the mesh as a guide.** A generated mesh is a good blockout: render its guides (step 1, with `--rotate` to align it) and paint the views as above. The painting then supplies all the surface detail.

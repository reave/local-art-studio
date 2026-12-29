"""Guide images of a 3D model for the ControlNets (`render-guides`): Blender renders depth and normal passes
(scripts/blender/render_guides.py) and this module turns them into the line guide, the clay render, the flat depth guide
and the silhouette mask. Needs numpy, Pillow and scipy; references/guided-3d.md says how the images are used.
"""
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

from lart_art import blender

SCRIPT = Path(__file__).resolve().parents[1] / "blender" / "render_guides.py"
VIEWS = ("side", "front", "rear", "top", "threequarter")     # the names `lora expand --headings` gives view words to
KINDS = ("depth", "normal", "mask", "lineart", "clay", "depthguide")
FORMATS = (".glb", ".gltf", ".blend", ".obj")
DEFAULT_SIZE = "1216x832"
MIN_SIDE, MAX_SIDE = 256, 4096
MIN_COVERAGE = 0.03          # check-guided refuses to judge a smaller silhouette
STEP = 0.03                  # a jump in depth, as a share of the model's own depth, that earns a line
CREASE = 1.1                 # the change in the normals that earns a line
GRAIN = 7                    # px: the size of the median filter on the normals
SPECK = 24                   # px: a line fragment smaller than this is noise
CLAY = (150, 156, 168)
BACKDROP = (8, 9, 12)
LIGHT = np.array([-0.45, 0.6, 0.66]) / np.linalg.norm([-0.45, 0.6, 0.66])
TOUCH = 0.01                 # boxes closer than this share of the model's size count as touching


class PassError(Exception):
    """A problem the user can fix (comfy turns it into exit 1)."""


def parse_size(text):
    m = re.fullmatch(r"(\d+)x(\d+)", str(text).strip().lower())
    size = (int(m[1]), int(m[2])) if m else (0, 0)
    if any(n % 16 or not MIN_SIDE <= n <= MAX_SIDE for n in size):
        raise PassError(f"--size must be WIDTHxHEIGHT in multiples of 16 from {MIN_SIDE} to {MAX_SIDE}, "
                        f"such as {DEFAULT_SIZE}; got '{text}'")
    return size


def parse_views(text):
    views = list(dict.fromkeys(v.strip().lower() for v in str(text).split(",") if v.strip()))
    wrong = [v for v in views if v not in VIEWS]
    if wrong or not views:
        raise PassError(f"--views takes a comma-separated list of {', '.join(VIEWS)}; got '{text}'")
    return views


def parse_rotate(text):
    try:
        angles = [float(v) for v in str(text).split(",")]
    except ValueError:
        angles = []
    if len(angles) != 3 or not np.isfinite(angles).all():
        raise PassError(f"--rotate wants three angles in degrees, X,Y,Z, such as 0,0,90; got '{text}'")
    return angles


def check_source(path):
    """The model's path, or PassError. A miniature the user bought must never steer an AI step."""
    path = Path(path)
    if path.suffix.lower() == ".stl" or path.with_name(path.name + ".source.json").is_file():
        raise PassError(f"refused {path.name}: guides steer an AI model, and an STL miniature is never sent to AI tools "
                        "(the seller's terms)")
    if path.suffix.lower() not in FORMATS:
        raise PassError(f"the model must be one of {', '.join(FORMATS)}; got {path.name}")
    if not path.is_file():
        raise PassError(f"model not found: {path}")
    return path.resolve()


def guide_images(depth_rgba, normal_rgba):
    """{kind: Image} for mask, lineart, clay and depthguide, from one view's two passes (uint8 HxWx4 arrays)."""
    alpha = depth_rgba[..., 3].astype(np.float32) / 255
    solid = alpha > 0.5
    # Outside the model both passes are carried on from its edge, so only the outline itself is drawn there.
    nearest = ndimage.distance_transform_edt(~solid, return_distances=False, return_indices=True) if solid.any() else None
    fill = (lambda a: a[tuple(nearest)]) if nearest is not None else (lambda a: a)
    depth = fill(depth_rgba[..., 0].astype(np.float32) / 255)
    normal = fill(normal_rgba[..., :3].astype(np.float32) / 255 * 2 - 1)

    # A second difference is zero on any flat surface, however steep, and large at a jump.
    jump = np.zeros(depth.shape, bool)
    for axis in (0, 1):
        jump |= np.abs(ndimage.correlate1d(depth, [1, -2, 1], axis=axis, mode="nearest")) > STEP
    # The median drops the bumpy grain of generated meshes (image3d) and keeps a real crease sharp.
    calm = [ndimage.median_filter(normal[..., c], size=GRAIN) for c in range(3)]
    bend = sum(np.hypot(ndimage.sobel(c, 0), ndimage.sobel(c, 1)) for c in calm)
    outline = solid ^ ndimage.binary_erosion(solid, iterations=2)
    lines = ((jump | (bend > CREASE)) & solid) | outline
    parts, _ = ndimage.label(lines, np.ones((3, 3)))
    lines &= np.bincount(parts.ravel())[parts] >= SPECK

    shade = np.clip((normal * LIGHT).sum(2), 0, 1) * 0.75 + 0.18
    clay = np.clip(shade[..., None] * np.array(CLAY) * 1.15, 0, 255)
    a = alpha[..., None]
    clay = clay * a + np.array(BACKDROP) * (1 - a)
    flat = depth_rgba[..., :3].astype(np.float32) * a
    mask = np.repeat(depth_rgba[..., 3:], 4, axis=2)      # white on black as well, for viewers that ignore the alpha
    return {"mask": Image.fromarray(mask), "lineart": Image.fromarray(lines.astype(np.uint8) * 255),
            "clay": Image.fromarray(clay.round().astype(np.uint8)),
            "depthguide": Image.fromarray(flat.round().astype(np.uint8))}


def floating(objects):
    """Names of the objects that no chain of touching bounding boxes joins to the lowest one. Boxes only: a part that
    hovers inside another part's box is not found."""
    if len(objects) < 2:
        return []
    lo = np.array([o["min"] for o in objects])
    hi = np.array([o["max"] for o in objects])
    tol = float((hi.max(0) - lo.min(0)).max()) * TOUCH
    grounded = lo[:, 2] <= lo[:, 2].min() + tol
    todo = list(np.flatnonzero(grounded))
    while todo:
        i = todo.pop()
        touch = ((lo <= hi[i] + tol) & (hi >= lo[i] - tol)).all(1) & ~grounded
        grounded |= touch
        todo += list(np.flatnonzero(touch))
    return [o["name"] for o, ok in zip(objects, grounded) if not ok]


def _read(path, size):
    try:
        with Image.open(path) as im:
            a = np.asarray(im.convert("RGBA"))
    except (OSError, ValueError) as e:
        raise PassError(f"Blender wrote no usable {path.name} ({e})") from None
    if a.shape[:2] != (size[1], size[0]):
        raise PassError(f"Blender wrote {path.name} at the wrong size")
    return a


def render(source, out, cfg, views=VIEWS, size=(1216, 832), objects=(), rotate=(0, 0, 0)):
    """Render every view of `source` into the folder `out`. Returns the guides.json data plus "files". Nothing is put
    in `out` until every view is finished. Raises PassError, or blender.BlenderMissing."""
    source, out = check_source(source), Path(out)
    if out.exists() and not out.is_dir():
        raise PassError(f"--out must be a folder, not a file: {out}")
    exe = blender.find(cfg)
    work = Path(tempfile.mkdtemp(prefix="lart-guides-"))
    try:
        job = work / "job.json"
        job.write_text(json.dumps({"source": str(source), "out": str(work), "views": list(views), "size": list(size),
                                   "objects": list(objects), "rotate": list(rotate)}), encoding="utf-8")
        proc = blender.run(exe, SCRIPT, [job])
        if proc.returncode != 0 or not (work / "scene.json").is_file():
            said = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip().splitlines()
            why = [s for s in said if s.startswith("render_guides failed:")] or said[-3:]
            raise PassError("Blender could not render the guides: " + (" | ".join(why) or "it gave no reason"))
        data = json.loads((work / "scene.json").read_text(encoding="utf-8"))
        for view in views:
            depth = _read(work / f"{view}_depth.png", size)
            images = guide_images(depth, _read(work / f"{view}_normal.png", size))
            for kind, im in images.items():
                im.save(work / f"{view}_{kind}.png")
            data["views"][view]["coverage"] = round(float((depth[..., 3] > 127).mean()), 4)
        data = {"source": source.name, "size": list(size), "rotate": list(rotate), **data,
                "floating": [] if objects else floating(data["objects"])}     # picked parts may well hang in the air
        (work / "guides.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        out.mkdir(parents=True, exist_ok=True)
        files = []
        for name in [f"{v}_{k}.png" for v in views for k in KINDS] + ["guides.json"]:
            part = out / (name + ".part")        # copy beside the target first: the temp folder may be another drive
            shutil.copyfile(work / name, part)
            os.replace(part, out / name)
            files.append(out / name)
        return {**data, "files": files}
    finally:
        shutil.rmtree(work, ignore_errors=True)

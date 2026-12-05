"""``token``, ``prop``, ``roof`` and ``anim``: the assets that go with a painted map, all made through local-ai-art.

Real local-ai-art flags used (checked against its argparse, not the plan's wording):

* ``txt2img --prompt P --model sdxl_base --size 1024x1024 --seed N [--lora NAME[:S]]... --out DIR --name NAME``.
  ``--out`` is a FOLDER here (unlike ``repaint --out``, a file) and ``--name`` a filename prefix; the result is
  the last ``output <path>`` line.
* ``cutout --image P --clean --out DIR --name NAME``: the LAST ``output`` line is the cleaned RGBA PNG.
* ``animate --image P --prompt MOTION --loop --seed N --out DIR --name NAME``: writes H.264 MP4 (the polished
  loop is ``*_loop.mp4`` and the last ``output`` line), never WebM. It exits 1 (not 2) with a message when the
  video models are missing, so ``anim`` asks ``status`` first and maps that to exit 2 itself.
* ``--guard`` exists only on ``repaint``, ``repaint-sprite``, ``cut-cycle`` and ``loop-repick``; ``txt2img``,
  ``cutout`` and ``animate`` reject it. So for tokens and props the project's ``artguard.json`` is applied
  afterwards with ``guard check <final file>`` (a fail rolls the file back and exits 1).

Tokens and props are commercial by default (``--personal`` opts out): a restricted LoRA exits 5 before any
engine call. Every command writes through temp files and ``artcommon.commit_files``, so a failure leaves no
final file and the layout unchanged.
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw

from . import artcommon, engine, guides, layout as layout_mod, paint as paint_mod, profile, sidecar
from .artcommon import ArtError
from .grid import Grid

MODEL = "sdxl_base"
TOKEN_SUFFIX = "portrait bust, facing viewer, plain light grey background"
PROP_SUFFIX = "top-down view, orthographic, single object, plain light grey background"
GEN_SIZE = "1024x1024"
KNOWN_KINDS = ("furniture", "tree", "rock", "barrel", "crate", "table", "chest", "statue", "bush")
RING_COLOURS = {"gold": (0xD4, 0xAF, 0x37), "silver": (0xC0, 0xC0, 0xC0)}
HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
SS = 4                      # supersampling for the anti-aliased circle
K = 2.0 / math.sqrt(3.0)

MOTION = {
    "water": "gentle ripples, no camera motion",
    "lava": "slow glowing lava flow, no camera motion",
    "fog": "slow drifting fog, no camera motion",
    "torch": "flickering torchlight, no camera motion",
}
MATERIAL_IDS = {"water": ("water", "deep-water"), "lava": ("lava",)}  # fog and torch are not terrain, see _mask
TILE_PX = 512
VIDEO_MODEL = "wan"   # animate's --model default; recorded on every anim layer (local-ai-art ids: wan_*, animegen_*)
MIN_SIZE, MAX_SIZE, MIN_DIAMETER = 0.25, 20.0, 8
VIDEO_MISSING = ("animating needs local-ai-art's video group (Wan 2.2 / AnimeGen), which is not installed; "
                 "add it with its Install-Stack.ps1 (see local-ai-art's setup.md), then check with: comfy.ps1 status")


# ---- the engine ------------------------------------------------------------------------------------

def _run(args):
    """engine.run, quiet: progress lines are echoed but the engine's own ``output <path>`` lines are not (they point
    into work folders that are removed; this command prints the final ones itself)."""
    try:
        res = engine.run([str(a) for a in args], quiet=True)
    except SystemExit as e:  # no local-ai-art python / profile: engine already printed why
        raise ArtError("", int(e.code or 2)) from None
    for line in (res.stdout or "").splitlines():
        if not line.startswith("output "):
            print(line)
    if res.stderr:
        sys.stderr.write(res.stderr)
    return res


def _call(args):
    """_run, with a failed engine turned into ArtError carrying its exit code (its message is already echoed)."""
    res = _run(args)
    if res.code != 0:
        raise ArtError("", res.code)
    return res


def _last_output(res, what: str) -> Path:
    if not res.outputs:
        raise ArtError(f"local-ai-art finished {what} but reported no output file")
    return Path(res.outputs[-1])


ASSET_NEGATIVE = "text, letters, numbers, watermark, signature"


def _txt2img(prompt, seed, loras, work: Path, name: str) -> Path:
    args = ["txt2img", "--prompt", prompt, "--model", MODEL, "--size", GEN_SIZE, "--seed", seed,
            "--negative", ASSET_NEGATIVE, "--out", work, "--name", name]
    for spec in loras:
        args += ["--lora", spec]
    return _last_output(_call(args), "txt2img")


def _cutout(image: Path, work: Path, name: str) -> Path:
    return _last_output(_call(["cutout", "--image", image, "--clean", "--out", work, "--name", name]), "cutout")


def _open_rgba(path) -> Image.Image:
    try:
        with Image.open(path) as im:
            im.load()
            return im.convert("RGBA")
    except OSError as e:
        raise ArtError(f"cannot read the image {path}: {e}") from None


def has_real_alpha(im: Image.Image) -> bool:
    """True when some pixel is not fully opaque."""
    if im.mode not in ("RGBA", "LA", "PA") and "transparency" not in im.info:
        return False
    return ImageChops.invert(im.convert("RGBA").getchannel("A")).getbbox() is not None


def _trim(im: Image.Image) -> Image.Image:
    box = im.getchannel("A").getbbox()
    if box is None:
        raise ArtError("the image is fully transparent: there is no subject")
    return im.crop(box)


def _guard_check(final: Path, *anchors) -> int:
    """Apply the project's artguard.json to a file already in place (``guard check``). 0 when there is no
    artguard.json to apply or the file passes."""
    if artcommon.find_guard_config(final, *anchors) is None:
        return 0
    try:
        res = engine.run(["guard", "check", str(final)])
    except SystemExit as e:
        return int(e.code or 2)
    return res.code


def _fail(message: str, code: int = 1) -> int:
    if message:
        print(message, file=sys.stderr)
    return code


def _guarded(fn):
    """Run a command body: ArtError -> printed message and its code; a missing art skill -> exit 2."""
    def wrapper(*a, **kw):
        try:
            engine.require_art()
        except SystemExit as e:
            return int(e.code or 2)
        try:
            return fn(*a, **kw)
        except ArtError as e:
            return _fail(str(e), e.code)
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


# ---- token -----------------------------------------------------------------------------------------

def parse_ring(text: str):
    """RGB for gold, silver or ``#rrggbb``; None for ``none``. ArtError for anything else."""
    t = (text or "gold").strip()
    if t.lower() == "none":
        return None
    if t.lower() in RING_COLOURS:
        return RING_COLOURS[t.lower()]
    if HEX_RE.match(t):
        return int(t[1:3], 16), int(t[3:5], 16), int(t[5:7], 16)
    raise ArtError(f"--ring must be gold, silver, none or #rrggbb, got {text!r}")


def canvas_size(out_px: int, shape: str) -> tuple[int, int]:
    """The token canvas for a circle of ``out_px``: the circle's own square, or the hex's bounding box (the
    circle is the hex's inner circle, its diameter the flat-to-flat distance)."""
    wide = int(math.ceil(round(K * out_px, 6)))
    if shape == "hex-flat":
        return wide, out_px
    if shape == "hex-pointy":
        return out_px, wide
    return out_px, out_px


DEFAULT_BACKDROP = "#3a3632"


def parse_backdrop(text):
    """RGB for ``#rrggbb``; None for ``none``. ArtError for anything else."""
    t = (text or DEFAULT_BACKDROP).strip()
    if t.lower() == "none":
        return None
    if HEX_RE.match(t):
        return int(t[1:3], 16), int(t[3:5], 16), int(t[5:7], 16)
    raise ArtError(f"--backdrop must be #rrggbb or none, got {text!r}")


def ring_token(rgba: Image.Image, ring, out_px: int, shape: str = "square",
               backdrop=DEFAULT_BACKDROP, fit: str = "cover") -> Image.Image:
    """A circular token: the subject scaled to fill a circle of diameter ``out_px``, a ring of width
    max(2, out_px / 32) on its edge, fully transparent outside. ``ring`` is gold, silver, ``#rrggbb`` or none.
    On hex shapes the canvas is the hex's bounding box with the circle centred. Pure PIL; the circle edge is
    anti-aliased by drawing at 4x and downsampling. ``backdrop`` (``#rrggbb``, default a dark neutral, or none) fills
    the disc under the subject. ``fit`` is ``cover`` (the shorter side of the subject fills the circle, the rest is
    cut off: right for a portrait bust) or ``contain`` (the farthest opaque pixel from the subject's box centre
    reaches the ring's inner edge: the whole subject shows, as for a render of a miniature)."""
    colour = ring if (ring is None or isinstance(ring, tuple)) else parse_ring(ring)
    fill = backdrop if (backdrop is None or isinstance(backdrop, tuple)) else parse_backdrop(backdrop)
    cw, ch = canvas_size(out_px, shape)
    W, H = cw * SS, ch * SS
    D = out_px * SS
    cx, cy = W / 2, H / 2
    box = (cx - D / 2, cy - D / 2, cx + D / 2 - 1, cy + D / 2 - 1)

    sub = _trim(rgba.convert("RGBA"))
    if fit == "contain":
        ys, xs = np.nonzero(np.asarray(sub.getchannel("A")))
        far = float(np.hypot(xs - (sub.size[0] - 1) / 2, ys - (sub.size[1] - 1) / 2).max()) + 1.0
        scale = (D / 2.0 - max(2, out_px / 32) * SS) / far     # inside the ring, not under it
    elif fit == "cover":
        scale = D / min(sub.size)
    else:
        raise ArtError(f"fit must be cover or contain, got {fit!r}")
    sub = sub.resize((max(1, round(sub.size[0] * scale)), max(1, round(sub.size[1] * scale))), Image.LANCZOS)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    layer.paste(sub, (round(cx - sub.size[0] / 2), round(cy - sub.size[1] / 2)))

    disc = Image.new("L", (W, H), 0)
    ImageDraw.Draw(disc).ellipse(box, fill=255)
    layer.putalpha(ImageChops.multiply(layer.getchannel("A"), disc))
    if fill is not None:  # a backdrop disc under the subject, so gaps in the cut-out are not see-through
        base = Image.new("RGBA", (W, H), fill + (0,))
        base.putalpha(disc)
        layer = Image.alpha_composite(base, layer)
    if colour is not None:
        rw = max(1, round(max(2, out_px / 32) * SS))
        inner = Image.new("L", (W, H), 0)
        ImageDraw.Draw(inner).ellipse((box[0] + rw, box[1] + rw, box[2] - rw, box[3] - rw), fill=255)
        band = ImageChops.subtract(disc, inner)
        ring_layer = Image.new("RGBA", (W, H), colour + (0,))
        ring_layer.putalpha(band)
        layer = Image.alpha_composite(layer, ring_layer)
    return layer.resize((cw, ch), Image.BOX)  # a box filter averages the 4x samples exactly: no ringing


def parse_grid(text, prof=None) -> tuple[str, int]:
    """``TYPE:PX`` -> (type, px); the default is the profile's default grid, else square:70."""
    if text:
        gtype, _, px = text.partition(":")
        try:
            Grid(gtype, int(px), 1, 1)
        except ValueError:
            raise ArtError(f"--grid must be TYPE:PX with TYPE square, hex-flat or hex-pointy, got {text!r}") from None
        return gtype, int(px)
    if prof is None:
        try:
            prof = profile.load()
        except (OSError, ValueError):
            prof = {}
    dg = (prof or {}).get("default_grid") or {}
    try:
        Grid(dg.get("type", "square"), int(dg.get("px", 70)), 1, 1)
        return dg.get("type", "square"), int(dg.get("px", 70))
    except (ValueError, TypeError):
        return "square", 70


def _need_text(value, flag):
    if not (value and str(value).strip()):
        raise ArtError(f"{flag} must not be empty")


def token(*, prompt=None, image=None, **kw) -> int:
    """Make a circular token PNG at ``out`` from a prompt or an existing image. An image that comes from a
    miniature the user owns is refused (exit 1) before anything else, local-ai-art included (rule 7.6)."""
    if image and sidecar.refuse_if_user_stl(image):
        return 1
    return _token(prompt=prompt, image=image, **kw)


@_guarded
def _token(*, prompt=None, image=None, ring="gold", size=1.0, grid=None, out, loras=(), personal=False, seed=None,
           backdrop=DEFAULT_BACKDROP) -> int:
    if bool(prompt) == bool(image):
        raise ArtError("give exactly one of --prompt and --image")
    if not (math.isfinite(size) and MIN_SIZE <= size <= MAX_SIZE):
        raise ArtError(f"--size must be a number of cells from {MIN_SIZE:g} to {MAX_SIZE:g}, got {size}")
    colour = parse_ring(ring)
    fill = parse_backdrop(backdrop)
    gtype, px = parse_grid(grid)
    out = Path(out)
    if out.is_dir():
        raise ArtError(f"--out must be a file such as TOKEN.png, not a folder: {out}")
    diameter = round(size * px)
    if diameter < MIN_DIAMETER:
        raise ArtError(f"the token would be {diameter} px across, which is too small (at least {MIN_DIAMETER}): "
                       f"raise --size or the grid px")
    use_loras = []
    if prompt:
        _need_text(prompt, "--prompt")
        use_loras = artcommon.gate_loras(loras, commercial=not personal)
    elif loras:
        print("note: --lora applies to --prompt only and is ignored with --image")
    src = None
    if image:
        src = Path(image)
        if not src.is_file():
            raise ArtError(f"input image not found: {src}")
    work = Path(tempfile.mkdtemp(prefix="tmaps-token-"))
    tmp, created = None, []
    try:
        if prompt:
            seed = artcommon.choose_seed(seed)
            print(f"seed {seed}")
            src = _txt2img(f"{prompt}, {TOKEN_SUFFIX}", seed, use_loras, work, "token")
        subject = _open_rgba(src)
        if not (image and has_real_alpha(subject)):
            subject = _open_rgba(_cutout(src, work, "cut"))
        result = ring_token(subject, colour, diameter, gtype, fill)
        created = artcommon.make_dirs(out.parent)
        fd, tmp = tempfile.mkstemp(dir=out.parent, prefix=out.name + ".", suffix=".tmp")
        os.close(fd)
        result.save(tmp, format="PNG")
        code = artcommon.commit_files([(tmp, out)], check=lambda: _guard_check(out))
        tmp = None
        if code:
            artcommon.remove_dirs(created)
            return code
        created = []
        print(f"output {out.resolve()}")
        return 0
    finally:
        _cleanup(tmp, work, created)


def _cleanup(tmp, work, created=()):
    """Remove the temp file and work folder, and any folders this run created that are still unused."""
    if tmp:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    shutil.rmtree(work, ignore_errors=True)
    artcommon.remove_dirs(created)


# ---- prop ------------------------------------------------------------------------------------------

def parse_cells(text: str) -> tuple[int, int]:
    m = re.fullmatch(r"\s*(\d+)\s*[xX]\s*(\d+)\s*", text or "")
    if not m or int(m.group(1)) < 1 or int(m.group(2)) < 1:
        raise ArtError(f"--cells must be WxH in whole cells, such as 2x1, got {text!r}")
    return int(m.group(1)), int(m.group(2))


def parse_at(text: str) -> tuple[int, int]:
    m = re.fullmatch(r"\s*(-?\d+)\s*,\s*(-?\d+)\s*", text or "")
    if not m:
        raise ArtError(f"--at must be COL,ROW, such as 3,2, got {text!r}")
    return int(m.group(1)), int(m.group(2))


def fit_to_footprint(cut: Image.Image, fw: int, fh: int) -> Image.Image:
    """The subject trimmed to its alpha box, scaled to fit fw x fh keeping its aspect, centred on a transparent
    canvas of exactly fw x fh."""
    sub = _trim(cut.convert("RGBA"))
    scale = min(fw / sub.size[0], fh / sub.size[1])
    nw, nh = max(1, min(fw, round(sub.size[0] * scale))), max(1, min(fh, round(sub.size[1] * scale)))
    sub = sub.resize((nw, nh), Image.LANCZOS)
    canvas = Image.new("RGBA", (fw, fh), (0, 0, 0, 0))
    canvas.paste(sub, ((fw - nw) // 2, (fh - nh) // 2))
    return canvas


def _prop_id(level, kind: str) -> str:
    slug = re.sub(r"\s+", "-", kind.strip())
    taken = {p.get("id") for p in level.get("props", []) if isinstance(p, dict)}
    n = 1
    while f"{slug}-{n}" in taken:
        n += 1
    return f"{slug}-{n}"


def add_prop(lay, level, *, kind, label, c, r, fw, fh, rot, asset) -> dict:
    """Append a prop to the level (mutates ``lay``): the box is the footprint centred on cell (c, r)."""
    cx, cy = lay.grid.center(c, r)
    entry = {"id": _prop_id(level, kind), "kind": kind, "label": label or kind,
             "x": round(cx - fw / 2, 2), "y": round(cy - fh / 2, 2), "w": fw, "h": fh, "rot_deg": rot,
             "asset": asset}
    if not isinstance(level.get("props"), list):
        level["props"] = []
    level["props"].append(entry)
    return entry


def _load_layout(path):
    try:
        lay = layout_mod.load(path)
    except layout_mod.LayoutError as e:
        raise ArtError(str(e)) from None
    errors = layout_mod.errors_of(layout_mod.validate(lay))
    if errors:
        raise ArtError("\n".join(errors))
    return lay


@_guarded
def prop(*, prompt, kind="prop", cells="1x1", out, place=None, at=None, level_id=None, rot=0.0, label=None,
         grid=None, loras=(), personal=False, seed=None) -> int:
    """Make a prop PNG scaled to a cell footprint; with ``place`` also add it to the layout's props."""
    _need_text(prompt, "--prompt")
    _need_text(kind, "--kind")
    cw, chh = parse_cells(cells)
    out = Path(out)
    if out.is_dir():
        raise ArtError(f"--out must be a file such as PROP.png, not a folder: {out}")
    if at and not place:
        raise ArtError("--at needs --place LAYOUT.json")
    if place and not at:
        raise ArtError("--place needs --at COL,ROW")
    lay = lay_path = level = None
    if place:
        lay_path = Path(place)
        col, row = parse_at(at)
        lay = _load_layout(lay_path)
        try:
            level = guides.find_level(lay, level_id)
        except guides.UnknownLevel as e:
            raise ArtError(str(e)) from None
        px = lay.grid.px
        if not lay.grid.contains_cell(col, row):
            raise ArtError(f"cell {col},{row} is outside the {lay.grid.cols}x{lay.grid.rows} grid")
    else:
        px = parse_grid(grid)[1]
    fw, fh = round(cw * px), round(chh * px)
    use_loras = artcommon.gate_loras(loras, commercial=not personal)

    entry_asset = None
    if place:  # check the placement fits the map BEFORE spending a generation
        entry_asset = artcommon.rel_to(out, lay_path.resolve().parent)
        trial = layout_mod.Layout(copy.deepcopy(lay.data))
        add_prop(trial, guides.find_level(trial, level_id), kind=kind, label=label, c=col, r=row, fw=fw, fh=fh,
                 rot=rot, asset=entry_asset)
        before = set(layout_mod.errors_of(layout_mod.validate(lay)))
        new = [m for m in layout_mod.errors_of(layout_mod.validate(trial)) if m not in before]
        if new:
            raise ArtError("the prop does not fit the map, nothing changed:\n" + "\n".join(new))

    work = Path(tempfile.mkdtemp(prefix="tmaps-prop-"))
    tmp, created = None, []
    try:
        seed = artcommon.choose_seed(seed)
        print(f"seed {seed}")
        raw = _txt2img(f"{prompt}, {PROP_SUFFIX}", seed, use_loras, work, "prop")
        cut = _open_rgba(_cutout(raw, work, "cut"))
        result = fit_to_footprint(cut, fw, fh)
        created = artcommon.make_dirs(out.parent)
        fd, tmp = tempfile.mkstemp(dir=out.parent, prefix=out.name + ".", suffix=".tmp")
        os.close(fd)
        result.save(tmp, format="PNG")
        if place:
            entry = add_prop(lay, level, kind=kind, label=label, c=col, r=row, fw=fw, fh=fh, rot=rot,
                             asset=entry_asset)
        code = artcommon.commit_files([(tmp, out)], lay, lay_path, check=lambda: _guard_check(out))
        tmp = None
        if code:
            artcommon.remove_dirs(created)
            return code
        created = []
        print(f"output {out.resolve()}")
        if place:
            print(f"placed {entry['id']} on level {level['id']} at cell {col},{row}")
        return 0
    finally:
        _cleanup(tmp, work, created)


# ---- roof ------------------------------------------------------------------------------------------

def roof_components(lay, level, explicit: bool = False) -> list[list[tuple[int, int]]]:
    """Connected groups of roof cells (edge-adjacent on the layout's grid), in reading order of their first
    cell. Cells of the ``roof`` material; the level ``roof`` of a layout whose legend has no ``roof`` uses every
    non-void cell (``guides.roof_cells``, the same rule ``paint`` uses to tell a roof level). ``explicit`` (``roof --level X``) makes every non-void
    cell count."""
    grid = lay.grid
    cset = guides.roof_cells(lay, level, explicit)
    seen, groups = set(), []
    for start in sorted(cset, key=lambda t: (t[1], t[0])):
        if start in seen:
            continue
        stack, group = [start], []
        seen.add(start)
        while stack:
            cur = stack.pop()
            group.append(cur)
            for n in grid.neighbours(*cur):
                if n in cset and n not in seen:
                    seen.add(n)
                    stack.append(n)
        groups.append(sorted(group, key=lambda t: (t[1], t[0])))
    return groups


def component_mask(grid: Grid, group) -> tuple[Image.Image, int, int]:
    """(mask, x0, y0): an L image of the component's cell polygons, cropped to its pixel box."""
    polys = [grid.polygon(c, r) for c, r in group]
    xs = [p[0] for poly in polys for p in poly]
    ys = [p[1] for poly in polys for p in poly]
    w, h = grid.size_px
    x0, y0 = max(0, math.floor(min(xs))), max(0, math.floor(min(ys)))
    x1, y1 = min(w, math.ceil(max(xs))), min(h, math.ceil(max(ys)))
    mask = Image.new("L", (x1 - x0, y1 - y0), 0)
    d = ImageDraw.Draw(mask)
    for poly in polys:
        d.polygon([(x - x0, y - y0) for x, y in poly], fill=255)
    return mask, x0, y0


def cut_roofs(lay, level, map_img: Image.Image) -> list[dict]:
    """One transparent crop per roof component: {image, x, y, w, h, cells}. Geometric: no AI cut-out."""
    out = []
    for group in roof_components(lay, level, explicit=True):
        mask, x0, y0 = component_mask(lay.grid, group)
        box = mask.getbbox()
        if box is None:
            continue
        mask = mask.crop(box)
        x0, y0 = x0 + box[0], y0 + box[1]
        tile = map_img.convert("RGB").crop((x0, y0, x0 + mask.size[0], y0 + mask.size[1])).convert("RGBA")
        tile.putalpha(mask)
        out.append({"image": tile, "x": x0, "y": y0, "w": mask.size[0], "h": mask.size[1],
                    "cells": [list(c) for c in group]})
    return out


def _previous_roofs(out_dir: Path) -> list[Path]:
    """The ``roof-N.png`` files an earlier run left in ``out_dir`` that are still exactly what it wrote: listed in
    that run's ``roofs.json`` with a byte count and sha256 that match. Anything else (a user's own roof-9.png, a
    file edited since, an entry with no hash, an unreadable listing) is not ours and is never deleted."""
    try:
        entries = json.loads((out_dir / "roofs.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    found = []
    for e in entries if isinstance(entries, list) else []:
        if not isinstance(e, dict):
            continue
        name, digest, size = e.get("file"), e.get("sha256"), e.get("bytes")
        if not (isinstance(name, str) and re.fullmatch(r"roof-\d+\.png", name)
                and isinstance(digest, str) and isinstance(size, int) and not isinstance(size, bool)):
            continue
        path = out_dir / name
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if len(data) == size and hashlib.sha256(data).hexdigest() == digest:
            found.append(path)
    return found


@_guarded
def roof(lay_path, *, level_id="roof", style="", model=None, loras=(), mode="control", denoise=None, seed=None,
         brief_path=None, personal=False, prepass=True, out_dir) -> int:
    """Paint the roof level, then cut each roof into its own transparent PNG plus roofs.json."""
    lay_path = Path(lay_path)
    out_dir = Path(out_dir)
    if out_dir.is_file():
        raise ArtError(f"--out-dir must be a folder, not a file: {out_dir}")
    lay = _load_layout(lay_path)
    level = next((lv for lv in lay.levels if lv.get("id") == level_id), None)
    if level is None:
        raise ArtError("no roof level: generate the building with --roof")
    if not roof_components(lay, level, explicit=True):   # `roof --level X` names the roof
        raise ArtError(f"level {level_id!r} has no roof cells to cut out")
    snapshot = lay_path.read_bytes()
    base = lay_path.resolve().parent
    work = Path(tempfile.mkdtemp(prefix="tmaps-roof-"))
    tmps, created = [], []
    ok = False
    try:
        # Paint into the work folder, then discard everything paint wrote to the layout: the roof's map, the cut-outs,
        # roofs.json and the layout are installed together below, so a failure at any point changes nothing.
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = paint_mod.paint(lay_path, level_id=level_id, style=style, model=model, loras=list(loras),
                                   mode=mode, denoise=denoise, seed=seed, out=work / "roof-map.png",
                                   brief_path=brief_path, personal=personal, prepass=prepass, roof_level=True)
        for line in buf.getvalue().splitlines():
            if not line.startswith("output "):
                print(line)
        if code != 0:
            return code  # paint printed why
        painted = _load_layout(lay_path)
        roof_paint = next((lv.get("paint") for lv in painted.levels if lv.get("id") == level_id), None)
        artcommon.write_bytes_atomic(lay_path, snapshot)
        lay = _load_layout(lay_path)
        level = next(lv for lv in lay.levels if lv.get("id") == level_id)
        with Image.open(work / "roof-map.png") as m:
            m.load()
            roofs = cut_roofs(lay, level, m)

        previous_roofs = _previous_roofs(out_dir)
        created = artcommon.make_dirs(out_dir)

        def stage(final: Path, writer):
            fd, t = tempfile.mkstemp(dir=out_dir, prefix=final.name + ".", suffix=".tmp")
            os.close(fd)
            tmps.append(t)
            writer(Path(t))
            pairs.append((t, final))

        pairs, listing, new_layers = [], [], []
        map_final = out_dir / "roof-map.png"
        stage(map_final, lambda t: shutil.copyfile(work / "roof-map.png", t))
        for i, rf in enumerate(roofs, 1):
            final = out_dir / f"roof-{i}.png"
            png = io.BytesIO()
            rf["image"].save(png, format="PNG")
            blob = png.getvalue()
            stage(final, lambda t, blob=blob: t.write_bytes(blob))
            listing.append({"file": final.name, "x": rf["x"], "y": rf["y"], "w": rf["w"], "h": rf["h"],
                            "cells": rf["cells"], "bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest()})
            new_layers.append({"kind": "roof", "path": artcommon.rel_to(final, base), "x": rf["x"], "y": rf["y"],
                               "w": rf["w"], "h": rf["h"], "level": level_id})

        def write_listing(t: Path):
            t.write_text(json.dumps(listing, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")

        stage(out_dir / "roofs.json", write_listing)

        level["map"] = artcommon.rel_to(map_final, base)
        meta = lay.data.get("meta")
        if not isinstance(meta, dict):
            meta = lay.data["meta"] = {}
        if roof_paint is not None:
            level["paint"] = copy.deepcopy(roof_paint)
            meta["paint_roof"] = copy.deepcopy(roof_paint)  # the ground's own meta.paint is untouched
        art = lay.data.get("art")
        if not isinstance(art, dict):
            art = lay.data["art"] = {"map": None, "layers": []}
        if level is lay.levels[0]:
            art["map"] = level["map"]
        root = out_dir.resolve()

        def under_out_dir(ly) -> bool:
            try:
                return (base / str(ly.get("path"))).resolve().is_relative_to(root)
            except (OSError, ValueError):
                return False

        layers = art.setdefault("layers", [])
        layers[:] = [ly for ly in layers if not (isinstance(ly, dict) and ly.get("kind") == "roof"
                                                 and under_out_dir(ly))] + new_layers
        keep = {Path(f) for _, f in pairs}
        stale = [q for q in previous_roofs if q not in keep]
        code = artcommon.commit_files(pairs, lay, lay_path, check=lambda: _guard_check(map_final), deletes=stale)
        if code:
            return code
        tmps.clear()
        ok = True
    except ArtError:
        raise
    except Exception as e:
        raise ArtError(f"roof failed, nothing was changed: {type(e).__name__}: {e}") from e
    finally:
        if not ok:
            try:
                if lay_path.read_bytes() != snapshot:
                    artcommon.write_bytes_atomic(lay_path, snapshot)
            except OSError:
                pass
        for t in tmps:
            try:
                os.unlink(t)
            except OSError:
                pass
        shutil.rmtree(work, ignore_errors=True)
        if not ok:
            artcommon.remove_dirs(created)
    for _, final in pairs:
        print(f"output {Path(final).resolve()}")
    return 0


# ---- anim ------------------------------------------------------------------------------------------

def _run_tool(cmd, timeout=None) -> subprocess.CompletedProcess:
    """Run ffmpeg (tests patch this). On timeout ``subprocess.run`` kills the process it started and raises
    ``subprocess.TimeoutExpired``."""
    return subprocess.run([str(c) for c in cmd], capture_output=True, encoding="utf-8", errors="replace",
                          timeout=timeout)


def find_ffmpeg() -> str | None:
    """ffmpeg that can write VP9 with alpha, or None. local-ai-art writes video with PyAV and ships no ffmpeg, so
    this is the profile's ``ffmpeg`` key, else the one on PATH; it must list libvpx-vp9."""
    try:
        prof = profile.load()
    except (OSError, ValueError):
        prof = {}
    found = prof.get("ffmpeg") or shutil.which("ffmpeg")
    if not found:
        return None
    try:
        res = _run_tool([found, "-hide_banner", "-encoders"])
    except OSError:
        return None
    return str(found) if res.returncode == 0 and "libvpx-vp9" in (res.stdout or "") else None


def _probe(ff: str, clip: Path):
    """((w, h), seconds) from ``ffmpeg -i``; (None, None) when it can't be read. Seconds is None if unlisted."""
    try:
        res = _run_tool([ff, "-hide_banner", "-i", clip], timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None, None
    text = (res.stderr or "") + (res.stdout or "")
    m = re.search(r"Video:.*?[ ,](\d{2,5})x(\d{2,5})[ ,\[]", text)
    d = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    secs = int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3)) if d else None
    return ((int(m.group(1)), int(m.group(2))) if m else None), secs


def apply_alpha_webm(ff: str, clip: Path, mask: Image.Image, dest: Path, work: Path) -> bool:
    """Write ``dest`` (WebM, VP9, yuva420p) from ``clip`` with ``mask`` as its alpha. False on any failure."""
    size, seconds = _probe(ff, clip)
    if size is None:
        return False
    timeout = min(600, 60 + 10 * (seconds if seconds is not None else 5.0))
    mask_png = work / "alpha.png"
    mask.resize(size, Image.LANCZOS).convert("L").save(mask_png)
    cmd = [ff, "-y", "-v", "error", "-i", clip, "-loop", "1", "-i", mask_png, "-filter_complex",
           "[1:v]format=gray[m];[0:v][m]alphamerge=shortest=1,format=yuva420p", "-an",
           "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-b:v", "0", "-crf", "30", "-auto-alt-ref", "0", dest]
    try:
        res = _run_tool(cmd, timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            Path(dest).unlink()
        except OSError:
            pass
        raise ArtError(f"ffmpeg timed out after {timeout:.0f} s making the alpha WebM; nothing was changed "
                       f"(the animation is not kept: run anim again, or use an .mp4 --out for the mask-file form)") from None
    except OSError:
        return False
    return res.returncode == 0 and Path(dest).is_file() and Path(dest).stat().st_size > 0


def _material_mask(lay, level, material: str) -> np.ndarray:
    """A boolean map-sized mask of the material. water = water + deep-water cells, lava = lava cells (both must be
    on the level); fog = every non-void cell; torch = discs around the level's lights. Raises ArtError when empty."""
    grid = lay.grid
    w, h = grid.size_px
    img = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(img)
    chars = lay.chars()
    if material == "torch":
        for lt in level.get("lights", []):
            x, y, r = lt["x"], lt["y"], lt["radius_px"]
            d.ellipse((x - r, y - r, x + r, y + r), fill=255)
        what = "has no lights"
    else:
        ids = MATERIAL_IDS.get(material)
        for r, row in enumerate(level.get("cells", [])):
            for c, ch in enumerate(row):
                mat = chars.get(ch)
                if (ids and mat in ids) or (not ids and mat not in (None, "void")):
                    d.polygon(grid.polygon(c, r), fill=255)
        what = f"has no {material} cells" if ids else "has no cells to fog"
    mask = np.asarray(img) > 0
    if not mask.any():
        raise ArtError(f"level {level['id']!r} {what}: the {material} material is not present on it")
    return mask


def pick_tile(mask: np.ndarray, side: int) -> tuple[int, int]:
    """Top-left of the ``side`` x ``side`` window with the most mask pixels inside the LARGEST connected area."""
    from scipy import ndimage

    labels, n = ndimage.label(mask)
    sizes = ndimage.sum(mask, labels, index=range(1, n + 1))
    comp = labels == (int(np.argmax(sizes)) + 1)
    h, w = comp.shape
    f = max(1, side // 32)
    bh, bw = h // f, w // f
    blocks = comp[:bh * f, :bw * f].reshape(bh, f, bw, f).sum(axis=(1, 3), dtype=np.int64)
    integral = np.zeros((bh + 1, bw + 1), dtype=np.int64)
    integral[1:, 1:] = blocks.cumsum(0).cumsum(1)
    win = max(1, side // f)
    wh, ww = min(win, bh), min(win, bw)
    sums = (integral[wh:, ww:] - integral[:-wh, ww:] - integral[wh:, :-ww] + integral[:-wh, :-ww])
    by, bx = np.unravel_index(int(np.argmax(sums)), sums.shape)
    return int(min(bx * f, w - side)), int(min(by * f, h - side))


def _video_group_missing() -> bool:
    """True when ``status`` says no video model is installed (a cheap, GPU-free question)."""
    res = engine.run(["status"], quiet=True)
    m = re.search(r"video models:\s*(.*)", res.stdout or "")
    return bool(m) and m.group(1).strip().lower() in ("none", "")


def _painted_map_path(lay_path, lay, level):
    rec = layout_mod.art_record(lay, level)
    if not rec:
        return None
    map_file = Path(rec)
    return map_file if map_file.is_absolute() else Path(lay_path).resolve().parent / map_file


def anim(lay_path, *, material, out, level_id=None, seed=None) -> int:
    """Animate a tile of a painted level in one material, masked to that material's cells.

    A painted map that is a render of the user's own STL is refused first (rule 7.6), whether or not local-ai-art
    is installed; every other problem is reported by ``_anim`` as before."""
    try:
        lay = _load_layout(lay_path)
        map_file = _painted_map_path(lay_path, lay, guides.find_level(lay, level_id))
    except (ArtError, guides.UnknownLevel):
        map_file = None                      # _anim reports it, in its usual order
    if map_file is not None and sidecar.refuse_if_user_stl(map_file):
        return 1
    return _anim(lay_path, material=material, out=out, level_id=level_id, seed=seed)


@_guarded
def _anim(lay_path, *, material, out, level_id=None, seed=None) -> int:
    if material not in MOTION:
        raise ArtError(f"--material must be one of {', '.join(MOTION)}, got {material!r}")
    lay_path = Path(lay_path)
    out = Path(out)
    if out.is_dir():
        raise ArtError(f"--out must be a file such as LAYER.webm, not a folder: {out}")
    lay = _load_layout(lay_path)
    try:
        level = guides.find_level(lay, level_id)
    except guides.UnknownLevel as e:
        raise ArtError(str(e)) from None
    rec = layout_mod.art_record(lay, level)
    if not rec:
        raise ArtError(f"no painted map for level {level['id']}: run paint first")
    map_file = Path(rec)
    if not map_file.is_absolute():
        map_file = lay_path.resolve().parent / map_file
    if sidecar.is_user_stl(map_file):   # rule 7.6: the tile is cut from this image and sent to the video model
        raise ArtError(sidecar.REFUSAL)
    mask = _material_mask(lay, level, material)
    W, H = lay.grid.size_px
    try:
        with Image.open(map_file) as m:
            m.load()
            painted = m.convert("RGB")
    except OSError as e:
        raise ArtError(f"cannot read the painted map {map_file}: {e}") from None
    if painted.size != (W, H):
        raise ArtError(f"the painted map is {painted.size[0]}x{painted.size[1]} but the layout is {W}x{H}: paint again")
    side = min(TILE_PX, W, H)
    x0, y0 = pick_tile(mask, side)

    try:
        if _video_group_missing():
            raise ArtError(VIDEO_MISSING, 2)
    except SystemExit as e:
        raise ArtError("", int(e.code or 2)) from None

    work = Path(tempfile.mkdtemp(prefix="tmaps-anim-"))
    tmps, created = [], []
    try:
        tile = work / "tile.png"
        painted.crop((x0, y0, x0 + side, y0 + side)).save(tile)
        tile_mask = Image.fromarray((mask[y0:y0 + side, x0:x0 + side] * 255).astype(np.uint8), "L")
        seed = artcommon.choose_seed(seed)
        print(f"seed {seed}")
        args = ["animate", "--image", tile, "--prompt", MOTION[material], "--loop", "--seed", seed,
                "--model", VIDEO_MODEL, "--out", work, "--name", "layer"]
        res = _run(args)
        if res.code != 0:
            if res.code == 1 and re.search(r"not installed here|no video models", (res.stdout or "") + (res.stderr or "")):
                raise ArtError(VIDEO_MISSING, 2)
            raise ArtError("", res.code)
        clip = _last_output(res, "animate")

        want_webm = out.suffix.lower() == ".webm"
        ff = find_ffmpeg() if want_webm else None
        layer = {"kind": "anim", "x": x0, "y": y0, "w": side, "h": side, "material": material,
                 "level": level["id"], "model": VIDEO_MODEL}
        base = lay_path.resolve().parent
        pairs = []

        def stage(final: Path, writer):
            created.extend(artcommon.make_dirs(out.parent))
            fd, t = tempfile.mkstemp(dir=out.parent, prefix=final.name + ".", suffix=".tmp")
            os.close(fd)
            tmps.append(t)
            writer(Path(t))
            pairs.append((t, final))

        final_clip = out
        done = False
        if ff:
            webm = work / "masked.webm"
            if apply_alpha_webm(ff, clip, tile_mask, webm, work):
                stage(out, lambda t: shutil.copyfile(webm, t))
                note = "the clip is WebM (VP9) with the material mask as its alpha"
                done = True
            else:
                print("note: ffmpeg could not write the alpha WebM; falling back to the unmasked clip plus a mask")
        if not done:
            final_clip = out.with_suffix(".mp4")
            mask_final = out.with_suffix("").with_name(out.stem + ".mask.png")
            stage(final_clip, lambda t: shutil.copyfile(clip, t))
            stage(mask_final, lambda t: tile_mask.save(t, format="PNG"))
            layer["mask"] = artcommon.rel_to(mask_final, base)
            why = ("this is not a .webm --out" if not want_webm
                   else "no ffmpeg with VP9 alpha (libvpx-vp9, yuva420p) was found")
            note = (f"{why}: wrote the unmasked MP4 clip and {mask_final.name} (white = {material}); "
                    "many VTTs cannot play alpha WebM anyway")
        layer["path"] = artcommon.rel_to(final_clip, base)
        art = lay.data.get("art")
        if not isinstance(art, dict):
            art = lay.data["art"] = {"map": None, "layers": []}
        layers = art.setdefault("layers", [])
        stem = Path(layer["path"]).with_suffix("")
        layers[:] = [ly for ly in layers if not (isinstance(ly, dict) and ly.get("kind") == "anim"
                                                 and ly.get("material") == material
                                                 and Path(str(ly.get("path"))).with_suffix("") == stem)] + [layer]
        artcommon.commit_files(pairs, lay, lay_path)
        tmps.clear()
        created.clear()
        print(f"note: {note}")
        print(f"output {final_clip.resolve()}")
        if "mask" in layer:
            print(f"output {pairs[1][1].resolve()}")
        return 0
    finally:
        for t in tmps:
            try:
                os.unlink(t)
            except OSError:
                pass
        shutil.rmtree(work, ignore_errors=True)
        artcommon.remove_dirs(created)

"""Guide images (the ControlNet inputs for painting a map) and the layout preview diagram.

`render_guides` writes five images for one level, each exactly `grid.size_px`:

  seg.png       flat `seg_color` per cell (ADE20K palette, see references/painting.md); void is black.
  colour.png    each material's `guide_color` plus light value noise (about +-6 % luminance), then the walls drawn
                over it (wall and secret in the wall-mass colour, doors brown, windows light) so interior walls start
                as visible strokes. A wall with floor on both sides is drawn INTERIOR_WALL_SCALE (3) times as wide.
                A roof level draws no walls here.
  lines.png     white on black: walls white, doors grey 160, secret doors grey 96, windows grey 200
                (thinner), terrain walls grey 128 (half width). Open doors still draw. A wall or secret door with
                floor on both sides is INTERIOR_WALL_SCALE times as wide, as in colour.png.
  depth.png     8-bit height: -5 ft..+15 ft maps linearly to 0..255, then a light blur. Void is black.
  wallmask.png  mode L, 255 on wall/door/secret/window at the lines width, 0 elsewhere.

On a roof level lines.png and wallmask.png hold only the outline of the roof footprint (the edges between a roof cell
and void or the map border), never interior walls, doors or windows.

Everything is rasterised with ImageDraw (one polygon per cell) and numpy lookups: no per-pixel Python
loops, no anti-aliasing. Pixel i covers [i, i+1) and Pillow's polygon fill uses that same convention (pixel i is
filled when i + 0.5 is inside), so polygons take pixel-space points as they are; only ellipses and 1 px lines, which
Pillow centres on integer coordinates, are shifted by -0.5.
"""
from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import layout as layout_mod, walls as walls_mod

NOISE_AMPLITUDE = 0.06      # +-6 % luminance
DEPTH_MIN_FT, DEPTH_MAX_FT = -5.0, 15.0
STEP_FT = 5.0               # one `heights` digit step
PREVIEW_MAX_PX = 2048
HW_TRIM = 0.5              # Pillow fills polygon edges too, so shrink the half width a little
PNG_LEVEL = 1               # speed: the guides are huge and mostly flat

GREY = {"door": 160, "secret": 96, "window": 200, "terrain": 128}
MASK_KINDS = ("wall", "door", "secret", "window")
INTERIOR_WALL_SCALE = 3          # stroke width (x line_width) of a wall with floor on both sides, in colour and lines
DOOR_PLATE = (110, 80, 50)       # a door in the colour plate when no material gives it a colour
WINDOW_PLATE = (200, 200, 190)


class UnknownLevel(KeyError):
    """The level id is not in the layout. ``known`` lists the ids that are."""

    def __init__(self, level_id, known):
        self.level_id = level_id
        self.known = list(known)
        super().__init__(level_id)

    def __str__(self) -> str:
        return f"unknown level {self.level_id!r}; known levels: {', '.join(self.known)}"


# ---- small helpers ----------------------------------------------------------------------------

def _hex_rgb(text: str) -> tuple[int, int, int]:
    return int(text[1:3], 16), int(text[3:5], 16), int(text[5:7], 16)


def find_level(lay, level_id=None) -> dict:
    """The level dict for `level_id` (the first level when None)."""
    levels = lay.levels
    if level_id is None:
        return levels[0]
    for lv in levels:
        if lv["id"] == level_id:
            return lv
    raise UnknownLevel(level_id, [lv["id"] for lv in levels])


def line_width(px: int) -> int:
    return max(1, round(3 * px / 70))


def _pt(p) -> tuple[float, float]:
    return float(p[0]), float(p[1])


def _stable_seed(name: str, level_id: str) -> int:
    digest = hashlib.sha256(f"{name}\x1f{level_id}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def _cell_array(lay, level, mat_index: dict) -> np.ndarray:
    """(rows, cols) uint8 of material indices."""
    chars = lay.chars()
    return np.array([[mat_index[chars[ch]] for ch in row] for row in level["cells"]], dtype=np.uint8)


def _heights_array(level, grid) -> np.ndarray:
    rows = level.get("heights")
    if not rows:
        return np.zeros((grid.rows, grid.cols), dtype=np.float64)
    return np.array([[int(ch) for ch in row] for row in rows], dtype=np.float64)


def _cell_polys(grid) -> list:
    return [(c, r, [_pt(p) for p in grid.polygon(c, r)]) for c, r in grid.cells()]


def _draw_cells(size, polys, values: np.ndarray, bg: int) -> Image.Image:
    """Mode-L image: `bg` as background (pixels no cell owns, such as hex notches), then one polygon per cell."""
    img = Image.new("L", size, bg)
    d = ImageDraw.Draw(img)
    for c, r, poly in polys:
        v = int(values[r, c])
        if v != bg:
            d.polygon(poly, fill=v, outline=v)   # outline=fill closes any seam between neighbours
    return img


def _save(img: Image.Image, path: Path) -> None:
    img.save(path, format="PNG", compress_level=PNG_LEVEL)


def _noise_field(size, step: int, seed: int) -> Image.Image:
    """Mode-L value noise: a coarse random lattice upsampled bilinearly (0..255, 128 = neutral)."""
    w, h = size
    rng = np.random.default_rng(seed)
    lat = rng.integers(0, 256, size=(h // step + 2, w // step + 2), dtype=np.uint8)
    return Image.fromarray(lat, "L").resize((w, h), Image.BILINEAR)


def roof_cells(lay, level, explicit: bool = False) -> set:
    """The (col, row) cells of a level that count as roof: those of ``roof`` material. A level whose id is ``roof``
    in a layout whose legend has no ``roof`` material counts every non-void cell instead (the same rule
    ``assets.roof_components`` uses to cut the roofs out, so painting and cutting agree). ``explicit`` is the user
    naming the level as the roof (``roof --level X``): that level is the roof whatever its id or legend, so every
    non-void cell counts."""
    chars = lay.chars()
    fallback = explicit or (level.get("id") == "roof" and "roof" not in lay.legend)
    out = set()
    for r, row in enumerate(level.get("cells", [])):
        for c, ch in enumerate(row):
            mat = chars.get(ch)
            if mat == "roof" or (fallback and mat not in (None, "void")):
                out.add((c, r))
    return out


def is_roof_level(lay, level, explicit: bool = False) -> bool:
    """True when every non-void cell of the level is roof (see ``roof_cells``) and there is at least one."""
    chars = lay.chars()
    cells = roof_cells(lay, level, explicit)
    if not cells:
        return False
    return all(chars.get(ch) in (None, "void") or (c, r) in cells
               for r, row in enumerate(level.get("cells", [])) for c, ch in enumerate(row))


def level_walls(lay, level, explicit: bool = False) -> list:
    """The walls the guides draw for a level. A roof level draws only the outline of its footprint (the edges
    between a roof cell and void or the map border), never interior walls."""
    if not is_roof_level(lay, level, explicit):
        return level.get("walls", [])
    cells = roof_cells(lay, level, explicit)
    ids = np.array([[0 if (c, r) in cells else -1 for c in range(len(row))] for r, row in enumerate(level["cells"])])
    return walls_mod.walls_between(lay.grid, ids)


# ---- walls ------------------------------------------------------------------------------------

def stroke(d: ImageDraw.ImageDraw, a, b, fill, width: float) -> None:
    """Draw a segment (already in Pillow coordinates) as an explicit polygon centred on the true line.

    The endpoints are put in a canonical order first, so a wall looks the same whichever way it was written;
    round end joins close the corners where hex edges meet. A width of 1 or less falls back to a plain line,
    because a polygon that thin can skip pixels.
    """
    a, b = sorted((tuple(a), tuple(b)))
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    if length == 0:
        return
    if width <= 1:
        d.line([(a[0] - 0.5, a[1] - 0.5), (b[0] - 0.5, b[1] - 0.5)], fill=fill, width=1)
        return
    hw = max(width / 2 - HW_TRIM, 0.01)   # Pillow fills polygon edges too
    nx, ny = -dy / length * hw, dx / length * hw
    d.polygon([(a[0] + nx, a[1] + ny), (b[0] + nx, b[1] + ny), (b[0] - nx, b[1] - ny), (a[0] - nx, a[1] - ny)],
              fill=fill)
    rad = width / 2 - 0.5
    if rad > 0:
        for x, y in (a, b):
            x, y = x - 0.5, y - 0.5
            d.ellipse([x - rad, y - rad, x + rad, y + rad], fill=fill)


def _lit_spans(wl, idx: np.ndarray, void_i: int | None, px: int, solid=frozenset()) -> list:
    """The parts of a wall that have a lit (non-void) cell on both sides, as ``[(a, b), ...]`` in Pillow coordinates.
    ``solid`` holds material indices that count as unlit too: with the solid materials (wall-mass, roof) it gives
    the interior spans, a wall with floor on both sides, which only exists as a stroke (see INTERIOR_WALL_SCALE).

    A side is void when the cell there is void or no cell owns the point (a hex notch, or past the map edge). Such a
    wall already has the plate's own step (void is near black) to paint against. A wall can be a merged run that faces
    void along part of its length and a room along the rest, so it is sampled every px/8 and cut where that changes.
    """
    a, b = _pt(wl["a"]), _pt(wl["b"])
    length = math.hypot(b[0] - a[0], b[1] - a[1])
    if length == 0:
        return []
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    nx, ny = -uy, ux
    off = max(3.0, 0.1 * px)   # inside the neighbouring cell, nowhere near a corner
    h, w = idx.shape
    n = max(1, math.ceil(length / max(1.0, px / 8)))
    step = length / n

    def lit(x, y):
        x, y = int(round(x)), int(round(y))
        if not (0 <= x < w and 0 <= y < h):
            return False
        v = int(idx[y, x])
        return v != void_i and v not in solid

    keep = []
    for k in range(n):
        t = (k + 0.5) * step
        x, y = a[0] + ux * t, a[1] + uy * t
        keep.append(lit(x + nx * off, y + ny * off) and lit(x - nx * off, y - ny * off))
    spans, k = [], 0
    while k < n:
        if not keep[k]:
            k += 1
            continue
        j = k
        while j < n and keep[j]:
            j += 1
        spans.append(((a[0] + ux * k * step, a[1] + uy * k * step), (a[0] + ux * j * step, a[1] + uy * j * step)))
        k = j
    return spans


def _draw_plate_walls(d: ImageDraw.ImageDraw, walls, px: int, wall_rgb, spans=None, interior=None) -> None:
    """Walls into the colour plate: wall and secret in the dark wall-mass colour, doors brown, windows light.

    ``spans`` maps a wall to the parts of it to stroke for wall and secret (the caller passes `_lit_spans`: a dark
    stroke between near-black void and a lit cell merges with the void, and the paint then draws a rim 16-24 px wide
    inside the line, which moves the painted edge off the wall, as measured on a hex outdoor map: check 4.8 -> 1.3).
    ``interior`` maps a wall to its spans with floor on both sides; those are stroked again INTERIOR_WALL_SCALE times
    as wide, so a wall between two rooms survives the paint (at the plain width the model turned it into a plank seam).
    """
    w = line_width(px)
    thin = max(1, round(w * 2 / 3))
    mats = layout_mod.materials()
    door_rgb = _hex_rgb(mats["door"]["guide_color"]) if "door" in mats else DOOR_PLATE
    for kind, rgb, width in (("window", WINDOW_PLATE, thin), ("wall", wall_rgb, w), ("secret", wall_rgb, w),
                             ("door", door_rgb, w)):
        for wl in walls:
            if wl["kind"] != kind:
                continue
            if spans is not None and kind in ("wall", "secret"):
                for pa, pb in spans(wl):
                    stroke(d, pa, pb, rgb, width)
            else:
                stroke(d, _pt(wl["a"]), _pt(wl["b"]), rgb, width)
            if interior is not None and kind in ("wall", "secret"):
                for pa, pb in interior(wl):
                    stroke(d, pa, pb, rgb, width * INTERIOR_WALL_SCALE)


def _draw_walls(d: ImageDraw.ImageDraw, walls, px: int, only=None, mask: bool = False, interior=None) -> None:
    """Draw level walls as lines. Order: terrain, windows, walls, secret, doors (later wins at joints). ``interior``
    (lines only, never the mask) maps a wall to its spans with floor on both sides, stroked INTERIOR_WALL_SCALE wide."""
    w = line_width(px)
    half = max(1, round(w / 2))
    thin = max(1, round(w * 2 / 3))
    for kind in ("terrain", "window", "wall", "secret", "door"):
        if only is not None and kind not in only:
            continue
        for wl in walls:
            if wl["kind"] != kind:
                continue
            if mask or kind == "wall":
                width, fill = w, 255
            elif kind == "terrain":
                width, fill = half, GREY[kind]
            elif kind == "window":
                width, fill = thin, GREY[kind]
            else:
                width, fill = w, GREY[kind]
            stroke(d, _pt(wl["a"]), _pt(wl["b"]), fill, width)
            if interior is not None and not mask and kind in ("wall", "secret"):
                for pa, pb in interior(wl):
                    stroke(d, pa, pb, fill, width * INTERIOR_WALL_SCALE)


def has_interior_walls(lay, level, explicit_roof: bool = False) -> bool:
    """True when some wall or secret door of the level has floor on both sides (not void, not a solid material such
    as wall-mass, not the map edge) along part of its length: a building level, whose walls exist only as strokes."""
    if is_roof_level(lay, level, explicit_roof):
        return False
    walls = [wl for wl in level_walls(lay, level, explicit_roof) if wl["kind"] in ("wall", "secret")]
    if not walls:
        return False
    mats = layout_mod.materials()
    ids = list(mats)
    mat_index = {m: i for i, m in enumerate(ids)}
    void_i = mat_index.get("void")
    cells = _cell_array(lay, level, mat_index)
    idx = np.asarray(_draw_cells(lay.grid.size_px, _cell_polys(lay.grid), cells, void_i if void_i is not None else 0))
    solid = frozenset(i for i, m in enumerate(ids) if mats[m].get("solid"))
    return any(_lit_spans(wl, idx, void_i, lay.grid.px, solid) for wl in walls)


# ---- render_guides ----------------------------------------------------------------------------

def render_guides(lay, level_id, out_dir, roof: bool = False) -> dict:
    """Write the five guide images for one level; returns ``{name: path}``. ``roof`` says the caller named the level
    as the roof (see ``roof_cells``)."""
    level = find_level(lay, level_id)
    level_id = level["id"]
    grid = lay.grid
    size = grid.size_px
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    mats = layout_mod.materials()
    ids = list(mats)
    mat_index = {m: i for i, m in enumerate(ids)}
    void_i = mat_index.get("void")
    cells = _cell_array(lay, level, mat_index)
    polys = _cell_polys(grid)
    idx_img = _draw_cells(size, polys, cells, void_i if void_i is not None else 0)
    paths: dict = {}

    # seg: flat colours through a lookup table (so no pixel can fall outside the palette)
    seg_pal = np.array([_hex_rgb(mats[m]["seg_color"]) for m in ids], dtype=np.uint8)
    seg = Image.fromarray(seg_pal[np.asarray(idx_img)], "RGB")
    paths["seg"] = out / "seg.png"
    _save(seg, paths["seg"])
    del seg

    # colour: guide colours, with value noise in row bands to keep memory down
    col_pal = np.array([_hex_rgb(mats[m]["guide_color"]) for m in ids], dtype=np.uint8)
    if void_i is not None:
        col_pal[void_i] = 0
    noise = _noise_field(size, max(8, grid.px), _stable_seed(lay.name, level_id))
    idx = np.asarray(idx_img)
    nz = np.asarray(noise)
    colour = np.empty(idx.shape + (3,), dtype=np.uint8)
    band = 512
    for y0 in range(0, idx.shape[0], band):
        base = col_pal[idx[y0:y0 + band]].astype(np.float32)
        gain = 1.0 + NOISE_AMPLITUDE * (nz[y0:y0 + band].astype(np.float32) / 127.5 - 1.0)
        colour[y0:y0 + band] = np.clip(base * gain[..., None] + 0.5, 0, 255).astype(np.uint8)
    walls = level_walls(lay, level, roof)
    plate = Image.fromarray(colour, "RGB")
    idx_px = np.asarray(idx_img)
    solid = frozenset(i for i, m in enumerate(ids) if mats[m].get("solid"))

    def interior(wl):
        return _lit_spans(wl, idx_px, void_i, grid.px, solid)
    if not is_roof_level(lay, level, roof):   # a roof's outline stays out of the plate, so its cut-outs get no dark rim
        _draw_plate_walls(ImageDraw.Draw(plate), walls, grid.px, _hex_rgb(mats["wall-mass"]["guide_color"]),
                          spans=lambda wl: _lit_spans(wl, idx_px, void_i, grid.px), interior=interior)
    paths["colour"] = out / "colour.png"
    _save(plate, paths["colour"])
    del colour, plate, noise, nz, idx

    # lines
    lines = Image.new("L", size, 0)
    _draw_walls(ImageDraw.Draw(lines), walls, grid.px, interior=interior)
    paths["lines"] = out / "lines.png"
    _save(lines, paths["lines"])
    del lines

    # depth
    ft = np.array([mats[m]["height"] for m in ids], dtype=np.float64)[cells] + STEP_FT * _heights_array(level, grid)
    depth_cells = np.rint(np.clip((ft - DEPTH_MIN_FT) / (DEPTH_MAX_FT - DEPTH_MIN_FT), 0, 1) * 255).astype(np.uint8)
    if void_i is not None:
        depth_cells[cells == void_i] = 0
    depth = _draw_cells(size, polys, depth_cells, 0).filter(ImageFilter.GaussianBlur(max(1.0, grid.px / 16)))
    paths["depth"] = out / "depth.png"
    _save(depth, paths["depth"])
    del depth

    # wall mask
    mask = Image.new("L", size, 0)
    _draw_walls(ImageDraw.Draw(mask), walls, grid.px, only=MASK_KINDS, mask=True)
    paths["wallmask"] = out / "wallmask.png"
    _save(mask, paths["wallmask"])
    return paths


# ---- preview ----------------------------------------------------------------------------------

BG = (236, 232, 222)
GRID_LINE = (150, 146, 138)
OUTLINE = (30, 20, 10)
PREVIEW_WALL = {"wall": (0, 0, 0), "door": (255, 140, 0), "window": (135, 200, 235),
                "secret": (160, 64, 192), "terrain": (60, 150, 60)}
SEGOE = Path(os.environ.get("WINDIR", "")) / "Fonts" / "segoeui.ttf"   # used when present (accents, CJK-free Latin); never shipped


def preview_scale(size) -> float:
    return min(1.0, PREVIEW_MAX_PX / max(size))


def preview_size(lay) -> tuple[int, int]:
    w, h = lay.grid.size_px
    s = preview_scale((w, h))
    return max(1, round(w * s)), max(1, round(h * s))


def _font(size: int):
    try:
        if SEGOE.is_file():
            return ImageFont.truetype(str(SEGOE), size)
    except Exception:
        pass
    try:
        return ImageFont.load_default(size=size)
    except Exception:  # an older Pillow, or no FreeType: the plain bitmap font
        return ImageFont.load_default()


def _fit(d, text: str, font, max_w: float) -> str:
    """`text` cut with an ellipsis so it is at most `max_w` pixels wide (at least one character stays)."""
    if d.textlength(text, font=font) <= max_w:
        return text
    for n in range(len(text) - 1, 0, -1):
        cand = text[:n].rstrip() + "…"
        if d.textlength(cand, font=font) <= max_w:
            return cand
    return text[:1]


def _dashed(d, a, b, fill, width, dash=10.0, gap=7.0) -> None:
    length = math.hypot(b[0] - a[0], b[1] - a[1])
    if length == 0:
        return
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    t = 0.0
    while t < length:
        e = min(t + dash, length)
        stroke(d, (a[0] + ux * t, a[1] + uy * t), (a[0] + ux * e, a[1] + uy * e), fill, width)
        t = e + gap


def render_preview(lay, level_id, out) -> Path:
    """A readable diagram of one level: materials, grid, walls, doors, lights and prop boxes."""
    level = find_level(lay, level_id)
    grid = lay.grid
    full = grid.size_px
    s = preview_scale(full)
    w, h = preview_size(lay)
    mats = layout_mod.materials()
    chars = lay.chars()

    def sc(p):
        return float(p[0]) * s, float(p[1]) * s

    img = Image.new("RGBA", (w, h), BG + (255,))
    d = ImageDraw.Draw(img)
    for c, r in grid.cells():
        mid = chars[level["cells"][r][c]]
        if mid == "void":
            continue
        poly = [sc(p) for p in grid.polygon(c, r)]
        d.polygon(poly, fill=_hex_rgb(mats[mid]["guide_color"]) + (255,), outline=GRID_LINE + (255,))

    wall_w = max(2, round(line_width(grid.px) * s * 1.5))
    walls = level.get("walls", [])
    for kind in ("terrain", "window", "wall", "secret", "door"):
        for wl in walls:
            if wl["kind"] != kind:
                continue
            a, b = sc(wl["a"]), sc(wl["b"])
            col = PREVIEW_WALL[kind] + (255,)
            width = max(2, wall_w // 2) if wl.get("open") else wall_w
            if kind == "terrain":
                stroke(d, a, b, col, max(2, wall_w // 2))
            elif kind == "secret":
                dash, gap = max(5.0, 12 * s + 4), max(4.0, 8 * s + 3)
                _dashed(d, a, b, col, width + 1, dash, gap)
            elif kind == "door":
                stroke(d, a, b, OUTLINE + (255,), width + 4)
                stroke(d, a, b, col, width + 1)
            else:
                stroke(d, a, b, col, width)

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    for lt in level.get("lights", []):
        x, y = sc((lt["x"], lt["y"]))
        rad = lt["radius_px"] * s
        rgb = _hex_rgb(lt.get("color", "#ffd84a"))
        od.ellipse([x - rad, y - rad, x + rad, y + rad], outline=rgb + (190,), width=2)
    img = Image.alpha_composite(img, overlay)
    d = ImageDraw.Draw(img)
    for lt in level.get("lights", []):
        x, y = sc((lt["x"], lt["y"]))
        r = max(3.0, 12 * s)
        d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 214, 0, 255), outline=(120, 90, 0, 255))

    label_font = _font(12)
    for pr in level.get("props", []):
        cx, cy = pr["x"] + pr["w"] / 2, pr["y"] + pr["h"] / 2
        a = math.radians(pr.get("rot_deg", 0))
        ca, sa = math.cos(a), math.sin(a)
        corners = []
        for dx, dy in ((-pr["w"] / 2, -pr["h"] / 2), (pr["w"] / 2, -pr["h"] / 2),
                       (pr["w"] / 2, pr["h"] / 2), (-pr["w"] / 2, pr["h"] / 2)):
            corners.append(sc((cx + dx * ca - dy * sa, cy + dx * sa + dy * ca)))
        d.polygon(corners, fill=(255, 255, 255, 235), outline=(40, 40, 120, 255))
        d.line(corners + [corners[0]], fill=(40, 40, 120, 255), width=2)
        text = _fit(d, str(pr.get("label") or pr.get("kind") or pr.get("id", "")), label_font, pr["w"] * s)
        tw = d.textlength(text, font=label_font)
        mx, my = sc((cx, cy))
        mx = min(max(mx, tw / 2 + 1), w - tw / 2 - 1)
        d.text((mx, my), text, fill=(20, 20, 70, 255), font=label_font, anchor="mm")

    title = str(lay.name) if level["name"] == lay.name else f"{lay.name} - {level['name']}"
    title_font = _font(16)
    box = d.textbbox((8, 6), title, font=title_font)
    d.rectangle([box[0] - 4, box[1] - 3, box[2] + 4, box[3] + 3], fill=(255, 255, 255, 220))
    d.text((8, 6), title, fill=(0, 0, 0, 255), font=title_font)

    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out, format="PNG", compress_level=PNG_LEVEL)
    return out

"""Layout to 3D: floors, walls, stairs, props and roofs as a glTF scene (metres, Y up).

Coordinates: pixel (x, y) of the map becomes (x * m, elevation, y * m) with ``m = scale_m_per_cell / grid.px``; the
map's top-left corner is the origin and +Z points down the image. Every level is its own set of nodes whose
``translation`` holds the level's elevation, so a viewer can move or hide a level:

    ``level <id>``             the floor (one mesh, textured with the painted map, or vertex-coloured)
    ``level <id> walls``       wall boxes
    ``level <id> prop <id>``   one node per prop (GLB meshes keep their mesh name after the prop id)
    ``stairs <lower>-<upper>`` a stepped ramp between two levels that share a ``stairs`` region
    ``roof <id> [n]``          one textured quad per roof layer, ``wall_height_m`` above the level's floor

Floor UVs are pixel / size_px. glTF's UV origin is the top-left of the image with V pointing down, the same as image
rows, so V is ``y / height`` with no flip (the importers do the flip their own tools need).
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
import math
import struct
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import gltf
from . import layout as layout_mod
from .export import is_roof_source
from .gltf import Material, Mesh, Node, flat_shaded
from .guides import STEP_FT
from .walls import dedupe

FT_M = 0.3048
SILL_M = 0.9                 # window sill height
LIP_M = 0.5                  # terrain walls
PROP_HEIGHT_M = 0.9          # placeholder prop box
FLAT_LIFT_M = 0.02           # flat prop images float this far above the floor
STEP_RISE_M = 0.2            # target rise of one stair step
WALL_COLOR = (0.74, 0.74, 0.72, 1.0)
PLACEHOLDER_COLOR = (0.80, 0.60, 0.30, 1.0)
WALL_MATERIAL = "walls"
PLACEHOLDER_MATERIAL = "placeholder"
_GLB_EXT = ".glb"
_IMAGE_EXT = (".png", ".webp", ".jpg", ".jpeg")


class SceneError(ValueError):
    """Bad input for the scene (a missing or wrong-sized painted map)."""


@dataclass
class Scene:
    nodes: list = field(default_factory=list)
    materials: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    levels: list = field(default_factory=list)      # [{"id", "y_m", "art": "painted" | "guide", "nodes"}]
    m_per_px: float = 0.0                           # metres per map pixel
    cell_m: float = 0.0                             # metres per cell


# ---- small geometry helpers ----------------------------------------------------------------------

def _quads(corners, outward):
    """Two triangles per quad. ``corners`` is (K, 4, 3) in cyclic order, ``outward`` (K, 3) the side the face looks
    at; each quad is wound so its normal points that way. Returns (positions (K*4, 3), faces (K*2, 3))."""
    p = np.asarray(corners, dtype=np.float64).reshape(-1, 4, 3)
    k = len(p)
    if k == 0:
        return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64)
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    flip = (n * np.asarray(outward, dtype=np.float64).reshape(-1, 3)).sum(axis=1) < 0
    fwd = np.array([[0, 1, 2], [0, 2, 3]])
    rev = np.array([[0, 2, 1], [0, 3, 2]])
    faces = np.where(flip[:, None, None], rev, fwd) + (np.arange(k) * 4)[:, None, None]
    return p.reshape(-1, 3), faces.reshape(-1, 3)


def _box_parts(a, b, y0, y1, thick):
    """Boxes centred on the segment a-b (x, z in metres; ends not extended), ``thick`` wide, from y0 to y1.
    Returns (positions, faces) with 24 vertices and 12 triangles per box."""
    a = np.asarray(a, dtype=np.float64).reshape(-1, 2)
    b = np.asarray(b, dtype=np.float64).reshape(-1, 2)
    y0 = np.broadcast_to(np.asarray(y0, dtype=np.float64), (len(a),))
    y1 = np.broadcast_to(np.asarray(y1, dtype=np.float64), (len(a),))
    t = np.broadcast_to(np.asarray(thick, dtype=np.float64), (len(a),)) / 2
    d = b - a
    length = np.hypot(d[:, 0], d[:, 1])
    keep = length > 1e-9
    a, b, d, y0, y1, t, length = a[keep], b[keep], d[keep], y0[keep], y1[keep], t[keep], length[keep]
    n = len(a)
    if n == 0:
        return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64)
    d = d / length[:, None]
    nm = np.stack([-d[:, 1], d[:, 0]], axis=1) * t[:, None]
    al, ar, bl, br = a + nm, a - nm, b + nm, b - nm

    def pt(xz, y):
        return np.stack([xz[:, 0], y, xz[:, 1]], axis=1)

    zero = np.zeros(n)
    up = np.stack([zero, np.ones(n), zero], axis=1)
    d3 = np.stack([d[:, 0], zero, d[:, 1]], axis=1)
    n3 = np.stack([-d[:, 1], zero, d[:, 0]], axis=1)
    quads = [
        (np.stack([pt(al, y1), pt(bl, y1), pt(br, y1), pt(ar, y1)], axis=1), up),
        (np.stack([pt(al, y0), pt(ar, y0), pt(br, y0), pt(bl, y0)], axis=1), -up),
        (np.stack([pt(al, y0), pt(bl, y0), pt(bl, y1), pt(al, y1)], axis=1), n3),
        (np.stack([pt(ar, y0), pt(br, y0), pt(br, y1), pt(ar, y1)], axis=1), -n3),
        (np.stack([pt(bl, y0), pt(br, y0), pt(br, y1), pt(bl, y1)], axis=1), d3),
        (np.stack([pt(al, y0), pt(ar, y0), pt(ar, y1), pt(al, y1)], axis=1), -d3),
    ]
    corners = np.stack([q[0] for q in quads], axis=1).reshape(-1, 4, 3)       # (n * 6, 4, 3)
    outward = np.stack([q[1] for q in quads], axis=1).reshape(-1, 3)
    return _quads(corners, outward)


def _cat(parts):
    """Join (positions, faces) pairs, shifting each face table to its vertex offset."""
    pos, faces, off = [], [], 0
    for p, f in parts:
        if len(p):
            pos.append(p)
            faces.append(f + off)
            off += len(p)
    if not pos:
        return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64)
    return np.concatenate(pos), np.concatenate(faces)


def _box_mesh(a, b, y0, y1, thick, material) -> Mesh | None:
    pos, faces = _box_parts(a, b, y0, y1, thick)
    return flat_shaded(pos, faces, material=material) if len(pos) else None


# ---- images ---------------------------------------------------------------------------------------

@contextlib.contextmanager
def _no_pixel_cap():
    from PIL import Image

    old = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = None
    try:
        yield
    finally:
        Image.MAX_IMAGE_PIXELS = old


def _png_bytes(path, expect=None, notes=None) -> tuple[bytes, tuple[int, int]]:
    """The image as PNG bytes and its size. A PNG is read as it is (the GLB writer only decodes it when it is over
    the texture cap); another format is decoded and re-encoded.

    The header is checked before anything is decoded: an image over twice local-ai-art's 200 MP cap (400 MP) is
    refused, one between 200 and 400 MP adds a note to ``notes``, and one whose size is not ``expect`` is refused too (the painted map must be exactly the grid's size)."""
    from PIL import Image

    path = Path(path)
    with _no_pixel_cap():
        try:
            with Image.open(path) as im:
                size, fmt = im.size, im.format
                pixels = size[0] * size[1]
                if pixels > 2 * gltf.LOCAL_MAX_PIXELS:
                    raise SceneError(f"the image {path} is {size[0]}x{size[1]}, over the "
                                     f"{2 * gltf.LOCAL_MAX_PIXELS // 1_000_000} MP limit")
                if pixels > gltf.LOCAL_MAX_PIXELS and notes is not None:
                    notes.append(f"note: the image {path} is {size[0]}x{size[1]} ({pixels / 1e6:.0f} MP), over "
                                 f"{gltf.LOCAL_MAX_PIXELS // 1_000_000} MP: it is shrunk to the texture cap and "
                                 f"building the scene is slow; over {2 * gltf.LOCAL_MAX_PIXELS // 1_000_000} MP "
                                 "it is refused")
                if expect is not None and tuple(size) != tuple(expect):
                    raise SceneError(f"the painted map {path} is {size[0]}x{size[1]}, but the grid needs "
                                     f"{expect[0]}x{expect[1]}; run check and paint again")
                if fmt == "PNG":
                    return path.read_bytes(), size
                im.load()
                out = im.convert("RGBA" if ("A" in im.getbands() or "transparency" in im.info) else "RGB")
        except SceneError:
            raise
        except FileNotFoundError:
            raise SceneError(f"the image {path} does not exist") from None
        except (OSError, ValueError):
            raise SceneError(f"cannot read the image {path} (not a readable image)") from None
    buf = io.BytesIO()
    out.save(buf, format="PNG", compress_level=1)
    return buf.getvalue(), size


def _resolve(base_dir, rel) -> Path | None:
    if base_dir is None or not rel:
        return None
    p = Path(rel)
    return p if p.is_absolute() else Path(base_dir) / p


def _hex_rgba(text) -> tuple[int, int, int, int]:
    s = str(text).lstrip("#")
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), 255


# ---- levels ---------------------------------------------------------------------------------------

def level_y_m(lay, level, level_gap_m=3.2) -> float:
    """A level's floor in metres: ``elevation_ft`` x 0.3048, else its index x ``level_gap_m``."""
    ft = level.get("elevation_ft")
    if isinstance(ft, (int, float)) and not isinstance(ft, bool) and math.isfinite(ft):
        return ft * FT_M
    return lay.levels.index(level) * level_gap_m


def _heights(level, grid) -> np.ndarray:
    rows = level.get("heights")
    out = np.zeros((grid.rows, grid.cols), dtype=np.int64)
    if not rows:
        return out
    try:
        out = np.array([[int(ch) for ch in row] for row in rows], dtype=np.int64)
    except ValueError:
        return np.zeros((grid.rows, grid.cols), dtype=np.int64)
    return out if out.shape == (grid.rows, grid.cols) else np.zeros((grid.rows, grid.cols), dtype=np.int64)


def _floor_cells(lay, level, skip=frozenset()) -> dict:
    """{(c, r): material id} of every cell that has a floor: not solid, not void, not in ``skip``."""
    chars, mats = lay.chars(), layout_mod.materials()
    out = {}
    for r, row in enumerate(level["cells"]):
        for c, ch in enumerate(row):
            mid = chars.get(ch)
            m = mats.get(mid)
            if m is None or m.get("solid") or mid == "void" or (c, r) in skip:
                continue
            out[(c, r)] = mid
    return out


# ---- floors ---------------------------------------------------------------------------------------

def _floor_mesh(lay, level, mpp, skip, textured: bool):
    grid = lay.grid
    width, height = grid.size_px
    floor = _floor_cells(lay, level, skip)
    if not floor:
        return None
    steps = _heights(level, grid)
    keys = sorted(floor, key=lambda cr: (cr[1], cr[0]))
    polys = np.array([grid.polygon(c, r) for c, r in keys], dtype=np.float64)        # (N, n, 2) pixels
    n_cells, n = polys.shape[0], polys.shape[1]
    rise = np.array([steps[r, c] for c, r in keys], dtype=np.float64) * STEP_FT * FT_M
    mats = layout_mod.materials()
    rgba = np.array([_hex_rgba(mats[floor[k]]["guide_color"]) for k in keys], dtype=np.uint8)
    x, z = polys[..., 0], polys[..., 1]
    pos = np.stack([x * mpp, np.broadcast_to(rise[:, None], x.shape), z * mpp], axis=-1).reshape(-1, 3)
    uv = np.stack([x / width, z / height], axis=-1).reshape(-1, 2)
    col = np.repeat(rgba, n, axis=0)
    area = (x * np.roll(z, -1, axis=1) - np.roll(x, -1, axis=1) * z).sum(axis=1)       # >0: clockwise on screen
    k = np.arange(1, n - 1)
    zero = np.zeros_like(k)
    fwd = np.stack([zero, k, k + 1], axis=1)
    rev = np.stack([zero, k + 1, k], axis=1)
    faces = (np.where((area > 0)[:, None, None], rev, fwd) + (np.arange(n_cells) * n)[:, None, None]).reshape(-1, 3)

    # vertical faces where a raised cell stands above its neighbour (or above the level floor at the edge)
    rise_of = {k_: rise[i] for i, k_ in enumerate(keys)}
    quad_pts, quad_out, quad_uv, quad_col = [], [], [], []
    for i, (c, r) in enumerate(keys):
        top = rise[i]
        if top <= 1e-9:
            continue
        cx, cy = grid.center(c, r)
        for p, q, other in grid.edges(c, r):
            low = rise_of.get(other, 0.0) if other is not None else 0.0
            if top <= low + 1e-9:
                continue
            quad_pts.append([(p[0] * mpp, top, p[1] * mpp), (q[0] * mpp, top, q[1] * mpp),
                             (q[0] * mpp, low, q[1] * mpp), (p[0] * mpp, low, p[1] * mpp)])
            mx, my = (p[0] + q[0]) / 2 - cx, (p[1] + q[1]) / 2 - cy
            quad_out.append((mx, 0.0, my))
            quad_uv.append([(p[0] / width, p[1] / height), (q[0] / width, q[1] / height),
                            (q[0] / width, q[1] / height), (p[0] / width, p[1] / height)])
            quad_col.append(rgba[i])
    if quad_pts:
        qpos, qfaces = _quads(np.array(quad_pts), np.array(quad_out))
        pos = np.concatenate([pos, qpos])
        faces = np.concatenate([faces, qfaces + n_cells * n])
        uv = np.concatenate([uv, np.array(quad_uv, dtype=np.float64).reshape(-1, 2)])
        col = np.concatenate([col, np.repeat(np.array(quad_col, dtype=np.uint8), 4, axis=0)])
    return flat_shaded(pos, faces, material=f"floor {level['id']}", uvs=uv, colors=None if textured else col)


# ---- walls ----------------------------------------------------------------------------------------

def _wall_mesh(lay, level, mpp, wall_h, thick, door_h, edge_lip=False, cap=None):
    """Wall boxes. Each segment stands on the higher of the two cells beside it (a raised cell's base; a terrain lip
    stays on top of its step). With ``edge_lip`` a plain wall on the map's border is only a lip."""
    grid = lay.grid
    steps = _heights(level, grid)
    off = 1.0                                          # px either side of the segment's middle
    a, b, y0, y1 = [], [], [], []
    for w in dedupe(level.get("walls", [])):
        kind = w.get("kind", "wall")
        (ax, ay), (bx, by) = w["a"], w["b"]
        length = math.hypot(bx - ax, by - ay)
        nx, ny = -(by - ay) / length, (bx - ax) / length
        mx, my = (ax + bx) / 2, (ay + by) / 2
        sides = [grid.cell_at(mx + nx * off, my + ny * off), grid.cell_at(mx - nx * off, my - ny * off)]
        base = max([steps[r, c] for c, r in (s for s in sides if s is not None)], default=0) * STEP_FT * FT_M
        lintel = [(door_h, wall_h)] if wall_h > door_h + 1e-6 else []
        if kind == "door":
            spans = [] if w.get("open") else lintel
        elif kind == "window":
            spans = [(0.0, min(SILL_M, wall_h))] + lintel
        elif kind == "terrain" or (edge_lip and kind == "wall" and None in sides):
            spans = [(0.0, min(LIP_M, wall_h))]
        else:                                    # wall, secret (built as a wall)
            spans = [(0.0, wall_h)]
        for lo, hi in spans:
            lo_y, hi_y = base + lo, base + hi
            if cap is not None:                      # never through the floor of the level above
                lo_y, hi_y = min(lo_y, cap), min(hi_y, cap)
                if hi_y - lo_y <= 1e-9:
                    continue
            y0.append(lo_y)
            y1.append(hi_y)
            a.append((ax * mpp, ay * mpp))
            b.append((bx * mpp, by * mpp))
    if not a:
        return None
    return _box_mesh(np.array(a), np.array(b), np.array(y0), np.array(y1), thick, WALL_MATERIAL)


# ---- stairs ---------------------------------------------------------------------------------------

def _stair_regions(level) -> list[frozenset]:
    out = []
    for reg in level.get("regions", []) or []:
        if isinstance(reg, dict) and str(reg.get("name", "")).strip().lower().startswith("stairs"):
            cells = frozenset((int(c), int(r)) for c, r in reg.get("cells", []))
            if cells:
                out.append(cells)
    return out


def _stair_pairs(lay, ordered: list, notes: list) -> list[tuple]:
    """[(lower level, upper level, cells)] for every ``stairs`` region repeated on two adjacent included levels.
    A region that no adjacent level repeats exactly gets a note (and builds nothing)."""
    out, matched = [], set()
    for lo, hi in zip(ordered, ordered[1:]):
        upper = set(_stair_regions(hi))
        for cells in _stair_regions(lo):
            if cells in upper:
                out.append((lo, hi, cells))
                matched |= {(lo["id"], cells), (hi["id"], cells)}
    if len(ordered) > 1:
        for lv in ordered:
            for cells in _stair_regions(lv):
                if (lv["id"], cells) not in matched:
                    notes.append(f"note: level {lv['id']} has a stairs region of {len(cells)} cell(s) that no "
                                 "adjacent level repeats exactly; no stairs built there")
    return out


def _clip_half(pts, axis, value, sign):
    """Sutherland-Hodgman against the half-plane ``sign * (p[axis] - value) >= 0``."""
    out = []
    for i, p in enumerate(pts):
        q = pts[(i + 1) % len(pts)]
        dp, dq = sign * (p[axis] - value), sign * (q[axis] - value)
        if dp >= 0:
            out.append(p)
        if (dp > 0 > dq) or (dp < 0 < dq):
            t = dp / (dp - dq)
            out.append((p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])))
    return out


def _fan_up(xz, y):
    """A convex polygon (x, z metres) as a triangle fan facing up."""
    xz = np.asarray(xz, dtype=np.float64)
    n = len(xz)
    pos = np.stack([xz[:, 0], np.full(n, y), xz[:, 1]], axis=1)
    area = (xz[:, 0] * np.roll(xz[:, 1], -1) - np.roll(xz[:, 0], -1) * xz[:, 1]).sum()
    k = np.arange(1, n - 1)
    zero = np.zeros_like(k)
    faces = np.stack([zero, k + 1, k], axis=1) if area > 0 else np.stack([zero, k, k + 1], axis=1)
    return pos, faces


def _stairs_mesh(lay, lower, cells, rise_m, mpp):
    """A stepped ramp over the region's cells, y from 0 (the lower floor) to ``rise_m``. Each tread is the cells'
    own polygons clipped to the step's band along the climb, so a hex stairwell is filled exactly."""
    grid = lay.grid
    polys = [[tuple(p) for p in grid.polygon(c, r)] for c, r in sorted(cells)]
    pts = np.array([p for poly in polys for p in poly], dtype=np.float64)
    (x0, y0), (x1, y1) = pts.min(axis=0), pts.max(axis=0)
    along_x = (x1 - x0) >= (y1 - y0)
    axis = 0 if along_x else 1
    t0, t1 = (x0, x1) if along_x else (y0, y1)
    floor = _floor_cells(lay, lower)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    reach = (t1 - t0) / 2 + grid.px * 0.25
    lo_probe = (cx - reach, cy) if along_x else (cx, cy - reach)
    hi_probe = (cx + reach, cy) if along_x else (cx, cy + reach)
    lo_cell, hi_cell = grid.cell_at(*lo_probe), grid.cell_at(*hi_probe)
    start_high = bool(hi_cell in floor and hi_cell not in cells and not (lo_cell in floor and lo_cell not in cells))
    n = max(2, math.ceil(rise_m / STEP_RISE_M))
    parts = []
    for i in range(n):
        s0, s1 = i / n, (i + 1) / n
        if start_high:
            s0, s1 = 1 - s1, 1 - s0
        lo, hi = t0 + s0 * (t1 - t0), t0 + s1 * (t1 - t0)
        top = rise_m * (i + 1) / n
        pieces = []
        for poly in polys:
            clipped = _clip_half(_clip_half(poly, axis, lo, 1), axis, hi, -1)
            if len(clipped) >= 3:
                m = np.array(clipped) * mpp
                if abs((m[:, 0] * np.roll(m[:, 1], -1) - np.roll(m[:, 0], -1) * m[:, 1]).sum()) / 2 > 1e-10:
                    pieces.append(m)
        edge_count: dict = {}
        for m in pieces:                              # an edge two pieces share is inside the stairwell
            for j in range(len(m)):
                key = frozenset((tuple(np.round(m[j], 6)), tuple(np.round(m[(j + 1) % len(m)], 6))))
                edge_count[key] = edge_count.get(key, 0) + 1
        for m in pieces:
            parts.append(_fan_up(m, top))
            centre = m.mean(axis=0)
            quads, outs = [], []
            for j in range(len(m)):
                p, q = m[j], m[(j + 1) % len(m)]
                if edge_count[frozenset((tuple(np.round(p, 6)), tuple(np.round(q, 6))))] > 1:
                    continue
                quads.append([(p[0], top, p[1]), (q[0], top, q[1]), (q[0], 0.0, q[1]), (p[0], 0.0, p[1])])
                mid = (p + q) / 2 - centre
                outs.append((mid[0], 0.0, mid[1]))
            if quads:
                parts.append(_quads(np.array(quads), np.array(outs)))
    pos, faces = _cat(parts)
    return flat_shaded(pos, faces, material=WALL_MATERIAL) if len(pos) else None


# ---- props ----------------------------------------------------------------------------------------

def _prop_frame(pr, mpp):
    """(centre x, centre z, width, depth, rotation matrix 2x2) in metres; the box turns about its centre."""
    cx = (pr["x"] + pr["w"] / 2) * mpp
    cz = (pr["y"] + pr["h"] / 2) * mpp
    t = math.radians(pr.get("rot_deg", 0) or 0)
    rot = np.array([[math.cos(t), -math.sin(t)], [math.sin(t), math.cos(t)]])
    return cx, cz, pr["w"] * mpp, pr["h"] * mpp, rot


def _quat_matrix(q):
    x, y, z, w = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w), 0],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w), 0],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y), 0],
                     [0, 0, 0, 1]], dtype=np.float64)


def _local_matrix(n) -> np.ndarray:
    if "matrix" in n:
        return np.array(n["matrix"], dtype=np.float64).reshape(4, 4).T
    m = np.eye(4)
    m[:3, 3] = n.get("translation", (0, 0, 0))
    r = _quat_matrix(n.get("rotation", (0, 0, 0, 1)))
    s = np.diag([*n.get("scale", (1, 1, 1)), 1.0])
    return m @ r @ s


def _colors_u8(c):
    if c is None:
        return None
    c = np.asarray(c)
    if c.dtype.kind == "f":
        c = np.clip(c, 0, 1) * 255
    elif c.dtype.itemsize == 2:
        c = c >> 8
    c = np.round(c).astype(np.uint8) if c.dtype != np.uint8 else c
    if c.shape[1] == 3:
        c = np.concatenate([c, np.full((len(c), 1), 255, np.uint8)], axis=1)
    return c


class _Unsupported(ValueError):
    """A prop GLB this tool cannot use; the message is shown to the user."""


_MALFORMED = "the file is malformed or uses glTF features this tool does not read"
_ACC_DTYPE = {5120: "i1", 5121: "u1", 5122: "i2", 5123: "u2", 5125: "u4", 5126: "f4"}
_ACC_COMPONENTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
_OK_REQUIRED = ("KHR_materials_", "KHR_texture_transform", "KHR_mesh_quantization")


def _split_glb(raw: bytes) -> tuple[dict, bytes]:
    if len(raw) < 20 or struct.unpack_from("<I", raw, 0)[0] != gltf.GLB_MAGIC:
        raise _Unsupported("not a binary glTF (GLB) file")
    version, length = struct.unpack_from("<II", raw, 4)
    if version != 2:
        raise _Unsupported(f"glTF version {version} is not supported (2.0 only)")
    off, doc, binary = 12, None, b""
    while off + 8 <= min(length, len(raw)):
        size, kind = struct.unpack_from("<II", raw, off)
        body = raw[off + 8: off + 8 + size]
        if kind == gltf.CHUNK_JSON:
            doc = json.loads(body.decode("utf-8"))
        elif kind == gltf.CHUNK_BIN and not binary:
            binary = body
        off += 8 + size
    if doc is None:
        raise _Unsupported("the file has no glTF JSON")
    return doc, binary


def _inside(folder: Path, uri: str) -> Path | None:
    """The file ``uri`` names next to the GLB, or None when it is absolute or leaves the GLB's folder."""
    from urllib.parse import unquote

    p = (folder / unquote(uri)).resolve()
    root = folder.resolve()
    return p if (p == root or root in p.parents) else None


def _load_glb_parts(path) -> tuple[list, dict, list]:
    """The meshes of a GLB, every primitive of every mesh, placed by their node transforms:
    ([part], {material index: Material}, [notes]). Raises `_Unsupported` with a plain message."""
    try:
        return _load_glb_parts_raw(Path(path))
    except _Unsupported:
        raise
    except (KeyError, IndexError, TypeError, AttributeError, ValueError, struct.error, OverflowError):
        raise _Unsupported(_MALFORMED) from None


def _load_glb_parts_raw(path: Path) -> tuple[list, dict, list]:
    doc, binary = _split_glb(path.read_bytes())
    folder, notes = path.parent, []
    for ext in doc.get("extensionsRequired", []) or []:
        if not ext.startswith(_OK_REQUIRED):
            raise _Unsupported(f"it needs the glTF extension {ext}, which is not supported")
    buffers = []
    for i, b in enumerate(doc.get("buffers", [])):
        uri = b.get("uri")
        if uri is None:
            buffers.append(binary)
        elif uri.startswith("data:"):
            buffers.append(base64.b64decode(uri.split(",", 1)[1]))
        else:
            f = _inside(folder, uri)
            if f is None or not f.is_file():
                raise _Unsupported(f"its buffer {uri!r} is not a file next to it")
            buffers.append(f.read_bytes())

    def view_bytes(vi) -> bytes:
        v = doc["bufferViews"][vi]
        start = v.get("byteOffset", 0)
        return buffers[v["buffer"]][start: start + v["byteLength"]]

    def accessor(i) -> np.ndarray:
        a = doc["accessors"][i]
        if "sparse" in a:
            raise _Unsupported("it uses sparse accessors, which are not supported")
        n, k = a["count"], _ACC_COMPONENTS[a["type"]]
        dt = np.dtype("<" + _ACC_DTYPE[a["componentType"]])
        if "bufferView" not in a:
            return np.zeros((n, k))
        v = doc["bufferViews"][a["bufferView"]]
        buf = np.frombuffer(buffers[v["buffer"]], dtype=np.uint8)
        start = v.get("byteOffset", 0) + a.get("byteOffset", 0)
        size = dt.itemsize * k
        stride = v.get("byteStride") or size
        idx = start + np.arange(n)[:, None] * stride + np.arange(size)[None, :]
        arr = buf[idx].copy().view(dt).reshape(n, k)
        if a.get("normalized") and dt.kind in "iu":
            arr = arr / float(np.iinfo(dt).max)
        return arr

    image_cache: dict = {}

    def image_png(i):
        if i in image_cache:
            return image_cache[i]
        im, raw, png = doc["images"][i], None, None
        if "bufferView" in im:
            raw = view_bytes(im["bufferView"])
        elif str(im.get("uri", "")).startswith("data:"):
            notes.append(f"image {i} is an embedded data URI; image skipped (pack it as a GLB buffer instead)")
        elif "uri" in im:
            f = _inside(folder, im["uri"])
            if f is None:
                notes.append(f"image {im['uri']!r} is outside the GLB's folder; image skipped")
            elif not f.is_file():
                notes.append(f"image {im['uri']!r} not found next to the GLB; image skipped")
            else:
                raw = f.read_bytes()
        if raw is not None:
            if raw[:8] == b"\x89PNG\r\n\x1a\n":
                png = raw
            else:
                from PIL import Image
                try:
                    with Image.open(io.BytesIO(raw)) as pil:
                        pil.load()
                        buf = io.BytesIO()
                        pil.convert("RGBA").save(buf, format="PNG", compress_level=1)
                        png = buf.getvalue()
                except (OSError, ValueError):
                    notes.append(f"image {i} cannot be decoded; image skipped")
        image_cache[i] = png
        return png

    parts, seen = [], set()

    def walk(i, parent):
        if i in seen:
            return
        seen.add(i)
        n = doc["nodes"][i]
        m = parent @ _local_matrix(n)
        if "mesh" in n:
            mesh = doc["meshes"][n["mesh"]]
            prims = mesh["primitives"]
            for k, pr in enumerate(prims):
                if pr.get("mode", 4) != 4:
                    notes.append(f"mesh {n['mesh']} primitive {k} is not a triangle list; skipped")
                    continue
                at = pr["attributes"]
                pos = accessor(at["POSITION"]).astype(np.float64)
                pos = (np.concatenate([pos, np.ones((len(pos), 1))], axis=1) @ m.T)[:, :3]
                idx = (accessor(pr["indices"])[:, 0].astype(np.int64) if "indices" in pr
                       else np.arange(len(pos), dtype=np.int64))
                if len(idx) % 3:
                    raise _Unsupported(_MALFORMED)
                nrm = None
                if "NORMAL" in at:
                    nrm = accessor(at["NORMAL"]).astype(np.float64) @ np.linalg.inv(m[:3, :3])
                    ln = np.linalg.norm(nrm, axis=1, keepdims=True)
                    nrm = np.divide(nrm, ln, out=np.zeros_like(nrm), where=ln > 0)
                uv = accessor(at["TEXCOORD_0"]).astype(np.float32) if "TEXCOORD_0" in at else None
                col = _colors_u8(accessor(at["COLOR_0"])) if "COLOR_0" in at else None
                base = mesh.get("name") or f"mesh{n['mesh']}"
                parts.append({"name": base if len(prims) == 1 else f"{base} {k}", "pos": pos, "nrm": nrm, "uv": uv,
                              "col": col, "idx": idx.reshape(-1, 3), "mat": pr.get("material")})
        for ch in n.get("children", []):
            walk(ch, m)

    scenes = doc.get("scenes") or [{"nodes": list(range(len(doc.get("nodes", []))))}]
    for i in scenes[doc.get("scene", 0)].get("nodes", []):
        walk(i, np.eye(4))
    mats, transforms = {}, {}
    for mi, gm in enumerate(doc.get("materials", [])):
        pbr = gm.get("pbrMetallicRoughness", {})
        factor = tuple(float(v) for v in pbr.get("baseColorFactor", (1, 1, 1, 1)))
        png = None
        tex = pbr.get("baseColorTexture")
        if tex is not None:
            png = image_png(doc["textures"][tex["index"]]["source"])
            tt = (tex.get("extensions") or {}).get("KHR_texture_transform")
            if tt:
                transforms[mi] = tt
        if gm.get("alphaMode") == "BLEND" and factor[3] >= 1.0:
            factor = (*factor[:3], 0.999)
        mats[mi] = Material(base_color_png=png, factor=factor, double_sided=bool(gm.get("doubleSided")))
    for p in parts:                                    # KHR_texture_transform: uv' = T * R * S * uv
        tt = transforms.get(p["mat"])
        if tt and p["uv"] is not None:
            ox, oy = tt.get("offset", (0.0, 0.0))
            sx, sy = tt.get("scale", (1.0, 1.0))
            c, s_ = math.cos(tt.get("rotation", 0.0)), math.sin(tt.get("rotation", 0.0))
            u, v = p["uv"][:, 0].astype(np.float64) * sx, p["uv"][:, 1].astype(np.float64) * sy
            p["uv"] = np.stack([c * u + s_ * v + ox, -s_ * u + c * v + oy], axis=1).astype(np.float32)
            if tt.get("texCoord", 0):
                notes.append("a texture transform names another UV set; the first UV set was used")
    return parts, mats, notes


def _glb_prop_nodes(path, name, frame, floor_y, scene: Scene, cache):
    """Nodes for a prop that is a GLB: its meshes copied into the scene (one node per primitive), scaled to fit the
    footprint (uniform, base on the floor, centred) and turned by the prop's rotation."""
    key = str(Path(path).resolve()).lower()
    if key not in cache:
        parts, mats, notes = _load_glb_parts(path)
        cache[key] = (parts, mats)
        scene.notes += [f"note: {Path(path).name}: {n}" for n in notes]
    parts, mats = cache[key]
    if not parts:
        raise _Unsupported("it has no triangle meshes")
    cx, cz, wm, hm, rot = frame
    allpos = np.concatenate([p["pos"] for p in parts])
    lo, hi = allpos.min(axis=0), allpos.max(axis=0)
    ex, ez = hi[0] - lo[0], hi[2] - lo[2]
    fits = [v for v in (wm / ex if ex > 1e-9 else None, hm / ez if ez > 1e-9 else None) if v]
    s = min(fits) if fits else 1.0
    mid = ((lo[0] + hi[0]) / 2, (lo[2] + hi[2]) / 2)
    tag = hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]
    nodes = []
    for p in parts:
        xz = (p["pos"][:, [0, 2]] - mid) * s @ rot.T
        pos = np.stack([xz[:, 0] + cx, (p["pos"][:, 1] - lo[1]) * s + floor_y, xz[:, 1] + cz], axis=1)
        nrm = None
        if p["nrm"] is not None:
            nxz = p["nrm"][:, [0, 2]] @ rot.T
            nrm = np.stack([nxz[:, 0], p["nrm"][:, 1], nxz[:, 1]], axis=1)
        mname = f"prop {tag} {p['mat']}" if p["mat"] is not None else f"prop {tag} default"
        scene.materials.setdefault(mname, mats.get(p["mat"]) or Material())
        if nrm is None:
            mesh = flat_shaded(pos, p["idx"], material=mname, uvs=p["uv"], colors=p["col"])
        else:
            mesh = Mesh(positions=pos.astype(np.float32), normals=nrm.astype(np.float32),
                        uvs=p["uv"], colors=p["col"], indices=p["idx"].astype(np.uint32), material=mname)
        nodes.append(Node(name if len(parts) == 1 else f"{name} {p['name']}", mesh))
    return nodes


def _flat_prop_node(path, name, frame, floor_y, scene: Scene):
    """A flat textured quad (alpha blended) lying on the floor at the prop's footprint."""
    png, _ = _png_bytes(path)
    cx, cz, wm, hm, rot = frame
    mname = "prop " + hashlib.sha256(png).hexdigest()[:8]
    scene.materials.setdefault(mname, Material(base_color_png=png, factor=(1.0, 1.0, 1.0, 0.999), double_sided=True))
    local = np.array([[-wm / 2, -hm / 2], [wm / 2, -hm / 2], [wm / 2, hm / 2], [-wm / 2, hm / 2]])
    xz = local @ rot.T + (cx, cz)
    corners = np.stack([xz[:, 0], np.full(4, floor_y + FLAT_LIFT_M), xz[:, 1]], axis=1)[None]
    pos, faces = _quads(corners, np.array([[0.0, 1.0, 0.0]]))
    uv = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], dtype=np.float32)
    return Node(name, flat_shaded(pos, faces, material=mname, uvs=uv))


def _prop_nodes(lay, level, mpp, base_dir, scene: Scene, cache, floor_y_of):
    grid = lay.grid
    missing = placeholders = 0
    out = []
    for pr in level.get("props", []) or []:
        frame = _prop_frame(pr, mpp)
        cx, cz, wm, hm, rot = frame
        cell = grid.cell_at(cx / mpp, cz / mpp)
        y = floor_y_of(cell)
        name = f"level {level['id']} prop {pr['id']}"
        asset = pr.get("asset")
        path = _resolve(base_dir, asset) if asset else None
        if asset and (path is None or not path.is_file()):
            missing += 1
        elif path is not None:
            ext = path.suffix.lower()
            try:
                if ext == _GLB_EXT:
                    out.extend(_glb_prop_nodes(path, name, frame, y, scene, cache))
                    continue
                if ext in _IMAGE_EXT:
                    out.append(_flat_prop_node(path, name, frame, y, scene))
                    continue
                scene.notes.append(f"note: prop {pr['id']} asset {asset} is not a GLB or an image; placeholder box")
            except (KeyError, IndexError, TypeError):
                scene.notes.append(f"note: prop {pr['id']} asset {asset} could not be used ({_MALFORMED}); "
                                   "placeholder box")
            except (ValueError, OSError) as e:           # includes SceneError and _Unsupported
                scene.notes.append(f"note: prop {pr['id']} asset {asset} could not be used ({e}); placeholder box")
        else:
            placeholders += 1
        d = rot @ np.array([1.0, 0.0])
        a = np.array([[cx, cz]]) - d * wm / 2
        b = np.array([[cx, cz]]) + d * wm / 2
        mesh = _box_mesh(a, b, y, y + PROP_HEIGHT_M, hm, PLACEHOLDER_MATERIAL)
        if mesh is not None:
            scene.materials.setdefault(PLACEHOLDER_MATERIAL, Material(factor=PLACEHOLDER_COLOR))
            out.append(Node(name, mesh))
    if missing:
        scene.notes.append(f"note: level {level['id']}: {missing} prop asset(s) not found; placeholder boxes used")
    if placeholders:
        scene.notes.append(f"note: level {level['id']}: {placeholders} prop(s) have no asset; placeholder boxes used")
    return out


# ---- the scene ------------------------------------------------------------------------------------

DEFAULT_WALL_M = 3.0
EDGE_LIP_KINDS = ("outdoor", "district")      # generator kinds whose map-border walls are only lips (Ruling P8)


def _edge_lip(lay) -> bool:
    gen = (lay.data.get("meta") or {}).get("generator") if isinstance(lay.data.get("meta"), dict) else None
    return isinstance(gen, str) and any(k in gen.lower().split() for k in EDGE_LIP_KINDS)


def build_scene_full(lay, *, wall_height_m=None, wall_thickness_m=0.2, door_height_m=2.1, level_gap_m=3.2,
                     scale_m_per_cell=1.524, levels=None, base_dir=None) -> Scene:
    """The scene for ``levels`` (ids; default every level except a roof source) of ``lay``.

    ``wall_height_m`` None (the default) means 3 m, except that where another included level stands above, the walls
    reach that level's floor (one storey), so the stacked building has no see-through slit; a number is used as given.
    ``base_dir`` is the folder the layout's relative paths (painted maps, roof layers, prop assets) resolve against;
    without it nothing is loaded: floors get vertex colours and props are placeholder boxes.
    Raises SceneError for a painted map that is missing or not the grid's size.
    """
    grid = lay.grid
    mpp = scale_m_per_cell / grid.px
    if levels is None:
        picked = [lv for lv in lay.levels if not is_roof_source(lay, lv)] or list(lay.levels)
    else:
        by_id = {lv["id"]: lv for lv in lay.levels}
        picked = [by_id[i] for i in levels]
    if not picked:
        raise SceneError("no levels to build")

    ys = {lv["id"]: level_y_m(lay, lv, level_gap_m) for lv in picked}
    lowest = min(ys.values())
    ys = {k: v - lowest for k, v in ys.items()}       # y = 0 is the lowest level in the file
    scene = Scene(m_per_px=mpp, cell_m=scale_m_per_cell)
    ordered = sorted(picked, key=lambda lv: (ys[lv["id"]], lay.levels.index(lv)))
    wall_h, wall_cap = {}, {}
    for i, lv in enumerate(ordered):
        gap = ys[ordered[i + 1]["id"]] - ys[lv["id"]] if i + 1 < len(ordered) else 0.0
        wall_h[lv["id"]] = wall_height_m if wall_height_m is not None else (gap if gap > 1e-6 else DEFAULT_WALL_M)
        wall_cap[lv["id"]] = gap if (wall_height_m is None and gap > 1e-6) else None
    pairs = _stair_pairs(lay, ordered, scene.notes)
    holes: dict = {}
    for _, hi, cells in pairs:
        holes.setdefault(hi["id"], set()).update(cells)
    edge_lip = _edge_lip(lay)

    entries: dict = {}

    def add(level_id, node):
        scene.nodes.append(node)
        entries[level_id]["nodes"].append(node.name)

    cache: dict = {}
    wall_mat = False
    for lv in picked:
        lid, y = lv["id"], ys[lv["id"]]
        pos = (0.0, y, 0.0)
        png = None
        art = _resolve(base_dir, layout_mod.art_record(lay, lv))
        if art is not None:
            png, _ = _png_bytes(art, expect=grid.size_px, notes=scene.notes)
        textured = png is not None
        if not textured:
            scene.notes.append(f"note: level {lid} has no painted map; the floor uses the guide colours "
                               "(vertex colours)")
        entries[lid] = {"id": lid, "y_m": y, "art": "painted" if textured else "guide", "nodes": []}
        scene.levels.append(entries[lid])
        floor = _floor_mesh(lay, lv, mpp, holes.get(lid, frozenset()), textured)
        if floor is not None:
            scene.materials[floor.material] = (Material(base_color_png=png) if textured else Material())
            add(lid, Node(f"level {lid}", floor, translation=pos))
        walls = _wall_mesh(lay, lv, mpp, wall_h[lid], wall_thickness_m, door_height_m, edge_lip,
                          wall_cap[lid])
        if walls is not None:
            wall_mat = True
            add(lid, Node(f"level {lid} walls", walls, translation=pos))
        steps = _heights(lv, grid)

        def floor_y_of(cell, steps=steps):
            return float(steps[cell[1], cell[0]]) * STEP_FT * FT_M if cell is not None else 0.0

        for node in _prop_nodes(lay, lv, mpp, base_dir, scene, cache, floor_y_of):
            node.translation = pos
            add(lid, node)

    for lo, hi, cells in pairs:
        rise = ys[hi["id"]] - ys[lo["id"]]
        if rise <= 1e-6:
            continue
        mesh = _stairs_mesh(lay, lo, cells, rise, mpp)
        if mesh is not None:
            wall_mat = True
            add(lo["id"], Node(f"stairs {lo['id']}-{hi['id']}", mesh, translation=(0.0, ys[lo["id"]], 0.0)))

    _roofs(lay, picked, ys, wall_h, mpp, base_dir, scene, level_gap_m, add)
    if wall_mat:
        scene.materials[WALL_MATERIAL] = Material(factor=WALL_COLOR)
    if not scene.nodes:
        raise SceneError("nothing to build: the chosen levels have no floor, walls or props")
    return scene


def _roofs(lay, picked, ys, wall_h, mpp, base_dir, scene: Scene, level_gap_m, add) -> None:
    art = lay.data.get("art")
    layers = [ly for ly in (art.get("layers") if isinstance(art, dict) else None) or []
              if isinstance(ly, dict) and ly.get("kind") == "roof"]
    if not layers or base_dir is None:
        return
    included = {lv["id"] for lv in picked}
    ground = [lv for lv in lay.levels if not is_roof_source(lay, lv)]
    top = max(ground, key=lambda lv: (level_y_m(lay, lv, level_gap_m), lay.levels.index(lv)), default=None)
    ground_ids = {lv["id"] for lv in ground}
    counts: dict = {}
    for ly in layers:
        want = ly.get("level")
        if want in included:
            target = want
        elif want not in ground_ids and top is not None and top["id"] in included:
            target = top["id"]          # a roof source's layers (or none named) cap the building's top level
        else:
            target = None
        path = _resolve(base_dir, ly.get("path"))
        if target is None or path is None or not path.is_file():
            if target is not None:
                scene.notes.append(f"note: roof layer {ly.get('path')} not found; left out")
            continue
        png, _ = _png_bytes(path)
        counts[target] = counts.get(target, 0) + 1
        n = counts[target]
        mname = f"roof {target} {n}"
        scene.materials[mname] = Material(base_color_png=png, factor=(1.0, 1.0, 1.0, 0.999), double_sided=True)
        h = wall_h[target]
        x0, z0 = ly["x"] * mpp, ly["y"] * mpp
        x1, z1 = (ly["x"] + ly["w"]) * mpp, (ly["y"] + ly["h"]) * mpp
        corners = np.array([[[x0, h, z0], [x1, h, z0], [x1, h, z1], [x0, h, z1]]])
        pos, faces = _quads(corners, np.array([[0.0, 1.0, 0.0]]))
        uv = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], dtype=np.float32)
        add(target, Node(f"roof {target}" if n == 1 else f"roof {target} {n}",
                         flat_shaded(pos, faces, material=mname, uvs=uv), translation=(0.0, ys[target], 0.0)))


def build_scene(lay, *, wall_height_m=None, wall_thickness_m=0.2, door_height_m=2.1, level_gap_m=3.2,
                scale_m_per_cell=1.524, levels=None, base_dir=None) -> list[Node]:
    """The scene's nodes (see `build_scene_full` for the materials and notes that go with them)."""
    return build_scene_full(lay, wall_height_m=wall_height_m, wall_thickness_m=wall_thickness_m,
                            door_height_m=door_height_m, level_gap_m=level_gap_m,
                            scale_m_per_cell=scale_m_per_cell, levels=levels, base_dir=base_dir).nodes

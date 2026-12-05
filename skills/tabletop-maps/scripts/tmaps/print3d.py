"""Printable terrain: one level of a layout as closed STL tiles that fit a printer bed (``export --to stl``).

Units are millimetres, Z up. X runs to the right of the image and Y up the image (the image's y axis is flipped),
so a tile seen from above looks like the map. Each tile is moved so its own corner sits at (0, 0, 0).

**How a tile is built (Ruling P9).** Overlapping boxes welded together are not one solid, so each tile is a closed
*heightfield* instead. The level is rasterised onto a fine square grid (``cell_mm / n`` with ``n`` even, about
0.5 mm, so square cell edges and the hex grid's straight edges fall on raster lines); each raster pixel gets one
height (0 = nothing there). The surface is then emitted from the heights:

* top faces: equal-height pixels merged into rectangles (runs along each row, merged down the rows);
* a bottom face at z = 0, merged the same way;
* vertical side faces wherever two neighbouring pixels differ (the outer boundary drops to z = 0);
* every face is split at every vertex of every other face that lies on its edges, so there are no T-junctions:
  each edge is shared by exactly two faces, once in each direction. A face with extra points on its edges is
  fanned from its centre; a plain rectangle is two triangles.

A 2x2 "checkerboard" (two diagonal pixels higher than the other two at some height) would make an edge that four
faces share; before meshing, the lower of the two high pixels is lowered until there is none (at most one raster
pixel of material, never added).

**What is built, per raster pixel.**

* A cell with a floor (not void): the base, ``base_mm`` thick, raised by ``step_mm`` per ``heights`` digit
  (default ``step_mm`` = ``cell_mm``: one step is 5 ft, the same as one cell).
* ``void``: nothing.
* Solid cells (wall-mass, roof): a full wall-height block only when the cell is within one cell of a cell with a
  floor (the 8 around it on a square grid, the 6 on a hex grid); deeper rock is the base only, which saves
  plastic and print time.
* Walls, ``wall_thickness_mm`` thick and centred on their segment, stand on the higher of the two cells beside
  them: ``wall`` and ``secret`` are ``wall_mm`` high; doors (open or closed) are gaps; a ``window`` is a wall
  cut down to the sill (0.9 m of a 3 m wall, so 0.3 x ``wall_mm``); ``terrain`` is a lip (0.5 m of 3 m). On an
  outdoor or district map, a plain wall on the map border is a lip too (Ruling P8). A wall end that meets another
  built wall is carried on by half the thickness, so corners are closed; an end at a door gap is not.
* Material heights (water below the floor, rubble above it) are not modelled: those floors print flat.

**Tiles.** The cells are split along whole cells: by column and row ranges, which on a hex grid makes every tile
edge follow the hex zigzag. The fewest columns and rows of tiles are used for which every tile, walls included,
fits the bed minus ``margin_mm`` on every side (no rotation), and the cells are spread evenly over them, so no
tile is a sliver (a short remainder is shared out rather than left as its own tile). Tiles are named
``tile_<r>_<c>`` (1-based tile row and column). Every cell is in exactly one tile.

**A wall on the boundary between two tiles** is built once, by one tile: the tile that comes first in reading
order (the upper tile for a boundary between tile rows, the left one between columns), so it stands half over the
neighbour's edge and the neighbour's floor is cut back by half the wall's thickness there. A wall between a cell
with a floor and a void cell belongs to the tile of the cell with the floor. Along a wall that crosses a tile
boundary, each part belongs to the tile of the cells beside it.

**One piece per tile.** On a hex zigzag that per-pixel rule can hand single wall pixels to the tile across the seam,
leaving a loose 0.5 mm pin there and a notch in the wall it came from. So after ownership is settled, each tile's
pixels are split into 4-connected pieces: every piece but the biggest goes to the tile it touches most, always when
its footprint is under ``MIN_PIECE_MM2`` (dropped when it touches no tile), and for a bigger piece when that tile
still fits the bed. A piece cut off by void and touching no other tile stays: two rooms with void between them in
one tile are two real pieces, and PRINT.md says so.

**Seam clearance.** Every side face against a neighbouring tile's pixels (a seam) is moved inward by
``clearance_mm`` (default 0.2, under half a raster pixel), with every vertex on it, so neighbours have a 0.4 mm gap
and seat without sanding. The map's own edges and faces against void are not moved; the topology is unchanged, so
the tile stays closed.

**Sizes.** Base, wall height and wall thickness scale with ``cell_mm`` (3, 25 and 4 mm at 25.4 mm) unless given.

**Repair.** A tile that fails the check is repaired with Blender (``scripts/blender/repair_stl.py``: holes filled,
loose parts unioned, a ``REPAIR_VOXEL_MM`` voxel remesh, flat areas merged) and is used only when it is closed, at
most ``REPAIR_MAX_TRIANGLES``, within ``REPAIR_VOLUME_TOL`` of the built volume and within one voxel of its bounds.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import layout as layout_mod
from . import meshcheck, mesh3d
from .gltf import Mesh
from .walls import dedupe

CELL_MM = 25.4
BASE_MM = 3.0
WALL_MM = 25.0
WALL_THICKNESS_MM = 4.0
BED_MM = (220.0, 220.0)
MARGIN_MM = 5.0
TARGET_RES_MM = 0.5
SILL_FRACTION = mesh3d.SILL_M / mesh3d.DEFAULT_WALL_M      # a window's sill, as a fraction of the wall
LIP_FRACTION = mesh3d.LIP_M / mesh3d.DEFAULT_WALL_M        # a terrain (or map-border) lip
CLEARANCE_MM = 0.2            # each tile's seam edges are set back this far, so neighbours seat without sanding
MIN_PIECE_MM2 = 4.0           # a tile's piece with a smaller footprint is a needle: it goes to its neighbour
REPAIR_VOXEL_MM = 0.25        # half the print raster: a 0.5 mm voxel rounds the hex staircase (+0.7 % volume)
REPAIR_VOLUME_TOL = 0.005     # a repaired tile must keep its volume to within 0.5 %
REPAIR_MAX_TRIANGLES = 200_000
REPAIR_TIMEOUT_S = 900
REPAIR_ADAPTIVITY = 0.2     # lets the remesher use big faces on flat areas: about 40x faster to dissolve
REPAIR_SCRIPT = Path(__file__).resolve().parents[1] / "blender" / "repair_stl.py"
_SIDE_OFF_PX = 1.0            # map px either side of a wall's centre line, to find the cells beside it
_JOIN_PX = 0.5                # map px: a wall end this close to another built wall is a joint


class PrintError(ValueError):
    """Bad input for print tiles, or a tile that cannot be made printable (exit 1)."""


@dataclass
class Tile:
    name: str
    mesh: Mesh
    cells: list                              # [(c, r)]: every cell of the tile's range, void ones included
    row: int = 0                             # 1-based tile row and column
    col: int = 0
    cols: tuple = (0, 0)                     # cell column range [c0, c1) and row range [r0, r1)
    rows: tuple = (0, 0)
    size_mm: tuple = (0.0, 0.0, 0.0)         # x, y, z extent of the mesh
    origin_mm: tuple = (0.0, 0.0)            # where the tile's corner is, from the map's top-left (x right, y down)
    volume_mm3: float = 0.0                  # the solid's volume as built (the repair must keep it)
    repaired: bool = False

    @property
    def pieces(self) -> int:
        """Connected pieces of the mesh (faces joined by shared edges)."""
        return mesh_pieces(self.mesh)


@dataclass
class Raster:
    """The level as raster pixels: ``height`` (mm, 0 = nothing) and ``owner`` (tile index, -1 = none).
    Pixel (i, j) has its centre at map pixel ((j - pad + 0.5) * rp, (i - pad + 0.5) * rp)."""
    height: np.ndarray
    owner: np.ndarray
    rp: float                 # map px per raster pixel
    pad: int
    mm_per_px: float          # mm per map px
    tiles: list = field(default_factory=list)       # [(row, col, (c0, c1), (r0, r1))] in tile-index order

    def index(self, x_px, y_px):
        """(i, j) of the raster pixel holding the map point."""
        return int(math.floor(y_px / self.rp + self.pad)), int(math.floor(x_px / self.rp + self.pad))

    def height_at(self, x_px, y_px) -> float:
        i, j = self.index(x_px, y_px)
        return float(self.height[i, j])

    def owner_at(self, x_px, y_px) -> int:
        i, j = self.index(x_px, y_px)
        return int(self.owner[i, j])


# ---- vectorised cell lookup ---------------------------------------------------------------------

def cells_at(grid, x, y):
    """(c, r) int arrays of the cells holding the points (x, y) (map pixels), -1 where off the map or in an
    empty notch. Vectorised `Grid.cell_at`, with the same rounding."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    s = float(grid.px)
    if grid.type == "square":
        c = np.floor(x / s).astype(np.int64)
        r = np.floor(y / s).astype(np.int64)
    else:
        odd = grid._parity == 1
        w, h = grid._w, grid._h
        if grid.type == "hex-pointy":
            x0 = s / 2 if odd else s
            rf = (y - h / 2) / (0.75 * h)
            qf = (x - x0) / s - rf / 2
        else:
            y0 = s / 2 if odd else s
            qf = (x - w / 2) / (0.75 * w)
            rf = (y - y0) / s - qf / 2
        sf = -qf - rf
        q, rr, ss = np.rint(qf), np.rint(rf), np.rint(sf)
        dq, dr, ds = np.abs(q - qf), np.abs(rr - rf), np.abs(ss - sf)
        fix_q = (dq > dr) & (dq > ds)
        fix_r = ~fix_q & (dr > ds)
        q = np.where(fix_q, -rr - ss, q).astype(np.int64)
        rr = np.where(fix_r, -q - ss, rr).astype(np.int64)
        if grid.type == "hex-pointy":
            c = q + (rr - (rr & 1)) // 2 if odd else q + (rr + (rr & 1)) // 2
            r = rr
        else:
            c = q
            r = rr + (q - (q & 1)) // 2 if odd else rr + (q + (q & 1)) // 2
    inside = (c >= 0) & (c < grid.cols) & (r >= 0) & (r < grid.rows)
    return np.where(inside, c, -1), np.where(inside, r, -1)


# ---- tiling -------------------------------------------------------------------------------------

def _balanced(n: int, k: int) -> list[int]:
    """Boundaries splitting 0..n into k nearly equal whole parts."""
    return [round(i * n / k) for i in range(k + 1)]


def plan_tiles(grid, usable_mm, mm_per_px, slack_px) -> tuple[list[int], list[int]]:
    """(column boundaries, row boundaries): the fewest tiles whose cells, plus ``slack_px`` on every side, fit
    ``usable_mm`` (width, depth)."""
    b = np.array([[(*np.min(p, axis=0), *np.max(p, axis=0)) for p in
                   (np.asarray(grid.polygon(c, r)) for c in range(grid.cols))] for r in range(grid.rows)])
    x0, y0, x1, y1 = b[..., 0], b[..., 1], b[..., 2], b[..., 3]          # (rows, cols)
    uw, uh = usable_mm
    one = max(float((x1 - x0).max()), float((y1 - y0).max()))
    if (one + 2 * slack_px) * mm_per_px > min(uw, uh) + 1e-9:
        raise PrintError(f"one cell with its walls is {(one + 2 * slack_px) * mm_per_px:.1f} mm across, more than "
                         f"the {uw:g} x {uh:g} mm the bed leaves inside the margin; use a smaller --cell-mm "
                         "or a bigger --bed")
    kx, ky = 1, 1
    while True:
        cb, rb = _balanced(grid.cols, kx), _balanced(grid.rows, ky)
        wide = tall = False
        for ci in range(kx):
            for ri in range(ky):
                sl = (slice(rb[ri], rb[ri + 1]), slice(cb[ci], cb[ci + 1]))
                w = (x1[sl].max() - x0[sl].min() + 2 * slack_px) * mm_per_px
                h = (y1[sl].max() - y0[sl].min() + 2 * slack_px) * mm_per_px
                wide |= w > uw + 1e-9
                tall |= h > uh + 1e-9
        if not wide and not tall:
            return cb, rb
        if wide:
            if kx >= grid.cols:
                raise PrintError("the tiles cannot be made narrow enough for the bed")
            kx += 1
        if tall:
            if ky >= grid.rows:
                raise PrintError("the tiles cannot be made short enough for the bed")
            ky += 1


# ---- the level as a raster -----------------------------------------------------------------------

def raster_pitch_mm(cell_mm) -> float:
    """The print raster's pixel, about TARGET_RES_MM: ``cell_mm / n`` with ``n`` even."""
    return cell_mm / max(2, 2 * round(cell_mm / (2 * TARGET_RES_MM)))


def resolve_options(cell_mm=CELL_MM, base_mm=None, wall_mm=None, wall_thickness_mm=None, bed=BED_MM,
                    margin_mm=MARGIN_MM, step_mm=None, clearance_mm=CLEARANCE_MM) -> dict:
    """The settings a run uses, checked. Base, wall height and wall thickness left as None scale with the cell
    (3, 25 and 4 mm at the 25.4 mm default), so a smaller cell gives a smaller model, not taller walls; one
    ``heights`` step is one cell unless ``step_mm`` is given."""
    def pos(name, v, zero_ok=False):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 or (v == 0 and not zero_ok):
            raise PrintError(f"{name} must be a number greater than {'or equal to ' if zero_ok else ''}0, got {v!r}")
    pos("cell_mm", cell_mm)
    k = cell_mm / CELL_MM
    o = {"cell_mm": cell_mm,
         "base_mm": BASE_MM * k if base_mm is None else base_mm,
         "wall_mm": WALL_MM * k if wall_mm is None else wall_mm,
         "wall_thickness_mm": WALL_THICKNESS_MM * k if wall_thickness_mm is None else wall_thickness_mm,
         "bed": bed, "margin_mm": margin_mm,
         "step_mm": cell_mm if step_mm is None else step_mm,
         "clearance_mm": clearance_mm}
    pos("base_mm", o["base_mm"])
    pos("wall_mm", o["wall_mm"])
    pos("wall_thickness_mm", o["wall_thickness_mm"])
    pos("margin_mm", margin_mm, zero_ok=True)
    pos("step_mm", o["step_mm"], zero_ok=True)
    pos("clearance_mm", clearance_mm, zero_ok=True)
    res = raster_pitch_mm(cell_mm)
    if clearance_mm >= res / 2:
        raise PrintError(f"clearance_mm must be under half the {res:.3f} mm print raster, got {clearance_mm:g}")
    if not (isinstance(bed, (tuple, list)) and len(bed) == 2):
        raise PrintError(f"bed must be (width, depth) in mm, got {bed!r}")
    for v in bed:
        pos("bed", v)
    if bed[0] - 2 * margin_mm <= 0 or bed[1] - 2 * margin_mm <= 0:
        raise PrintError(f"a {bed[0]:g} x {bed[1]:g} mm bed leaves nothing inside a {margin_mm:g} mm margin")
    o["bed"] = (float(bed[0]), float(bed[1]))
    return o


def _cell_tables(lay, level, grid, base_mm, wall_mm, step_mm):
    """Per cell (flattened r * cols + c): has_base, top height (mm)."""
    chars, mats = lay.chars(), layout_mod.materials()
    rows = level.get("cells") or []
    n = grid.rows * grid.cols
    kind = np.zeros(n, dtype=np.int8)                    # 0 void, 1 floor, 2 solid
    for r in range(grid.rows):
        row = rows[r] if r < len(rows) else ""
        for c in range(grid.cols):
            mid = chars.get(row[c]) if c < len(row) else None
            m = mats.get(mid)
            if m is None or mid == "void":
                continue
            kind[r * grid.cols + c] = 2 if m.get("solid") else 1
    steps = mesh3d._heights(level, grid).reshape(-1).astype(np.float64)
    top = np.where(kind > 0, base_mm + steps * step_mm, 0.0)
    for r in range(grid.rows):
        for c in range(grid.cols):
            i = r * grid.cols + c
            if kind[i] == 2 and any(kind[rr * grid.cols + cc] == 1
                                    for cc, rr in grid.neighbours(c, r, diagonal=True)):
                top[i] += wall_mm
    return kind > 0, top, steps


def _wall_height(kind, wall_mm):
    if kind == "door":
        return None
    if kind == "window":
        return SILL_FRACTION * wall_mm
    if kind == "terrain":
        return LIP_FRACTION * wall_mm
    return wall_mm                                        # wall, secret


def _seg_dist(px, py, ax, ay, bx, by):
    """Distance from points (px, py) to the segments a-b (broadcast)."""
    dx, dy = bx - ax, by - ay
    ll = dx * dx + dy * dy
    t = np.clip(((px - ax) * dx + (py - ay) * dy) / np.where(ll > 0, ll, 1.0), 0.0, 1.0)
    return np.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _joined_ends(segs) -> np.ndarray:
    """(n, 2) bool: does end a / end b of each segment meet another segment that is not on the same line (a
    corner or a T)? Those ends are carried on by half the wall's thickness so the corner is closed. A segment
    that only continues on the same line (a wall, then a window) already abuts it and is not carried on."""
    n = len(segs)
    out = np.zeros((n, 2), dtype=bool)
    if n < 2:
        return out
    s = np.asarray(segs, dtype=np.float64)                  # (n, 4): ax, ay, bx, by
    u = s[:, 2:] - s[:, :2]
    u /= np.hypot(u[:, 0], u[:, 1])[:, None]
    for e, (ex, ey) in enumerate(((0, 1), (2, 3))):
        for lo in range(0, n, 512):
            hi = min(n, lo + 512)
            px, py = s[lo:hi, ex][:, None], s[lo:hi, ey][:, None]
            d = _seg_dist(px, py, s[None, :, 0], s[None, :, 1], s[None, :, 2], s[None, :, 3])
            d[np.arange(hi - lo), np.arange(lo, hi)] = np.inf      # not itself
            turn = np.abs(u[lo:hi, 0][:, None] * u[None, :, 1] - u[lo:hi, 1][:, None] * u[None, :, 0]) > 1e-3
            out[lo:hi, e] = ((d <= _JOIN_PX) & turn).any(axis=1)
    return out


def level_raster(lay, level, *, cell_mm=CELL_MM, base_mm=None, wall_mm=None, wall_thickness_mm=None,
                 bed=BED_MM, margin_mm=MARGIN_MM, step_mm=None, clearance_mm=CLEARANCE_MM) -> Raster:
    """The level's heights and tile owners on the print raster (see the module docstring). Options as in
    `resolve_options`. A tile's needles (pieces under MIN_PIECE_MM2) and stray pieces go to a neighbour."""
    from .export import find_level

    o = resolve_options(cell_mm, base_mm, wall_mm, wall_thickness_mm, bed, margin_mm, step_mm, clearance_mm)
    base_mm, wall_mm, wall_thickness_mm, step_mm = o["base_mm"], o["wall_mm"], o["wall_thickness_mm"], o["step_mm"]
    bed = o["bed"]
    level = find_level(lay, level)
    grid = lay.grid
    mpp = cell_mm / grid.px
    rp = raster_pitch_mm(cell_mm) / mpp
    t_px = wall_thickness_mm / mpp
    usable = (bed[0] - 2 * margin_mm, bed[1] - 2 * margin_mm)
    cb, rb = plan_tiles(grid, usable, mpp, t_px / 2 + 1.5 * rp)
    ntc = len(cb) - 1
    tiles = [(ri + 1, ci + 1, (cb[ci], cb[ci + 1]), (rb[ri], rb[ri + 1]))
             for ri in range(len(rb) - 1) for ci in range(ntc)]
    tile_of = np.empty((grid.rows, grid.cols), dtype=np.int32)
    for ti, (_, _, (c0, c1), (r0, r1)) in enumerate(tiles):
        tile_of[r0:r1, c0:c1] = ti
    tile_of = tile_of.reshape(-1)

    has_base, top, steps = _cell_tables(lay, level, grid, base_mm, wall_mm, step_mm)
    pad = int(math.ceil(t_px / 2 / rp)) + 2
    width, height = grid.size_px
    nx = int(math.ceil(width / rp)) + 2 * pad
    ny = int(math.ceil(height / rp)) + 2 * pad
    xs = (np.arange(nx) - pad + 0.5) * rp
    ys = (np.arange(ny) - pad + 0.5) * rp
    c, r = cells_at(grid, xs[None, :], ys[:, None])
    cid = np.where(c >= 0, r * grid.cols + c, -1)
    based = (cid >= 0) & has_base[np.maximum(cid, 0)]
    floor_h = np.where(based, top[np.maximum(cid, 0)], 0.0)
    floor_owner = np.where(based, tile_of[np.maximum(cid, 0)], -1).astype(np.int32)

    wall_top = np.zeros((ny, nx), dtype=np.float64)
    wall_owner = np.full((ny, nx), -1, dtype=np.int32)
    edge_lip = mesh3d._edge_lip(lay)
    built = []
    for w in dedupe(level.get("walls", [])):
        hgt = _wall_height(w.get("kind", "wall"), wall_mm)
        if hgt is None:
            continue
        (ax, ay), (bx, by) = w["a"], w["b"]
        if math.hypot(bx - ax, by - ay) < 1e-9:
            continue
        built.append((float(ax), float(ay), float(bx), float(by), hgt, w.get("kind", "wall")))
    joined = _joined_ends([b[:4] for b in built])
    half = t_px / 2
    for k, (ax, ay, bx, by, hgt, kind) in enumerate(built):
        length = math.hypot(bx - ax, by - ay)
        ux, uy = (bx - ax) / length, (by - ay) / length
        nxv, nyv = -uy, ux
        ea = half if joined[k, 0] else 0.0
        eb = half if joined[k, 1] else 0.0
        pa = (ax - ux * ea, ay - uy * ea)
        pb = (bx + ux * eb, by + uy * eb)
        xmin = min(pa[0], pb[0]) - half
        xmax = max(pa[0], pb[0]) + half
        ymin = min(pa[1], pb[1]) - half
        ymax = max(pa[1], pb[1]) + half
        j0 = max(0, int(math.floor(xmin / rp + pad - 0.5)))
        j1 = min(nx, int(math.ceil(xmax / rp + pad + 0.5)))
        i0 = max(0, int(math.floor(ymin / rp + pad - 0.5)))
        i1 = min(ny, int(math.ceil(ymax / rp + pad + 0.5)))
        if j1 <= j0 or i1 <= i0:
            continue
        px = xs[None, j0:j1]
        py = ys[i0:i1, None]
        t = (px - ax) * ux + (py - ay) * uy
        d = (px - ax) * nxv + (py - ay) * nyv
        inside = (t >= -ea) & (t <= length + eb) & (np.abs(d) <= half)
        if not inside.any():
            continue
        ii, jj = np.nonzero(inside)
        tq = np.clip(t[ii, jj], 1e-3, length - 1e-3)
        qx, qy = ax + tq * ux, ay + tq * uy
        sides = []
        for sgn in (1.0, -1.0):
            sc, sr = cells_at(grid, qx + sgn * nxv * _SIDE_OFF_PX, qy + sgn * nyv * _SIDE_OFF_PX)
            sides.append(np.where(sc >= 0, sr * grid.cols + sc, -1))
        s1, s2 = sides
        b1 = (s1 >= 0) & has_base[np.maximum(s1, 0)]
        b2 = (s2 >= 0) & has_base[np.maximum(s2, 0)]
        big = np.iinfo(np.int32).max
        t1 = tile_of[np.maximum(s1, 0)]
        t2 = tile_of[np.maximum(s2, 0)]
        own = np.minimum(np.where(b1, t1, big), np.where(b2, t2, big))
        own = np.where(own == big, np.minimum(np.where(s1 >= 0, t1, big), np.where(s2 >= 0, t2, big)), own)
        ok = own != big
        step = np.maximum(np.where(s1 >= 0, steps[np.maximum(s1, 0)], 0.0),
                          np.where(s2 >= 0, steps[np.maximum(s2, 0)], 0.0))
        h_here = np.full(len(ii), hgt)
        if edge_lip and kind == "wall":
            h_here = np.where((s1 < 0) | (s2 < 0), np.minimum(hgt, LIP_FRACTION * wall_mm), h_here)
        wtop = base_mm + step * step_mm + h_here
        ii, jj, own, wtop = ii[ok] + i0, jj[ok] + j0, own[ok].astype(np.int32), wtop[ok]
        # where walls overlap, the pixel takes the tallest of them and goes to the first tile in reading order,
        # so a boundary wall's tile keeps its whole footprint and nothing is lost
        cur_o = wall_owner[ii, jj]
        wall_top[ii, jj] = np.maximum(wall_top[ii, jj], wtop)
        wall_owner[ii, jj] = np.where(cur_o < 0, own, np.minimum(cur_o, own))

    walled = wall_owner >= 0
    same = walled & (floor_owner == wall_owner)
    h = np.where(walled, np.maximum(wall_top, np.where(same, floor_h, 0.0)), floor_h)
    owner = np.where(walled, wall_owner, floor_owner).astype(np.int32)
    res_mm = rp * mpp
    _merge_pieces(owner, h, res_mm, usable, len(tiles))
    return Raster(height=h, owner=owner, rp=rp, pad=pad, mm_per_px=mpp, tiles=tiles)


def _tile_boxes(owner, nt):
    """Per tile index: (i0, i1, j0, j1) bounding box of its pixels, or None."""
    flat = owner.reshape(-1)
    present = np.flatnonzero(flat >= 0)
    ti = flat[present]
    ii, jj = np.divmod(present, owner.shape[1])
    i0 = np.full(nt, owner.shape[0]); i1 = np.full(nt, -1)
    j0 = np.full(nt, owner.shape[1]); j1 = np.full(nt, -1)
    np.minimum.at(i0, ti, ii); np.maximum.at(i1, ti, ii)
    np.minimum.at(j0, ti, jj); np.maximum.at(j1, ti, jj)
    return [None if i1[t] < 0 else (int(i0[t]), int(i1[t]) + 1, int(j0[t]), int(j1[t]) + 1) for t in range(nt)]


def _merge_pieces(owner, height, res_mm, usable, nt, passes=3) -> None:
    """Make each tile one piece where it can be (in place). Every 4-connected piece of a tile's pixels other than
    its biggest goes to the tile it touches most: always when its footprint is under MIN_PIECE_MM2 (a needle that
    a hex zigzag left on the wrong side of a seam; with no neighbour it is dropped), and for a bigger stray piece
    when the neighbour still fits the bed with it. A piece cut off by void with no neighbour stays (a room on its
    own is a real second piece)."""
    from scipy import ndimage

    min_px = MIN_PIECE_MM2 / (res_mm * res_mm)
    four = ndimage.generate_binary_structure(2, 1)
    ny, nx = owner.shape
    for _ in range(passes):
        changed = False
        boxes = _tile_boxes(owner, nt)
        for t in range(nt):
            if boxes[t] is None:
                continue
            i0, i1, j0, j1 = boxes[t]
            i0, i1, j0, j1 = max(0, i0 - 1), min(ny, i1 + 1), max(0, j0 - 1), min(nx, j1 + 1)
            crop = owner[i0:i1, j0:j1]
            lab, n = ndimage.label(crop == t, structure=four)
            if n <= 1:
                continue
            sizes = np.bincount(lab.reshape(-1))[1:]
            main = int(np.argmax(sizes)) + 1
            for k, sl in enumerate(ndimage.find_objects(lab), start=1):
                if k == main:
                    continue
                a0, a1 = max(0, sl[0].start - 1), min(crop.shape[0], sl[0].stop + 1)
                b0, b1 = max(0, sl[1].start - 1), min(crop.shape[1], sl[1].stop + 1)
                region = lab[a0:a1, b0:b1] == k
                ring = ndimage.binary_dilation(region, structure=four) & ~region
                nb = crop[a0:a1, b0:b1][ring]
                nb = nb[(nb >= 0) & (nb != t)]
                small = sizes[k - 1] < min_px
                if len(nb) == 0:
                    if small:
                        crop[a0:a1, b0:b1][region] = -1
                        height[i0:i1, j0:j1][a0:a1, b0:b1][region] = 0.0
                        changed = True
                    continue
                dest = int(np.bincount(nb).argmax())
                if not small and not _fits_with(owner, boxes[dest], (i0 + a0, i0 + a1, j0 + b0, j0 + b1),
                                                res_mm, usable):
                    continue
                crop[a0:a1, b0:b1][region] = dest
                changed = True
        if not changed:
            return


def _fits_with(owner, box, extra, res_mm, usable) -> bool:
    i0, i1, j0, j1 = box
    e0, e1, f0, f1 = extra
    w = (max(j1, f1) - min(j0, f0)) * res_mm
    h = (max(i1, e1) - min(i0, e0)) * res_mm
    return w <= usable[0] + 1e-6 and h <= usable[1] + 1e-6


# ---- heightfield to a closed mesh ----------------------------------------------------------------

def _runs(v):
    """Runs of equal values (not -1) along axis 1: (row, start, end, value), the run covering start..end-1."""
    ny, nx = v.shape
    p = np.full((ny, nx + 2), -1, dtype=np.int64)
    p[:, 1:-1] = v
    rows, ks = np.nonzero(p[:, 1:] != p[:, :-1])
    same = rows[:-1] == rows[1:]
    rr, s, e = rows[:-1][same], ks[:-1][same], ks[1:][same]
    val = v[rr, s]
    keep = val != -1
    return rr[keep], s[keep], e[keep], val[keep]


def _rects(v):
    """Rectangles of equal values (not -1): runs along each row merged down the rows.
    Returns (i0, i1, j0, j1, value)."""
    r, s, e, val = _runs(v)
    if len(r) == 0:
        z = np.zeros(0, dtype=np.int64)
        return z, z, z, z, z
    o = np.lexsort((r, val, e, s))
    r, s, e, val = r[o], s[o], e[o], val[o]
    new = np.ones(len(r), dtype=bool)
    new[1:] = (s[1:] != s[:-1]) | (e[1:] != e[:-1]) | (val[1:] != val[:-1]) | (r[1:] != r[:-1] + 1)
    first = np.flatnonzero(new)
    last = np.r_[first[1:], len(r)] - 1
    return r[first], r[last] + 1, s[first], e[first], val[first]


def fix_checkerboards(z):
    """Lower pixels until no 2x2 block has its two diagonal pixels both above the other two at some height
    (which would make an edge four faces share). Only ever lowers; returns a new array."""
    z = np.pad(np.asarray(z, dtype=np.int64), 1)
    while True:
        a, b, c, d = z[:-1, :-1], z[:-1, 1:], z[1:, 1:], z[1:, :-1]          # TL, TR, BR, BL
        m1 = np.minimum(a, c) > np.maximum(b, d)
        m2 = np.minimum(b, d) > np.maximum(a, c)
        if not (m1.any() or m2.any()):
            return z[1:-1, 1:-1].copy()
        ii, jj = np.nonzero(m1)
        av, cv = z[ii, jj], z[ii + 1, jj + 1]
        lo = np.maximum(z[ii, jj + 1], z[ii + 1, jj])
        ti = np.where(av <= cv, ii, ii + 1)
        tj = np.where(av <= cv, jj, jj + 1)
        np.minimum.at(z, (ti, tj), lo)
        ii, jj = np.nonzero(m2)
        bv, dv = z[ii, jj + 1], z[ii + 1, jj]
        lo = np.maximum(z[ii, jj], z[ii + 1, jj + 1])
        ti = np.where(bv <= dv, ii, ii + 1)
        tj = np.where(bv <= dv, jj + 1, jj)
        np.minimum.at(z, (ti, tj), lo)
        z[0, :] = z[-1, :] = 0
        z[:, 0] = z[:, -1] = 0


def heightfield_mesh(z, zvals_mm, res_mm, foreign=None, clearance_mm=0.0) -> Mesh:
    """The closed solid under the heightfield ``z`` (int levels into ``zvals_mm``, 0 = nothing, zvals_mm[0] == 0),
    one pixel ``res_mm`` square. Lattice corner (i, j) is at X = j * res_mm, Y = -i * res_mm. ``z`` must have no
    checkerboard (see `fix_checkerboards`). Edge-manifold by construction (see the module docstring).

    ``foreign`` (bool, like ``z``) marks empty pixels that belong to a neighbouring tile. The side faces against
    them (the seams) are moved inward by ``clearance_mm`` (under half a pixel), and so is every vertex on them, so
    the tiles seat with a gap; the topology does not change, and faces on the map border or against void stay."""
    z = np.asarray(z, dtype=np.int64)
    zvals = np.asarray(zvals_mm, dtype=np.float64)
    ny, nx = z.shape
    nz = len(zvals)
    if foreign is None or clearance_mm <= 0:
        foreign = np.zeros_like(z, dtype=bool)
        clearance_mm = 0.0
    foreign = np.asarray(foreign, dtype=bool) & (z == 0)
    if not 0 <= clearance_mm < res_mm / 2:
        raise PrintError(f"clearance_mm must be under half a raster pixel ({res_mm / 2:.3f} mm)")
    corners, outward = [], []

    # top and bottom faces
    i0, i1, j0, j1, val = _rects(np.where(z > 0, z, -1))
    corners.append(np.stack([np.stack([i0, j0, val], 1), np.stack([i0, j1, val], 1),
                             np.stack([i1, j1, val], 1), np.stack([i1, j0, val], 1)], 1))
    outward.append(np.tile([0.0, 0.0, 1.0], (len(i0), 1)))
    i0, i1, j0, j1, val = _rects(np.where(z > 0, 0, -1))
    corners.append(np.stack([np.stack([i0, j0, val], 1), np.stack([i0, j1, val], 1),
                             np.stack([i1, j1, val], 1), np.stack([i1, j0, val], 1)], 1))
    outward.append(np.tile([0.0, 0.0, -1.0], (len(i0), 1)))

    # side faces on the vertical lattice lines j = k (between columns k-1 and k)
    zp = np.pad(z, ((0, 0), (1, 1)))
    fp = np.pad(foreign, ((0, 0), (1, 1)))
    left, right = zp[:, :-1], zp[:, 1:]                                         # (ny, nx + 1)
    fl, fr = fp[:, :-1], fp[:, 1:]
    seam_v = np.where((left > 0) & fr, -1, np.where((right > 0) & fl, 1, 0))  # X move of a seam: -1 own on left
    zown_v = np.maximum(left, right)
    code = np.where(left != right, (left * nz + right) * 2 + (seam_v != 0), -1)  # a seam is its own run
    k, a0, a1, cv = _runs(code.T.copy())                                        # rows = k, along i
    cv = cv // 2
    lv, rv = cv // nz, cv % nz
    lo, hi = np.minimum(lv, rv), np.maximum(lv, rv)
    corners.append(np.stack([np.stack([a0, k, lo], 1), np.stack([a1, k, lo], 1),
                             np.stack([a1, k, hi], 1), np.stack([a0, k, hi], 1)], 1))
    sx = np.where(lv > rv, 1.0, -1.0)
    outward.append(np.stack([sx, np.zeros_like(sx), np.zeros_like(sx)], 1))

    # side faces on the horizontal lattice lines i = k (between rows k-1 and k; Y = -i, so row k-1 is +Y)
    zp = np.pad(z, ((1, 1), (0, 0)))
    fp = np.pad(foreign, ((1, 1), (0, 0)))
    up, down = zp[:-1, :], zp[1:, :]                                            # (ny + 1, nx)
    fu, fd = fp[:-1, :], fp[1:, :]
    seam_h = np.where((up > 0) & fd, 1, np.where((down > 0) & fu, -1, 0))      # Y move: +1 own above (Y up)
    zown_h = np.maximum(up, down)
    code = np.where(up != down, (up * nz + down) * 2 + (seam_h != 0), -1)
    k, a0, a1, cv = _runs(code)
    cv = cv // 2
    uv, dv = cv // nz, cv % nz
    lo, hi = np.minimum(uv, dv), np.maximum(uv, dv)
    corners.append(np.stack([np.stack([k, a0, lo], 1), np.stack([k, a1, lo], 1),
                             np.stack([k, a1, hi], 1), np.stack([k, a0, hi], 1)], 1))
    sy = np.where(uv > dv, -1.0, 1.0)
    outward.append(np.stack([np.zeros_like(sy), sy, np.zeros_like(sy)], 1))

    C = np.concatenate(corners).astype(np.int64)                               # (F, 4, 3): i, j, z
    out_n = np.concatenate(outward)
    nf = len(C)
    if nf == 0:
        raise PrintError("nothing to build: the heightfield is empty")
    NI, NJ, NZ = ny + 1, nx + 1, nz
    off = NI * NJ * NZ

    def enc(p, axis):
        i, j, zz = p[..., 0], p[..., 1], p[..., 2]
        if axis == 0:            # along j: line (i, z)
            return (i * NZ + zz) * NJ + j
        if axis == 1:            # along i: line (j, z)
            return (j * NZ + zz) * NI + i + off
        return (i * NJ + j) * NZ + zz + 2 * off       # along z: line (i, j)

    pts = C.reshape(-1, 3)
    canon = enc(pts, 2)
    ukeys, first = np.unique(canon, return_index=True)
    upts = pts[first]                                                           # vertex id = index in ukeys
    nv = len(upts)
    lookup_keys = np.concatenate([enc(upts, 0), enc(upts, 1), enc(upts, 2)])
    lookup_vid = np.tile(np.arange(nv), 3)
    o = np.argsort(lookup_keys, kind="stable")
    lookup_keys, lookup_vid = lookup_keys[o], lookup_vid[o]

    A = C                                                                       # edge m: corner m -> m + 1
    B = np.roll(C, -1, axis=1)
    diff = B - A
    axis = np.where(diff[..., 1] != 0, 0, np.where(diff[..., 0] != 0, 1, 2))   # (F, 4)
    ka = np.where(axis == 0, enc(A, 0), np.where(axis == 1, enc(A, 1), enc(A, 2)))
    kb = np.where(axis == 0, enc(B, 0), np.where(axis == 1, enc(B, 1), enc(B, 2)))
    kmin, kmax = np.minimum(ka, kb).reshape(-1), np.maximum(ka, kb).reshape(-1)
    left_i = np.searchsorted(lookup_keys, kmin, side="right")
    right_i = np.searchsorted(lookup_keys, kmax, side="left")
    count = np.maximum(right_i - left_i, 0)
    inc = (kb > ka).reshape(-1)
    start_vid = np.searchsorted(ukeys, enc(A, 2).reshape(-1))

    seq = 1 + count                                                             # per edge: start + interior
    total = int(seq.sum())
    edge_of = np.repeat(np.arange(len(seq)), seq)
    eoff = np.concatenate([[0], np.cumsum(seq)[:-1]])
    pos = np.arange(total) - eoff[edge_of]
    m = pos - 1
    src = np.where(inc[edge_of], left_i[edge_of] + m, right_i[edge_of] - 1 - m)
    flat = np.where(pos == 0, start_vid[edge_of], lookup_vid[np.clip(src, 0, len(lookup_vid) - 1)])

    nb = seq.reshape(nf, 4).sum(axis=1)                                         # boundary length per face
    fo = np.concatenate([[0], np.cumsum(nb)])
    quad = nb == 4
    qf = np.flatnonzero(quad)
    b = fo[qf]
    tris = [np.stack([flat[b], flat[b + 1], flat[b + 2]], 1), np.stack([flat[b], flat[b + 2], flat[b + 3]], 1)]
    tri_face = [qf, qf]
    pf = np.flatnonzero(~quad)
    centre_id = nv + np.arange(len(pf))
    if len(pf):
        lens = nb[pf]
        face_of = np.repeat(np.arange(len(pf)), lens)
        start = fo[pf][face_of]
        p = start + (np.arange(int(lens.sum())) - np.concatenate([[0], np.cumsum(lens)[:-1]])[face_of])
        nxt = np.where(p + 1 == (start + lens[face_of]), start, p + 1)
        tris.append(np.stack([centre_id[face_of], flat[p], flat[nxt]], 1))
        tri_face.append(pf[face_of])
    faces = np.concatenate(tris)
    tri_face = np.concatenate(tri_face)

    def to_mm(p):
        p = np.asarray(p, dtype=np.float64)
        return np.stack([p[..., 1] * res_mm, -p[..., 0] * res_mm, zvals[p[..., 2].astype(np.int64)]], -1)

    grid_mm = to_mm(upts)
    pos_mm = grid_mm
    corner_vid = None
    if len(pf):
        corner_vid = np.searchsorted(ukeys, enc(C[pf], 2))                     # (P, 4)
        pos_mm = np.concatenate([grid_mm, grid_mm[corner_vid].mean(axis=1)])
    pp = pos_mm[faces]                                       # orientation from the exact, axis-aligned shape
    nrm = np.cross(pp[:, 1] - pp[:, 0], pp[:, 2] - pp[:, 0])
    flip = (nrm * out_n[tri_face]).sum(axis=1) < 0
    faces[flip] = faces[flip][:, [0, 2, 1]]
    if clearance_mm > 0 and (seam_v.any() or seam_h.any()):
        vi, vj, vz = upts[:, 0], upts[:, 1], upts[:, 2]
        dx = np.zeros(nv, dtype=np.int64)
        dy = np.zeros(nv, dtype=np.int64)
        for d in (-1, 0):
            # vertical lines: seam_v[row segment, line]; the vertex at corner row vi touches segments vi-1 and vi
            seg = vi + d
            ok = (seg >= 0) & (seg < ny)
            sg = np.where(ok, seam_v[np.clip(seg, 0, ny - 1), vj], 0)
            zo = zown_v[np.clip(seg, 0, ny - 1), vj]
            dx = np.where((dx == 0) & (sg != 0) & (vz <= zo), sg, dx)
            # horizontal lines: seam_h[line, column segment]; the vertex at corner column vj touches vj-1 and vj
            seg = vj + d
            ok = (seg >= 0) & (seg < nx)
            sg = np.where(ok, seam_h[vi, np.clip(seg, 0, nx - 1)], 0)
            zo = zown_h[vi, np.clip(seg, 0, nx - 1)]
            dy = np.where((dy == 0) & (sg != 0) & (vz <= zo), sg, dy)
        moved = grid_mm.copy()
        moved[:, 0] += dx * clearance_mm
        moved[:, 1] += dy * clearance_mm
        pos_mm = moved if corner_vid is None else np.concatenate([moved, moved[corner_vid].mean(axis=1)])
    return Mesh(positions=pos_mm.astype(np.float32), normals=np.zeros((len(pos_mm), 3), dtype=np.float32),
                uvs=None, colors=None, indices=faces.astype(np.uint32), material="print")


# ---- tiles --------------------------------------------------------------------------------------

def build_print_tiles(layout, level=None, *, cell_mm=CELL_MM, base_mm=None, wall_mm=None, wall_thickness_mm=None,
                      bed=BED_MM, margin_mm=MARGIN_MM, step_mm=None, clearance_mm=CLEARANCE_MM,
                      notes=None) -> list[Tile]:
    """The level (a dict, an id, or None for the first) as print tiles, each one closed solid in mm that fits
    ``bed`` minus ``margin_mm`` on every side. Options as in `resolve_options` (base, wall height and thickness
    scale with ``cell_mm`` unless given; ``step_mm`` defaults to ``cell_mm``; ``clearance_mm`` sets back every
    seam with a neighbouring tile). A tile with nothing to print (only void cells) is left out, with a line in
    ``notes`` when given."""
    o = resolve_options(cell_mm, base_mm, wall_mm, wall_thickness_mm, bed, margin_mm, step_mm, clearance_mm)
    ras = level_raster(layout, level, **o)
    usable = (o["bed"][0] - 2 * margin_mm, o["bed"][1] - 2 * margin_mm)
    res_mm = ras.rp * ras.mm_per_px
    out = []
    owner = ras.owner
    ny, nx = owner.shape
    boxes = _tile_boxes(owner, len(ras.tiles))
    for ti, (tr, tc, (c0, c1), (r0, r1)) in enumerate(ras.tiles):
        name = f"tile_{tr}_{tc}"
        cells = [(c, r) for r in range(r0, r1) for c in range(c0, c1)]
        if boxes[ti] is None:
            if notes is not None:
                notes.append(f"note: {name} has nothing to print (void cells only); not written")
            continue
        ia, ib, ja, jb = boxes[ti]
        ia, ib, ja, jb = max(0, ia - 1), min(ny, ib + 1), max(0, ja - 1), min(nx, jb + 1)   # see the neighbours
        own = owner[ia:ib, ja:jb]
        sub = np.where(own == ti, ras.height[ia:ib, ja:jb], 0.0)
        um = np.rint(sub * 1000.0).astype(np.int64)                     # micrometres: exact equal heights
        levels_um, zi = np.unique(um, return_inverse=True)
        zi = zi.reshape(um.shape)
        if levels_um[0] != 0:                                            # no empty pixel in the box
            levels_um = np.concatenate([[0], levels_um])
            zi = zi + 1
        zi = fix_checkerboards(zi)
        mesh = heightfield_mesh(zi, levels_um / 1000.0, res_mm, foreign=(own >= 0) & (own != ti),
                                clearance_mm=o["clearance_mm"])
        pos = mesh.positions.astype(np.float64)
        # lattice corner (ia, ja) of the tile box sits at map px ((ja - pad) * rp, (ia - pad) * rp)
        x0_mm = (ja - ras.pad) * ras.rp * ras.mm_per_px
        y0_mm = (ia - ras.pad) * ras.rp * ras.mm_per_px
        lo = pos.min(axis=0)
        pos -= [lo[0], lo[1], 0.0]
        size = tuple(float(v) for v in pos.max(axis=0))
        mesh.positions = pos.astype(np.float32)
        origin = (x0_mm + float(lo[0]), y0_mm - float(lo[1]) - size[1])
        if size[0] > usable[0] + 1e-6 or size[1] > usable[1] + 1e-6:
            raise PrintError(f"{name} is {size[0]:.1f} x {size[1]:.1f} mm, more than the {usable[0]:g} x "
                             f"{usable[1]:g} mm inside the bed's margin (a bug: tiles are planned to fit)")
        out.append(Tile(name=name, mesh=mesh, cells=cells, row=tr, col=tc, cols=(c0, c1), rows=(r0, r1),
                        size_mm=size, origin_mm=origin, volume_mm3=mesh_volume(mesh)))
    if not out:
        raise PrintError("nothing to print: the level has only void cells")
    return out


def check_tile(tile: Tile) -> meshcheck.ManifoldResult:
    return meshcheck.manifold(tile.mesh)


def mesh_volume(mesh) -> float:
    """Signed volume of a closed mesh (positive when its normals face out)."""
    p = np.asarray(mesh.positions, dtype=np.float64)
    p = p - p.mean(axis=0)
    t = p[np.asarray(mesh.indices, dtype=np.int64).reshape(-1, 3)]
    return float(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6.0)


def mesh_pieces(mesh) -> int:
    """How many pieces the mesh is: faces joined through shared edges (a touch at one vertex does not join)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    f = np.asarray(mesh.indices, dtype=np.int64).reshape(-1, 3)
    if len(f) == 0:
        return 0
    e = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    key = np.minimum(e[:, 0], e[:, 1]) * (int(f.max()) + 1) + np.maximum(e[:, 0], e[:, 1])
    face = np.tile(np.arange(len(f)), 3)
    o = np.argsort(key, kind="stable")
    key, face = key[o], face[o]
    same = key[1:] == key[:-1]
    a, b = face[:-1][same], face[1:][same]
    g = coo_matrix((np.ones(len(a), np.int8), (a, b)), shape=(len(f), len(f)))
    return int(connected_components(g, directed=False)[0])


def _describe(res: meshcheck.ManifoldResult) -> str:
    parts = [(res.open_edges, "open edges"), (res.nonmanifold_edges, "edges shared by 3+ faces"),
             (res.degenerate_faces, "degenerate faces"), (res.inconsistent_edges, "flipped faces"),
             (res.inverted_shells, "inside-out shells")]
    return ", ".join(f"{n} {what}" for n, what in parts if n) or "not closed"


def repair_with_blender(tile: Tile, work: Path) -> tuple:
    """Run scripts/blender/repair_stl.py on the tile (fill holes, union of its parts, a voxel remesh at
    REPAIR_VOXEL_MM, then flat areas merged). Returns (the repaired mesh, "") or (None, why)."""
    from . import stl, tools

    if tools.blender() is None:
        return None, f"{tools.missing_message()}, so it could not be repaired"
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    src, dst = work / f"{tile.name}.broken.stl", work / f"{tile.name}.repaired.stl"
    try:
        stl.write_stl(tile.mesh, src)
        proc = tools.run_blender(REPAIR_SCRIPT, [src, dst, REPAIR_VOXEL_MM, REPAIR_ADAPTIVITY],
                                 timeout_s=REPAIR_TIMEOUT_S)
        if proc.returncode != 0 or not dst.is_file():
            tail = [ln for ln in (proc.stderr or "").splitlines() if ln.strip()][-1:]
            return None, "the Blender repair failed" + (f" ({tail[0].strip()})" if tail else "")
        try:
            p, f = stl.read_stl(dst)
        except (OSError, ValueError):
            return None, "the Blender repair wrote no readable STL"
        if len(f) == 0:
            return None, "the Blender repair left nothing"
        return Mesh(positions=p, normals=np.zeros_like(p), uvs=None, colors=None, indices=f, material="print"), ""
    finally:
        for q in (src, dst):                     # the work copies are not kept (a broken tile can be big)
            try:
                q.unlink()
            except OSError:
                pass


def _repair_problem(tile: Tile, fixed: Mesh) -> str:
    """Why a repaired mesh cannot stand in for the tile ("" when it can)."""
    again = meshcheck.manifold(fixed)
    if not again.ok:
        return f"still not closed after the Blender repair ({_describe(again)})"
    n = len(np.asarray(fixed.indices).reshape(-1, 3))
    if n > REPAIR_MAX_TRIANGLES:
        return (f"the Blender repair gave {n:,} triangles, more than the {REPAIR_MAX_TRIANGLES:,} a slicer takes "
                "comfortably, so it was not used")
    vol = mesh_volume(fixed)
    if tile.volume_mm3 > 0 and abs(vol - tile.volume_mm3) > REPAIR_VOLUME_TOL * tile.volume_mm3:
        return (f"the Blender repair gave {vol:.0f} mm3 instead of {tile.volume_mm3:.0f} mm3 (more than "
                f"{REPAIR_VOLUME_TOL:.1%} off), so it was not used")
    p = np.asarray(fixed.positions, dtype=np.float64)
    want_hi = np.asarray(tile.size_mm, dtype=np.float64)
    off = max(float(np.abs(p.min(axis=0)).max()), float(np.abs(p.max(axis=0) - want_hi).max()))
    if off > REPAIR_VOXEL_MM + 1e-6:
        return (f"the Blender repair moved the tile's bounds by {off:.2f} mm (more than one "
                f"{REPAIR_VOXEL_MM:g} mm voxel), so it was not used")
    return ""


def checked_tiles(tiles, work: Path, notes: list) -> list[Tile]:
    """Every tile through `meshcheck.manifold`; a failing tile is repaired with Blender when it is present and
    checked again (closed, at most REPAIR_MAX_TRIANGLES, volume within REPAIR_VOLUME_TOL, bounds within one
    voxel). Raises PrintError naming the first tile that is still not a usable closed solid."""
    for tile in tiles:
        res = check_tile(tile)
        if res.ok:
            continue
        fixed, why = repair_with_blender(tile, work)
        if fixed is not None:
            why = _repair_problem(tile, fixed)
        if fixed is None or why:
            raise PrintError(f"{tile.name} is not a closed solid ({_describe(res)}); {why}; nothing was written")
        tile.mesh = fixed
        tile.repaired = True
        notes.append(f"note: {tile.name} was not a closed solid ({_describe(res)}); repaired with Blender "
                     f"(holes filled, a {REPAIR_VOXEL_MM:g} mm voxel remesh, flat areas merged: "
                     f"{len(np.asarray(fixed.indices).reshape(-1, 3)):,} triangles)")
    return tiles


# ---- the export target ---------------------------------------------------------------------------

def stl_level(lay, level_id=None) -> tuple[dict, list[str]]:
    """The level an STL run prints (one per run): the one named, else the first that is not a roof source.
    Returns (level, notes)."""
    from .export import find_level, is_roof_source

    if level_id is not None:
        return find_level(lay, level_id), []
    playable = [lv for lv in lay.levels if not is_roof_source(lay, lv)] or list(lay.levels)
    lv = playable[0]
    notes = []
    others = [o["id"] for o in playable[1:]]
    if others:
        notes.append(f"note: printing level {lv['id']} (one level per run); for the others run again with "
                     + ", ".join(f"--level {i}" for i in others))
    return lv, notes


def stl_folder(lay, level_id=None) -> str:
    """The target folder (relative to --out): always ``stl``. One listing there owns every level's files, so a
    layout that goes from one level to several (or back) has its old files cleaned up by the same rules."""
    return "stl"


def level_subfolder(lay, level) -> str:
    """Where a level's tiles go inside ``stl``: "" for a one-level layout, else the level's safe id."""
    from .export import level_stems

    suffix = level_stems(lay)[level["id"]]
    return suffix[1:] if suffix else ""


def _final_folder(out: Path) -> Path | None:
    """The installed ``stl`` folder for a staging folder ``<--out>/.stl-export-*/out`` (None for any other)."""
    out = Path(out)
    if out.name == "out" and out.parent.name.startswith(".stl-export-"):
        return out.parent.parent / "stl"
    return None


def _carry_other_levels(lay, level, out: Path, final: Path | None) -> tuple[list[str], list[str]]:
    """Copy the other levels' files from the last export into the staging folder, so this run (one level) keeps
    them. Only files the listing owns and that are unchanged are carried; the others are left to the export's
    stale-file rules. Returns (carried paths, kept paths: stale ones that changed since and so stay as they are)."""
    import shutil

    from . import export

    if final is None:
        return [], []
    owned = export.owned_files("stl", final)
    mine = level_subfolder(lay, level)
    others = {level_subfolder(lay, lv) for lv in lay.levels} - {mine, ""}
    carried = []
    for rel in sorted(owned):
        rec = owned[rel]
        if rec == "listing":
            continue
        top = rel.split("/", 1)[0] if "/" in rel else ""
        if top in others and export._unchanged(final / rel, rec):
            (out / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(final / rel, out / rel)
            carried.append(rel)
    return carried, []


def _kept_files(final: Path | None, new: set) -> list[str]:
    """The stale files the export will keep because they changed since it wrote them (same rule as `_commit`)."""
    from . import export

    if final is None:
        return []
    owned = export.owned_files("stl", final)
    return [r for r in sorted(owned)
            if owned[r] != "listing" and r.lower() not in new and not export._unchanged(final / r, owned[r])]


MIN_PRINTABLE_MM = 0.8        # under this a base or wall is thinner than two lines of a 0.4 mm nozzle
MANY_TILES = 100
TINY_CELL_MM = 5.0            # under this a cell is smaller than any miniature base
HUGE_CELL_MM = 100.0          # over this the raster has thousands of pixels a cell and the export is slow


def _mm(value) -> str:
    """A length in mm for PRINT.md, rounded to 0.1 (no printer resolves finer)."""
    return f"{round(float(value), 1):g}"


def print_warnings(opts, tile_count) -> list[str]:
    """Notes for a model that will print badly: a base or wall under 0.8 mm, or more than 100 tiles."""
    out = []
    if opts["base_mm"] < MIN_PRINTABLE_MM:
        out.append(f"note: the base is {opts['base_mm']:.2f} mm thick, under {MIN_PRINTABLE_MM} mm: it may not print; "
                   "use a larger --cell-mm")
    if opts["wall_thickness_mm"] < MIN_PRINTABLE_MM:
        out.append(f"note: the walls are {opts['wall_thickness_mm']:.2f} mm thick, under {MIN_PRINTABLE_MM} mm: they "
                   "may not print; use a larger --cell-mm")
    if opts["cell_mm"] < TINY_CELL_MM or opts["cell_mm"] > HUGE_CELL_MM:
        side = "under" if opts["cell_mm"] < TINY_CELL_MM else "over"
        limit = TINY_CELL_MM if opts["cell_mm"] < TINY_CELL_MM else HUGE_CELL_MM
        out.append(f"note: --cell-mm {opts['cell_mm']:g} is {side} {limit:g} mm, an unusual size for a miniature map; "
                   f"the print raster is rounded to {raster_pitch_mm(opts['cell_mm']):.3f} mm (the cell split into "
                   f"{round(opts['cell_mm'] / raster_pitch_mm(opts['cell_mm']))} equal pixels)")
    if tile_count > MANY_TILES:
        out.append(f"note: this map is {tile_count} tiles; a larger --bed or a smaller map would mean fewer pieces to "
                   "print and join")
    return out


def _print_md(lay, level, tiles, opts, notes, kept=()) -> str:
    g = lay.grid
    t = opts
    by_pos = {(tl.row, tl.col): tl for tl in tiles}
    nrow = max(tl.row for tl in tiles)
    ncol = max(tl.col for tl in tiles)
    lines = [f"# Printing {lay.name}", "",
             f"Level `{level['id']}` ({level.get('name', '')}), {g.type} grid of {g.cols} x {g.rows} cells. "
             "Units are millimetres.", "",
             "| Setting | Value |", "|---|---|",
             f"| Cell size | {_mm(t['cell_mm'])} mm ({'side' if g.type == 'square' else 'flat to flat'}) |",
             f"| Base thickness | {_mm(t['base_mm'])} mm |",
             f"| Wall height | {_mm(t['wall_mm'])} mm above the floor (window sills {_mm(SILL_FRACTION * t['wall_mm'])} mm, "
             f"lips {_mm(LIP_FRACTION * t['wall_mm'])} mm) |",
             f"| Wall thickness | {_mm(t['wall_thickness_mm'])} mm |",
             f"| Step height | {_mm(t['step_mm'])} mm per `heights` step |",
             f"| Seam clearance | {t['clearance_mm']:g} mm on each tile's side of a seam ({2 * t['clearance_mm']:g} mm "
             "gap between neighbours; none on the map's own edges) |",
             f"| Bed | {t['bed'][0]:g} x {t['bed'][1]:g} mm, {t['margin_mm']:g} mm margin on every side |",
             f"| Tiles | {len(tiles)} ({nrow} rows x {ncol} columns) |", "",
             "## Print settings", "",
             "- Print every tile flat on its base, walls up. No supports are needed: nothing overhangs.",
             "- Layer height 0.2 mm. A brim is optional (it helps big flat tiles stay down; trim it before "
             "joining tiles).",
             f"- Walls are {_mm(t['wall_thickness_mm'])} mm thick: at least {max(1, int(t['wall_thickness_mm'] / 0.45))} "
             "lines with a 0.4 mm nozzle.", "",
             "## Tile map", "",
             "As the map is seen from above (top row first). Lay the tiles out like this; their edges follow the "
             "cell lines" + (" (the hex zigzag, so each tile only fits in its own place)" if g.type != "square"
                             else "") + ".", ""]
    lines.append("| | " + " | ".join(f"column {c}" for c in range(1, ncol + 1)) + " |")
    lines.append("|---" * (ncol + 1) + "|")
    for r in range(1, nrow + 1):
        cells = [by_pos[(r, c)].name if (r, c) in by_pos else "(empty)" for c in range(1, ncol + 1)]
        lines.append(f"| row {r} | " + " | ".join(cells) + " |")
    lines += ["", "## Tiles", "",
              "Tile numbers (tile_ROW_COLUMN) start at 1; cell ranges are the layout's own column and row numbers, which "
              "start at 0 (both ends included). "
              "\"From the map's top-left\" is where the tile's corner sits, in mm to the right and down from the "
              "map's top-left corner; a negative number means the tile reaches past the map's edge there (half a "
              "wall's thickness, where a wall stands on the edge).", "",
              "| Tile | Cells (columns, rows) | Size x * y * z (mm) | From the map's top-left (mm) | Triangles |",
              "|---|---|---|---|---|"]
    for tl in tiles:
        sx, sy, sz = tl.size_mm
        pieces = tl.pieces
        lines.append(f"| {tl.name}.stl | {tl.cols[0]}-{tl.cols[1] - 1}, {tl.rows[0]}-{tl.rows[1] - 1} "
                     f"| {sx:.1f} x {sy:.1f} x {sz:.1f} | {tl.origin_mm[0]:.1f}, {tl.origin_mm[1]:.1f} "
                     f"| {len(np.asarray(tl.mesh.indices).reshape(-1, 3))}"
                     f"{' (repaired)' if tl.repaired else ''}{f' ({pieces} pieces)' if pieces > 1 else ''} |")
    lines += ["", "## How the tiles join", "",
              "- A wall on the line between two tiles is printed once, on the tile that comes first in reading "
              "order (the upper tile, or the left one). It stands half over the neighbour's edge, and the "
              "neighbour's floor is cut back by half the wall's thickness to make room.",
              f"- Every seam is set back by {t['clearance_mm']:g} mm on each side, so the tiles seat without "
              "sanding. The map's own edges are not set back.",
              "- Doors are gaps in the walls, windows are walls cut down to the sill, and terrain edges are low "
              "lips. On outdoor and district maps the map's border walls are lips too.",
              "- Solid rock is a full-height block only next to a floor; deeper rock is the base only (saves "
              "plastic).",
              "- Water and rubble print flat at floor level.",
              "- A tile in several pieces has parts cut off by empty (void) cells; print them all."]
    if kept:
        lines += ["", "## Kept from an earlier export (changed by you)", "",
                  "These files are left as they are and are not part of this export; do not print them with it.", ""]
        lines += [f"- `{k}`" for k in kept]
    if notes:
        lines += ["", "## Notes", ""] + [f"- {n.removeprefix('note: ')}" for n in notes]
    return "\n".join(lines) + "\n"


def write_stl_package(lay, layout_path, out: Path, level_id=None, work=None, options=None) -> list[str]:
    """Write the level's ``tile_<r>_<c>.stl`` files and ``PRINT.md`` into ``out`` (the staging folder of the
    ``stl`` target), in the level's sub-folder when the layout has several levels, and carry the other levels'
    unchanged files from the last export so they stay. Returns notes. Raises PrintError when a tile is not a
    closed solid and cannot be repaired."""
    from . import stl
    from .export import OWNED_LIST

    out = Path(out)
    opts = resolve_options(**{k: v for k, v in (options or {}).items() if v is not None})
    level, notes = stl_level(lay, level_id)
    tile_notes: list[str] = []
    tiles = build_print_tiles(lay, level, notes=tile_notes, **opts)
    notes += tile_notes
    notes += print_warnings(opts, len(tiles))
    checked_tiles(tiles, Path(work) if work is not None else out.parent / "work", notes)
    sub = level_subfolder(lay, level)
    folder = out / sub if sub else out
    folder.mkdir(parents=True, exist_ok=True)
    for tl in tiles:
        stl.write_stl(tl.mesh, folder / f"{tl.name}.stl")
    final = _final_folder(out)
    carried, _ = _carry_other_levels(lay, level, out, final)
    if carried:
        tops = sorted({c.split("/", 1)[0] for c in carried})
        notes.append(f"note: the other levels' tiles from their earlier runs are kept ({', '.join(tops)})")
    mine = [f"{sub + '/' if sub else ''}{tl.name}.stl" for tl in tiles] + [f"{sub + '/' if sub else ''}PRINT.md"]
    new = {r.lower() for r in mine + carried + [OWNED_LIST]}
    kept = _kept_files(final, new)
    (folder / "PRINT.md").write_bytes(_print_md(lay, level, tiles, opts, notes, kept).encode("utf-8"))
    return notes

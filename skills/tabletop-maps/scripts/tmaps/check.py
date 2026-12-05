"""``check`` and ``overlay``: do a painted map's walls line up with the layout, and is its size exact?

Edge strength is a Gaussian-derivative gradient magnitude on luminance (sigma = max(1, px/15), so it scales with the
cell size), computed once for the whole image in float32 row bands. For cells of 140 px or more the luminance is first
block-averaged by an integer factor, with the geometry scaled to match. Each wall segment is sampled along its length
at about 1 px spacing; at each point the strongest magnitude in a perpendicular band of +-ON_BAND_CELLS * px counts. A
segment's ratio is its mean strength on the wall over the same statistic on two copies shifted perpendicular by
+-px/3 (its own neighbourhood, so textured art cannot inflate it; floored, and 1.0 when both are flat).

On hex grids the segments of one boundary run (joined at corners that only they share, same kind) are scored as one
unit: sampled along the whole polyline, with the band centred on its smoothed path (a moving average over
HEX_RUN_SMOOTH_CELLS) and the off copies HEX_RUN_OFF_CELLS away. Every segment of a run gets the run's ratio.

The wall score is the median ratio (square: of segments; hex: of runs, each weighted by its length). The weak
fraction is the weak wall length over the counted wall length. A map passes when size is exact, the score reaches
WALL_PASS_SCORE and the weak fraction is at most MAX_WEAK_FRACTION. Walls are not judged (pass on size, with
walls_judged False) when there are none, when they total under MIN_COUNTED_CELLS or MIN_SCORED_SEGMENTS, or on
hex-pointy grids while JUDGE_HEX_POINTY is off.

Counted kinds: wall and secret. Doors and windows are scored apart and reported in notes only (painted doors often
read as gaps). Terrain is ignored. Segments lying on the image border are left out: there is nothing outside the
art to contrast with. Everything is vectorised: no per-pixel Python loops. 16-bit, integer and float art is scaled to
0-255 first; 1-bit art is too coarse to check reliably.
"""
from __future__ import annotations

import contextlib
import math
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

from . import guides, layout as layout_mod

# TUNING (Task 10 fix round 1; synthetic art, 16x12 cells, px 70 and 140, three grids; Task 14 retunes on real paint).
# Cells are "median ratio / weak fraction" (plain = blur + noise 5; tex = + 5x5 texture blocks up to 20 + JPEG q60).
#   aligned, sharp (140 grey levels, blur 1.5)   plain 16-22 / 0%    tex 7.7-15.7 / 0%
#   aligned, soft (contrast 35, blur 3)          plain 6.0-14.9      tex 1.85-4.3 / 0-4%
#   aligned, thick x2 / x3 / x5 of guide width   plain 12-15 / 7-9 / 3.0-3.2   tex the same within 10%
#   aligned, one-sided (wall at a mass step)     plain 66-115        tex 16.7-32.5
#   offset 2 / 5 / 7 / 10 px (diagonal)          px70 9 / 3.5 / 2.3 / 1.9    px140 19 / 11 / 7.7 / 4.6 (tex ~10-20% lower)
#   scale 1.005 (top-left crop)                  5.2-13.1 / 0%
#   half a cell shifted                          square 0.05-0.2, hex 0.4-0.85, weak fraction 70-100%
#   left 45% shifted half a cell                 median 4-20 (passes) but weak fraction 26-50%: fails on the fraction
#   flat grey                                    0.95-1.03, weak fraction 77-100%
#   low contrast (15 grey levels, blur 3)        plain 3.4-9.3; tex 1.2-1.3 at px70 (fails, "too faint to check")
# Aligned minimum 1.85 (soft, textured, px 70), half-cell-shifted maximum 0.85: a 2.2x gap. 1.5 sits 1.5x above the
# flat/noise level (~1.0) and under every aligned case above. Aligned weak fractions are at most 4%; the 45% case is 26%+.
#
# REAL PAINT (plan 7, Task 1; the plan-4 live-check maps and shifted copies; "score / weak share of wall length"):
#                     aligned     1/4 axis    1/4 diag    1/2 axis    1/2 diag    left 30% shifted 1/2
#   dungeon, colour   8.96 / 0%   1.48 / 48%  0.29 / 100% 1.07 / 48%  0.28 / 100% 8.59 / 13.5% (passes: not caught)
#   dungeon, control  3.18 / 0%   1.05 / 49%  0.46 / 99%  0.97 / 49%  0.60 / 100% 3.05 / 13.5% (passes: not caught)
#   dungeon, noobai   20.0 / 0%   (aligned only)
#   dungeon, progress 3.41 / 0%   (aligned only)
#   huge (196 segs)   2.06 / 13.4% (aligned only; its weakest walls sit on the layout, beside busy rock texture)
#   outdoor, hex-flat 4.80 / 0%   1.23 / 29%  1.25 / 42%  0.88 / 96%  0.63 / 94%  4.80 / 35%
#                     (hex-flat scored as runs; per segment the aligned map was 4.61 / 15%)
#   cave, hex-pointy  1.22        1.07        0.99        0.93        1.11        1.07        (1.10x gap: not judged)
#   crypt (4 segs)    1.26 / 50%  0.97 / 73%  0.86 / 100% 1.48 / 27%  1.35 / 0%   1.28 / 50%  (too few to judge)
#   house l0 / l1     1.27 / 49%, 3.93 / 19% (aligned only; both fail: the interior walls were never painted)
WALL_PASS_SCORE = 1.5
WEAK_SEGMENT_SCORE = 1.2
MAX_WEAK_FRACTION = 0.15     # of the counted wall length. Aligned real paint reaches 13.4% (huge) and the dungeon's
                             # left-30% shift is 13.5%: no limit separates them, so a ~30% partial shift is not
                             # caught. Synthetic aligned art is at most 4%; synthetic left-45% shifts are 26%+.

HEX_RUN_BAND_CELLS = 0.16    # half band on a run. Swept 0.125-0.35 (off 0.4-0.7, smooth 0-1, outdoor): 0.35 gives a
                             # 2.2x gap (aligned 3.11 vs 1/4 axis 1.44), 0.16 a 3.8x gap (4.80 vs 1.25), 0.125 4.1x;
                             # 0.16 keeps a little room for the smoothed path cutting the zigzag's corners.
HEX_RUN_OFF_CELLS = 0.6      # the run's off copies, either side
                             # (at band 0.16: off 0.4 2.7x, 0.5 3.4x, 0.6 3.8x, 0.7 3.8x).
HEX_RUN_SMOOTH_CELLS = 1.0   # moving-average window for a run's path (0.5 measured 4.6x, 1.0 3.8x: both separate).
MIN_SCORED_SEGMENTS = 8      # fewer counted wall segments: too few to judge (each moves the weak share a lot).
                             # Counted segments, not hex runs: one closed hex room is one run but many walls. Real maps:
                             # crypt 4 (out), house 17-18, dungeon 42, outdoor 142, cave 122, huge 196.
MIN_COUNTED_CELLS = 12.0     # under this much counted wall the score is noise. Real maps: crypt 26, house levels 43-45,
                             # cave 70, outdoor 82, dungeon 170, huge 718 cells.
JUDGE_HEX_POINTY = False     # the cave never separated. Over 228 settings (band, off, smoothing, plain or weighted
                             # median) the best whole-run gap was 1.25x; cutting runs into 2-4 cell pieces reached
                             # 1.50x but aligned art then scored 1.48 with 39% weak, so it would still fail. The rock
                             # outside is itself tiled in hexes, so the neighbourhood is as edgy as the wall.

ON_BAND_CELLS = 0.125        # on-wall half band, in cells: covers a painted wall up to about 0.2 cell thick
OFF_SHIFT_DIV = 3.0          # the "off" copies sit px / 3 either side of the segment
OFF_TRIM_DIV = 6.0           # ... and are trimmed by px / 6 at each end, so a hex corner's neighbour is not sampled
GRAD_SIGMA_DIV = 15.0        # gradient sigma = max(1, px / 15) (Ruling T13b suggested px/60: too fine for soft paint)
DOWNSAMPLE_PX = 70.0         # block-average by floor(px / 70) (1 below 140 px per cell)
FAINT_GREY_LEVELS = 20.0     # estimated step of the image's strongest edges below this (grey levels) is "too faint to check"
MAX_ART_PIXELS = 200_000_000  # local-ai-art's cap

COUNTED_KINDS = ("wall", "secret")
BORDER_TOL_PX = 1.0
FLOOR_FRACTION = 1e-3        # denominator floor, as a fraction of the image's maximum magnitude
FLOOR_ABS = 1e-6
BAND_ROWS = 1024
CHUNK_POINTS = 1_500_000     # sample points per map_coordinates call (bounds memory)

OVERLAY_COLORS = {"wall": (255, 0, 0), "door": (0, 255, 0), "window": (0, 0, 255),
                  "secret": (255, 0, 255), "terrain": (255, 255, 0)}
WEAK_COLOR = (255, 140, 0)
GRID_COLOR = (255, 255, 255)
GRID_ALPHA = 0.4
LIGHT_COLOR = (255, 214, 0)

_WIDE_MODES = ("I;16", "I;16L", "I;16B", "I;16N", "I", "F")


class CheckError(Exception):
    """Bad input to check/overlay: no art, unreadable art, unknown level."""


@dataclass
class CheckResult:
    ok: bool
    size_ok: bool
    wall_score: float | None
    wall_scores_by_segment: dict = field(default_factory=dict)   # {index into the level's walls: ratio}
    notes: list = field(default_factory=list)
    weak_segments: list = field(default_factory=list)            # indices below WEAK_SEGMENT_SCORE
    door_score: float | None = None
    window_score: float | None = None
    weak_fraction: float | None = None                           # weak wall length / counted wall length
    walls_judged: bool = True                                    # False: walls not scored for a pass (none, too
                                                                 # few, hex-pointy): passed on size alone.
                                                                 # Wrong-size art keeps True: size fails on its own

    def to_json(self) -> dict:
        return {"ok": self.ok, "size_ok": self.size_ok, "wall_score": self.wall_score,
                "weak_segments": self.weak_segments, "weak_fraction": self.weak_fraction,
                "door_score": self.door_score, "window_score": self.window_score, "notes": self.notes,
                "walls_judged": self.walls_judged}


# ---- finding the art --------------------------------------------------------------------------

def resolve_art(lay, layout_path, level_id=None, art=None) -> Path:
    """The painted map for a level: `--art`, else the level's ``map``, else ``art.map`` for the first level.

    A path recorded in the layout is relative to the layout file. Raises `CheckError` when there is none.
    """
    level = guides.find_level(lay, level_id)
    if art:
        return Path(art)
    rec = layout_mod.art_record(lay, level)
    if not rec:
        raise CheckError(f"no painted map for level {level['id']}: run paint or pass --art")
    p = Path(rec)
    return p if p.is_absolute() else Path(layout_path).resolve().parent / p


# ---- reading the art --------------------------------------------------------------------------

@contextlib.contextmanager
def _opened(art_path):
    """The art image, opened with Pillow's pixel cap lifted for the header (we apply our own 200 MP rule) and
    always closed."""
    old = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = None
    try:
        try:
            im = Image.open(art_path)
        except FileNotFoundError:
            raise CheckError(f"the painted map {art_path} does not exist") from None
        except Image.DecompressionBombError:
            raise CheckError("the painted map is too large to check (over 200 MP)") from None
        except OSError as e:
            reason = e.strerror if getattr(e, "errno", None) else "not a readable image"
            raise CheckError(f"cannot read the painted map {art_path} ({reason})") from None
        except ValueError:
            raise CheckError(f"cannot read the painted map {art_path} (not a readable image)") from None
    finally:
        Image.MAX_IMAGE_PIXELS = old
    try:
        yield im
    finally:
        im.close()


def _require_size_cap(im) -> None:
    if im.size[0] * im.size[1] > MAX_ART_PIXELS:
        raise CheckError(f"the painted map is {im.size[0]}x{im.size[1]}, over the 200 MP limit for checking")


def _wide_to_float(im) -> np.ndarray:
    arr = np.asarray(im).astype(np.float32)
    top = float(arr.max()) if arr.size else 0.0
    return arr * (255.0 / top) if top > 0 else arr


def _luminance(im) -> np.ndarray:
    """Luminance as a 2-D array on a 0-255 scale (uint8 for ordinary art, float32 for 16-bit, int and float art)."""
    try:
        if im.mode in _WIDE_MODES:
            return _wide_to_float(im)
        return np.asarray(im.convert("L"))
    except (OSError, ValueError) as e:
        raise CheckError(f"cannot read the painted map: {e}") from None


def _rgb8(im) -> Image.Image:
    """The art as 8-bit RGB for the overlay (16-bit, int and float art scaled, not clipped)."""
    try:
        if im.mode in _WIDE_MODES:
            return Image.fromarray(_wide_to_float(im).clip(0, 255).astype(np.uint8), "L").convert("RGB")
        return im.convert("RGB")
    except (OSError, ValueError) as e:
        raise CheckError(f"cannot read the painted map: {e}") from None


# ---- edge strength ----------------------------------------------------------------------------

def work_factor(px: float) -> int:
    """Integer block-average factor for the gradient: 1 below 140 px per cell, 2 up to 209, and so on."""
    return max(1, int(px // DOWNSAMPLE_PX))


def gradient_magnitude(lum: np.ndarray, sigma: float, factor: int = 1) -> np.ndarray:
    """Gaussian-derivative gradient magnitude, float32, in overlapping row bands.

    `factor` > 1 block-averages the luminance first (dropping a remainder of fewer than `factor` pixels).
    """
    if factor > 1:
        h, w = (lum.shape[0] // factor) * factor, (lum.shape[1] // factor) * factor
        lum = lum[:h, :w].reshape(h // factor, factor, w // factor, factor).mean(axis=(1, 3), dtype=np.float32)
    h = lum.shape[0]
    halo = int(math.ceil(4.0 * sigma)) + 1
    mag = np.empty(lum.shape, dtype=np.float32)
    for y0 in range(0, h, BAND_ROWS):
        y1 = min(h, y0 + BAND_ROWS)
        lo, hi = max(0, y0 - halo), min(h, y1 + halo)
        sub = lum[lo:hi].astype(np.float32)
        g = ndimage.gaussian_gradient_magnitude(sub, sigma, mode="nearest")
        mag[y0:y1] = g[y0 - lo:y1 - lo]
    return mag


def _segment_strengths(mag: np.ndarray, segs: list, half_band: float, shift: float = 0.0,
                       trim: float = 0.0) -> np.ndarray:
    """Mean over each segment of the band-maximum edge magnitude.

    `segs` is a list of ((ax, ay), (bx, by)) in `mag` pixels. `shift` moves the segment perpendicular to itself
    first; `trim` shortens it at both ends (skipped for a segment too short to keep a middle). Samples are clipped
    to the image.
    """
    n = len(segs)
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    seg = np.asarray(segs, dtype=np.float64).reshape(n, 4)
    ax, ay, bx, by = seg.T
    length = np.hypot(bx - ax, by - ay)
    if trim > 0:
        t = np.where(length > 2 * trim + 2, trim, 0.0)
        ux, uy = (bx - ax) / np.maximum(length, 1e-12), (by - ay) / np.maximum(length, 1e-12)
        ax, ay, bx, by = ax + ux * t, ay + uy * t, bx - ux * t, by - uy * t
        length = np.hypot(bx - ax, by - ay)
    counts = np.maximum(2, np.ceil(length).astype(np.int64) + 1)
    paths = []
    for i in range(n):
        t = np.arange(counts[i]) / (counts[i] - 1)
        dx, dy = bx[i] - ax[i], by[i] - ay[i]
        ln = max(length[i], 1e-12)
        paths.append((ax[i] + t * dx, ay[i] + t * dy, np.full(counts[i], -dy / ln), np.full(counts[i], dx / ln)))
    return _path_strengths(mag, paths, half_band, shift)


def _path_strengths(mag: np.ndarray, paths: list, half_band: float, shift: float = 0.0) -> np.ndarray:
    """Mean over each path of the band-maximum edge magnitude.

    A path is (x, y, nx, ny): sample points in `mag` pixels and the unit normal at each. The band runs from
    `shift - half_band` to `shift + half_band` along the normal. Samples are clipped to the image.
    """
    n = len(paths)
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    counts = np.array([len(p[0]) for p in paths], dtype=np.int64)
    offsets = np.arange(-half_band, half_band + 1e-9, 1.0)
    out = np.empty(n, dtype=np.float64)
    start = 0
    while start < n:           # whole paths per chunk, so each chunk reduces independently
        stop, total = start, 0
        while stop < n and (total == 0 or total + counts[stop] * len(offsets) <= CHUNK_POINTS):
            total += int(counts[stop]) * len(offsets)
            stop += 1
        c = counts[start:stop]
        first = np.cumsum(c) - c
        px_, py_, nx, ny = (np.concatenate([p[j] for p in paths[start:stop]]) for j in range(4))
        # pixel i is centred at i + 0.5, so a pixel-space point x reads array index x - 0.5
        xs = px_[:, None] + (offsets[None, :] + shift) * nx[:, None] - 0.5
        ys = py_[:, None] + (offsets[None, :] + shift) * ny[:, None] - 0.5
        vals = ndimage.map_coordinates(mag, [ys.ravel(), xs.ravel()], order=1, mode="nearest")
        per_point = vals.reshape(-1, len(offsets)).max(axis=1)
        out[start:stop] = np.add.reduceat(per_point, first) / c
        start = stop
    return out


def weighted_median(values, weights) -> float:
    """The value at half the total weight: each wall counts with its length."""
    v = np.asarray(values, dtype=np.float64)
    w = np.asarray(weights, dtype=np.float64)
    order = np.argsort(v, kind="stable")
    cum = np.cumsum(w[order])
    return float(v[order][np.searchsorted(cum, cum[-1] / 2)])


def _key(p) -> tuple[int, int]:
    """A wall end point to half a pixel, so ends written with rounding still meet."""
    return round(p[0] * 2), round(p[1] * 2)


def hex_runs(walls: list, idx: list) -> list[tuple[list, list, bool]]:
    """The counted hex walls `idx` joined into runs: (segment indices, polyline points, closed).

    Two segments join where they meet at a corner that only they share (among `idx`) and they are the same kind,
    so a run stops at a junction and at a change of kind. Every index is in exactly one run.
    """
    ends = {}
    for i in idx:
        for p in (walls[i]["a"], walls[i]["b"]):
            ends.setdefault(_key(p), []).append(i)
    used: set = set()

    def walk(i, pt):
        """Follow on from segment i out of its end `pt`; return [(index, far end point), ...]."""
        steps = []
        while True:
            at = ends.get(_key(pt), [])
            if len(at) != 2:
                return steps
            j = at[0] if at[1] == i else at[1]
            if j in used or walls[j]["kind"] != walls[i]["kind"]:
                return steps
            used.add(j)
            a, b = guides._pt(walls[j]["a"]), guides._pt(walls[j]["b"])
            far = b if _key(a) == _key(pt) else a
            steps.append((j, far))
            i, pt = j, far

    runs = []
    for i in idx:
        if i in used:
            continue
        used.add(i)
        a, b = guides._pt(walls[i]["a"]), guides._pt(walls[i]["b"])
        fwd = walk(i, b)
        back = walk(i, a)
        segs = [j for j, _ in reversed(back)] + [i] + [j for j, _ in fwd]
        pts = [p for _, p in reversed(back)] + [a, b] + [p for _, p in fwd]
        closed = len(segs) > 2 and _key(pts[0]) == _key(pts[-1])
        runs.append((segs, pts, closed))
    return runs


def _run_path(pts, closed: bool, smooth: float, trim: float = 0.0):
    """Sample points (about 1 px apart) on a polyline, moved onto its smoothed path, with the smoothed normal.

    `smooth` is the moving-average window in pixels (the hex zigzag rounds off as a painter rounds it); `trim`
    drops samples that close to either end of an open run (skipped when the run is too short to keep a middle).
    Returns (x, y, nx, ny) and the polyline's length.
    """
    p = np.asarray(pts, dtype=np.float64)
    d = np.diff(p, axis=0)
    p = p[np.concatenate([[True], np.hypot(d[:, 0], d[:, 1]) > 1e-9])]   # a repeated point has no direction
    if len(p) < 2:                       # nothing but zero-length pieces: one point with an arbitrary normal
        p = np.vstack([p[:1], p[:1] + [1e-6, 0.0]])
    d = np.diff(p, axis=0)
    seg = np.hypot(d[:, 0], d[:, 1])
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    total = float(cum[-1])
    n = max(2, int(math.ceil(total)) + 1)
    s = np.linspace(0.0, total, n)
    x, y = np.interp(s, cum, p[:, 0]), np.interp(s, cum, p[:, 1])
    j = np.clip(np.searchsorted(cum, s, side="right") - 1, 0, len(seg) - 1)
    tx, ty = d[j, 0] / seg[j], d[j, 1] / seg[j]
    win = max(1, int(round(smooth / (total / (n - 1)))))
    mode = "wrap" if closed else "nearest"
    x, y, tx, ty = (ndimage.uniform_filter1d(v, win, mode=mode) for v in (x, y, tx, ty))
    tl = np.maximum(np.hypot(tx, ty), 1e-12)
    nx, ny = -ty / tl, tx / tl
    if trim > 0 and not closed and total > 2 * trim + 2:
        keep = (s >= trim) & (s <= total - trim)
        x, y, nx, ny = x[keep], y[keep], nx[keep], ny[keep]
    return (x, y, nx, ny), total


def _on_border(a, b, size) -> bool:
    w, h = size
    t = BORDER_TOL_PX
    return ((a[0] <= t and b[0] <= t) or (a[0] >= w - t and b[0] >= w - t)
            or (a[1] <= t and b[1] <= t) or (a[1] >= h - t and b[1] >= h - t))


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


# ---- check ------------------------------------------------------------------------------------

def check(lay, art_path, level_id=None) -> CheckResult:
    level = guides.find_level(lay, level_id)
    want = lay.grid.size_px
    px = lay.grid.px
    with _opened(art_path) as im:
        have = im.size
        if have != want:
            return CheckResult(False, False, None,
                               notes=[f"art is {have[0]}x{have[1]} but the grid needs {want[0]}x{want[1]}"])
        _require_size_cap(im)
        mode = im.mode
        lum = _luminance(im)

    notes: list = []
    if mode == "1":
        notes.append("1-bit art is too coarse to check reliably; use a greyscale or colour map")
    walls = level.get("walls", [])
    counted, door_i, window_i, border, terrain = [], [], [], 0, 0
    for i, wl in enumerate(walls):
        a, b = guides._pt(wl["a"]), guides._pt(wl["b"])
        if a == b:
            continue
        kind = wl["kind"]
        if kind in COUNTED_KINDS:
            if _on_border(a, b, want):
                border += 1
            else:
                counted.append(i)
        elif kind == "door":
            door_i.append(i)
        elif kind == "window":
            window_i.append(i)
        elif kind == "terrain":
            terrain += 1
    if border:
        notes.append(f"{_plural(border, 'wall segment')} on the map border not scored "
                     f"(no outside to contrast with)")
    if terrain:
        notes.append(f"{_plural(terrain, 'terrain segment')} not scored")

    f = work_factor(px)
    px_w = px / f
    sigma = max(1.0, px_w / GRAD_SIGMA_DIV)
    mag = gradient_magnitude(lum, sigma, f)
    del lum
    floor = max(FLOOR_FRACTION * float(mag.max()), FLOOR_ABS)
    half_band = max(1.0, ON_BAND_CELLS * px_w)
    d = px_w / OFF_SHIFT_DIV
    trim = px_w / OFF_TRIM_DIV

    def strengths(idx):
        segs = []
        for i in idx:
            a, b = guides._pt(walls[i]["a"]), guides._pt(walls[i]["b"])
            segs.append(((a[0] / f, a[1] / f), (b[0] / f, b[1] / f)))
        on = _segment_strengths(mag, segs, half_band)
        off = (_segment_strengths(mag, segs, half_band, d, trim)
               + _segment_strengths(mag, segs, half_band, -d, trim)) / 2
        return on, off

    def ratio(on, off):
        r = on / np.maximum(off, floor)
        r[(on <= floor) & (off <= floor)] = 1.0   # no edge anywhere near (flat art): no evidence either way
        return r

    def ratios(idx):
        """Strength on each segment over its own neighbourhood: the same statistic on copies shifted +-px/3."""
        on, off = strengths(idx)
        return ratio(on, off), on

    def run_ratios(runs):
        """The same for whole hex runs, sampled on their smoothed path with the wider run band."""
        band = max(1.0, HEX_RUN_BAND_CELLS * px_w)
        shift = HEX_RUN_OFF_CELLS * px_w
        on_p, off_p = [], []
        for _, pts, closed in runs:
            pts = [(x / f, y / f) for x, y in pts]
            on_p.append(_run_path(pts, closed, HEX_RUN_SMOOTH_CELLS * px_w)[0])
            off_p.append(_run_path(pts, closed, HEX_RUN_SMOOTH_CELLS * px_w, trim)[0])
        on = _path_strengths(mag, on_p, band)
        off = (_path_strengths(mag, off_p, band, shift) + _path_strengths(mag, off_p, band, -shift)) / 2
        return ratio(on, off)

    def seg_len(i):
        a, b = guides._pt(walls[i]["a"]), guides._pt(walls[i]["b"])
        return math.hypot(b[0] - a[0], b[1] - a[1])

    by_seg: dict = {}
    wall_score = None
    weak: list = []
    weak_fraction = None
    ok = True
    judged = bool(counted)
    if counted:
        if lay.grid.type == "square":
            units = [[i] for i in counted]
            unit_r = ratios(counted)[0]
        else:
            runs = hex_runs(walls, counted)
            units = [segs for segs, _, _ in runs]
            unit_r = run_ratios(runs)
        unit_len = np.array([sum(seg_len(i) for i in u) for u in units])
        by_seg = {i: float(v) for u, v in zip(units, unit_r) for i in u}
        # square: the plain median of segments, as tuned; hex runs differ tenfold in length, so each counts with it
        wall_score = float(np.median(unit_r)) if lay.grid.type == "square" else weighted_median(unit_r, unit_len)
        weak_unit = unit_r < WEAK_SEGMENT_SCORE
        weak = sorted(i for u, w in zip(units, weak_unit) if w for i in u)
        total = float(unit_len.sum())
        weak_fraction = float(unit_len[weak_unit].sum()) / total
        cells = total / px
        if lay.grid.type == "hex-pointy" and not JUDGE_HEX_POINTY:
            judged = False
            notes.append("walls: can't judge hex-pointy walls (paint rounds their zigzag, and on real paint aligned "
                         "and shifted art score alike)")
            notes.append("passing on size alone: check by eye with overlay")
        elif cells < MIN_COUNTED_CELLS or len(counted) < MIN_SCORED_SEGMENTS:
            # segments, not hex runs: one closed hex room is a single run yet many walls of evidence
            judged = False
            notes.append(f"walls: too few to judge ({cells:.1f} cells)" if cells < MIN_COUNTED_CELLS
                         else f"walls: too few to judge ({_plural(len(counted), 'wall segment')}, {cells:.1f} cells)")
            notes.append(f"under {MIN_COUNTED_CELLS:g} cells or {MIN_SCORED_SEGMENTS} wall segments the score is not "
                         f"reliable; passing on size alone: check by eye with overlay")
        else:
            ok = wall_score >= WALL_PASS_SCORE and weak_fraction <= MAX_WEAK_FRACTION
    else:
        notes.append("no wall segments to score; passing on size alone")
    door_score = float(np.median(ratios(door_i)[0])) if door_i else None
    window_score = float(np.median(ratios(window_i)[0])) if window_i else None
    if door_score is not None:
        notes.append(f"doors ({len(door_i)}) score {door_score:.2f} (not counted: painted doors often show as gaps)")
    if window_score is not None:
        notes.append(f"windows ({len(window_i)}) score {window_score:.2f} (not counted)")
    if counted:
        if judged:
            notes.append(f"weak fraction {weak_fraction:.0%} of the wall length ({len(weak)} of {len(counted)} "
                         f"wall segments below {WEAK_SEGMENT_SCORE:g}; limit {MAX_WEAK_FRACTION:.0%})"
                         + (f": {', '.join(map(str, weak))}" if weak else ""))
        else:   # no limit and no segment list: an unjudged map has no verdict to explain
            notes.append(f"weak fraction {weak_fraction:.0%} of the wall length (not judged)")
        if not ok:
            if wall_score < WALL_PASS_SCORE:
                notes.append(f"wall score {wall_score:.2f} is below {WALL_PASS_SCORE:g}: the art's walls do not "
                             f"line up with the layout")
            else:
                notes.append(f"wall score {wall_score:.2f} passes but {weak_fraction:.0%} of the walls are weak "
                             f"(limit {MAX_WEAK_FRACTION:.0%}): part of the art does not line up with the layout")
            # a step of H grey levels peaks at H / (sigma * sqrt(2 pi)) in the gradient
            step = float(np.percentile(mag[::3, ::3], 99.9)) * sigma * math.sqrt(2 * math.pi)
            if step < FAINT_GREY_LEVELS:
                notes.append(f"too faint to check: the strongest edges in the art are only about {step:.0f} grey levels; "
                             f"paint stronger walls or check by eye with overlay")
    return CheckResult(ok, True, wall_score, by_seg, notes, weak, door_score, window_score, weak_fraction, judged)


# ---- overlay ----------------------------------------------------------------------------------

def overlay(lay, art_path, out, level_id=None, result: CheckResult | None = None) -> Path:
    """The art with the grid (40 %), walls, doors, windows, secret doors, terrain and lights drawn on top.

    Segments the check found weak get an orange halo, unless the walls were not judged. `result` is the check for
    this art and level (run when None); a wrongly sized image is drawn as it is, without halos.
    """
    level = guides.find_level(lay, level_id)
    grid = lay.grid
    if result is None:
        result = check(lay, art_path, level["id"])
    with _opened(art_path) as im:
        _require_size_cap(im)
        img = _rgb8(im)
        img.load()

    gmask = Image.new("L", img.size, 0)
    gd = ImageDraw.Draw(gmask)
    for c, r in grid.cells():
        poly = [guides._pt(p) for p in grid.polygon(c, r)]
        gd.polygon(poly, outline=255)
    img = Image.composite(Image.new("RGB", img.size, GRID_COLOR), img,
                          gmask.point(lambda v: round(255 * GRID_ALPHA) if v else 0))
    del gmask

    d = ImageDraw.Draw(img)
    w = guides.line_width(grid.px)
    walls = level.get("walls", [])
    for i in (result.weak_segments if result.walls_judged else ()):   # no halos without a verdict
        guides.stroke(d, guides._pt(walls[i]["a"]), guides._pt(walls[i]["b"]), WEAK_COLOR, w + 6)
    for kind in ("terrain", "window", "wall", "secret", "door"):
        for wl in walls:
            if wl["kind"] == kind:
                guides.stroke(d, guides._pt(wl["a"]), guides._pt(wl["b"]), OVERLAY_COLORS[kind], w)
    for lt in level.get("lights", []):
        x, y = lt["x"] - 0.5, lt["y"] - 0.5
        rad = lt["radius_px"]
        d.ellipse([x - rad, y - rad, x + rad, y + rad], outline=LIGHT_COLOR, width=2)
        d.ellipse([x - 4, y - 4, x + 4, y + 4], fill=LIGHT_COLOR)

    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=out.parent, prefix=out.name + ".", suffix=".tmp")
    os.close(fd)
    try:
        img.save(tmp, format="PNG", compress_level=guides.PNG_LEVEL)
        os.replace(tmp, out)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return out

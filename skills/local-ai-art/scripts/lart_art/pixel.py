"""Pixel-art snapping: put a painted image or clip onto a true pixel grid with a locked palette.

A model paints "a picture of pixel art": uneven squares, soft edges, hundreds of near-identical colours. These
helpers find the grid (or take one), average each cell to one colour, snap it to a palette shared by every frame,
drop specks and, when asked, draw a clean one-cell outline.

Arrays are numpy. Frames are uint8 HxWx3 RGB or HxWx4 RGBA. Needs numpy, scipy and Pillow only.
Anything that can't be processed raises PixelError with a message for the user.
"""
import re
from pathlib import Path

import numpy as np
from scipy import ndimage

from . import alpha as alpha_mod

# detect_cell: the weakest periodic signal accepted as a grid (share of all edge energy at one period)
MIN_GRID_SCORE = 0.2
# detect_cell: a whole multiple of the best period that answers this strongly, next to the best one, is the
# real cell (the best was a harmonic of it)
FUNDAMENTAL = 0.9
# detect_cell on a clip: how many frames, spread over it, are tried (the clearest one wins)
DETECT_SAMPLES = 8
# the round-trip check: a cell's middle is one flat colour when no channel spreads (standard deviation) more
# than this, on the 0..255 scale. Compression noise sits near 2-4; a second colour in the cell is far above.
FLAT_TOL = 8.0
# the round-trip check: the middle of a cell is everything further than this share of the cell from its border
CHECK_BAND = 0.2
# the round-trip check: how many cell sizes are tried, and how loud (next to the loudest) a period must answer
CHECK_CANDIDATES = 16
CHECK_ANSWER = 0.35
# above this share of cells holding more than one colour, the grid is in doubt. Painted pixel art read
# correctly stays under 0.08 and a wrong cell size is 0.4 and up; a very soft picture (enlarged with smoothing)
# can pass this on the right grid too, so it is a reason to look, not a verdict.
MIXED_WARN = 0.25
MAX_PALETTE = 256
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")


class PixelError(ValueError):
    """The image or clip can't be snapped: no grid found, a bad palette, an empty frame."""


# ------------------------------------------------------------------ the grid
def _edge_profile(rgb, axis):
    """Edge strength at every boundary between two neighbouring columns (axis=1) or rows (axis=0).
    Index b is the boundary between pixel b-1 and pixel b; index 0 is unused (0)."""
    f = rgb.astype(np.float32)
    d = np.abs(np.diff(f, axis=axis)).sum(axis=2)
    prof = d.sum(axis=0 if axis == 1 else 1)
    return np.concatenate([[0.0], prof])


def _comb(profile, periods):
    """Complex answer of an edge profile at each period: large when the edges repeat at that period."""
    x = np.arange(len(profile), dtype=np.float64)
    return (profile[None, :] * np.exp(-2j * np.pi * x[None, :] / np.asarray(periods)[:, None])).sum(axis=1)


def _period(profile, lo, hi):
    """(period, phase, score) of the strongest comb in an edge profile, or None. The score is the share of the
    profile's energy that repeats at that period (1.0 = every edge sits on the comb)."""
    n = len(profile)
    hi = min(hi, n / 4)
    total = float(profile.sum())
    if hi <= lo or total <= 0:
        return None
    periods = lo * np.power(1.0025, np.arange(int(np.log(hi / lo) / np.log(1.0025)) + 1))
    spec = _comb(profile, periods)
    mag = np.abs(spec) / total
    best = float(mag.max())
    if best < MIN_GRID_SCORE:
        return None
    # A sharp comb answers just as loudly at half, a third... of its period, so the loudest period may be a
    # fraction of the cell. Step up to a whole multiple while it explains nearly all the same edges. (Not
    # "the longest period that answers": two long edges alone answer at many long periods.)
    period, phase, score = _peak(profile, total, float(periods[int(mag.argmax())]))
    climbing = True
    while climbing:
        climbing = False
        for k in (2, 3, 5):
            if period * k <= hi:
                up = _peak(profile, total, period * k)
                if up[2] >= FUNDAMENTAL * score:
                    period, phase, score = up
                    climbing = True
                    break
    return period, phase, score


def _peak(profile, total, period):
    """(period, phase, score) at the local peak next to `period`. The coarse search steps 0.25% at a time; over
    a wide picture that much error walks the grid off the art by a good part of a cell, so look 20 times finer."""
    fine = period * np.linspace(0.996, 1.004, 65)
    spec = _comb(profile, fine)
    j = int(np.abs(spec).argmax())
    return float(fine[j]), float((-np.angle(spec[j]) / (2 * np.pi) * fine[j]) % fine[j]), float(abs(spec[j]) / total)


def _detect_source(frame):
    """What the grid is looked for in: the colours, and for a frame with transparency the colours times alpha
    plus the alpha itself (clear pixels often hide leftover colour that has no grid)."""
    frame = np.asarray(frame)
    if frame.ndim != 3 or frame.shape[2] not in (3, 4):
        raise PixelError(f"expected an RGB or RGBA image, got an array of shape {frame.shape}")
    if frame.shape[2] == 3:
        return frame
    a = frame[..., 3:4].astype(np.float32)
    return np.concatenate([frame[..., :3] * (a / 255.0), a], axis=2)


def _comb_pick(rgb, lo, hi):
    """The comb's own answer for one frame: dict(cell, phase, score). PixelError when no grid stands out."""
    found = [_period(_edge_profile(rgb, axis), lo, hi) for axis in (1, 0)]
    if found[0] is None and found[1] is None:
        raise PixelError("no pixel grid found in the image: pass --cell (source pixels per art pixel) or --grid WxH")
    fx, fy = found
    if fx is None or fy is None:        # one direction has too few edges: art pixels are square, so share it
        fx = fy = fx or fy
    elif abs(fx[0] - fy[0]) > 0.12 * max(fx[0], fy[0]):
        # the two directions disagree: trust the stronger one
        fx = fy = max(fx, fy, key=lambda t: t[2])
    return dict(cell=(fx[0], fy[0]), phase=(fx[1], fy[1]), score=min(fx[2], fy[2]))


def _candidates(rgb, lo, hi, first):
    """Cell sizes worth a round-trip check, as (cell, phase) pairs: the comb's answer `first`, whole fractions
    and multiples of it, and every period that both edge profiles answer at. A figure with few edges (a plain
    box, a ball on a stick) answers at many periods equally; the comb alone cannot tell them apart."""
    profs = [_edge_profile(rgb, axis) for axis in (1, 0)]
    tots = [float(p.sum()) for p in profs]
    live = [i for i in (0, 1) if tots[i] > 0]
    top = min(hi, min(len(profs[i]) for i in live) / 4)
    if top <= lo:
        return [(first["cell"], first["phase"])]
    periods = lo * np.power(1.0025, np.arange(int(np.log(top / lo) / np.log(1.0025)) + 1))
    joint = np.min([np.abs(_comb(profs[i], periods)) / tots[i] for i in live], axis=0)
    peak = np.r_[False, (joint[1:-1] >= joint[:-2]) & (joint[1:-1] >= joint[2:]), False]
    peak &= joint >= CHECK_ANSWER * joint.max()
    loud = sorted(np.where(peak)[0].tolist(), key=lambda i: -joint[i])
    base = float(np.mean(first["cell"]))
    wanted = [base] + [base / k for k in (2, 3, 4, 5)] + [base * k for k in (2, 3)] + [float(periods[i]) for i in loud]
    out, seen = [(first["cell"], first["phase"])], [base]
    for want in wanted[1:]:
        if not lo <= want <= top or any(abs(want - s) <= 0.015 * s for s in seen):
            continue
        seen.append(want)
        got = {i: _peak(profs[i], tots[i], want) for i in live}
        gx, gy = got.get(0, got.get(1)), got.get(1, got.get(0))
        out.append(((gx[0], gy[0]), (gx[1] if 0 in got else 0.0, gy[1] if 1 in got else 0.0)))
        if len(out) >= CHECK_CANDIDATES:
            break
    return out


def mixed_cells(src, cell, phase=(0.0, 0.0), band=None):
    """(mixed, judged): how many cells of a grid hold more than one colour in their middle, and how many cells
    could be judged (two or more source pixels in the middle). On the right grid every cell is one flat
    colour, so mixed is 0; a grid that is too coarse, or shifted, puts a second colour inside some cells.
    The middle is everything further than `band` source pixels from the cell's border (default: CHECK_BAND of
    the cell), which leaves out the soft seam between two cells."""
    src = np.asarray(src)
    h, w = src.shape[:2]

    def axis(n, c, p):
        t = (np.arange(n) + 0.5 - p) / c
        idx = np.floor(t).astype(int)
        idx -= idx.min()
        pos = t % 1.0
        b = CHECK_BAND if band is None else min(0.45, band / c)
        return idx, int(idx.max()) + 1, (pos >= b) & (pos <= 1 - b)

    ix, gw, mx = axis(w, cell[0], phase[0])
    iy, gh, my = axis(h, cell[1], phase[1])
    inside = my[:, None] & mx[None, :]
    flat = (iy[:, None] * gw + ix[None, :])[inside]
    n = np.bincount(flat, minlength=gw * gh).astype(np.float64)
    worst = np.zeros(gw * gh)
    for c in range(src.shape[2]):
        v = src[..., c][inside].astype(np.float64)
        mean = np.bincount(flat, weights=v, minlength=gw * gh) / np.maximum(n, 1)
        var = np.bincount(flat, weights=v * v, minlength=gw * gh) / np.maximum(n, 1) - mean * mean
        worst = np.maximum(worst, var)
    judged = n >= 2
    return int((worst[judged] > FLAT_TOL ** 2).sum()), int(judged.sum())


def _flat(src, cell, phase, band=None):
    """True when the grid reproduces the frame: most cells can be judged and none of them is mixed."""
    mixed, judged = mixed_cells(src, cell, phase, band)
    gw = int(np.ceil(src.shape[1] / cell[0]))
    gh = int(np.ceil(src.shape[0] / cell[1]))
    return mixed == 0 and judged >= 0.5 * gw * gh


def _seam(cell):
    """The widest seam, in source pixels, a grid of this cell size may have: CHECK_BAND of the cell, and never
    under one pixel (a grid line that falls inside a source pixel moves the seam by half a pixel)."""
    return max(1.0, CHECK_BAND * min(cell))


def _settle(srcs, at, pick, lo, hi):
    """The round-trip check. `pick` is the comb's answer, read on srcs[at]. When some grid reproduces the
    picture exactly (clean pixel art that was only enlarged, or softened a little), the answer is the
    coarsest grid that does: nothing is lost on it, and every finer one only repeats pixels. Art a model
    painted is never reproduced exactly by any grid; then the comb's answer stands.
    Returns pick with: clean (a grid reproduces the picture), mixed (share of the answer's cells that hold
    more than one colour) and, when the check moved the answer, comb (the cell the comb gave)."""
    clean = [c for c in _candidates(srcs[at], lo, hi, pick)
             if abs(c[0][0] - c[0][1]) <= 0.02 * max(c[0]) and _flat(srcs[at], *c)]
    out = dict(pick, clean=False)
    # Only frames that some grid reproduces have a say. A frame smeared by motion fits no grid at all, and
    # would otherwise veto every one of them.
    srcs = [s for j, s in enumerate(srcs) if j == at or any(_flat(s, *c) for c in clean)]
    # Take the narrowest seam at which any grid still reproduces every frame, then the coarsest grid at that
    # seam. A coarse grid has a wide seam of its own; tested with it, its lines may sit well off the art's
    # edges and still pass. The narrowest seam that works is the art's real one. (0.45: art that was only
    # enlarged has no seam at all, and under half a pixel no source pixel is left out.)
    for band in sorted({0.45, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0, 12.0} | {_seam(c[0]) for c in clean}):
        fits = [c for c in sorted(clean, key=lambda c: -min(c[0]))
                if band <= _seam(c[0]) + 1e-9 and all(_flat(s, c[0], c[1], band) for s in srcs)]
        if fits:
            cell, phase = fits[0]
            out.update(cell=cell, phase=phase, clean=True)
            if abs(cell[0] - pick["cell"][0]) > 0.02 * pick["cell"][0]:
                out["comb"] = pick["cell"]
            break
    mixed, judged = mixed_cells(srcs[at], out["cell"], out["phase"])
    out["mixed"] = mixed / judged if judged else 0.0
    return out


def detect_cell(frame, lo=3.0, hi=64.0):
    """Find the art-pixel size of a picture that already looks like pixel art.
    Returns dict(cell=(cx, cy), phase=(px, py), score, clean, mixed[, comb]); see _settle for the last three.
    Raises PixelError when no grid stands out."""
    rgb = _detect_source(frame)
    return _settle([rgb], 0, _comb_pick(rgb, lo, hi), lo, hi)


def detect_cell_frames(frames, samples=DETECT_SAMPLES, lo=3.0, hi=64.0):
    """detect_cell over a clip: try `samples` frames spread over it and keep the clearest grid. A figure in
    fast motion smears its own grid, so one frame alone can miss it. The round-trip check then has to hold on
    every one of those frames: a detail that shows in one frame only (an eye that opens) still counts."""
    picks = sorted(set(np.linspace(0, len(frames) - 1, min(samples, len(frames))).round().astype(int).tolist()))
    srcs, best, err = [], None, None
    for i in picks:
        src = _detect_source(frames[i])
        try:
            d = _comb_pick(src, lo, hi)
        except PixelError as e:         # no grid in this frame (blank, or all blur): it has no say in the check
            err = e
            continue
        srcs.append(src)
        if best is None or d["score"] > best[1]["score"]:
            best = (len(srcs) - 1, d, i)
    if best is None:
        raise err
    return dict(_settle(srcs, best[0], best[1], lo, hi), frame=best[2])


def _cell_index(n, cell, phase):
    """Grid cell of every source pixel along one axis (pixel centres), starting at 0, and the cell count.
    A sliver of less than half a cell at either end joins its neighbour, so 592 px at 8.54 gives 69 cells."""
    idx = np.floor((np.arange(n) + 0.5 - phase) / cell).astype(int)
    idx -= idx.min()
    if idx.max() > 0 and (idx == 0).sum() < 0.5 * cell:
        idx = np.maximum(idx - 1, 0)
    last = int(idx.max())
    if last > 0 and (idx == last).sum() < 0.5 * cell:
        idx = np.minimum(idx, last - 1)
    return idx, int(idx.max()) + 1


def to_grid(rgba, cell, phase=(0.0, 0.0)):
    """Average an RGBA frame onto the grid. Returns (colour float32 gh x gw x 3, coverage float32 gh x gw).
    Colour is the mean of the cell's opaque pixels, weighted towards the cell's middle so the soft border
    between two cells does not muddy either. Coverage is the mean alpha of the whole cell (0..1)."""
    rgba = alpha_mod._as_rgba(rgba)
    h, w = rgba.shape[:2]
    ix, gw = _cell_index(w, cell[0], phase[0])
    iy, gh = _cell_index(h, cell[1], phase[1])
    flat = (iy[:, None] * gw + ix[None, :]).ravel()
    a = rgba[..., 3].astype(np.float32).ravel() / 255.0

    def middle(n, c, p):                # 1 in the middle 60% of a cell, 0.15 near its border
        pos = ((np.arange(n) + 0.5 - p) / c) % 1.0
        return np.where(np.abs(pos - 0.5) <= 0.3, 1.0, 0.15).astype(np.float32)

    wgt = (middle(h, cell[1], phase[1])[:, None] * middle(w, cell[0], phase[0])[None, :]).ravel() * a
    count = np.bincount(flat, minlength=gw * gh).astype(np.float32)
    cov = np.bincount(flat, weights=a, minlength=gw * gh) / np.maximum(count, 1)
    wsum = np.bincount(flat, weights=wgt, minlength=gw * gh)
    col = np.stack([np.bincount(flat, weights=rgba[..., c].ravel() * wgt, minlength=gw * gh) for c in range(3)], -1)
    col = col / np.maximum(wsum, 1e-6)[:, None]
    return col.reshape(gh, gw, 3).astype(np.float32), cov.reshape(gh, gw).astype(np.float32)


# ------------------------------------------------------------------ the palette
def parse_hex(text):
    m = re.fullmatch(r"#?([0-9A-Fa-f]{6})", str(text).strip())
    if not m:
        raise PixelError(f"not a colour: '{text}' (want RRGGBB, such as 6B4530)")
    v = m.group(1)
    return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4))


def to_hex(rgb):
    return "#%02X%02X%02X" % tuple(int(c) for c in rgb)


def load_palette(path):
    """A palette file -> uint8 Kx3. .hex / .txt: one RRGGBB per line (Lospec's format; '#' and ';' comments
    allowed). .gpl: GIMP palette. An image: its distinct colours (at most 256). .json: the "palette" list of
    an earlier pixelate run (frames.json or NAME.pixel.json)."""
    p = Path(path)
    if not p.is_file():
        raise PixelError(f"palette not found: {path}")
    ext = p.suffix.lower()
    cols = []
    if ext in IMAGE_EXTS:
        from PIL import Image
        with Image.open(p) as im:
            rgba = np.array(im.convert("RGBA"))
        seen = np.unique(rgba[rgba[..., 3] > 0][:, :3], axis=0)
        if len(seen) > MAX_PALETTE:
            raise PixelError(f"{path} has {len(seen)} colours; a palette image may have at most {MAX_PALETTE}")
        cols = [tuple(int(v) for v in c) for c in seen]
    elif ext == ".json":
        import json
        try:
            listed = json.loads(p.read_text(encoding="utf-8-sig")).get("palette")
        except (ValueError, AttributeError) as e:
            raise PixelError(f"can't read {path}: {e}")
        if not isinstance(listed, list):
            raise PixelError(f"{path} has no \"palette\" list (want a frames.json or .pixel.json from pixelate)")
        cols = [parse_hex(c) for c in listed]
    elif ext == ".gpl":
        for line in p.read_text(encoding="utf-8-sig").splitlines():
            m = re.match(r"\s*(\d{1,3})\s+(\d{1,3})\s+(\d{1,3})\b", line)
            if m:
                cols.append(tuple(min(255, int(v)) for v in m.groups()))
    else:
        for line in p.read_text(encoding="utf-8-sig").splitlines():
            line = line.split(";")[0].split("//")[0].strip()
            if line:
                cols.append(parse_hex(line))
    cols = list(dict.fromkeys(cols))    # drop repeats, keep the file's order
    if not cols:
        raise PixelError(f"no colours in palette {path}")
    if len(cols) > MAX_PALETTE:
        raise PixelError(f"{path} has {len(cols)} colours; at most {MAX_PALETTE}")
    return np.array(cols, np.uint8)


def build_palette(colours, n):
    """Pick n colours for a set of cell colours (Nx3): median cut, refined by k-means. Fewer than n come back
    when the cells hold fewer distinct colours. A colour that is already in the cells and needs no merging
    comes back unchanged."""
    from PIL import Image
    colours = np.asarray(colours, np.float32).reshape(-1, 3)
    if len(colours) == 0:
        raise PixelError("nothing opaque to build a palette from")
    if not 2 <= n <= MAX_PALETTE:
        raise PixelError(f"--colors wants 2..{MAX_PALETTE}, got {n}")
    # Count each distinct colour by the square root of its area. Counted by plain area, a big flat body takes
    # most of the palette as near-identical shades and a small bow or eye is left with one muddy colour.
    bucket = colours.round().clip(0, 255).astype(np.uint8) >> 2
    _, inv, counts = np.unique(bucket, axis=0, return_inverse=True, return_counts=True)
    inv = inv.ravel()
    means = np.stack([np.bincount(inv, weights=colours[:, c]) for c in range(3)], axis=1) / counts[:, None]
    colours = np.repeat(means, np.ceil(np.sqrt(counts)).astype(int), axis=0)
    im = Image.fromarray(colours.round().clip(0, 255).astype(np.uint8)[None, :, :], "RGB")
    q = im.quantize(colors=n, method=Image.Quantize.MEDIANCUT, kmeans=3, dither=Image.Dither.NONE)
    used = sorted(set(np.asarray(q).ravel().tolist()))
    pal = np.array(q.getpalette()[: 3 * (max(used) + 1)], np.uint8).reshape(-1, 3)[used]
    return np.unique(pal, axis=0)


def snap(colour, palette):
    """Index of the nearest palette colour for every cell. Distance is "redmean", a cheap weighting of RGB
    that follows the eye better than plain distance."""
    c = np.asarray(colour, np.float32)[..., None, :]
    p = np.asarray(palette, np.float32)
    rm = (c[..., 0] + p[:, 0]) / 2
    d = c - p
    dist = (2 + rm / 256) * d[..., 0] ** 2 + 4 * d[..., 1] ** 2 + (2 + (255 - rm) / 256) * d[..., 2] ** 2
    return dist.argmin(-1)


# ------------------------------------------------------------------ the silhouette
EIGHT = np.ones((3, 3), bool)


def drop_small(mask, min_piece):
    """Remove pieces smaller than min_piece cells (pieces touching at a corner count as one)."""
    if min_piece <= 1 or not mask.any():
        return mask
    lab, n = ndimage.label(mask, structure=EIGHT)
    sizes = ndimage.sum(mask, lab, range(1, n + 1))
    keep = np.concatenate([[False], np.asarray(sizes) >= min_piece])
    return keep[lab]


def remove_whiskers(mask, rounds=3):
    """Remove one-cell-wide lines and spurs sticking out of the figure. It also removes real one-cell lines
    (an antenna, a thin wand), so it is opt-in."""
    m = mask.copy()
    for _ in range(rounds):
        p = np.pad(m, 1)
        up, dn, lf, rt = p[:-2, 1:-1], p[2:, 1:-1], p[1:-1, :-2], p[1:-1, 2:]
        n = up.astype(int) + dn + lf + rt
        m &= ~((n <= 1) | (~lf & ~rt) | (~up & ~dn))
    return m


def edge_cells(mask):
    """Opaque cells with a clear cell (or the canvas edge) above, below, left or right."""
    p = np.pad(mask, 1)
    return mask & ~(p[:-2, 1:-1] & p[2:, 1:-1] & p[1:-1, :-2] & p[1:-1, 2:])


# ------------------------------------------------------------------ the whole job
def key_green(rgb, lo=25, span=60):
    """A figure on a flat green screen -> RGBA. Greenness d = g - max(r, b); alpha = clip(1 - (d - lo) / span),
    the same measure alpha.key_green uses. Unlike that one (made for painted walk cycles) nothing is opened,
    grown or reduced to the largest piece: a one-cell line and a loose sparkle are real pixel art. Specks are
    dropped later, by the cell (min_piece)."""
    f = rgb.astype(np.float32)
    d = f[..., 1] - np.maximum(f[..., 0], f[..., 2])
    a = np.clip(1 - (d - lo) / span, 0, 1)
    return np.dstack([rgb, (a * 255).round().astype(np.uint8)])


def _keyed(frame, key, i):
    frame = np.asarray(frame)
    if frame.dtype != np.uint8 or frame.ndim != 3 or frame.shape[2] not in (3, 4):
        raise PixelError(f"frame {i}: expected a uint8 RGB or RGBA image, got {frame.dtype} {frame.shape}")
    if key == "green":
        return key_green(frame[..., :3])
    if key == "alpha":
        if frame.shape[2] != 4:
            raise PixelError(f"frame {i} has no transparency; use --key green or --key none")
        return frame
    if key == "none":
        return np.dstack([frame[..., :3], np.full(frame.shape[:2], 255, np.uint8)])
    raise PixelError(f"unknown key '{key}' (green, alpha or none)")


def pixelate(frames, key="none", cell=None, grid=None, palette=None, colors=16, outline=None, min_piece=4,
             tidy=False, phase=None):
    """Snap frames onto one pixel grid and one palette.

    key       "green" (figure on a flat green screen), "alpha" (the frames carry transparency) or "none".
    cell      source pixels per art pixel (a number, or (x, y)); grid = (W, H) art pixels instead. With
              neither, the grid is detected (the clearest of a few frames spread over the clip).
    phase     with cell: where the first grid line sits, in source pixels (x, y). Default (0, 0).
    palette   uint8 Kx3 to snap to; without it, `colors` colours are picked from all frames together.
    outline   None, "auto" (the darkest palette colour) or an (r, g, b): every edge cell takes that colour.
    min_piece pieces of fewer cells are dropped (keyed frames only). tidy: also remove one-cell whiskers.

    Returns (list of uint8 gh x gw x 4 frames, info). info: grid, cell, phase, detected, score, detected_on
    (the frame the grid was read from), source_size, palette (hex), frames (i, bbox [x0, y0, x1, y1]
    inclusive or None, colours used), and from the round-trip check: mixed (share of cells that hold more
    than one colour), clean (some grid reproduces the picture exactly; detected grids only) and comb (the
    cell the edge comb gave, when the check replaced it)."""
    if not frames:
        raise PixelError("no frames to pixelate")
    if cell is not None and grid is not None:
        raise PixelError("give --cell or --grid, not both")
    if phase is not None and cell is None:
        raise PixelError("a grid shift (phase) needs --cell")
    h, w = np.asarray(frames[0]).shape[:2]
    for i, f in enumerate(frames):
        if np.asarray(f).shape[:2] != (h, w):
            raise PixelError(f"frame {i} is {np.asarray(f).shape[1]}x{np.asarray(f).shape[0]}, the first is {w}x{h}")
    info = dict(detected=False, score=None)
    phase = (0.0, 0.0) if phase is None else (float(phase[0]), float(phase[1]))
    if grid is not None:
        gw, gh = int(grid[0]), int(grid[1])
        if not (1 <= gw <= w and 1 <= gh <= h):
            raise PixelError(f"--grid {gw}x{gh} does not fit a {w}x{h} image (1x1 up to the image's own size)")
        cell = (w / gw, h / gh)
    elif cell is not None:
        cell = (float(cell), float(cell)) if np.isscalar(cell) else (float(cell[0]), float(cell[1]))
        if min(cell) < 1 or cell[0] > w or cell[1] > h:
            raise PixelError(f"--cell {cell[0]:g} does not fit a {w}x{h} image (1 up to the image's size)")
    else:
        found = detect_cell_frames(frames)
        cell, phase = found["cell"], found["phase"]
        info.update(detected=True, score=round(found["score"], 3), detected_on=found["frame"],
                    clean=found["clean"], mixed=round(found["mixed"], 4))
        if "comb" in found:
            info["comb"] = [round(found["comb"][0], 3), round(found["comb"][1], 3)]
    if "mixed" not in info:             # a grid that was given: say how well it fits the first frame
        mixed, judged = mixed_cells(_detect_source(frames[0]), cell, phase)
        info["mixed"] = round(mixed / judged, 4) if judged else 0.0
    keyed = key != "none"
    grids = [to_grid(_keyed(f, key, i), cell, phase) for i, f in enumerate(frames)]
    masks = [cov > 0.5 for _, cov in grids]
    if keyed:
        masks = [drop_small(m, min_piece) for m in masks]
        if tidy:
            masks = [drop_small(remove_whiskers(m), min_piece) for m in masks]
    cells = [col[m] for (col, _), m in zip(grids, masks) if m.any()]
    if not cells:
        raise PixelError("every frame came out empty: nothing is left of the picture after keying")
    if palette is None:
        palette = build_palette(np.concatenate(cells), colors)
    palette = np.asarray(palette, np.uint8).reshape(-1, 3)
    k_out = None
    if outline is not None:
        if isinstance(outline, str) and outline == "auto":
            lum = palette.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
            k_out = int(lum.argmin())
        else:
            want = np.array(outline, np.uint8)
            hit = np.where((palette == want).all(axis=1))[0]
            if len(hit):
                k_out = int(hit[0])
            else:
                palette = np.vstack([palette, want[None, :]])
                k_out = len(palette) - 1
    out, meta = [], []
    for i, ((col, _), m) in enumerate(zip(grids, masks)):
        idx = snap(col, palette)
        if k_out is not None and keyed:
            idx[edge_cells(m)] = k_out
        img = np.zeros(m.shape + (4,), np.uint8)
        img[..., :3] = palette[idx]
        img[..., 3] = m * 255
        img[~m] = 0
        ys, xs = np.where(m)
        bbox = [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())] if len(xs) else None
        meta.append(dict(i=i, bbox=bbox, colours=int(len(np.unique(idx[m]))) if len(xs) else 0))
        out.append(img)
    gh, gw = out[0].shape[:2]
    info.update(grid=[gw, gh], source_size=[w, h], cell=[round(cell[0], 3), round(cell[1], 3)],
                phase=[round(phase[0], 3), round(phase[1], 3)],
                palette=[to_hex(c) for c in palette], frames=meta)
    return out, info


def enlarge(img, scale):
    """Nearest-neighbour enlargement by a whole number: every art pixel becomes a scale x scale square."""
    if scale == 1:
        return img
    return np.repeat(np.repeat(img, scale, axis=0), scale, axis=1)


def grid_overlay(frame, cell, phase=(0.0, 0.0), line=(255, 0, 255), min_cell=10, max_side=4096, bg=(40, 40, 40)):
    """The frame with the grid drawn over it, to check a grid by eye: every art pixel should fill one box.
    The frame is enlarged by a whole number so a box is at least min_cell pixels wide (the lines are one
    pixel), as far as max_side allows. Returns uint8 RGB."""
    frame = np.asarray(frame)
    h, w = frame.shape[:2]
    k = int(max(1, min(np.ceil(min_cell / min(cell)), max_side // max(w, h))))
    big = enlarge(frame, k)
    rgb = big[..., :3].astype(np.float32)
    if big.shape[2] == 4:
        a = big[..., 3:4].astype(np.float32) / 255
        rgb = rgb * a + np.array(bg, np.float32) * (1 - a)
    out = rgb.round().astype(np.uint8)
    ix, _ = _cell_index(w, cell[0], phase[0])
    iy, _ = _cell_index(h, cell[1], phase[1])
    out[:, (np.where(np.diff(ix) > 0)[0] + 1) * k] = line
    out[(np.where(np.diff(iy) > 0)[0] + 1) * k, :] = line
    return out


def contact_sheet(frames, cols=10, max_width=2400, bg=(40, 40, 40)):
    """All frames in a grid, enlarged by the largest whole number that keeps the sheet under max_width."""
    gh, gw = frames[0].shape[:2]
    cols = min(cols, len(frames))
    scale = max(1, max_width // (cols * (gw + 1)))
    rows = -(-len(frames) // cols)
    cw, ch = gw * scale + scale, gh * scale + scale
    sheet = np.empty((rows * ch, cols * cw, 3), np.uint8)
    sheet[:] = bg
    for i, f in enumerate(frames):
        big = enlarge(f, scale)
        a = big[..., 3:4].astype(np.float32) / 255
        y, x = (i // cols) * ch, (i % cols) * cw
        patch = sheet[y:y + gh * scale, x:x + gw * scale]
        patch[:] = (big[..., :3] * a + patch * (1 - a)).round().astype(np.uint8)
    return sheet


# ------------------------------------------------------------------ export
def flatten(frame, bg=None):
    """A frame as opaque uint8 RGB. Transparent parts take bg (r, g, b); a frame with transparency and no bg
    is an error, because a video has no transparency and a guessed colour would be a surprise."""
    frame = np.asarray(frame)
    if frame.ndim != 3 or frame.shape[2] not in (3, 4) or frame.dtype != np.uint8:
        raise PixelError(f"expected a uint8 RGB or RGBA frame, got {frame.dtype} {frame.shape}")
    if frame.shape[2] == 3 or int(frame[..., 3].min()) == 255:
        return np.ascontiguousarray(frame[..., :3])
    if bg is None:
        raise PixelError("the frames have transparency: pass --bg RRGGBB, the colour to put behind them")
    a = frame[..., 3:4].astype(np.float32) / 255
    return (frame[..., :3] * a + np.array(bg, np.float32) * (1 - a)).round().astype(np.uint8)


def export_scale(w, h, scale=None, size=None, fit=(1080, 1920)):
    """How much to enlarge a w x h frame, in whole numbers only: (scale, (W, H), (left, top)).
    scale: that many screen pixels per art pixel. size=(W, H): the largest whole scale that fits, centred on a
    W x H canvas (the rest is background). Neither: the largest whole scale that keeps the short side within
    fit[0] and the long side within fit[1] (full HD, either way up)."""
    if scale is not None and size is not None:
        raise PixelError("give --scale or --size, not both")
    if size is not None:
        n = min(size[0] // w, size[1] // h)
        if n < 1:
            raise PixelError(f"--size {size[0]}x{size[1]} is smaller than the {w}x{h} frames")
        return n, (int(size[0]), int(size[1])), ((size[0] - w * n) // 2, (size[1] - h * n) // 2)
    n = max(1, min(fit[0] // min(w, h), fit[1] // max(w, h))) if scale is None else int(scale)
    if n < 1:
        raise PixelError(f"--scale wants a whole number from 1, got {scale}")
    return n, (w * n, h * n), (0, 0)


def place(rgb, scale, size, offset, bg=None):
    """Enlarge an RGB frame by a whole number and put it on a canvas of `size` at `offset`."""
    big = enlarge(rgb, scale)
    if (big.shape[1], big.shape[0]) == tuple(size):
        return big
    if bg is None:
        raise PixelError(f"the frames do not fill {size[0]}x{size[1]} at a whole scale: pass --bg RRGGBB for the border")
    out = np.empty((size[1], size[0], 3), np.uint8)
    out[:] = np.array(bg, np.uint8)
    out[offset[1]:offset[1] + big.shape[0], offset[0]:offset[0] + big.shape[1]] = big
    return out


def gif_delays(n, fps):
    """Frame times in milliseconds for n GIF frames at fps. A GIF counts time in hundredths of a second, so
    15 fps (66.7 ms a frame) cannot be said per frame: the times go 70, 60, 70... and their sum stays right."""
    ticks = np.diff(np.round(np.arange(n + 1) * 100.0 / fps)).astype(int)
    if n and ticks.min() < 2:           # browsers play anything under 20 ms as 100 ms
        raise PixelError(f"a GIF cannot play {fps:g} frames a second (50 at most)")
    return (ticks * 10).tolist()


def shared_palette(frames, colors=256):
    """One palette (uint8 Kx3) for every RGB frame: the frames' own colours when there are at most `colors`
    of them (nothing changes), else `colors` picked from all frames together."""
    if not 2 <= colors <= MAX_PALETTE:
        raise PixelError(f"--gif-colors wants 2..{MAX_PALETTE}, got {colors}")
    seen = np.unique(np.concatenate([np.unique(f.reshape(-1, 3), axis=0) for f in frames]), axis=0)
    return seen if len(seen) <= colors else build_palette(seen, colors)


def to_indexed(rgb, palette):
    """Palette index (uint8) of every pixel of an RGB frame: the nearest palette colour."""
    seen, inv = np.unique(rgb.reshape(-1, 3), axis=0, return_inverse=True)
    return snap(seen, palette).astype(np.uint8)[inv.ravel()].reshape(rgb.shape[:2])


def to_yuv420(rgb):
    """RGB (even width and height) -> the planes a video encoder takes, packed as one (h * 3 / 2) x w uint8
    array: Y, then U and V at half size. BT.709, video range. Colour is stored once per 2 x 2 pixels; at an
    even scale every 2 x 2 block lies inside one art pixel, so nothing is blended."""
    h, w = rgb.shape[:2]
    if h % 2 or w % 2:
        raise PixelError(f"a video needs even sides, got {w}x{h}")
    f = rgb.astype(np.float32)
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    y = 16 + (0.2126 * r + 0.7152 * g + 0.0722 * b) * (219 / 255)
    u = 128 + (-0.114572 * r - 0.385428 * g + 0.5 * b) * (224 / 255)
    v = 128 + (0.5 * r - 0.454153 * g - 0.045847 * b) * (224 / 255)

    def half(c):
        return c.reshape(h // 2, 2, w // 2, 2).mean(axis=(1, 3))

    planes = [y.ravel(), half(u).ravel(), half(v).ravel()]
    return np.concatenate(planes).round().clip(0, 255).astype(np.uint8).reshape(h * 3 // 2, w)

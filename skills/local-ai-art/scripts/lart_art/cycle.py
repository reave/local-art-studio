"""Sprite strips from a generated walk clip: one figure walking in place over flat green -> a row of equal cells.

  cut_cycle    find the stride period, sample cells evenly over it, pin every sole to one baseline and every torso
               to the centre column, pad so nothing clips
  append_stand add one extra cell: the last frame of a "stops and stands still" clip, scaled and pinned the same way
  loop_repick  re-cut the same clip so the loop runs smooth: try every cycle length and start in half-frame steps on
               a 1/4-size copy, sample cells evenly in TIME (an in-between position is made by DIS optical flow, two
               backward warps blended), score each candidate with metrics.smoothness, render the best at full size

Frames are uint8 RGB arrays (comfy.read_frames). Strips are uint8 RGBA arrays. numpy, Pillow and scipy only;
OpenCV is imported by loop_repick alone, through lart_art.require_cv2().
A clip that can't be cut (no figure, too short, no period, a figure on the frame edge) raises CycleError.
"""
import numpy as np
from PIL import Image
from scipy import ndimage

from lart_art import alpha, metrics, require_cv2

_OPAQUE = 128  # uint8 alpha above this is the figure (largest_blob's scale)
_FAINT = 8  # alpha above this still counts for "does it fit" and for the crop
# The period search (see _search_period) reads the mean alpha mismatch between frames `lag` apart as a curve.
_DIP = 0.1  # a dip is a period when its bottom is at least this fraction below the lower of its two shoulders
_MOTION = 0.03  # ... and those shoulders show real motion: a mismatch of at least 3% of the window (not key flicker)
_FLOOR = 0.1  # lags within this fraction of a dip's depth from its bottom are its floor; the best seam among them wins
_REACH = 0.03  # ... but only lags within this fraction of the period (at least 1) of the bottom
WEAK = 0.16  # a winning dip whose prominence (depth / shoulder) is under this gets a "check by eye" warning


class CycleError(ValueError):
    """The clip can't be cut into a strip: no period found, no figure, too short, or the figure is clipped."""


# ------------------------------------------------------------ keying and aligning
def key_frames(frames):
    """RGB frames -> keyed RGBA frames (green screen removed). CycleError for a bad frame or one without a figure."""
    frames = list(frames)
    if not frames:
        raise CycleError("the clip has no frames")
    out = []
    for i, f in enumerate(frames):
        f = np.asarray(f)
        if f.shape != np.asarray(frames[0]).shape:
            raise CycleError(f"frame {i} is {f.shape[1::-1]} but frame 0 is {np.asarray(frames[0]).shape[1::-1]}")
        try:
            out.append(alpha.key_green(f))
        except alpha.AlphaError as e:
            raise CycleError(f"frame {i}: no figure found ({e})") from None
    return out


def _torso(a):
    """(top row, sole row, torso column) of a uint8 alpha: the torso is the 20-50% band of the figure's height."""
    rows = np.where((a > _OPAQUE).any(axis=1))[0]
    if not len(rows):
        raise CycleError("a frame has no figure")
    t0, t1 = int(rows[0]), int(rows[-1])
    band = a[int(t0 + (t1 - t0) * 0.2):int(t0 + (t1 - t0) * 0.5)] > _OPAQUE
    cx = ndimage.center_of_mass(band)[1] if band.any() else a.shape[1] / 2
    return t0, t1, float(cx)


def _paste(dst, src, x, y, thresh=_FAINT, slack=0):
    """dst[y:, x:] = src, clipped to dst. Returns True when a pixel with alpha above `thresh` fell more than
    `slack` px outside dst."""
    h, w = src.shape[:2]
    H, W = dst.shape[:2]
    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, W), min(y + h, H)
    if x1 > x0 and y1 > y0:
        dst[y0:y1, x0:x1] = src[y0 - y:y1 - y, x0 - x:x1 - x]
    inside = np.zeros(src.shape[:2], bool)
    ix0, iy0, ix1, iy1 = max(0 - slack, x), max(0 - slack, y), min(W + slack, x + w), min(H + slack, y + h)
    if ix1 > ix0 and iy1 > iy0:
        inside[iy0 - y:iy1 - y, ix0 - x:ix1 - x] = True
    return bool((src[..., 3][~inside] > thresh).any())


class _Aligned:
    """Keyed frames moved so every sole sits on one row and every torso on one column, on a window just big
    enough for the figure's whole sweep. canvas(i) builds frame i's window (uint8 RGBA) on demand."""

    def __init__(self, rgba):
        self.rgba = rgba
        h, w = rgba[0].shape[:2]
        boxes = [_torso(f[..., 3]) for f in rgba]
        self.base = max(b[1] for b in boxes)
        target = w // 2
        self.dx = [target - round(b[2]) for b in boxes]
        self.dy = [self.base - b[1] for b in boxes]
        x0, x1, y0, y1 = [], [], [], []
        for f, dx, dy in zip(rgba, self.dx, self.dy):
            a = f[..., 3] > _FAINT
            cols, rows = np.where(a.any(axis=0))[0], np.where(a.any(axis=1))[0]
            x0.append(cols[0] + dx); x1.append(cols[-1] + dx); y0.append(rows[0] + dy); y1.append(rows[-1] + dy)
        m = 4
        self.x0, self.y0 = min(x0) - m, min(y0) - m
        self.width, self.height = max(x1) + 1 + m - self.x0, max(y1) + 1 + m - self.y0
        self.torso_col, self.sole_row = target - self.x0, self.base - self.y0
        self.n = len(rgba)

    def canvas(self, i):
        c = np.zeros((self.height, self.width, 4), np.uint8)
        _paste(c, self.rgba[i], self.dx[i] - self.x0, self.dy[i] - self.y0)
        return c

    def small_alpha(self, i, q):
        a = self.canvas(i)[..., 3].astype(np.float32) / 255
        h, w = (a.shape[0] // q) * q, (a.shape[1] // q) * q
        return a[:h, :w].reshape(h // q, q, w // q, q).mean(axis=(1, 3)) if q > 1 else a


def _touches_edge(a):
    return bool((a[:2] > _OPAQUE).any() or (a[-2:] > _OPAQUE).any() or (a[:, :2] > _OPAQUE).any()
                or (a[:, -2:] > _OPAQUE).any())


# ------------------------------------------------------------ the period
def _pairs(stack, skip, lag):
    """Mean alpha mismatch of every frame pair `lag` apart, from frame `skip` on: one number per pair."""
    return np.abs(stack[skip:len(stack) - lag] - stack[skip + lag:]).mean(axis=(1, 2))


def _dips(m, lo, top):
    """{lag: shoulder} for every clear dip of the lag curve `m` ({lag: mean mismatch}, lags 1..max) between lo and
    top. A dip is a local minimum; its shoulder is the lower of the highest points on each side before the curve
    falls below the dip again (its prominence, in map terms). The rise at short lags (neighbouring frames look
    alike) has no minimum, and a ripple on it has a shoulder barely above its bottom, so it never counts."""
    end = max(m)
    out = {}
    for p in range(max(lo, 2), min(top, end - 1) + 1):
        if not (m[p] < m[p - 1] and m[p] <= m[p + 1]):
            continue
        shoulders = []
        for step, stop in ((-1, 0), (1, end + 1)):
            i, high = p + step, m[p]
            while i != stop and m[i] >= m[p]:
                high = max(high, m[i])
                i += step
            shoulders.append(high)
        col = min(shoulders)
        if col >= _MOTION and (col - m[p]) / col >= _DIP:
            out[p] = col
    return out


def _is_multiple(long, short):
    return any(abs(long - k * short) <= max(1, round(0.06 * long)) for k in range(2, long // short + 2))


def _choose(m, lo, top, better):
    """The stride dip of the lag curve `m` -> (lag, shoulder), or None when it has no clear dip. Of the clear
    dips (_dips), the deepest wins, unless a shorter clear dip whose multiple it is (2x, 3x, ...) is nearly as
    good (the deepest is not under the shorter one x `better`): the fundamental stride beats its multiples."""
    clear = _dips(m, lo, top)
    if not clear:
        return None
    deep = min(clear, key=lambda p: (m[p], p))
    fund = [q for q in clear if q < deep and _is_multiple(deep, q) and m[deep] >= m[q] * better]
    p = min(fund) if fund else deep
    return p, clear[p]


def _floor(m, p, shoulder, lo, top):
    """(first, last) lag of dip p's floor: its neighbours within _FLOOR of its depth from the bottom, no further
    than max(1, round(_REACH * p)) lags from p (a wide, flat floor must not move the period by several frames)."""
    tol = _FLOOR * (shoulder - m[p])
    reach = max(1, round(_REACH * p))
    a = b = p
    while a - 1 >= max(lo, p - reach) and m[a - 1] - m[p] <= tol:
        a -= 1
    while b + 1 <= min(top, p + reach) and m[b + 1] - m[p] <= tol:
        b += 1
    return a, b


def _search_period(stack, lo, hi, better, skip):
    """stack: (n, h, w) float alpha of the aligned frames. Returns (period, start, seam mismatch, prominence).
    The stride is a DIP in the mean mismatch between frames `lag` apart: a local minimum standing at least _DIP
    below its shoulders (_dips), its fundamental before its multiples (_choose). Lags on the winning dip's floor
    (_floor) are a tie on the mean; the one with the closest single pair (the seam the strip starts at) wins.
    The prominence is the winning dip's depth over its shoulder (0..1). No clear dip: CycleError."""
    n = len(stack)
    top = min(hi, (n - skip) // 2)
    if top < lo:
        raise CycleError(f"only {n} frames ({max(n - skip, 0)} after skipping {skip}); need at least {2 * lo + skip} "
                         f"to look for a period of {lo} frames")
    end = max(top, min(top + lo, n - skip - lo))  # a few lags past top, so a dip near top has a right shoulder
    m = {p: float(_pairs(stack, skip, p).mean()) for p in range(1, end + 1)}
    pick = _choose(m, lo, top, better)
    if pick is None:
        raise CycleError(f"no period found between {lo} and {top} frames: the figure never comes back to the same "
                         "pose (a walk in place should repeat; regenerate the clip)")
    p, shoulder = pick
    a, b = _floor(m, p, shoulder, lo, top)
    seams = {q: _pairs(stack, skip, q) for q in range(a, b + 1)}
    period = min(seams, key=lambda q: (float(seams[q].min()), q))
    ds = seams[period]
    return period, skip + int(np.argmin(ds)), float(ds.min()), (shoulder - m[p]) / shoulder


def _alpha_stack(al, q=None):
    q = q or max(1, al.height // 120)
    return np.stack([al.small_alpha(i, q) for i in range(al.n)])


def find_period(frames_rgba, lo=8, hi=40, better=0.92):
    """Stride period in frames of KEYED RGBA frames, compared torso-centred and sole-pinned: the clearest dip in
    the mismatch between frames that far apart, its fundamental before its multiples (_search_period).
    CycleError when the clip never repeats."""
    frames = [np.asarray(f) for f in frames_rgba]
    return _search_period(_alpha_stack(_Aligned(frames)), lo, hi, better, 0)[0]


# ------------------------------------------------------------ rendering cells
def _resize(rgba, size):
    """uint8 RGBA -> (width, height) with Lanczos, halving first for big shrinks; colour 0 where alpha is 0."""
    im = Image.fromarray(rgba)
    while im.width > 2 * size[0] and im.height > 2 * size[1]:
        im = im.resize((im.width // 2, im.height // 2), Image.LANCZOS)
    out = np.array(im.resize((max(1, size[0]), max(1, size[1])), Image.LANCZOS))
    out[out[..., 3] == 0, :3] = 0
    return out


def _render(al, canvases, k, cw, ch, baseline_y, strict):
    """Scale each window by k and place it in a cw x ch cell: soles on row `baseline_y`, torso on column cw/2.
    Returns the strip (cells side by side). strict: raise CycleError if any visible pixel would be cut off."""
    strip = np.zeros((ch, cw * len(canvases), 4), np.uint8)
    size = (round(al.width * k), round(al.height * k))
    x = round(cw / 2 - al.torso_col * k)
    y = round(baseline_y + 1 - (al.sole_row + 1) * k)
    for j, c in enumerate(canvases):
        cell = np.zeros((ch, cw, 4), np.uint8)
        if _paste(cell, _resize(c, size), x, y, _OPAQUE, 2) and strict:
            raise CycleError("the figure does not fit the --like strip's cells (its stride is wider or taller "
                             "than that strip's cell)")
        strip[:, j * cw:(j + 1) * cw] = cell
    return strip


def _geometry(al, canvases, height):
    """k, cell width for a fresh strip: the tallest figure becomes `height` px, the widest sweep fits with a 4 px margin."""
    union = np.stack([c[..., 3] for c in canvases]).max(axis=0) > _FAINT
    ys, xs = np.where(union)
    k = height / (al.sole_row + 1 - ys.min())
    half = max(al.torso_col - xs.min(), xs.max() + 1 - al.torso_col) + 4
    return k, max(8, round(2 * half * k))


def _info(strip, cw, cells, baseline_y, **extra):
    """The map dict for a strip's cut cells (stand cell not included): geometry plus the strip metrics."""
    cs = [strip[:, i * cw:(i + 1) * cw] for i in range(cells)]
    heights = metrics.figure_heights(cs)
    m = dict(metrics.smoothness(cs)) if cells >= 3 else {}
    m["feet_spread"] = metrics.feet_baseline_spread(cs)
    m["size_consistency"] = round(metrics.size_consistency(cs), 3)
    return dict({"cells": cells, "cell_w": cw, "cell_h": strip.shape[0], "baseline_y": int(baseline_y),
                 "torso_x": cw / 2, "figure_h": int(np.median(heights)), "metrics": m}, **extra)


def _check_cells(cells, height):
    if cells < 3:
        raise ValueError(f"need at least 3 cells, got {cells}")
    if height < 8:
        raise ValueError(f"cell height must be at least 8 px, got {height}")


# ------------------------------------------------------------ cut_cycle
def cut_cycle(frames, cells=16, height=760, min_cycle=20, skip=6):
    """Cut a walk clip into a strip of `cells` equal cells -> (uint8 RGBA strip, map dict).
    Cells are sampled evenly over one stride period; a period under `min_cycle` is one step and is doubled.
    `skip` frames at the start (the still pose) are left out of the period search."""
    _check_cells(cells, height)
    rgba = key_frames(frames)
    al = _Aligned(rgba)
    stack = _alpha_stack(al)
    n = al.n
    period, start, seam, prominence = _search_period(stack, 8, 40, 0.92, skip)
    if period < min_cycle:  # one step found: a cycle is two steps
        period *= 2
        if n - period <= skip:
            raise CycleError(f"the clip has {n} frames, too few for a {period}-frame cycle after skipping {skip}")
        ds = np.abs(stack[skip:n - period] - stack[skip + period:]).mean(axis=(1, 2))
        start, seam = skip + int(np.argmin(ds)), float(ds.min())
    picks = [start + round(j * period / cells) for j in range(cells)]
    edge = [i for i in picks if _touches_edge(rgba[i][..., 3])]
    if edge:
        raise CycleError(f"the figure touches the clip edge in frame(s) {sorted(set(edge))[:8]}: regenerate with "
                         "more room around the walker (or crop the frames wider)")
    canvases = [al.canvas(i) for i in picks]
    k, cw = _geometry(al, canvases, height)
    strip = _render(al, canvases, k, cw, height, height - 1, strict=False)
    info = _info(strip, cw, cells, height - 1, period=period, start=start, skip=skip, frames=picks, stand_cell=None,
                 seam_mismatch=round(seam, 5), prominence=round(prominence, 3))
    return strip, info


# ------------------------------------------------------------ stand cell and --like geometry
def _cell_figure(cell):
    rows = np.where((cell[..., 3] > _OPAQUE).any(axis=1))[0]
    return int(rows[0]), int(rows[-1])


def append_stand(strip, cells, stand_frames):
    """Append the last frame of a "stands still" clip as one more cell: keyed, scaled to the cell figure's height,
    soles on the cell figure's sole row, torso on the centre column. CycleError if the strip isn't `cells` whole
    cells, the frame has no figure or touches the edge, or the standing figure would not fit a cell."""
    strip = np.asarray(strip)
    ch, total = strip.shape[:2]
    if cells < 1 or total % cells:
        raise CycleError(f"the strip is {total} px wide, not a whole number of {cells} cells "
                         "(does it already have a stand cell?)")
    cw = total // cells
    ref = [strip[:, i * cw:(i + 1) * cw] for i in range(cells)]
    spans = [_cell_figure(c) for c in ref]
    ref_h = float(np.median([b - t + 1 for t, b in spans]))
    ref_bottom = int(np.median([b for _, b in spans]))
    stand = list(stand_frames)
    if not stand:
        raise CycleError("the stand clip has no frames")
    keyed = key_frames([stand[-1]])[0]
    if _touches_edge(keyed[..., 3]):
        raise CycleError("the figure touches the stand clip's edge: regenerate with more room around the walker")
    t0, t1, cx = _torso(keyed[..., 3])
    s = ref_h / (t1 - t0 + 1)
    im = _resize(keyed, (round(keyed.shape[1] * s), round(keyed.shape[0] * s)))
    cell = np.zeros((ch, cw, 4), np.uint8)
    if _paste(cell, im, round(cw / 2 - cx * s), round(ref_bottom + 1 - (t1 + 1) * s), _OPAQUE, 2):
        raise CycleError("the standing figure does not fit a cell of this strip")
    return np.concatenate([strip, cell], axis=1)


def like_geometry(strip, cells, info=None):
    """Cell geometry of an existing strip (`cells` walk cells, plus a stand cell when the map says so or the width
    only divides that way): cell_w, cell_h, figure_h, baseline_y, torso_x and the stand cell (or None)."""
    strip = np.asarray(strip)
    ch, total = strip.shape[:2]
    if info and info.get("stand_cell") is not None:
        tot = cells + 1
    elif total % cells == 0:
        tot = cells
    elif total % (cells + 1) == 0:
        tot = cells + 1
    else:
        raise CycleError(f"the --like strip is {total} px wide: not {cells} cells, or {cells} plus a stand cell")
    if total % tot:
        raise CycleError(f"the --like strip is {total} px wide: not {tot} cells")
    cw = total // tot
    cs = [strip[:, i * cw:(i + 1) * cw] for i in range(cells)]
    try:
        spans = [_cell_figure(c) for c in cs]
    except IndexError:
        raise CycleError("a cell of the --like strip is empty") from None
    figure_h, baseline = int(np.median([b - t + 1 for t, b in spans])), int(max(b for _, b in spans))
    if info and info.get("cell_w") == cw and "baseline_y" in info and "figure_h" in info:
        figure_h, baseline = int(info["figure_h"]), int(info["baseline_y"])  # the pinned values, not re-measured
    return {"cell_w": cw, "cell_h": ch, "figure_h": figure_h, "baseline_y": baseline, "torso_x": cw / 2,
            "stand": strip[:, cells * cw:].copy() if tot > cells else None}


# ------------------------------------------------------------ loop_repick
def _premultiplied(canvas):
    p = canvas.astype(np.float32)
    p[..., :3] *= p[..., 3:] / 255.0
    return p


def _unpremultiplied(p):
    a = np.maximum(p[..., 3:], 1e-3) / 255.0
    out = p.copy()
    out[..., :3] = np.where(p[..., 3:] > 0.5, p[..., :3] / a, 0)
    return np.clip(out.round(), 0, 255).astype(np.uint8)


class _Flow:
    """Premultiplied frames at 1/q size and the DIS flow between neighbours, both ways, computed on demand."""

    def __init__(self, cv2, al, q):
        self.cv2, self.al, self.q = cv2, al, q
        self.dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
        self._frames, self._gray, self._flow = {}, {}, {}
        self.n = al.n
        p0 = self.frame(0)
        self.grid = np.meshgrid(np.arange(p0.shape[1], dtype=np.float32), np.arange(p0.shape[0], dtype=np.float32))

    def frame(self, i):
        if i not in self._frames:
            p = _premultiplied(self.al.canvas(i))
            if self.q > 1:
                p = self.cv2.resize(p, (p.shape[1] // self.q, p.shape[0] // self.q), interpolation=self.cv2.INTER_AREA)
            self._frames[i] = p
        return self._frames[i]

    def _g(self, i):
        if i not in self._gray:
            p = self.frame(i)
            mix = np.clip(p[..., :3] * 0.7 + p[..., 3:] * 0.3, 0, 255).astype(np.uint8)
            self._gray[i] = self.cv2.cvtColor(mix, self.cv2.COLOR_RGB2GRAY)
        return self._gray[i]

    def flow(self, i):
        if i not in self._flow:
            self._flow[i] = (self.dis.calc(self._g(i), self._g(i + 1), None),
                             self.dis.calc(self._g(i + 1), self._g(i), None))
        return self._flow[i]

    def at(self, t):
        """The premultiplied frame at clip time t: two backward warps (frame i along its flow toward i+1, frame
        i+1 back toward i), blended by the fraction. A whole frame number returns that frame."""
        i = int(np.floor(t))
        f = t - i
        if f < 1e-3 or i >= self.n - 1:
            return self.frame(min(i, self.n - 1))
        fw, bw = self.flow(i)
        gx, gy = self.grid
        a = self.cv2.remap(self.frame(i), gx - f * bw[..., 0], gy - f * bw[..., 1], self.cv2.INTER_LINEAR, borderValue=0)
        b = self.cv2.remap(self.frame(i + 1), gx - (1 - f) * fw[..., 0], gy - (1 - f) * fw[..., 1],
                           self.cv2.INTER_LINEAR, borderValue=0)
        return a * (1 - f) + b * f


def loop_repick(frames, cells=16, periods=(14, 40), *, like=None, skip=4, height=760):
    """Re-cut a clip for the smoothest loop -> (uint8 RGBA strip, map dict). Needs OpenCV (exit 6 when missing).
    Every cycle length in `periods` (clip frames, lo..hi) and every start from `skip` on is tried in half-frame
    steps on a 1/4-size copy; each candidate's cells are sampled evenly in time and scored by the worst
    metrics.smoothness number against its limit; the best is rendered at full size. `like` (like_geometry)
    keeps an existing strip's cell size, figure height, baseline and stand cell; without it the cells are sized
    like cut_cycle's (tallest figure = `height` px)."""
    cv2 = require_cv2()
    _check_cells(cells, height)
    lo, hi = periods
    if not 2 <= lo <= hi:
        raise ValueError(f"periods must be lo..hi with 2 <= lo <= hi, got {periods}")
    al = _Aligned(key_frames(frames))
    n = al.n
    q = 4
    while q > 1 and min(al.width, al.height) // q < 32:
        q -= 1
    small = _Flow(cv2, al, q)
    best = None
    for per2 in range(int(lo * 2), int(hi * 2) + 1):  # half-frame steps
        per = per2 / 2
        for s2 in range(int(skip * 2), int((n - 1 - per) * 2) + 1):
            s = s2 / 2
            cs = [small.at(s + j * per / cells) for j in range(cells)]
            if any(c[..., 3].max() < _OPAQUE for c in cs):
                continue
            st = metrics.smoothness_premultiplied(np.stack(cs))
            sc = metrics.worst_ratio(st)
            if best is None or sc < best[0]:
                best = (sc, per, s)
    if best is None:
        raise CycleError(f"the clip has {n} frames: too few to cut a {lo}-{hi} frame cycle starting after frame {skip}")
    score, per, start = best
    used = {int(np.floor(t)) for j in range(cells) for t in (start + j * per / cells,)}
    used |= {min(i + 1, n - 1) for i in used}
    edge = sorted(i for i in used if _touches_edge(al.rgba[i][..., 3]))
    if edge:
        raise CycleError(f"the figure touches the clip edge in frame(s) {edge[:8]}: regenerate with "
                         "more room around the walker (or crop the frames wider)")
    full = _Flow(cv2, al, 1)
    canvases = [_unpremultiplied(full.at(start + j * per / cells)) for j in range(cells)]
    if like is not None:
        heights = metrics.figure_heights(canvases)
        k, cw, ch, baseline = like["figure_h"] / float(np.median(heights)), like["cell_w"], like["cell_h"], like["baseline_y"]
    else:
        k, cw = _geometry(al, canvases, height)
        ch, baseline = height, height - 1
    strip = _render(al, canvases, k, cw, ch, baseline, strict=like is not None)
    info = _info(strip, cw, cells, baseline, period=per, start=start, skip=skip, stand_cell=None, search_score=round(score, 3),
                 interp="DIS optical flow")
    if like is not None and like.get("stand") is not None:
        strip = np.concatenate([strip, like["stand"]], axis=1)
        info["stand_cell"] = cells
    return strip, info

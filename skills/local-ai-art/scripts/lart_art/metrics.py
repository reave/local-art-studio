"""Strip metrics: how smooth a looping sprite strip runs, and how well its cells line up.

`cells` are uint8 RGBA arrays of one size (the cells of a strip, left to right). Differences are measured on
PREMULTIPLIED colour, so hidden colour under clear pixels never counts. The four smoothness numbers are
scale-free (each is relative to the median step) and are judged against LIMITS:
  pop     the biggest step / the median step (one jump in an even run)
  spike   the worst cell's distance from the mean of its two neighbours, in median steps (a glitched or doubled frame)
  seam    the wrap step (last cell -> first) / the median step (a loop that does not close)
  jitter  mean change from one step to the next / the median step (an uneven pace)
Needs numpy only.
"""
import numpy as np

from lart_art import alpha

LIMITS = {"pop": 2.6, "spike": 2.0, "seam": 1.8, "jitter": 0.9}
_OPAQUE = 128  # a uint8 alpha above this counts as part of the figure


def _stack(cells):
    cells = list(cells)
    if not cells:
        raise ValueError("no cells to measure")
    return np.stack([alpha.premultiply(c) for c in cells])


def _steps(p):
    return np.abs(np.roll(p, -1, axis=0) - p).mean(axis=(1, 2, 3))


def step_series(cells):
    """Mean |premultiplied difference| between each cell and the next, including the wrap (last -> first):
    one number per cell."""
    return [float(v) for v in _steps(_stack(cells))]


def smoothness_premultiplied(p):
    """The four numbers for an (n, h, w, 4) float array of premultiplied cells (what loop-repick searches on)."""
    p = np.asarray(p, np.float32)
    if p.ndim != 4 or p.shape[0] < 3:
        raise ValueError(f"smoothness needs at least 3 cells, got {p.shape[0] if p.ndim == 4 else p.shape}")
    d = _steps(p)
    med = float(np.median(d)) or 1e-6
    wrap = np.append(d, d[0])
    nb = (np.roll(p, 1, axis=0) + np.roll(p, -1, axis=0)) / 2
    spike = np.abs(p - nb).mean(axis=(1, 2, 3)) / med
    return {"pop": round(float(d.max() / med), 3), "spike": round(float(spike.max()), 3),
            "seam": round(float(d[-1] / med), 3), "jitter": round(float(np.abs(np.diff(wrap)).mean() / med), 3)}


def smoothness(cells):
    """dict(pop, spike, seam, jitter) for a looping set of at least 3 cells."""
    cells = list(cells)
    if len(cells) < 3:
        raise ValueError(f"smoothness needs at least 3 cells, got {len(cells)}")
    return smoothness_premultiplied(_stack(cells))


def worst_ratio(s):
    """The largest number/limit over the four smoothness numbers: 1.0 or less means every limit is met."""
    return max(s[k] / LIMITS[k] for k in LIMITS)


def _rows(cells):
    out = []
    for i, c in enumerate(cells):
        rows = np.where((np.asarray(c)[..., 3] > _OPAQUE).any(axis=1))[0]
        if not len(rows):
            raise ValueError(f"cell {i} has no opaque pixel")
        out.append((int(rows.min()), int(rows.max())))
    return out


def feet_baseline_spread(cells):
    """Pixels between the highest and lowest sole row (lowest opaque row) across the cells."""
    bottoms = [b for _, b in _rows(cells)]
    return max(bottoms) - min(bottoms)


def figure_heights(cells):
    """Each cell's figure height in px (top to lowest opaque row)."""
    return [b - t + 1 for t, b in _rows(cells)]


def size_consistency(cells):
    """Shortest figure height / median figure height (1.0 = every cell the same size)."""
    h = np.array(figure_heights(cells), float)
    return float(h.min() / np.median(h))

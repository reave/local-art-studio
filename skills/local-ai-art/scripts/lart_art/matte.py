"""Where the figures are in a finished frame, weapon and all, so that effects can go behind them.

The frame is compared with the empty set it was animated in. A video model lets the set drift and changes its tones a
little, so the set is first moved, scaled and toned to fit. When a shot has no picture of its empty set, hand-made or
`cutout` mattes can stand in; see `given`."""
import re
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

ZOOM = 0.12        # how much larger or smaller the set may be than its picture
WORST = 0.75       # more of the picture than this can't be figure: then the set doesn't fit


class MatteError(ValueError):
    pass


def _grey(rgb, size):
    g = np.asarray(Image.fromarray(rgb).convert("L").resize(size, Image.BOX), np.float32)
    e = np.hypot(ndimage.sobel(g, 0), ndimage.sobel(g, 1))
    e = np.minimum(e, np.percentile(e, 95))              # so that a bright window doesn't decide it alone
    return e - e.mean()


def _placed(plate, zoom, dx, dy):
    """The plate enlarged round its centre and moved by dx, dy pixels; its edge pixels go on outside it."""
    h, w = plate.shape[:2]
    at = [np.clip((np.arange(n) - (n - 1) / 2 - d) / zoom + (n - 1) / 2, 0, n - 1) for n, d in ((h, dy), (w, dx))]
    p = plate.astype(np.float32)
    for axis, x in enumerate(at):
        i = np.minimum(x.astype(int), p.shape[axis] - 2)
        t = (x - i).astype(np.float32).reshape((-1, 1, 1) if axis == 0 else (1, -1, 1))
        p = np.take(p, i, axis) * (1 - t) + np.take(p, i + 1, axis) * t
    return p


def fit(frame, plate):
    """(zoom, dx, dy) that lays the plate over the frame: every zoom is tried, and the shift comes from where the outlines
    match best."""
    h, w = frame.shape[:2]
    zoom = 1.0
    for shrink, span, steps in ((4, ZOOM, 25), (2, 0.01, 11)):
        size = (w // shrink, h // shrink)
        f, small = np.fft.rfft2(_grey(frame, size)), np.asarray(Image.fromarray(plate).resize(size, Image.BOX))
        best = (-np.inf,)
        for z in zoom + np.linspace(-span, span, steps):
            p = _grey(_placed(small, z, 0, 0).astype(np.uint8), size)
            c = np.fft.irfft2(f * np.conj(np.fft.rfft2(p)), s=size[::-1]) / np.sqrt((p * p).sum() + 1e-6)
            y, x = np.unravel_index(c.argmax(), c.shape)
            if c[y, x] > best[0]:
                part = [c[(y + d) % c.shape[0], x] for d in (-1, 0, 1)], [c[y, (x + d) % c.shape[1]] for d in (-1, 0, 1)]
                off = [(a - b) / (2 * (a - 2 * m + b)) if a - 2 * m + b else 0 for a, m, b in part]
                best = (c[y, x], z, *((v + o + n / 2) % n - n / 2 for v, o, n in ((x, off[1], size[0]), (y, off[0], size[1]))))
        _, zoom, dx, dy = best
        dx, dy = dx * shrink, dy * shrink
    return float(zoom), float(dx), float(dy)


def figures(frame, plate):
    """A soft mask, uint8, 255 where a figure or anything it holds is."""
    h, w = frame.shape[:2]
    if plate.shape != frame.shape:
        raise MatteError(f"the frame is {w}x{h} and the picture of the set {plate.shape[1]}x{plate.shape[0]}")
    f = ndimage.gaussian_filter(frame.astype(np.float32), (0.8, 0.8, 0))

    def apart(p):
        """How far each pixel is outside the range of tones the set has round that place."""
        p = ndimage.gaussian_filter(p, (0.8, 0.8, 0))
        for _ in range(2):                                # the figure is left out of the second fit of the tones
            d = np.abs(f - p).max(2)
            near = d <= np.percentile(d, 50)
            gain = np.clip((f[near].mean(0) + 1) / (p[near].mean(0) + 1), 0.8, 1.25)
            p = p * gain
        low, high = ndimage.minimum_filter(p, (3, 3, 1)), ndimage.maximum_filter(p, (3, 3, 1))
        return np.maximum(np.maximum(f - high, low - f), 0).max(2), np.abs(f - p).max(2)

    d, full = apart(plate.astype(np.float32))
    if (full > 2).mean() > 0.25:                          # more than a small figure: the set may have moved, so look for it
        moved = apart(_placed(plate, *fit(frame, plate)))
        if np.minimum(moved[1], 30).mean() < np.minimum(full, 30).mean():
            d, full = moved
    strong, weak = d > 26, d > float(np.clip(4 * np.percentile(d, 60), 4, 9))   # a set that stands still allows a finer eye
    k = max(1, round(w / 900))
    weak = ndimage.binary_opening(weak, iterations=1) | strong
    seen, n = ndimage.label(weak, np.ones((3, 3)))
    if not n:
        raise MatteError("nothing in the frame differs from the picture of the set")
    m = np.isin(seen, 1 + np.flatnonzero(ndimage.sum(strong, seen, range(1, n + 1)) > 0.00004 * w * h))
    pad = 8 * k
    m = ndimage.binary_closing(np.pad(m, pad, mode="edge"), iterations=4 * k)[pad:-pad, pad:-pad]
    holes, n = ndimage.label(~m)
    size = ndimage.sum(~m, holes, range(1, n + 1))
    m |= np.isin(holes, 1 + np.flatnonzero(size < 0.004 * w * h))
    seen, n = ndimage.label(m, np.ones((3, 3)))
    size = ndimage.sum(m, seen, range(1, n + 1))
    m = np.isin(seen, 1 + np.flatnonzero(size > max(0.0015 * w * h, 0.02 * size.max())))
    if m.mean() > WORST:
        raise MatteError(f"{m.mean():.0%} of the frame differs from the picture of the set, so it is another view of it")
    if not m.any():
        raise MatteError("nothing large enough to be a figure differs from the picture of the set")
    return (ndimage.gaussian_filter(m.astype(np.float32), 0.7) * 255 + 0.5).astype(np.uint8)


def folder(clip):
    return Path(clip).with_suffix(".matte")


def given(clip, number, size):
    """The matte someone put next to the clip: `a.matte/0027.png` for frame 27 of `a.mp4`, white or opaque where the
    figure is. None when there is none."""
    path = next((p for p in folder(clip).glob("*.png") if re.fullmatch(rf"0*{number}", p.stem)), None)
    if not path:
        return None
    with Image.open(path) as im:
        a = im.convert("RGBA").getchannel("A") if "A" in im.getbands() or "transparency" in im.info else im.convert("L")
        if a.size != size:
            raise MatteError(f"{path} is {a.width}x{a.height}, the clip {size[0]}x{size[1]}")
        return np.array(a)

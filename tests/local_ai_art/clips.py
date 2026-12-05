"""Synthetic walk clips shared by the cycle and guard tests."""
import numpy as np

GREEN = (30, 200, 30)
W, H = 128, 192


def put(f, r0, r1, c0, c1, colour):
    f[r0:r1, max(c0, 0):max(c1, 0)] = colour


def make_clip(n=81, period=24, w=W, h=H, dx=0, soles=150):
    """A grey figure on pure green: a body block plus two legs of different widths swinging with `period` frames."""
    frames = []
    cx = w // 2 + dx
    for t in range(n):
        f = np.empty((h, w, 3), np.uint8)
        f[:] = GREEN
        s = np.sin(2 * np.pi * t / period)
        put(f, 40, 118, cx - 14, cx + 14, (120, 120, 130))  # body
        a = cx - 6 + round(8 * s)
        put(f, 110, soles, a - 5, a + 5, (90, 90, 100))  # leg A, 10 px wide
        b = cx + 6 - round(6 * s)
        put(f, 110, soles, b - 3, b + 3, (150, 150, 160))  # leg B, 6 px wide (so a half period is NOT a match)
        frames.append(f)
    return frames


def _flutter(rng, n, corr):
    """Smooth random wobble in [-1, 1] that never repeats: white noise through a Gaussian of `corr` frames."""
    x = rng.normal(size=n + 4 * corr)
    k = np.exp(-0.5 * (np.arange(-2 * corr, 2 * corr + 1) / corr) ** 2)
    x = np.convolve(x, k, "valid")[:n]
    return x / np.abs(x).max()


def make_front_clip(n=81, period=30, seed=3, w=W, h=H):
    """A front-view walker like a real generated one: the stride (arms swing, legs lift in turn, `period` frames) is
    small next to a cape of 16 strips whose hems flutter at random. Frames next to each other look alike, so the
    mismatch is low at short lags; the stride shows only as a moderate dip at `period`. period=None: no stride."""
    rng = np.random.default_rng(seed)
    hems = [_flutter(rng, n, 4) for _ in range(16)]
    frames = []
    cx = w // 2
    for t in range(n):
        f = np.empty((h, w, 3), np.uint8)
        f[:] = GREEN
        s = np.sin(2 * np.pi * t / period) if period else 0.0
        for j, hem in enumerate(hems):  # cape behind the body, each 2 px strip with its own hem
            put(f, 50, 118 + round(22 * hem[t]), cx - 16 + 2 * j, cx - 14 + 2 * j, (110, 60, 60))
        put(f, 40, 112, cx - 12, cx + 12, (120, 120, 130))  # body
        put(f, 48, 92 + round(4 * s), cx - 18, cx - 12, (100, 100, 110))  # arms swing in turn
        put(f, 48, 92 - round(4 * s), cx + 12, cx + 17, (140, 140, 150))
        put(f, 108, 150 - round(4 * max(s, 0)), cx - 11, cx - 1, (90, 90, 100))  # legs lift in turn
        put(f, 108, 150 - round(4 * max(-s, 0)), cx + 2, cx + 8, (150, 150, 160))
        frames.append(f)
    return frames

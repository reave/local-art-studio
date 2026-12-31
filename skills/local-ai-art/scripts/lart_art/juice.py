"""What a hit looks like, drawn into finished frames at exact frame numbers: impact frames, speed lines, smears,
embers and dust. No model is asked for any of it, so each comes out the same every time and never touches the character's
design. Everything is drawn at twice the size and shrunk, so that its edges are as soft as a painting's.

Places are fractions of the picture: 0,0 top left, 1,1 bottom right. Angles are degrees: 0 right, 90 up, 180 left."""
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from scipy import ndimage

BIG = 2


def rgb(text):
    return tuple(int(text[i:i + 2], 16) for i in (1, 3, 5))


def _mask(shape, draw):
    h, w = shape[:2]
    im = Image.new("L", (w * BIG, h * BIG))
    draw(ImageDraw.Draw(im), w * BIG, h * BIG)
    return im.resize((w, h), Image.LANCZOS)


def _over(f, mask, colour, strength=1.0):
    a = np.asarray(mask, np.float32)[..., None] / 255 * strength
    return np.clip(f * (1 - a) + np.array(colour, np.float32) * a + 0.5, 0, 255).astype(np.uint8)


def _glow(f, mask, colour, strength=1.0):
    """Adds light, as a spark does, and never darkens."""
    a = np.asarray(mask, np.float32)[..., None] / 255 * strength
    return (255 - (255 - f.astype(np.float32)) * (1 - a * np.array(colour, np.float32) / 255) + 0.5).clip(0, 255).astype(np.uint8)


def _behind(mask, figure):
    """The drawn mask without the part that lies over the figure, which is grown by a hair so that no light rim is left."""
    if figure is None:
        return mask
    grown = Image.fromarray(figure).filter(ImageFilter.MaxFilter(3))
    return Image.fromarray((np.asarray(mask, np.float32) * (1 - np.asarray(grown, np.float32) / 255) + 0.5).astype(np.uint8))


def impact(f, inverted=True, dark="#000000", light="#FFFFFF", figure=None):
    """Two flat tones; inverted: what was light is dark. With `figure`, a mask from lart_art.matte, everything behind it
    is one tone and the figure a solid shape in the other, with only its folds and joints cut into it as lines. Its outline
    and anything thin, such as a lance, stay whole. Without one, the whole picture is split at its middle brightness."""
    w = f.shape[1]
    grey = Image.fromarray(f).convert("L").filter(ImageFilter.GaussianBlur(w / 900))
    g = np.asarray(grey, np.float32)
    if figure is None:
        a = np.clip((g - float(np.percentile(g, 60))) / 6 + 0.5, 0, 1)
    else:
        inside = figure > 127
        g = np.asarray(grey.filter(ImageFilter.MedianFilter(2 * round(w / 400) + 1)), np.float32)
        # around the figure the tones are carried on outwards, so that its own edge doesn't count as a line
        weight = ndimage.gaussian_filter(inside.astype(np.float32), w / 90)
        near = ndimage.gaussian_filter(g * inside, w / 90) / np.maximum(weight, 1e-3)
        cut = np.clip((near - g - 20) / 4 + 0.5, 0, 1)                          # folds, straps, joints: darker than round them
        r = w / 90
        deep = ndimage.distance_transform_edt(np.pad(inside, 1, mode="edge"))[1:-1, 1:-1]
        thick = ndimage.distance_transform_edt(deep < r) < r                    # parts wide enough to take a line inside
        core = ndimage.gaussian_filter((thick & (deep > w / 300)).astype(np.float32), w / 1300)
        a = figure.astype(np.float32) / 255 * (1 - cut * core)
    a = a[..., None]
    a = 1 - a if inverted else a
    return (np.array(rgb(dark)) * (1 - a) + np.array(rgb(light)) * a + 0.5).astype(np.uint8)


def lines(f, seed, at=(0.5, 0.5), angle=None, clear=0.32, count=70, colour="#FFFFFF", strength=0.6,
          figure=None):
    """Speed lines: towards `at`, or all one way with `angle`. With `figure`, a mask from lart_art.matte, they pass behind
    it. Nothing is drawn within `clear` of `at`, which keeps most of them off a figure that has no mask."""
    r = np.random.default_rng(seed)
    aspect = f.shape[1] / f.shape[0]

    def radial(d, w, h):
        for t in np.sort(r.uniform(0, 2 * math.pi, count)):
            inner = clear * r.uniform(1.0, 1.7)
            half = r.uniform(0.002, 0.011)
            tip = (w * at[0] + math.cos(t) * inner * w, h * at[1] + math.sin(t) * inner * w)
            far = [(w * at[0] + math.cos(t + s) * 1.6 * w, h * at[1] + math.sin(t + s) * 1.6 * w) for s in (-half, half)]
            d.polygon([tip, *far], fill=int(r.integers(120, 256)))

    def straight(d, w, h):
        c, s = math.cos(math.radians(angle)), -math.sin(math.radians(angle))
        for _ in range(count):
            x, y = r.uniform(-0.1, 1.1), r.uniform(-0.1, 1.1)
            off = abs(-(x - at[0]) * s * aspect + (y - at[1]) * c) / aspect    # how far the line passes from `at`
            if off < clear * 0.6:
                continue
            long, half = r.uniform(0.15, 0.5) * w / 2, r.uniform(0.6, 2.2) * w / 1344
            d.polygon([(x * w - c * long, y * h - s * long), (x * w - s * half, y * h + c * half),
                       (x * w + c * long, y * h + s * long), (x * w + s * half, y * h - c * half)], fill=int(r.integers(120, 256)))
    return _over(f, _behind(_mask(f.shape, radial if angle is None else straight), figure), rgb(colour), strength)


def smear(f, step, steps, path, width=0.05, colour="#FFFFFF", strength=0.85, seed=0):
    """The path of a fast blade or fist as one curved brush stroke through three points: many strands, full at the front
    and thinning out behind. On each later frame its tail has caught up further."""
    r = np.random.default_rng(seed)
    a, b, c = (np.array(p, float) for p in path)
    b = 2 * b - (a + c) / 2                               # the curve passes through the middle point
    t = np.linspace(step / steps, 1, 48)[:, None]
    p = (1 - t) ** 2 * a + 2 * t * (1 - t) * b + t ** 2 * c
    u = np.linspace(0, 1, 48)
    strands = 26

    def draw(d, w, h):
        q = p * (w, h)
        way = np.gradient(q, axis=0)
        side = np.stack([-way[:, 1], way[:, 0]], 1) / np.maximum(np.hypot(*way.T), 1e-6)[:, None]
        thick = (width * w / 2 * u ** 0.7 * np.sqrt(np.clip(1 - u ** 8, 0, 1)))[:, None]
        for k in range(strands):
            low, high = (2 * (k + e) / strands - 1 for e in (0, 1.25))
            first, bright = r.uniform(0, 0.45), r.uniform(0.45, 1)
            for i in range(47):
                if u[i] >= first:
                    fade = bright * min(1, (u[i] - first) / 0.5) ** 1.3
                    d.polygon([tuple(q[j] + side[j] * thick[j] * e) for j, e in ((i, low), (i + 1, low), (i + 1, high), (i, high))],
                              fill=round(255 * fade))
    return _over(f, _mask(f.shape, draw).filter(ImageFilter.GaussianBlur(f.shape[1] / 1000)), rgb(colour), strength)


def particles(f, age, life, fps, seed, kind="embers", at=(0.5, 0.5), angle=90, spread=70, count=30, speed=0.7,
              gravity=0.9, colour="#FFB060", strength=1.0):
    """Embers fly out, slow down in the air, fall and go out. Dust barely falls, grows and thins away. `speed` is in
    picture widths a second, `gravity` in widths a second squared."""
    r = np.random.default_rng(seed)
    dust, h, w = kind == "dust", *f.shape[:2]
    way = np.radians(angle + r.uniform(-spread, spread, count))
    v = speed * r.uniform(0.3, 1.0, count) * (0.35 if dust else 1)
    size, lives = r.uniform(0.0012, 0.0032, count) * w, life * r.uniform(0.45, 1.0, count)
    t, drag = age / fps, 4.0 if dust else 1.6             # air slows it: v' = g - drag * v
    g = gravity * (0.05 if dust else 1)
    go = (1 - math.exp(-drag * t)) / drag
    x = at[0] * w + np.cos(way) * v * go * w
    y = at[1] * h + (-np.sin(way) * v * go + g / drag * (t - go)) * w
    left = np.clip(1 - t / lives, 0, 1)

    def draw(d, bw, bh):
        for i in np.flatnonzero(left > 0):
            s = size[i] * BIG * (9 + 30 * (1 - left[i]) if dust else 0.5 + left[i] / 2)
            d.ellipse([x[i] * BIG - s, y[i] * BIG - s, x[i] * BIG + s, y[i] * BIG + s],
                      fill=round(255 * left[i] * (0.55 if dust else 1)))
    m = _mask(f.shape, draw)
    if dust:
        return _over(f, m.filter(ImageFilter.GaussianBlur(w / 110)), rgb(colour), strength)
    f = _glow(f, m.filter(ImageFilter.GaussianBlur(w / 190)).point(lambda p: min(255, p * 3)), rgb(colour), strength * 0.7)
    return _glow(f, m, tuple((c + 255) // 2 for c in rgb(colour)), strength)


def grain(f, seed, amount):
    noise = np.random.default_rng(seed).normal(0, 255 * amount, f.shape[:2])[..., None]
    return np.clip(f + noise + 0.5, 0, 255).astype(np.uint8)


def shake(angle, travel, strike_frames):
    """[(x, y)] for strike.camera: pushed the way the blow went, back and forth, dying out in five frames. `travel` is how
    far the weapon went during the strike, in picture widths. The approved strike (0.43 widths in 3 frames) shook by 14 px
    of 1344; a faster blow shakes more, up to three times that."""
    size = 14 * min(3.0, travel / max(1, strike_frames) / (0.43 / 3))
    c, s = math.cos(math.radians(angle)), -math.sin(math.radians(angle))
    return [(size * (k * c - q * s), size * (k * s + q * c))
            for k, q in ((1, 0.2), (-0.71, -0.2), (0.43, 0.14), (-0.29, -0.07), (0.14, 0.07))]

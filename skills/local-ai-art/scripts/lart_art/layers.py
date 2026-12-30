"""A shot in two layers: one still painting of the set, and a character animated alone over flat green.

A video model redraws the whole frame, so a painted set shimmers and changes behind a moving figure. Here every frame
gets the same set pixels, so only the figure can move."""
import numpy as np
from PIL import Image, ImageFilter
from scipy import ndimage

from . import alpha

GREEN = (0, 255, 0)


class LayerError(ValueError):
    pass


def cover(rgb, size):
    """`rgb` scaled and centre-cropped to fill `size` (width, height)."""
    w, h = size
    im = Image.fromarray(np.asarray(rgb))
    k = max(w / im.width, h / im.height)
    im = im.resize((max(w, round(im.width * k)), max(h, round(im.height * k))), Image.LANCZOS)
    x, y = (im.width - w) // 2, (im.height - h) // 2
    return np.array(im.crop((x, y, x + w, y + h)))


def start_picture(rgba, size, fill=0.9):
    """A cut-out on flat green, for `animate`: the figure's own box fitted to `fill` of `size`, standing on the
    bottom edge. LayerError when the picture isn't a cut-out."""
    rgba = np.asarray(rgba)
    a = rgba[..., 3]
    if a.min() == 255 or not (a > 128).any():
        raise LayerError("the picture has no transparent background; run cutout --clean first")
    ys, xs = np.where(a > 8)
    fig = rgba[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    w, h = size
    k = min(w * fill / fig.shape[1], h * fill / fig.shape[0])
    p = alpha.premultiply(fig)
    tw, th = max(1, round(fig.shape[1] * k)), max(1, round(fig.shape[0] * k))
    p = np.dstack([np.asarray(Image.fromarray(p[..., c].astype(np.float32)).resize((tw, th), Image.LANCZOS))
                   for c in range(4)])
    fig = alpha.unpremultiply(p)
    out = np.zeros((h, w, 4), np.uint8)
    x = (w - tw) // 2
    out[h - th:, x:x + tw] = fig
    return alpha.flatten_on(out, GREEN)


def green_of(frame):
    """The clip's own background colour (a video model never keeps it pure), or LayerError."""
    f = np.asarray(frame).astype(np.float32)
    d = f[..., 1] - np.maximum(f[..., 0], f[..., 2])
    if (d > 85).mean() < 0.05:
        raise LayerError("the clip isn't on a flat green background")
    return np.median(f[d > 85], axis=0)


def key(frame, green):
    """(alpha 0..1, colour) of the figure in one frame. Softer than alpha.key_green, which cuts sprites: thin hair and
    half-covered edge pixels stay, and take their colour from the figure so no green or purple rim is left."""
    f = np.asarray(frame).astype(np.float32)
    full = green[1] - max(green[0], green[2])
    d = (f[..., 1] - np.maximum(f[..., 0], f[..., 2])) / full
    a = 1 - np.clip((d - 0.06) / 0.80, 0, 1)
    lab, n = ndimage.label(a > 0.5)
    if not n:
        raise LayerError("no figure found")
    big = np.bincount(lab.ravel()) >= max(20, a.size // 7000)  # drop compression specks, keep loose hair and gear
    big[0] = False
    # Only what touches a real piece of the figure stays, so faint noise in the green doesn't dirty the set.
    a = a * ndimage.binary_dilation(big[lab], iterations=4)
    solid = ndimage.binary_erosion(a > 0.97)
    if not solid.any():
        raise LayerError("no solid figure found")
    k = a[..., None]
    own = (f - (1 - k) * green) / np.maximum(k, 0.15)
    own = np.clip(np.minimum(own, f.max(axis=2, keepdims=True)), 0, 255)
    low, high = np.minimum(own[..., 0], own[..., 2]), np.maximum(own[..., 0], own[..., 2])
    own[..., 1] = np.clip(own[..., 1], low, high)
    dist, idx = ndimage.distance_transform_edt(~solid, return_indices=True)
    near = own[idx[0], idx[1]]
    thin = np.clip((dist - 4) / 4, 0, 1)[..., None]  # a strand far from any solid pixel keeps its own colour
    return a, np.where(solid[..., None], own, near * (1 - thin) + own * thin)


def compose(frames, plate, blur=0.0, wrap=0.35):
    """Yield each green-screen frame over the same `plate`. The set is resized and blurred once, so its pixels are
    identical in every frame. `wrap` lets that much of the set's light spill onto the figure's edge. LayerError for a
    frame without a figure or a clip that isn't on green."""
    h, w = frames[0].shape[:2]
    green = green_of(frames[0])
    bg = cover(plate, (w, h))
    if blur > 0:
        bg = np.array(Image.fromarray(bg).filter(ImageFilter.GaussianBlur(blur)))
    under = bg.astype(np.float32)
    light = ndimage.gaussian_filter(under, (h / 55, h / 55, 0)) if wrap else None
    for i, f in enumerate(frames):
        try:
            a, fig = key(f, green)
        except LayerError as e:
            raise LayerError(f"frame {i}: {e}") from None
        k = a[..., None]
        if wrap:
            rim = ndimage.gaussian_filter(1 - a, h / 150)[..., None] * k
            fig = 255 - (255 - fig) * (255 - light * rim * wrap) / 255
        yield (fig * k + under * (1 - k)).round().clip(0, 255).astype(np.uint8)

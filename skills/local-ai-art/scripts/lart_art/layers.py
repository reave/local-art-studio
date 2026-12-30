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


def cover(rgb, size, zoom=1.0, at=(0.5, 0.5)):
    """`rgb` scaled to fill `size` (width, height), `zoom` times larger, and cropped. `at` says which part to keep:
    0,0 is the top left, 0.5,0.5 the middle, 1,1 the bottom right."""
    w, h = size
    im = Image.fromarray(np.asarray(rgb))
    k = max(w / im.width, h / im.height) * zoom
    im = im.resize((max(w, round(im.width * k)), max(h, round(im.height * k))), Image.LANCZOS)
    x, y = round((im.width - w) * at[0]), round((im.height - h) * at[1])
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


def cut_off(rgba):
    """The sides of the picture the figure runs off, other than the bottom: its cut would show in the shot."""
    a = np.asarray(rgba)[..., 3] > 128
    return [side for side, edge in (("top", a[0]), ("left", a[:, 0]), ("right", a[:, -1])) if edge.any()]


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
    # Raise green only where the screen showed through: skin, lilac hair and plum cloth have little green of their own.
    own[..., 1] = np.where(a > 0.97, np.minimum(own[..., 1], high), np.clip(own[..., 1], low, high))
    dist, idx = ndimage.distance_transform_edt(~solid, return_indices=True)
    near = own[idx[0], idx[1]]
    # A strand far from any solid pixel keeps its own brightness. A see-through one takes its hue from the figure:
    # what is left of the green there would show as teal or olive specks.
    grey = np.clip((own.mean(axis=2) + 1) / (near.mean(axis=2) + 1), 0.4, 1.6)[..., None]
    strand = np.where(k > 0.97, own, np.clip(near * grey, 0, 255))
    thin = np.clip((dist - 4) / 4, 0, 1)[..., None]
    near = near * (1 - thin) + strand * thin
    # A strip too narrow to have an inside keeps its own colour, or it breaks into streaks. Wider parts don't: their
    # outermost pixels read as opaque but still hold some screen colour.
    wide = ndimage.binary_dilation(ndimage.binary_erosion(a > 0.85, iterations=3), iterations=5)
    keep = np.clip((k - 0.85) / 0.1, 0, 1) * ~wide[..., None]
    colour = np.where(solid[..., None], own, near * (1 - keep) + own * keep)
    # Near the outline, green above the average of red and blue is held to what the figure has further in, or leftover
    # screen light reads as teal or olive. Blonde hair and gold keep theirs.
    edge = ndimage.binary_dilation(a < 0.97, iterations=4)
    deep = ndimage.binary_erosion(solid, iterations=4)
    inside = ndimage.gaussian_filter(deep.astype(np.float32), 8)
    extra = (own[..., 1] - (own[..., 0] + own[..., 2]) / 2) * deep
    extra = ndimage.gaussian_filter(extra, 8) / np.maximum(inside, 1e-4)
    held = np.minimum(colour[..., 1], (colour[..., 0] + colour[..., 2]) / 2 + np.maximum(extra, 0) + 4)
    colour = np.dstack([colour[..., 0], np.where(edge, held, colour[..., 1]), colour[..., 2]])
    # Pull the outline in by half a pixel next to solid parts, where it looks stair-stepped, but not on loose hair.
    pull = 0.5 * (1 - np.clip((dist - 2) / 2, 0, 1)) * ~solid
    return (1 - pull) * a + pull * ndimage.minimum_filter(a, 3), colour


def compose(frames, plate, blur=0.0, wrap=0.35, zoom=1.0, at=(0.5, 0.5)):
    """Yield each green-screen frame over the same `plate`. The set is resized and blurred once, so its pixels are
    identical in every frame. `wrap` lets that much of the set's light spill onto the figure's edge. LayerError for a
    frame without a figure or a clip that isn't on green."""
    h, w = frames[0].shape[:2]
    green = green_of(frames[0])
    bg = cover(plate, (w, h), zoom, at)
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

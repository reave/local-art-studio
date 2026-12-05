"""Alpha and keying helpers: premultiplied alpha, clean cut-out edges, un-mixing a flat tone, green keying.

Arrays are numpy. RGBA is uint8 HxWx4 unless stated. Needs numpy and scipy only.
Degenerate input (no opaque pixel, an image under 3x3, an unsupported dtype or shape) raises AlphaError.
"""
import numpy as np
from scipy import ndimage


class AlphaError(ValueError):
    """The image can't be processed: empty alpha, too small, or an unsupported array."""


def _check_size(h, w):
    if h < 3 or w < 3:
        raise AlphaError(f"image is {w}x{h}; need at least 3x3 pixels")


def _as_rgba(arr):
    """uint8 HxWx4 passes through; uint8 HxWx3 is treated as fully opaque. Anything else raises."""
    arr = np.asarray(arr)
    if arr.dtype != np.uint8:
        raise AlphaError(f"expected a uint8 RGB or RGBA array, got dtype {arr.dtype}")
    if arr.ndim != 3 or arr.shape[2] not in (3, 4):
        raise AlphaError(f"expected an HxWx3 RGB or HxWx4 RGBA array, got shape {arr.shape}")
    _check_size(*arr.shape[:2])
    if arr.shape[2] == 3:
        arr = np.dstack([arr, np.full(arr.shape[:2], 255, np.uint8)])
    return arr


def _as_rgb(arr):
    arr = np.asarray(arr)
    if arr.dtype != np.uint8 or arr.ndim != 3 or arr.shape[2] != 3:
        raise AlphaError(f"expected a uint8 HxWx3 RGB array, got dtype {arr.dtype} shape {arr.shape}")
    _check_size(*arr.shape[:2])
    return arr


def _nearest_fill(rgb, visible):
    """rgb with every pixel outside `visible` replaced by its nearest visible pixel's colour."""
    idx = ndimage.distance_transform_edt(~visible, return_distances=False, return_indices=True)
    return rgb[idx[0], idx[1]]


def premultiply(rgba):
    """RGBA -> float32 HxWx4 with RGB multiplied by alpha (0..255 scale kept). RGB is 0 where alpha is 0."""
    rgba = _as_rgba(rgba)
    out = rgba.astype(np.float32)
    out[..., :3] *= out[..., 3:4] / 255.0
    return out


def unpremultiply(prgba):
    """Premultiplied float HxWx4 -> uint8 RGBA. RGB is 0 where alpha is 0."""
    p = np.asarray(prgba, np.float32)
    if p.ndim != 3 or p.shape[2] != 4:
        raise AlphaError(f"expected an HxWx4 premultiplied array, got shape {p.shape}")
    a = p[..., 3:4]
    rgb = np.where(a > 0, p[..., :3] * 255.0 / np.maximum(a, 1e-6), 0)
    return np.dstack([rgb, a]).round().clip(0, 255).astype(np.uint8)


def clean_edges(rgba, inset=2):
    """Colour of every pixel within `inset` px of the silhouette edge (and outside it) = the nearest pixel
    deeper inside; RGB 0 where alpha is 0. No dark matte, no fringe."""
    rgba = _as_rgba(rgba)
    a = rgba[..., 3]
    if not (a > 0).any():
        raise AlphaError("alpha has no opaque pixel; nothing to clean")
    solid = a > 250
    core = ndimage.binary_erosion(solid, iterations=inset)
    if not core.any():
        core = solid if solid.any() else a > 0
    out = rgba.copy()
    out[..., :3] = np.where(core[..., None], rgba[..., :3], _nearest_fill(rgba[..., :3], core))
    out[a == 0, :3] = 0
    return out


def flatten_on(rgba, tone=(14, 12, 30)):
    """Composite RGBA over a flat tone -> uint8 RGB."""
    rgba = _as_rgba(rgba)
    af = rgba[..., 3:4].astype(np.float32) / 255.0
    flat = rgba[..., :3].astype(np.float32) * af + np.asarray(tone, np.float32) * (1 - af)
    return flat.round().clip(0, 255).astype(np.uint8)


def unmix_flat(rgb_painted, alpha, tone=(14, 12, 30)):
    """Undo flatten_on after a repaint: semi-transparent pixels are un-mixed as (rgb - tone*(1-a))/a, and
    pixels with a < 0.06 take the nearest visible pixel's colour. `alpha` is uint8 HxW. Returns RGBA."""
    rgb = _as_rgb(rgb_painted)
    alpha = np.asarray(alpha)
    if alpha.dtype != np.uint8 or alpha.shape != rgb.shape[:2]:
        raise AlphaError(f"alpha must be uint8 {rgb.shape[:2]}, got {alpha.dtype} {alpha.shape}")
    af = alpha.astype(np.float32)[..., None] / 255.0
    vis = af[..., 0] >= 0.06
    if not vis.any():
        raise AlphaError("alpha has no opaque pixel; nothing to un-mix")
    f = rgb.astype(np.float32)
    f = np.where(vis[..., None], (f - np.asarray(tone, np.float32) * (1 - af)) / np.maximum(af, 0.06), f)
    f = np.where(vis[..., None], f, _nearest_fill(f, vis))
    f[alpha == 0] = 0
    return np.dstack([f, alpha]).round().clip(0, 255).astype(np.uint8)


def largest_blob(alpha, thresh=0.5):
    """Boolean mask of the biggest connected region where alpha > thresh. A uint8 alpha is read as 0..255
    (thresh is then compared on that scale too)."""
    a = np.asarray(alpha)
    if a.ndim != 2:
        raise AlphaError(f"expected a 2-D alpha, got shape {a.shape}")
    lab, n = ndimage.label(a > thresh)
    if n == 0:
        raise AlphaError("alpha has no opaque pixel")
    sizes = ndimage.sum(np.ones(a.shape, np.float32), lab, range(1, n + 1))
    return lab == (1 + int(np.argmax(sizes)))


def key_green(rgb, lo=25, span=60, spill=12):
    """Key a figure off a green screen -> RGBA. Greenness d = g - max(r,b); alpha = clip(1-(d-lo)/span);
    opened twice; the largest blob kept (plus 3 px dilation); colour bled in from solid pixels; green spill
    clamped to g <= max(r,b)+spill."""
    rgb = _as_rgb(rgb)
    f = rgb.astype(np.float32)
    d = f[..., 1] - np.maximum(f[..., 0], f[..., 2])
    a = np.clip(1 - (d - lo) / span, 0, 1)
    a = ndimage.binary_opening(a > 0.5, iterations=2) * a
    if not (a > 0.5).any():
        raise AlphaError("no figure found: the whole image keyed out as green")
    keep = ndimage.binary_dilation(largest_blob(a, 0.5), iterations=3)
    a = a * keep
    solid = a > 0.95
    if not solid.any():
        raise AlphaError("no solid figure pixels after keying; loosen lo/span")
    out = np.where(solid[..., None], rgb, _nearest_fill(rgb, solid)).astype(np.float32)
    out[..., 1] = np.minimum(out[..., 1], np.maximum(out[..., 0], out[..., 2]) + spill)
    return np.dstack([out, a * 255]).round().clip(0, 255).astype(np.uint8)

"""Tiled repaint of a big plate, with the pure pieces the repaint commands share.

A plate is flattened on a flat tone (when it has transparency), scaled, cut into overlapping tiles, each tile is
repainted by a callback (the command's img2img job), and the tiles are feathered back together into ONE float32
canvas plus ONE weight canvas, so memory is about 16 bytes per output pixel however many tiles there are.
Arrays are numpy uint8 unless stated. Needs numpy, Pillow and scipy only; no ComfyUI.

Degenerate input raises alpha.AlphaError (fully transparent, under 3x3) or ValueError (a result over
MAX_PLATE_MP, a bad tile size, a bad --keep box or --tone).
"""
import math

import numpy as np
from PIL import Image
from scipy import ndimage

from lart_art import alpha as alpha_mod
from lart_art.alpha import AlphaError

DEFAULT_TONE = (14, 12, 30)  # the flat tone a transparent plate is painted over (same default as alpha.flatten_on)
MAX_PLATE_MP = 200  # refuse a repaint whose canvas would be bigger (float32 canvases cost ~16 B per pixel)
_BAND = 64  # rows per step when finishing / compositing, to keep temporaries small


# ------------------------------------------------------------ tiling and blending
def tile_starts(length, tile=1024, overlap=256):
    """Start offsets of the tiles along one axis. Neighbours overlap by at least `overlap`; the last tile is
    clamped to the edge, so every pixel is covered. A length that fits in one tile gives [0]."""
    if tile <= 0 or not 0 <= overlap < tile:
        raise ValueError(f"need 0 <= overlap < tile, got tile={tile} overlap={overlap}")
    if length <= tile:
        return [0]
    return list(range(0, length - tile, tile - overlap)) + [length - tile]


def _ramp(n, overlap):
    """1-D weights of a tile n px long: a half-pixel-centred linear ramp over `overlap` px at both ends, 1 between.
    Two tiles that overlap by exactly `overlap` px have ramps that sum to 1 there."""
    i = np.arange(n, dtype=np.float32) + 0.5
    ov = max(float(overlap), 1.0)
    return np.minimum(np.minimum(i / ov, (n - i) / ov), 1.0).astype(np.float32)


def ramp_weights(tile, overlap):
    """float32 tile x tile weights: feathered over `overlap` px at every edge, always above zero."""
    r = _ramp(tile, overlap)
    return np.outer(r, r).astype(np.float32)


class TileBlender:
    """Feather tiles into one float32 canvas + one weight canvas (add tiles one at a time, then result())."""

    def __init__(self, size, overlap=256):
        self.w, self.h = int(size[0]), int(size[1])
        self.overlap = overlap
        self.acc = np.zeros((self.h, self.w, 3), np.float32)
        self.wsum = np.zeros((self.h, self.w), np.float32)

    def add(self, x, y, tile):
        t = np.asarray(tile)
        if t.ndim != 3 or t.shape[2] != 3:
            raise ValueError(f"a tile must be HxWx3, got shape {t.shape}")
        th, tw = t.shape[:2]
        if x < 0 or y < 0 or x + tw > self.w or y + th > self.h:
            raise ValueError(f"tile {tw}x{th} at ({x},{y}) falls outside the {self.w}x{self.h} canvas")
        wt = np.outer(_ramp(th, self.overlap), _ramp(tw, self.overlap))
        self.acc[y:y + th, x:x + tw] += t.astype(np.float32) * wt[..., None]
        self.wsum[y:y + th, x:x + tw] += wt

    def result(self):
        out = np.empty((self.h, self.w, 3), np.uint8)
        for y0 in range(0, self.h, _BAND):
            y1 = min(y0 + _BAND, self.h)
            ws = self.wsum[y0:y1]
            if ws.min() <= 0:
                raise ValueError("the tiles do not cover the whole canvas")
            out[y0:y1] = (self.acc[y0:y1] / ws[..., None]).round().clip(0, 255).astype(np.uint8)
        return out


def blend_tiles(tiles, size, overlap=256):
    """tiles: iterable of (x, y, HxWx3 array); size: (width, height). Returns the feathered uint8 RGB canvas."""
    bl = TileBlender(size, overlap)
    for x, y, t in tiles:
        bl.add(x, y, t)
    return bl.result()


# ------------------------------------------------------------ keeping parts of the source
def text_mask(rgb, min_value=170, min_sat=0.45, min_blob=900):
    """Bool mask of bright, saturated lettering (neon signs) that a model can't write: bright saturated pixels,
    opened once, grown 6 px so letters join into sign blocks, blocks whose bounding box is under `min_blob` px
    dropped as reflection specks, then grown 4 px."""
    rgb = np.asarray(rgb)
    if rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[2] != 3:
        raise AlphaError(f"expected a uint8 HxWx3 RGB array, got dtype {rgb.dtype} shape {rgb.shape}")
    mx = rgb.max(-1).astype(np.float32)
    mn = rgb.min(-1).astype(np.float32)
    core = (mx > min_value) & ((mx - mn) / np.maximum(mx, 1) > min_sat)
    core = ndimage.binary_opening(core, iterations=1)
    lab, n = ndimage.label(ndimage.binary_dilation(core, iterations=6))
    keep = np.zeros(core.shape, bool)
    for i, sl in enumerate(ndimage.find_objects(lab), 1):
        if (sl[0].stop - sl[0].start) * (sl[1].stop - sl[1].start) > min_blob:
            keep[sl] |= lab[sl] == i
    return ndimage.binary_dilation(keep, iterations=4)


def _composite(dst, src, mask, y0=0, x0=0):
    """dst[...] = src*mask + dst*(1-mask) for a float mask, in place, in bands (dst, src uint8 HxWx3)."""
    for b0 in range(0, mask.shape[0], _BAND):
        b1 = min(b0 + _BAND, mask.shape[0])
        m = mask[b0:b1, :, None]
        ys, xs = slice(y0 + b0, y0 + b1), slice(x0, x0 + mask.shape[1])
        d = dst[ys, xs].astype(np.float32)
        dst[ys, xs] = (src[ys, xs] * m + d * (1 - m)).round().clip(0, 255).astype(np.uint8)


def paste_keep(dst, src, boxes, feather=4):
    """Take each box (x0, y0, x1, y1) in pixels from `src` as is, feathered `feather` px at its edge; `dst` is
    changed in place and returned. A box running off the image is clipped; an empty box raises ValueError."""
    h, w = dst.shape[:2]
    for box in boxes:
        x0, y0, x1, y1 = (int(v) for v in box)
        if x1 <= x0 or y1 <= y0:
            raise ValueError(f"empty box {tuple(box)}: need x1 > x0 and y1 > y0")
        x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, w), min(y1, h)
        if x1 <= x0 or y1 <= y0:
            continue  # entirely off the image
        pad = int(math.ceil(3 * feather))
        wx0, wy0, wx1, wy1 = max(x0 - pad, 0), max(y0 - pad, 0), min(x1 + pad, w), min(y1 + pad, h)
        m = np.zeros((wy1 - wy0, wx1 - wx0), np.float32)
        m[y0 - wy0:y1 - wy0, x0 - wx0:x1 - wx0] = 1.0
        if feather > 0:
            m = ndimage.gaussian_filter(m, feather, mode="nearest")
        _composite(dst, src, m, wy0, wx0)
    return dst


# ------------------------------------------------------------ argument parsing
def parse_box(text):
    """'x0,y0,x1,y1' -> ints, x1 > x0 and y1 > y0. ValueError otherwise."""
    try:
        x0, y0, x1, y1 = (int(round(float(v))) for v in str(text).split(","))
    except ValueError:
        raise ValueError(f"--keep wants x0,y0,x1,y1 (numbers), got '{text}'") from None
    if x1 <= x0 or y1 <= y0:
        raise ValueError(f"--keep '{text}': need x1 > x0 and y1 > y0")
    return x0, y0, x1, y1


def parse_tone(text):
    """'r,g,b' -> three ints 0..255. ValueError otherwise."""
    try:
        vals = tuple(int(v) for v in str(text).split(","))
    except ValueError:
        raise ValueError(f"--tone wants r,g,b (three whole numbers 0-255), got '{text}'") from None
    if len(vals) != 3 or any(not 0 <= v <= 255 for v in vals):
        raise ValueError(f"--tone wants r,g,b (three whole numbers 0-255), got '{text}'")
    return vals


# ------------------------------------------------------------ plates
def plate_size(width, height, scale):
    """Canvas size after scaling: the source size times `scale`, rounded to whole pixels (the geometry is kept, so
    anchors scale exactly). ValueError if either side comes out under 8 px or the canvas is over MAX_PLATE_MP."""
    if scale <= 0:
        raise ValueError(f"--scale must be above 0, got {scale}")
    w, h = round(width * scale), round(height * scale)
    if w < 8 or h < 8:
        raise ValueError(f"a {width}x{height} plate at scale {scale:g} is {w}x{h}; need at least 8x8 pixels")
    if w * h > MAX_PLATE_MP * 1e6:
        raise ValueError(f"a {width}x{height} plate at scale {scale:g} is {w}x{h} ({w * h / 1e6:.0f} megapixel; "
                         f"limit {MAX_PLATE_MP}): lower --scale or repaint a crop")
    return w, h


def _rgba_array(img):
    """Any PIL mode (RGB, RGBA, L, LA, P, ...) -> uint8 HxWx4 view; AlphaError if tiny or fully transparent."""
    arr = np.asarray(img.convert("RGBA"))
    h, w = arr.shape[:2]
    if h < 3 or w < 3:
        raise AlphaError(f"image is {w}x{h}; need at least 3x3 pixels")
    if arr[..., 3].max() == 0:
        raise AlphaError("the plate is fully transparent: nothing to repaint")
    return arr


def check_plate(img, scale=2.0, tile=1024, overlap=256):
    """Validate before any job is staged: returns the canvas (width, height) or raises AlphaError / ValueError."""
    tile_starts(1, tile, overlap)  # tile / overlap sanity
    arr = _rgba_array(img)
    return plate_size(arr.shape[1], arr.shape[0], scale)


def scale_guide(guide, size, nearest=False):
    """A guide (PIL image or array) -> uint8 HxWx3 at the plate's canvas size, resized exactly as the plate is.
    nearest=True (segmentation maps) takes the nearest pixel so no blended colour enters; otherwise LANCZOS."""
    im = guide if isinstance(guide, Image.Image) else Image.fromarray(np.asarray(guide))
    im = im.convert("RGB")
    if im.size != tuple(size):
        im = im.resize(tuple(size), Image.NEAREST if nearest else Image.LANCZOS)
    return np.asarray(im)


def repaint_plate(img, repaint_tile, *, scale=2.0, tile=1024, overlap=256, tone=DEFAULT_TONE, keep=(),
                  keep_text=False, on_tile=None, guides=()):
    """Repaint a PIL image in tiles. `repaint_tile(rgb_array, x, y)` returns the repainted tile (any size; it is
    resized back). `keep` boxes are in SOURCE pixels. `guides` is a list of {"image", "nearest"} the size of `img`;
    each is scaled like the plate (its "image" is then set to None to free the original) and, when given, `repaint_tile(crop, x, y, guides=[crop of each guide])` is called.
    Returns a dict:
      result   uint8 RGBA (alpha restored, flat tone un-mixed) for a plate with transparency, else RGB
      tiles    the blended repaint before any pasting (RGB)
      textmask float 0..1 mask of the pasted lettering, or None
    """
    W, H = check_plate(img, scale, tile, overlap)
    arr = _rgba_array(img)
    sh, sw = arr.shape[:2]
    a_src = arr[..., 3]
    has_alpha = a_src.min() < 255
    flat = alpha_mod.flatten_on(arr, tone) if has_alpha else arr[..., :3]
    base = Image.fromarray(flat)
    if (W, H) != base.size:
        base = base.resize((W, H), Image.LANCZOS)
    a_big = None
    if has_alpha:
        a_big = np.asarray(Image.fromarray(a_src).resize((W, H), Image.LANCZOS)) if (W, H) != (sw, sh) else a_src
    src = np.asarray(base)
    gsrc = []
    for g in guides:
        gsrc.append(scale_guide(g["image"], (W, H), g.get("nearest", False)))
        g["image"] = None  # release the full-size original: each guide is held once, at canvas size

    tw, th = min(tile, W), min(tile, H)
    xs, ys = tile_starts(W, tile, overlap), tile_starts(H, tile, overlap)
    blender = TileBlender((W, H), overlap)
    n = 0
    for ty in ys:
        for tx in xs:
            crop = np.ascontiguousarray(src[ty:ty + th, tx:tx + tw])
            if gsrc:
                gcrops = [np.ascontiguousarray(g[ty:ty + th, tx:tx + tw]) for g in gsrc]
                got = np.asarray(repaint_tile(crop, tx, ty, guides=gcrops))
            else:
                got = np.asarray(repaint_tile(crop, tx, ty))
            if got.shape[:2] != crop.shape[:2]:
                got = np.asarray(Image.fromarray(got).resize((tw, th), Image.LANCZOS))
            blender.add(tx, ty, got[..., :3])
            n += 1
            if on_tile:
                on_tile(n, len(xs) * len(ys), tx, ty)
    tiles = blender.result()
    out = tiles.copy()

    textmask = None
    if keep_text:
        tm = ndimage.gaussian_filter(text_mask(src).astype(np.float32), 6)
        _composite(out, src, tm)
        textmask = tm
    boxes = []
    for box in keep:
        x0, y0, x1, y1 = (round(v * scale) for v in box)
        boxes.append((x0, y0, x1, y1))
    if boxes:
        paste_keep(out, src, boxes)

    if has_alpha:
        result = alpha_mod.unmix_flat(out, a_big, tone)
    else:
        result = out
    return {"result": result, "tiles": tiles, "textmask": textmask}

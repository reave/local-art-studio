"""Objective check of a painted image against the guide silhouette it was painted from (a depth, pose or mask guide).

The painted foreground is whatever differs from the image's OWN background: the median colour of a 6 px frame,
pixels more than 24 apart (sum of channel differences) or saturated by more than 30, opened twice. A fixed
brightness cut marked dark hulls on a dark backdrop as empty, so the border colour is used instead.
Needs numpy, Pillow and scipy only.

Scores (all 0..1 floats): iou = painted AND guide over painted OR guide; fill = painted inside the guide / guide;
spill = painted outside the guide / painted; coverage = the guide's share of the frame.
"""
import numpy as np
from PIL import Image
from scipy.ndimage import binary_opening

FRAME = 6  # px of border sampled for the background colour
DIFF = 24
SAT = 30
ALPHA_MIN = 8


def _rgb(a):
    a = np.asarray(a)
    if a.ndim == 2:
        a = np.dstack([a] * 3)
    if a.ndim != 3 or a.shape[2] not in (3, 4) or a.shape[0] < 1 or a.shape[1] < 1:
        raise ValueError(f"expected a non-empty HxW, HxWx3 or HxWx4 image array, got shape {a.shape}")
    return a[..., :3]


def foreground(painted_rgb):
    """Bool mask of the painted subject: pixels unlike the image's own border colour."""
    a = _rgb(painted_rgb).astype(np.float32)
    f = min(FRAME, a.shape[0], a.shape[1])
    border = np.concatenate([a[:f].reshape(-1, 3), a[-f:].reshape(-1, 3),
                             a[:, :f].reshape(-1, 3), a[:, -f:].reshape(-1, 3)])
    bg = np.median(border, 0)
    diff = np.abs(a - bg).sum(2)
    sat = a.max(2) - a.min(2)
    return binary_opening((diff > DIFF) | (sat > SAT), iterations=2)


def load_mask(path):
    """A guide mask file -> bool array: its alpha channel when it carries one, else brightness above half."""
    with Image.open(path) as im:
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            alpha = np.asarray(im.convert("RGBA"))[..., 3]
            if alpha.min() < 255:
                return alpha > ALPHA_MIN
        return np.asarray(im.convert("L")) > 127


def score(painted_rgb, guide_mask):
    """{"iou", "fill", "spill", "coverage"} of the painted subject against a bool guide mask. A painted image of
    another size is scaled to the mask's. ValueError for an empty mask or an unusable array."""
    g = np.asarray(guide_mask).astype(bool)
    if g.ndim != 2 or g.size == 0:
        raise ValueError(f"the guide mask must be a non-empty 2-D array, got shape {g.shape}")
    if not g.any():
        raise ValueError("the guide mask is empty: nothing to compare against")
    p = _rgb(painted_rgb)
    if p.shape[:2] != g.shape:
        p = np.asarray(Image.fromarray(np.ascontiguousarray(p)).resize((g.shape[1], g.shape[0]), Image.LANCZOS))
    f = foreground(p)
    inter = int((f & g).sum())
    union = int((f | g).sum())
    return {"coverage": float(g.mean()),
            "iou": inter / max(union, 1),
            "fill": inter / max(int(g.sum()), 1),
            "spill": int((f & ~g).sum()) / max(int(f.sum()), 1)}


def passes(scores, iou=0.70, fill=0.80, spill=0.20, coverage=0.03):
    """True when every score clears its threshold (spill is a ceiling, the others floors)."""
    return (scores["coverage"] >= coverage and scores["iou"] >= iou
            and scores["fill"] >= fill and scores["spill"] <= spill)

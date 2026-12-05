"""Lighting variants that show: the graded init for `lora expand --lighting`, and the measurement behind the captions.

img2img at 0.55 under a canny control kept the knight test pick's structure but barely changed its light (live check,
plan 3b finding 4), and the captions still said "moonlight, cold blue highlights". So:

  grade(): the init image is the pick pushed towards its lighting phrase first (a fixed per-phrase table of RGB gains,
           a gamma and an optional directional gradient). Moderate on purpose: it is a starting point for img2img,
           not the final look.
  measure(): after generation, the figure's mean luminance and colour shift against the pick. `build` writes a
           lighting tag only when `shift` reaches LIGHT_TAG_MIN.

The grades and LIGHT_TAG_MIN are provisional until the GPU check. Pillow and numpy only.
"""
import numpy as np
from PIL import Image

LIGHT_TAG_MIN = 0.06  # provisional: none of the eight knight test relights (highest 0.05, a plain brightening) reaches it
HUE_WEIGHT = 4.0  # a chromaticity distance of 0.015 (a clear tint) counts like a luminance shift of 0.06

# phrase -> (r, g, b gains, gamma (>1 darkens the mids), gradient or None). gradient = (angle, strength): the image
# brightens towards the direction `angle` (degrees; 0 = right, 90 = bottom, 180 = left, 270 = top) by +-strength.
NEUTRAL = ((1.0, 1.0, 1.0), 1.0, None)
GRADES = {
    "warm golden rim light, soft shadows": ((1.10, 1.00, 0.86), 1.0, (0, 0.25)),
    "cool blue ambient light, teal reflections": ((0.86, 1.02, 1.08), 1.05, None),
    "soft overcast daylight, gentle shading": ((0.98, 1.00, 1.03), 0.95, None),
    "dramatic side lighting, deep shadows": ((1.00, 1.00, 1.00), 1.30, (180, 0.50)),
    "neon amber and cyan ambient light": ((1.12, 1.00, 0.88), 1.10, (0, 0.30)),
    "warm sunset backlight, long shadows": ((1.12, 0.98, 0.80), 1.20, (0, 0.30)),
    "flat even studio lighting": ((1.00, 1.00, 1.00), 1.0, None),
    "moonlight, cold blue highlights": ((0.80, 0.92, 1.15), 1.35, (270, 0.30)),
}


def grade_for(phrase):
    """The (gains, gamma, gradient) for a lighting phrase; an unknown phrase gets the neutral grade."""
    return GRADES.get(phrase, NEUTRAL)


def grade(src, phrase, dst):
    """Write `src` graded towards `phrase` to `dst` (RGB PNG) and return dst. Per channel: x * gain, then x ** gamma,
    then times a ramp 1 + strength * t, t running from -1 to 1 across the image along the gradient's angle."""
    gains, gamma, gradient = grade_for(phrase)
    with Image.open(src) as im:
        a = np.asarray(im.convert("RGB"), np.float32) / 255
    a = np.clip(a * np.asarray(gains, np.float32), 0, 1) ** gamma
    if gradient:
        angle, strength = np.radians(gradient[0]), gradient[1]
        h, w = a.shape[:2]
        y = (np.arange(h, dtype=np.float32) - (h - 1) / 2) / max(h / 2, 1)
        x = (np.arange(w, dtype=np.float32) - (w - 1) / 2) / max(w / 2, 1)
        t = np.clip(x[None, :] * np.cos(angle) + y[:, None] * np.sin(angle), -1, 1)
        a = a * (1 + strength * t)[..., None]
    Image.fromarray((np.clip(a, 0, 1) * 255 + 0.5).astype(np.uint8)).save(dst)
    return dst


def _figure_mask(path):
    """The figure in `path`: its alpha when it has one, else the pixels unlike the background ring. The whole picture
    when no figure is found."""
    from lart_art.lora import dataset
    with Image.open(path) as im:
        rgba = im.convert("RGBA")
    alpha = rgba.getchannel("A") if rgba.getchannel("A").getextrema()[0] < 255 else None
    mask = dataset._foreground(rgba.convert("RGB"), alpha)
    return mask if mask.sum() >= 0.01 * mask.size else np.ones(mask.shape, bool)


def _mean_rgb(path, mask):
    with Image.open(path) as im:
        a = np.asarray(im.convert("RGB").resize((mask.shape[1], mask.shape[0]), Image.LANCZOS), np.float64) / 255
    return a[mask].mean(0)


def measure(pick, img):
    """How far the figure moved from the pick: {"lum": mean luma change (signed, 0..1), "hue": chromaticity distance of
    the mean colour (grey armour has no stable hue angle, so the mean colour's r,g,b share is compared), "shift":
    max(|lum|, HUE_WEIGHT * hue)}. Both are read inside the PICK's figure mask (the relight keeps the structure, and a
    mask found on a relit picture drifts with the light); `img` is scaled to the pick's size. Rounded to 4 places."""
    mask = _figure_mask(pick)
    p, q = _mean_rgb(pick, mask), _mean_rgb(img, mask)
    luma = np.array([0.2126, 0.7152, 0.0722])
    lum = float(q @ luma - p @ luma)
    hue = float(np.linalg.norm(q / max(q.sum(), 1e-9) - p / max(p.sum(), 1e-9)))
    return {"lum": round(lum, 4), "hue": round(hue, 4), "shift": round(max(abs(lum), HUE_WEIGHT * hue), 4)}


def too_subtle(item):
    """True for a lighting image whose stored measurement is under LIGHT_TAG_MIN. An unmeasured one is not."""
    m = item.get("light_shift")
    return item.get("origin") == "lighting" and isinstance(m, dict) and m.get("shift", 1.0) < LIGHT_TAG_MIN

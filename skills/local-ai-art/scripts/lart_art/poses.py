"""OpenPose guide sheets: a 4-view (front, 3/4, side, back) A-pose skeleton turnaround, COCO-18, drawn on black in
the standard controlnet_aux colours so the SDXL OpenPose ControlNet reads it. CPU only, Pillow and numpy.

The skeleton is a hand-built 3-D point set in figure-height units, turned by a yaw per view and projected flat.
Face joints that would be behind the head are left out (the back view has no nose or eyes).
"""
import math

import numpy as np
from PIL import Image, ImageDraw

# controlnet_aux's COCO-18 joint colours, and its limb pairs (1-based joint numbers, neck = 2)
COLORS = [[255, 0, 0], [255, 85, 0], [255, 170, 0], [255, 255, 0], [170, 255, 0], [85, 255, 0], [0, 255, 0],
          [0, 255, 85], [0, 255, 170], [0, 255, 255], [0, 170, 255], [0, 85, 255], [0, 0, 255], [85, 0, 255],
          [170, 0, 255], [255, 0, 255], [255, 0, 170], [255, 0, 85]]
LIMBS = [[2, 3], [2, 6], [3, 4], [4, 5], [6, 7], [7, 8], [2, 9], [9, 10], [10, 11], [2, 12], [12, 13], [13, 14],
         [2, 1], [1, 15], [15, 17], [1, 16], [16, 18]]
FACE = {0, 14, 15, 16, 17}  # nose, eyes, ears (0-based)
BUILDS = ("female", "male", "neutral")
DEFAULT_YAWS = (0, 45, 90, 180)
MIN_SIDE = 64


def body(build):
    """18 joints (x, y, z) in figure-height units; the character's right is -x in the front view, +z faces the viewer."""
    if build not in BUILDS:
        raise ValueError(f"build must be one of {', '.join(BUILDS)}, got '{build}'")
    sh = {"female": 0.105, "male": 0.13, "neutral": 0.115}[build]  # half shoulder width
    hp = {"female": 0.075, "male": 0.068, "neutral": 0.07}[build]  # half hip width
    return [
        (0.0, 0.075, 0.04),  # 0 nose
        (0.0, 0.17, 0.0),  # 1 neck
        (-sh, 0.19, 0.0),  # 2 right shoulder
        (-sh - 0.025, 0.36, -0.015),  # 3 right elbow
        (-sh - 0.045, 0.51, 0.01),  # 4 right wrist
        (sh, 0.19, 0.0),  # 5 left shoulder
        (sh + 0.025, 0.36, -0.015),  # 6 left elbow
        (sh + 0.045, 0.51, 0.01),  # 7 left wrist
        (-hp, 0.52, 0.0),  # 8 right hip
        (-hp - 0.005, 0.75, 0.01),  # 9 right knee
        (-hp - 0.01, 0.97, -0.01),  # 10 right ankle
        (hp, 0.52, 0.0),  # 11 left hip
        (hp + 0.005, 0.75, 0.01),  # 12 left knee
        (hp + 0.01, 0.97, -0.01),  # 13 left ankle
        (-0.025, 0.058, 0.032),  # 14 right eye
        (0.025, 0.058, 0.032),  # 15 left eye
        (-0.055, 0.068, 0.0),  # 16 right ear
        (0.055, 0.068, 0.0),  # 17 left ear
    ]


def project(pts, yaw_deg):
    """Turn the points by yaw (degrees) and flatten: [(x, y, visible)]."""
    t = math.radians(yaw_deg)
    out = []
    for i, (x, y, z) in enumerate(pts):
        xp = x * math.cos(t) - z * math.sin(t)
        zp = x * math.sin(t) + z * math.cos(t)
        out.append((xp, y, not (i in FACE and zp < -0.012)))
    return out


def parse_size(text):
    """'1536x768' -> (1536, 768). ValueError otherwise."""
    try:
        w, h = (int(v) for v in str(text).lower().split("x"))
    except ValueError:
        raise ValueError(f"size wants WIDTHxHEIGHT such as 1536x768, got '{text}'") from None
    if w < 1 or h < 1:
        raise ValueError(f"size wants positive numbers, got '{text}'")
    return w, h


def turnaround_sheet(size, build="neutral", yaws=DEFAULT_YAWS):
    """uint8 HxWx3 sheet of one skeleton per yaw, side by side on black. `size` is (width, height)."""
    try:
        W, H = int(size[0]), int(size[1])
    except (TypeError, ValueError, IndexError):
        raise ValueError(f"size must be (width, height), got {size!r}") from None
    if W < MIN_SIDE or H < MIN_SIDE:
        raise ValueError(f"size {W}x{H} is too small; each side needs at least {MIN_SIDE} px")
    pts = body(build)
    img = Image.new("RGB", (W, H), (0, 0, 0))
    d = ImageDraw.Draw(img)
    top, figh = H * 0.05, H * 0.90
    sw = max(4, int(H / 110))
    n = len(yaws)
    for col, yaw in enumerate(yaws):
        cx = W * (col + 0.5) / n
        px = [(cx + x * figh, top + y * figh, v) for x, y, v in project(pts, yaw)]
        for li, (a, b) in enumerate(LIMBS):
            pa, pb = px[a - 1], px[b - 1]
            if pa[2] and pb[2]:
                d.line([pa[:2], pb[:2]], fill=tuple(int(v * 0.6) for v in COLORS[li]), width=sw)
        for i, p in enumerate(px):
            if p[2]:
                r = sw * 0.8
                d.ellipse([p[0] - r, p[1] - r, p[0] + r, p[1] + r], fill=tuple(COLORS[i]))
    return np.asarray(img)

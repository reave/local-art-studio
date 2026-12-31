"""clip-hold: keep one stiff part of a figure (an emblem, a buckle, a plate) as it is in the clip's first frame.

A video model may flutter a metal badge like cloth, and neither a stricter prompt nor another seed prevents it. Here
the part from frame 0 is laid over every frame, moved with the solid area around it."""
import numpy as np

MOST_MOVE, MOST_TURN = 0.03, 8.0   # of the frame's width, and degrees: past that the part would need to be redrawn


class HoldError(ValueError):
    pass


def area(text, size):
    """'X,Y X,Y X,Y ...' -> corner points inside `size` (width, height)."""
    try:
        pts = [tuple(int(v) for v in p.split(",")) for p in text.split()]
        ok = len(pts) >= 3 and all(len(p) == 2 and 0 <= p[0] < size[0] and 0 <= p[1] < size[1] for p in pts)
    except ValueError:
        ok = False
    if not ok:
        raise HoldError(f"--area wants three or more X,Y corners inside the {size[0]}x{size[1]} clip, "
                        f"such as \"652,462 728,410 787,520 700,616\", got '{text}'")
    return pts


def around(pts, size):
    """The box whose solid parts the held area follows, when none is given."""
    x, y = zip(*pts)
    gx, gy = max(40, (max(x) - min(x)) * 3 // 4), max(40, (max(y) - min(y)) * 3 // 4)
    x0, y0 = max(0, min(x) - gx), max(0, min(y) - gy)
    return x0, y0, min(size[0], max(x) + gx) - x0, min(size[1], max(y) + gy) - y0


def hold(cv2, frames, pts, follow):
    """(new frames, most movement in px, most turn in degrees, misfit per frame: how far the part's rim is from what the
    model drew there, 0-255). HoldError when the surroundings can't be followed."""
    first = frames[0]
    h, w = first.shape[:2]
    mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(mask, [np.int32(pts)], 255)
    soft = cv2.GaussianBlur(cv2.erode(mask, np.ones((9, 9))), (0, 0), 2.5).astype(np.float32) / 255
    if soft.max() < 0.9:
        raise HoldError("the --area is too small or too narrow; draw it wider than the part")
    ref = np.zeros((h, w), np.uint8)
    x, y, bw, bh = follow
    ref[y:y + bh, x:x + bw] = 255
    ref[cv2.dilate(mask, np.ones((9, 9))) > 0] = 0
    f0 = first.astype(np.int16)
    ref[f0[..., 1] - np.maximum(f0[..., 0], f0[..., 2]) > 90] = 0   # the green screen says nothing about the figure
    ref = cv2.erode(ref, np.ones((5, 5)))
    rim = ((cv2.dilate(mask, np.ones((13, 13))) > 0) & (cv2.erode(mask, np.ones((5, 5))) == 0)).astype(np.uint8)

    def grey(f):
        return cv2.GaussianBlur(cv2.cvtColor(f, cv2.COLOR_RGB2GRAY), (0, 0), 1).astype(np.float32)

    g0 = grey(first)
    if (ref > 0).sum() < 500 or g0[ref > 0].std() < 3:
        raise HoldError("too little detail around the part to follow; give --follow a larger box of stiff, detailed parts")
    cx, cy = np.mean(pts, axis=0)
    move, turn, m, out, misfit = 0.0, 0.0, np.eye(2, 3, dtype=np.float32), [], []
    for i, f in enumerate(frames):
        try:
            _, m = cv2.findTransformECC(g0, grey(f), m, cv2.MOTION_EUCLIDEAN, (3, 80, 1e-6), ref, 5)
        except cv2.error:
            raise HoldError(f"frame {i}: lost the area around the part; try another --follow box") from None
        step = float(np.hypot(*(m @ np.array([cx, cy, 1]) - (cx, cy))))
        deg = abs(float(np.degrees(np.arctan2(m[1, 0], m[0, 0]))))
        if step > MOST_MOVE * w or deg > MOST_TURN:
            raise HoldError(f"frame {i}: the figure moved {step:.0f} px and turned {deg:.0f} degrees; this only suits "
                            "a part that stays almost still")
        move, turn = max(move, step), max(turn, deg)
        part = cv2.warpAffine(first, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
        s = cv2.warpAffine(soft, m, (w, h))[..., None]
        d = f.astype(np.float32) - part
        edge = cv2.warpAffine(rim, m, (w, h)) > 0
        misfit.append(float(np.abs(d[edge]).mean()) if edge.any() else 0.0)
        same = edge & (np.abs(d).max(axis=2) < 25)
        if same.any():
            part += np.median(d[same], axis=0)   # follow a slow change of light
        out.append((f * (1 - s) + part * s).round().clip(0, 255).astype(np.uint8))
    return out, move, turn, misfit


def before_after(frames, held, pts, misfit, columns=9, worst=3):
    """(picture, frame numbers): the held area through the clip, as made above and as held below, to look for hair or
    cloth crossing it. The `worst` frames, where the rim fits least, are always among them."""
    h, w = frames[0].shape[:2]
    x, y = zip(*pts)
    x0, y0, x1, y1 = max(0, min(x) - 30), max(0, min(y) - 30), min(w, max(x) + 30), min(h, max(y) + 30)
    even = np.linspace(0, len(frames) - 1, min(columns, len(frames))).round().astype(int)
    pick = [int(i) for i in np.union1d(even, np.argsort(misfit)[-worst:])]
    return np.vstack([np.hstack([fs[i][y0:y1, x0:x1] for i in pick]) for fs in (frames, held)]), pick

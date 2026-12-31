"""clip-check: which takes of the same shot kept the character? Each frame is held against the start picture.

It measures what separated good takes from bad ones in tests: a mouth that opens (red pixels beside the skin), and
named parts such as an emblem or a buckle that get redrawn. A whole-face score isn't used: hair crossing the face
moved it more than a real change did, and it ranked one of the worst takes first."""
import numpy as np

PASS, LOOK, REJECT = "pass", "look", "reject"
MOUTH_SHARE = 0.026     # of the mouth box, redder than the skin around it
MOUTH_FRAMES = 5        # up to this many frames barely over it is only worth a look; twice as much in one is a reject
PART_REJECT, PART_LOOK = 0.75, 0.90
FACE_FOUND = 0.50       # below this the face is missing or its eyes are shut, so nothing is claimed about the mouth
TURNS = (-6, -3, 0, 3, 6)


class TakeError(ValueError):
    pass


def box(text, size, what):
    """'X,Y,W,H' -> ints inside `size` (width, height)."""
    try:
        x, y, w, h = (int(v) for v in text.split(","))
    except ValueError:
        raise TakeError(f"{what} wants X,Y,WIDTH,HEIGHT in pixels of the start picture, got '{text}'") from None
    if w < 8 or h < 8 or x < 0 or y < 0 or x + w > size[0] or y + h > size[1]:
        raise TakeError(f"{what} {text} must be at least 8 x 8 and inside the {size[0]}x{size[1]} start picture")
    return x, y, w, h


def face_around(mouth, size):
    x, y, w, h = mouth
    x0, y0 = max(0, x - w * 3 // 2), max(0, y - h * 13 // 5)
    return x0, y0, min(size[0], x0 + 4 * w) - x0, min(size[1], y0 + 4 * h) - y0


def _cut(a, b, grow=0):
    x, y, w, h = b
    x0, y0 = max(0, x - grow), max(0, y - grow)
    return a[y0:y + h + grow, x0:x + w + grow], (x0, y0)


def _match(cv2, area, patch):
    if patch.std() < 1:
        raise TakeError("a box covers a flat colour, so it can't be followed; move it onto the part")
    if area.shape[0] < patch.shape[0] or area.shape[1] < patch.shape[1]:
        return 0.0, (0, 0)
    _, v, _, at = cv2.minMaxLoc(cv2.matchTemplate(area, patch, cv2.TM_CCOEFF_NORMED))
    return float(v), at


def _lab(cv2, rgb):
    return cv2.cvtColor(rgb.astype(np.float32) / 255, cv2.COLOR_RGB2LAB)


def _skin(lab, mouth):
    """The skin's colour, from the ring around the mouth. The whole face box holds too much hair for that."""
    ring, (x0, y0) = _cut(lab, mouth, max(4, mouth[3] // 2))
    x, y, w, h = mouth
    around = np.ones(ring.shape[:2], bool)
    around[y - y0:y - y0 + h, x - x0:x - x0 + w] = False
    return np.median(ring[around], axis=0)


def _red(lab, mouth):
    """Pixels in the mouth box clearly redder than the skin around it, but not bluer: that is purple hair crossing it."""
    d = _cut(lab, mouth)[0] - _skin(lab, mouth)
    return int(((d[..., 1] > 7) & (d[..., 2] > -18)).sum())


def _eye(lab, eye, skin, iris=None):
    p = _cut(lab, eye)[0].reshape(-1, 3)
    if iris is None:
        c = np.linalg.norm(p[:, 1:] - skin[1:], axis=1)
        iris = np.median(p[c >= np.percentile(c, 75)], axis=0)
    near = np.linalg.norm(p[:, 1:] - iris[1:], axis=1) < 0.5 * np.linalg.norm(iris[1:] - skin[1:])
    return int(near.sum()), iris


def measure(cv2, start, frames, mouth, face, parts, eyes=()):
    """One dict per frame: face (how well it was found), mouth (red pixels more than in the start picture, None when
    the face wasn't found), eyes (iris colour left, 1 = as at the start, or None), parts {name: match 0..1}."""
    h, w = start.shape[:2]
    reach = max(8, round(w * 0.015))
    grey0 = cv2.cvtColor(start, cv2.COLOR_RGB2GRAY)
    lab0 = _lab(cv2, start)
    tpl = _cut(grey0, face)[0]
    red0 = _red(lab0, mouth)
    skin = _skin(lab0, mouth)
    eye0 = [(e, *_eye(lab0, e, skin)) for e in eyes]
    mid = (face[0] + face[2] / 2, face[1] + face[3] / 2)
    inner = np.s_[4:-4, 4:-4]
    out = []
    for f in frames:
        grey = cv2.cvtColor(f, cv2.COLOR_RGB2GRAY)
        area, (ax, ay) = _cut(grey, face, 2 * reach)
        best = (-1.0, None)
        for deg in TURNS:
            turn = cv2.getRotationMatrix2D((face[2] / 2, face[3] / 2), deg, 1)
            t = cv2.warpAffine(tpl, turn, tpl.shape[::-1], borderMode=cv2.BORDER_REPLICATE)[inner]
            v, at = _match(cv2, area, t)
            if v > best[0]:
                move = (ax + at[0] - 4 - face[0], ay + at[1] - 4 - face[1])
                best = (v, cv2.getRotationMatrix2D(mid, deg, 1) + np.array([[0, 0, move[0]], [0, 0, move[1]]]))
        found = best[0] >= FACE_FOUND
        row = {"face": round(best[0], 3), "mouth": None, "eyes": None, "parts": {}}
        if found:
            back = cv2.warpAffine(f, best[1], (w, h), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
            lab = _lab(cv2, back)
            row["mouth"] = max(0, _red(lab, mouth) - red0)
            if eye0:
                row["eyes"] = round(min(_eye(lab, e, skin, iris)[0] / max(1, n) for e, n, iris in eye0), 2)
        for name, b in parts.items():
            row["parts"][name] = round(_match(cv2, _cut(grey, b, reach)[0], _cut(grey0, b)[0])[0], 3)
        out.append(row)
    return out


def verdict(rows, mouth):
    """{"result", "why": [...], "mouth_open", "unknown", "eyes_low", "parts": {name: (worst, frame)}}"""
    limit = MOUTH_SHARE * mouth[2] * mouth[3]
    opened = [i for i, r in enumerate(rows) if r["mouth"] is not None and r["mouth"] > limit]
    unknown = [i for i, r in enumerate(rows) if r["mouth"] is None]
    low = [i for i, r in enumerate(rows) if r["eyes"] is not None and r["eyes"] < 0.45]
    why, result = [], PASS
    worst = {n: min((r["parts"][n], i) for i, r in enumerate(rows)) for n in rows[0]["parts"]}

    def add(level, text):
        nonlocal result
        why.append(f"{level}: {text}")
        if result != REJECT:
            result = level

    if opened:
        peak = max(opened, key=lambda i: rows[i]["mouth"])
        clear = len(opened) > MOUTH_FRAMES or rows[peak]["mouth"] > 2 * limit
        add(REJECT if clear else LOOK, f"mouth open in {len(opened)} of {len(rows)} frames, most at frame {peak}")
    for n, (v, i) in worst.items():
        if v < PART_LOOK:
            add(REJECT if v < PART_REJECT else LOOK, f"{n} changed, match {v:.2f} at frame {i}")
    if unknown:
        add(LOOK, f"face not found, or eyes shut, in {len(unknown)} frames, first at frame {unknown[0]}; the mouth there is unknown")
    if low:
        add(LOOK, f"eyes closed or washed out in {len(low)} frames, first at frame {low[0]}")
    return {"result": result, "why": why, "mouth_open": len(opened), "unknown": len(unknown), "eyes_low": len(low),
            "parts": worst}


def rank(verdicts):
    """Best first: result, then the frames with a fault, then the weakest named part."""
    order = {PASS: 0, LOOK: 1, REJECT: 2}
    return sorted(range(len(verdicts)), key=lambda i: (
        order[verdicts[i]["result"]], verdicts[i]["mouth_open"] + verdicts[i]["unknown"] + verdicts[i]["eyes_low"],
        -min([v for v, _ in verdicts[i]["parts"].values()], default=1)))

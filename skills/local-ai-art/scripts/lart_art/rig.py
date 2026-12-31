"""A layered puppet for drawn fighters: torso, limbs, weapon, hair and cape as separate layers on one skeleton.

Every layer is drawn by code from the colours in characters.md, or is a picture someone painted over it. Feet stand on the
ground and the knees follow. Hair and cape hang on chains whose points show where the body was some frames ago, so they
trail and settle on their own. A figure that faces left is posed mirrored but still lit from the same side.

Lengths are in heads. Limb angles: 0 hangs down, 90 points forward, 180 up. Weapon angles: 0 points forward, 90 up."""
import math
import re

import numpy as np
from PIL import Image, ImageChops, ImageDraw

BIG = 2
LAYERS = ("cape", "hair-back", "off-upper", "off-fore", "off-hand", "back-thigh", "back-shin", "back-foot", "front-thigh",
          "front-shin", "front-foot", "torso", "head", "hair-front", "weapon", "arm-upper", "arm-fore", "arm-hand")
WEAPONS = {"sword": 3.4, "lance": 6.4, "none": 0.0}
HAIR = ("short", "long", "ponytail")
COLOURS = {"skin": "#EBC3AE", "hair": "#3A3F55", "eyes": "#4F9BD9", "cloth": "#2B3357", "armor": "#C9CED6", "trim": "#B08D4A",
           "boots": "#2A2630", "cape": "#7A2230", "blade": "#DDE3EA", "grip": "#4A3527"}
POSES = {
    "stand": {"crouch": 0.02, "lean": 0, "feet": [-0.45, 0.45], "arm": [12, 28], "off": [-8, 14], "weapon": -55},
    "guard": {"crouch": 0.1, "lean": 9, "feet": [-1.0, 0.9], "arm": [28, 88], "off": [35, 80], "both": 1, "weapon": 58, "face": "glare"},
    "low": {"crouch": 0.36, "shift": -0.35, "lean": 34, "head": 6, "feet": [-1.7, 1.2], "arm": [-58, -42], "off": [55, 100],
            "weapon": -172, "face": "glare"},
    "draw": {"crouch": 0.24, "shift": -0.4, "lean": 6, "feet": [-1.5, 1.0], "arm": [-62, 62], "off": [70, 85], "weapon": 2, "face": "glare"},
    "raise": {"crouch": 0.14, "shift": -0.2, "lean": -8, "feet": [-1.2, 0.9], "arm": [165, 205], "off": [140, 190], "both": 1,
              "weapon": 128, "face": "glare"},
    "slash": {"crouch": 0.3, "shift": 0.55, "lean": 26, "head": 4, "feet": [-2.1, 1.6], "arm": [88, 98], "off": [-55, -30],
              "weapon": 14, "face": "shout"},
    "lunge": {"crouch": 0.33, "shift": 0.6, "lean": 30, "head": 0, "feet": [-2.2, 1.7], "arm": [88, 90], "off": [-60, -40],
              "weapon": 0, "face": "shout"},
    "chop": {"crouch": 0.34, "shift": 0.45, "lean": 38, "head": 14, "feet": [-1.8, 1.4], "arm": [62, 66], "off": [50, 66], "both": 1,
             "weapon": -28, "face": "shout"},
    "parry": {"crouch": 0.16, "shift": -0.15, "lean": -4, "feet": [-1.2, 0.8], "arm": [58, 128], "off": [50, 120], "both": 1,
              "weapon": 98, "face": "glare"},
    "hit": {"crouch": 0.16, "shift": -0.55, "lean": -24, "head": -22, "feet": [-1.3, 0.6], "arm": [48, 76], "off": [66, 104],
            "weapon": 36, "slide": 1, "face": "hurt"},
    "brace": {"crouch": 0.34, "shift": -0.1, "lean": 30, "head": 8, "feet": [-1.7, 1.0], "arm": [18, 50], "off": [40, 78],
              "weapon": -20, "slide": 1, "face": "glare"},
}
BASE = {"at": 0.5, "crouch": 0.0, "shift": 0.0, "lean": 0, "head": 0, "feet": [-0.5, 0.5], "lift": [0, 0], "arm": [10, 20],
        "off": [-5, 15], "both": 0, "weapon": -45, "squash": 0.0, "rise": 0.0, "slide": 0, "face": "calm"}
LIMITS = {"at": (-1, 2), "crouch": (-0.05, 0.7), "shift": (-2, 2), "lean": (-90, 100), "head": (-60, 60), "feet": (-4, 4), "lift": (0, 3),
          "arm": (-200, 270), "off": (-200, 270), "both": (0, 1), "weapon": (-400, 400), "squash": (-0.25, 0.25), "rise": (0, 4), "slide": (0, 1)}
FACES = ("calm", "glare", "shout", "hurt")


class RigError(ValueError):
    pass


# ---------------------------------------------------------------- who and how
def build(who, t):
    """The puppet of one character, from the tokens of its section: `rig: sword, short hair, cape`."""
    words = [w.strip().lower() for w in t["rig"].split(",") if w.strip()]
    r = {"who": who, "weapon": "none", "hair": "short", "cape": False, "lag": {"hair": 3, "cape": 5, **t.get("lag", {})}, "pictures": {}}
    for w in words:
        if w in WEAPONS:
            r["weapon"] = w
        elif w.removesuffix(" hair") in HAIR:
            r["hair"] = w.removesuffix(" hair")
        elif w == "cape":
            r["cape"] = True
        else:
            raise RigError(f"{who}: rig: '{w}' is not one of {', '.join([*WEAPONS, *(h + ' hair' for h in HAIR), 'cape'])}")
    m = re.search(r"(\d+(?:\.\d+)?)\s*heads", t.get("proportions", ""))
    r["heads"] = float(m[1]) if m else 7.5
    if not 4 <= r["heads"] <= 9:
        raise RigError(f"{who}: proportions: {r['heads']:g} heads tall can't be drawn; give 4 to 9")
    r["colours"] = dict(COLOURS)
    for one in t.get("palette", "").split(","):
        m = re.match(r"\s*([a-z-]+)\s+(#[0-9a-fA-F]{6})\b", one)
        if m and m[1] in COLOURS:
            r["colours"][m[1]] = m[2]
    return r


def pose(text, who="pose"):
    """A pose from its name, or {"pose": NAME, changes}. Only what was given: the rest stays as it was, unless a named pose
    sets it."""
    p = {"pose": text} if isinstance(text, str) else text
    if not isinstance(p, dict) or not p:
        raise RigError(f"{who}: a pose is a name ({', '.join(POSES)}) or an object with changes to it")
    name = p.get("pose")
    if name is not None and name not in POSES:
        raise RigError(f"{who}: no pose called '{name}'. There are {', '.join(POSES)}")
    out = {**{k: v for k, v in BASE.items() if k != "at"}, **POSES[name]} if name else {}
    for k, v in p.items():
        if k == "pose":
            continue
        if k == "face":
            if v not in FACES:
                raise RigError(f"{who}: face must be one of {', '.join(FACES)}")
        elif k == "at" and v == "meet":
            pass
        elif k in LIMITS:
            lo, hi = LIMITS[k]
            each = v if isinstance(BASE[k], list) else [v]
            if not isinstance(each, list) or len(each) != (2 if isinstance(BASE[k], list) else 1) or not all(
                    isinstance(x, (int, float)) and not isinstance(x, bool) and lo <= x <= hi for x in each):
                raise RigError(f"{who}: {k} must be {'two numbers' if isinstance(BASE[k], list) else 'a number'} from {lo:g} to {hi:g}")
        else:
            raise RigError(f"{who}: unknown: {k}. A pose takes pose, face, {', '.join(LIMITS)}")
        out[k] = v
    return out


def between(a, b, t):
    """A pose on the way from a to b. `t` is how far, or gives it for each part of the pose."""
    out, far = {}, t if callable(t) else lambda k: t
    for k, v in a.items():
        x = far(k)
        if isinstance(v, str):
            out[k] = b[k] if x > 0 else v
        elif isinstance(v, list):
            out[k] = [p + (q - p) * x for p, q in zip(v, b[k])]
        else:
            out[k] = v + (b[k] - v) * x
    return out


def step(a, b, now, t, wide, facing):
    """`now`, between a and b, with feet that walk: the one in front goes first, then the other, each lifted on its way,
    instead of both gliding. Someone who is pushed back ("slide") skids on both."""
    go = (b["at"] - a["at"]) * wide * facing
    if abs(go) < 0.25 or b.get("slide") or t >= 1:
        return now
    feet, lift = [], []
    for i in (0, 1):
        first = (i == 1) == (go > 0)
        far = min(1.0, max(0.0, t * 1.8 if first else t * 1.8 - 0.8))
        was, will = (p["at"] * wide * facing + p["feet"][i] for p in (a, b))
        feet.append(was + (will - was) * far - now["at"] * wide * facing)
        lift.append(now["lift"][i] + 0.3 * math.sin(math.pi * far) * min(1.0, abs(will - was)))
    return {**now, "feet": feet, "lift": lift}


def facing(first):
    """{who: 1 right or -1 left}: everyone faces the middle of the others. `first` is where each one stands."""
    mean = lambda w: float(np.mean([x for o, x in first.items() if o != w]))  # noqa: E731
    return {w: 1 if len(first) < 2 or x <= mean(w) else -1 for w, x in first.items()}


def meet(r1, p1, f1, r2, p2, f2, wide, body=False):
    """The `at` that brings the weapon of the first figure onto the weapon (or the body) of the second: crossing it in the
    upper part of both blades and never at the hands, or touching the body with the end of the blade. None when no place does."""
    def line(r, p, f, at, w, name):
        return np.array([(at * w + f * x, y) for x, y in bones(r, p)[name]])
    w1, w2 = wide_of(wide, r1), wide_of(wide, r2)
    k = w1 / w2                                            # both in heads of the first
    other = line(r2, p2, f2, p2["at"], w2, "torso" if body else "weapon") * k
    mine = line(r1, p1, f1, 0.0, w1, "weapon")
    d, e = mine[1] - mine[0], other[1] - other[0]
    best = None
    for u in np.linspace(0.45, 0.98, 54):                  # u of the way up the first weapon, v up the other
        y = mine[0][1] + d[1] * u
        if abs(e[1]) < 1e-6 or not (0.1 if body else 0.3) <= (v := (y - other[0][1]) / e[1]) <= 0.95:
            continue
        at = (other[0][0] + e[0] * v - mine[0][0] - d[0] * u) / w1
        cost = abs(u - (0.92 if body else 0.84)) + 0.5 * abs(v - 0.65)
        if best is None or cost < best[0]:
            best = cost, float(at)
    return best and round(best[1], 5)


def wide_of(wide, r):
    return wide[r["who"]]


# ---------------------------------------------------------------- the skeleton
def _limb(angle):
    a = math.radians(angle)
    return np.array([math.sin(a), -math.cos(a)])


def _reach(a, b, l1, l2, bend):
    """(the joint between, the end) of two bones from a towards b. `bend` 1 or -1 is the side the joint goes to."""
    d = b - a
    far = float(np.hypot(*d))
    n = d / max(far, 1e-6)
    far = min(max(far, abs(l1 - l2) + 1e-3), (l1 + l2) * 0.9995)
    x = (l1 * l1 - l2 * l2 + far * far) / (2 * far)
    y = math.sqrt(max(0.0, l1 * l1 - x * x))
    return a + n * x + np.array([-n[1], n[0]]) * y * bend, a + n * far


def bones(r, p):
    """{name: (start, end)} in heads, y up, 0,0 on the ground under the figure, facing right."""
    k = (r["heads"] - 1) / 6.5
    thigh, shin, ankle, spine, neck, upper, fore = (v * k for v in (1.72, 1.66, 0.26, 2.2, 0.24, 1.22, 1.12))
    hip = np.array([p["shift"], ankle + (thigh + shin) * 0.995 * (1 - p["crouch"]) + p["rise"]])
    up = np.array([math.sin(math.radians(p["lean"])), math.cos(math.radians(p["lean"]))])
    across = np.array([up[1], -up[0]])
    chest = hip + up * spine
    b = {"torso": (hip, chest)}
    top = chest + up * neck
    tilt = math.radians(p["head"] + p["lean"] * 0.35)
    b["head"] = (top, top + np.array([math.sin(tilt), math.cos(tilt)]))
    for i, side in enumerate(("back", "front")):
        foot = np.array([p["feet"][i], ankle + p["lift"][i] + p["rise"]])
        root = hip + across * (0.16 if i else -0.16)
        knee, end = _reach(root, foot, thigh, shin, 1)
        b[f"{side}-thigh"], b[f"{side}-shin"] = (root, knee), (knee, end)
        turn = max(0.0, float(np.hypot(*(foot - root))) - (thigh + shin)) * 0.9    # a leg at full stretch comes up on its toes
        b[f"{side}-foot"] = (end, end + np.array([math.cos(turn), -math.sin(turn)]) * 0.62)
    near, off = chest - up * 0.3 - across * 0.16, chest - up * 0.3 + across * 0.3
    elbow = near + _limb(p["arm"][0]) * upper
    hand = elbow + _limb(p["arm"][1]) * fore
    b["arm-upper"], b["arm-fore"], b["arm-hand"] = (near, elbow), (elbow, hand), (hand, hand + _limb(p["arm"][1]) * 0.36)
    w = math.radians(p["weapon"])
    way = np.array([math.cos(w), math.sin(w)])
    grip = hand + _limb(p["arm"][1]) * 0.16
    behind = {"sword": 0.42, "lance": 2.6, "none": 0}[r["weapon"]]
    b["weapon"] = (grip - way * behind, grip + way * WEAPONS[r["weapon"]])
    free = off + _limb(p["off"][0]) * upper + _limb(p["off"][1]) * fore
    second = grip - way * (0.3 if r["weapon"] == "sword" else 1.1) if r["weapon"] != "none" else free
    want = free + (second - free) * p["both"]
    d1, d2 = _limb(p["off"][0]), want - off
    side = 1 if d1[0] * d2[1] - d1[1] * d2[0] <= 0 else -1
    joint, end = _reach(off, want, upper, fore, side)
    b["off-upper"], b["off-fore"] = (off, joint), (joint, end)
    n = (end - joint) / max(1e-6, float(np.hypot(*(end - joint))))
    b["off-hand"] = (end, end + n * 0.36)
    s = p["squash"]
    if s:
        fit = np.array([1 / math.sqrt(1 - s), 1 - s])
        b = {n: tuple(q * fit for q in ab) for n, ab in b.items()}
    return b


# ---------------------------------------------------------------- shapes, along a bone: x across it (forward), y from its start
def _curve(points, steps=7, closed=True):
    p = np.array(points, float)
    n = len(p)
    out = []
    for i in range(n if closed else n - 1):
        a, b, c, d = (p[(i + j) % n] if closed else p[min(max(i + j, 0), n - 1)] for j in (-1, 0, 1, 2))
        for t in np.arange(steps) / steps:
            out.append(0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t * t + (3 * b - a - 3 * c + d) * t ** 3))
    if not closed:
        out.append(p[-1])
    return np.array(out)


def _tube(*rows):
    """A limb from rows of (place along the bone 0-1, half width behind, half width in front)."""
    return _curve([(-l, y) for y, l, _ in rows] + [(f, y) for y, _, f in reversed(rows)])


SHAPES = {   # y is in lengths of the bone
    "upper": _tube((-0.12, 0.13, 0.13), (0.1, 0.23, 0.22), (0.55, 0.18, 0.18), (1.06, 0.13, 0.13)),
    "fore": _tube((-0.06, 0.13, 0.13), (0.25, 0.18, 0.17), (0.7, 0.14, 0.13), (1.02, 0.11, 0.11)),
    "thigh": _tube((-0.1, 0.24, 0.26), (0.2, 0.36, 0.33), (0.65, 0.27, 0.26), (1.04, 0.19, 0.2)),
    "shin": _tube((-0.07, 0.18, 0.19), (0.25, 0.27, 0.19), (0.65, 0.17, 0.16), (1.04, 0.13, 0.14)),
}
HEAD = _curve([(0.14, -0.02), (-0.06, 0.06), (-0.26, 0.24), (-0.42, 0.55), (-0.3, 0.86), (0.02, 0.97), (0.3, 0.82), (0.385, 0.56),
               (0.375, 0.46), (0.41, 0.36), (0.345, 0.2), (0.29, 0.03)])


FRONT = [(-0.36, 0.95), (-0.12, 1.1), (0.16, 1.1), (0.38, 0.95), (0.47, 0.72), (0.455, 0.5), (0.4, 0.68), (0.35, 0.56), (0.29, 0.75),
         (0.2, 0.53), (0.14, 0.74), (0.0, 0.5), (-0.05, 0.68), (-0.13, 0.08), (-0.2, 0.34), (-0.3, 0.12), (-0.36, 0.34), (-0.5, 0.2),
         (-0.52, 0.5), (-0.5, 0.78)]
TIPS = (5, 7, 9, 11, 13, 15, 17)       # the pointed ends of the locks


# ---------------------------------------------------------------- drawing
def _rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def _mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


class _Pen:
    """Draws filled shapes with an outline and one hard-edged shadow, on a picture twice its final size."""

    def __init__(self, im, mask, unit, line, shadow, light):
        self.im, self.mask, self.unit, self.line, self.shadow, self.light = im, mask, unit, line, shadow, light

    def shape(self, groups, thick=0.045, shade=0.13):
        """[(points, colour)]: all outlines first, then all fills, so that the parts of one limb join without a line."""
        width = max(2, round(thick * self.unit))
        for fill in (False, True):
            for pts, colour in groups:
                pts = np.asarray(pts, float)
                lo = np.floor(pts.min(0)).astype(int) - width - 2
                hi = np.ceil(pts.max(0)).astype(int) + width + 3
                lo, hi = np.maximum(lo, 0), np.minimum(hi, self.im.size)
                if (hi <= lo).any():
                    continue
                size, box = tuple(int(v) for v in hi - lo), tuple(int(v) for v in lo)
                here = [tuple(q) for q in pts - lo]
                m = Image.new("L", size)
                d = ImageDraw.Draw(m)
                d.polygon(here, fill=255)
                if not fill:
                    d.line(here + here[:2], fill=255, width=width * 2, joint="curve")
                    self.im.paste(self.line, box, m)
                    if self.mask:
                        self.mask.paste(255, box, m)
                    continue
                base = _rgb(colour)
                self.im.paste(base, box, m)
                if shade:
                    lit = Image.new("L", size)
                    off = np.array(self.light) * shade * self.unit
                    ImageDraw.Draw(lit).polygon([tuple(q + off) for q in pts - lo], fill=255)
                    self.im.paste(_mix(base, self.shadow, 0.42), box, ImageChops.subtract(m, lit))

    def stroke(self, pts, colour, width):
        ImageDraw.Draw(self.im).line([tuple(q) for q in np.asarray(pts, float)], fill=colour, width=max(1, round(width * self.unit)), joint="curve")

    def flat(self, pts, colour):
        ImageDraw.Draw(self.im).polygon([tuple(q) for q in np.asarray(pts, float)], fill=colour)


def _on(ab, pts, stretch=True):
    """Points along a bone, placed. Across: forward is the side the figure faces when the bone hangs down."""
    a, b = ab
    d = b - a
    long = float(np.hypot(*d)) or 1e-6
    n = d / long
    side = np.array([-n[1], n[0]])
    pts = np.asarray(pts, float)
    return a + side * pts[:, :1] + n * pts[:, 1:] * (long if stretch else 1)


def chain(past, name, root, points, lag):
    """Places the points of something that hangs from the bone `name`. The end is where it would hang if the body were still
    where it was about `lag` frames ago, taken over a stretch of frames so that it swings over instead of jumping; nearer
    the root the delay is shorter. `past(ago)` gives the bones and the way to the stage at that time."""
    out, last = [], None
    n = len(points)
    for k, q in enumerate(points):
        hang = k / max(1, n - 1)                          # the root turns with the body, the end hangs down
        spots = []
        for share in (0.3, 0.7, 1.1, 1.6, 2.2) if k else (0,):
            b, stage = past(lag * hang ** 1.3 * share)
            a, e = b[name]
            d = (e - a) / max(1e-6, float(np.hypot(*(e - a))))
            side = np.array([d[1], -d[0]])
            up, across = (v * (1 - hang) + w * hang for v, w in ((d, np.array([0.0, 1.0])), (side, np.array([1.0, 0.0]))))
            spots.append(stage(a + side * root[0] + d * root[1] + across * q[0] + up * q[1]))
        at = np.mean(spots, 0)
        if last is not None:                              # it can't stretch
            here, was = q - points[k - 1], at - last
            at = last + was * min(1.0, 1.15 * float(np.hypot(*here)) * stage.unit / max(1e-6, float(np.hypot(*was))))
        out.append(at)
        last = at
    return np.array(out)


class Stage:
    """From heads to pixels of the double-size picture."""

    def __init__(self, size, unit, ground, at, facing):
        self.unit, self.facing = unit, facing
        self.zero = np.array([at * size[0], ground * size[1]]) * BIG

    def __call__(self, p):
        return self.zero + np.asarray(p, float) * (self.facing * self.unit, -self.unit)


def _ribbon(line, widths, end=()):
    """A closed shape round a line of points, with extra points for its end."""
    way = np.gradient(line, axis=0)
    side = np.stack([-way[:, 1], way[:, 0]], 1) / np.maximum(np.hypot(*way.T), 1e-6)[:, None]
    w = np.asarray(widths, float)[:, None]
    return np.vstack([line + side * w, *([np.asarray(end)] if len(end) else []), (line - side * w)[::-1]])


def _face(pen, put, look, colours, line):
    """Eyes, brows and mouth of a face turned three quarters."""
    white, iris = (250, 250, 252), _rgb(colours["eyes"])
    for x, w in ((0.09, 0.105), (0.315, 0.06)):
        tall = {"calm": 0.09, "glare": 0.06, "shout": 0.085, "hurt": 0.03}[look]
        eye = [(x - w, 0.47), (x - w * 0.6, 0.47 + tall), (x + w * 0.6, 0.47 + tall), (x + w, 0.46), (x + w * 0.5, 0.47 - tall), (x - w * 0.6, 0.47 - tall)]
        if look == "hurt":
            pen.stroke(put([(x - w, 0.5), (x, 0.455), (x + w, 0.48)]), line, 0.035)
        else:
            pen.flat(put(_curve(eye, 4)), white)
            ix, r = x + w * 0.18, min(w * 0.62, 0.06)
            t = np.linspace(0, 2 * math.pi, 16)
            pen.flat(put(np.stack([ix + r * np.cos(t), 0.465 + np.minimum(tall, 0.085) * np.sin(t)], 1)), iris)
            pen.flat(put(np.stack([ix + r * 0.45 * np.cos(t), 0.465 + tall * 0.5 * np.sin(t)], 1)), line)
            pen.stroke(put([(x - w * 1.1, 0.46), (x - w * 0.6, 0.475 + tall), (x + w * 0.6, 0.475 + tall), (x + w * 1.05, 0.47)]), line, 0.035)
        tip, tail = {"calm": (0.62, 0.62), "glare": (0.53, 0.63), "shout": (0.55, 0.66), "hurt": (0.63, 0.56)}[look]
        inner, outer = ((x + w * 0.9, tip), (x - w, tail)) if x < 0.2 else ((x - w, tip), (x + w * 0.9, tail))
        pen.stroke(put([inner, outer]), line, 0.034)
    if look == "shout":
        pen.flat(put(_curve([(0.17, 0.24), (0.3, 0.25), (0.29, 0.1), (0.2, 0.09)], 4)), (92, 24, 32))
        pen.stroke(put([(0.18, 0.235), (0.295, 0.245)]), white, 0.025)
    elif look == "hurt":
        pen.flat(put(_curve([(0.16, 0.2), (0.3, 0.22), (0.29, 0.14), (0.17, 0.13)], 4)), white)
        pen.stroke(put([(0.155, 0.17), (0.3, 0.18)]), line, 0.018)
    else:
        pen.stroke(put([(0.19, 0.175), (0.3, 0.185 if look == "calm" else 0.165)]), line, 0.022)


def draw(r, now, past, look, pen, stage, only=None, hide=()):
    """One figure: `now` its bones, `past` for what trails, `only` one layer of it."""
    c = r["colours"]
    line = pen.line

    def put(name, pts, stretch=True):
        return stage(_on(now[name], pts, stretch))

    def want(name):
        return name not in hide and (only is None or only == name)

    def painted(name, bone):
        """A layer someone painted: laid on its bone the way it lies on the layer sheet."""
        if name not in r["pictures"]:
            return False
        flat = REST_STAGE(r)
        _paste(pen, r["pictures"][name], flat, flat(bones(r, REST)[bone]), stage, stage(now[bone]))
        return True

    def hangs(name, bone, root, rest, lag):
        """The points something hangs along now; or None, when it is a painted layer: then that swings as one piece from its
        root towards where the end would be."""
        points = chain(past, bone, root, rest, lag)
        if name not in r["pictures"]:
            return points
        flat, still = REST_STAGE(r), bones(r, REST)
        _paste(pen, r["pictures"][name], flat, chain(lambda ago: (still, flat), bone, root, rest, 0)[[0, -1]], stage, points[[0, -1]])
        return None

    def limb(prefix, near):
        cloth, armor = c["cloth"], c["armor"]
        dim = (lambda h: h) if near else (lambda h: "#%02X%02X%02X" % _mix(_rgb(h), pen.shadow, 0.28))
        if prefix in ("arm", "off"):
            rows = [("upper", SHAPES["upper"], cloth), ("fore", SHAPES["fore"], armor)]
        else:
            rows = [("thigh", SHAPES["thigh"], cloth), ("shin", SHAPES["shin"], c["boots"])]
        rows = [(f"{prefix}-{n}", s, col) for n, s, col in rows if want(f"{prefix}-{n}")]
        plain = [(n, s, col) for n, s, col in rows if n not in r["pictures"]]
        pen.shape([(put(n, s), dim(col)) for n, s, col in plain])
        for n, _, _ in plain:
            if n.endswith("fore"):
                pen.shape([(put(n, [(-0.17, 0.78), (0.16, 0.78), (0.15, 0.95), (-0.15, 0.95)]), dim(c["trim"]))], 0.025, 0)
            elif n.endswith("shin"):
                pen.shape([(put(n, _curve([(-0.17, 0.02), (0.2, -0.1), (0.25, 0.1), (0.19, 0.62), (0.02, 0.5), (-0.12, 0.2)])), dim(armor))], 0.03, 0.09)
        for n, _, _ in rows:
            painted(n, n)
        end = f"{prefix}-{'hand' if prefix in ('arm', 'off') else 'foot'}"
        if want(end) and not painted(end, end):
            if end.endswith("hand"):
                pen.shape([(put(end, _curve([(-0.13, -0.05), (-0.16, 0.2), (-0.11, 0.4), (0.06, 0.43), (0.17, 0.3), (0.13, 0.0)]), False), dim(armor))], 0.035, 0.07)
            else:
                pen.shape([(put(end, _curve([(0.12, -0.24), (-0.1, -0.26), (-0.24, -0.16), (-0.25, 0.2), (-0.24, 0.66), (-0.12, 0.7), (0.0, 0.42), (0.13, 0.12)]), False), dim(c["boots"]))], 0.04, 0.08)

    if r["cape"] and want("cape"):
        rest = np.array([(0, 0), (-0.28, -0.5), (-0.5, -1.15), (-0.68, -1.9), (-0.84, -2.7), (-0.98, -3.5)])
        cape = hangs("cape", "torso", (-0.12, _len(now["torso"]) - 0.1), rest, r["lag"]["cape"])
        if cape is not None:
            _cape(pen, c, stage.unit, _curve(cape, 5, closed=False))
    if r["hair"] != "short" and want("hair-back"):
        tail = r["hair"] == "ponytail"
        rest = np.array([(0, 0), (-0.3, 0.05), (-0.52, -0.35), (-0.62, -0.95), (-0.66, -1.6)] if tail
                        else [(0, 0), (-0.06, -0.4), (-0.12, -0.9), (-0.2, -1.4), (-0.26, -1.9)])
        hair = hangs("hair-back", "head", (-0.4, 0.78) if tail else (-0.22, 0.6), rest, r["lag"]["hair"])
        if hair is not None:
            _tail(pen, c, stage.unit, _curve(hair, 5, closed=False), tail)
    limb("off", False)
    limb("back", False)
    limb("front", True)
    if want("torso") and not painted("torso", "torso"):
        t = _len(now["torso"])
        def at(pts):  # noqa: E306, y from the hip up in heads, x forward
            return stage(_up(now["torso"], np.asarray(pts, float) * (1, t / 2.2)))
        pen.shape([(at(_curve([(-0.1, 2.0), (-0.13, 2.62), (0.13, 2.62), (0.16, 2.0)])), c["skin"])], shade=0.1)
        pen.shape([(at(_curve([(-0.36, 0.5), (-0.5, -0.1), (-0.62, -0.62), (-0.2, -0.5), (0.05, -0.66), (0.3, -0.48), (0.56, -0.56), (0.42, 0.0), (0.33, 0.5)])), c["cloth"]),
                   (at(_curve([(-0.33, 0.35), (-0.36, 0.9), (-0.46, 1.6), (-0.4, 2.1), (-0.14, 2.28), (0.2, 2.24), (0.46, 1.95), (0.53, 1.5), (0.38, 0.9), (0.32, 0.35)])), c["cloth"])], shade=0.17)
        pen.shape([(at(_curve([(-0.34, 1.05), (-0.42, 1.6), (-0.34, 2.02), (-0.02, 2.12), (0.3, 2.06), (0.52, 1.8), (0.58, 1.45), (0.42, 0.98), (0.05, 0.84)])), c["armor"])], 0.04, 0.16)
        pen.stroke(at([(0.18, 2.06), (0.24, 1.5), (0.14, 0.9)]), c["trim"], 0.05)
        pen.shape([(at([(-0.38, 0.38), (0.36, 0.38), (0.35, 0.6), (-0.36, 0.6)]), c["trim"])], 0.03, 0.06)
    if want("head") and not painted("head", "head"):
        pen.shape([(stage(_up(now["head"], HEAD)), c["skin"])], 0.035, 0.1)
        _face(pen, lambda pts: stage(_up(now["head"], pts)), look, c, line)
    if want("hair-front") and not painted("hair-front", "head"):
        trail = chain(past, "head", (0, 0), np.zeros((2, 2)), r["lag"]["hair"])
        pull = np.clip((trail[1] - trail[0]) / stage.unit, -0.35, 0.35)
        locks = np.array(FRONT, float)
        spots = stage(_up(now["head"], locks))
        loose = np.clip((0.75 - locks[:, 1]) / 0.6, 0, 1)[:, None]      # the ends trail, the crown stays on the head
        spots = spots + loose * pull * stage.unit * 0.8
        pen.shape([(_locks(spots), c["hair"])], 0.035, 0.1)
        shine = stage(_up(now["head"], _curve([(-0.3, 0.86), (-0.02, 0.97), (0.28, 0.86)], 5, closed=False)))
        pen.stroke(shine, _mix(_rgb(c["hair"]), (255, 255, 255), 0.45), 0.045)
    if r["weapon"] != "none" and want("weapon") and not painted("weapon", "weapon"):
        _weapon(pen, r, lambda pts: stage(_on(now["weapon"], pts, False)), _len(now["weapon"]))
    limb("arm", True)
    if want("arm-upper") and "arm-upper" not in r["pictures"]:
        pen.shape([(put("arm-upper", _curve([(-0.3, 0.02), (-0.24, -0.2), (0.02, -0.3), (0.27, -0.16), (0.32, 0.1), (0.24, 0.4), (-0.02, 0.5), (-0.25, 0.36)]), False), c["armor"])], 0.04, 0.13)


def _cape(pen, c, unit, mid):
    u = np.linspace(0, 1, len(mid))
    wide = (0.24 + 0.72 * u ** 0.8) * unit
    a, b = mid[-1], mid[-1] - mid[-4]
    b = b / max(1e-6, float(np.hypot(*b))) * unit
    n = np.array([-b[1], b[0]]) * wide[-1] / unit
    hem = [a + n * 0.62 - b * 0.28, a + n * 0.3 + b * 0.22, a - n * 0.06 - b * 0.22, a - n * 0.42 + b * 0.3, a - n * 0.72 - b * 0.12]
    pen.shape([(_ribbon(mid, wide, hem), c["cape"])], shade=0.3)
    for k in (-0.38, 0.3):
        side = _ribbon(mid, wide * abs(k))
        pen.stroke((side[:len(mid)] if k > 0 else side[len(mid):][::-1])[len(mid) // 3:-2], _mix(_rgb(c["cape"]), pen.shadow, 0.55), 0.035)


def _tail(pen, c, unit, mid, tail):
    u = np.linspace(0, 1, len(mid))
    wide = (np.interp(u, (0, 0.25, 0.6, 1), (0.1, 0.24, 0.2, 0.015)) if tail else np.interp(u, (0, 0.3, 0.75, 1), (0.34, 0.36, 0.24, 0.02))) * unit
    pen.shape([(_ribbon(mid, wide), c["hair"])], shade=0.12)
    pen.stroke(mid[len(mid) // 5:-3], _mix(_rgb(c["hair"]), pen.shadow, 0.5), 0.03)


def _weapon(pen, r, put, long):
    c = r["colours"]
    if r["weapon"] == "sword":
        pen.shape([(put([(-0.05, 0), (0.05, 0), (0.05, 0.62), (-0.05, 0.62)]), c["grip"])], 0.03, 0)
        pen.shape([(put([(-0.1, 0.78), (0.1, 0.78), (0.09, long - 0.35), (0.0, long), (-0.08, long - 0.35)]), c["blade"])], 0.03, 0.05)
        pen.shape([(put([(-0.28, 0.62), (0.28, 0.62), (0.24, 0.78), (-0.24, 0.78)]), c["trim"])], 0.03, 0)
    else:
        pen.shape([(put([(-0.05, 0), (0.05, 0), (0.05, long - 1.5), (-0.05, long - 1.5)]), c["grip"])], 0.03, 0)
        pen.shape([(put([(-0.09, long - 1.6), (0.09, long - 1.6), (0.13, long - 1.0), (0.0, long), (-0.13, long - 1.0)]), c["blade"])], 0.03, 0.05)
        pen.shape([(put([(-0.1, long - 1.75), (0.1, long - 1.75), (0.1, long - 1.58), (-0.1, long - 1.58)]), c["trim"])], 0.03, 0)


def _len(ab):
    return float(np.hypot(*(ab[1] - ab[0])))


def _up(ab, pts):
    """Points of a part that stands on its bone: x forward, y up from the bone's start, in heads."""
    d = (ab[1] - ab[0]) / max(1e-6, _len(ab))
    pts = np.asarray(pts, float)
    return ab[0] + pts[:, :1] * np.array([d[1], -d[0]]) + pts[:, 1:] * d


def _locks(spots):
    """The hair's outline: round over the crown, each lock curving in to a sharp point."""
    n, out = len(spots), []
    for i in range(n):
        a, b, c, d = (spots[(i + j) % n] for j in (-1, 0, 1, 2))
        into, off = ((b - b if i in TIPS else (c - a) / 2), (c - c if (i + 1) % n in TIPS else (d - b) / 2))
        for s in np.arange(6) / 6:
            out.append((2 * s ** 3 - 3 * s * s + 1) * b + (s ** 3 - 2 * s * s + s) * into + (3 * s * s - 2 * s ** 3) * c + (s ** 3 - s * s) * off)
    return np.array(out)


# ---------------------------------------------------------------- layers as pictures
REST = {**BASE, "feet": [-0.35, 0.35], "arm": [4, 6], "off": [-4, -2], "weapon": -90 + 6, "crouch": 0.0}
SHEET = (1200, 2000)


def REST_STAGE(r):  # noqa: N802
    return Stage((SHEET[0] / BIG, SHEET[1] / BIG), SHEET[1] * 0.84 / r["heads"] * 1.0, 0.93, 0.5, 1)


def _paste(pen, picture, stage0, bone0, stage, bone):
    """Lays a layer sheet on the picture so that the bone it was drawn on, in pixels, covers the bone as it is now."""
    (a0, b0), (a, b) = bone0, bone
    d0, d = b0 - a0, b - a
    k = stage0.unit / stage.unit
    if stage.facing < 0:
        d = d * (-1, 1)
    turn = math.atan2(d0[1], d0[0]) - math.atan2(d[1], d[0])
    c, s = math.cos(turn) * k, math.sin(turn) * k
    m = np.array([[c, -s], [s, c]]) @ np.diag([stage.facing, 1])     # from the screen back to the sheet
    box = np.array(picture.getbbox() or (0, 0, 1, 1), float)
    ends = np.array([(box[i], box[j]) for i in (0, 2) for j in (1, 3)])
    spots = (np.linalg.inv(m) @ (ends - a0).T).T + a
    lo = np.maximum(np.floor(spots.min(0)).astype(int) - 1, 0)
    hi = np.minimum(np.ceil(spots.max(0)).astype(int) + 1, pen.im.size)
    if (hi <= lo).any():
        return
    off = a0 + m @ (lo - a)
    part = picture.transform(tuple(int(v) for v in hi - lo), Image.AFFINE, (m[0, 0], m[0, 1], off[0], m[1, 0], m[1, 1], off[1]), Image.BICUBIC)
    at = tuple(int(v) for v in lo)
    pen.im.paste(part.convert("RGB"), at, part.getchannel("A"))
    if pen.mask:
        pen.mask.paste(255, at, part.getchannel("A"))


def sheet(r, line, shadow, name=None):
    """One layer, or the whole figure, in the resting pose on an empty sheet: what a painter paints over."""
    stage = REST_STAGE(r)
    flat, mask = Image.new("RGB", SHEET, _rgb(line)), Image.new("L", SHEET)
    now = bones(r, REST)
    draw(r, now, lambda ago: (now, stage), "calm", _Pen(flat, mask, stage.unit, _rgb(line), _rgb(shadow), LIGHT), stage, only=name)
    flat.putalpha(mask)
    return flat


LIGHT = (-0.55, 0.75)        # which way the lit part is moved off the shadow: light from the upper right


# ---------------------------------------------------------------- a shot
class Shot:
    """The drawn figures of one shot: `frame(i)` gives the picture and the mask of the figures."""

    def __init__(self, rigs, rows, set_picture, size, line, shadow, height=0.72, ground=0.9, smears=()):
        """`rows`: for each frame {who: (pose, body frame)}; the body frame doesn't advance in a freeze."""
        self.rigs, self.rows, self.size = rigs, rows, size
        self.line, self.shadow, self.height, self.ground, self.smears = line, shadow, height, ground, smears
        self.back = set_picture and set_picture.convert("RGB").resize((size[0] * BIG, size[1] * BIG), Image.BICUBIC)
        whos = list(rows[0])
        first = {w: rows[0][w][0]["at"] for w in whos}
        self.facing = facing(first)
        self.body = {w: {} for w in whos}
        for row in rows:
            for w, (p, k) in row.items():
                self.body[w][k] = p

    def stage(self, who, p):
        return Stage(self.size, self.size[1] * BIG * self.height / self.rigs[who]["heads"], self.ground, p["at"], self.facing[who])

    def at(self, who, k):
        """The pose at body frame k, which may lie between two."""
        b = self.body[who]
        k = min(max(k, 0), max(b))
        i = min(int(k), max(b))
        return between(b[i], b[min(i + 1, max(b))], k - i)

    def past(self, who, i):
        k = self.rows[i][who][1]

        def look(ago):
            p = self.at(who, k - ago)
            return bones(self.rigs[who], p), self.stage(who, p)
        return look

    def frame(self, i):
        im, mask = self.back.copy(), Image.new("L", self.back.size)
        for who, (p, _) in self.rows[i].items():
            stage, r = self.stage(who, p), self.rigs[who]
            pen = _Pen(im, mask, stage.unit, _rgb(self.line), _rgb(self.shadow), LIGHT)
            smear = next((e for e in self.smears if e["who"] == who and e["frames"][0] <= i <= e["frames"][1]), None)
            draw(r, bones(r, p), self.past(who, i), p["face"], pen, stage, hide=("arm-fore", "arm-hand", "weapon") if smear else ())
            if smear:
                self._smear(pen, who, i, smear)
        return np.array(im.reduce(BIG)), np.array(mask.reduce(BIG))

    def _smear(self, pen, who, i, e):
        """The arm and the weapon as the shape they sweep through, from where the strike set out to where they are now."""
        r, k = self.rigs[who], self.rows[i][who][1]
        start = self.rows[max(0, e["frames"][0] - 1)][who][1]
        ks = np.linspace(max(start, k - 1.6), k, 28)
        spots = []
        for x in ks:
            p = self.at(who, x)
            b, stage = bones(r, p), self.stage(who, p)
            spots.append((stage(b["arm-fore"][0]), stage(b["weapon"][1] if r["weapon"] != "none" else b["arm-hand"][1])))
        roots, tips = (np.array(v) for v in zip(*spots))
        floor = self.ground * self.size[1] * BIG
        tips[:, 1] = np.minimum(tips[:, 1], floor)        # a low cut brushes the ground and doesn't go into it
        u = np.linspace(0, 1, len(ks))
        c, light = r["colours"], (255, 255, 255)
        rng = np.random.default_rng(i)
        bands = 22
        for b in range(bands):                            # each band is one brush strand, from the elbow to the tip
            lo, hi = b / bands, (b + 1.15) / bands
            first = int(len(ks) * (rng.uniform(0.0, 0.5) + 0.45 * (1 - lo) ** 2))
            if first >= len(ks) - 2:
                first = len(ks) - 3
            inner, outer = (roots + (tips - roots) * v for v in (lo, min(hi, 1)))
            taper = np.clip((u - u[first]) / 0.3, 0, 1)[:, None]
            mid = (inner + outer) / 2
            inner, outer = mid + (inner - mid) * taper, mid + (outer - mid) * taper
            tone = _rgb(c["armor"] if lo < 0.24 else e.get("colour") or c["blade"])
            pts = np.vstack([inner[first:], outer[first:][::-1]])
            pen.flat(pts, _mix(tone, light, 0.55 if b % 4 == 1 else 0.15 if b % 3 else 0.0))
            if pen.mask:
                ImageDraw.Draw(pen.mask).polygon([tuple(q) for q in pts], fill=255)
        pen.stroke(tips[len(ks) // 3:], light, 0.05)

    def weapon(self, who, i):
        """The weapon at frame i as two points, in heads of the picture, for checking what it touches."""
        p = self.rows[i][who][0]
        b, stage = bones(self.rigs[who], p), self.stage(who, p)
        return [stage(q) for q in b["weapon"]], [stage(q) for q in b["torso"]], stage.unit


def gap(a, b):
    """(the shortest way between two line segments, where that is)."""
    def cross(o, p, q):
        return (p[0] - o[0]) * (q[1] - o[1]) - (p[1] - o[1]) * (q[0] - o[0])
    c, d = cross(*a, b[0]), cross(*a, b[1])
    if c * d < 0 and cross(*b, a[0]) * cross(*b, a[1]) < 0:
        return 0.0, b[0] + (b[1] - b[0]) * (c / (c - d))
    out = []
    for (p, q), ends in ((a, b), (b, a)):
        way = q - p
        for e in ends:
            near = p + way * np.clip(np.dot(e - p, way) / max(1e-9, float(np.dot(way, way))), 0, 1)
            out.append((float(np.hypot(*(near - e))), (near + e) / 2))
    return min(out, key=lambda x: x[0])

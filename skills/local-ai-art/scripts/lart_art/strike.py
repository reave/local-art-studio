"""strike-cut: time a thrust or a blow so that it reads as a strike.

A video model moves a weapon at an even speed, which looks like changing stance however far the weapon travels. A
strike is pulled back quickly, held, driven home in three or four frames, and held again at full reach. Here those
parts are picked out of finished clips and shown for that long. The times, the camera's push-in and its shake are those
of a strike its user approved."""
import re

import numpy as np
from PIL import Image

STANCE, PULL, HOLD, STAB, REACH, BACK = 0.33, 0.33, 0.33, 0.13, 0.6, 0.42   # seconds; BACK is each half of the recovery
SHAKE = [(-14, 3), (10, -3), (-6, 2), (4, -1), (-2, 1)]   # px a frame from the hit, in a picture 1344 wide
PUSH = 0.025   # extra zoom at the hit, gone within half a second
SLOWEST_STAB = 0.2   # past this a thrust starts to look like a slide


class StrikeError(ValueError):
    pass


def part(text, flag):
    """'CLIP:A-B' -> (clip, A, B). A may be larger than B, which plays the frames backwards."""
    m = re.fullmatch(r"(.+):(\d+)-(\d+)", text)
    if not m:
        raise StrikeError(f"{flag} wants CLIP:FIRST-LAST in frame numbers from 0, such as take.mp4:20-29, got '{text}'")
    return m[1], int(m[2]), int(m[3])


def pick(first, last, count, ease=1.0):
    """`count` frame numbers after `first`, ending on `last`. An `ease` above 1 starts slowly and ends fast."""
    return [first + round((last - first) * ((k + 1) / count) ** ease) for k in range(count)]


def plan(pull, stab, reach, recover, fps, pull_for=PULL, hold_for=HOLD, stab_for=STAB, reach_for=REACH):
    """[(part, source, frame number)] for every frame shown. `pull`, `stab`, `reach` and `recover` are (first, last);
    the last two may be None: full reach then stays on the stab's last frame, and the figure recovers by the stab and
    the pull backwards."""
    if min(pull_for, hold_for, stab_for, reach_for) <= 0:
        raise StrikeError("the times must be above 0")
    if stab[0] == stab[1]:
        raise StrikeError("--stab needs two different frames: drawn back, and full reach")

    def n(seconds, least=1):
        return max(least, round(seconds * fps))

    out = [("stance", "pull", pull[0])] * n(STANCE)
    out += [("pull", "pull", i) for i in pick(*pull, n(pull_for))]
    out += [("hold", "stab", stab[0])] * n(hold_for)
    out += [("stab", "stab", i) for i in pick(*stab, n(stab_for, 2), 1.4)]
    if reach:
        out += [("reach", "reach", i) for i in np.linspace(*reach, n(reach_for)).round().astype(int).tolist()]
    else:
        out += [("reach", "stab", stab[1])] * n(reach_for)
    if recover:
        step = 1 if recover[1] >= recover[0] else -1
        out += [("recover", "recover", i) for i in range(recover[0], recover[1] + step, step)]
    else:
        out += [("recover", "stab", i) for i in pick(stab[1], stab[0], n(BACK))]
        out += [("recover", "pull", i) for i in pick(pull[1], pull[0], n(BACK))]
        out += [("stance", "pull", pull[0])] * n(STANCE)
    return out


def camera(frames, hit, shake=SHAKE):
    """The frames with a short push-in and a shake from frame `hit` on, [(x, y)] in px of a picture 1344 wide. Every frame is enlarged a little, so that the
    shake never shows past the picture's edge."""
    h, w = frames[0].shape[:2]
    spare = 1 + 2.4 * max(max(abs(x), abs(y) * w / h) for x, y in shake) / 1344
    out = []
    for i, f in enumerate(frames):
        zoom, dx, dy = spare, 0.0, 0.0
        if i >= hit:
            zoom += PUSH * float(np.exp(-(i - hit) / 3))
            if i - hit < len(shake):
                dx, dy = (v * w / 1344 for v in shake[i - hit])
        bw, bh = w / zoom, h / zoom
        x = min(max((w - bw) / 2 - dx, 0), w - bw)
        y = min(max((h - bh) / 2 - dy, 0), h - bh)
        out.append(np.array(Image.fromarray(f).resize((w, h), Image.BICUBIC, box=(x, y, x + bw, y + bh))))
    return out


def joins(rows, frames):
    """[(frame, from part, to part, change 0-255)] where the source changes: a big number is a visible jump."""
    out = []
    for i in range(1, len(rows)):
        if rows[i][1] != rows[i - 1][1]:
            d = np.abs(frames[i].astype(np.int16) - frames[i - 1].astype(np.int16)).mean()
            out.append((i, rows[i - 1][0], rows[i][0], float(d)))
    return out


def key_frames(rows):
    """The frames to look at: the ends of each part, every stab frame, and both sides of every join."""
    ends = {0, len(rows) - 1}
    for i in range(1, len(rows)):
        if rows[i][:2] != rows[i - 1][:2]:
            ends |= {i - 1, i}
    return sorted(ends | {i for i, r in enumerate(rows) if r[0] == "stab"})

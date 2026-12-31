"""Frame timing for `scene`: easing curves and springs, beats in a piece of music as frame numbers, and flash counting.

A move at an even speed floats. Every part of a move here follows a curve: a CSS-style cubic-bezier, a spring with a
stiffness and a damping, or one of the names below.

Beats: spectral flux for the note starts, autocorrelation with a preference for about 120 BPM for the tempo, dynamic
programming for the beats (Ellis, "Beat Tracking by Dynamic Programming", 2007). Written from the paper, numpy only.
Frame numbers come from each beat's own time. Adding up a rounded beat length would drift: 128 BPM is 11.25 frames."""
import math
import re

import numpy as np

EASES = {   # x1, y1, x2, y2: the usual CSS approximations
    "ease-in-quad": (0.11, 0, 0.5, 0), "ease-out-quad": (0.5, 1, 0.89, 1), "ease-in-out-quad": (0.45, 0, 0.55, 1),
    "ease-in-cubic": (0.32, 0, 0.67, 0), "ease-out-cubic": (0.33, 1, 0.68, 1), "ease-in-out-cubic": (0.65, 0, 0.35, 1),
    "ease-in-expo": (0.7, 0, 0.84, 0), "ease-out-expo": (0.16, 1, 0.3, 1), "ease-in-out-expo": (0.87, 0, 0.13, 1),
    "ease-in-back": (0.36, 0, 0.66, -0.56), "ease-out-back": (0.34, 1.56, 0.64, 1),
}
RATE, WINDOW, HOP = 22050, 1024, 256
LATE = 0.002    # seconds: a start shows this much early, because the window reaches it before its middle does


class TimingError(ValueError):
    pass


def _bezier(x1, y1, x2, y2):
    def at(p, a, b):
        return 3 * a * p * (1 - p) ** 2 + 3 * b * p * p * (1 - p) + p ** 3

    def ease(p, seconds=None):
        if p <= 0 or p >= 1:
            return float(min(max(p, 0), 1))
        lo, hi = 0.0, 1.0
        for _ in range(40):                               # x only ever rises, so halving always finds it
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if at(mid, x1, x2) < p else (lo, mid)
        return at((lo + hi) / 2, y1, y2)
    return ease


def _spring(stiffness, damping):
    """From 0 to 1 with a mass of 1. It runs in real seconds, so it may settle before the part ends, or not in time."""
    w0, half = math.sqrt(stiffness), damping / 2

    def ease(p, seconds):
        t = p * seconds
        if half < w0:
            w = math.sqrt(w0 * w0 - half * half)
            return 1 - math.exp(-half * t) * (math.cos(w * t) + half / w * math.sin(w * t))
        if half == w0:
            return 1 - math.exp(-w0 * t) * (1 + w0 * t)
        r = math.sqrt(half * half - w0 * w0)
        a, b = -half + r, -half - r
        return 1 - (b * math.exp(a * t) - a * math.exp(b * t)) / (b - a)
    return ease


def ease(text):
    """'ease-out-expo', 'easeOutExpo', 'into-hit', 'cubic-bezier(.2,1,.3,1)' or 'spring(300,18)' -> f(progress 0-1,
    seconds the part lasts). 'into-hit' speeds up all the way, as in the strike its user approved."""
    text = str(text).strip()
    name = re.sub(r"(?<=[a-z])(?=[A-Z])", "-", text).lower()
    if name == "into-hit":
        return lambda p, seconds=None: min(max(p, 0.0), 1.0) ** 1.4
    if name in EASES:
        return _bezier(*EASES[name])
    m = re.fullmatch(r"(cubic-bezier|spring)\(([^()]*)\)", name.replace(" ", ""))
    try:
        v = [float(x) for x in m[2].split(",")] if m else []
    except ValueError:
        v = []
    if m and m[1] == "cubic-bezier" and len(v) == 4 and 0 <= v[0] <= 1 and 0 <= v[2] <= 1:
        if v[0] == v[1] and v[2] == v[3]:
            raise TimingError(f"{text} is a straight line: an even speed looks weightless")
        return _bezier(*v)
    if m and m[1] == "spring" and len(v) == 2 and 1 <= v[0] <= 5000 and 0 < v[1] <= 500:
        return _spring(*v)
    if name == "linear":
        raise TimingError("linear is an even speed, which looks weightless. Use a curve or a spring")
    raise TimingError(f"'{text}' is no easing. Use into-hit, cubic-bezier(x1,y1,x2,y2) with x from 0 to 1, "
                      f"spring(stiffness,damping), or one of {', '.join(EASES)}")


# ---------------------------------------------------------------- beats
def sound(path):
    """The sound of a file as mono float32 at RATE."""
    import av
    parts = []
    try:
        with av.open(str(path)) as c:
            if not c.streams.audio:
                raise TimingError(f"{path} has no sound in it")
            to = av.AudioResampler(format="flt", layout="mono", rate=RATE)
            for f in c.decode(audio=0):
                parts += [r.to_ndarray().ravel() for r in to.resample(f)]
            parts += [r.to_ndarray().ravel() for r in to.resample(None)]
    except (OSError, av.error.FFmpegError) as e:
        raise TimingError(f"can't read {path}: {e}") from None
    return np.concatenate(parts) if parts else np.zeros(0, np.float32)


def flux(x):
    """How strongly something starts at each step of HOP samples."""
    loud = float(np.abs(x).max()) if len(x) else 0.0
    x = np.pad(x / loud if loud > 1e-4 else x * 0, WINDOW // 2)
    n = 1 + max(0, len(x) - WINDOW) // HOP
    # 40 bands, evenly spaced to the ear, so that a hi-hat doesn't drown a drum
    mel = np.linspace(0, 2595 * np.log10(1 + RATE / 2 / 700), 42)
    edges = np.floor((700 * (10 ** (mel / 2595) - 1)) / RATE * WINDOW).astype(int)
    window, out, before = np.hanning(WINDOW).astype(np.float32), np.zeros(n), None
    at = np.arange(WINDOW)
    for i in range(0, n, 2048):
        starts = np.arange(i, min(n, i + 2048))[:, None] * HOP
        power = np.abs(np.fft.rfft(x[starts + at] * window)) ** 2
        total = np.cumsum(np.pad(power, ((0, 0), (1, 0))), axis=1)
        bands = np.log1p(np.stack([total[:, max(b, a + 1)] - total[:, a] for a, b in zip(edges, edges[2:])], 1) / 100)
        rows = np.vstack([bands[:1] * 0 if before is None else before, bands])
        out[i:i + len(bands)] = np.maximum(np.diff(rows, axis=0), 0).mean(1)
        before = bands[-1:]
    return out


def starts(env):
    """Seconds at which something clearly starts: a note, a drum, a sound effect."""
    if not len(env) or env.max() <= 1e-6:
        return []
    gap, out = round(0.06 * RATE / HOP), []
    floor = max(env.mean() + 1.5 * env.std(), env.max() * 0.2)
    for i in np.argsort(-env):
        if env[i] < floor:
            break
        if all(abs(i - j) > gap for j in out):
            out.append(int(i))
    return [i * HOP / RATE + LATE for i in sorted(out)]


def beats(x, bpm=None, first_beat=None):
    """{"bpm", "steady", "beats": [seconds], "starts": [seconds]}. bpm None and no beats when there is no clear pulse.
    `bpm` and `first_beat` (seconds) are what the user knows better: a computer can pick half or double the tempo, or count
    between the beats."""
    if bpm and first_beat is not None:
        found, end = starts(flux(x)), len(x) / RATE
        return {"bpm": bpm, "steady": True, "beats": np.arange(first_beat, end, 60 / bpm).tolist(), "starts": found}
    env = flux(x)
    found = starts(env)
    step = HOP / RATE
    none = {"bpm": None, "steady": False, "beats": [], "starts": found}
    if len(found) < 4 or len(env) * step < 2:
        return none
    e = env / (env.std() or 1)
    centred = e - e.mean()
    size = 2 ** math.ceil(math.log2(2 * len(e)))
    same = np.fft.irfft(np.abs(np.fft.rfft(centred, size)) ** 2)[:len(e)]
    lags = np.arange(max(2, int(60 / 240 / step)), min(len(e) - 1, int(60 / 40 / step)) + 1)
    if bpm:
        lags = lags[np.abs(lags * step * bpm / 60 - 1) < 0.04]
    if not len(lags):
        return none
    score = same[lags] * np.exp(-0.5 * np.log2(lags * step / 0.5) ** 2)
    k = int(np.argmax(score))
    if same[lags[k]] < 0.1 * same[0] and not bpm:
        return none
    period = 60 / bpm / step if bpm else float(lags[k])
    # each beat follows the one before it that costs least; 400 is how much uneven spacing costs
    smooth = np.convolve(e, np.exp(-0.5 * (np.arange(-round(period), round(period) + 1) * 32 / period) ** 2), "same")
    total, came = smooth.copy(), np.full(len(e), -1)
    back = np.arange(-round(2 * period), -max(1, round(period / 2)) + 1)
    cost = -400 * np.log(-back / period) ** 2
    for i in range(len(e)):
        j = i + back
        ok = j >= 0
        if ok.any():
            v = total[j[ok]] + cost[ok]
            m = int(np.argmax(v))
            if v[m] > 0:
                total[i], came[i] = smooth[i] + v[m], j[ok][m]
    i, path = len(e) - round(period) + int(np.argmax(total[-round(period):])), []
    while i >= 0:
        path.append(i)
        i = came[i]
    path = path[::-1]
    strong = [i for i in path if smooth[i] > 0.1 * smooth[path].max()]     # not the silence before and after the music
    if len(strong) < 4:
        return none
    path = np.array(path[path.index(strong[0]):path.index(strong[-1]) + 1])
    times, n = path * step + LATE, np.arange(len(path))
    slope, first = np.polyfit(n, times, 1)
    steady = float(np.abs(times - (first + slope * n)).max()) < 0.04
    if steady:                                            # one tempo: the fitted line is finer than single beats are
        if bpm:
            slope = 60 / bpm
            first = float(np.mean(times - slope * n))
        times = first + slope * n
    return {"bpm": round(60 / slope, 2), "steady": steady, "beats": [max(0.0, float(t)) for t in times], "starts": found}


def frames_of(times, fps):
    return sorted({round(t * fps) for t in times})


# ---------------------------------------------------------------- flashes
def flashes(frames, fps):
    """The most flashes in any one second. A flash is a pair of opposing changes of at least a tenth of full brightness
    with the darker state below 0.8 (WCAG 2.3.1), here over at least a quarter of the picture. Red flashes, which have
    limits of their own, are not measured. `frames` can be read one by one, so a long film needs no memory."""
    from PIL import Image
    before, changes = None, []
    for i, f in enumerate(frames):
        c = np.asarray(Image.fromarray(f).resize((96, 54), Image.BOX), np.float32) / 255
        c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
        now = c @ np.array([0.2126, 0.7152, 0.0722], np.float32)
        if before is not None:
            dark = np.minimum(before, now) < 0.8
            for way in (1, -1):
                if ((way * (now - before) >= 0.1) & dark).mean() >= 0.25 and (not changes or changes[-1][1] != way):
                    changes.append((i, way))
                    break
        before = now
    return max((sum(i <= j < i + fps for j, _ in changes) // 2 for i, _ in changes), default=0)

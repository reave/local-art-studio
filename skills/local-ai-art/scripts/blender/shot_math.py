"""Where the camera is during a shot. Plain Python, no bpy: render_shots.py uses it inside Blender, and the tests
use it without. Lengths are metres, angles degrees, Z is up.

A subject is {"base": (x, y, z) between its feet, "height": metres, "face": (x, y, z), "facing": degrees, "middle":
(x, y, z), "size": metres from one corner of its box to the opposite one}. Facing 0 is
-Y (where a glTF character looks after Blender imports it) and grows counter-clockwise seen from above.
"""
import math

SENSOR = 24.0        # mm, the height of a full-frame sensor: "lens" means the same field of view at any video shape
# frame: (the height of the picture as a share of the subject's height, where it is centred, the same way).
# `fit` shows all of it from any side, however long or flat it is, so it goes by the subject's "size" and "middle".
FRAMES = {"face": (0.24, None), "bust": (0.48, 0.80), "waist": (0.75, 0.70), "full": (1.25, 0.52), "wide": (2.6, 0.85),
          "fit": (None, None)}
MOVES = ("static", "push", "pull", "orbit-left", "orbit-right", "crane-up", "crane-down", "truck-left", "truck-right",
         "handheld")


def ease(t, kind="smooth"):
    """0..1 -> 0..1: `smooth` starts and stops gently, `linear` keeps one speed (best when shots cut mid-move)."""
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t) if kind == "smooth" else t


def _lerp(a, b, t):
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def together(subjects):
    """Several subjects as one, seen from the way the first one looks."""
    def mean(key):
        return [sum(s[key][i] for s in subjects) / len(subjects) for i in range(3)]
    floor = min(s["base"][2] for s in subjects)
    height = max(s["base"][2] + s["height"] for s in subjects) - floor
    middle = mean("middle")
    long = 2 * max(math.dist(s["middle"][:2], middle[:2]) + math.sqrt(max(s["size"] ** 2 - s["height"] ** 2, 0)) / 2 for s in subjects)
    base = mean("base")
    return {**subjects[0], "base": [base[0], base[1], floor], "height": height, "face": mean("face"),
            "middle": [middle[0], middle[1], floor + height / 2], "size": math.hypot(height, long)}


def camera(cam, subject, t):
    """(position, the point it looks at, the vertical size of the picture there) at time t (0 = start, 1 = end)."""
    k = ease(t, cam["ease"])
    lens = cam["lens"]
    if cam.get("from"):                                    # an explicit path
        where, aim = _lerp(cam["from"], cam["to"], k), _lerp(cam["look_from"], cam["look_to"], k)
        return where, aim, math.dist(where, aim) * SENSOR / lens
    share, centre = FRAMES[cam["frame"]]
    if cam["frame"] == "fit":
        tall, aim = subject["height"], subject["middle"]
        long = math.sqrt(max(subject["size"] ** 2 - tall ** 2, 0))
        slope = math.radians(abs(cam["tilt"]))
        share = 1.25 * max(long / cam.get("aspect", 1), tall * math.cos(slope) + long * math.sin(slope)) / tall
    else:
        aim = subject["face"] if centre is None else (*subject["base"][:2], subject["base"][2] + centre * subject["height"])
    shown = share * subject["height"]
    dist, angle, tilt = shown * lens / SENSOR, cam["angle"], cam["tilt"]
    move, much = cam["move"], cam["amount"]
    side = lift = 0.0
    if move in ("push", "pull"):
        dist *= 1 + 0.45 * much * (1 - k if move == "push" else k)      # `frame` is the closest point: nothing is cut off
    elif move.startswith("orbit"):
        angle += (k - 0.5) * 40 * much * (1 if move.endswith("right") else -1)
    elif move.startswith("crane"):
        lift = (k - 0.5) * 0.9 * shown * much * (1 if move.endswith("up") else -1)
    elif move.startswith("truck"):
        side = (k - 0.5) * 0.5 * shown * much * (1 if move.endswith("right") else -1)
    a = math.radians(subject["facing"] + angle)
    b = math.radians(tilt)
    out = (math.sin(a), -math.cos(a))                      # from the subject towards the camera, on the ground
    right = (math.cos(a), math.sin(a))                     # the right of the picture
    where = [aim[0] + out[0] * dist * math.cos(b) + right[0] * side,
             aim[1] + out[1] * dist * math.cos(b) + right[1] * side, aim[2] + dist * math.sin(b)]
    floor = subject["base"][2] + 0.06 * subject["height"]
    if move.startswith("crane"):                           # a crane that would start under the floor is moved up whole
        where[2] = max(where[2], floor + 0.45 * shown * much)
    where[2] = max(where[2] + lift, floor)
    aim = [aim[0] + right[0] * side, aim[1] + right[1] * side, aim[2]]
    if move == "handheld":                                 # slow sines whose speeds never line up
        s = cam["seconds"] * t
        for i, (f, g) in enumerate(((0.31, 0.83), (0.23, 0.71), (0.41, 0.97))):
            wobble = math.sin(6.283 * f * s + i) + 0.45 * math.sin(6.283 * g * s + 2 * i)
            where[i] += wobble * 0.008 * shown * much
            aim[i] += math.sin(6.283 * f * 0.8 * s + 3 * i) * 0.006 * shown * much
    return tuple(where), tuple(aim), shown * (dist / (share * subject["height"] * lens / SENSOR))

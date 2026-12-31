"""`act`: make a VRM character act. Hair and cloth swing, it blinks, looks, changes expression and speaks a recording.

Everything comes from what the character's author put in the file: its own spring bones, colliders, expressions and eye
limits. As in `retarget`, the file is copied byte for byte and only animations are added, so the character can't change.
"""
import json
import math
import wave
from pathlib import Path

import numpy as np

from . import retarget as rt
from .retarget import FPS, RetargetError, between, inv, mul, turn, unit

STEP = 2                                                   # spring steps a frame: VRM's spring settings expect 60 a second
VOWELS = {"aa": (800, 1250), "ee": (480, 2100), "ih": (330, 2400), "oh": (500, 900), "ou": (340, 1050)}   # first two formants, Hz
OLD_NAMES = {"a": "aa", "i": "ih", "u": "ou", "e": "ee", "o": "oh", "joy": "happy", "sorrow": "sad", "fun": "relaxed",
             "blink_l": "blinkLeft", "blink_r": "blinkRight", "lookup": "lookUp", "lookdown": "lookDown",
             "lookleft": "lookLeft", "lookright": "lookRight"}
MOUTH, BLINK, LOOK = set(VOWELS), {"blink", "blinkLeft", "blinkRight"}, {"lookUp", "lookDown", "lookLeft", "lookRight"}
STILL = rt.STILL


class ActError(RetargetError):
    pass


# ---------------------------------------------------------------- the plan
def _keys(x, known, where):
    if not isinstance(x, dict):
        raise ActError(f"{where} must be an object")
    odd = sorted(set(x) - set(known))
    if odd:
        raise ActError(f"{where} has unknown keys: {', '.join(odd)}. It takes {', '.join(known)}")


def _number(x, where, low, high):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not low <= x <= high:
        raise ActError(f"{where} must be a number from {low:g} to {high:g}")
    return float(x)


def plan(path):
    """Read and check an acting file. Sound files are relative to it."""
    path = Path(path)
    try:
        d = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as e:
        raise ActError(f"{path.name} is not valid JSON: {e}") from None
    _keys(d, ("clips",), path.name)
    if not isinstance(d.get("clips"), list) or not d["clips"]:
        raise ActError(f"{path.name} needs a list of clips")
    done = []
    for n, c in enumerate(d["clips"]):
        at = f"clips[{n}]"
        _keys(c, ("name", "base", "seconds", "face", "gaze", "blink", "say", "wind", "swing", "seed"), at)
        if not isinstance(c.get("name"), str) or not c["name"].strip():
            raise ActError(f"{at} needs a name")
        at = c["name"]
        if at in [x["name"] for x in done]:
            raise ActError(f"two clips are called {at}")
        if c.get("base") is not None and not isinstance(c["base"], str):
            raise ActError(f"{at}.base must be the name of an animation in the character's file")
        for k in ("blink", "swing"):
            if not isinstance(c.get(k, True), bool):
                raise ActError(f"{at}.{k} must be true or false")
        out = {"name": at, "base": c.get("base"), "blink": c.get("blink", True), "swing": c.get("swing", True),
               "seconds": None if c.get("seconds") is None else _number(c["seconds"], f"{at}.seconds", 0.2, 120),
               "seed": int(_number(c.get("seed", 0), f"{at}.seed", 0, 2 ** 31)), "face": [], "gaze": [], "say": None, "wind": None}
        for key, known in (("face", ("at", "is", "amount", "over")), ("gaze", ("at", "yaw", "pitch", "head", "over"))):
            if not isinstance(c.get(key, []), list):
                raise ActError(f"{at}.{key} must be a list")
            for i, k in enumerate(c.get(key, [])):
                w = f"{at}.{key}[{i}]"
                _keys(k, known, w)
                e = {"at": _number(k.get("at"), f"{w}.at", 0, 120), "over": _number(k.get("over", 0.25), f"{w}.over", 0.01, 10)}
                if key == "face":
                    if not isinstance(k.get("is"), str):
                        raise ActError(f"{w}.is must name an expression, or neutral")
                    e.update({"is": k["is"], "amount": _number(k.get("amount", 1), f"{w}.amount", 0, 1)})
                else:
                    e.update(yaw=_number(k.get("yaw", 0), f"{w}.yaw", -80, 80), pitch=_number(k.get("pitch", 0), f"{w}.pitch", -50, 50),
                             head=_number(k.get("head", 0.6), f"{w}.head", 0, 1))
                if out[key] and e["at"] <= out[key][-1]["at"]:
                    raise ActError(f"{at}.{key} must be in order of time")
                out[key].append(e)
        if c.get("say") is not None:
            if not isinstance(c["say"], str):
                raise ActError(f"{at}.say must be the path of a WAV file")
            out["say"] = path.parent / c["say"]
            if not out["say"].is_file():
                raise ActError(f"{at}.say: no file {out['say']}")
        if c.get("wind") is not None:
            _keys(c["wind"], ("from", "strength"), f"{at}.wind")
            out["wind"] = (_number(c["wind"].get("from", 90), f"{at}.wind.from", -360, 360),
                           _number(c["wind"].get("strength", 1), f"{at}.wind.strength", 0, 5))
        done.append(out)
    return done


# ---------------------------------------------------------------- what the character can do
def _new(rig):
    return (rig.g.get("extensions") or {}).get("VRMC_vrm")


def _old(rig):
    return (rig.g.get("extensions") or {}).get("VRM")


def expressions(rig):
    """{name: {"binds": [(node, target, weight)], "binary", "stops": {group: how}, "more": can't all be shown}}"""
    found, new, old = {}, _new(rig), _old(rig)
    if new:
        e = new.get("expressions") or {}
        for name, x in [*(e.get("preset") or {}).items(), *(e.get("custom") or {}).items()]:
            found[name] = {"binds": [(b["node"], b["index"], b.get("weight", 1)) for b in x.get("morphTargetBinds") or []],
                           "binary": bool(x.get("isBinary")), "more": bool(x.get("materialColorBinds") or x.get("textureTransformBinds")),
                           "stops": {k: x.get(f"override{k}", "none") for k in ("Mouth", "Blink", "LookAt")}}
    elif old:
        holders = {}
        for i, n in enumerate(rig.g["nodes"]):
            if "mesh" in n:
                holders.setdefault(n["mesh"], []).append(i)
        for x in (old.get("blendShapeMaster") or {}).get("blendShapeGroups") or []:
            preset = str(x.get("presetName") or "unknown").lower()
            name = OLD_NAMES.get(preset, preset) if preset != "unknown" else x.get("name", "")
            found[name] = {"binds": [(n, b["index"], b.get("weight", 100) / 100) for b in x.get("binds") or [] for n in holders.get(b["mesh"], [])],
                           "binary": bool(x.get("isBinary")), "more": bool(x.get("materialValues")),
                           "stops": {"Mouth": "none", "Blink": "none", "LookAt": "none"}}
    return found


def springs(rig):
    """The file's swinging chains: ([joint], [collider]). A joint turns `node` so that `child` follows the physics."""
    nodes, joints, balls = rig.g["nodes"], [], []
    x = (rig.g.get("extensions") or {}).get("VRMC_springBone")
    if x:
        for c in x.get("colliders") or []:
            kind, s = next(iter((c.get("shape") or {}).items()), (None, None))
            a = np.array(s.get("offset", (0, 0, 0)), float) if s else None
            balls.append(None if s is None else (c["node"], a, np.array(s.get("tail", a), float) if kind == "capsule" else a, s.get("radius", 0)))
        groups = [[i for i in g.get("colliders") or [] if balls[i] is not None] for g in x.get("colliderGroups") or []]
        for s in x.get("springs") or []:
            hits = [i for g in s.get("colliderGroups") or [] for i in groups[g]]
            chain = s.get("joints") or []
            for j, k in zip(chain, chain[1:]):
                # the next joint may sit several bones further down
                axis = _under(rig, j["node"], k["node"])
                joints.append({"node": j["node"], "axis": axis, "stiff": j.get("stiffness", 1), "drag": j.get("dragForce", 0.5),
                               "pull": np.array(j.get("gravityDir", (0, -1, 0)), float) * j.get("gravityPower", 0),
                               "radius": j.get("hitRadius", 0), "hits": hits, "center": s.get("center", -1)})
    elif _old(rig):
        x, groups = _old(rig).get("secondaryAnimation") or {}, []
        for g in x.get("colliderGroups") or []:
            groups.append([])
            for c in g.get("colliders") or []:
                o = c.get("offset") or {}
                a = np.array([o.get("x", 0), o.get("y", 0), -o.get("z", 0)], float)      # z counts backwards in VRM 0
                groups[-1].append(len(balls))
                balls.append((g["node"], a, a, c.get("radius", 0)))
        for g in x.get("boneGroups") or []:
            d, waiting = g.get("gravityDir") or {}, [b for b in g.get("bones") or [] if b >= 0]
            while waiting:
                i = waiting.pop()
                below = nodes[i].get("children") or []
                waiting += below
                axis = rig.t[below[0]] if below else unit(rig.t[i]) * 0.07               # the format's own rule for the last bone
                joints.append({"node": i, "axis": axis, "stiff": g.get("stiffiness", 1), "drag": g.get("dragForce", 0.4),
                               "pull": np.array([d.get("x", 0), d.get("y", -1), d.get("z", 0)], float) * g.get("gravityPower", 0),
                               "radius": g.get("hitRadius", 0), "hits": [i for c in g.get("colliderGroups") or [] for i in groups[c]],
                               "center": g.get("center", -1)})
    seen, kept = set(rig.bones.values()), []
    for j in joints:                                       # never the body itself, and no bone twice
        if j["node"] in seen or np.linalg.norm(j["axis"]) < 1e-5 or "matrix" in nodes[j["node"]]:
            continue
        seen.add(j["node"])
        kept.append(j)
    return kept, balls


FASTEST = math.radians(300)                                # a second, for one strand against the one it hangs on
TRUNK = (("neck", "head"), ("upperChest", "neck"), ("chest", "upperChest"), ("chest", "neck"), ("spine", "chest"), ("hips", "spine"),
         *((s + a, s + b) for s in ("left", "right") for a, b in (("UpperArm", "LowerArm"), ("LowerArm", "Hand"),
                                                                 ("UpperLeg", "LowerLeg"), ("LowerLeg", "Foot"))))


def limbs(rig):
    """Capsules measured from the body's own mesh, as (node, from, to, radius). Authors leave gaps between their collision
    shapes, and many sleeves have none."""
    found, b = [], rig.bones
    if rig.skin is None:
        return found
    nodes, where = rig.skin
    for bone, up in TRUNK:
        if bone not in b or up not in b or bone in [x[0] for x in found]:
            continue
        p, end = where[nodes == b[bone]], _under(rig, b[bone], b[up])
        if len(p) < 8 or not end.any():
            continue
        far = np.linalg.norm(p - np.clip(p @ end / (end @ end), 0, 1)[:, None] * end, axis=-1)
        found.append((bone, np.zeros(3), end, float(np.percentile(far, 75))))
    return [(b[bone], *rest) for bone, *rest in found]


def _under(rig, node, below):
    """Where a bone further down the chain stands, in this bone's space."""
    at = np.zeros(3)
    while below != node:
        if below < 0:
            return np.zeros(3)
        at = rig.t[below] + turn(rig.r[below], at * rig.s[below])
        below = rig.parent[below]
    return at


# ---------------------------------------------------------------- the body under it
def _smooth(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def _cycles(seconds, period):
    """How often to repeat something so that it ends where it began."""
    return max(1, round(seconds / period))


def _standing(rig, frames):
    """Arms down and breathing, for a character with no animation of its own."""
    rot, pos, _ = rig.rest()
    b, r = rig.bones, np.repeat(rig.r[None], frames, 0)
    now = np.arange(frames) / max(frames - 1, 1) * 2 * math.pi
    seconds = (frames - 1) / FPS
    breath = np.sin(now * _cycles(seconds, 3.6))
    sway = np.sin(now * _cycles(seconds, 7) + 1)
    ahead = turn(rt._facing(rig, pos), [0, 0, 1.0])
    left = np.cross([0, 1.0, 0], ahead)

    def bend(bone, axis, degrees):
        """Turn a bone about an axis of the character's world at rest."""
        if bone in b:
            i = b[bone]
            local = turn(inv(rot[i]), axis)
            half = np.radians(np.broadcast_to(degrees, frames)) / 2
            r[:, i] = mul(r[:, i], np.c_[local * np.sin(half)[:, None], np.cos(half)])

    chest = next((x for x in ("upperChest", "chest", "spine") if x in b), None)
    bend("spine", ahead, 0.7 * sway)
    if chest:
        bend(chest, left, -1.1 * breath)
    bend("head", left, 0.8 * breath)
    bend("head", ahead, -0.9 * sway)
    for side, s in (("left", 1), ("right", -1)):
        arm = unit(pos[b[side + "LowerArm"]] - pos[b[side + "UpperArm"]])
        down = unit(np.array([0, -1.0, 0]) + 0.24 * s * left + 0.04 * ahead)
        axis, angle = np.cross(arm, down), math.degrees(math.acos(np.clip(arm @ down, -1, 1)))
        bend(side + "UpperArm", unit(axis), angle - 0.8 * breath)
        # the elbow bends a little to the front, in the bone's own space at rest
        bend(side + "LowerArm", unit(np.cross(arm, ahead)), 14)
    for node, q in rt._fingers(rig, rot, pos, "relaxed").items():
        r[:, node] = q
    return np.repeat(rig.t[None], frames, 0), r


def _repeat(x, frames, joins):
    """Longer or shorter: an animation that ends where it begins goes round, any other holds its last frame."""
    n = len(x)
    return x[np.arange(frames) % (n - 1) if joins and n > 2 else np.minimum(np.arange(frames), n - 1)]


def _joins(t, r):
    """Does the last frame hand over to the first?"""
    apart = np.degrees(2 * np.arccos(np.clip(np.abs((r[0] * r[-1]).sum(-1)), 0, 1))).max()
    return bool(len(r) > 2 and apart < 4 and np.linalg.norm(t[0] - t[-1], axis=-1).max() < 0.02)


# ---------------------------------------------------------------- hair and cloth
def swing(rig, t, r, loops, wind=None, seed=0):
    """Run the springs over a clip. Changes r in place and returns ([nodes], facts), or None without springs."""
    joints, balls = springs(rig)
    if not joints:
        return None
    n = len(r)
    # poses between the frames, two steps for each
    steps = (n - 1) * STEP
    at = np.arange(steps + 1) / STEP
    i0 = np.minimum(at.astype(int), n - 1)
    i1, f = np.minimum(i0 + 1, n - 1), (at - i0)[:, None, None]
    near = np.where((r[i0] * r[i1]).sum(-1, keepdims=True) < 0, -r[i1], r[i1])
    ts, rs = t[i0] + (t[i1] - t[i0]) * f, unit(r[i0] + (near - r[i0]) * f)
    rot, pos, size = rig.world(ts, rs)

    mine = {j["node"]: k for k, j in enumerate(joints)}
    depth, moving = {}, set()
    for i in rig.order:
        depth[i] = depth.get(rig.parent[i], -1) + 1
        if i in mine or rig.parent[i] in moving:
            moving.add(i)
    levels = []
    for d in sorted({depth[i] for i in moving}):
        here = [i for i in rig.order if i in moving and depth[i] == d]
        own = [i for i in here if i in mine]
        levels.append((np.array(here), np.array([rig.parent[i] for i in here]), np.array(own, int), np.array([mine[i] for i in own], int),
                       np.array([rig.parent[i] for i in own], int)))
    node = np.array([j["node"] for j in joints])
    axis = np.array([j["axis"] for j in joints])
    long = np.linalg.norm(axis * rig.s[node], axis=-1) * size[[rig.parent[i] for i in node]]
    way = unit(axis)
    stiff, drag = np.array([j["stiff"] for j in joints], float)[:, None], np.array([j["drag"] for j in joints], float)[:, None]
    pull, fat = np.array([j["pull"] for j in joints], float), np.array([j["radius"] for j in joints], float) * size[node]
    center = np.array([j["center"] if j["center"] is not None else -1 for j in joints])
    tubes = [rig.bones.get(s + a) for s in ("left", "right") for a in ("UpperArm", "LowerArm", "UpperLeg", "LowerLeg")]
    used = sorted({b for j in joints for b in j["hits"]})
    solid = [balls[b] for b in used] + limbs(rig)
    bn = np.array([x[0] for x in solid], int)
    ba, bb = (np.array([x[k] for x in solid], float).reshape(-1, 3) for k in (1, 2))
    # How near a strand's end and its middle may come to each shape. The author's shapes are for
    # the end alone. Nobody asked for the rest, so it is never held farther away than it was modeled
    R0, P0, _ = rig.rest()
    start = P0[node]
    rest_tail = start + turn(R0[node], way) * long[:, None]
    A0, B0 = P0[bn] + turn(R0[bn], ba * size[bn, None]), P0[bn] + turn(R0[bn], bb * size[bn, None])
    radius = np.array([x[3] for x in solid], float) * size[bn]
    near_tail, near_mid = np.full((2, len(joints), len(solid)), -1.0)
    room = np.maximum(radius + fat[:, None], 0)
    collides = np.array([bool(j["hits"]) for j in joints])
    tight = np.full(len(joints), np.inf)
    for c in range(len(solid)):
        for near, at0 in ((near_tail, rest_tail), (near_mid, (start + rest_tail) / 2)):
            modeled = _gap(at0, A0[c:c + 1], B0[c:c + 1])[0][:, 0]
            near[:, c] = np.minimum(modeled * 0.97, room[:, c])
        if c < len(used):
            near_tail[:, c] = radius[c] + fat
            near_tail[[used[c] not in j["hits"] for j in joints], c] = -1
            near_mid[:, c] = -1
        else:
            near_tail[~collides, c] = near_mid[~collides, c] = -1
            # A strand without any shapes beside an arm or a leg is a sleeve. Pushing its bones out of the limb is no help,
            # because its cloth goes all round: it may only swing until the gap that was modeled is used up
            if bn[c] in tubes:
                gap = _gap(rest_tail, A0[c:c + 1], B0[c:c + 1])[0][:, 0]
                room_left = np.maximum(gap - radius[c], 0.1 * long) / long
                beside = ~collides & (gap < radius[c] + long) & (room_left < 1)
                tight[beside] = np.minimum(tight[beside], np.arcsin(room_left[beside]))
    air = turn(rt._facing(rig, rig.rest()[1]), _air(wind, steps, loops, seed))        # a VRM 0 looks the other way

    def place(k, R, P, c):
        """Joint centers' space: a hat or a vehicle can carry its springs along without shaking them."""
        ok = c >= 0
        return np.where(ok[:, None], R[k][c], STILL), np.where(ok[:, None], P[k][c], 0)

    def push(tails, heads, own, A, B):
        """Out of the shape each strand is deepest in. Returns the new tails and how deep they were."""
        far, out = _gap(tails, A, B)
        half, aside = _gap((tails + heads) / 2, A, B)
        deep = np.concatenate([near_tail[own] - far, (near_mid[own] - half) * 2], 1)     # the middle moves half as far as the end
        c, row = deep.argmax(1), np.arange(len(own))
        by = np.maximum(deep[row, c], 0)
        return tails + np.concatenate([out, aside], 1)[row, c] * by[:, None], by

    tail = prev = None
    aim = way.copy()                                       # where each strand pointed a step ago, seen from what it hangs on
    deepest, made = 0.0, None
    rest = rig.r[node]
    # the first pass settles the hair, so that a shot doesn't open with it dropping. A loop needs a few to come round
    lead = np.zeros(2 * FPS * STEP, int)
    passes = [lead, np.arange(steps + 1)] if not loops else [lead, *([np.arange(steps)] * _turns(steps)), np.arange(steps + 1)]
    for number, run in enumerate(passes):
        keep = number == len(passes) - 1
        if keep:
            made = np.empty((n, len(joints), 4))
        for k in run:
            R, P = rot[k].copy(), pos[k].copy()
            cr, cp = place(k, rot, pos, center)
            if tail is None:
                tail = prev = turn(inv(cr), P[node] + turn(R[node], way) * long[:, None] - cp)
            if len(solid):
                A, B = P[bn] + turn(R[bn], ba * size[bn, None]), P[bn] + turn(R[bn], bb * size[bn, None])
            else:
                A = B = None
            new = np.empty_like(tail)
            for here, above, own, js, parents in levels:
                R[here] = mul(R[above], rs[k][here])
                P[here] = P[above] + turn(R[above], ts[k][here] * size[above, None])
                if not len(own):
                    continue
                base = mul(R[parents], rest[js])
                want = tail[js] + (tail[js] - prev[js]) * (1 - drag[js])
                want = cp[js] + turn(cr[js], want)
                want = want + (turn(base, way[js]) * stiff[js] + pull[js] + air[k] * (1 - 0.5 * drag[js])) / (FPS * STEP)
                # A light strand that a gust turns over would whip round in a few frames, which reads as a snap: the air holds it
                want = turn(inv(base), unit(want - P[own]))
                want = turn(_within(between(aim[js], want), STILL, FASTEST / (FPS * STEP)), aim[js])
                want = P[own] + turn(base, want) * long[js, None]
                for _ in range(5 if len(solid) else 0):    # out of the body, back to its length, and again
                    want, _ = push(want, P[own], js, A, B)
                    want = P[own] + unit(want - P[own]) * long[js, None]
                q = mul(rest[js], between(way[js], turn(inv(base), want - P[own])))
                R[own] = mul(R[parents], q)
                aim[js] = turn(inv(base), unit(want - P[own]))
                new[js] = turn(inv(cr[js]), want - cp[js])
                if keep:
                    if len(solid):
                        deepest = max(deepest, float(push(want, P[own], js, A, B)[1].max(initial=0)))
                    if k % STEP == 0:
                        made[k // STEP, js] = q
            prev, tail = tail, new
    sleeves = np.isfinite(tight)
    if sleeves.any():
        made[:, sleeves] = _within(made[:, sleeves], rest[sleeves], tight[sleeves])
    seam = _angles(made[0], made[-1]).max()
    if loops:                                              # share out what is left, so the join can't be seen
        off = mul(made[0], inv(made[-1]))
        off = np.where(off[:, 3:] < 0, -off, off)
        w = _smooth((np.arange(n) / (n - 1) - 0.5) * 2)[:, None, None]
        made = mul(unit(STILL + (off - STILL) * w), made)
    r[:, node] = made
    before = unit(rs[::STEP][:, node])
    speed = _angles(made[1:], made[:-1]) * FPS if n > 1 else np.zeros((1, 1))
    return list(node), {"joints": len(joints), "colliders": len(used), "moved": float(np.degrees(_angles(made, before).max())),
                        "fastest": float(np.degrees(speed.max())), "seam": float(np.degrees(seam)), "deep": deepest,
                        "skipped": sum(b is None for b in balls)}


def _gap(points, A, B):
    """(distance, direction away) of every point from every capsule's middle line."""
    line = B - A
    along = np.clip(((points[:, None] - A) * line).sum(-1) / np.maximum((line * line).sum(-1), 1e-12), 0, 1)
    out = points[:, None] - (A + along[..., None] * line)
    return np.linalg.norm(out, axis=-1), unit(out)


def _within(q, rest, most):
    """Turns away from `rest`, eased so that they never pass `most`. Small ones stay as they are."""
    off = mul(np.broadcast_to(inv(rest), q.shape), q)
    off = np.where(off[..., 3:] < 0, -off, off)
    size = np.linalg.norm(off[..., :3], axis=-1)
    angle = 2 * np.arctan2(size, off[..., 3])
    new = most * np.tanh(angle / most) / 2
    turned = np.concatenate([off[..., :3] / np.maximum(size, 1e-12)[..., None] * np.sin(new)[..., None], np.cos(new)[..., None]], -1)
    return mul(np.broadcast_to(rest, q.shape), turned)


def _turns(steps):
    return max(1, min(4, math.ceil(4 * FPS * STEP / max(steps, 1))))


def _angles(a, b):
    return 2 * np.arccos(np.clip(np.abs((a * b).sum(-1)), 0, 1))


def _air(wind, steps, loops, seed):
    """The push of the wind at every step: steady, with gusts that come round when the clip does."""
    if not wind or not wind[1]:
        return np.zeros((steps + 1, 3))
    a, strength = math.radians(wind[0]), wind[1]
    away = -np.array([math.sin(a), 0, math.cos(a)])        # it comes FROM there. 0 is the front, 90 the character's left
    seconds, rng = steps / FPS / STEP, np.random.default_rng(seed)
    x = np.arange(steps + 1) / max(steps, 1) * 2 * math.pi
    gust = sum(h * np.sin(x * (_cycles(seconds, p) if loops else seconds / p) + rng.uniform(0, 2 * math.pi))
               for p, h in ((3.1, 0.3), (1.3, 0.2), (0.7, 0.12)))
    lift = 0.12 * np.sin(x * (_cycles(seconds, 1.7) if loops else seconds / 1.7) + rng.uniform(0, 2 * math.pi))
    return 0.35 * strength * (np.maximum(0.6 + gust, 0.05)[:, None] * away + lift[:, None] * [0, 1, 0])


# ---------------------------------------------------------------- the face
def _track(keys, frames, value, start):
    """A value that eases from key to key."""
    now, out = np.arange(frames) / FPS, np.full(frames, float(start))
    for k in keys:
        out = out + (value(k) - out) * _smooth((now - k["at"]) / k["over"])
    return out


def _blinks(frames, seed):
    """Closed quickly, opened slower, every few seconds, never across the ends of the clip."""
    out, rng = np.zeros(frames), np.random.default_rng(seed + 1)
    now, at = np.arange(frames) / FPS, rng.uniform(0.6, 2.2)
    while at < (frames - 1) / FPS - 0.35:
        out = np.maximum(out, np.minimum(np.clip((now - at) / 0.07, 0, 1), np.clip((at + 0.24 - now) / 0.13, 0, 1)))
        # now and then a double one
        at += 0.4 if rng.random() < 0.12 else rng.uniform(1.8, 5.5)
    return out


def _heard(path):
    """(samples from -1 to 1, rate) of a WAV file."""
    try:
        with wave.open(str(path)) as w:
            rate, wide, many, n = w.getframerate(), w.getsampwidth(), w.getnchannels(), w.getnframes()
            raw = w.readframes(n)
    except (wave.Error, EOFError) as e:
        raise ActError(f"{Path(path).name}: {e}. It must be a plain WAV file: ffmpeg -i {Path(path).name} -c:a pcm_s16le voice.wav") from None
    if wide == 2:
        x = np.frombuffer(raw, "<i2") / 32768
    elif wide == 1:
        x = (np.frombuffer(raw, "u1") - 128.0) / 128
    elif wide == 3:
        b = np.frombuffer(raw, "u1").reshape(-1, 3).astype(np.int32)
        x = ((b[:, 0] | b[:, 1] << 8 | b[:, 2] << 16) ^ 0x800000) / 0x800000 - 1.0
    else:
        x = np.frombuffer(raw, "<i4") / 2 ** 31
    x = x[:len(x) // many * many].reshape(-1, many).mean(-1)
    if not len(x) or np.abs(x).max() < 1e-3:
        raise ActError(f"{Path(path).name} is silent")
    return x, rate


def mouth(path, frames):
    """{vowel: weight of every frame} from a recording: how loud it is opens the mouth, its resonances choose the shape."""
    x, rate = _heard(path)
    slow = 11025
    if rate != slow:                                       # a plain low-pass, then the samples in between
        n = max(1, round(rate / slow))
        x = np.convolve(x, np.ones(n) / n, "same")
        x = np.interp(np.arange(0, len(x) / rate, 1 / slow), np.arange(len(x)) / rate, x)
    half = int(slow * 0.0125)
    x = np.pad(x, half)
    window, order = np.hanning(2 * half), 12
    loud, shape = np.zeros(frames), np.zeros((frames, len(VOWELS)))
    names = list(VOWELS)
    aims = np.log([VOWELS[v] for v in names])
    for f in range(frames):
        c = half + int(f / FPS * slow)
        cut = x[c - half:c + half]
        if len(cut) < 2 * half:
            continue
        loud[f] = math.sqrt((cut ** 2).mean())
        cut = np.append(cut[0], cut[1:] - 0.95 * cut[:-1]) * window
        auto = np.correlate(cut, cut, "full")[len(cut) - 1:len(cut) + order]
        if auto[0] < 1e-7:
            continue
        lag = np.abs(np.subtract.outer(np.arange(order), np.arange(order)))
        a = np.linalg.solve(auto[lag] + np.eye(order) * auto[0] * 1e-6, auto[1:])
        roots = np.roots(np.append(1, -a))
        roots = roots[np.imag(roots) > 0.01]
        hz, width = np.angle(roots) * slow / 2 / math.pi, -np.log(np.abs(roots)) * slow / math.pi
        peaks = sorted(h for h, w in zip(hz, width) if 200 < h < 3500 and w < 500)
        if len(peaks) >= 2:
            d = ((np.log(peaks[:2]) - aims) ** 2 * [1.0, 1.3]).sum(-1)
            s = np.exp(-d / 0.05)
            shape[f] = s / s.sum() if s.sum() > 1e-9 else np.eye(len(names))[d.argmin()]
    top = np.percentile(loud[loud > 0.02 * loud.max()], 90)
    opened = np.clip((loud / top - 0.12) / 0.8, 0, 1)
    # where no resonance was found (s, f, t) the shape is carried over from its neighbors
    known = shape.sum(-1) > 0
    if known.any():
        i = np.arange(frames)
        shape = np.stack([np.interp(i, i[known], s[known]) for s in shape.T], -1)
    else:
        shape[:, 0] = 1
    # a mouth has weight: it can't follow every flicker
    w = np.array([1, 2, 1]) / 4
    shape = np.stack([np.convolve(np.pad(s, 2, mode="edge"), np.array([1, 2, 3, 2, 1]) / 9, "valid") for s in shape.T], -1)
    opened = np.convolve(np.pad(opened, 1), w, "valid")
    return {v: opened * shape[:, i] * 0.9 for i, v in enumerate(names)}, opened


def _silent(rig, can, name):
    """The binds of an expression without its mouth, so that a smile doesn't hold the mouth open in speech. Many files make a
    whole face one shape and keep its brows, eyes and mouth as shapes of their own too: those are found by what they move.
    The binds as they are when it leaves the mouth alone, None when its mouth can't be taken out."""
    out = []
    for node, target, weight in can[name]["binds"]:
        mesh = rig.g["meshes"][rig.g["nodes"][node]["mesh"]]
        vowels = [t for v in VOWELS if v in can for n, t, _ in can[v]["binds"] if n == node]
        if not vowels:
            out.append((node, target, weight))
            continue
        try:
            own = list(dict.fromkeys(tuple(t.get("POSITION", -1) for t in p["targets"]) for p in mesh["primitives"]))
            moves = np.concatenate([np.stack([rig._numbers(i) if i >= 0 else np.zeros_like(rig._numbers(max(k))) for i in k])
                                    for k in own if max(k) >= 0], 1)
        except RetargetError:
            return None
        far = np.linalg.norm(moves, axis=-1)
        lips = (far[vowels] > 0.02 * far[vowels].max()).any(0)
        if np.linalg.norm(far[target, lips]) < 0.1 * np.linalg.norm(far[vowels][:, lips], axis=-1).max():
            out.append((node, target, weight))
            continue
        left, parts = moves[target].copy(), []
        whole = np.linalg.norm(left[~lips])
        pick = [t for t in range(len(moves)) if t != target and 0 < far[t].max() and (far[t, lips] ** 2).sum() < 0.1 * (far[t] ** 2).sum()]
        while pick and np.linalg.norm(left[~lips]) > 0.02 * whole:
            wrong = [np.linalg.norm((left - moves[t])[far[t] > 1e-5]) / np.linalg.norm(moves[t]) for t in pick]
            k = int(np.argmin(wrong))
            if wrong[k] > 0.25:
                break
            left -= moves[pick[k]]
            parts.append((node, pick.pop(k), weight))
        if np.linalg.norm(left[~lips]) > 0.3 * whole:
            return None
        out += parts
    return out


def face(rig, clip, frames, say):
    """{node: weights of all its shapes for every frame} and facts."""
    can = expressions(rig)
    usable = {k for k, x in can.items() if x["binds"]}
    asked = [k["is"] for k in clip["face"] if k["is"] != "neutral"]
    lost = sorted({a for a in asked if a not in usable})
    if lost:
        raise ActError(f"{rig.path.name} has no shapes for {', '.join(lost)}. It can show: {', '.join(sorted(usable - MOUTH - LOOK)) or 'nothing'}")
    value, notes, facts, talk, quiet = {}, [], {"blinks": 0, "open": None}, np.zeros(frames), {}
    for name in sorted(set(asked)):
        value[name] = _track(clip["face"], frames, lambda k: k["amount"] if k["is"] == name else 0.0, 0)  # noqa: B023
        if can[name]["more"]:
            notes.append(f"{name} also changes a texture or colour in this file, which an animation can't hold")
    if clip["blink"]:
        pair = ["blink"] if "blink" in usable else [b for b in ("blinkLeft", "blinkRight") if b in usable]
        if pair:
            shut = _blinks(frames, clip["seed"])
            facts["blinks"] = int(((shut[1:] >= 0.5) & (shut[:-1] < 0.5)).sum())
            value.update({b: np.maximum(shut, value.get(b, 0)) for b in pair})
        else:
            notes.append("this file has no blink")
    if clip["say"]:
        shapes, opened = mouth(clip["say"], frames)
        have = [v for v in VOWELS if v in usable]
        if not have:
            raise ActError(f"{rig.path.name} has no mouth shapes, so it can't speak")
        spare = "aa" if "aa" in have else have[0]
        for v, x in shapes.items():
            v = v if v in have else spare
            value[v] = np.minimum(value.get(v, 0) + x, 1)
        facts["open"] = float((opened > 0.15).mean())
        now, heard = np.arange(frames) / FPS, np.flatnonzero(opened > 0.02) / FPS
        talk = _smooth((now - heard[0]) / 0.2 + 1) * _smooth((heard[-1] - now) / 0.2 + 1)
        for name in sorted(set(asked) - MOUTH):
            quiet[name] = _silent(rig, can, name)
            if quiet[name] is None:
                notes.append(f"{name} moves the mouth as well and can't be taken apart in this file, so it may hold the mouth in speech")
    for name, x in _look(rig, clip, frames, can).items():
        value[name] = x
    # a face may forbid what would break it: a closed-eye smile must not blink as well
    strong = {k: (v > 0.5).astype(float) if can[k]["binary"] else v for k, v in value.items()}
    held = {}
    for group, names in (("Mouth", MOUTH), ("Blink", BLINK), ("LookAt", LOOK)):
        left = np.ones(frames)
        for k, v in strong.items():
            how = can[k]["stops"][group] if k not in names else "none"
            if group == "Mouth" and quiet.get(k) not in (None, can[k]["binds"]):
                v = v * (1 - talk)                         # its mouth is out of the way by then  # noqa: PLW2901
            left = left * ((v <= 0) if how == "block" else 1 - np.clip(v, 0, 1) if how == "blend" else 1)
        held.update(dict.fromkeys(names, left))
    out = {}
    for name, v in strong.items():
        binds, calm = can[name]["binds"], quiet.get(name)
        if calm is None or calm == binds:
            shares = [(b, 1) for b in binds]
        else:                                              # all of it in silence, without its mouth in speech
            shares = [(b, 1 - talk) for b in binds] + [(b, talk) for b in calm]
        for (node, target, weight), share in shares:
            if node not in out:
                mesh = rig.g["meshes"][rig.g["nodes"][node]["mesh"]]
                base = rig.g["nodes"][node].get("weights") or mesh.get("weights") or [0] * len(mesh["primitives"][0]["targets"])
                out[node] = np.repeat(np.array(base, float)[None], frames, 0)
            out[node][:, target] += v * share * held.get(name, 1) * weight
    for node in out:
        out[node] = np.clip(out[node], 0, 1)
    for x in notes:
        say(f"NOTE {clip['name']}: {x}")
    return out, facts


def _gaze(clip, frames):
    """(yaw, pitch) of the look, and of the head, which follows later and less far. Degrees, left and up positive."""
    if not clip["gaze"]:
        return None
    eyes = [_track([{**k, "over": min(k["over"], 0.12)} for k in clip["gaze"]], frames, lambda k, a=a: k[a], 0) for a in ("yaw", "pitch")]
    late = [{**k, "over": max(k["over"], 0.45)} for k in clip["gaze"]]
    return eyes, [_track(late, frames, lambda k, a=a: k[a] * k["head"], 0) for a in ("yaw", "pitch")]


def _limits(rig):
    """How far the author lets the eyes go: {side: (input, output)} and whether bones or shapes move them."""
    new, old = _new(rig), _old(rig)
    if new:
        x = new.get("lookAt") or {}
        names = {"inner": "HorizontalInner", "outer": "HorizontalOuter", "down": "VerticalDown", "up": "VerticalUp"}
        got = {k: x.get(f"rangeMap{v}") or {} for k, v in names.items()}
        return {k: (v.get("inputMaxValue", 90), v.get("outputScale", 10)) for k, v in got.items()}, x.get("type", "bone") == "bone"
    x = (old or {}).get("firstPerson") or {}
    names = {"inner": "HorizontalInner", "outer": "HorizontalOuter", "down": "VerticalDown", "up": "VerticalUp"}
    got = {k: x.get(f"lookAt{v}") or {} for k, v in names.items()}
    return {k: (v.get("xRange", 90), v.get("yRange", 10)) for k, v in got.items()}, x.get("lookAtTypeName", "Bone") == "Bone"


def _far(x, limit):
    return np.clip(x / max(limit[0], 1e-6), 0, 1) * limit[1]


def _look(rig, clip, frames, can):
    """Eye weights, for a character whose eyes are shapes or textures."""
    g = _gaze(clip, frames)
    limits, by_bone = _limits(rig)
    if g is None or by_bone:
        return {}
    yaw, pitch = (e - h for e, h in zip(*g))
    ways = {"lookLeft": (yaw, "outer"), "lookRight": (-yaw, "outer"), "lookUp": (pitch, "up"), "lookDown": (-pitch, "down")}
    return {k: _far(np.maximum(v, 0), limits[m]) for k, (v, m) in ways.items() if can.get(k, {}).get("binds")}


def _turn_head(rig, clip, t, r):
    """Turn the neck, head and eyes. Changes r and returns the nodes."""
    g = _gaze(clip, len(r))
    if g is None:
        return []
    (yaw, pitch), (hy, hp) = g
    rot0, pos0, _ = rig.rest()
    ahead = turn(rt._facing(rig, pos0), [0, 0, 1.0])
    left = np.cross([0, 1.0, 0], ahead)
    used = []

    def apply(bone, y, p):
        i = rig.bones[bone]
        up, side = turn(inv(rot0[i]), [0, 1.0, 0]), turn(inv(rot0[i]), left)
        a, b = np.radians(y) / 2, np.radians(-p) / 2       # about its left, a positive turn nods the face down
        q = mul(np.c_[up * np.sin(a)[:, None], np.cos(a)], np.c_[side * np.sin(b)[:, None], np.cos(b)])
        r[:, i] = unit(mul(r[:, i], q))
        used.append(i)

    parts = [("neck", 0.4), ("head", 0.6)] if "neck" in rig.bones else [("head", 1.0)]
    for bone, share in parts:
        apply(bone, hy * share, hp * share)
    limits, by_bone = _limits(rig)
    if by_bone:
        y, p = yaw - hy, pitch - hp
        up = _far(np.maximum(p, 0), limits["up"]) - _far(np.maximum(-p, 0), limits["down"])
        for side, s in (("left", 1), ("right", -1)):
            if side + "Eye" in rig.bones:                  # each eye goes less far towards the nose
                apply(side + "Eye", s * (_far(np.maximum(s * y, 0), limits["outer"]) - _far(np.maximum(-s * y, 0), limits["inner"])), up)
    return used


# ---------------------------------------------------------------- all of it
def perform(rig, clip, say=print):
    """One clip: ({node: local rotations}, hip positions, facts, {node: shape weights})."""
    if clip["base"]:
        t, r = rig.local(clip["base"])
        joins = _joins(t, r)
        seconds = clip["seconds"] or (len(r) - 1) / FPS
    else:
        t = r = None
        joins, seconds = True, clip["seconds"] or 4.0
    if clip["say"]:
        with_voice = len(_heard(clip["say"])[0]) / _heard(clip["say"])[1] + 0.3
        seconds = clip["seconds"] or (max(seconds, with_voice) if clip["base"] else with_voice)
        if with_voice - 0.3 > seconds + 0.05:
            raise ActError(f"{clip['name']}: the recording lasts {with_voice - 0.3:.1f} s, longer than the clip's {seconds:g} s")
    for key in ("face", "gaze"):
        late = [k["at"] for k in clip[key] if k["at"] >= seconds]
        if late:
            raise ActError(f"{clip['name']}.{key}: {late[0]:g} s is after the clip's end ({seconds:g} s)")
    frames = max(3, round(seconds * FPS) + 1)
    whole = True
    if t is None:
        t, r = _standing(rig, frames)
    else:
        long = len(r)
        whole = frames == long or (joins and (frames - 1) % max(long - 1, 1) == 0)
        t, r = _repeat(t, frames, joins).copy(), _repeat(r, frames, joins).copy()
        if whole and joins:
            t[-1], r[-1] = t[0], r[0]
    turned = _turn_head(rig, clip, t, r)
    helpers = rt.follow(rig, t, r)
    loops = whole and joins and not any(_ends(clip[k], k, seconds) for k in ("face", "gaze")) and not clip["say"]
    hair = swing(rig, t, r, loops, clip["wind"], clip["seed"]) if clip["swing"] else None
    weights, facts = face(rig, clip, frames, say)
    moved = {int(i) for i in (*turned, *helpers, *(hair[0] if hair else ()), *rig.bones.values())}
    rots = {}
    for i in moved:
        q = unit(r[:, i]).copy()
        q[1:] *= np.cumprod(np.where((q[1:] * q[:-1]).sum(-1) < 0, -1, 1))[:, None]     # to one side, or players spin
        rots[i] = q
    facts.update(frames=frames, seconds=round((frames - 1) / FPS, 2), loops=loops, hair=hair[1] if hair else None)
    return rots, t[:, rig.bones["hips"]], facts, weights


def _ends(keys, kind, seconds):
    """Does this leave the character other than it began?"""
    if not keys:
        return False
    k = keys[-1]
    if k["at"] + max(k["over"], 0.45 if kind == "gaze" else 0) > seconds:
        return True                                        # still on its way when the clip ends
    return bool(k["is"] != "neutral" and k["amount"]) if kind == "face" else bool(k["yaw"] or k["pitch"])


def told(name, f):
    """Lines about one clip, and what to look at on video."""
    h = f["hair"]
    lines = [f"{name}: {f['seconds']:g} s, {f['blinks']} blinks" + (f", mouth open {f['open']:.0%} of the time" if f["open"] is not None else "")
             + (f", {h['joints']} hair and cloth bones move up to {h['moved']:.0f} degrees" if h else "") + (", loops" if f["loops"] else "")]
    if h:
        if h["skipped"]:
            lines.append(f"NOTE {name}: {h['skipped']} of the file's collision shapes are of a kind this can't read")
        if h["moved"] < 2:
            lines.append(f"LOOK {name}: hair and cloth hardly move. Try some wind")
        if h["fastest"] > 1500:
            lines.append(f"LOOK {name}: a strand whips round at {h['fastest']:.0f} degrees a second")
        if h["deep"] > 0.01:
            lines.append(f"LOOK {name}: a strand is up to {h['deep'] * 1000:.0f} mm inside the body")
        if f["loops"] and h["seam"] > 5:
            lines.append(f"LOOK {name}: the hair had to be bent {h['seam']:.0f} degrees to close the loop")
    return lines


def listing(rig):
    """What this character can do, for --list."""
    can = expressions(rig)
    ok = sorted(k for k, x in can.items() if x["binds"])
    joints, balls = springs(rig)
    _, by_bone = _limits(rig)
    eyes = by_bone and "leftEye" in rig.bones or not by_bone and LOOK & set(ok)
    return [f"faces: {', '.join(k for k in ok if k not in MOUTH | BLINK | LOOK and k != 'neutral') or 'none'}",
            f"mouth shapes: {', '.join(k for k in ok if k in MOUTH) or 'none, it cannot speak'}",
            f"blinks: {'yes' if BLINK & set(ok) else 'no'}", f"eyes move: {'yes' if eyes else 'no'}",
            f"hair and cloth bones that swing: {len(joints)}, collision shapes: {sum(b is not None for b in balls)}",
            f"animations: {', '.join(rig.clips()) or 'none'}"]


def build(character, plan_file, out, say=print):
    """Write a new copy of the character with the acted clips in it."""
    rig, out = rt.Rig(character), Path(out)
    rig.check()
    clips = plan(plan_file)
    if out.resolve() == rig.path.resolve():
        raise ActError(f"--out would overwrite {out.name}. Use another name")
    if out.suffix.lower() != rig.path.suffix.lower():
        raise ActError(f"--out must end in {rig.path.suffix}, like the character")
    for c in clips:
        if c["base"] and c["base"] not in rig.clips():
            raise ActError(f"{c['name']}: {rig.path.name} has no animation called {c['base']}. It has: {', '.join(rig.clips()) or 'none'}. "
                           "`retarget` can add some")
    for line in rt.terms(rig):
        say(line)
    for s in sorted({str(c["say"]) for c in clips if c["say"]}):
        say(f"CHECK {Path(s).name}: a recording carries no licence record. Ask whose voice it is")
    made = {}
    for c in clips:
        made[c["name"]] = perform(rig, c, say)
        for line in told(c["name"], made[c["name"]][2]):
            say(line)
    out.parent.mkdir(parents=True, exist_ok=True)
    rt.write(rig, made, out)
    return out

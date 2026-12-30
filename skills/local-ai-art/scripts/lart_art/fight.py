"""`fight`: two characters trade blows, one animation for each shot.

A fight file says who does what and when a blow lands. The command finds the moment a clip strikes, starts it so that it
lands on time, and stands the two apart by the distance at which the blow meets the body. Then it measures: how far each
blow is from the body, and whether an arm or a leg goes through the other one.
"""
import json
import math
import re
from pathlib import Path

import numpy as np

from . import retarget as rt
from .retarget import FPS, RetargetError, mul, turn, unit

BLEND = 0.15                 # seconds from one move to the next
NEAR = 0.05                  # metres: a blow this close to the body lands
DEEP = 0.12                  # metres: a limb this far inside the body goes through it
WIDE = 0.07                  # metres round the fist or the foot where the body is looked for
FINGERS = [f + p for f in ("Thumb", "Index", "Middle", "Ring", "Little") for p in ("Metacarpal", "Proximal", "Intermediate", "Distal")]
LIMBS = {side + part: [side + b for b in bones] for side in ("left", "right")
         for part, bones in (("Hand", ["Hand", *FINGERS]), ("Foot", ["Foot", "Toes"]))}
PARTS = {"head": ["head", "neck"], "chest": ["spine", "chest", "upperChest"], "belly": ["hips", "spine"],
         "guard": [s + b for s in ("left", "right") for b in ("LowerArm", "Hand", *FINGERS)],
         "legs": [s + b for s in ("left", "right") for b in ("UpperLeg", "LowerLeg")]}
BODY = ["hips", "spine", "chest", "upperChest", "neck", "head"]


def _need(ok, text):
    if not ok:
        raise RetargetError(text)


def load(path):
    """The checked fight file, with full paths."""
    path = Path(path)
    try:
        f = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        raise RetargetError(f"no fight file {path}") from None
    except ValueError as e:
        raise RetargetError(f"{path.name} is not valid JSON: {e}") from None
    _need(isinstance(f, dict) and isinstance(f.get("moves"), str), '"moves" must name the file with the animations')
    who = f.get("fighters")
    _need(isinstance(who, dict) and len(who) == 2 and all(isinstance(v, str) for v in who.values()),
          '"fighters" must name two characters and their VRM files: {"hero": "hero.vrm", "rival": "rival.vrm"}')
    _need(all(re.fullmatch(r"[\w-]+", n) for n in who), 'the names of the "fighters" become file names: use letters, digits, - and _')
    _need(set(f) <= {"moves", "fighters", "hands", "shots"}, f"unknown: {', '.join(set(f) - {'moves', 'fighters', 'hands', 'shots'})}")
    _need(f.setdefault("hands", "fist") in rt.CURL, f'"hands" must be one of {", ".join(rt.CURL)}')
    _need(isinstance(f.get("shots"), list) and f["shots"], '"shots" must list at least one shot')
    f["moves"] = path.parent / f["moves"]
    f["fighters"] = {n: path.parent / p for n, p in who.items()}
    names = set()
    for i, s in enumerate(f["shots"]):
        at = f"shots[{i}]"
        _need(isinstance(s, dict) and set(s) <= {"name", "seconds", "apart", "hits", *who}, f"{at} takes name, seconds, apart, hits, {', '.join(who)}")
        _need(isinstance(s.get("name"), str) and s["name"] and s["name"] not in names, f"{at} needs a name of its own")
        names.add(s["name"])
        _need(_num(s.get("seconds")) and 0.2 <= s["seconds"] <= 60, f"{at}.seconds must be from 0.2 to 60")
        _need(s.get("apart") is None or _num(s["apart"]) and 0.2 <= s["apart"] <= 20, f"{at}.apart must be from 0.2 to 20 metres")
        for n in who:
            _need(isinstance(s.get(n), list) and s[n], f"{at}.{n} must list at least one move")
            for j, b in enumerate(s[n]):
                _need(isinstance(b, dict) and isinstance(b.get("clip"), str) and set(b) <= {"clip", "at", "lands", "with"}
                      and ("at" in b) != ("lands" in b) and _num(b.get("at", b.get("lands"))) and ("with" not in b or b["with"] in LIMBS),
                      f'{at}.{n}[{j}] must be {{"clip": NAME, "at": SECONDS}} or {{"clip": NAME, "lands": SECONDS}}, '
                      f'and "with" one of {", ".join(LIMBS)}')
        for j, h in enumerate(s.setdefault("hits", [])):
            _need(isinstance(h, dict) and set(h) <= {"at", "by", "on"} and _num(h.get("at")) and h.get("by") in who and h.get("on") in PARTS,
                  f'{at}.hits[{j}] must be {{"at": SECONDS, "by": {" or ".join(who)}, "on": {" or ".join(PARTS)}}}')
            _need(0 <= h["at"] <= s["seconds"], f"{at}.hits[{j}] is at {h['at']:g} s, before the shot starts or after the shot ends")
    return f


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


class Fighter:
    def __init__(self, name, path, moves, hands):
        self.name, self.rig, self.moves, self.hands = name, rt.Rig(path), moves, hands
        self.rig.check()
        _need(self.rig.skin is not None, f"{Path(path).name} has no body to hit")
        self.known = {}
        _, at0, self.size = self.rig.rest()
        self.front = rt._facing(self.rig, at0)            # from "looks along +Z" to the way this file looks

    def clip(self, name):
        if name not in self.known:
            _need(name in self.moves.clips(), f"{self.moves.path.name} has no animation called {name}. It has: {', '.join(self.moves.clips())}")
            rots, hips, facts = rt.move(self.moves, self.rig, name, self.hands)
            ends = max(float(np.degrees(2 * np.arccos(np.clip(np.abs((q[0] * q[-1]).sum()), 0, 1)))) for q in rots.values())
            self.known[name] = {"rots": rots, "hips": hips, "facts": facts, "loops": ends < 8}
        return self.known[name]

    def pose(self, rots, hips):
        n = len(hips)
        r, t = np.repeat(self.rig.r[None], n, 0), np.repeat(self.rig.t[None], n, 0)
        for i, q in rots.items():
            r[:, i] = q
        t[:, self.rig.bones["hips"]] = hips
        return (*self.rig.world(t, r)[:2], self.size)

    def seen(self, pose, bones):
        """Those points for each frame, as if this fighter looked along +Z."""
        return [turn(rt.inv(self.front), p) for p in self.rig.points(pose, bones)]

    def strike(self, name, limb=None):
        """(which hand or foot, seconds into the clip) of the moment it reaches furthest forward."""
        c = self.clip(name)
        pose = self.pose(c["rots"], c["hips"])
        way = {}
        for k, bones in LIMBS.items():
            if limb in (None, k):
                tips = np.array([_tip(p) for p in self.seen(pose, bones)])
                way[k] = np.where(tips[:, 1] > 0.3, tips[:, 2], tips[0, 2])       # a step forward is no blow
        limb = max(way, key=lambda k: way[k].max() - way[k][0])
        reach = way[limb] - way[limb][0]
        _need(reach.max() > 0.1, f"{name} doesn't strike with {limb}: it never reaches forward. Use \"at\" instead of \"lands\"")
        return limb, int(np.argmax(reach >= 0.98 * reach.max())) / FPS

    def perform(self, beats, seconds):
        """(rotations, hips, [(start, limb or None, seconds it lands)]) of a whole shot."""
        frames = round(seconds * FPS) + 1
        plan = []
        for b in beats:
            limb, lands = None, None
            start = b.get("at")
            if start is None:
                limb, into = self.strike(b["clip"], b.get("with"))
                lands, start = b["lands"], b["lands"] - into
            plan.append((start, self.clip(b["clip"]), limb, lands, b["clip"]))
        plan.sort(key=lambda p: p[0])
        now = np.arange(frames) / FPS
        rots = hips = None
        for start, c, *_ in plan:
            n = c["facts"]["frames"]
            i = np.round((now - start) * FPS).astype(int)
            i = i % (n - 1) if c["loops"] and n > 1 else np.clip(i, 0, n - 1)
            if rots is None:
                rots, hips = {k: q[i] for k, q in c["rots"].items()}, c["hips"][i].copy()
                continue
            w = np.clip((now - start) / BLEND, 0, 1)
            w = (w * w * (3 - 2 * w))[:, None]
            for k, q in c["rots"].items():
                b = q[i]
                b = np.where((rots[k] * b).sum(-1, keepdims=True) < 0, -b, b)
                rots[k] = unit(rots[k] * (1 - w) + b * w)
            hips = hips * (1 - w) + c["hips"][i] * w
        return rots, hips, [(s, limb, lands, name) for s, _, limb, lands, name in plan]

    def shifted(self, hips, side, back):
        """The hips after stepping `side` to the left and `back` away from the other one."""
        p = self.rig.parent[self.rig.bones["hips"]]
        step = turn(self.front, np.array([side, 0, -back]))
        if p >= 0:
            own, _, size = self.rig.rest()
            step = turn(rt.inv(own[p]), step) / size[p]
        return hips + step


def _other(points, apart, side):
    """The opponent's points as the attacker sees them: the opponent looks back at it from `apart` metres."""
    return points * [-1, 1, -1] + [side, 0, apart]


def _surface(tip, body):
    """How far ahead the body's front is on the line of the blow, or None where there is no body."""
    near = body[(np.abs(body[:, 0] - tip[0]) < WIDE) & (np.abs(body[:, 1] - tip[1]) < WIDE)]
    return (float(near[:, 2].min()), float(near[:, 2].max())) if len(near) > 2 else None


def _tip(points):
    return points[points[:, 2].argmax()]


def stage(shot, fighters):
    """One shot: ({name: (rotations, hips)}, facts, failures, things to look at)."""
    names = list(fighters)
    acts = {n: f.perform(shot[n], shot["seconds"]) for n, f in fighters.items()}
    poses = {n: fighters[n].pose(*acts[n][:2]) for n in names}
    bad, look, facts = [], [], {"hits": []}

    def frame(pose, i):
        return pose[0][i:i + 1], pose[1][i:i + 1], pose[2]

    def blow(h):
        i = min(round(h["at"] * FPS), len(poses[names[0]][0]) - 1)
        by, on = h["by"], next(n for n in names if n != h["by"])
        lands = [b for b in acts[by][2] if b[1] and abs(b[2] - h["at"]) < 0.05]
        _need(lands, f"{shot['name']}: {by} has no move that lands at {h['at']:g} s. Give one \"lands\": {h['at']:g}")
        tip = _tip(fighters[by].seen(frame(poses[by], i), LIMBS[lands[0][1]])[0])
        return by, on, lands[0], tip, fighters[on].seen(frame(poses[on], i), PARTS[h["on"]])[0]

    apart, side = shot.get("apart") or 1.8, 0.0            # side: how far to the attacker's left the opponent stands
    first = shot["hits"][0]["by"] if shot["hits"] else names[0]
    if shot["hits"]:
        h = shot["hits"][0]
        by, on, _, tip, body = blow(h)
        level = body[np.abs(body[:, 1] - tip[1]) < WIDE]
        _need(len(level) > 2, f"{shot['name']}: the blow at {h['at']:g} s passes at {tip[1]:.2f} m, and {on}'s {h['on']} is at "
                              f"{body[:, 1].min():.2f} to {body[:, 1].max():.2f} m. Hit another part, or use another move")
        # aim for the middle of the body, or for the arm that is held out the furthest
        middle = level[level[:, 2].argmax(), 0] if h["on"] == "guard" else (level[:, 0].min() + level[:, 0].max()) / 2
        side = float(tip[0] + middle)
        front = _surface(tip, _other(body, 0, side))
        apart = shot.get("apart") or float(tip[2] - (front[0] if front else _other(level, 0, side)[:, 2].min()) - 0.02)
    place = {n: (apart, side) for n in names}
    for h in shot["hits"]:
        by, on, move, tip, body = blow(h)
        front = _surface(tip, _other(body, *place[by]))
        gap = None if front is None else front[0] - tip[2]
        facts["hits"].append({"at": h["at"], "by": by, "with": move[1], "on": h["on"], "clip": move[3], "gap": gap})
        if gap is None:
            bad.append(f"{by}'s {move[3]} at {h['at']:g} s misses {on}'s {h['on']}")
        elif abs(gap) > NEAR:
            bad.append(f"{by}'s {move[3]} at {h['at']:g} s " + (f"stops {gap * 100:.0f} cm short of" if gap > 0 else f"goes {-gap * 100:.0f} cm into")
                       + f" {on}'s {h['on']}")
        if not any(-0.15 <= b[0] - h["at"] <= 0.15 for b in acts[on][2]) and h["on"] != "guard":
            look.append(f"{on} starts no move when the blow lands at {h['at']:g} s")
    if apart < 1 and shot["hits"]:
        look.append(f"they stand only {apart:.2f} m apart from the start, so their arms may cross. A move with more reach gives them room")
    deepest = (0, "")
    for by in names:
        on = next(n for n in names if n != by)
        bodies = fighters[on].seen(poses[on], BODY)
        for limb, bones in LIMBS.items():
            for i, (p, body) in enumerate(zip(fighters[by].seen(poses[by], bones), bodies)):
                tip = _tip(p)
                front = _surface(tip, _other(body, *place[by]))
                if front and front[0] < tip[2] and p[:, 2].min() < front[1]:
                    deepest = max(deepest, (tip[2] - front[0], f"{by}'s {limb} is {(tip[2] - front[0]) * 100:.0f} cm inside {on} at {i / FPS:.1f} s"))
    if deepest[0] > DEEP:
        bad.append(deepest[1])
    facts.update(apart=round(apart, 3), side=round(side, 3), deepest=round(float(deepest[0]), 3))
    done = {}
    for n in names:
        rots, hips, _ = acts[n]
        # both step back by half; the opponent also steps aside, to its own right when the attacker's left
        aside = 0 if n == first else -side
        done[n] = (rots, fighters[n].shifted(hips, aside, apart / 2), {"frames": len(hips)})
    return done, facts, bad, look


def build(path, out, say=print):
    """Write each fighter's file with one animation for each shot. Returns (files, {shot: failures})."""
    f = load(path)
    out = Path(out)
    files = {n: out / f"{n}{p.suffix.lower()}" for n, p in f["fighters"].items()}
    own = {p.resolve(): p for p in (f["moves"], *f["fighters"].values())}
    for p in files.values():
        _need(p.resolve() not in own, f"--out would overwrite {p}. Use another folder")
    moves = rt.Rig(f["moves"])
    moves.check()
    _need(moves.clips(), f"{moves.path.name} has no animations in it")
    fighters = {n: Fighter(n, p, moves, f["hands"]) for n, p in f["fighters"].items()}
    for line in dict.fromkeys(line for fighter in fighters.values() for line in rt.sources(moves, fighter.rig)):
        say(line)
    made, failed = {n: {} for n in fighters}, {}
    for s in f["shots"]:
        done, facts, bad, look = stage(s, fighters)
        for n in fighters:
            made[n][s["name"]] = done[n]
        say(f"{s['name']}: {facts['apart']:.2f} m apart" + "".join(
            f"; {h['by']}'s {h['with']} meets the {h['on']} at {h['at']:g} s, "
            + ("no contact" if h["gap"] is None else f"gap {h['gap'] * 100:.0f} cm") for h in facts["hits"]))
        for line in bad:
            say(f"FAIL {s['name']}: {line}")
        for line in look:
            say(f"LOOK {s['name']}: {line}")
        if bad:
            failed[s["name"]] = bad
    for n, fighter in fighters.items():
        for clip, c in fighter.known.items():
            for line in rt.looks(c["facts"]):
                say(f"LOOK {n}, {clip}: {line}")
    out.mkdir(parents=True, exist_ok=True)
    for n, fighter in fighters.items():
        rt.write(fighter.rig, made[n], files[n])
    return list(files.values()), failed

"""`retarget`: put another skeleton's animations on a VRM character.

The character's own file is copied byte for byte and the animations are added behind it, so its shape, colours, face and
licence can't change. Limbs copy the direction of the source's limbs. The feet follow the source's feet, scaled to the
character's legs, so a foot that stands still in the source stands still here.
"""
import functools
import json
import math
import re
import struct
from pathlib import Path

import numpy as np

from . import shots

FPS = 30
TYPES = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}

# What other skeletons call each VRM bone, with the side taken off and only letters and digits kept (see _plain)
NAMES = {
    "hips": ("hips", "pelvis", "hip"), "spine": ("spine", "spine01", "spine1", "abdomen"),
    "chest": ("chest", "spine02", "torso"), "upperChest": ("upperchest", "spine03", "spine2"),
    "neck": ("neck", "neck01"), "head": ("head",),
    "Shoulder": ("shoulder", "clavicle", "collar"), "UpperArm": ("upperarm", "arm"),
    "LowerArm": ("lowerarm", "forearm"), "Hand": ("hand", "wrist"),
    "UpperLeg": ("upperleg", "thigh", "upleg"), "LowerLeg": ("lowerleg", "calf", "shin", "leg"),
    "Foot": ("foot", "ankle"), "Toes": ("toes", "toe", "ball", "toebase"),
}
NEEDED = ["hips", "head"] + [s + b for s in ("left", "right") for b in ("UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot")]
ORDER = ["hips", "spine", "chest", "upperChest", "neck", "head"] + [
    s + b for s in ("left", "right") for b in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes")]
STILL = np.array([0, 0, 0, 1.0])
CURL = {"fist": (80, 95, 60), "relaxed": (20, 25, 15), "open": (0, 0, 0)}


class RetargetError(RuntimeError):
    pass


# ---------------------------------------------------------------- rotations: arrays of (..., 4), x y z w as in glTF
def mul(a, b):
    ax, ay, az, aw = np.moveaxis(np.asarray(a, float), -1, 0)
    bx, by, bz, bw = np.moveaxis(np.asarray(b, float), -1, 0)
    return np.stack([aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
                     aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz], -1)


def inv(q):
    return np.asarray(q, float) * [-1, -1, -1, 1]


def turn(q, v):
    q, v = np.asarray(q, float), np.asarray(v, float)
    t = 2 * np.cross(q[..., :3], v)
    return v + q[..., 3:] * t + np.cross(q[..., :3], t)


def unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-9)


def between(a, b):
    """The smallest rotation that turns direction a into direction b."""
    a, b = np.broadcast_arrays(unit(np.asarray(a, float)), unit(np.asarray(b, float)))
    q = np.concatenate([np.cross(a, b), 1 + (a * b).sum(-1, keepdims=True)], -1)
    back = q[..., 3] < 1e-6                                # exactly opposite: any axis across will do
    if back.any():
        side = np.where(np.abs(a[..., :1]) < 0.9, [1.0, 0, 0], [0, 1.0, 0])
        q = np.where(back[..., None], np.concatenate([np.cross(a, side), np.zeros_like(q[..., :1])], -1), q)
    return unit(q)


def about(axis, degrees):
    half = math.radians(degrees) / 2
    return np.append(unit(np.asarray(axis, float)) * math.sin(half), math.cos(half))


def _from_axes(x, y, z):
    m = np.stack([x, y, z], 1)
    w = math.sqrt(max(0, 1 + m[0, 0] + m[1, 1] + m[2, 2])) / 2
    if w > 1e-3:
        return np.array([(m[2, 1] - m[1, 2]) / (4 * w), (m[0, 2] - m[2, 0]) / (4 * w), (m[1, 0] - m[0, 1]) / (4 * w), w])
    return about(y, 180)                                   # y is always up here, so half a turn is a turn about y


# ---------------------------------------------------------------- files
class Rig:
    """The skeleton and the animations of one GLB, VRM or VRMA file."""

    def __init__(self, path):
        self.path = Path(path)
        if not self.path.is_file():
            raise RetargetError(f"no file {self.path}")
        self.raw = self.path.read_bytes()
        try:
            self.g = shots._glb_json(self.path)
        except shots.ShotError as e:
            raise RetargetError(str(e)) from None
        cut = 20 + struct.unpack("<I", self.raw[12:16])[0]
        self.bin = self.raw[cut + 8:cut + 8 + struct.unpack("<I", self.raw[cut:cut + 4])[0]] if len(self.raw) > cut + 8 else b""
        nodes = self.g.get("nodes") or []
        self.parent = [-1] * len(nodes)
        for i, n in enumerate(nodes):
            for c in n.get("children") or []:
                self.parent[c] = i
        self.order, waiting = [], [i for i, p in enumerate(self.parent) if p < 0]
        while waiting:
            i = waiting.pop()
            self.order.append(i)
            waiting += nodes[i].get("children") or []
        self.t = np.array([n.get("translation", (0, 0, 0)) for n in nodes], float).reshape(-1, 3)
        self.r = np.array([n.get("rotation", (0, 0, 0, 1)) for n in nodes], float).reshape(-1, 4)
        self.s = np.array([n.get("scale", (1, 1, 1)) for n in nodes], float).reshape(-1, 3)
        self.bones = self._bones()
        for i in self.bones.values():
            while i >= 0:
                if "matrix" in nodes[i]:
                    raise RetargetError(f"{self.path.name}: bone {nodes[i].get('name')} is stored as a matrix. Export the file again")
                if np.ptp(self.s[i]) > 0.01 * np.abs(self.s[i]).max():
                    raise RetargetError(f"{self.path.name}: bone {nodes[i].get('name')} is stretched. Apply its scale and export again")
                i = self.parent[i]

    def _bones(self):
        """{VRM bone: node index}, from the file's own list, or by the names other tools use."""
        ext = self.g.get("extensions") or {}
        for key in ("VRMC_vrm", "VRMC_vrm_animation"):
            if key in ext:
                return {b: x["node"] for b, x in ext[key]["humanoid"]["humanBones"].items()}
        if "VRM" in ext:
            return {b["bone"]: b["node"] for b in ext["VRM"]["humanoid"]["humanBones"]}
        joints = {j for s in self.g.get("skins") or [] for j in s["joints"]} or set(range(len(self.parent)))
        seen = {}
        for i in sorted(joints):
            seen.setdefault(_plain(self.g["nodes"][i].get("name", "")), i)
        found = {}
        for bone, names in NAMES.items():
            for side in ("left", "right") if bone[0].isupper() else ("",):
                hit = next((seen[(side, n)] for n in names if (side, n) in seen), None)
                if hit is not None:
                    found[side + bone] = hit
        # Mixamo counts Spine, Spine1, Spine2; a rig with only Spine and Spine1 calls its chest Spine1
        if found.get("spine") == found.get("chest"):
            found.pop("chest", None)
        return found

    def check(self):
        lost = [b for b in NEEDED if b not in self.bones]
        if lost:
            names = ", ".join(str(n.get("name")) for n in self.g.get("nodes") or [])
            raise RetargetError(f"{self.path.name}: can't tell which bones are {', '.join(lost)}. It has: {names[:600]}")

    def clips(self):
        return [a.get("name") or f"animation {i}" for i, a in enumerate(self.g.get("animations") or [])]

    def _numbers(self, i):
        a = self.g["accessors"][i]
        v = self.g["bufferViews"][a["bufferView"]] if "bufferView" in a else {}
        few = a.get("sparse")                              # only the entries that aren't zero, usual for faces
        if (not v and not few) or v.get("byteStride") or (a["componentType"] != 5126 and a.get("normalized")):
            raise RetargetError(f"{self.path.name}: its numbers are packed in a way this can't read. Export it again without compression")
        n = TYPES[a["type"]]

        def read(view, kind, count, wide, start):
            kind = {5121: "<u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}[kind]
            return np.frombuffer(self.bin, kind, count * wide, view.get("byteOffset", 0) + start).reshape(-1, wide)

        out = read(v, a["componentType"], a["count"], n, a.get("byteOffset", 0)).astype(float) if v else np.zeros((a["count"], n))
        if few:
            at, new = few["indices"], few["values"]
            views = self.g["bufferViews"]
            out[read(views[at["bufferView"]], at["componentType"], few["count"], 1, at.get("byteOffset", 0))[:, 0]] = \
                read(views[new["bufferView"]], a["componentType"], few["count"], n, new.get("byteOffset", 0))
        return out

    @functools.cached_property
    def skin(self):
        """(node, place in that node's space) of points on the body: each follows the bone that holds it most. Hair and loose
        clothes have bones of their own and are left out. None without a mesh."""
        nodes, where, done = [], [], set()
        try:
            for n in self.g["nodes"]:
                if "skin" not in n or "mesh" not in n:
                    continue
                s = self.g["skins"][n["skin"]]
                back = self._numbers(s["inverseBindMatrices"]).reshape(-1, 4, 4)      # column by column
                for p in self.g["meshes"][n["mesh"]]["primitives"]:
                    a = p["attributes"]
                    if a["POSITION"] in done:
                        continue
                    done.add(a["POSITION"])
                    held = self._numbers(a["WEIGHTS_0"]).argmax(-1)
                    joint = self._numbers(a["JOINTS_0"])[np.arange(len(held)), held].astype(int)
                    v = np.c_[self._numbers(a["POSITION"]), np.ones(len(held))]
                    nodes.append(np.array(s["joints"])[joint])
                    where.append(np.einsum("vr,vrc->vc", v, back[joint])[:, :3])
        except (KeyError, RetargetError):
            return None
        if not nodes:
            return None
        nodes, where = np.concatenate(nodes), np.concatenate(where)
        kept = np.isin(nodes, list(self.bones.values()))
        nodes, where = nodes[kept], where[kept]
        if not len(nodes):
            return None
        few = slice(None, None, max(1, len(nodes) // 12000))
        return nodes[few], where[few]

    def points(self, pose, bones):
        """The points that those bones hold, one array for each frame."""
        rot, pos, size = pose
        nodes, where = self.skin
        mine = np.isin(nodes, [self.bones[b] for b in bones if b in self.bones])
        nodes, where = nodes[mine], where[mine] * size[nodes[mine], None]
        for r, p in zip(rot, pos):
            yield p[nodes] + turn(r[nodes], where)

    def lowest(self, pose, bones):
        """The height of the lowest point that those bones hold, in every frame."""
        return np.array([p[:, 1].min(initial=np.inf) for p in self.points(pose, bones)])

    def world(self, t, r):
        """World rotations and positions (frames, nodes, …) from local ones."""
        rot, pos, size = np.empty_like(r), np.empty_like(t), np.empty(len(self.parent))
        for i in self.order:
            p = self.parent[i]
            if p < 0:
                rot[:, i], pos[:, i], size[i] = r[:, i], t[:, i], self.s[i][0]
            else:
                rot[:, i] = mul(rot[:, p], r[:, i])
                pos[:, i] = pos[:, p] + turn(rot[:, p], t[:, i] * size[p])
                size[i] = size[p] * self.s[i][0]
        return rot, pos, size

    def rest(self):
        rot, pos, size = self.world(self.t[None], self.r[None])
        return rot[0], pos[0], size

    def pose(self, clip):
        """(world rotations, world positions) for every frame of one animation, FPS a second."""
        return self.world(*self.local(clip))[:2]

    def local(self, clip):
        """(translations, rotations) of every bone in its parent's space, for every frame of one animation."""
        a = self.g["animations"][self.clips().index(clip)]
        tracks = []
        for c in a["channels"]:
            node, path, s = c["target"].get("node"), c["target"]["path"], a["samplers"][c["sampler"]]
            if node is not None and path in ("rotation", "translation"):
                tracks.append((node, path, self._numbers(s["input"])[:, 0], self._numbers(s["output"]), s.get("interpolation", "LINEAR")))
        if not tracks:
            raise RetargetError(f"{self.path.name}: animation {clip} moves no bones")
        first, last = min(k[2][0] for k in tracks), max(k[2][-1] for k in tracks)
        times = first + np.arange(max(1, round((last - first) * FPS)) + 1) / FPS
        t, r = np.repeat(self.t[None], len(times), 0), np.repeat(self.r[None], len(times), 0)
        for node, path, keys, values, how in tracks:
            if how == "CUBICSPLINE":
                values = values.reshape(len(keys), 3, -1)[:, 1]    # the keys themselves; tools export them densely
            at = np.clip(times, keys[0], keys[-1])
            i = np.clip(np.searchsorted(keys, at, "right") - 1, 0, max(len(keys) - 2, 0))
            j = np.minimum(i + 1, len(keys) - 1)
            f = np.where(j > i, (at - keys[i]) / np.maximum(keys[j] - keys[i], 1e-9), 0)[:, None]
            if how == "STEP":
                f = np.floor(f + 1e-6)
            a0, b0 = values[i], values[j]
            if path == "rotation":
                b0 = np.where((a0 * b0).sum(-1, keepdims=True) < 0, -b0, b0)
                r[:, node] = unit(a0 + (b0 - a0) * f)
            else:
                t[:, node] = a0 + (b0 - a0) * f
        return t, r


def _plain(name):
    """("left" | "right" | "", bone word) of a bone's name: mixamorig:LeftArm, upperarm.l, upperarm_l, DEF-thigh.L…"""
    n = re.sub(r"^(mixamorig\d*|def|bip0*1|valvebiped|armature)[:_\-. ]*", "", name, flags=re.I)
    side = ""
    m = re.search(r"(?i)[._\- ]([lr])$|^([lr])[._\- ]|(left|right)", n)
    if m:
        side = "left" if next(x for x in m.groups() if x).lower() in ("l", "left") else "right"
        n = n[:m.start()] + n[m.end():]
    return side, re.sub(r"[^a-z0-9]", "", n.lower())


def helpers(rig):
    """VRM 1.0 helper bones that copy others (twist, sleeves). Players work these out live; an animation has to hold them."""
    found = []
    for i, n in enumerate(rig.g["nodes"]):
        c = ((n.get("extensions") or {}).get("VRMC_node_constraint") or {}).get("constraint") or {}
        for kind, x in c.items():
            axis = x.get("rollAxis") or x.get("aimAxis") or "X"
            way = np.array([k == axis[-1] for k in "XYZ"], float) * (-1 if axis.startswith("Negative") else 1)
            found.append((i, kind, x["source"], way, float(x.get("weight", 1))))
    return found


def follow(rig, t, r):
    """Turn the helper bones after the others, in r. Twice, because one can copy another. Returns their nodes."""
    rules = helpers(rig)
    for _ in range(2 if rules else 0):
        for i, kind, source, axis, weight in rules:
            rest, p = rig.r[i], rig.parent[i]
            moved = mul(inv(rig.r[source]), r[:, source])
            if kind == "rotation":
                goal = mul(rest, moved)
            elif kind == "roll":
                here = mul(inv(rest), mul(mul(mul(rig.r[source], moved), inv(rig.r[source])), rest))
                goal = mul(rest, mul(inv(between(np.broadcast_to(axis, t[:, i].shape), turn(here, axis))), here))
            elif kind == "aim":
                rot, pos, _ = rig.world(t, r)
                above = rot[:, p] if p >= 0 else np.broadcast_to(STILL, r[:, i].shape)
                now = turn(mul(above, rest), axis)
                goal = mul(mul(mul(inv(above), between(now, pos[:, source] - pos[:, i])), above), rest)
            else:
                continue
            goal = np.where((goal * rest).sum(-1, keepdims=True) < 0, -goal, goal)
            r[:, i] = unit(rest + (goal - rest) * weight)
    return [rule[0] for rule in rules]


def hanging(rig):
    """{helper bone's name: how far it turns, in the file's world} when `render-shots` lowers the arms of a figure at rest."""
    t, r = rig.t[None], rig.r[None].copy()
    rot, pos, _ = rig.rest()
    for side in ("left", "right"):
        i, j = rig.bones.get(side + "UpperArm"), rig.bones.get(side + "LowerArm")
        if i is None or j is None:
            continue
        now = unit(pos[j] - pos[i])
        flat = now * [1, 0, 1]
        if np.linalg.norm(flat) >= 0.5:                    # the same rule and angle as arms_down in render_shots.py
            by = between(now, unit(flat) * 0.27 + [0, -1, 0])
            r[:, i] = mul(r[:, i], mul(mul(inv(rot[i]), by), rot[i]))
    done = follow(rig, t, r)
    after = rig.world(t, r)[0][0]
    return {rig.g["nodes"][i]["name"]: mul(after[i], inv(rot[i])).tolist() for i in rig.order if i in done and "name" in rig.g["nodes"][i]}


# ---------------------------------------------------------------- moving it over
def _facing(rig, pos):
    """The way a body at rest looks, as a rotation from +Z."""
    left = pos[rig.bones["leftUpperLeg"]] - pos[rig.bones["rightUpperLeg"]]
    left = unit(left * [1, 0, 1])
    return _from_axes(left, np.array([0, 1.0, 0]), np.cross(left, [0, 1.0, 0]))


def _leg(rig, pos, side):
    a, b, c = (pos[rig.bones[side + x]] for x in ("UpperLeg", "LowerLeg", "Foot"))
    return np.linalg.norm(b - a), np.linalg.norm(c - b)


def move(source, target, clip, hands="fist"):
    """One animation of `source` for the bones of `target`: ({node: local rotations}, hip positions, facts)."""
    rot, pos = source.pose(clip)
    rot0, pos0, _ = source.rest()
    own, at0, size = target.rest()
    sb, tb = source.bones, target.bones
    across = mul(_facing(target, at0), inv(_facing(source, pos0)))      # from the source's world to the character's
    leg = np.mean([sum(_leg(target, at0, s)) for s in ("left", "right")])
    scale = leg / np.mean([sum(_leg(source, pos0, s)) for s in ("left", "right")])
    frames = len(rot)

    def carried(bone):                                     # how far a source bone turned from its rest, in our world
        return mul(mul(across, mul(rot[:, sb[bone]], inv(rot0[sb[bone]]))), inv(across))

    def way(bone, child):                                  # where a limb points at rest, both in our world
        return (at0[tb[child]] - at0[tb[bone]], turn(across, pos0[sb[child]] - pos0[sb[bone]]))

    goal, fix = {}, {}
    for side in ("left", "right"):
        for bone, child in (("UpperArm", "LowerArm"), ("LowerArm", "Hand"), ("UpperLeg", "LowerLeg"), ("LowerLeg", "Foot")):
            fix[side + bone] = between(*way(side + bone, side + child))
        fix[side + "Hand"] = fix[side + "LowerArm"]
    for bone in ORDER:
        if bone in sb and bone in tb:
            goal[bone] = mul(mul(carried(bone), fix.get(bone, np.array([0, 0, 0, 1.0]))), own[tb[bone]])

    # the hips and the feet: the source's path from its own rest, scaled to the character's legs
    def path(bone):
        return at0[tb[bone]] + scale * turn(across, pos[:, sb[bone]] - pos0[sb[bone]])

    hips = path("hips")
    local = np.repeat(target.r[None], frames, 0)

    def settle():
        """Local rotations from the world ones asked for, and the pose that gives."""
        world = np.empty_like(local)
        for i in target.order:
            p = target.parent[i]
            above = world[:, p] if p >= 0 else np.array([0, 0, 0, 1.0])
            if i in wanted:
                local[:, i] = unit(mul(inv(above), wanted[i]))
            world[:, i] = mul(above, local[:, i])
        shift = np.repeat(target.t[None], frames, 0)
        h, p = tb["hips"], target.parent[tb["hips"]]
        shift[:, h] = turn(inv(own[p]), hips - at0[p]) / size[p] if p >= 0 else hips
        return shift, *target.world(shift, local)[:2]

    wanted = {tb[b]: q for b, q in goal.items()}
    _, spun, pose = settle()

    # Joints alone put a slim body that lies down in the air, and a thick one in the floor. Where both have a mesh, the
    # torso's lowest point goes from the floor (0) to its height at rest just as the source's does, and each foot's too.
    torso = ("hips", "spine", "chest", "upperChest", "head")
    lift = {"left": 0, "right": 0}
    floor = floats = None
    if target.skin is not None:
        floor = min(target.lowest((own[None], at0[None], size), (s + "Foot", s + "Toes"))[0] for s in ("left", "right"))
        floats = target.lowest((spun, pose, size), torso) - floor
        if source.skin is None:
            hips = hips + np.maximum(-floats, 0)[:, None] * [0, 1, 0]
        else:
            big = source.rest()[2]
            still, there = (rot0[None], pos0[None], big), (rot, pos, big)
            ground = min(source.lowest(still, (s + "Foot", s + "Toes"))[0] for s in ("left", "right"))
            stand = target.lowest((own[None], at0[None], size), torso)[0] - floor
            like = np.maximum(source.lowest(there, torso) - ground, 0) / (source.lowest(still, torso)[0] - ground) * stand
            hips = hips + (like - floats)[:, None] * [0, 1, 0]
            for side in lift:
                foot = (side + "Foot", side + "Toes")
                sole = target.lowest((spun, pose, size), foot) - pose[:, tb[side + "Foot"], 1]
                lift[side] = floor + np.maximum(source.lowest(there, foot) - ground, 0) * scale - sole
        _, spun, pose = settle()

    # a foot stands where the source's stands. Once the body lies down it follows the body instead
    lying = np.clip(1.5 - 2.5 * (pose[:, tb["hips"], 1] - at0[tb["leftFoot"]][1]) / leg, 0, 1)[:, None]

    # a planted foot must be reachable: lower the hips where the leg is too short for it
    feet, drop = {}, np.zeros(frames)
    for side in ("left", "right"):
        up = scale * turn(across, pos[:, sb[side + "Foot"]] - pos[:, sb[side + "UpperLeg"]])
        want = path(side + "Foot") * (1 - lying) + (pose[:, tb[side + "UpperLeg"]] + up) * lying
        if np.ndim(lift[side]):
            want[:, 1] = lift[side]
        feet[side] = want
        reach = 0.97 * sum(_leg(target, at0, side))
        hip = pose[:, tb[side + "UpperLeg"]]
        flat = np.linalg.norm((want - hip) * [1, 0, 1], axis=-1)
        lowest = want[:, 1] + np.sqrt(np.maximum(reach ** 2 - flat ** 2, 0))
        height = (want[:, 1] - at0[tb[side + "Foot"]][1]) / reach
        drop = np.maximum(drop, np.maximum(hip[:, 1] - lowest, 0) * np.clip(1 - height / 0.25, 0, 1))
    hips = hips - _calm(drop)[:, None] * [0, 1, 0]
    _, _, pose = settle()
    short = 0
    ahead = turn(_facing(target, at0), [0, 0, 1.0])

    def bend(a, b, c, want, out):
        """Turn two bones so that the third joint gets to `want` with the middle one towards `out`. Returns the misses."""
        one, two = np.linalg.norm(at0[b] - at0[a]), np.linalg.norm(at0[c] - at0[b])
        root, mid, end = pose[:, a], pose[:, b], pose[:, c]
        line = want - root
        far = np.linalg.norm(line, axis=-1, keepdims=True)
        # the last bit of a stretch comes slowly, or the joint snaps when the limb gets straight
        full, easy = one + two, 0.96 * (one + two)
        d = np.where(far > easy, full - (full - easy) * np.exp(-(np.maximum(far, easy) - easy) / (full - easy)) * 0.9995 - 5e-5 * full, far)
        d = np.maximum(d, abs(one - two) * 1.001 + 1e-6)
        line = unit(line)
        out = unit(out - (out * line).sum(-1, keepdims=True) * line)
        along = (one ** 2 + d ** 2 - two ** 2) / (2 * d)
        new = root + line * along + out * np.sqrt(np.maximum(one ** 2 - along ** 2, 0))
        wanted[a] = mul(between(mid - root, new - root), wanted[a])
        wanted[b] = mul(between(end - mid, root + line * d - new), wanted[b])
        return int((far > d + 0.02 * full).sum())

    for side in ("left", "right"):
        # a knee bends to the front of its own leg. Following where the joint happens to be makes it jump when the leg is straight
        front = turn(carried(side + "UpperLeg"), ahead) + turn(carried(side + "LowerLeg"), ahead)
        short += bend(*(tb[side + x] for x in ("UpperLeg", "LowerLeg", "Foot")), feet[side], front)
    for node, q in _fingers(target, own, at0, hands).items():
        if not any(b in sb and tb.get(b) == node for b in tb):
            local[:, node] = q
    shift, spun, pose = settle()

    if floor is not None:
        # a hand that rests on the floor beside a thick body would go through it beside a slim one
        for side in ("left", "right"):
            a, b, c = (tb[side + x] for x in ("UpperArm", "LowerArm", "Hand"))
            for joint, last in ((b, False), (c, True)):
                under = floor + 0.04 * leg - pose[:, joint, 1]
                if (under > 0).any():
                    up = np.maximum(under, 0)[:, None] * [0, 1, 0]
                    if last:
                        bend(a, b, c, pose[:, c] + up, pose[:, b] - pose[:, a] + 0.02 * leg * up)
                    else:
                        wanted[a] = mul(between(pose[:, b] - pose[:, a], pose[:, b] + up - pose[:, a]), wanted[a])
                    shift, spun, pose = settle()

    if floor is not None:
        floats = target.lowest((spun, pose, size), [*torso, *(s + x for s in ("left", "right") for x in ("UpperLeg", "LowerLeg", "Foot", "Toes"))]) - floor
    rots = {i: local[:, i] for i in {*wanted, *(tb[b] for b in tb if _finger(b))}}
    for q in rots.values():                                # q and -q are the same turn: keep to one side, or players spin
        flip = np.cumprod(np.where((q[1:] * q[:-1]).sum(-1) < 0, -1, 1))
        q[1:] *= flip[:, None]
    return rots, shift[:, tb["hips"]], _facts(source, target, pos, pose, across, scale, short, frames, floats)


def _calm(x, reach=4):
    """The same curve with its corners rounded over a few frames, and never under the original."""
    x = np.lib.stride_tricks.sliding_window_view(np.pad(x, reach, mode="edge"), 2 * reach + 1).max(-1)
    w = np.hanning(2 * reach + 3)[1:-1]
    return np.convolve(np.pad(x, reach, mode="edge"), w / w.sum(), "valid")


def _finger(bone):
    return bool(re.search("Thumb|Index|Middle|Ring|Little", bone))


def _fingers(target, own, at0, hands):
    """Local rotations that close the hand. The source seldom has fingers, and an open hand makes a poor punch."""
    out = {}
    tb = target.bones
    for side in ("left", "right"):
        root = next((tb[side + f + "Proximal"] for f in ("Middle", "Index") if side + f + "Proximal" in tb), None)
        if root is None:
            continue
        along = unit(at0[root] - at0[tb[side + "Hand"]])
        for finger in ("Index", "Middle", "Ring", "Little", "Thumb"):
            thumb = finger == "Thumb"
            parts = [p for p in (("Metacarpal", "Proximal", "Distal") if thumb and side + "ThumbMetacarpal" in tb
                                 else ("Proximal", "Intermediate", "Distal")) if side + finger + p in tb]
            for part, degrees in zip(parts, (0, 10, 25) if thumb and hands == "fist" else (0, 0, 0) if thumb else CURL[hands]):
                node = tb[side + finger + part]
                # in the T-pose the palm looks down, so every finger folds towards the floor
                axis = np.cross(along, [0, -1.0, 0])
                if thumb and part == parts[0]:
                    # the thumb lies across the front of the closed fingers: down, and back towards the little finger
                    out[node] = mul(target.r[node], mul(mul(inv(own[node]), _thumb(target, at0, side, along, parts)), own[node]))
                    continue
                out[node] = mul(target.r[node], mul(mul(inv(own[node]), about(axis, degrees)), own[node]))
    return out


def _thumb(target, at0, side, along, parts):
    tb = target.bones
    tip = unit(at0[tb[side + "Thumb" + parts[-1]]] - at0[tb[side + "Thumb" + parts[0]]])
    out = unit((tip - (tip * along).sum() * along) * [1, 0, 1])           # away from the palm's edge
    return between(tip, unit(0.75 * along - 0.65 * np.array([0, 1.0, 0]) - 0.1 * out))


def _facts(source, target, pos, pose, across, scale, short, frames, floats):
    """What can be measured about the result, so nobody has to take it on trust."""
    sb, tb = source.bones, target.bones
    worst = {}
    for side in ("left", "right"):
        for bone, child in (("UpperArm", "LowerArm"), ("LowerArm", "Hand"), ("UpperLeg", "LowerLeg"), ("LowerLeg", "Foot")):
            a = unit(pose[:, tb[side + child]] - pose[:, tb[side + bone]])
            b = unit(turn(across, pos[:, sb[side + child]] - pos[:, sb[side + bone]]))
            worst[side + bone] = float(np.degrees(np.arccos(np.clip((a * b).sum(-1), -1, 1))).max())
    slide = 0.0
    # a joint that changes speed far more abruptly than in the source jumps: that shows on video and never in a still
    jump, at = 0.0, 0.0
    if frames > 2:
        for bone in ("hips", "head", *(s + b for s in ("left", "right") for b in ("LowerArm", "Hand", "LowerLeg", "Foot"))):
            mine, its = (np.linalg.norm(np.diff(p[:, i], 2, axis=0), axis=-1) for p, i in ((pose, tb[bone]), (pos, sb[bone])))
            its = np.maximum(its, np.maximum(np.append(its[1:], 0), np.append(0, its[:-1]))) * scale
            over = mine - 2 * its
            if over.max() > jump:
                jump, at = float(over.max()), float((over.argmax() + 1) / FPS)
    for side in ("left", "right"):
        f, g = sb[side + "Foot"], tb[side + "Foot"]
        still = np.linalg.norm(np.diff(pos[:, f], axis=0), axis=-1) * scale * FPS < 0.05       # metres a second
        moved = np.linalg.norm(np.diff(pose[:, g], axis=0), axis=-1) * FPS
        slide = max(slide, float(moved[still].max(initial=0)))
    return {"frames": frames, "seconds": round((frames - 1) / FPS, 2), "arms": max(v for k, v in worst.items() if "Arm" in k),
            "legs": max(v for k, v in worst.items() if "Leg" in k), "slide": slide, "jump": jump, "jump_at": at, "low": None if floats is None else float(floats.min()),
            "short": short, "scale": float(scale)}


def terms(target):
    """Lines about whose work the character is. One with new animations is a changed copy of it."""
    lines = []
    ext = target.g.get("extensions") or {}
    if "VRMC_vrm" in ext:
        meta = ext["VRMC_vrm"].get("meta") or {}
        if meta.get("modification", "prohibited") == "prohibited":
            lines.append(f"CHECK {target.path.name}: its licence doesn't allow changed copies. Ask its author before you use the result")
        if meta.get("creditNotation", "required") == "required":
            lines.append(f"CREDIT {target.path.name}: {', '.join(meta.get('authors') or ['its author'])}, {meta.get('name', '')}")
    elif "VRM" in ext:
        meta = ext["VRM"].get("meta") or {}
        if "ND" in str(meta.get("licenseName")) or meta.get("licenseName") == "Redistribution_Prohibited":
            lines.append(f"CHECK {target.path.name}: licence {meta['licenseName']}. Ask its author before you share the result")
    return lines


def sources(moves, target):
    """Lines about whose work this is."""
    return [*terms(target), f"CHECK {moves.path.name}: a file of animations carries no licence record. Ask where it came from"]


def looks(f):
    """What to look at on video, from the measurements of one animation."""
    return [line for wrong, line in (
        (f["jump"] > 0.1, f"a joint jumps {f['jump'] * 100:.0f} cm at {f['jump_at']:.1f} s, more abruptly than in the original"),
        (f["slide"] > 0.1, "a foot that stands still in the original slides here"),
        (f["low"] is not None and f["low"] < -0.05, "part of the body goes under the floor"),
        (f["arms"] > 20, "the arms were lifted off the floor, away from the original pose")) if wrong]


def build(moves, character, out, clips=None, hands="relaxed", say=print):
    """Put animations on a character and say what was measured. Returns the new file."""
    target, out = Rig(character), Path(out)
    moves.check()
    target.check()
    if out.resolve() in (target.path.resolve(), moves.path.resolve()):
        raise RetargetError(f"--out would overwrite {out.name}. Use another name")
    if out.suffix.lower() != target.path.suffix.lower():
        raise RetargetError(f"--out must end in {target.path.suffix}, like the character")
    lost = [c for c in clips or [] if c not in moves.clips()]
    if lost or not moves.clips():
        raise RetargetError(f"{moves.path.name} has no animation called {', '.join(lost) or 'anything'}. It has: {', '.join(moves.clips())}")
    for line in sources(moves, target):
        say(line)
    made = {}
    for name in clips or moves.clips():
        try:
            made[name] = move(moves, target, name, hands)
        except RetargetError as e:
            if clips:
                raise
            say(f"SKIP {e}")
            continue
        f = made[name][2]
        say(f"{name}: {f['seconds']:g} s, arms off by {f['arms']:.0f} degrees, planted feet slide {f['slide'] * 100:.0f} cm/s"
            + ("" if f["low"] is None else f", lowest point {f['low'] * 100:.0f} cm"))
        for line in looks(f):
            say(f"LOOK {name}: {line}")
    if not made:
        raise RetargetError(f"{moves.path.name}: none of its animations move bones")
    out.parent.mkdir(parents=True, exist_ok=True)
    write(target, made, out)
    return out


def write(target, moved, out):
    """The character's file with animations added. Everything it held before stays as it was.
    moved: {name: (rotations, hip positions, facts)}, and a fourth part for the face: {node: weights of its shapes}."""
    taken = set(target.clips()) & set(moved)
    if taken:
        raise RetargetError(f"{target.path.name} already has animations called {', '.join(sorted(taken))}. Start from the original character")
    g = json.loads(json.dumps(target.g))
    data = bytearray(target.bin + b"\0" * (-len(target.bin) % 4))

    def add(x, kind, **more):
        x = np.asarray(x, "<f4")
        g.setdefault("bufferViews", []).append({"buffer": 0, "byteOffset": len(data), "byteLength": x.nbytes})
        data.extend(x.tobytes())
        g.setdefault("accessors", []).append({"bufferView": len(g["bufferViews"]) - 1, "componentType": 5126, "count": len(x), "type": kind, **more})
        return len(g["accessors"]) - 1

    for name, (rots, hips, facts, *faces) in moved.items():
        t, r = (np.repeat(x[None], facts["frames"], 0) for x in (target.t, target.r))
        t[:, target.bones["hips"]] = hips
        for i, q in rots.items():
            r[:, i] = q
        rots = {**rots, **{i: r[:, i] for i in follow(target, t, r)}}       # sleeves and twist bones go along with the arms
        times = np.arange(facts["frames"]) / FPS
        clock = add(times, "SCALAR", min=[0.0], max=[float(np.float32(times[-1]))])
        a = {"name": name, "samplers": [], "channels": []}
        tracks = [(i, "rotation", add(q, "VEC4")) for i, q in sorted(rots.items())]
        tracks.append((target.bones["hips"], "translation", add(hips, "VEC3")))
        tracks += [(i, "weights", add(np.ravel(w), "SCALAR")) for f in faces for i, w in sorted(f.items())]
        for node, path, values in tracks:
            a["channels"].append({"sampler": len(a["samplers"]), "target": {"node": node, "path": path}})
            a["samplers"].append({"input": clock, "output": values, "interpolation": "LINEAR"})
        g.setdefault("animations", []).append(a)
    g.setdefault("buffers", [{}])[0]["byteLength"] = len(data)
    text = json.dumps(g, ensure_ascii=False, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    part = Path(f"{out}.part")
    part.write_bytes(struct.pack("<4sIIII", b"glTF", 2, 28 + len(text) + len(data), len(text), 0x4E4F534A) + text
                     + struct.pack("<II", len(data), 0x004E4942) + bytes(data))
    part.replace(out)

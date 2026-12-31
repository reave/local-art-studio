"""Blender script: render one anime-lit shot. Run by lart_art.shots, once per shot:

    blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P render_shots.py -- JOB.json

JOB.json is one validated shot (see lart_art/shots.py, `job_for`). It writes <out>/f_00001.png ... and shot.json.
The source files are never changed. Rendered with EEVEE, on the graphics card.

The look: every material keeps its own colour, picture and normal map, and gets two hard-edged tones from one key light,
a bright rim, an ink outline (a slightly larger black shell behind the model), distance haze and glow.
"""
import json
import math
import os
import struct
import sys
import time

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import shot_math  # noqa: E402

GEOMETRY = ("MESH", "CURVE", "SURFACE", "FONT", "META")
OUTLINE_GROUP = "lart-outline"
WARM_UP = 1                   # frames left out of the timing: the first one also compiles the shaders


# ---------------------------------------------------------------- loading and placing
def import_model(path):
    """The new objects of a model file."""
    before = set(bpy.data.objects)
    ext = os.path.splitext(path)[1].lower()
    if ext == ".glb" or ext == ".gltf":
        bpy.ops.import_scene.gltf(filepath=path, disable_bone_shape=True)     # its bone balls would count as geometry
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=path)
    else:
        raise RuntimeError(f"cannot read {ext} files")
    return [o for o in bpy.data.objects if o not in before]


def rest_state(path, folder):
    """{object name: how it stands in the file itself}, for an animated GLB. Blender's importer leaves each part where one of
    the animations puts it, so a part that the shot's own clip doesn't move would show a pose from another clip.
    This imports the file once without its animations, notes everything, and removes it again."""
    if not path.lower().endswith((".glb", ".vrm")):
        return {}
    with open(path, "rb") as f:
        data = f.read()
    end = 20 + struct.unpack("<I", data[12:16])[0]
    g = json.loads(data[20:end])
    if not g.pop("animations", None):
        return {}
    text = json.dumps(g).encode()
    text += b" " * (-len(text) % 4)
    plain = os.path.join(folder, "rest.glb")
    with open(plain, "wb") as f:
        f.write(struct.pack("<4sIIII", b"glTF", 2, 20 + len(text) + len(data) - end, len(text), 0x4E4F534A) + text + data[end:])
    kinds = ("objects", "meshes", "armatures", "materials", "images", "collections")
    before = {k: set(getattr(bpy.data, k)) for k in kinds}
    found = {}
    for o in import_model(plain):
        keys = getattr(o.data, "shape_keys", None)
        found[o.name] = (o.matrix_basis.copy(), {b.name: b.matrix_basis.copy() for b in o.pose.bones} if o.pose else {})
        if keys:                                          # by mesh: a face with an animation comes in under another object name
            found["mesh", o.data.name] = {k.name: k.value for k in keys.key_blocks}
    bpy.data.batch_remove([x for k in kinds for x in set(getattr(bpy.data, k)) - before[k]])     # frees the names
    os.remove(plain)
    return found


def to_rest(objects, rest):
    for o in objects:
        if o.name in rest:
            basis, bones = rest[o.name]
            o.matrix_basis = basis
            for name, m in bones.items():
                o.pose.bones[name].matrix_basis = m
        if getattr(o.data, "shape_keys", None):
            for name, v in rest.get(("mesh", o.data.name), {}).items():
                o.data.shape_keys.key_blocks[name].value = v


def world_points(objects):
    """Every vertex of the objects as posed at the current frame, in the world, as an Nx3 array."""
    deps = bpy.context.evaluated_depsgraph_get()
    found = [np.zeros((0, 3))]
    for o in objects:
        if o.type not in GEOMETRY or o.hide_render:
            continue
        ev = o.evaluated_get(deps)
        me = ev.to_mesh()
        if me is not None and len(me.vertices):
            co = np.empty(len(me.vertices) * 3, np.float32)
            me.vertices.foreach_get("co", co)
            m = np.array(ev.matrix_world)
            found.append(co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3])
        ev.to_mesh_clear()
    return np.concatenate(found)


def animated(objects):
    """The animation of the objects and of their shape keys (faces)."""
    for o in objects:
        for owner in (o, getattr(o.data, "shape_keys", None)):
            if owner is not None and owner.animation_data:
                yield owner.animation_data


def clip_names(objects):
    return sorted({t.name for ad in animated(objects) for t in ad.nla_tracks})


def play(objects, clip, start, frames):
    """Loop one of the file's own animation clips from `start` for the whole shot, and silence the others."""
    for ad in animated(objects):
        ad.action = None
        for track in ad.nla_tracks:
            track.is_solo = False
            track.mute = track.name != clip
            for strip in track.strips:
                length = max(strip.frame_end - strip.frame_start, 1.0)
                strip.frame_start = 1 - start
                strip.frame_end = strip.frame_start + length
                strip.repeat = math.ceil((frames + start) / length) + 1
                strip.extrapolation = "HOLD"


def human_bones(objects, names):
    """{human bone name: (armature, pose bone)} from a VRM's own list of which node is which."""
    found = {}
    for arm in (o for o in objects if o.type == "ARMATURE"):
        for human, node in names.items():
            if node in arm.pose.bones:
                found[human] = (arm, arm.pose.bones[node])
    return found


def arms_down(bones):
    """A VRM stands with its arms straight out. Turn the upper arms so they hang beside the body."""
    for side in ("left", "right"):
        if f"{side}UpperArm" not in bones or f"{side}LowerArm" not in bones:
            continue
        arm, upper = bones[f"{side}UpperArm"]
        lower = bones[f"{side}LowerArm"][1]
        world = arm.matrix_world
        now = ((world @ lower.head) - (world @ upper.head)).normalized()
        flat = Vector((now.x, now.y, 0))
        if flat.length < 0.5:                             # already lowered
            continue
        want = (flat.normalized() * 0.27 + Vector((0, 0, -1))).normalized()
        turn = world.to_quaternion().inverted() @ now.rotation_difference(want) @ world.to_quaternion()
        pivot = Matrix.Translation(upper.head)
        upper.matrix = pivot @ turn.to_matrix().to_4x4() @ pivot.inverted() @ upper.matrix
        bpy.context.view_layer.update()


def follow_arms(objects, helpers):
    """Sleeves and twist bones that a VRM ties to the arms. helpers: {bone: its turn in the file's world, x y z w, Y up}."""
    for arm in (o for o in objects if o.type == "ARMATURE"):
        world = arm.matrix_world.to_quaternion()
        for name, (x, y, z, w) in helpers.items():        # parents come first
            bone = arm.pose.bones.get(name)
            if bone is None:
                continue
            turn = world.inverted() @ Quaternion((w, x, -z, y)) @ world
            bone.matrix = Matrix.Translation(bone.head) @ (turn @ bone.bone.matrix_local.to_quaternion()).to_matrix().to_4x4()
            bpy.context.view_layer.update()


def place(model, frames, folder):
    """Import one model, put it where the shot file says, and return {"objects", "subject", "clips"}."""
    rest = rest_state(model["path"], folder)
    objects = import_model(model["path"])
    for o in objects:
        if o.type == "LIGHT":
            o.hide_render = True                          # as in a .blend set: the look brings its own light
    clips = clip_names(objects)
    if model["clip"] and model["clip"] not in clips:
        raise RuntimeError(f"{model['name']} has no animation called '{model['clip']}' "
                           f"(it has: {', '.join(clips[:20]) or 'none'})")
    play(objects, model["clip"], model["clip_start"] * bpy.context.scene.render.fps, frames)
    to_rest(objects, rest)
    bpy.context.scene.frame_set(1)
    bpy.context.view_layer.update()
    bones = human_bones(objects, model["bones"])
    if model["pose"] == "stand" and not model["clip"]:
        arms_down(bones)
        follow_arms(objects, model["helpers"])
    pts = world_points(objects)
    if not len(pts):
        raise RuntimeError(f"{model['name']} has no visible geometry")
    size = float(pts[:, 2].max() - pts[:, 2].min())
    scale = model["height"] / size if model["height"] and size > 0 else model["scale"]
    root = bpy.data.objects.new(f"lart-{model['name']}", None)
    bpy.context.scene.collection.objects.link(root)
    for o in objects:
        if o.parent is None:
            keep = o.matrix_world.copy()
            o.parent = root
            o.matrix_world = keep
    root.matrix_world = (Matrix.Translation(model["at"]) @ Matrix.Rotation(math.radians(model["turn"]), 4, "Z")
                         @ Matrix.Scale(scale, 4))
    bpy.context.view_layer.update()
    pts = world_points(objects)
    lo, hi = pts.min(0), pts.max(0)
    height = float(hi[2] - lo[2]) or 1.0
    middle = [float(lo[0] + hi[0]) / 2, float(lo[1] + hi[1]) / 2]
    face = [*middle, float(lo[2]) + 0.92 * height]
    if "head" in bones:
        arm, head = bones["head"]
        at = arm.matrix_world @ head.head                 # the joint is at the neck: the face is a little above it
        face = [at.x, at.y, at.z + 0.045 * height]
        middle = [at.x, at.y]
    return {"objects": objects, "clips": clips,
            "subject": {"base": [*middle, float(lo[2])], "height": height, "face": face, "middle": ((lo + hi) / 2).tolist(),
                        "size": float(np.linalg.norm(hi - lo)) or 1.0, "facing": model["turn"] - model["front"]}}


# ---------------------------------------------------------------- materials
class Nodes:
    """Short names for building a node tree."""

    def __init__(self, tree):
        self.tree, self.nodes = tree, tree.nodes

    def new(self, kind, **settings):
        n = self.nodes.new(kind)
        for k, v in settings.items():
            setattr(n, k, v)
        return n

    def put(self, value, socket):
        """Link a socket, or set a number or colour."""
        if isinstance(value, bpy.types.NodeSocket):
            self.tree.links.new(value, socket)
        elif value is not None:
            socket.default_value = value
        return socket

    def math(self, op, a, b=None, clamp=False):
        n = self.new("ShaderNodeMath", operation=op, use_clamp=clamp)
        self.put(a, n.inputs[0])
        self.put(b, n.inputs[1])
        return n.outputs[0]

    def step(self, value, lo, hi):
        """0 below lo, 1 above hi, smooth between."""
        n = self.new("ShaderNodeMapRange", interpolation_type="SMOOTHSTEP")
        for v, name in ((value, "Value"), (lo, "From Min"), (hi, "From Max")):
            self.put(v, n.inputs[name])
        return n.outputs["Result"]

    def mix(self, fac, a, b, blend="MIX"):
        n = self.new("ShaderNodeMix", data_type="RGBA", blend_type=blend)
        for v, i in ((fac, 0), (a, 6), (b, 7)):           # the colour sockets of a Mix node
            self.put(v, n.inputs[i])
        return n.outputs[2]

    def dot(self, a, b):
        n = self.new("ShaderNodeVectorMath", operation="DOT_PRODUCT")
        self.put(a, n.inputs[0])
        self.put(b, n.inputs[1])
        return n.outputs["Value"]

    def lit(self, shader):
        """How bright a surface shader comes out, as a number."""
        rgb = self.new("ShaderNodeShaderToRGB")
        self.put(shader, rgb.inputs[0])
        bw = self.new("ShaderNodeRGBToBW")
        self.put(rgb.outputs["Color"], bw.inputs[0])
        return bw.outputs[0]


def source_of(node, name):
    """What feeds an input: the linked socket, else its value (None when the input does not exist)."""
    s = node.inputs[name] if isinstance(name, int) else node.inputs.get(name)
    if s is None:
        return None
    if s.is_linked:
        return s.links[0].from_socket
    v = s.default_value
    return tuple(v) if hasattr(v, "__len__") else v


def read_material(mat):
    """{colour, alpha, normal, metal, glow} of an imported material, as sockets or values."""
    got = {"colour": (0.8, 0.8, 0.8, 1), "alpha": 1.0, "normal": None, "metal": 0.0, "glow": None}
    if not mat.node_tree or not mat.node_tree.nodes:
        got["colour"] = tuple(mat.diffuse_color)
        return got
    by_kind = {}
    for n in mat.node_tree.nodes:
        by_kind.setdefault(n.bl_idname, n)
    main = by_kind.get("ShaderNodeBsdfPrincipled")
    if main:
        got["colour"], got["alpha"] = source_of(main, "Base Color"), source_of(main, "Alpha")
        got["metal"] = source_of(main, "Metallic")
        if main.inputs["Normal"].is_linked:
            got["normal"] = source_of(main, "Normal")
        strength = source_of(main, "Emission Strength")
        if strength != 0:
            glow = source_of(main, "Emission Color")
            if isinstance(glow, bpy.types.NodeSocket) or max(glow[:3]) > 0:
                got["glow"] = (glow, strength)
        return got
    plain = by_kind.get("ShaderNodeEmission") or by_kind.get("ShaderNodeBackground")
    if plain:                                             # an unlit glTF material, the fallback most VRM files carry
        got["colour"] = source_of(plain, "Color")
        for n in mat.node_tree.nodes:                     # the importer also adds a mixer driven by the light path
            fac = source_of(n, 0) if n.bl_idname == "ShaderNodeMixShader" else None
            if isinstance(fac, bpy.types.NodeSocket) and fac.node.bl_idname != "ShaderNodeLightPath":
                got["alpha"] = fac
    return got


def toon(mat, look, character, shade):
    """Rebuild one material's surface as flat tones. `shade` is a VRM's own shadow colour for it, or None."""
    if not mat.node_tree:
        mat.use_nodes = True
    got = read_material(mat)
    n = Nodes(mat.node_tree)
    for old in [x for x in n.nodes if x.bl_idname == "ShaderNodeOutputMaterial"]:
        n.nodes.remove(old)
    diffuse = n.new("ShaderNodeBsdfDiffuse")
    diffuse.inputs["Color"].default_value = (1, 1, 1, 1)
    n.put(got["normal"], diffuse.inputs["Normal"])
    geo = n.new("ShaderNodeNewGeometry")
    normal = got["normal"] or geo.outputs["Normal"]
    level = n.lit(diffuse.outputs[0])
    soft = look["softness"] * (1 if character else 3)     # a character's shadow edge is crisp; stone's is a little softer
    tone = n.step(level, 0.16 - soft, 0.16 + soft)
    high = n.step(level, 0.62 - soft, 0.62 + soft)

    base = got["colour"]
    shadow = [c * s for c, s in zip(look["shadow"], shade or (1, 1, 1))]
    if not character:                                     # carved detail: darken the creases of the set
        ao = n.new("ShaderNodeAmbientOcclusion", samples=8)
        ao.inputs["Distance"].default_value = 0.5
        n.put(got["normal"], ao.inputs["Normal"])
        dark = n.math("ADD", n.math("MULTIPLY", n.step(ao.outputs["AO"], 0.2, 0.95), 0.6), 0.4)
        base = n.mix(1.0, base, n.mix(dark, (0, 0, 0, 1), (1, 1, 1, 1)), "MULTIPLY")
    light = n.mix(tone, (*shadow, 1), (*[c * 0.86 for c in look["key"]], 1))
    light = n.mix(high, light, (*look["key"], 1))
    colour = n.mix(1.0, base, light, "MULTIPLY")

    if got["metal"] != 0:                                 # polished metal: one hard highlight and a bright sky band
        gloss = n.new("ShaderNodeBsdfAnisotropic")
        gloss.inputs["Roughness"].default_value = 0.35
        n.put(got["normal"], gloss.inputs["Normal"])
        shine = n.step(n.lit(gloss.outputs[0]), 0.9, 1.3)
        mirror = n.new("ShaderNodeVectorMath", operation="REFLECT")
        back = n.new("ShaderNodeVectorMath", operation="SCALE")
        n.put(geo.outputs["Incoming"], back.inputs[0])
        back.inputs["Scale"].default_value = -1
        n.put(back.outputs[0], mirror.inputs[0])
        n.put(normal, mirror.inputs[1])
        band = n.dot(mirror.outputs[0], (0, 0, 1))
        band = n.math("MULTIPLY", n.step(band, 0.25, 0.4), n.math("SUBTRACT", 1.0, n.step(band, 0.55, 0.75)))
        extra = n.math("MULTIPLY", n.math("ADD", shine, n.math("MULTIPLY", band, 0.35)), got["metal"], clamp=True)
        colour = n.mix(extra, colour, (*[min(c * 1.25, 4) for c in look["key"]], 1))

    edge = n.new("ShaderNodeLayerWeight")
    edge.inputs["Blend"].default_value = 0.5
    n.put(got["normal"], edge.inputs["Normal"])
    width = look["rim_width"]
    a, e = math.radians(look["sun"][0] + 180), math.radians(20)
    behind = (math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e))
    rim = n.math("MULTIPLY", n.step(edge.outputs["Facing"], 1 - width, 1 - width * 0.6),
                 n.step(n.dot(normal, behind), -0.05, 0.3))
    if not character:                                     # on a floor seen flat, a full rim would be a white sheet
        flat = n.new("ShaderNodeSeparateXYZ")
        n.put(normal, flat.inputs[0])
        rim = n.math("MULTIPLY", rim, n.math("SUBTRACT", 0.3, n.math("MULTIPLY", n.step(flat.outputs[2], 0.7, 0.9), 0.3)))
    colour = n.mix(n.math("MULTIPLY", rim, look["rim_strength"]), colour, (*look["rim"], 1), "ADD")
    if got["glow"]:
        glow, strength = got["glow"]
        glow = glow if isinstance(glow, bpy.types.NodeSocket) else (*glow[:3], 1)
        gain = n.math("MULTIPLY", strength, look["emission"])
        colour = n.mix(1.0, colour, n.mix(1.0, glow, n.mix(gain, (0, 0, 0, 1), (1, 1, 1, 1)), "MULTIPLY"), "ADD")
        for x in n.nodes:                                 # the gain may be above 1
            if x.bl_idname == "ShaderNodeMix":
                x.clamp_factor = False
    finish(mat, n, haze(n, colour, look), got["alpha"])
    return got


def haze(n, colour, look):
    cam = n.new("ShaderNodeCameraData")
    far = n.math("SUBTRACT", 1.0, n.math("EXPONENT", n.math("MULTIPLY", cam.outputs["View Distance"], -look["haze"])))
    return n.mix(far, colour, (*look["haze_colour"], 1))


def finish(mat, n, colour, alpha):
    emit, out = n.new("ShaderNodeEmission"), n.new("ShaderNodeOutputMaterial")
    n.put(colour, emit.inputs["Color"])
    surface = emit.outputs[0]
    if isinstance(alpha, bpy.types.NodeSocket) or alpha < 1:
        clear, mixer = n.new("ShaderNodeBsdfTransparent"), n.new("ShaderNodeMixShader")
        for v, i in ((alpha, 0), (clear.outputs[0], 1), (surface, 2)):
            n.put(v, mixer.inputs[i])
        surface = mixer.outputs[0]
    n.put(surface, out.inputs["Surface"])
    mat.surface_render_method = "DITHERED"


def ink(look):
    """The outline's material: seen from inside only, so just the shell's far side shows, round the model's edge."""
    mat = bpy.data.materials.new("lart-ink")
    mat.use_nodes = True
    mat.node_tree.nodes.clear()
    n = Nodes(mat.node_tree)
    finish(mat, n, haze(n, (*look["ink"], 1), look), n.new("ShaderNodeNewGeometry").outputs["Backfacing"])
    return mat


def add_outline(obj, mat, thickness, wants):
    """Put a copy of a mesh round it, `thickness` metres larger. `wants(material)` says which materials get one."""
    me = obj.data
    if obj.type != "MESH" or not len(me.polygons):
        return
    skip = [not wants(s.material) for s in obj.material_slots]
    if all(skip):
        return
    if any(skip):                                         # keep only the vertices of the materials that want a line
        index = np.empty(len(me.polygons), np.int32)
        me.polygons.foreach_get("material_index", index)
        keep = sorted({v for p, i in zip(me.polygons, index) if not skip[min(i, len(skip) - 1)] for v in p.vertices})
        obj.vertex_groups.new(name=OUTLINE_GROUP).add(keep, 1.0, "REPLACE")
    shell = obj.copy()                                    # shares the mesh, so shape keys move both
    shell.name = f"{obj.name}-outline"
    shell.animation_data_clear()
    for c in obj.users_collection:
        c.objects.link(shell)
    shell.parent, shell.parent_type, shell.matrix_parent_inverse = obj, "OBJECT", Matrix()
    shell.matrix_basis = Matrix()
    shell.visible_shadow = False
    for slot in shell.material_slots:
        slot.link = "OBJECT"
        slot.material = mat
    if any(skip):
        shell.modifiers.new("lart-only", "MASK").vertex_group = OUTLINE_GROUP
    scale = max(abs(s) for s in obj.matrix_world.to_scale()) or 1.0
    weld = shell.modifiers.new("lart-weld", "WELD")       # a glTF mesh is cut at hard edges and seams: close the gaps
    weld.merge_threshold = thickness / scale / 20
    grow = shell.modifiers.new("lart-grow", "DISPLACE")
    grow.strength, grow.mid_level = thickness / scale, 0.0


# ---------------------------------------------------------------- light, sky, air, finish
def add_light(look):
    sun = bpy.data.lights.new("lart-key", "SUN")
    sun.energy, sun.angle = math.pi, math.radians(0.5)    # a white surface square to the light comes out at 1.0
    obj = bpy.data.objects.new("lart-key", sun)
    a, e = math.radians(look["sun"][0]), math.radians(look["sun"][1])
    towards = Vector((math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e)))
    obj.rotation_euler = towards.to_track_quat("Z", "Y").to_euler()
    bpy.context.scene.collection.objects.link(obj)


def add_sky(look):
    """A gradient the camera sees, that lights nothing: the tones must come from the key light alone."""
    world = bpy.context.scene.world = bpy.data.worlds.new("lart-sky")
    world.use_nodes = True
    world.node_tree.nodes.clear()
    n = Nodes(world.node_tree)
    axis = n.new("ShaderNodeSeparateXYZ")
    n.put(n.new("ShaderNodeTexCoord").outputs["Generated"], axis.inputs[0])
    colour = n.mix(n.step(axis.outputs[2], -0.05, 0.6), (*look["horizon"], 1), (*look["sky"], 1))
    path, back, out = n.new("ShaderNodeLightPath"), n.new("ShaderNodeBackground"), n.new("ShaderNodeOutputWorld")
    n.put(colour, back.inputs["Color"])
    n.put(path.outputs["Is Camera Ray"], back.inputs["Strength"])
    n.put(back.outputs[0], out.inputs["Surface"])


# kind: (how many, size in m, width : height, velocity in m/s, sway in m, colour or None for the rim colour, brightness)
AIR = {"motes": (260, 0.006, 1, (0.03, 0.02, 0.02), 0.10, None, 2.5),
       "embers": (220, 0.007, 1.6, (0.15, 0.05, 0.55), 0.18, (1.0, 0.32, 0.06), 7.0),
       "snow": (900, 0.011, 1, (0.15, 0.05, -0.7), 0.15, (0.9, 0.95, 1.0), 1.2),
       "rain": (1500, 0.0035, 60, (0.5, 0.0, -8.5), 0.0, None, 0.55)}


class Air:
    """Small bright specks that drift through a box round the subject and wrap at its sides."""

    def __init__(self, kind, amount, subject, look, seed):
        many, size, tall, speed, self.sway, colour, bright = AIR[kind]
        rng = np.random.default_rng(seed)
        many = max(1, int(many * amount))
        h = subject["height"]
        self.lo = np.array([subject["base"][0] - 2.5 * h, subject["base"][1] - 2.5 * h, subject["base"][2]])
        self.span = np.array([5 * h, 5 * h, 2.6 * h])
        self.start, self.phase = rng.random((many, 3)) * self.span, rng.random((many, 3)) * 6.283
        self.speed = np.array(speed) * rng.uniform(0.6, 1.3, (many, 1))
        lean = np.array(speed) / np.linalg.norm(speed)
        shape = np.array([(1, 0, 0), (0, 1, 0), (-1, 0, 0), (0, -1, 0)], float)
        ends = np.array([(0, 0, 1), (0, 0, -1)], float) if tall == 1 else np.array([lean, -lean]) * tall
        self.shape = np.concatenate([shape, ends]) * size * h / 1.7
        self.sizes = rng.uniform(0.5, 1.3, (many, 1, 1))
        faces = [(0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4), (1, 0, 5), (2, 1, 5), (3, 2, 5), (0, 3, 5)]
        self.mesh = bpy.data.meshes.new("lart-air")
        self.mesh.from_pydata(np.zeros((many * 6, 3)).tolist(), [],
                              [tuple(6 * i + v for v in f) for i in range(many) for f in faces])
        mat = bpy.data.materials.new("lart-air")
        mat.use_nodes = True
        mat.node_tree.nodes.clear()
        n = Nodes(mat.node_tree)
        near = n.new("ShaderNodeCameraData").outputs["View Distance"]     # a drop right at the lens would fill the picture
        finish(mat, n, (*[c * bright for c in colour or look["rim"]], 1), n.step(near, 0.5 * h, 0.9 * h))
        self.mesh.materials.append(mat)
        obj = bpy.data.objects.new("lart-air", self.mesh)
        obj.visible_shadow = False
        bpy.context.scene.collection.objects.link(obj)

    def at(self, seconds):
        p = (self.start + self.speed * seconds) % self.span + self.lo
        p = p + np.sin(self.phase + seconds * (0.7 + self.phase / 6.283)) * self.sway
        self.mesh.vertices.foreach_set("co", (p[:, None] + self.shape * self.sizes).astype(np.float32).ravel())
        self.mesh.update()


def add_finish(scene, look, height):
    """Glow and a darkened border, in the compositor."""
    tree = bpy.data.node_groups.new("lart-finish", "CompositorNodeTree")
    tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    n = Nodes(tree)
    image = n.new("CompositorNodeRLayers").outputs["Image"]
    if look["glow"] > 0:
        glare = n.new("CompositorNodeGlare")
        glare.inputs["Type"].default_value = "Bloom"
        for name, v in (("Threshold", 0.85), ("Smoothness", 0.4), ("Strength", look["glow"]), ("Size", 0.6)):
            glare.inputs[name].default_value = v
        n.put(image, glare.inputs["Image"])
        image = glare.outputs["Image"]
    n.put(image, n.new("NodeGroupOutput").inputs[0])
    scene.compositing_node_group = tree
    scene.render.use_compositing = True


def setup_render(scene, job):
    r = scene.render
    r.engine = "BLENDER_EEVEE"
    r.resolution_x, r.resolution_y, r.resolution_percentage = *job["size"], 100
    r.pixel_aspect_x = r.pixel_aspect_y = 1.0
    r.use_border = r.use_sequencer = r.use_stamp = r.use_multiview = r.use_motion_blur = False
    r.film_transparent = False
    r.use_file_extension = False
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode, r.image_settings.color_depth = "RGB", "8"
    r.image_settings.compression = 15
    scene.eevee.taa_render_samples = job["samples"]
    scene.eevee.use_raytracing = False
    scene.eevee.use_shadows = True
    view = scene.view_settings
    view.view_transform, view.look = "Standard", "None"   # AgX would wash out the flat colours
    view.exposure, view.gamma = job["look"]["exposure"], 1.0


def aim(cam, where, at, dutch):
    back = (Vector(where) - Vector(at)).normalized()
    cam.matrix_world = (Matrix.Translation(where) @ back.to_track_quat("Z", "Y").to_matrix().to_4x4()
                        @ Matrix.Rotation(math.radians(dutch), 4, "Z"))


def in_view(cam, points, size):
    """How much of a model is inside the picture: the share of its vertices, and the width and height of the picture that
    they span. It does not know when something else stands in front."""
    m = np.array(cam.matrix_world.inverted())
    p = points @ m[:3, :3].T + m[:3, 3]
    p = p[p[:, 2] < -cam.data.clip_start]
    zoom = 2 * cam.data.lens / shot_math.SENSOR
    x, y = p[:, 0] / -p[:, 2] * zoom * size[1] / size[0], p[:, 1] / -p[:, 2] * zoom
    inside = (np.abs(x) <= 1) & (np.abs(y) <= 1)
    if not inside.any() or np.ptp(x[inside]) + np.ptp(y[inside]) < 2e-3:     # a model hidden by its scale is a point
        return {"share": 0.0, "width": 0.0, "height": 0.0}
    return {"share": round(float(inside.sum() / len(points)), 4), "width": round(float(np.ptp(x[inside])) / 2, 4),
            "height": round(float(np.ptp(y[inside])) / 2, 4)}


# ---------------------------------------------------------------- the shot
def main():
    if bpy.app.version < (5, 0, 0):
        raise RuntimeError(f"Blender 5.0 or newer is needed; this is {bpy.app.version_string}")
    with open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8") as f:
        job = json.load(f)
    look, cam_job = job["look"], job["camera"]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if job["blend"]:
        bpy.ops.wm.open_mainfile(filepath=job["blend"], load_ui=False, use_scripts=False)
    scene = bpy.context.scene
    own = list(scene.objects)
    for o in own:
        if o.type == "LIGHT":
            o.hide_render = True                          # the look brings its own light
    scene.render.fps, scene.render.fps_base = job["fps"], 1.0
    scene.frame_start, scene.frame_end = 1, job["frames"]

    placed, kinds, clips = {}, [(own, False, {})], {}
    for m in job["models"]:
        got = place(m, job["frames"], job["out"])
        placed[m["name"]], clips[m["name"]] = got["subject"], got["clips"]
        kinds.append((got["objects"], not m["set"], m["materials"]))
    wanted = cam_job["subject"]
    if isinstance(wanted, list):
        subject = shot_math.together([placed[n] for n in wanted])
    else:
        subject = placed.get(wanted) or placed[job["models"][0]["name"]] if placed else None
    if subject is None:
        pts = world_points(own)
        if not len(pts):
            raise RuntimeError("the scene has no visible geometry")
        lo, hi = pts.min(0).tolist(), pts.max(0).tolist()
        mid = [(a + b) / 2 for a, b in zip(lo, hi)]
        tall = hi[2] - lo[2] or 1.0
        subject = {"base": [mid[0], mid[1], lo[2]], "height": tall, "face": mid, "facing": 0.0, "middle": mid,
                   "size": math.dist(lo, hi) or 1.0}

    setup_render(scene, job)
    path = [shot_math.camera(cam_job, subject, i / max(job["frames"] - 1, 1)) for i in range(job["frames"])]
    pixel = path[len(path) // 2][2] / job["size"][1]      # metres per pixel at the subject, halfway through
    line = ink(look)
    done = {}
    for objects, character, vrm in kinds:
        px = look["outline"] * (1.0 if character else 0.6) * job["size"][1] / 1080
        for o in objects:
            for slot in getattr(o, "material_slots", ()):
                if slot.material is None:
                    slot.material = bpy.data.materials.new("lart-plain")
                mat = slot.material
                if mat.name not in done:
                    says = vrm.get(mat.name) or vrm.get(mat.name.rsplit(".", 1)[0]) or {}
                    alpha = toon(mat, look, character, says.get("shade"))["alpha"]
                    solid = not isinstance(alpha, bpy.types.NodeSocket) and alpha >= 1
                    done[mat.name] = says.get("outline", solid)
            if o.type == "MESH" and not len(o.material_slots):
                mat = bpy.data.materials.get("lart-plain") or bpy.data.materials.new("lart-plain")
                if mat.name not in done:
                    toon(mat, look, character, None)
                    done[mat.name] = True
                o.data.materials.append(mat)
            if px > 0 and not o.hide_render:
                add_outline(o, line, px * pixel, lambda m: done[m.name])
    add_light(look)
    add_sky(look)
    air = [Air(kind, amount, subject, look, i) for i, (kind, amount) in enumerate(sorted(job["air"].items()))]
    add_finish(scene, look, job["size"][1])

    data = bpy.data.cameras.new("lart-camera")
    data.sensor_fit, data.sensor_height, data.lens = "VERTICAL", shot_math.SENSOR, cam_job["lens"]
    data.clip_start, data.clip_end = 0.02, 5000
    data.dof.use_dof = cam_job["fstop"] > 0
    data.dof.aperture_fstop = cam_job["fstop"] or 2.8
    cam = bpy.data.objects.new("lart-camera", data)
    cam.rotation_mode = "QUATERNION"
    scene.collection.objects.link(cam)
    scene.camera = cam

    def pose(i):
        scene.frame_set(i + 1)
        where, at, _ = path[i]
        aim(cam, where, at, cam_job["dutch"])
        data.dof.focus_distance = max(math.dist(where, subject["face"] if not cam_job.get("from") else at), 0.05)
        for a in air:
            a.at(i / job["fps"])

    if job["save_blend"]:
        for i in range(job["frames"]):
            pose(i)
            for name in ("location", "rotation_quaternion"):
                cam.keyframe_insert(name, frame=i + 1)
            data.dof.keyframe_insert("focus_distance", frame=i + 1)
        bpy.ops.file.pack_all()
        bpy.ops.wm.save_as_mainfile(filepath=job["save_blend"], copy=True)
        cam.animation_data_clear()
        data.animation_data_clear()

    began, spent = time.time(), 0.0
    seen = {m["name"]: [] for m in job["models"]}
    for count, i in enumerate(job["render"]):
        pose(i)
        if job.get("measure"):
            bpy.context.view_layer.update()
            for m, (objects, _, _) in zip(job["models"], kinds[1:]):
                seen[m["name"]].append(in_view(cam, world_points(objects), job["size"]))
        scene.render.filepath = os.path.join(job["out"], f"f_{i + 1:05d}.png")
        t = time.time()
        bpy.ops.render.render(write_still=True)
        if count >= WARM_UP:
            spent += time.time() - t
        if count == WARM_UP + 1:                          # two timed frames: enough to know if the rest will fit
            need = (time.time() - began) + spent / 2 * (len(job["render"]) - count - 1)
            if need > job["seconds_left"]:
                raise RuntimeError(f"this shot needs about {need / 60:.0f} more minutes, over the time limit "
                                   f"({job['seconds_left'] / 60:.0f} left). Raise --max-minutes, or lower --size or --samples")
            print(f"shot {job['name']}: about {need / 60:.1f} minutes", flush=True)
    with open(os.path.join(job["out"], "shot.json"), "w", encoding="utf-8") as f:
        json.dump({"blender": bpy.app.version_string, "clips": clips, "subjects": placed, "in_view": seen,
                   "seconds_per_frame": round(spent / max(len(job["render"]) - WARM_UP, 1), 3)}, f)


try:
    main()
except Exception as e:      # one readable line for the caller, and a non-zero exit
    print(f"render_shots failed: {e}", file=sys.stderr)
    sys.exit(1)

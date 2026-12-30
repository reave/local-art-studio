"""Blender script: run a modelling script in an empty scene and save each of its collections as one GLB. Run by
`comfy build-model`:

    blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P build_model.py -- SCRIPT.py OUT_DIR

The script gets these names besides everything in bpy: `material`, `clip` and `model` (see their own help lines below).
It writes OUT_DIR/<collection>.glb and OUT_DIR/build.json. The clips of all objects of one model get the same length.
"""
import json
import math
import os
import sys
import traceback

import bpy
from mathutils import Vector

FPS = 24
_spins = []                  # what comes back to about the same heading by a whole turn
_clips = {}                  # clip name: {object: [(seconds, {channel: value})]}


def model(name):
    """The collection saved as <name>.glb. Every object must be in one: model("frigate").objects.link(obj)."""
    got = bpy.data.collections.get(name) or bpy.data.collections.new(name)
    if name not in bpy.context.scene.collection.children:
        bpy.context.scene.collection.children.link(got)
    return got


def material(name, colour, metal=0.0, glow=0.0):
    """A plain material. colour: 3 numbers 0..1, linear light. glow: how strongly it shines in that colour (0 = no)."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*colour, 1)
    b.inputs["Metallic"].default_value = metal
    if glow:
        b.inputs["Emission Color"].default_value = (*colour, 1)
        b.inputs["Emission Strength"].default_value = glow
    return m


def clip(name, obj, keys):
    """An animation: clip("01-attack", ship, [(0, {"location": (0,0,0)}), (4, {"location": (0,-80,0)})]). Times are
    seconds, steady between keys. Channels: location, rotation (degrees, XYZ) and scale (a number or three)."""
    if not keys or sorted(k[0] for k in keys) != [k[0] for k in keys]:
        raise ValueError(f"clip {name}, {obj.name}: give the keys in order of time")
    _clips.setdefault(name, {}).setdefault(obj, []).extend(keys)


def bake():
    """Turn the recorded clips into NLA tracks. Every object holds its last key until the longest one ends: a clip repeats,
    and parts of different lengths would drift apart."""
    rests = {o: (o.location.copy(), o.rotation_euler.copy(), o.scale.copy())      # before any track can move them
             for objects in _clips.values() for o in objects if setattr(o, "rotation_mode", "XYZ") is None}
    for name, objects in _clips.items():
        end = max(k[0] for keys in objects.values() for k in keys)
        for obj, keys in objects.items():
            obj.location, obj.rotation_euler, obj.scale = rests[obj]
            keys = sorted(keys, key=lambda k: k[0])
            last = {c: v for _, ch in keys for c, v in ch.items()}
            first = {"location": rests[obj][0], "rotation": [math.degrees(a) for a in rests[obj][1]], "scale": tuple(rests[obj][2])}
            last = {**first, **last}                      # every channel, or the exporter fills in one from another clip
            given, turned = set(), first["rotation"]
            for t, ch in keys:
                if "rotation" in ch:
                    turns = [abs(a - b) for a, b in zip(ch["rotation"], turned)]
                    if "rotation" in given and any(a > 180 and min(a % 360, -a % 360) < 45 for a in turns):
                        _spins.append(f"{obj.name} makes a whole turn before second {t:g} of {name}")
                    turned = ch["rotation"]
                    given.add("rotation")
            given.clear()
            for _, ch in keys:
                for c, v in ch.items():
                    if c not in given:
                        given.add(c)
                        first[c] = v
            obj.animation_data_create().action = None
            for t, channels in [(0, first), *keys, (end, last)]:
                for c, v in channels.items():
                    if c == "location":
                        obj.location = v
                    elif c == "rotation":
                        obj.rotation_euler = [math.radians(a) for a in v]
                    elif c == "scale":
                        obj.scale = (v, v, v) if isinstance(v, (int, float)) else v
                    else:
                        raise ValueError(f"clip {name}: no channel called {c}")
                    obj.keyframe_insert("rotation_euler" if c == "rotation" else c, frame=t * FPS)
            ad = obj.animation_data
            act = ad.action
            act.name = f"{name}-{obj.name}"
            for layer in act.layers:
                for strip in layer.strips:
                    for bag in strip.channelbags:
                        for curve in bag.fcurves:
                            for k in curve.keyframe_points:
                                k.interpolation = "LINEAR"
            track = ad.nla_tracks.new()
            track.name = name
            slot = ad.action_slot
            ad.action = None
            strip = track.strips.new(name, 1, act)
            if strip.action_slot is None:
                strip.action_slot = slot
    for obj, rest in rests.items():
        obj.animation_data.use_nla = False                # save the model at rest; the exporter switches the tracks on itself
        obj.location, obj.rotation_euler, obj.scale = rest
    bpy.context.view_layer.update()


def save(out):
    done, scene = {}, bpy.context.scene
    loose = [o.name for o in scene.collection.objects if o.type not in ("CAMERA", "LIGHT")]
    if loose:
        raise RuntimeError(f"not in any model: {', '.join(loose[:10])}. Put each object in a collection: model(\"name\")")
    if not scene.collection.children:
        raise RuntimeError("the script made no model. Put its objects in model(\"name\")")
    scene.render.fps = FPS
    for c in scene.collection.children:
        deps = bpy.context.evaluated_depsgraph_get()
        lo, hi, tris = Vector((math.inf,) * 3), Vector((-math.inf,) * 3), 0
        for o in c.all_objects:
            if o.type not in ("MESH", "CURVE", "SURFACE", "FONT", "META"):
                continue
            ev = o.evaluated_get(deps)
            me = ev.to_mesh()
            me.calc_loop_triangles()
            tris += len(me.loop_triangles)
            for v in me.vertices:
                p = ev.matrix_world @ v.co
                lo, hi = Vector(map(min, lo, p)), Vector(map(max, hi, p))
            ev.to_mesh_clear()
        if not tris:
            raise RuntimeError(f"{c.name} has no geometry")
        for o in scene.objects:
            o.select_set(False)
        for o in c.all_objects:
            o.select_set(True)
        path = os.path.join(out, f"{c.name}.glb")
        bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", use_selection=True, export_apply=True,
                                  export_animations=True, export_animation_mode="NLA_TRACKS",
                                  export_optimize_animation_keep_anim_object=True)   # else a value held still is lost
        done[c.name] = {"size": [round(x, 3) for x in hi - lo], "triangles": tris,
                        "clips": sorted(n for n, obs in _clips.items() if any(o.name in c.all_objects for o in obs))}
    with open(os.path.join(out, "build.json"), "w", encoding="utf-8") as f:
        json.dump({"models": done, "spins": _spins}, f, indent=2)


try:
    script, out = sys.argv[sys.argv.index("--") + 1:][:2]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    with open(script, encoding="utf-8") as f:
        code = compile(f.read(), script, "exec")
    exec(code, {"__name__": "__main__", "__file__": script, "bpy": bpy, "model": model, "material": material, "clip": clip,
                "FPS": FPS})
    bake()
    save(out)
except Exception as e:      # the line in the user's script, and one readable line for the caller
    at = [f"line {f.lineno}" for f in traceback.extract_tb(e.__traceback__) if f.filename == sys.argv[-2]]
    if isinstance(e, SyntaxError):
        at = [f"line {e.lineno}"]
    print(f"build_model failed: {' '.join(at[-1:])} {type(e).__name__}: {e}", file=sys.stderr)
    sys.stderr.flush()
    sys.exit(1)

"""Blender script: render the guide passes of a 3D model. Run by lart_art.passes:

    blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P render_guides.py -- JOB.json

JOB.json: {"source", "out", "views", "size": [W, H], "objects": [names], "rotate": [X, Y, Z] in degrees}. For each view
it writes <view>_depth.png (near = white, far = dark grey, clear outside the model) and <view>_normal.png (the normal
seen from the camera, x*0.5+0.5), then scene.json with the measurements. The model is never changed: --rotate turns
the cameras the other way. Cycles on the CPU with plain emission materials, so there is no GPU use and no lighting.

Directions after the rotation: +X is the front of the model, Z is up. side looks along +Y, front looks at the +X end.
"""
import json
import math
import os
import sys

import bpy
import numpy as np
from mathutils import Euler, Matrix, Vector

GEOMETRY = ("MESH", "CURVE", "SURFACE", "FONT", "META")
MARGIN = 1.12                 # empty border round the model, so its outline never touches the frame
FAR_VALUE = 0.1               # the depth value of the farthest point: dark, but not the background's black
SAMPLES = 16                  # only smooths edges: the materials have no noise
LENS, SENSOR = 50.0, 36.0     # the three-quarter view's perspective camera, in mm
# view: (direction from the model towards the camera, the image's up direction)
VIEWS = {
    "side": ((0, -1, 0), (0, 0, 1)),
    "front": ((1, 0, 0), (0, 0, 1)),
    "rear": ((-1, 0, 0), (0, 0, 1)),
    "top": ((0, 0, 1), (0, 1, 0)),
    "threequarter": ((1, -1, 0.65), (0, 0, 1)),
}


def load(source):
    ext = os.path.splitext(source)[1].lower()
    if ext == ".blend":
        bpy.ops.wm.open_mainfile(filepath=source, load_ui=False, use_scripts=False)
        return
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=source)
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=source)
    else:
        raise RuntimeError(f"cannot read {ext} files")


def in_shown_collections(scene, layer):
    """The objects that are in at least one collection the render shows."""
    found, todo = set(), [scene.collection]
    while todo:
        c = todo.pop()
        if not c.hide_render:
            found.update(c.objects)
            todo.extend(c.children)
    return found & set(layer.objects)       # a collection switched off for the view layer is not in layer.objects


def choose(scene, layer, names):
    """The objects to render: all visible geometry, or the named objects and everything parented to them."""
    shown = in_shown_collections(scene, layer)
    geometry = [o for o in scene.objects if o.type in GEOMETRY and o in shown]
    if not names:
        return [o for o in geometry if not o.hide_render]
    missing = [n for n in names if n not in scene.objects]
    if missing:
        have = ", ".join(sorted(o.name for o in geometry)[:20]) or "none"
        raise RuntimeError(f"no object named {', '.join(missing)} (the model has: {have})")
    wanted = {scene.objects[n] for n in names}
    for n in names:
        wanted.update(scene.objects[n].children_recursive)
    return [o for o in geometry if o in wanted]


def world_points(obj, depsgraph, turn):
    """The object's vertices (modifiers applied) in the turned world, as an Nx3 array."""
    ev = obj.evaluated_get(depsgraph)
    me = ev.to_mesh()
    try:
        if me is None or not len(me.vertices):
            return np.zeros((0, 3))
        co = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get("co", co)
    finally:
        ev.to_mesh_clear()
    m = np.array(turn @ ev.matrix_world, np.float64)
    return co.reshape(-1, 3).astype(np.float64) @ m[:3, :3].T + m[:3, 3]


def axes(view):
    """The camera's right, up and back (towards the camera) directions in the turned world."""
    back = Vector(VIEWS[view][0]).normalized()
    right = Vector(VIEWS[view][1]).cross(back).normalized()
    return right, back.cross(right).normalized(), back


def place_camera(scene, view, pts, size, unturn):
    """Frame every point. Returns (metres per pixel or None, nearest and farthest depth, the camera's world axes)."""
    right, up, back = axes(view)
    basis = np.array([right, up, back])
    local = pts @ basis.T
    lo, hi = local.min(0), local.max(0)
    mid = (lo + hi) / 2
    w, h = size
    longest = max(w, h)
    cam = bpy.data.cameras.new("guide-cam")
    cam.sensor_fit = "HORIZONTAL" if w >= h else "VERTICAL"
    rel = local - mid
    if view == "threequarter":
        cam.type, cam.lens = "PERSP", LENS
        cam.sensor_width = cam.sensor_height = SENSOR
        half = SENSOR / 2 / LENS / MARGIN
        dist = max((rel[:, 2] + np.abs(rel[:, 0]) / (half * w / longest)).max(),
                   (rel[:, 2] + np.abs(rel[:, 1]) / (half * h / longest)).max())
        mpp = None
    else:
        cam.type = "ORTHO"
        mpp = max((hi[0] - lo[0]) / w, (hi[1] - lo[1]) / h, 1e-9) * MARGIN
        cam.ortho_scale = mpp * longest
        dist = rel[:, 2].max() + max(hi - lo) + 1e-3
    near, far = dist - rel[:, 2].max(), dist - rel[:, 2].min()
    cam.clip_start, cam.clip_end = near * 0.5, far * 2
    where = right * mid[0] + up * mid[1] + back * (mid[2] + dist)
    obj = bpy.data.objects.new("guide-cam", cam)
    basis_cols = Matrix((right, up, back)).transposed()
    obj.matrix_world = unturn @ (Matrix.Translation(where) @ basis_cols.to_4x4())
    scene.collection.objects.link(obj)
    scene.camera = obj
    world = obj.matrix_world
    return mpp, near, far, [world.col[i].to_3d() for i in range(3)], world.translation.copy()


def _material(name, build):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    nodes.clear()
    emit, out = nodes.new("ShaderNodeEmission"), nodes.new("ShaderNodeOutputMaterial")
    links.new(emit.outputs[0], out.inputs["Surface"])
    build(nodes, links, emit.inputs["Color"])
    return mat


def _dot(nodes, links, socket, vector):
    n = nodes.new("ShaderNodeVectorMath")
    n.operation = "DOT_PRODUCT"
    links.new(socket, n.inputs[0])
    n.inputs[1].default_value = vector
    return n.outputs["Value"]


def depth_material(cam_axes, cam_pos, near, far):
    back = cam_axes[2]

    def build(nodes, links, colour):
        geo = nodes.new("ShaderNodeNewGeometry")
        toward = _dot(nodes, links, geo.outputs["Position"], back)      # depth = camera's own value minus this
        ramp = nodes.new("ShaderNodeMapRange")
        links.new(toward, ramp.inputs["Value"])
        base = cam_pos.dot(back)
        ramp.inputs["From Min"].default_value = base - far
        ramp.inputs["From Max"].default_value = base - near if far - near > 1e-9 else base - near + 1e-6
        ramp.inputs["To Min"].default_value = FAR_VALUE
        ramp.inputs["To Max"].default_value = 1.0
        links.new(ramp.outputs["Result"], colour)

    return _material("guide-depth", build)


def normal_material(cam_axes):
    def build(nodes, links, colour):
        geo, join = nodes.new("ShaderNodeNewGeometry"), nodes.new("ShaderNodeCombineXYZ")
        for i in range(3):
            half = nodes.new("ShaderNodeMath")
            half.operation = "MULTIPLY_ADD"
            links.new(_dot(nodes, links, geo.outputs["Normal"], cam_axes[i]), half.inputs[0])
            half.inputs[1].default_value = half.inputs[2].default_value = 0.5
            links.new(half.outputs[0], join.inputs[i])
        links.new(join.outputs[0], colour)

    return _material("guide-normal", build)


def setup_render(scene, size):
    r = scene.render
    r.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = SAMPLES
    scene.cycles.use_denoising = False
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.max_bounces = 0
    r.resolution_x, r.resolution_y, r.resolution_percentage = size[0], size[1], 100
    r.pixel_aspect_x = r.pixel_aspect_y = 1.0
    r.use_border = r.use_compositing = r.use_sequencer = r.use_stamp = False
    r.use_motion_blur = r.use_multiview = False
    r.film_transparent = True
    r.use_file_extension = False
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode, r.image_settings.color_depth = "RGBA", "8"
    r.image_settings.color_management = "FOLLOW_SCENE"
    view = scene.view_settings
    view.view_transform, view.look = "Raw", "None"      # the numbers themselves: no sRGB curve, no tone mapping
    view.exposure, view.gamma, view.use_curve_mapping = 0.0, 1.0, False


def main():
    with open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8") as f:
        job = json.load(f)
    load(job["source"])
    scene = bpy.context.scene
    layer = bpy.context.view_layer
    chosen = choose(scene, layer, job["objects"])
    instancers = [o.name for o in scene.objects if o.instance_type != "NONE" and not o.hide_render]
    depsgraph = bpy.context.evaluated_depsgraph_get()
    turn = Euler([math.radians(a) for a in job["rotate"]], "XYZ").to_matrix().to_4x4()
    points = [(o, world_points(o, depsgraph, turn)) for o in chosen]
    points = [(o, p) for o, p in points if len(p)]
    if not points:
        raise RuntimeError("the model has no visible geometry to render")
    keep = {o for o, _ in points}
    for o in scene.objects:
        o.hide_render = o not in keep
    pts = np.concatenate([p for _, p in points])
    if float((pts.max(0) - pts.min(0)).max()) <= 0:
        raise RuntimeError("the model has no size (every point is in the same place)")
    setup_render(scene, job["size"])
    views = {}
    for view in job["views"]:
        mpp, near, far, cam_axes, cam_pos = place_camera(scene, view, pts, job["size"], turn.inverted())
        for kind, mat in (("depth", depth_material(cam_axes, cam_pos, near, far)), ("normal", normal_material(cam_axes))):
            layer.material_override = mat
            scene.render.filepath = os.path.join(job["out"], f"{view}_{kind}.png")
            bpy.ops.render.render(write_still=True, scene=scene.name, layer=layer.name)
        views[view] = {"projection": "orthographic" if mpp else "perspective", "metres_per_pixel": mpp}
    result = {"blender": bpy.app.version_string, "views": views, "instancers": instancers,
              "objects": [{"name": o.name, "min": p.min(0).tolist(), "max": p.max(0).tolist()} for o, p in points]}
    with open(os.path.join(job["out"], "scene.json"), "w", encoding="utf-8") as f:
        json.dump(result, f)


try:
    main()
except Exception as e:      # one readable line for the caller, and a non-zero exit
    print(f"render_guides failed: {e}", file=sys.stderr)
    sys.exit(1)

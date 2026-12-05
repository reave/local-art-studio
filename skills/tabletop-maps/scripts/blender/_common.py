"""Shared pieces of the two render scripts (render_preview.py and render_stl_token.py). Imported by them from
this folder; not a script of its own. Nothing here uses the GPU unless the caller asks for Eevee.

* ``setup_engine``: Cycles on the CPU (the default, with the denoiser when this Blender has one) or Eevee (GPU).
* ``add_lights``: a fixed sun plus an even ambient world, so renders repeat.
* ``frame_camera``: an orthographic camera framed on the bounds of the scene's meshes.
* ``render``: write one PNG to an exact path.
"""
import math

import bpy
from mathutils import Matrix, Vector

SUN_DIRECTION_DEG = (50.0, 0.0, 25.0)       # the sun's rotation (X tilt from straight down, Y, Z turn)
SUN_STRENGTH = 2.2
AMBIENT_COLOUR = (0.75, 0.78, 0.82, 1.0)
AMBIENT_STRENGTH = 0.55


def setup_engine(scene, engine: str, samples: int, transparent: bool, size) -> None:
    """Pick the render engine and the output settings. ``engine`` is ``cycles`` (CPU) or ``eevee`` (GPU)."""
    r = scene.render
    r.resolution_x, r.resolution_y = int(size[0]), int(size[1])
    r.resolution_percentage = 100
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGBA" if transparent else "RGB"
    r.image_settings.color_depth = "8"
    r.film_transparent = bool(transparent)
    r.use_file_extension = False
    scene.view_settings.view_transform = "Standard"      # no tone-mapping surprises: what the light gives is what shows
    if engine == "eevee":
        for name in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):   # the id changed between Blender versions
            try:
                r.engine = name
                break
            except TypeError:
                continue
        else:
            raise RuntimeError("this Blender has no Eevee engine")
        return
    r.engine = "CYCLES"
    cy = scene.cycles
    cy.device = "CPU"
    cy.samples = int(samples)
    try:
        cy.use_adaptive_sampling = True
    except AttributeError:
        pass
    try:
        cy.use_denoising = True
        cy.denoiser = "OPENIMAGEDENOISE"          # runs on the CPU
        if hasattr(cy, "denoising_use_gpu"):
            cy.denoising_use_gpu = False          # never borrow the GPU for denoising
    except (AttributeError, TypeError):
        try:
            cy.use_denoising = False              # a build without a denoiser: fewer-sample noise is acceptable
        except AttributeError:
            pass


def add_lights(scene) -> None:
    """A fixed sun and an even ambient world."""
    world = bpy.data.worlds.new("ambient")
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    bg.inputs["Color"].default_value = AMBIENT_COLOUR
    bg.inputs["Strength"].default_value = AMBIENT_STRENGTH
    scene.world = world
    sun = bpy.data.lights.new("sun", "SUN")
    sun.energy = SUN_STRENGTH
    sun.angle = math.radians(5.0)
    obj = bpy.data.objects.new("sun", sun)
    obj.rotation_euler = tuple(math.radians(a) for a in SUN_DIRECTION_DEG)
    scene.collection.objects.link(obj)


def mesh_objects(scene):
    return [o for o in scene.objects if o.type == "MESH"]


def world_corners(objs):
    pts = []
    for o in objs:
        for c in o.bound_box:
            pts.append(o.matrix_world @ Vector(c))
    return pts


def frame_camera(scene, view: str, size, margin: float = 1.06) -> None:
    """An orthographic camera looking at the scene's meshes and framing all of them.

    ``view``: ``iso`` (35.264 degrees above the horizon, 45 degrees round: the classic isometric), ``top`` (straight
    down, image up = +Y) or ``front`` (level, looking along +Y, Z up).
    """
    objs = mesh_objects(scene)
    if not objs:
        raise RuntimeError("the scene has no mesh to render")
    pts = world_corners(objs)
    if view == "iso":
        elev, az = math.radians(35.264), math.radians(45.0)
        back = Vector((math.sin(az) * math.cos(elev), -math.cos(az) * math.cos(elev), math.sin(elev)))
    elif view == "top":
        back = Vector((0.0, 0.0, 1.0))
    elif view == "front":
        back = Vector((0.0, -1.0, 0.0))
    else:
        raise RuntimeError(f"unknown view {view!r}")
    fwd = -back
    # the camera looks along its local -Z. Top view: the default orientation (image up = +Y, which is the map's
    # top edge once the glTF is imported); the other views keep world Z up.
    mat = Matrix.Identity(3) if view == "top" else fwd.to_track_quat("-Z", "Y").to_matrix()
    right, up = mat.col[0].copy(), mat.col[1].copy()
    xs = [p.dot(right) for p in pts]
    ys = [p.dot(up) for p in pts]
    ds = [p.dot(fwd) for p in pts]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    dist = (max(ds) - min(ds)) + max(w, h) + 1.0
    cam = bpy.data.cameras.new("cam")
    cam.type = "ORTHO"
    sx, sy = size
    need_w, need_h = max(w, 1e-6) * margin, max(h, 1e-6) * margin
    cam.ortho_scale = max(need_w, need_h * sx / sy) if sx >= sy else max(need_h, need_w * sy / sx)
    cam.clip_start = 0.01
    cam.clip_end = dist * 3 + 10
    obj = bpy.data.objects.new("cam", cam)
    where = right * ((max(xs) + min(xs)) / 2) + up * ((max(ys) + min(ys)) / 2) + fwd * (min(ds) - dist)
    obj.matrix_world = Matrix.Translation(where) @ mat.to_4x4()
    scene.collection.objects.link(obj)
    scene.camera = obj


def render(scene, path) -> None:
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)

"""Blender script: render a miniature's STL as a transparent subject picture for a token. Run by tmaps.render3d
through tools.run_blender:

    blender -b --factory-startup -P render_stl_token.py -- IN.stl OUT.png VIEW PX ENGINE SAMPLES

VIEW is ``top`` (looking straight down, the usual token) or ``front``. The picture is PX x PX with a transparent film,
an orthographic camera framed on the mesh, a neutral grey material and one fixed sun plus ambient light. The STL is
only imported and rendered here: nothing is sent to any AI step. ENGINE is ``cycles`` (CPU only, the default) or
``eevee`` (uses the GPU). Exits 1 on failure.
"""
import os
import sys

import bpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common  # noqa: E402

GREY = (0.55, 0.55, 0.55, 1.0)


def _args(argv):
    rest = argv[argv.index("--") + 1:] if "--" in argv else []
    if len(rest) != 6:
        raise SystemExit("usage: blender -b --factory-startup -P render_stl_token.py -- "
                         "IN.stl OUT.png VIEW PX ENGINE SAMPLES")
    return rest[0], rest[1], rest[2], int(rest[3]), rest[4], int(rest[5])


def _grey_material():
    mat = bpy.data.materials.new("neutral grey")
    mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = GREY
    bsdf.inputs["Roughness"].default_value = 0.6
    return mat


def main():
    src, dst, view, px, engine, samples = _args(sys.argv)
    if engine not in ("cycles", "eevee"):
        raise SystemExit("ENGINE must be cycles or eevee")
    if view not in ("top", "front"):
        raise SystemExit("VIEW must be top or front")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.stl_import(filepath=src)
    scene = bpy.context.scene
    objs = _common.mesh_objects(scene)
    if not objs:
        raise RuntimeError(f"no mesh in {src}")
    mat = _grey_material()
    for o in objs:
        o.data.materials.clear()
        o.data.materials.append(mat)
        for poly in o.data.polygons:
            poly.use_smooth = False
    _common.add_lights(scene)
    _common.setup_engine(scene, engine, samples, transparent=True, size=(px, px))
    _common.frame_camera(scene, view, (px, px), margin=1.04)
    _common.render(scene, dst)
    if not os.path.isfile(dst):
        raise RuntimeError("Blender wrote no image")
    print(f"engine {scene.render.engine} device {scene.cycles.device if engine == 'cycles' else 'gpu'} samples {samples}")
    print(f"rendered {dst}")


try:
    main()
except SystemExit:
    raise
except Exception as e:
    print(f"render_stl_token failed: {e}", file=sys.stderr)
    sys.exit(1)

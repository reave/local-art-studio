"""Blender script: make a print tile one closed solid. Run by tmaps.print3d through tools.run_blender:

    blender -b --factory-startup -P repair_stl.py -- IN.stl OUT.stl VOXEL_MM [ADAPTIVITY]

It imports the STL (one Blender unit = one millimetre), merges vertices that coincide, fills holes and makes the
normals consistent, splits the mesh into its loose parts and unions them with the exact Boolean solver, remeshes
the result with voxels of VOXEL_MM (ADAPTIVITY, default 0, lets the remesher use bigger faces where the surface is
flat), merges flat areas (limited dissolve at 2 degrees) and triangulates, then exports a binary STL. Nothing is
rendered and the GPU is not used. Exits 1 on failure, leaving no OUT.stl. The caller checks the result again
(closed, its triangle count, its volume and its bounds).

Lessons:
- A voxel remesh of a mesh with a hole gives a thin shell around the surface, not the solid, so holes are filled
  first.
- Faces lying exactly on voxel planes (a tile's flat tops and walls are on round mm values) make the remesher put
  distinct vertices at the same point, which merge into non-manifold edges when the STL is read back, so the mesh
  is moved by a fraction of a voxel for the remesh and moved back after it.
- A plain voxel remesh of a whole tile is millions of triangles (a 205 x 178 mm tile at 0.2 mm was 5.3 million, a
  267 MB STL). The tile is flat almost everywhere, so dissolving flat areas brings it back to a few thousand.
"""
import math
import os
import sys

import bpy
from mathutils import Matrix

_NUDGE = (0.3655, 0.2585, 0.1915)        # in voxels: keeps flat faces off the voxel planes
_FLAT_DEG = 2.0                          # faces this close to one plane are merged after the remesh


def _args(argv):
    rest = argv[argv.index("--") + 1:] if "--" in argv else []
    if len(rest) not in (3, 4):
        raise SystemExit("usage: blender -b --factory-startup -P repair_stl.py -- IN.stl OUT.stl VOXEL_MM [ADAPTIVITY]")
    voxel = float(rest[2])
    adaptivity = float(rest[3]) if len(rest) == 4 else 0.0
    if not voxel > 0:
        raise SystemExit("VOXEL_MM must be greater than 0")
    if not 0 <= adaptivity <= 1:
        raise SystemExit("ADAPTIVITY must be from 0 to 1")
    return rest[0], rest[1], voxel, adaptivity


def _meshes():
    return [o for o in bpy.context.scene.objects if o.type == "MESH"]


def _select_only(obj):
    for o in bpy.context.scene.objects:
        o.select_set(o is obj)
    bpy.context.view_layer.objects.active = obj


def repair(src, dst, voxel, adaptivity):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.stl_import(filepath=src)
    found = _meshes()
    if len(found) != 1:
        raise RuntimeError(f"expected one mesh in {src}, found {len(found)}")
    obj = found[0]
    _select_only(obj)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.remove_doubles(threshold=1e-4)
    bpy.ops.mesh.fill_holes(sides=0)
    bpy.ops.mesh.normals_make_consistent(inside=False)
    bpy.ops.mesh.separate(type="LOOSE")
    bpy.ops.object.mode_set(mode="OBJECT")
    parts = _meshes()
    base, others = parts[0], parts[1:]
    for other in others:
        _select_only(base)
        mod = base.modifiers.new("union", "BOOLEAN")
        mod.operation = "UNION"
        mod.solver = "EXACT"
        mod.object = other
        bpy.ops.object.modifier_apply(modifier=mod.name)
        bpy.data.objects.remove(other, do_unlink=True)
    _select_only(base)
    nudge = tuple(n * voxel for n in _NUDGE)
    base.data.transform(Matrix.Translation(nudge))
    rm = base.modifiers.new("remesh", "REMESH")
    rm.mode = "VOXEL"
    rm.voxel_size = voxel
    rm.adaptivity = adaptivity
    bpy.ops.object.modifier_apply(modifier=rm.name)
    base.data.transform(Matrix.Translation(tuple(-n for n in nudge)))
    if len(base.data.polygons) == 0:
        raise RuntimeError("the remesh left nothing")
    _select_only(base)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.dissolve_limited(angle_limit=math.radians(_FLAT_DEG))
    bpy.ops.mesh.quads_convert_to_tris()
    bpy.ops.object.mode_set(mode="OBJECT")
    _select_only(base)
    bpy.ops.wm.stl_export(filepath=dst, export_selected_objects=True, ascii_format=False)


def main():
    src, dst, voxel, adaptivity = _args(sys.argv)
    try:
        repair(src, dst, voxel, adaptivity)
    except Exception as e:  # report and fail; the caller checks the result again either way
        print(f"repair_stl: {type(e).__name__}: {e}", file=sys.stderr)
        if os.path.exists(dst):
            os.remove(dst)
        sys.exit(1)
    print(f"output {dst}")


main()

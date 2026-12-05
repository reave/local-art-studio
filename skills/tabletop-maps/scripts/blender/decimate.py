"""Blender script: take a dense GLB (image-to-3D output) down to about FACES triangles. Run by tmaps.prop3d
through tools.run_blender:

    blender -b --factory-startup -P decimate.py -- IN.glb OUT.glb FACES

It imports the GLB, triangulates every mesh and cleans it (vertices closer than WELD_SHARE of the bounding-box
diagonal are merged, loose parts under MIN_ISLAND_SHARE of the faces are deleted, the largest part is always kept,
normals are recomputed). Then a Decimate (collapse) modifier is applied with a ratio worked out after the clean-up;
while the result is over RETRY_OVER x FACES it collapses again, up to MAX_PASSES passes.

Image-to-3D meshes (cracks, near-duplicate vertices, thin double shells) make the collapse stall well short of the
target (a 667k-face prop stopped at 120k). When it does, and the GLB is one mesh with at most one material, a voxel
remesh is tried: the surface is rebuilt at VOXEL_DIAG_SHARE of the bounding-box diagonal (a clean, closed shell),
collapsed to FACES, and the corner colours (and UVs, if the input has them; untested on textured input) are copied
back from the cleaned mesh with a nearest-surface Data Transfer. A coverage guard then samples both surfaces
(area-weighted, BVH nearest) and accepts the result only if no part of the cleaned mesh is further than COVERAGE_P99
of the diagonal from it (99th percentile); otherwise one coarser voxel size is tried, and if that fails too the
cleaned collapse result is kept and the caller's 1.25x / 2x face-budget rules decide. Which path was used and the
measured distances are printed.

The raw->result direction ignores raw sample points that lie inside the candidate's volume: image-to-3D meshes carry
inner shells (and other interior surfaces) that a voxel remesh correctly removes, and counting them as lost rejected
good results. A sample is interior when the vector from its nearest point on the candidate to the sample points against
that face's normal (the voxel result is a closed, consistently wound shell); how many were skipped is printed. The 1%
limit applies to the remaining (exterior) samples. If the collapse stalls over 2x FACES (the caller would refuse the
prop) and at least one voxel candidate was built, the candidate with the lowest raw->result p99 is used anyway with a
warning, and the caller's 1.25x / 2x rules see its face count. Only when no candidate could be built is the collapse
result kept.

Parents are cleared and object transforms applied first (the mesh is in world space), so the voxel path, which
builds a fresh object, loses no transform. The TMAPS_DECIMATE_* environment hooks are test-only and are honoured
only with TMAPS_TEST_MODE=1.

It exports a binary GLB and prints ``faces <n> (from <m>)`` with the real count. Recentring and scaling are done
afterwards in Python, not here. Nothing is rendered and the GPU is not used. Exits 1 on failure, leaving no OUT.glb.
"""
import os
import random
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

WELD_SHARE = 1e-5          # merge-by-distance, as a share of the bounding-box diagonal
MIN_ISLAND_SHARE = 0.001   # loose parts under this share of a mesh's faces are deleted
RETRY_OVER = 1.25          # collapse again while the result is over this many times FACES
REFUSE_OVER = 2.0          # the caller refuses a result over this many times FACES
MAX_PASSES = 3
VOXEL_DIAG_SHARES = (0.005, 0.0075)   # voxel sizes tried, as a share of the bounding-box diagonal (finer loses parts)
COVERAGE_P99_DEFAULT = 0.01   # the cleaned mesh must lie within this share of the diagonal of the voxel result (p99)


def _test_hooks():
    """(coverage p99, force voxel). The env hooks are for tests only and are honoured only with TMAPS_TEST_MODE=1;
    a bad value is ignored."""
    if os.environ.get("TMAPS_TEST_MODE") != "1":
        return COVERAGE_P99_DEFAULT, False
    try:
        p99 = float(os.environ.get("TMAPS_DECIMATE_COVERAGE_P99", COVERAGE_P99_DEFAULT))
    except ValueError:
        p99 = COVERAGE_P99_DEFAULT
    if not p99 >= 0:        # NaN or negative
        p99 = COVERAGE_P99_DEFAULT
    return p99, os.environ.get("TMAPS_DECIMATE_FORCE_VOXEL") == "1"


def _stall_hook():
    """Test-only: skip the collapse, as if it had stalled completely."""
    return os.environ.get("TMAPS_TEST_MODE") == "1" and os.environ.get("TMAPS_DECIMATE_STALL_COLLAPSE") == "1"


def _fail_hook():
    return os.environ.get("TMAPS_TEST_MODE") == "1" and os.environ.get("TMAPS_DECIMATE_FAIL_VOXEL") == "1"


COVERAGE_P99, FORCE_VOXEL = _test_hooks()
COVERAGE_SAMPLES = 20000


def _args(argv):
    rest = argv[argv.index("--") + 1:] if "--" in argv else []
    if len(rest) != 3:
        raise SystemExit("usage: blender -b --factory-startup -P decimate.py -- IN.glb OUT.glb FACES")
    return rest[0], rest[1], rest[2]


def _meshes():
    return [o for o in bpy.context.scene.objects if o.type == "MESH"]


def _tri_count(objs):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    total = 0
    for o in objs:
        ev = o.evaluated_get(depsgraph)
        me = ev.to_mesh()
        me.calc_loop_triangles()
        total += len(me.loop_triangles)
        ev.to_mesh_clear()
    return total


def _bake_transform(obj):
    """Drop the parent (keeping the pose) and apply the object transform, so the mesh is in world space and the
    voxel path, which builds a fresh object, loses nothing."""
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    if obj.parent is not None:
        bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
    if obj.data.users > 1:
        obj.data = obj.data.copy()
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)


def _diagonal(obj):
    corners = [Vector(c) for c in obj.bound_box]
    lo = Vector((min(c[i] for c in corners) for i in range(3)))
    hi = Vector((max(c[i] for c in corners) for i in range(3)))
    return (hi - lo).length


def _drop_crumbs(bm):
    """Delete every connected part holding under MIN_ISLAND_SHARE of the faces, never the largest one."""
    bm.faces.ensure_lookup_table()
    seen, islands = set(), []
    for start in bm.faces:
        if start.index in seen:
            continue
        seen.add(start.index)
        stack, part = [start], []
        while stack:
            f = stack.pop()
            part.append(f)
            for e in f.edges:
                for g in e.link_faces:
                    if g.index not in seen:
                        seen.add(g.index)
                        stack.append(g)
        islands.append(part)
    if len(islands) < 2:
        return 0
    limit = MIN_ISLAND_SHARE * len(bm.faces)
    biggest = max(islands, key=len)
    doomed = [f for part in islands if part is not biggest and len(part) < limit for f in part]
    if doomed:
        bmesh.ops.delete(bm, geom=doomed, context="FACES")
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
    return len(doomed)


def _clean(obj):
    """Weld, drop crumbs, recompute normals. Corner data (UVs, corner colours) rides on the loops and survives."""
    dist = WELD_SHARE * _diagonal(obj)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=dist)
    bmesh.ops.dissolve_degenerate(bm, edges=bm.edges[:], dist=dist)
    dropped = _drop_crumbs(bm)
    bm.normal_update()
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return dropped


def _collapse(objs, ratio):
    for o in objs:
        bpy.context.view_layer.objects.active = o
        mod = o.modifiers.new("decimate", "DECIMATE")
        mod.decimate_type = "COLLAPSE"
        mod.ratio = ratio
        mod.use_collapse_triangulate = True
        bpy.ops.object.modifier_apply(modifier=mod.name)


def _surface_samples(obj, n, rng):
    """n area-weighted random points on the mesh surface, in object space, as a list of Vectors."""
    me = obj.data
    me.calc_loop_triangles()
    tris = me.loop_triangles
    verts = np.empty(len(me.vertices) * 3, np.float64)
    me.vertices.foreach_get("co", verts)
    verts = verts.reshape(-1, 3)
    idx = np.empty(len(tris) * 3, np.int64)
    tris.foreach_get("vertices", idx)
    idx = idx.reshape(-1, 3)
    a, b, c = verts[idx[:, 0]], verts[idx[:, 1]], verts[idx[:, 2]]
    area = np.linalg.norm(np.cross(b - a, c - a), axis=1)
    cum = np.cumsum(area)
    if len(cum) == 0 or not cum[-1] > 0:
        raise ValueError("the mesh has no surface area")
    pick = np.searchsorted(cum, np.array([rng.random() for _ in range(n)]) * cum[-1])
    pick = np.minimum(pick, len(idx) - 1)
    u = np.array([rng.random() for _ in range(n)])
    v = np.array([rng.random() for _ in range(n)])
    flip = u + v > 1
    u[flip], v[flip] = 1 - u[flip], 1 - v[flip]
    pts = a[pick] + (b[pick] - a[pick]) * u[:, None] + (c[pick] - a[pick]) * v[:, None]
    return [Vector(p) for p in pts]


def _bvh(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    tree = BVHTree.FromBMesh(bm)
    bm.free()
    return tree


def _p99_to(points, tree, skip_interior=False):
    """(99th percentile of the distances from points to the tree's surface, number of points skipped as interior).
    With skip_interior a point whose nearest surface point has the point behind its face normal (inside the volume)
    is left out. No point left means nothing to measure: infinity."""
    d, interior = [], 0
    for p in points:
        loc, nrm, _, dist = tree.find_nearest(p)
        if loc is None:
            d.append(float("inf"))
        elif skip_interior and (p - loc).dot(nrm) < 0:
            interior += 1
        else:
            d.append(dist)
    return (float(np.percentile(d, 99)) if d else float("inf")), interior


def _coverage(ref, cand, diag):
    """(p99 of ref->cand over the exterior samples, p99 of cand->ref, interior ref samples skipped, samples), the
    distances as shares of the diagonal."""
    rng = random.Random(7)
    pts = _surface_samples(ref, COVERAGE_SAMPLES, rng)
    to_cand, interior = _p99_to(pts, _bvh(cand), skip_interior=True)
    from_cand, _ = _p99_to(_surface_samples(cand, COVERAGE_SAMPLES, rng), _bvh(ref))
    return to_cand / diag, from_cand / diag, interior, len(pts)


def _modifier(obj, kind, **kw):
    bpy.context.view_layer.objects.active = obj
    mod = obj.modifiers.new(kind.lower(), kind)
    for k, v in kw.items():
        setattr(mod, k, v)
    bpy.ops.object.modifier_apply(modifier=mod.name)


def _drop(obj):
    """Remove an object and its mesh datablock (removing only the object leaves the mesh orphaned)."""
    me = obj.data
    bpy.data.objects.remove(obj)
    if me is not None and me.users == 0:
        bpy.data.meshes.remove(me)


def _link_copy(src_obj, name):
    c = bpy.data.objects.new(name, src_obj.data.copy())
    c.matrix_world = src_obj.matrix_world
    bpy.context.scene.collection.objects.link(c)
    return c


def _voxel_candidate(ref, faces, share, diag):
    """A voxel-remeshed copy of ref, collapsed to faces, with ref's corner colours / UVs / material copied back."""
    c = _link_copy(ref, "voxel")
    try:
        if _fail_hook():
            raise RuntimeError("forced voxel failure (test hook)")
        _modifier(c, "REMESH", mode="VOXEL", voxel_size=share * diag, use_smooth_shade=True)
        _modifier(c, "TRIANGULATE", quad_method="BEAUTY")
        n = _tri_count([c])
        if n > faces:
            _collapse([c], faces / n)
        loops, verts = set(), set()
        for attr in ref.data.color_attributes:       # the destination layer has to exist for the transfer to fill it
            c.data.color_attributes.new(attr.name, attr.data_type, attr.domain)
            (loops if attr.domain == "CORNER" else verts).add("COLOR_CORNER" if attr.domain == "CORNER" else "COLOR_VERTEX")
        for layer in ref.data.uv_layers:
            c.data.uv_layers.new(name=layer.name)
            loops.add("UV")
        if loops or verts:
            _modifier(c, "DATA_TRANSFER", object=ref, use_loop_data=bool(loops), data_types_loops=loops,
                      loop_mapping="POLYINTERP_NEAREST", use_vert_data=bool(verts), data_types_verts=verts,
                      vert_mapping="POLYINTERP_NEAREST")
        for m in ref.data.materials:
            c.data.materials.append(m)
        return c
    except Exception:
        _drop(c)
        raise


def _try_voxel(ref, faces, diag):
    """(accepted, best_rejected): the first voxel candidate that passes the coverage guard (else None), and, when none
    passed, the built candidate with the lowest raw->result p99 (else None), kept for the caller's last resort and
    dropped by it. ref stays untouched. A candidate that raises (remesh, transfer, a mesh with no area) is dropped with
    a message and the next size is tried."""
    if len(ref.data.materials) > 1:
        print("voxel path skipped: more than one material")
        return None, None
    best = None            # (p99, cand)
    for share in VOXEL_DIAG_SHARES:
        cand = None
        try:
            cand = _voxel_candidate(ref, faces, share, diag)
            to_cand, from_cand, interior, total = _coverage(ref, cand, diag)
        except Exception as e:  # noqa: BLE001 - a failed candidate must not lose the collapse result
            print(f"voxel {share:.4f} of the diagonal failed ({e}); not used")
            if cand is not None:
                _drop(cand)
            continue
        verdict = "accepted" if to_cand <= COVERAGE_P99 else "rejected"
        print(f"voxel {share:.4f} of the diagonal: {_tri_count([cand])} faces, cleaned raw->result p99 {to_cand:.4%} "
              f"(exterior samples; {interior} of {total} interior samples ignored), "
              f"result->raw p99 {from_cand:.4%}: {verdict}")
        if to_cand <= COVERAGE_P99:
            if best is not None:
                _drop(best[1])
            return cand, None
        if best is None or to_cand < best[0]:
            if best is not None:
                _drop(best[1])
            best = (to_cand, cand)
        else:
            _drop(cand)
    return None, (best[1], best[0]) if best else None


def _export(dst):
    kwargs = dict(filepath=dst, export_format="GLB", export_apply=True, export_yup=True)
    for extra in ({"export_vertex_color": "ACTIVE"}, {"export_colors": True}, {}):
        try:
            bpy.ops.export_scene.gltf(**kwargs, **extra)
            return
        except TypeError:   # an option this Blender version does not have
            continue
    raise RuntimeError("the glTF exporter rejected every option set")


def decimate(src, dst, faces):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=src)
    objs = _meshes()
    if not objs:
        raise RuntimeError(f"no mesh in {src}")
    for o in objs:
        bpy.context.view_layer.objects.active = o
        o.select_set(True)
        _bake_transform(o)
        tri = o.modifiers.new("tri", "TRIANGULATE")
        tri.quad_method = "BEAUTY"
        bpy.ops.object.modifier_apply(modifier=tri.name)
    before = _tri_count(objs)
    dropped = sum(_clean(o) for o in objs)
    cleaned = _tri_count(objs)
    after = cleaned
    ref = _link_copy(objs[0], "ref") if len(objs) == 1 else None
    path = "collapse"
    for n_pass in range(1, MAX_PASSES + 1):
        target = faces if n_pass == 1 else faces * RETRY_OVER
        if after <= target:
            break
        if not _stall_hook():
            _collapse(objs, min(1.0, faces / max(after, 1)))
        after = _tri_count(objs)
        print(f"pass {n_pass}: {after} faces")
    if ref is not None:
        if after > faces * RETRY_OVER or FORCE_VOXEL:
            cand, rejected = _try_voxel(ref, faces, _diagonal(ref))
            if cand is None and rejected is not None:
                if after > faces * REFUSE_OVER:
                    cand = rejected[0]
                    print(f"WARNING: the collapse stalled at {after} faces (over {REFUSE_OVER:g}x the target {faces}) "
                          f"and no voxel result passed the {COVERAGE_P99:.2%} coverage guard; using the best one "
                          f"(raw->result p99 {rejected[1]:.4%}) because the collapse result would be refused")
                else:
                    _drop(rejected[0])
            if cand is not None:
                _drop(objs[0])
                objs = [cand]
                after = _tri_count(objs)
                path = "voxel"
            else:
                print("voxel path not usable; keeping the collapse result")
        _drop(ref)
    print(f"path: {path}")
    if dropped:
        print(f"dropped {dropped} faces in loose crumbs")
    print(f"cleaned {before} -> {cleaned} faces")
    tmp = dst + ".part.glb"
    try:
        _export(tmp)
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    print(f"meshes {len(bpy.data.meshes)}")
    print(f"faces {after} (from {before})")


def main():
    src, dst, faces = _args(sys.argv)
    try:
        try:
            n = int(faces)
        except ValueError:
            raise ValueError(f"FACES must be a whole number, got {faces!r}") from None
        if n < 4:
            raise ValueError("FACES must be at least 4")
        decimate(src, dst, n)
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001 - any failure is exit 1 with no output file
        print(f"decimate failed: {e}", file=sys.stderr)
        if os.path.exists(dst):
            os.unlink(dst)
        sys.exit(1)


main()

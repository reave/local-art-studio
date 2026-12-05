"""Blender script: render a map GLB as an isometric (or top) preview PNG. Run by tmaps.render3d through
tools.run_blender:

    blender -b --factory-startup -P render_preview.py -- IN.glb OUT.png VIEW WIDTHxHEIGHT ENGINE SAMPLES [hide-roof]

VIEW is ``iso`` (orthographic, 35.264 degrees above the horizon and 45 degrees round) or ``top``. ENGINE is
``cycles`` (CPU only, the default: no GPU is touched) or ``eevee`` (uses the GPU). The scene is lit by one fixed sun
and an even ambient world, and framed on the bounds of its meshes. Writes exactly OUT.png (the caller gives a temp
name and moves it into place). Exits 1 on failure.
"""
import os
import sys

import bpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common  # noqa: E402


def _args(argv):
    rest = argv[argv.index("--") + 1:] if "--" in argv else []
    if len(rest) not in (6, 7) or (len(rest) == 7 and rest[6] != "hide-roof"):
        raise SystemExit("usage: blender -b --factory-startup -P render_preview.py -- "
                         "IN.glb OUT.png VIEW WIDTHxHEIGHT ENGINE SAMPLES [hide-roof]")
    w, _, h = rest[3].partition("x")
    return rest[0], rest[1], rest[2], (int(w), int(h)), rest[4], int(rest[5]), len(rest) == 7


def _show_vertex_colours():
    """A blockout GLB has vertex colours and no texture. Make those the base colour where a material has no image."""
    for obj in _common.mesh_objects(bpy.context.scene):
        me = obj.data
        if not getattr(me, "color_attributes", None) or not len(me.color_attributes):
            continue
        for slot in obj.material_slots:
            mat = slot.material
            if mat is None or not mat.use_nodes:
                continue
            nodes, links = mat.node_tree.nodes, mat.node_tree.links
            bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf is None:
                continue
            base = bsdf.inputs["Base Color"]
            if any(link.from_node.type == "TEX_IMAGE" for link in base.links):
                continue
            if any(link.from_node.type in ("VERTEX_COLOR", "ATTRIBUTE") for link in base.links):
                continue
            vc = nodes.new("ShaderNodeVertexColor")
            vc.layer_name = me.color_attributes[0].name
            for link in list(base.links):
                links.remove(link)
            links.new(vc.outputs["Color"], base)


def _hide_roofs():
    """Remove every object whose own name or an ancestor's starts with ``roof`` (the export names roofs ``roof <level>``)."""
    doomed = []
    for obj in list(bpy.context.scene.objects):
        node = obj
        while node is not None:
            if node.name.startswith("roof"):
                doomed.append(obj)
                break
            node = node.parent
    for obj in doomed:
        bpy.data.objects.remove(obj, do_unlink=True)
    return len(doomed)


def main():
    src, dst, view, size, engine, samples, hide_roof = _args(sys.argv)
    if engine not in ("cycles", "eevee"):
        raise SystemExit("ENGINE must be cycles or eevee")
    if view not in ("iso", "top"):
        raise SystemExit("VIEW must be iso or top")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=src)
    scene = bpy.context.scene
    if hide_roof:
        print(f"hid {_hide_roofs()} roof objects")
    _show_vertex_colours()
    _common.add_lights(scene)
    _common.setup_engine(scene, engine, samples, transparent=False, size=size)
    _common.frame_camera(scene, view, size)
    _common.render(scene, dst)
    if not os.path.isfile(dst):
        raise RuntimeError("Blender wrote no image")
    print(f"engine {scene.render.engine} device {scene.cycles.device if engine == 'cycles' else 'gpu'} samples {samples}")
    print(f"rendered {dst}")


try:
    main()
except SystemExit:
    raise
except Exception as e:   # a traceback in the log, and a non-zero exit so no partial PNG is kept
    print(f"render_preview failed: {e}", file=sys.stderr)
    sys.exit(1)

"""Fix round 1 for the 3D export: GLB props, hex stairs, storey seam, wall bases, edge lips, generic package scene."""
import json
import struct
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import tabletop
from tmaps import export, gltf, layout, mesh3d
from .test_mesh3d import (FT, by_name, dungeon, make_layout, paint_cells, prop, run_export, sample_texture, save,
                          two_level_building, world)


# ---- hand-built GLBs ------------------------------------------------------------------------

def hand_glb(path, prims, materials=None, images=None, extra=None):
    """A GLB built by hand: ``prims`` is a list of (positions, indices, material index) in one mesh."""
    blob = bytearray()
    views, accs, mprims = [], [], []

    def view(data):
        while len(blob) % 4:
            blob.append(0)
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data)})
        blob.extend(data)
        return len(views) - 1

    for pos, idx, mat in prims:
        pos = np.asarray(pos, dtype="<f4")
        idx = np.asarray(idx, dtype="<u4").reshape(-1)
        accs.append({"bufferView": view(pos.tobytes()), "componentType": 5126, "count": len(pos), "type": "VEC3",
                     "min": pos.min(axis=0).tolist(), "max": pos.max(axis=0).tolist()})
        accs.append({"bufferView": view(idx.tobytes()), "componentType": 5125, "count": len(idx), "type": "SCALAR"})
        pr = {"attributes": {"POSITION": len(accs) - 2}, "indices": len(accs) - 1}
        if mat is not None:
            pr["material"] = mat
        mprims.append(pr)
    doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
           "meshes": [{"name": "m", "primitives": mprims}], "accessors": accs, "bufferViews": views}
    if materials:
        doc["materials"] = materials
    if images:
        doc["images"] = images
        doc["textures"] = [{"source": i} for i in range(len(images))]
    doc.update(extra or {})
    doc["buffers"] = [{"byteLength": len(blob)}]
    jb = json.dumps(doc).encode()
    jb += b" " * (-len(jb) % 4)
    bb = bytes(blob) + b"\0" * (-len(blob) % 4)
    Path(path).write_bytes(struct.pack("<III", 0x46546C67, 2, 28 + len(jb) + len(bb))
                           + struct.pack("<II", len(jb), 0x4E4F534A) + jb + struct.pack("<II", len(bb), 0x004E4942) + bb)


def box_prim(x0, x1, y0, y1, z0, z1):
    pos = [[x, y, z] for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
    idx = [0, 1, 3, 0, 3, 2, 4, 6, 7, 4, 7, 5, 0, 4, 5, 0, 5, 1, 2, 3, 7, 2, 7, 6, 0, 2, 6, 0, 6, 4, 1, 5, 7, 1, 7, 3]
    return pos, idx


def prop_scene(tmp_path, asset="p.glb"):
    lay = make_layout("Props", "square", 70, 8, 8, ["." * 8] * 8,
                      props=[prop("p", 140, 140, 140, 70, 0, asset)], walls=False)
    return mesh3d.build_scene_full(lay, base_dir=tmp_path)


def prop_nodes(scene):
    return [n for n in scene.nodes if n.name.startswith("level L1 prop p")]


def test_glb_prop_reads_every_primitive_of_a_mesh(tmp_path):
    body, chimney = box_prim(-1, 1, 0, 1, -.5, .5), box_prim(-.1, .1, 0, 6, -.1, .1)
    hand_glb(tmp_path / "p.glb", [(*body, 0), (*chimney, 1)],
             materials=[{"pbrMetallicRoughness": {"baseColorFactor": [1, 0, 0, 1]}},
                        {"pbrMetallicRoughness": {"baseColorFactor": [0, 0, 1, 1]}}])
    scene = prop_scene(tmp_path)
    parts = prop_nodes(scene)
    assert len(parts) == 2 and len({n.mesh.material for n in parts}) == 2
    allp = np.concatenate([world(n) for n in parts])
    assert np.ptp(allp[:, 1]) == pytest.approx(6 * 1.524)            # the chimney counts in the fit
    assert np.ptp(allp[:, 0]) == pytest.approx(2 * 1.524) and allp[:, 1].min() == pytest.approx(0.0)
    assert not any("only the first" in n for n in scene.notes)


def test_glb_prop_external_images_are_read_relative_to_the_prop(tmp_path):
    (tmp_path / "tex").mkdir()
    Image.new("RGB", (4, 4), (9, 99, 199)).save(tmp_path / "tex" / "c.png")
    hand_glb(tmp_path / "p.glb", [(*box_prim(-1, 1, 0, 1, -.5, .5), 0)],
             materials=[{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
             images=[{"uri": "tex/c.png"}])
    scene = prop_scene(tmp_path)
    mat = scene.materials[prop_nodes(scene)[0].mesh.material]
    assert mat.base_color_png and sample_texture(mat.base_color_png, 0.5, 0.5) == (9, 99, 199)


@pytest.mark.parametrize("name,uri", [("up", "../outside.png"), ("data", "data:image/png;base64,AAAA"),
                                      ("missing", "nope.png")])
def test_glb_prop_unsafe_data_or_missing_images_are_skipped_with_a_note(tmp_path, name, uri):
    Image.new("RGB", (4, 4)).save(tmp_path / "outside.png")
    (tmp_path / "sub").mkdir()
    hand_glb(tmp_path / "sub" / f"{name}.glb", [(*box_prim(-1, 1, 0, 1, -.5, .5), 0)],
             materials=[{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}], images=[{"uri": uri}])
    lay = make_layout("Props", "square", 70, 8, 8, ["." * 8] * 8,
                      props=[prop("p", 140, 140, 140, 70, 0, f"sub/{name}.glb")], walls=False)
    scene = mesh3d.build_scene_full(lay, base_dir=tmp_path)
    node = prop_nodes(scene)[0]
    assert scene.materials[node.mesh.material].base_color_png is None            # geometry kept, untextured
    assert any("image" in n and "skipped" in n for n in scene.notes), scene.notes


@pytest.mark.parametrize("doc", [{"extensionsRequired": ["KHR_draco_mesh_compression"]}, {"accessors": [{}]}])
def test_glb_prop_unsupported_or_malformed_gives_a_clear_note_and_a_placeholder(tmp_path, doc):
    hand_glb(tmp_path / "p.glb", [(*box_prim(-1, 1, 0, 1, -.5, .5), 0)], extra=doc)
    scene = prop_scene(tmp_path)
    assert prop_nodes(scene)[0].mesh.material == "placeholder"
    note = next(n for n in scene.notes if "prop p" in n)
    assert "placeholder" in note and "KeyError" not in note and "bufferView" not in note


# ---- hex stairs -----------------------------------------------------------------------------

def hex_building(gtype, offset="odd"):
    cols, rows = 8, 7
    cells = ["#" * cols] + ["#" + "." * (cols - 2) + "#"] * (rows - 2) + ["#" * cols]
    lay = make_layout("HexTower", gtype, 64, cols, rows, cells, offset=offset, levels=2)
    g = lay.grid
    a = (3, 3)
    b = next(n for n in g.neighbours(*a) if cells[n[1]][n[0]] == "." and n != a)
    for lv in lay.levels:
        lv["regions"] = [{"name": "stairs", "cells": [list(a), list(b)]}]
    return lay, {a, b}


@pytest.mark.parametrize("gtype,offset", [("hex-flat", "odd"), ("hex-flat", "even"), ("hex-pointy", "odd"),
                                          ("hex-pointy", "even")])
def test_hex_stairs_are_clipped_to_the_stairwell_cells(gtype, offset):
    lay, region = hex_building(gtype, offset)
    nodes = by_name(mesh3d.build_scene(lay))
    st = nodes["stairs L1-L2"]
    pos = np.asarray(st.mesh.positions, dtype=np.float64).reshape(-1, 3, 3)
    nrm = np.asarray(st.mesh.normals, dtype=np.float64).reshape(-1, 3, 3)[:, 0]
    mpp = 1.524 / lay.grid.px
    tops = pos[nrm[:, 1] > 0.9]
    assert len(tops) > 8
    for tri in tops:                                    # every tread triangle lies over a stairwell cell
        c = tri.mean(axis=0)
        assert lay.grid.cell_at(c[0] / mpp, c[2] / mpp) in region
    assert np.isclose(pos[:, :, 1].max(), 10 * FT)
    area = sum(abs(np.cross(t[1] - t[0], t[2] - t[0])[1]) / 2 for t in tops[np.isclose(tops[:, :, 1].max(axis=1), 10 * FT)])
    assert area > 0                                      # a top tread exists
    # treads cover the whole stairwell: sampled points inside a region cell land under some tread triangle
    flat = tops[:, :, [0, 2]]
    rng = np.random.default_rng(3)
    for c, r in region:
        poly = np.array(lay.grid.polygon(c, r))
        for _ in range(30):
            p = rng.uniform(poly.min(axis=0), poly.max(axis=0)) * mpp
            if lay.grid.cell_at(*(p / mpp)) != (c, r):
                continue
            assert any(_in_tri(p, t) for t in flat), (c, r, p)
    # the hole in the upper floor is exactly the stairwell: no upper-floor triangle sits over it
    upper = np.asarray(nodes["level L2"].mesh.positions, dtype=np.float64).reshape(-1, 3, 3)
    for tri in upper:
        c = tri.mean(axis=0)
        assert lay.grid.cell_at(c[0] / mpp, c[2] / mpp) not in region


def _in_tri(p, t):
    a, b, c = t
    d = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
    if abs(d) < 1e-12:
        return False
    u = ((b[1] - c[1]) * (p[0] - c[0]) + (c[0] - b[0]) * (p[1] - c[1])) / d
    v = ((c[1] - a[1]) * (p[0] - c[0]) + (a[0] - c[0]) * (p[1] - c[1])) / d
    return u >= -1e-9 and v >= -1e-9 and u + v <= 1 + 1e-9


def test_stairs_regions_that_differ_between_levels_give_a_note():
    lay = two_level_building()
    lay.levels[1]["regions"] = [{"name": "stairs", "cells": [[2, 2], [3, 2], [4, 2]]}]
    scene = mesh3d.build_scene_full(lay)
    assert not any(n.name.startswith("stairs") for n in scene.nodes)
    assert any("stairs" in n and "L1" in n and "no stairs" in n for n in scene.notes), scene.notes
    assert not any("stairs" in n for n in mesh3d.build_scene_full(two_level_building()).notes)


# ---- storey seam, wall bases, edge lips -----------------------------------------------------

def test_walls_reach_the_next_floor_unless_a_height_is_given():
    lay = two_level_building(stairs=False)
    nodes = by_name(mesh3d.build_scene(lay))
    assert world(nodes["level L1 walls"])[:, 1].max() == pytest.approx(10 * FT)      # the storey, no slit
    assert world(nodes["level L2 walls"])[:, 1].max() - 10 * FT == pytest.approx(3.0)  # the top level: 3 m
    nodes = by_name(mesh3d.build_scene(lay, wall_height_m=3.0))
    assert world(nodes["level L1 walls"])[:, 1].max() == pytest.approx(3.0)


def flat_row(heights, walls, **kw):
    lay = make_layout("Row", "square", 64, 3, 1, ["..."], walls=False)
    lay.levels[0]["heights"] = [heights]
    lay.levels[0]["walls"] = walls
    for k, v in kw.items():
        lay.data["meta"][k] = v
    return lay


def test_walls_and_lips_sit_on_the_raised_cell_not_in_it():
    lay = flat_row("010", [{"a": [64, 0], "b": [64, 64], "kind": "wall", "open": False},
                           {"a": [128, 0], "b": [128, 64], "kind": "terrain", "open": False}])
    nodes = by_name(mesh3d.build_scene(lay))
    pos = world(nodes["level L1 walls"])
    step = 5 * FT
    mpp = 1.524 / 64
    wall = pos[np.abs(pos[:, 0] - 64 * mpp) < 0.11]
    lip = pos[np.abs(pos[:, 0] - 128 * mpp) < 0.11]
    assert wall[:, 1].min() == pytest.approx(step) and wall[:, 1].max() == pytest.approx(step + 3.0)
    assert lip[:, 1].min() == pytest.approx(step) and lip[:, 1].max() == pytest.approx(step + 0.5)


def border_wall(generator):
    walls = [{"a": [0, 0], "b": [192, 0], "kind": "wall", "open": False},        # the map's top edge
             {"a": [96, 64], "b": [96, 128], "kind": "wall", "open": False}]
    lay = make_layout("Meadow", "square", 64, 3, 3, ["..."] * 3, walls=False)
    lay.levels[0]["walls"] = walls
    lay.data["meta"]["generator"] = generator
    return lay


@pytest.mark.parametrize("generator,edge_h", [("tabletop-maps gen outdoor", 0.5), ("tabletop-maps gen district", 0.5),
                                              ("tabletop-maps gen dungeon", 3.0), ("tabletop-maps gen cave", 3.0),
                                              ("tabletop-maps gen building", 3.0), (None, 3.0), ("hand-made", 3.0)])
def test_map_border_walls_are_lips_on_outdoor_and_district_maps_only(generator, edge_h):
    lay = border_wall(generator)
    pos = world(by_name(mesh3d.build_scene(lay))["level L1 walls"])
    edge = pos[np.abs(pos[:, 2]) < 0.11]
    inner = pos[(np.abs(pos[:, 0] - 96 * 1.524 / 64) < 0.11) & (pos[:, 2] > 1.0)]
    assert edge[:, 1].max() == pytest.approx(edge_h)
    assert inner[:, 1].max() == pytest.approx(3.0)            # an inner wall is always full height


def test_the_level_id_all_is_reserved():
    lay = dungeon()
    lay.levels[0]["id"] = "all"
    assert any("reserved" in m and "all" in m for m in layout.errors_of(layout.validate(lay)))


# ---- images -------------------------------------------------------------------------------

def test_a_wrong_sized_non_png_map_is_refused_before_it_is_decoded(tmp_path, monkeypatch):
    lay = dungeon()
    save(lay, tmp_path)
    Image.new("RGB", (10, 10)).save(tmp_path / "art-0.jpg")
    lay.levels[0]["map"] = "art-0.jpg"

    def boom(self, *a, **k):
        raise AssertionError("decoded")

    monkeypatch.setattr(Image.Image, "load", boom)
    with pytest.raises(mesh3d.SceneError, match="needs"):
        mesh3d.build_scene_full(lay, base_dir=tmp_path)


def test_images_over_the_local_pixel_cap_are_refused(tmp_path, monkeypatch):
    lay = dungeon()
    path = save(lay, tmp_path)
    paint_cells(lay, path)
    monkeypatch.setattr(gltf, "LOCAL_MAX_PIXELS", 1000)
    with pytest.raises(mesh3d.SceneError, match="MP|pixel"):
        mesh3d.build_scene_full(lay, base_dir=tmp_path)


def test_an_image_between_one_and_two_times_the_cap_warns_and_over_two_times_refuses(tmp_path, monkeypatch):
    from PIL import Image
    monkeypatch.setattr(gltf, "LOCAL_MAX_PIXELS", 100)
    small, mid, big = tmp_path / "s.png", tmp_path / "m.png", tmp_path / "b.png"
    for f, side in ((small, 9), (mid, 12), (big, 15)):      # 81, 144 and 225 px against a 100 px cap
        Image.new("RGB", (side, side)).save(f)
    notes = []
    mesh3d._png_bytes(small, notes=notes)
    assert notes == []
    mesh3d._png_bytes(mid, notes=notes)
    assert len(notes) == 1 and "over 0 MP" in notes[0] and "refused" in notes[0]
    with pytest.raises(mesh3d.SceneError, match="MP limit"):
        mesh3d._png_bytes(big, notes=notes)


def test_one_roof_rule_and_one_elevation_rule():
    assert mesh3d.is_roof_source is export.is_roof_source
    lay = two_level_building()
    assert mesh3d.level_y_m(lay, lay.levels[1], 3.2) == pytest.approx(10 * FT)
    del lay.levels[1]["elevation_ft"]
    assert mesh3d.level_y_m(lay, lay.levels[1], 3.2) == pytest.approx(3.2)


# ---- the generic package carries the scene ---------------------------------------------------

def test_generic_package_holds_one_stacked_map_glb_and_describes_it(tmp_path):
    lay = two_level_building()
    path = save(lay, tmp_path)
    for i in range(2):
        paint_cells(lay, path, i)
    save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_export(path, "--to", "generic", "--out", out) == 0
    gen = out / "generic"
    m = json.loads((gen / "manifest.json").read_text(encoding="utf-8"))
    assert "map.glb" in m["files"] and m["files"]["map.glb"]["bytes"] == (gen / "map.glb").stat().st_size
    sc = m["scene"]
    assert sc["file"] == "map.glb" and sc["format"] == "glb" and sc["units"] == "m" and sc["up"] == "Y"
    assert [lv["id"] for lv in sc["levels"]] == ["L1", "L2"] and sc["texture_scale"] == 1.0
    assert sc["levels"][1]["y_m"] == pytest.approx(10 * FT, abs=1e-6)
    assert "level L1" in sc["levels"][0]["nodes"] and "stairs L1-L2" in sc["levels"][0]["nodes"]
    assert all(lv["files"]["glb"] == "map.glb" for lv in m["levels"])
    back = gltf.read_glb(gen / "map.glb")
    assert {n["name"] for n in back["nodes"]} == {n for lv in sc["levels"] for n in lv["nodes"]}
    assert len(back["images"]) == 2


def test_all_carries_the_scene_through_generic_and_glb_stays_standalone(tmp_path):
    lay = dungeon()
    path = save(lay, tmp_path)
    paint_cells(lay, path)
    save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_export(path, "--to", "all", "--out", out) == 0
    assert (out / "generic" / "map.glb").is_file() and not (out / "glb").exists()
    assert run_export(path, "--to", "glb", "--out", out) == 0
    assert (out / "glb" / "map.glb").is_file()
    again = (out / "generic" / "manifest.json").read_bytes()
    assert run_export(path, "--to", "glb", "--out", out) == 0                      # glb never edits generic
    assert (out / "generic" / "manifest.json").read_bytes() == again


def test_generic_without_art_uses_vertex_colours_and_a_note(tmp_path, capsys):
    lay = dungeon()
    path = save(lay, tmp_path)
    assert run_export(path, "--to", "generic", "--allow-no-art", "--out", tmp_path / "out") == 0
    assert "generic: note: level L1 has no painted map; the floor uses the guide colours" in capsys.readouterr().out
    back = gltf.read_glb(tmp_path / "out" / "generic" / "map.glb")
    assert back["images"] == [] and back["meshes"][0]["colors"] is not None


def test_generic_scene_covers_the_levels_the_package_exports(tmp_path):
    lay = two_level_building(stairs=False)
    path = save(lay, tmp_path)
    paint_cells(lay, path, 0)
    save(lay, tmp_path)                                                # level 2 has no art: skipped, as for the maps
    assert run_export(path, "--to", "generic", "--out", tmp_path / "out") == 0
    m = json.loads((tmp_path / "out" / "generic" / "manifest.json").read_text(encoding="utf-8"))
    assert [lv["id"] for lv in m["scene"]["levels"]] == ["L1"] and m["skipped_levels"] == ["L2"]


def test_help_and_docs_mention_glb(capsys):
    assert tabletop.main(["export", "--help"]) == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "3D" in text and "glb" in text and "map.glb" in text
    assert "(uvtt, foundry, roll20, generic, glb)" in text


# ---- fix round 2 -----------------------------------------------------------------------------

def test_generic_scene_block_says_how_pixels_map_to_the_scene(tmp_path):
    lay = two_level_building(stairs=False)
    lay.levels[1]["props"] = [prop("tok", 140, 210, 70, 70)]          # a token at a known pixel on level 2
    path = save(lay, tmp_path)
    for i in range(2):
        paint_cells(lay, path, i)
    save(lay, tmp_path)
    assert run_export(path, "--to", "generic", "--out", tmp_path / "out") == 0
    gen = tmp_path / "out" / "generic"
    sc = json.loads((gen / "manifest.json").read_text(encoding="utf-8"))["scene"]
    assert sc["m_per_px"] == pytest.approx(1.524 / 70) and sc["cell_m"] == pytest.approx(1.524)
    assert sc["origin"] == "top-left of the map image at (0, y_m, 0)"
    assert sc["axes"] == {"x": "+X = image right", "z": "+Z = image down", "y": "up"}
    back = gltf.read_glb(gen / "map.glb")
    i = next(k for k, n in enumerate(back["nodes"]) if n["name"] == "level L2 prop tok")
    pos = back["meshes"][back["nodes"][i]["mesh"]]["positions"].astype(float)
    y_m = next(lv["y_m"] for lv in sc["levels"] if lv["id"] == "L2")
    centre_px = (140 + 35, 210 + 35)                                     # the token's pixel centre
    want = (centre_px[0] * sc["m_per_px"], centre_px[1] * sc["m_per_px"])
    got = ((pos[:, 0].min() + pos[:, 0].max()) / 2, (pos[:, 2].min() + pos[:, 2].max()) / 2)
    assert got == pytest.approx(want, abs=1e-5)
    assert back["nodes"][i]["translation"][1] == pytest.approx(y_m)


def test_a_wall_on_a_raised_cell_stays_inside_its_storey():
    lay = two_level_building(stairs=False)
    lay.levels[0]["heights"] = ["0" * 8] + ["1" * 8] * 4 + ["0" * 8]
    nodes = by_name(mesh3d.build_scene(lay))
    assert world(nodes["level L1 walls"])[:, 1].max() <= 10 * FT + 1e-6          # not through L2's floor
    explicit = by_name(mesh3d.build_scene(lay, wall_height_m=3.0))
    assert world(explicit["level L1 walls"])[:, 1].max() == pytest.approx(5 * FT + 3.0)   # a given height is taken as is


def test_glb_prop_texture_transform_is_applied_to_the_uvs(tmp_path):
    Image.new("RGB", (4, 4), (9, 99, 199)).save(tmp_path / "c.png")
    pos, idx = box_prim(-1, 1, 0, 1, -.5, .5)
    ext = {"KHR_texture_transform": {"offset": [0.25, 0.5], "scale": [2.0, 3.0]}}
    hand_glb(tmp_path / "p.glb", [(pos, idx, 0)],
             materials=[{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0, "extensions": ext}}}],
             images=[{"uri": "c.png"}], extra={"extensionsRequired": ["KHR_texture_transform"]})
    # give the primitive UVs: patch the file with a TEXCOORD_0 accessor
    import struct as st
    raw = (tmp_path / "p.glb").read_bytes()
    jl = st.unpack_from("<I", raw, 12)[0]
    doc = json.loads(raw[20:20 + jl])
    binary = raw[28 + jl:]
    uv = np.array([[0, 0], [1, 0], [0, 1], [1, 1], [0, 0], [1, 0], [0, 1], [1, 1]], dtype="<f4")
    doc["bufferViews"].append({"buffer": 0, "byteOffset": len(binary), "byteLength": uv.nbytes})
    doc["accessors"].append({"bufferView": len(doc["bufferViews"]) - 1, "componentType": 5126, "count": 8, "type": "VEC2"})
    doc["meshes"][0]["primitives"][0]["attributes"]["TEXCOORD_0"] = len(doc["accessors"]) - 1
    binary += uv.tobytes()
    doc["buffers"][0]["byteLength"] = len(binary)
    jb = json.dumps(doc).encode()
    jb += b" " * (-len(jb) % 4)
    (tmp_path / "p.glb").write_bytes(st.pack("<III", 0x46546C67, 2, 28 + len(jb) + len(binary))
                                     + st.pack("<II", len(jb), 0x4E4F534A) + jb + st.pack("<II", len(binary), 0x004E4942) + binary)
    scene = prop_scene(tmp_path)
    uvs = np.asarray(prop_nodes(scene)[0].mesh.uvs, dtype=float)
    assert uvs[:, 0].min() == pytest.approx(0.25) and uvs[:, 0].max() == pytest.approx(2.25)
    assert uvs[:, 1].min() == pytest.approx(0.5) and uvs[:, 1].max() == pytest.approx(3.5)


def test_a_texture_between_one_and_two_times_the_cap_is_really_shrunk(monkeypatch):
    import io
    import warnings
    from PIL import Image
    monkeypatch.setattr(gltf, "LOCAL_MAX_PIXELS", 100)       # 12x12 = 144 px: over the cap, under twice it
    buf = io.BytesIO()
    Image.new("RGB", (12, 12), (200, 30, 30)).save(buf, format="PNG")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        png, longest, scale = gltf._cap_texture(buf.getvalue(), 6)
    assert longest == 6 and scale == 0.5
    with Image.open(io.BytesIO(png)) as im:
        assert im.size == (6, 6)

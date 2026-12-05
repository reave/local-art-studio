"""Layout to 3D (Task 3 of plan 5): `tmaps.mesh3d` and `export --to glb`."""
import io
import json
import math
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

import tabletop
from tmaps import artcommon, export, gltf, layout, mesh3d, meshcheck, walls as walls_mod
from tmaps.grid import Grid

LEGEND = {"stone-floor": ".", "wall-mass": "#", "deep-water": "~", "grass": ","}
FT = 0.3048


# ---- builders ---------------------------------------------------------------------------------

def make_layout(name, gtype, px, cols, rows, cells, offset="odd", openings=(), levels=1, props=(), walls=True):
    g = Grid(gtype, px, cols, rows, offset)
    ws = walls_mod.walls_from_cells(g, cells, LEGEND, layout.materials()) if walls else []
    ws = walls_mod.place_openings(ws, list(openings))
    data = {"version": 1, "name": name,
            "grid": {"type": gtype, "px": px, "cols": cols, "rows": rows, "offset": offset},
            "legend": dict(LEGEND), "levels": [], "art": {"map": None, "layers": []},
            "meta": {"seed": 1, "generator": "test", "brief": None, "created": "2026-11-29"}}
    for i in range(levels):
        data["levels"].append({"id": f"L{i + 1}", "name": f"Level {i + 1}", "elevation_ft": 10 * i,
                               "cells": list(cells), "walls": [dict(w) for w in ws], "lights": [],
                               "regions": [], "props": [dict(p) for p in props]})
    lay = layout.Layout(data)
    assert layout.errors_of(layout.validate(lay)) == [], layout.validate(lay)
    return lay


def dungeon(levels=1, px=70):
    cols, rows = 14, 10
    cells = ["#" * cols for _ in range(rows)]
    for r in range(2, rows - 2):
        cells[r] = "##" + "." * 4 + "##" + "." * 4 + "##"
    openings = [
        {"at": (4 * px, 2 * px), "kind": "door", "width_px": px},
        {"at": (11 * px, 2 * px), "kind": "window", "width_px": px},
        {"at": (3 * px, 8 * px), "kind": "secret", "width_px": px},
        {"at": (12 * px, 5.5 * px), "kind": "door", "width_px": px},
    ]
    lay = make_layout("Dungeon", "square", px, cols, rows, cells, openings=openings, levels=levels)
    for lv in lay.levels:
        for w in lv["walls"]:
            if w["kind"] == "door" and w["a"][0] == w["b"][0] == 12 * px:
                w["open"] = True
    return lay


def save(lay, tmp_path, name="map.layout.json"):
    p = tmp_path / name
    layout.save(lay, p)
    return p


def world(node):
    return np.asarray(node.mesh.positions, dtype=np.float64) + np.asarray(node.translation, dtype=np.float64)


def by_name(nodes):
    out = {n.name: n for n in nodes}
    assert len(out) == len(nodes), "node names must be unique"
    return out


def floor_cell_count(lay, level):
    chars, mats = lay.chars(), layout.materials()
    return sum(1 for row in level["cells"] for ch in row
               if not mats[chars[ch]]["solid"] and chars[ch] != "void")


def paint_cells(lay, path, level_index=0):
    """A painted map whose every cell has its own colour; returns {(c, r): (r, g, b)}."""
    g = lay.grid
    im = Image.new("RGB", g.size_px, (0, 0, 0))
    d = ImageDraw.Draw(im)
    colours = {}
    for c, r in g.cells():
        col = (20 + 11 * c, 30 + 17 * r, 200 - 3 * c - 5 * r)
        colours[(c, r)] = col
        d.polygon(g.polygon(c, r), fill=col, outline=col)
    p = Path(path).parent / f"art-{level_index}.png"
    im.save(p)
    lay.levels[level_index]["map"] = p.name
    return colours


def sample_texture(png, u, v):
    with Image.open(io.BytesIO(png)) as im:
        w, h = im.size
        return im.convert("RGB").getpixel((min(int(u * w), w - 1), min(int(v * h), h - 1)))


# ---- floors -----------------------------------------------------------------------------------

def test_floor_vertex_count_matches_floor_cells():
    lay = dungeon()
    nodes = by_name(mesh3d.build_scene(lay))
    n_floor = floor_cell_count(lay, lay.levels[0])
    assert n_floor == 2 * 4 * 6
    floor = nodes["level L1"].mesh
    assert len(floor.positions) == n_floor * 2 * 3          # two triangles per square cell, flat shaded
    assert np.allclose(floor.normals, [0, 1, 0])            # the floor faces up


def test_wall_boxes_footprint_matches_segments_within_1e6():
    lay = dungeon()
    t = 0.2
    nodes = by_name(mesh3d.build_scene(lay, wall_thickness_m=t))
    mpp = 1.524 / lay.grid.px
    pts = world(nodes["level L1 walls"])[:, [0, 2]]
    segs = [(np.array(w["a"]) * mpp, np.array(w["b"]) * mpp) for w in lay.levels[0]["walls"]]
    for p in pts:                      # every vertex lies in some segment's rectangle: along it, and t/2 across
        ok = False
        for a, b in segs:
            d = b - a
            length = np.hypot(*d)
            u = d / length
            rel = p - a
            along, across = rel @ u, rel @ np.array([-u[1], u[0]])
            if -1e-6 <= along <= length + 1e-6 and abs(across) <= t / 2 + 1e-6:
                ok = True
                break
        assert ok, p
    for w in lay.levels[0]["walls"]:   # and every segment has its own box (a missing wall must fail)
        own = len(_span_vertices(lay, w, nodes, t)[0])
        assert (own == 0) == bool(w["kind"] == "door" and w.get("open")), w


def test_a_single_wall_box_is_exactly_its_segment_and_is_watertight():
    parts = mesh3d._box_parts([[1.0, 2.0]], [[4.0, 6.0]], 0.0, 3.0, 0.2)
    mesh = gltf.flat_shaded(*parts)
    pos = np.asarray(mesh.positions, dtype=np.float64)
    along = (pos[:, [0, 2]] - [1.0, 2.0]) @ np.array([0.6, 0.8])
    assert along.min() == pytest.approx(0.0, abs=1e-6) and along.max() == pytest.approx(5.0, abs=1e-6)
    assert pos[:, 1].min() == 0 and pos[:, 1].max() == pytest.approx(3.0)
    welded = meshcheck.weld(mesh, 1e-5)
    assert meshcheck.manifold(welded).ok
    f = np.asarray(welded.indices)
    p = np.asarray(welded.positions, dtype=np.float64)
    volume = np.einsum("ij,ij->i", p[f[:, 0]], np.cross(p[f[:, 1]], p[f[:, 2]])).sum() / 6
    assert volume == pytest.approx(5.0 * 0.2 * 3.0, rel=1e-4)       # positive: normals point outwards


def _span_vertices(lay, wall, nodes, t=0.2):
    """The vertices of the wall mesh's triangles that run the whole length of this segment (its own boxes: the
    neighbours' end caps have no length along it)."""
    mpp = 1.524 / lay.grid.px
    a, b = np.array(wall["a"]) * mpp, np.array(wall["b"]) * mpp
    length = float(np.hypot(*(b - a)))
    u = (b - a) / length
    pos = world(nodes["level L1 walls"]).reshape(-1, 3, 3)
    rel = pos[:, :, [0, 2]] - a
    along, across = rel @ u, rel @ np.array([-u[1], u[0]])
    own = ((np.abs(along.min(axis=1)) < 1e-6) & (np.abs(along.max(axis=1) - length) < 1e-6)
           & (np.abs(across).max(axis=1) <= t / 2 + 1e-6))
    return pos[own].reshape(-1, 3), length, along


def test_door_leaves_a_gap_of_its_width_with_a_lintel():
    lay = dungeon()
    nodes = by_name(mesh3d.build_scene(lay))
    closed = next(w for w in lay.levels[0]["walls"] if w["kind"] == "door" and not w.get("open"))
    inside, length, along = _span_vertices(lay, closed, nodes)
    assert length == pytest.approx(1.524)
    assert len(inside) and inside[:, 1].min() == pytest.approx(2.1)       # only the lintel, 2.1 m up
    assert inside[:, 1].max() == pytest.approx(3.0)
    # the gap is exactly the segment: the neighbouring walls reach its ends (full-height vertices sit there)
    mpp = 1.524 / lay.grid.px
    a, b = np.array(closed["a"]) * mpp, np.array(closed["b"]) * mpp
    u = (b - a) / length
    pos = world(nodes["level L1 walls"])
    al = (pos[:, [0, 2]] - a) @ u
    cross = np.abs((pos[:, [0, 2]] - a) @ np.array([-u[1], u[0]]))
    low = pos[:, 1] < 2.0
    assert (low & (cross < 0.11) & (np.abs(al) < 1e-6)).any()
    assert (low & (cross < 0.11) & (np.abs(al - length) < 1e-6)).any()


def test_open_door_is_left_fully_open_and_window_has_sill_and_lintel():
    lay = dungeon()
    nodes = by_name(mesh3d.build_scene(lay))
    opened = next(w for w in lay.levels[0]["walls"] if w["kind"] == "door" and w.get("open"))
    assert len(_span_vertices(lay, opened, nodes)[0]) == 0
    win = next(w for w in lay.levels[0]["walls"] if w["kind"] == "window")
    ys = sorted({round(float(y), 6) for y in _span_vertices(lay, win, nodes)[0][:, 1]})
    assert ys == [0.0, 0.9, 2.1, 3.0]


def test_secret_door_is_built_as_a_wall():
    lay = dungeon()
    nodes = by_name(mesh3d.build_scene(lay))
    secret = next(w for w in lay.levels[0]["walls"] if w["kind"] == "secret")
    inside, _, _ = _span_vertices(lay, secret, nodes)
    assert inside[:, 1].min() == 0.0 and inside[:, 1].max() == pytest.approx(3.0)


def test_terrain_gets_a_half_metre_lip():
    cells = ["#" * 5, "#...#", "#.~.#", "#...#", "#" * 5]
    lay = make_layout("Pool", "square", 70, 5, 5, cells)
    nodes = by_name(mesh3d.build_scene(lay))
    assert any(w["kind"] == "terrain" for w in lay.levels[0]["walls"])
    top = world(nodes["level L1 walls"])[:, 1]
    assert sorted({round(float(y), 6) for y in top}) == [0.0, 0.5, 3.0]


# ---- UVs and the texture ------------------------------------------------------------------------

@pytest.mark.parametrize("gtype,offset", [("hex-flat", "odd"), ("hex-flat", "even"), ("hex-pointy", "odd"),
                                          ("hex-pointy", "even"), ("square", "odd")])
def test_floor_uvs_are_pixel_over_size_px_and_the_texture_lines_up(tmp_path, gtype, offset):
    cols, rows = 9, 7
    cells = ["," * cols for _ in range(rows)]
    cells[3] = ",,,~~~,,,"
    lay = make_layout("Marsh", gtype, 64, cols, rows, cells, offset=offset)
    path = save(lay, tmp_path)
    colours = paint_cells(lay, path)
    save(lay, tmp_path)
    scene = mesh3d.build_scene_full(lay, base_dir=tmp_path)
    floor = next(n for n in scene.nodes if n.name == "level L1").mesh
    assert floor.colors is None                                 # the painted map is the colour
    png = scene.materials["floor L1"].base_color_png
    W, H = lay.grid.size_px
    uv = np.asarray(floor.uvs, dtype=np.float64)
    pos = np.asarray(floor.positions, dtype=np.float64)
    mpp = 1.524 / lay.grid.px
    px = np.stack([pos[:, 0] / mpp, pos[:, 2] / mpp], axis=1)
    assert np.allclose(uv * [W, H], px, atol=1e-2)               # UV = pixel / size_px, no flip
    for c, r in lay.grid.cells():
        cx, cy = lay.grid.center(c, r)
        assert sample_texture(png, cx / W, cy / H) == colours[(c, r)]    # the centre's UV samples this cell's colour
    # each cell's own vertices are its polygon corners: UV * size_px is the polygon, to the pixel
    for c, r in lay.grid.cells():
        cx, cy = lay.grid.center(c, r)
        poly = np.array(lay.grid.polygon(c, r))
        near = (np.abs(px[:, 0] - cx) <= np.ptp(poly[:, 0]) / 2 + 1e-3) & (np.abs(px[:, 1] - cy) <= np.ptp(poly[:, 1]) / 2 + 1e-3)
        corners = np.unique(np.round(uv[near] * [W, H], 2), axis=0)
        for q in poly:
            assert np.abs(corners - q).max(axis=1).min() < 0.02


def test_v_is_not_flipped_a_top_cell_samples_the_top_of_the_image(tmp_path):
    cells = ["...", "...", "..."]
    lay = make_layout("Tiny", "square", 64, 3, 3, cells, walls=False)
    path = save(lay, tmp_path)
    im = Image.new("RGB", lay.grid.size_px, (0, 0, 255))
    ImageDraw.Draw(im).rectangle([0, 0, 191, 63], fill=(255, 0, 0))       # the top row is red
    im.save(tmp_path / "art-0.png")
    lay.levels[0]["map"] = "art-0.png"
    save(lay, tmp_path)
    scene = mesh3d.build_scene_full(lay, base_dir=tmp_path)
    mesh = next(n for n in scene.nodes if n.name == "level L1").mesh
    png = scene.materials["floor L1"].base_color_png
    pos, uv = np.asarray(mesh.positions, dtype=np.float64), np.asarray(mesh.uvs, dtype=np.float64)
    cell = 1.524
    top = pos[:, 2] <= cell + 1e-5                                   # world z up to one cell: the map's top row
    assert (uv[top][:, 1] <= 1 / 3 + 1e-6).all() and np.isclose(uv[top][:, 1].min(), 0.0)
    assert sample_texture(png, 0.5, 0.1) == (255, 0, 0)               # V near 0 is the top of the image: red
    bottom = pos[:, 2] >= 2 * cell - 1e-5
    assert (uv[bottom][:, 1] >= 2 / 3 - 1e-6).all() and np.isclose(uv[bottom][:, 1].max(), 1.0)
    assert sample_texture(png, 0.5, 0.9) == (0, 0, 255)               # V near 1 is the bottom: blue


def test_no_art_gives_vertex_colours_and_a_note():
    lay = dungeon()
    scene = mesh3d.build_scene_full(lay)
    floor = next(n for n in scene.nodes if n.name == "level L1").mesh
    assert floor.colors is not None and floor.colors.shape == (len(floor.positions), 4)
    assert scene.materials["floor L1"].base_color_png is None
    assert set(map(tuple, floor.colors.tolist())) == {(0xa2, 0x9b, 0x92, 255)}      # stone-floor guide_color
    assert any("no painted map" in n and "L1" in n for n in scene.notes)


def test_a_wrong_sized_painted_map_is_refused(tmp_path):
    lay = dungeon()
    save(lay, tmp_path)
    Image.new("RGB", (10, 10)).save(tmp_path / "art-0.png")
    lay.levels[0]["map"] = "art-0.png"
    with pytest.raises(mesh3d.SceneError, match="needs"):
        mesh3d.build_scene_full(lay, base_dir=tmp_path)


# ---- heights -----------------------------------------------------------------------------------

def test_heights_raise_cells_and_fill_the_faces_between():
    cells = ["...", "...", "..."]
    lay = make_layout("Hill", "square", 64, 3, 3, cells, walls=False)
    lay.levels[0]["heights"] = ["000", "020", "000"]
    mesh = next(n for n in mesh3d.build_scene(lay) if n.name == "level L1").mesh
    pos = np.asarray(mesh.positions, dtype=np.float64)
    n = np.asarray(mesh.normals, dtype=np.float64)
    rise = 2 * 5 * FT
    assert pos[:, 1].max() == pytest.approx(rise)
    side = np.abs(n[:, 1]) < 1e-6
    assert side.sum() // 3 == 4 * 2                          # four faces of two triangles each
    sp = pos[side]
    assert sp[:, 1].min() == 0.0 and sp[:, 1].max() == pytest.approx(rise)
    cell = 1.524
    assert (sp[:, 0] >= cell - 1e-5).all() and (sp[:, 0] <= 2 * cell + 1e-5).all()
    # outward: each side face looks away from the raised cell's centre
    cx = cz = 1.5 * cell
    tri = np.arange(0, len(pos), 3)[side[::3]]
    for t in tri:
        mid = pos[t:t + 3].mean(axis=0)
        assert (n[t, 0] * (mid[0] - cx) + n[t, 2] * (mid[2] - cz)) > 0
    # watertight along the hill: welded, every raised-cell edge is shared by a top/side pair
    assert meshcheck.manifold(meshcheck.weld(mesh, 1e-5)).nonmanifold_edges == 0


def test_a_raised_cell_beside_a_lower_raised_cell_only_fills_the_difference():
    cells = ["..."]
    lay = make_layout("Steps", "square", 64, 3, 1, cells, walls=False)
    lay.levels[0]["heights"] = ["130"]
    mesh = next(n for n in mesh3d.build_scene(lay) if n.name == "level L1").mesh
    pos, n = np.asarray(mesh.positions), np.asarray(mesh.normals)
    side = np.abs(n[:, 1]) < 1e-6
    ys = sorted({round(float(y) / (5 * FT), 3) for y in pos[side][:, 1]})
    assert ys == [0.0, 1.0, 3.0]                    # 0-1 (outer edges), 1-3 (shared edge), 0-3 (right edge)


# ---- levels, stairs, roofs -------------------------------------------------------------------

def two_level_building(stairs=True):
    cols, rows = 8, 6
    cells = ["#" * cols] + ["#......#"] * 4 + ["#" * cols]
    lay = make_layout("Tower", "square", 70, cols, rows, cells, levels=2)
    if stairs:
        for lv in lay.levels:
            lv["regions"] = [{"name": "stairs", "cells": [[2, 2], [3, 2]]}]
    return lay


def test_levels_are_stacked_by_elevation_and_by_index_when_missing():
    lay = two_level_building()
    nodes = by_name(mesh3d.build_scene(lay))
    assert nodes["level L1"].translation[1] == 0.0
    assert nodes["level L2"].translation[1] == pytest.approx(10 * FT)
    assert nodes["level L2 walls"].translation[1] == pytest.approx(10 * FT)
    for lv in lay.levels:
        del lv["elevation_ft"]
    nodes = by_name(mesh3d.build_scene(lay, level_gap_m=3.2))
    assert nodes["level L2"].translation[1] - nodes["level L1"].translation[1] == pytest.approx(3.2)


def test_a_single_level_sits_at_zero():
    lay = two_level_building()
    nodes = by_name(mesh3d.build_scene(lay, levels=["L2"]))
    assert nodes["level L2"].translation[1] == 0.0
    assert not any(n.startswith("stairs") for n in nodes)


def test_stairs_connect_the_two_levels_and_leave_a_hole_in_the_upper_floor():
    lay = two_level_building()
    nodes = by_name(mesh3d.build_scene(lay))
    st = nodes["stairs L1-L2"]
    w = world(st)
    rise = 10 * FT
    assert w[:, 1].min() == pytest.approx(0.0) and w[:, 1].max() == pytest.approx(rise)
    mpp = 1.524 / 70
    assert w[:, 0].min() == pytest.approx(2 * 70 * mpp) and w[:, 0].max() == pytest.approx(4 * 70 * mpp)
    assert w[:, 2].min() == pytest.approx(2 * 70 * mpp) and w[:, 2].max() == pytest.approx(3 * 70 * mpp)
    heights = sorted({round(float(y), 4) for y in w[:, 1]})
    assert len(heights) > 6                         # a stepped ramp, many treads
    cells = floor_cell_count(lay, lay.levels[0])
    assert len(nodes["level L1"].mesh.positions) == cells * 6
    assert len(nodes["level L2"].mesh.positions) == (cells - 2) * 6      # the stairwell is open above


def test_stairs_climb_away_from_the_entry_side():
    lay = two_level_building()
    # the ground floor continues to the west of the stairs only: x < 2 cells is floor, so the low end is the west
    for lv in lay.levels:
        lv["cells"] = ["#" * 8, "#..#..##", "#......#", "#..##..#", "#......#", "#" * 8]
        lv["regions"] = [{"name": "stairs", "cells": [[3, 2], [4, 2]]}]
    nodes = by_name(mesh3d.build_scene(lay))
    w = world(nodes["stairs L1-L2"])
    x0 = w[:, 0].min()
    low_end = w[np.isclose(w[:, 0], x0)]
    high_end = w[np.isclose(w[:, 0], w[:, 0].max())]
    assert low_end[:, 1].max() < high_end[:, 1].max()


def test_roof_layers_become_a_separate_node_above_the_walls(tmp_path):
    lay = two_level_building(stairs=False)
    path = save(lay, tmp_path)
    (tmp_path / "roofs").mkdir()
    Image.new("RGBA", (140, 70), (180, 60, 40, 200)).save(tmp_path / "roofs" / "roof-1.png")
    lay.data["art"]["layers"] = [{"kind": "roof", "path": "roofs/roof-1.png", "x": 70.0, "y": 70.0, "w": 140.0,
                                  "h": 70.0, "level": "L2"}]
    save(lay, tmp_path)
    scene = mesh3d.build_scene_full(lay, base_dir=tmp_path, wall_height_m=3.0)
    nodes = by_name(scene.nodes)
    roof = nodes["roof L2"]
    w = world(roof)
    mpp = 1.524 / 70
    assert np.allclose(w[:, 1], 10 * FT + 3.0)
    assert w[:, 0].min() == pytest.approx(70 * mpp) and w[:, 0].max() == pytest.approx(210 * mpp)
    assert w[:, 2].min() == pytest.approx(70 * mpp) and w[:, 2].max() == pytest.approx(140 * mpp)
    assert np.allclose(roof.mesh.normals, [0, 1, 0])
    mat = scene.materials[roof.mesh.material]
    assert mat.base_color_png is not None and mat.double_sided
    assert nodes["level L1"].mesh.material != roof.mesh.material
    # a layer naming the roof level caps the top building level
    lay.data["art"]["layers"][0]["level"] = "roof"
    assert "roof L2" in by_name(mesh3d.build_scene(lay, base_dir=tmp_path))
    assert not any(n.startswith("roof") for n in by_name(mesh3d.build_scene(lay, levels=["L1"], base_dir=tmp_path)))


# ---- props --------------------------------------------------------------------------------------

def glb_cube(path, size=(2.0, 4.0, 1.0)):
    sx, sy, sz = size
    q = []
    corners = np.array([[x, y, z] for x in (-sx / 2, sx / 2) for y in (0, sy) for z in (-sz / 2, sz / 2)])
    faces = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6),
             (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    mesh = gltf.flat_shaded(corners, faces, material="m", uvs=np.zeros((8, 2)))
    gltf.write_glb([gltf.Node("cube", mesh, translation=(5.0, 0.0, 5.0))],
                   {"m": gltf.Material(factor=(0.2, 0.4, 0.8, 1.0))}, path)


def prop(pid, x, y, w, h, rot=0, asset=None):
    return {"id": pid, "kind": "crate", "label": pid, "x": x, "y": y, "w": w, "h": h, "rot_deg": rot, "asset": asset}


def test_a_glb_prop_is_embedded_scaled_to_its_footprint_and_turned(tmp_path):
    glb_cube(tmp_path / "cube.glb")
    pr = [prop("p1", 140, 140, 140, 70, 0, "cube.glb"), prop("p2", 280, 280, 140, 70, 90, "cube.glb")]
    lay = make_layout("Props", "square", 70, 8, 8, ["." * 8] * 8, props=pr, walls=False)
    save(lay, tmp_path)
    nodes = by_name(mesh3d.build_scene(lay, base_dir=tmp_path))
    mpp = 1.524 / 70
    a = world(nodes["level L1 prop p1"])
    # cube 2 x 4 x 1 fits a 2-cell x 1-cell footprint: uniform scale 1.524: x 2 -> 3.048, z 1 -> 1.524
    assert np.ptp(a[:, 0]) == pytest.approx(2.0 * 1.524) and np.ptp(a[:, 2]) == pytest.approx(1.0 * 1.524)
    assert a[:, 1].min() == pytest.approx(0.0) and np.ptp(a[:, 1]) == pytest.approx(4.0 * 1.524)
    assert a[:, 0].mean() == pytest.approx((140 + 70) * mpp) and a[:, 2].mean() == pytest.approx((140 + 35) * mpp)
    b = world(nodes["level L1 prop p2"])                                  # turned a quarter: the long side is z
    assert np.ptp(b[:, 2]) == pytest.approx(2.0 * 1.524, rel=1e-5) and np.ptp(b[:, 0]) == pytest.approx(1.0 * 1.524, rel=1e-5)
    assert np.allclose(np.linalg.norm(nodes["level L1 prop p1"].mesh.normals, axis=1), 1.0, atol=1e-5)


def test_a_prop_without_an_asset_is_a_placeholder_box_and_a_missing_one_too(tmp_path):
    pr = [prop("p1", 70, 70, 140, 70), prop("p2", 350, 70, 70, 70, 0, "gone.glb")]
    lay = make_layout("Props", "square", 70, 8, 8, ["." * 8] * 8, props=pr, walls=False)
    scene = mesh3d.build_scene_full(lay, base_dir=tmp_path)
    nodes = by_name(scene.nodes)
    a = world(nodes["level L1 prop p1"])
    assert np.ptp(a[:, 1]) == pytest.approx(0.9)
    assert np.ptp(a[:, 0]) == pytest.approx(2 * 1.524) and np.ptp(a[:, 2]) == pytest.approx(1.524)
    assert nodes["level L1 prop p1"].mesh.material == "placeholder"
    assert "level L1 prop p2" in nodes
    assert any("not found" in n for n in scene.notes) and any("no asset" in n for n in scene.notes)


def test_a_png_prop_is_a_flat_textured_quad(tmp_path):
    Image.new("RGBA", (64, 32), (10, 200, 10, 128)).save(tmp_path / "rug.png")
    lay = make_layout("Props", "square", 70, 8, 8, ["." * 8] * 8,
                      props=[prop("rug", 70, 70, 140, 70, 0, "rug.png")], walls=False)
    scene = mesh3d.build_scene_full(lay, base_dir=tmp_path)
    node = by_name(scene.nodes)["level L1 prop rug"]
    w = world(node)
    assert np.ptp(w[:, 1]) == 0.0 and w[0, 1] == pytest.approx(mesh3d.FLAT_LIFT_M)
    assert np.allclose(node.mesh.normals, [0, 1, 0])
    mat = scene.materials[node.mesh.material]
    assert mat.base_color_png and mat.double_sided and mat.factor[3] < 1.0        # blended: the cut-out has alpha


def test_a_broken_glb_prop_falls_back_to_a_box_with_a_note(tmp_path):
    (tmp_path / "bad.glb").write_bytes(b"not a glb at all")
    lay = make_layout("Props", "square", 70, 4, 4, ["." * 4] * 4,
                      props=[prop("p", 70, 70, 70, 70, 0, "bad.glb")], walls=False)
    scene = mesh3d.build_scene_full(lay, base_dir=tmp_path)
    assert by_name(scene.nodes)["level L1 prop p"].mesh.material == "placeholder"
    assert any("could not be used" in n for n in scene.notes)


# ---- size ---------------------------------------------------------------------------------------

def test_a_60_by_40_map_builds_in_under_10_seconds():
    cols, rows = 60, 40
    cells = []
    for r in range(rows):
        row = []
        for c in range(cols):
            border = r in (0, rows - 1) or c in (0, cols - 1)
            row.append("#" if border or (r % 6 == 0 and c % 9 != 0) else ("," if (r + c) % 7 else "~"))
        cells.append("".join(row))
    lay = make_layout("Big", "square", 140, cols, rows, cells)
    lay.levels[0]["heights"] = ["".join("1" if (c // 4 + r // 4) % 3 == 0 else "0" for c in range(cols)) for r in range(rows)]
    t0 = time.perf_counter()
    scene = mesh3d.build_scene_full(lay)
    assert time.perf_counter() - t0 < 10
    assert len(scene.nodes) >= 2


# ---- the export ---------------------------------------------------------------------------------

def run_export(*argv):
    return tabletop.main(["export", *map(str, argv)])


def painted_dungeon(tmp_path, levels=1):
    lay = dungeon(levels=levels)
    path = save(lay, tmp_path)
    for i in range(levels):
        paint_cells(lay, path, i)
    save(lay, tmp_path)
    return lay, path


def test_export_writes_map_glb_readable_by_read_glb_with_a_manifest(tmp_path, capsys):
    lay, path = painted_dungeon(tmp_path)
    out = tmp_path / "out"
    assert run_export(path, "--to", "glb", "--out", out) == 0
    text = capsys.readouterr().out
    glb = out / "glb" / "map.glb"
    assert f"output {glb.resolve()}" in text and glb.is_file()
    back = gltf.read_glb(glb)
    names = [n["name"] for n in back["nodes"]]
    assert names == ["level L1", "level L1 walls"]
    assert len(back["images"]) == 1 and back["images"][0][:8] == b"\x89PNG\r\n\x1a\n"
    floor = back["meshes"][0]
    assert floor["uvs"] is not None and floor["colors"] is None
    m = json.loads((out / "glb" / "manifest.json").read_text(encoding="utf-8"))
    assert set(m["files"]) == {"map.glb"} and m["files"]["map.glb"]["bytes"] == glb.stat().st_size
    assert m["format"] == "glb" and m["models"] == [] and m["levels"][0]["art"] == "painted"
    assert m["textures"]["map.glb"]["texture_scale"] == 1.0


def test_export_without_art_uses_vertex_colours_and_says_so(tmp_path, capsys):
    lay = dungeon()
    path = save(lay, tmp_path)
    assert run_export(path, "--to", "glb", "--out", tmp_path / "out") == 0
    text = capsys.readouterr().out
    assert "glb: note: level L1 has no painted map" in text
    back = gltf.read_glb(tmp_path / "out" / "glb" / "map.glb")
    assert back["images"] == [] and back["meshes"][0]["colors"] is not None
    m = json.loads((tmp_path / "out" / "glb" / "manifest.json").read_text(encoding="utf-8"))
    assert m["levels"][0]["art"] == "guide"


def test_per_level_files_and_level_all_in_one_file(tmp_path):
    lay, path = painted_dungeon(tmp_path, levels=2)
    out = tmp_path / "out"
    assert run_export(path, "--to", "glb", "--out", out) == 0
    assert sorted(p.name for p in (out / "glb").iterdir()) == ["manifest.json", "map-L1.glb", "map-L2.glb"]
    one = gltf.read_glb(out / "glb" / "map-L2.glb")
    assert [n["name"] for n in one["nodes"]] == ["level L2", "level L2 walls"]
    assert "translation" not in one["nodes"][0]                  # alone in its file: y = 0
    # all levels in one file, stacked: the per-level files are stale and go
    assert run_export(path, "--to", "glb", "--level", "all", "--out", out) == 0
    assert sorted(p.name for p in (out / "glb").iterdir()) == ["manifest.json", "map.glb"]
    back = gltf.read_glb(out / "glb" / "map.glb")
    nodes = {n["name"]: n for n in back["nodes"]}
    assert set(nodes) == {"level L1", "level L1 walls", "level L2", "level L2 walls"}
    assert nodes["level L2"]["translation"][1] == pytest.approx(10 * FT, abs=1e-6)
    assert len(back["images"]) == 2
    m = json.loads((out / "glb" / "manifest.json").read_text(encoding="utf-8"))
    assert list(m["files"]) == ["map.glb"] and [lv["id"] for lv in m["levels"]] == ["L1", "L2"]
    # one named level
    assert run_export(path, "--to", "glb", "--level", "L1", "--out", out) == 0
    assert sorted(p.name for p in (out / "glb").iterdir()) == ["manifest.json", "map-L1.glb"]


def test_level_all_is_only_for_glb(tmp_path, capsys):
    lay, path = painted_dungeon(tmp_path, levels=2)
    assert run_export(path, "--to", "uvtt", "--level", "all", "--out", tmp_path / "out") == 1        # the CLI
    assert "unknown level" in capsys.readouterr().out
    assert export.run(lay, path, "all", tmp_path / "out", level_id="all") == 1                          # the API
    assert "--level all is for --to glb only" in capsys.readouterr().out
    assert not (tmp_path / "out" / "uvtt").exists()


def test_all_does_not_include_glb_and_an_unknown_level_is_refused(tmp_path, capsys):
    lay, path = painted_dungeon(tmp_path)
    assert run_export(path, "--to", "all", "--out", tmp_path / "out") == 0
    assert not (tmp_path / "out" / "glb").exists()
    assert run_export(path, "--to", "glb", "--level", "nope", "--out", tmp_path / "out2") == 1


def test_stale_rules_hash_gated_and_the_users_files_are_kept(tmp_path, capsys):
    lay, path = painted_dungeon(tmp_path, levels=2)
    out = tmp_path / "out"
    assert run_export(path, "--to", "glb", "--out", out) == 0
    (out / "glb" / "my notes.txt").write_text("mine", encoding="utf-8")
    (out / "glb" / "map-L2.glb").write_bytes((out / "glb" / "map-L2.glb").read_bytes() + b"\0\0\0\0")   # edited
    capsys.readouterr()
    assert run_export(path, "--to", "glb", "--level", "L1", "--out", out) == 0
    text = capsys.readouterr().out
    assert sorted(p.name for p in (out / "glb").iterdir()) == ["manifest.json", "map-L1.glb", "map-L2.glb", "my notes.txt"]
    assert "kept map-L2.glb: changed since the last export" in text
    m = json.loads((out / "glb" / "manifest.json").read_text(encoding="utf-8"))
    assert list(m["files"]) == ["map-L1.glb"]            # an export owns only the files it lists


def test_a_failure_while_writing_leaves_the_previous_glb_untouched(tmp_path, monkeypatch):
    lay, path = painted_dungeon(tmp_path)
    out = tmp_path / "out"
    assert run_export(path, "--to", "glb", "--out", out) == 0
    before = {p.name: p.read_bytes() for p in (out / "glb").iterdir()}
    lay.levels[0]["walls"] = lay.levels[0]["walls"][:3]
    save(lay, tmp_path)

    def boom(*a, **k):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(gltf, "write_glb", boom)
    assert run_export(path, "--to", "glb", "--out", out) == 1
    assert {p.name: p.read_bytes() for p in (out / "glb").iterdir()} == before
    assert [p.name for p in out.iterdir()] == ["glb"]                      # no staging folder left behind


def test_a_failure_while_installing_restores_the_previous_glb(tmp_path, monkeypatch):
    lay, path = painted_dungeon(tmp_path)
    out = tmp_path / "out"
    assert run_export(path, "--to", "glb", "--level", "L1", "--out", out) == 0
    before = {p.name: p.read_bytes() for p in (out / "glb").iterdir()}
    lay.levels[0]["walls"] = lay.levels[0]["walls"][:3]
    save(lay, tmp_path)
    real, calls = artcommon.os.replace, []

    def flaky(src, dst, *a, **k):
        calls.append(dst)
        if len(calls) == 2:                        # map.glb is in place; the manifest fails
            raise OSError("locked")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(artcommon.os, "replace", flaky)
    assert run_export(path, "--to", "glb", "--level", "L1", "--out", out) == 1
    monkeypatch.setattr(artcommon.os, "replace", real)
    assert {p.name: p.read_bytes() for p in (out / "glb").iterdir()} == before


def test_a_big_painted_map_is_capped_and_the_factor_is_recorded(tmp_path, capsys):
    cells = ["." * 6 for _ in range(3)]
    lay = make_layout("Wide", "square", 1500, 6, 3, cells, walls=False)       # 9000 x 4500: over the 8192 cap
    path = save(lay, tmp_path)
    Image.new("RGB", lay.grid.size_px, (90, 80, 70)).save(tmp_path / "art-0.png")
    lay.levels[0]["map"] = "art-0.png"
    save(lay, tmp_path)
    assert run_export(path, "--to", "glb", "--out", tmp_path / "out") == 0
    assert "downscaled to 8192 px" in capsys.readouterr().out
    m = json.loads((tmp_path / "out" / "glb" / "manifest.json").read_text(encoding="utf-8"))
    assert m["textures"]["map.glb"]["texture_px"] == 8192
    assert m["textures"]["map.glb"]["texture_scale"] == pytest.approx(8192 / 9000)
    back = gltf.read_glb(tmp_path / "out" / "glb" / "map.glb")
    uv = back["meshes"][0]["uvs"]
    assert uv.max() <= 1.0 + 1e-6 and uv.min() >= 0.0          # UVs are fractions: the cap needs no change


def test_a_prop_glb_and_roof_flow_through_the_export(tmp_path):
    glb_cube(tmp_path / "cube.glb")
    Image.new("RGBA", (70, 70), (200, 50, 50, 255)).save(tmp_path / "roof.png")
    lay = make_layout("Hut", "square", 70, 6, 6, ["######", "#....#", "#....#", "#....#", "#....#", "######"],
                      props=[prop("c1", 140, 140, 70, 70, 0, "cube.glb")])
    lay.data["art"]["layers"] = [{"kind": "roof", "path": "roof.png", "x": 70, "y": 70, "w": 280, "h": 280, "level": "L1"}]
    path = save(lay, tmp_path)
    assert run_export(path, "--to", "glb", "--out", tmp_path / "out") == 0
    back = gltf.read_glb(tmp_path / "out" / "glb" / "map.glb")
    assert [n["name"] for n in back["nodes"]] == ["level L1", "level L1 walls", "level L1 prop c1", "roof L1"]

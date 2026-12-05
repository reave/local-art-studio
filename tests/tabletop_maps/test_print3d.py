"""Printable terrain (Task 4 of plan 5): `tmaps.print3d` and `export --to stl`."""
import time

import numpy as np
import pytest

from tmaps import export, meshcheck, print3d, stl, tools
from tmaps.grid import Grid

from .test_mesh3d import dungeon, make_layout, run_export, save

BASE, WALL, CELL = 3.0, 25.0, 25.4
USABLE = 220 - 2 * 5


def room(cols, rows, gtype="square", px=70, generator="test", offset="odd"):
    """A floor of ``cols`` x ``rows`` cells; walls all round the map border."""
    lay = make_layout("Room", gtype, px, cols, rows, ["." * cols for _ in range(rows)], offset=offset)
    lay.data["meta"]["generator"] = generator
    return lay


def busy(cols, rows, gtype="square", px=70, offset="odd"):
    """Rooms of floor in rock, with doors, windows and some raised cells: walls in every direction."""
    cells = []
    for r in range(rows):
        cells.append("".join("#" if r in (0, rows - 1) or c in (0, cols - 1) or (r % 5 == 0 and c % 7 != 3)
                             or (c % 9 == 0 and r % 4 != 2) else ("~" if (r * 7 + c) % 23 == 0 else ".")
                             for c in range(cols)))
    lay = make_layout("Busy", gtype, px, cols, rows, cells, offset=offset)
    lay.levels[0]["heights"] = ["".join("1" if (c // 3 + r // 3) % 4 == 0 and cells[r][c] == "." else "0"
                                        for c in range(cols)) for r in range(rows)]
    return lay


def assert_closed(mesh, what=""):
    res = meshcheck.manifold(mesh)
    assert res.ok, (what, res)
    assert print3d.mesh_volume(mesh) > 0


def covered(tiles):
    seen = {}
    for t in tiles:
        for cell in t.cells:
            assert cell not in seen, f"{cell} is in {seen[cell]} and {t.name}"
            seen[cell] = t.name
    return seen


# ---- the mesh builder -----------------------------------------------------------------------------

def test_random_heightfields_are_closed_with_the_exact_volume():
    rng = np.random.default_rng(7)
    zv = np.array([0.0, 3.0, 7.5, 28.0, 53.4])
    for _ in range(150):
        ny, nx = rng.integers(1, 14, 2)
        z = print3d.fix_checkerboards(rng.integers(0, len(zv), (ny, nx)))
        if z.max() == 0:
            continue
        mesh = print3d.heightfield_mesh(z, zv, 0.5)
        assert_closed(mesh)
        assert print3d.mesh_volume(mesh) == pytest.approx(zv[z].sum() * 0.25, rel=1e-6)


def test_a_checkerboard_would_share_an_edge_four_ways_and_is_fixed_by_lowering():
    z = np.array([[2, 1], [1, 2]])
    assert meshcheck.manifold(print3d.heightfield_mesh(z, [0, 3, 28], 0.5)).nonmanifold_edges > 0
    fixed = print3d.fix_checkerboards(z)
    assert (fixed <= z).all() and fixed.sum() == z.sum() - 1          # one pixel lowered, nothing added
    assert_closed(print3d.heightfield_mesh(fixed, [0, 3, 28], 0.5))
    z = np.array([[1, 0], [0, 1]])                                     # base pixels touching at a corner
    assert_closed(print3d.heightfield_mesh(print3d.fix_checkerboards(z), [0, 3], 0.5))


def test_merged_faces_stay_small_and_have_no_t_junctions():
    z = np.zeros((40, 40), dtype=np.int64)
    z[2:38, 2:38] = 1
    z[2:38, 18:21] = 2                    # a wall across the slab
    z[10:12, 2:38] = 2                    # and one the other way
    mesh = print3d.heightfield_mesh(z, [0, 3, 28], 0.5)
    assert_closed(mesh)
    assert len(mesh.indices) < 200        # 1600 pixels, but merged rectangles


@pytest.mark.parametrize("gtype,offset", [("square", "odd"), ("hex-flat", "odd"), ("hex-flat", "even"),
                                          ("hex-pointy", "odd"), ("hex-pointy", "even")])
def test_cells_at_matches_grid_cell_at(gtype, offset):
    g = Grid(gtype, 70, 7, 5, offset)
    rng = np.random.default_rng(3)
    w, h = g.size_px
    x, y = rng.uniform(-10, w + 10, 3000), rng.uniform(-10, h + 10, 3000)
    c, r = print3d.cells_at(g, x, y)
    for i in range(len(x)):
        want = g.cell_at(x[i], y[i])
        assert (None if c[i] < 0 else (int(c[i]), int(r[i]))) == want


# ---- tiles ----------------------------------------------------------------------------------------

def test_a_6_by_4_room_is_one_closed_tile_that_fits():
    tiles = print3d.build_print_tiles(room(6, 4), None)
    assert [t.name for t in tiles] == ["tile_1_1"]
    t = tiles[0]
    assert_closed(t.mesh)
    assert len(t.cells) == 24
    sx, sy, sz = t.size_mm
    assert sx <= USABLE and sy <= USABLE
    assert sx == pytest.approx(6 * CELL + 4.0, abs=0.6) and sy == pytest.approx(4 * CELL + 4.0, abs=0.6)
    assert sz == pytest.approx(BASE + WALL)
    assert t.volume_mm3 == pytest.approx(print3d.mesh_volume(t.mesh), rel=1e-6)


@pytest.mark.parametrize("gtype", ["square", "hex-flat", "hex-pointy"])
def test_a_30_by_20_map_tiles_fit_cover_every_cell_once_and_are_closed(gtype):
    lay = busy(30, 20, gtype)
    tiles = print3d.build_print_tiles(lay, None, bed=(220, 220))
    assert len(tiles) > 1
    seen = covered(tiles)
    assert len(seen) == 30 * 20
    for t in tiles:
        assert t.size_mm[0] <= USABLE + 1e-6 and t.size_mm[1] <= USABLE + 1e-6, t.name
        assert_closed(t.mesh, t.name)


def test_hex_pointy_tiling_covers_every_cell_once_with_no_tile_under_a_cell():
    g = Grid("hex-pointy", 70, 23, 17)
    lay = room(23, 17, "hex-pointy")
    tiles = print3d.build_print_tiles(lay, None)
    assert len(covered(tiles)) == 23 * 17
    cw, ch = CELL, CELL * 2 / 3 ** 0.5
    for t in tiles:
        assert t.cols[1] - t.cols[0] >= 1 and t.rows[1] - t.rows[0] >= 1
        assert t.size_mm[0] >= cw and t.size_mm[1] >= ch
        assert_closed(t.mesh, t.name)
    widths = {t.cols[1] - t.cols[0] for t in tiles}
    assert max(widths) - min(widths) <= 1                      # the cells are shared out evenly
    assert g.cols == 23


def test_hex_flat_tiles_are_closed_and_follow_the_zigzag():
    lay = busy(25, 18, "hex-flat")
    tiles = print3d.build_print_tiles(lay, None)
    assert len(covered(tiles)) == 25 * 18
    for t in tiles:
        assert_closed(t.mesh, t.name)
    ras = print3d.level_raster(lay, None)
    g = lay.grid
    # every pixel of a cell with a floor (away from walls) belongs to the tile holding that cell
    by_cell = {cell: i for i, t in enumerate(ras.tiles) for cell in
               [(c, r) for r in range(t[3][0], t[3][1]) for c in range(t[2][0], t[2][1])]}
    for (c, r), ti in list(by_cell.items())[::7]:
        if lay.levels[0]["cells"][r][c] == "#":
            continue
        x, y = g.center(c, r)
        assert ras.owner_at(x, y) == ti


def test_bed_too_small_for_one_cell_is_refused():
    with pytest.raises(print3d.PrintError, match="does not fit|more than"):
        print3d.build_print_tiles(room(3, 3), None, bed=(30, 30))


# ---- what is built --------------------------------------------------------------------------------

def test_doors_are_gaps_windows_sills_secret_doors_walls():
    lay = dungeon()
    px = lay.grid.px
    ras = print3d.level_raster(lay, None)
    into = 3.0                                                        # map px into the room, inside the wall
    assert ras.height_at(4 * px, 2 * px + into) == pytest.approx(BASE)                 # door: a gap
    assert ras.height_at(5.3 * px, 2 * px + into) == pytest.approx(BASE + WALL)        # the wall beside it
    assert ras.height_at(11 * px, 2 * px + into) == pytest.approx(BASE + 0.3 * WALL)   # window: the sill
    assert ras.height_at(3 * px, 8 * px - into) == pytest.approx(BASE + WALL)          # secret door: a wall
    assert ras.height_at(12 * px - into, 5.5 * px) == pytest.approx(BASE)              # open door: a gap
    assert ras.height_at(4 * px, 4.5 * px) == pytest.approx(BASE)                      # the floor
    for t in print3d.build_print_tiles(lay, None):
        assert_closed(t.mesh, t.name)


def test_closed_doors_are_gaps_too():
    lay = dungeon()
    px = lay.grid.px
    w = next(w for w in lay.levels[0]["walls"] if w["kind"] == "door" and not w.get("open"))
    mx, my = (w["a"][0] + w["b"][0]) / 2, (w["a"][1] + w["b"][1]) / 2
    assert print3d.level_raster(lay, None).height_at(mx, my + 2) == pytest.approx(BASE)
    assert px == 70


def test_terrain_walls_are_lips():
    cells = ["......", "..~~..", "......"]
    lay = make_layout("Pond", "square", 70, 6, 3, cells)
    assert any(w["kind"] == "terrain" for w in lay.levels[0]["walls"])
    ras = print3d.level_raster(lay, None)
    assert ras.height_at(2.5 * 70, 1 * 70 - 2) == pytest.approx(BASE + WALL * 0.5 / 3)


@pytest.mark.parametrize("generator,top", [("outdoor wilds", BASE + WALL * 0.5 / 3),
                                           ("district", BASE + WALL * 0.5 / 3),
                                           ("dungeon", BASE + WALL)])
def test_map_border_walls_are_lips_on_outdoor_and_district_maps(generator, top):
    lay = room(5, 4, generator=generator)
    ras = print3d.level_raster(lay, None)
    assert ras.height_at(2.5 * 70, 1.0) == pytest.approx(top)            # on the top border wall
    assert ras.height_at(-2.0, 2 * 70) == pytest.approx(top)             # half of it hangs off the map
    tiles = print3d.build_print_tiles(lay, None)
    assert tiles[0].size_mm[2] == pytest.approx(top, abs=1e-3)            # heights are kept to the micrometre


def test_heights_steps_raise_the_floor_by_the_cell_size_or_step_mm():
    lay = room(6, 4)
    lay.levels[0]["heights"] = ["000000", "012000", "000000", "000000"]
    ras = print3d.level_raster(lay, None)
    assert ras.height_at(1.5 * 70, 1.5 * 70) == pytest.approx(BASE + CELL)
    assert ras.height_at(2.5 * 70, 1.5 * 70) == pytest.approx(BASE + 2 * CELL)
    assert ras.height_at(4.5 * 70, 2.5 * 70) == pytest.approx(BASE)
    ras = print3d.level_raster(lay, None, step_mm=5.0)
    assert ras.height_at(2.5 * 70, 1.5 * 70) == pytest.approx(BASE + 10.0)
    tiles = print3d.build_print_tiles(lay, None, step_mm=5.0)
    assert_closed(tiles[0].mesh)


def test_rock_is_a_wall_block_only_next_to_a_floor_and_void_is_nothing():
    cells = ["#" * 8 for _ in range(8)]
    cells[0] = "." + "#" * 7
    lay = make_layout("Rock", "square", 70, 8, 8, cells)
    lay.data["legend"]["void"] = " "
    lay.levels[0]["cells"][7] = "#" * 6 + "  "
    ras = print3d.level_raster(lay, None)
    c = lambda col, row: ((col + 0.5) * 70, (row + 0.5) * 70)  # noqa: E731
    assert ras.height_at(*c(1, 1)) == pytest.approx(BASE + WALL)          # diagonal to the floor
    assert ras.height_at(*c(1, 0)) == pytest.approx(BASE + WALL)
    assert ras.height_at(*c(2, 0)) == pytest.approx(BASE)                 # deeper rock: base only
    assert ras.height_at(*c(5, 5)) == pytest.approx(BASE)
    assert ras.height_at(*c(7, 7)) == 0.0                                 # void: nothing
    assert ras.owner_at(*c(7, 7)) == -1
    assert_closed(print3d.build_print_tiles(lay, None)[0].mesh)


def test_a_wall_on_a_tile_boundary_is_built_once_by_the_first_tile():
    lay = room(16, 4)
    lay.levels[0]["walls"].append({"a": [8 * 70, 0], "b": [8 * 70, 4 * 70], "kind": "wall", "open": False})
    tiles = print3d.build_print_tiles(lay, None)
    assert [t.name for t in tiles] == ["tile_1_1", "tile_1_2"]
    assert [t.cols for t in tiles] == [(0, 8), (8, 16)]
    ras = print3d.level_raster(lay, None)
    x = 8 * 70
    half_px = 2.0 / (CELL / 70)                                           # 2 mm in map px
    assert ras.owner_at(x - 2, 2 * 70) == 0 and ras.owner_at(x + 2, 2 * 70) == 0     # both halves: tile 1
    assert ras.height_at(x + 2, 2 * 70) == pytest.approx(BASE + WALL)
    assert ras.owner_at(x + half_px + 2, 2 * 70) == 1                                # the neighbour's floor
    assert ras.height_at(x + half_px + 2, 2 * 70) == pytest.approx(BASE)
    a, b = tiles
    assert a.origin_mm[0] + a.size_mm[0] == pytest.approx(8 * CELL + 2.0, abs=0.6)   # stands over the line
    gap = 2 * print3d.CLEARANCE_MM                                        # both sides of the seam set back
    assert b.origin_mm[0] == pytest.approx(a.origin_mm[0] + a.size_mm[0] + gap, abs=1e-3)  # floor cut back
    # a wall that crosses the boundary splits along the cell line
    lay = room(16, 4)
    lay.levels[0]["walls"].append({"a": [4 * 70, 2 * 70], "b": [12 * 70, 2 * 70], "kind": "wall", "open": False})
    ras = print3d.level_raster(lay, None)
    assert ras.owner_at(x - 1, 2 * 70) == 0 and ras.owner_at(x + 1, 2 * 70) == 1
    for t in print3d.build_print_tiles(lay, None):
        assert_closed(t.mesh, t.name)


def test_every_pixel_has_at_most_one_tile_and_tiles_do_not_overlap():
    lay = busy(30, 20)
    ras = print3d.level_raster(lay, None)
    assert ras.owner.min() >= -1 and ras.owner.max() < len(ras.tiles)
    assert ((ras.owner >= 0) == (ras.height > 0)).all()


# ---- the export -----------------------------------------------------------------------------------

def stl_files(folder):
    return sorted(p.name for p in folder.glob("*.stl"))


def test_export_writes_closed_tiles_and_print_md(tmp_path, capsys):
    lay = busy(30, 20)
    path = save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_export(path, "--to", "stl", "--out", out) == 0
    text = capsys.readouterr().out
    folder = out / "stl"
    names = stl_files(folder)
    assert len(names) == 12 and "tile_1_1.stl" in names and "tile_3_4.stl" in names
    for n in names:
        assert f"output {(folder / n).resolve()}" in text
        p, f = stl.read_stl(folder / n)
        from tmaps.gltf import Mesh
        mesh = Mesh(positions=p, normals=np.zeros_like(p), uvs=None, colors=None, indices=f)
        assert_closed(mesh, n)
        size = p.max(axis=0) - p.min(axis=0)
        assert size[0] <= USABLE and size[1] <= USABLE and p.min(axis=0)[2] == 0
        assert (folder / n).stat().st_size < 20_000_000
    md = (folder / "PRINT.md").read_text(encoding="utf-8")
    for want in ("| Cell size | 25.4 mm", "| Wall height | 25 mm", "| Step height | 25.4 mm",
                 "| Base thickness | 3 mm", "220 x 220 mm", "## Tile map", "| row 3 |", "tile_3_4",
                 "first in reading order"):
        assert want in md, want
    assert (folder / export.OWNED_LIST).is_file()


def test_a_30_by_20_hex_map_stays_small(tmp_path):
    lay = busy(30, 20, "hex-pointy")
    path = save(lay, tmp_path)
    assert run_export(path, "--to", "stl", "--out", tmp_path / "out") == 0
    sizes = [p.stat().st_size for p in (tmp_path / "out" / "stl").glob("*.stl")]
    assert len(sizes) > 1 and max(sizes) < 20_000_000


def test_cell_mm_bed_and_step_mm_flags(tmp_path, capsys):
    lay = room(12, 6)
    lay.levels[0]["heights"] = ["0" * 12, "001100000000", *["0" * 12] * 4]
    path = save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_export(path, "--to", "stl", "--cell-mm", "20", "--bed", "300x200", "--step-mm", "4",
                      "--out", out) == 0
    assert stl_files(out / "stl") == ["tile_1_1.stl"]
    md = (out / "stl" / "PRINT.md").read_text(encoding="utf-8")
    assert "| Cell size | 20 mm" in md and "| Step height | 4 mm" in md and "300 x 200 mm" in md
    p, _ = stl.read_stl(out / "stl" / "tile_1_1.stl")
    k = 20 / CELL                                                           # base and walls scale with the cell
    assert p[:, 0].max() == pytest.approx(12 * 20 + 4.0 * k, abs=0.6)
    assert p[:, 2].max() == pytest.approx((BASE + WALL) * k, abs=1e-3)      # the border walls
    assert np.isclose(p[:, 2], BASE * k + 4, atol=1e-3).any()               # the raised floor: one 4 mm step
    # a smaller bed: more tiles; the old ones are removed (unchanged since the export wrote them)
    assert run_export(path, "--to", "stl", "--bed", "150x150", "--out", out) == 0
    assert len(stl_files(out / "stl")) > 1
    capsys.readouterr()
    for bad in (["--bed", "220"], ["--bed", "0x10"], ["--cell-mm", "0"], ["--cell-mm", "nan"], ["--step-mm", "-1"]):
        assert run_export(path, "--to", "stl", *bad, "--out", tmp_path / "bad") == 1, bad
    assert run_export(path, "--to", "glb", "--cell-mm", "20", "--out", tmp_path / "bad") == 1
    assert "for --to stl only" in capsys.readouterr().out
    assert run_export(path, "--to", "stl", "--level", "all", "--out", tmp_path / "bad") == 1
    assert not (tmp_path / "bad").exists() or not any((tmp_path / "bad").rglob("*.stl"))
    assert run_export(path, "--to", "stl", "--bed", "25x25", "--out", tmp_path / "bad") == 1
    assert "use a smaller --cell-mm or a bigger --bed" in capsys.readouterr().out


def test_a_two_level_building_prints_one_level_per_run_in_its_own_folder(tmp_path, capsys):
    lay = dungeon(levels=2)
    lay.levels[1]["walls"] = [w for w in lay.levels[1]["walls"] if w["kind"] != "window"]
    path = save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_export(path, "--to", "stl", "--out", out) == 0
    text = capsys.readouterr().out
    assert "stl: note: printing level L1 (one level per run); for the others run again with --level L2" in text
    assert stl_files(out / "stl" / "L1") == ["tile_1_1.stl", "tile_1_2.stl", "tile_2_1.stl", "tile_2_2.stl"]
    assert run_export(path, "--to", "stl", "--level", "L2", "--out", out) == 0
    assert len(stl_files(out / "stl" / "L2")) == 4
    assert len(stl_files(out / "stl" / "L1")) == 4                     # the other level's run is kept
    assert "Level `L2`" in (out / "stl" / "L2" / "PRINT.md").read_text(encoding="utf-8")
    assert (out / "stl" / "L1" / "tile_1_1.stl").read_bytes() == (out / "stl" / "L2" / "tile_1_1.stl").read_bytes()
    assert (out / "stl" / "L1" / "tile_1_2.stl").read_bytes() != (out / "stl" / "L2" / "tile_1_2.stl").read_bytes()


def test_all_does_not_include_stl(tmp_path):
    lay = dungeon()
    path = save(lay, tmp_path)
    assert "stl" in export.EXTRA_TARGETS and "stl" not in export.TARGETS
    assert run_export(path, "--to", "all", "--allow-no-art", "--out", tmp_path / "out") == 0
    assert not (tmp_path / "out" / "stl").exists()


def break_one_tile(monkeypatch, name="tile_1_2"):
    real = print3d.build_print_tiles

    def broken(*a, **k):
        tiles = real(*a, **k)
        for t in tiles:
            if t.name == name:
                t.mesh.indices = t.mesh.indices[1:]                 # one face removed
        return tiles

    monkeypatch.setattr(print3d, "build_print_tiles", broken)


def test_a_broken_tile_without_blender_exits_1_naming_it_and_writes_nothing(tmp_path, monkeypatch, capsys):
    lay = dungeon()
    path = save(lay, tmp_path)
    out = tmp_path / "out"
    assert run_export(path, "--to", "stl", "--out", out) == 0
    before = {p.name: p.read_bytes() for p in (out / "stl").iterdir()}
    capsys.readouterr()
    break_one_tile(monkeypatch)
    monkeypatch.setattr(tools, "blender", lambda: None)
    assert run_export(path, "--to", "stl", "--out", out) == 1
    text = capsys.readouterr().out
    assert "stl: tile_1_2 is not a closed solid (3 open edges)" in text
    assert "this step needs Blender; run Setup-Tabletop.ps1 -Plan -Blender" in text
    assert "so it could not be repaired" in text and "nothing was written" in text
    assert {p.name: p.read_bytes() for p in (out / "stl").iterdir()} == before
    assert [p.name for p in out.iterdir()] == ["stl"]                  # no staging folder left behind
    assert run_export(path, "--to", "stl", "--out", tmp_path / "fresh") == 1
    assert not (tmp_path / "fresh" / "stl").exists()


def test_a_failed_blender_repair_also_exits_1(tmp_path, monkeypatch, capsys):
    lay = room(2, 1)
    path = save(lay, tmp_path)
    break_one_tile(monkeypatch, "tile_1_1")
    monkeypatch.setattr(tools, "blender", lambda: tmp_path / "blender.exe")
    import subprocess

    monkeypatch.setattr(tools, "run_blender", lambda *a, **k: subprocess.CompletedProcess([], 1, "", "boom"))
    assert run_export(path, "--to", "stl", "--out", tmp_path / "out") == 1
    assert "tile_1_1 is not a closed solid" in capsys.readouterr().out
    assert not (tmp_path / "out" / "stl").exists()


def test_a_repair_that_loses_the_solid_is_refused(tmp_path, monkeypatch, capsys):
    lay = room(2, 1)
    path = save(lay, tmp_path)
    break_one_tile(monkeypatch, "tile_1_1")
    cube = print3d.heightfield_mesh(np.ones((2, 2), dtype=np.int64), [0, 1.0], 1.0)   # closed, but tiny
    monkeypatch.setattr(print3d, "repair_with_blender", lambda tile, work: (cube, ""))
    assert run_export(path, "--to", "stl", "--out", tmp_path / "out") == 1
    assert "so it was not used" in capsys.readouterr().out


def test_blender_repairs_a_broken_tile(tmp_path, monkeypatch, capsys):
    if tools.blender() is None:
        pytest.skip("no Blender on this machine")
    lay = room(1, 1)
    path = save(lay, tmp_path)
    break_one_tile(monkeypatch, "tile_1_1")
    assert run_export(path, "--to", "stl", "--out", tmp_path / "out") == 0
    text = capsys.readouterr().out
    assert "tile_1_1 was not a closed solid (3 open edges); repaired with Blender" in text
    p, f = stl.read_stl(tmp_path / "out" / "stl" / "tile_1_1.stl")
    from tmaps.gltf import Mesh
    assert_closed(Mesh(positions=p, normals=np.zeros_like(p), uvs=None, colors=None, indices=f))
    assert "(repaired)" in (tmp_path / "out" / "stl" / "PRINT.md").read_text(encoding="utf-8")


def test_a_60_by_40_map_exports_in_under_30_seconds(tmp_path):
    cols, rows = 60, 40
    cells = []
    for r in range(rows):
        cells.append("".join("#" if r in (0, rows - 1) or c in (0, cols - 1) or (r % 6 == 0 and c % 9 != 0)
                             else ("," if (r + c) % 7 else "~") for c in range(cols)))
    lay = make_layout("Big", "square", 140, cols, rows, cells)
    lay.levels[0]["heights"] = ["".join("1" if (c // 4 + r // 4) % 3 == 0 else "0" for c in range(cols))
                                for r in range(rows)]
    path = save(lay, tmp_path)
    t0 = time.perf_counter()
    assert run_export(path, "--to", "stl", "--out", tmp_path / "out") == 0
    assert time.perf_counter() - t0 < 30
    assert len(stl_files(tmp_path / "out" / "stl")) == 40


# ---- fix round 1 ----------------------------------------------------------------------------------

def read_mesh(path):
    from tmaps.gltf import Mesh

    p, f = stl.read_stl(path)
    return Mesh(positions=p, normals=np.zeros_like(p), uvs=None, colors=None, indices=f)


def two_rooms():
    """Two rooms on one row of cells, cut apart by void."""
    from tmaps import layout as layout_mod
    from tmaps import walls as walls_mod

    cells = ["....." + "   " + "...." for _ in range(3)]
    legend = {"stone-floor": ".", "void": " "}
    g = Grid("square", 70, 12, 3)
    data = {"version": 1, "name": "Two rooms",
            "grid": {"type": "square", "px": 70, "cols": 12, "rows": 3, "offset": "odd"},
            "legend": legend, "art": {"map": None, "layers": []},
            "levels": [{"id": "L1", "name": "L1", "elevation_ft": 0, "cells": cells,
                        "walls": walls_mod.walls_from_cells(g, cells, legend, layout_mod.materials()),
                        "lights": [], "regions": [], "props": []}]}
    return layout_mod.Layout(data)


@pytest.mark.parametrize("gtype,offset,cols,rows", [
    ("square", "odd", 30, 21), ("hex-flat", "odd", 30, 21), ("hex-flat", "even", 30, 21),
    ("hex-pointy", "odd", 30, 21), ("hex-pointy", "even", 30, 21), ("hex-flat", "odd", 11, 8),
    ("hex-pointy", "even", 11, 8), ("hex-flat", "odd", 60, 40), ("hex-pointy", "odd", 60, 40)])
def test_every_tile_is_exactly_one_connected_piece(gtype, offset, cols, rows):
    """The review's needles: single wall pixels a hex zigzag handed to the wrong tile."""
    tiles = print3d.build_print_tiles(busy(cols, rows, gtype, offset=offset), None)
    assert len(covered(tiles)) == cols * rows
    assert {t.name: t.pieces for t in tiles if t.pieces != 1} == {}
    for t in tiles[:: max(1, len(tiles) // 6)]:
        assert_closed(t.mesh, t.name)


def test_exported_hex_tiles_read_back_as_one_piece_each(tmp_path):
    path = save(busy(30, 21, "hex-pointy"), tmp_path)
    assert run_export(path, "--to", "stl", "--out", tmp_path / "out") == 0
    files = sorted((tmp_path / "out" / "stl").glob("*.stl"))
    assert len(files) > 1
    for f in files:
        m = read_mesh(f)
        assert_closed(m, f.name)
        assert print3d.mesh_pieces(m) == 1, f.name


def test_no_tile_keeps_a_piece_under_4_mm2():
    from scipy import ndimage

    ras = print3d.level_raster(busy(30, 21, "hex-flat"), None)
    res = ras.rp * ras.mm_per_px
    for t in range(len(ras.tiles)):
        lab, _ = ndimage.label(ras.owner == t)
        sizes = np.bincount(lab.reshape(-1))[1:] * res * res
        assert sizes.min() >= print3d.MIN_PIECE_MM2, (t, sorted(sizes)[:3])


def test_a_room_cut_off_by_void_stays_its_own_piece_in_its_own_tile():
    lay = two_rooms()
    tiles = print3d.build_print_tiles(lay, None, bed=(250, 120))
    assert [t.cols for t in tiles] == [(0, 6), (6, 12)]
    assert [t.pieces for t in tiles] == [1, 1]                        # each room stays in its own tile
    tiles = print3d.build_print_tiles(lay, None, bed=(330, 120))
    assert len(tiles) == 1 and tiles[0].pieces == 2                   # both rooms in one tile: two pieces
    assert len(covered(tiles)) == 36


def test_seams_are_set_back_by_the_clearance_and_map_edges_are_not():
    lay = room(16, 4)
    a0, b0 = print3d.build_print_tiles(lay, None, clearance_mm=0)
    a, b = print3d.build_print_tiles(lay, None)                       # default 0.2 mm
    assert print3d.CLEARANCE_MM == 0.2
    assert a.origin_mm[0] == pytest.approx(a0.origin_mm[0], abs=1e-4)  # the map's left edge: not set back
    assert a.size_mm[0] == pytest.approx(a0.size_mm[0] - 0.2, abs=1e-4)  # the seam: set back
    assert a.size_mm[1] == pytest.approx(a0.size_mm[1], abs=1e-4)     # top and bottom are map edges
    assert b.origin_mm[0] == pytest.approx(b0.origin_mm[0] + 0.2, abs=1e-4)
    assert b0.origin_mm[0] == pytest.approx(a0.origin_mm[0] + a0.size_mm[0], abs=1e-4)
    for t in (a, b):
        assert_closed(t.mesh, t.name)
    with pytest.raises(print3d.PrintError, match="clearance_mm"):
        print3d.build_print_tiles(lay, None, clearance_mm=0.3)


def test_hex_seams_with_clearance_stay_closed_and_lose_a_little_volume():
    lay = busy(20, 14, "hex-pointy")
    tiles = print3d.build_print_tiles(lay, None)
    plain = {t.name: t.volume_mm3 for t in print3d.build_print_tiles(lay, None, clearance_mm=0)}
    assert len(tiles) > 1
    for t in tiles:
        assert_closed(t.mesh, t.name)
        assert 0.97 * plain[t.name] < t.volume_mm3 < plain[t.name]


def test_base_and_walls_scale_with_the_cell_unless_given():
    o = print3d.resolve_options(cell_mm=12.7)
    assert o["base_mm"] == pytest.approx(1.5) and o["wall_mm"] == pytest.approx(12.5)
    assert o["wall_thickness_mm"] == pytest.approx(2.0) and o["step_mm"] == pytest.approx(12.7)
    o = print3d.resolve_options(cell_mm=12.7, wall_mm=30, base_mm=2, wall_thickness_mm=3)
    assert (o["wall_mm"], o["base_mm"], o["wall_thickness_mm"]) == (30, 2, 3)
    t = print3d.build_print_tiles(room(4, 3), None, cell_mm=12.7)[0]
    assert t.size_mm[2] == pytest.approx(1.5 + 12.5, abs=1e-3)


def test_print_md_explains_ranges_origins_and_print_settings(tmp_path):
    path = save(room(16, 4), tmp_path)
    assert run_export(path, "--to", "stl", "--out", tmp_path / "out") == 0
    md = (tmp_path / "out" / "stl" / "PRINT.md").read_text(encoding="utf-8")
    for want in ("start at 0", "a negative number means the tile reaches past the map's edge",
                 "Layer height 0.2 mm", "No supports are needed", "brim is optional", "| Seam clearance | 0.2 mm",
                 "0.4 mm gap"):
        assert want in md, want
    assert "| tile_1_1.stl | 0-7, 0-3 |" in md


def test_kept_stale_tiles_are_listed_in_print_md(tmp_path, capsys):
    path = save(room(12, 6), tmp_path)
    out = tmp_path / "out"
    assert run_export(path, "--to", "stl", "--bed", "150x150", "--out", out) == 0
    edited = out / "stl" / "tile_1_2.stl"
    edited.write_bytes(edited.read_bytes() + b"\0" * 50)              # the user changed it
    capsys.readouterr()
    assert run_export(path, "--to", "stl", "--bed", "400x400", "--out", out) == 0
    assert "kept tile_1_2.stl: changed since the last export" in capsys.readouterr().out
    md = (out / "stl" / "PRINT.md").read_text(encoding="utf-8")
    assert "## Kept from an earlier export (changed by you)" in md and "- `tile_1_2.stl`" in md
    assert run_export(path, "--to", "stl", "--bed", "150x150", "--out", tmp_path / "fresh") == 0
    assert "Kept from an earlier export" not in (tmp_path / "fresh" / "stl" / "PRINT.md").read_text(encoding="utf-8")


def test_switching_between_one_level_and_several_cleans_up_by_the_same_rules(tmp_path):
    out = tmp_path / "out"
    path = save(dungeon(levels=1), tmp_path)
    assert run_export(path, "--to", "stl", "--out", out) == 0
    assert len(stl_files(out / "stl")) == 4
    (out / "stl" / "my notes.txt").write_text("mine", encoding="utf-8")
    path = save(dungeon(levels=2), tmp_path)
    assert run_export(path, "--to", "stl", "--out", out) == 0        # L1 by default
    assert stl_files(out / "stl") == []                               # the one-level tiles are gone
    assert len(stl_files(out / "stl" / "L1")) == 4 and (out / "stl" / "my notes.txt").is_file()
    assert run_export(path, "--to", "stl", "--level", "L2", "--out", out) == 0
    assert len(stl_files(out / "stl" / "L1")) == 4 and len(stl_files(out / "stl" / "L2")) == 4
    path = save(dungeon(levels=1), tmp_path)
    assert run_export(path, "--to", "stl", "--out", out) == 0        # back to one level
    assert len(stl_files(out / "stl")) == 4
    assert not (out / "stl" / "L1").exists() and not (out / "stl" / "L2").exists()
    assert (out / "stl" / "my notes.txt").is_file()


def test_repair_guards_volume_bounds_and_size(monkeypatch):
    tile = print3d.build_print_tiles(room(2, 1), None)[0]
    m = tile.mesh
    p = m.positions.astype(np.float64)

    def shaped(q):
        return type(m)(positions=q.astype(np.float32), normals=m.normals, uvs=None, colors=None, indices=m.indices)

    assert print3d._repair_problem(tile, m) == ""
    assert "more than 0.5% off" in print3d._repair_problem(tile, shaped(p * [1.0, 1.0, 1.01]))   # 1 % taller
    assert "moved the tile's bounds" in print3d._repair_problem(tile, shaped(p + [0.6, 0.0, 0.0]))
    monkeypatch.setattr(print3d, "REPAIR_MAX_TRIANGLES", 10)
    assert "triangles, more than the 10" in print3d._repair_problem(tile, m)


def test_blender_repairs_a_whole_room_tile_small_and_exact(tmp_path, monkeypatch, capsys):
    if tools.blender() is None:
        pytest.skip("no Blender on this machine")
    path = save(dungeon(), tmp_path)
    break_one_tile(monkeypatch, "tile_1_1")
    t0 = time.perf_counter()
    assert run_export(path, "--to", "stl", "--out", tmp_path / "out") == 0
    assert time.perf_counter() - t0 < 120
    assert "tile_1_1 was not a closed solid (3 open edges); repaired with Blender" in capsys.readouterr().out
    f = tmp_path / "out" / "stl" / "tile_1_1.stl"
    m = read_mesh(f)
    assert_closed(m)
    assert len(m.indices) <= print3d.REPAIR_MAX_TRIANGLES and f.stat().st_size < 10_000_000
    assert print3d.mesh_pieces(m) == 1


def test_clearance_mm_flag(tmp_path, capsys):
    path = save(room(16, 4), tmp_path)
    assert run_export(path, "--to", "stl", "--clearance-mm", "0", "--out", tmp_path / "a") == 0
    assert run_export(path, "--to", "stl", "--clearance-mm", "0.1", "--out", tmp_path / "b") == 0
    xa = [stl.read_stl(tmp_path / "a" / "stl" / f"tile_1_{c}.stl")[0][:, 0].max() for c in (1, 2)]
    xb = [stl.read_stl(tmp_path / "b" / "stl" / f"tile_1_{c}.stl")[0][:, 0].max() for c in (1, 2)]
    assert xb[0] == pytest.approx(xa[0] - 0.1, abs=1e-4) and xb[1] == pytest.approx(xa[1] - 0.1, abs=1e-4)
    assert "| Seam clearance | 0.1 mm" in (tmp_path / "b" / "stl" / "PRINT.md").read_text(encoding="utf-8")
    capsys.readouterr()
    assert run_export(path, "--to", "stl", "--clearance-mm", "-1", "--out", tmp_path / "c") == 1
    assert run_export(path, "--to", "stl", "--clearance-mm", "0.4", "--out", tmp_path / "c") == 1
    assert "clearance_mm must be under half" in capsys.readouterr().out
    assert run_export(path, "--to", "glb", "--clearance-mm", "0.1", "--out", tmp_path / "c") == 1
    assert "are for --to stl only" in capsys.readouterr().out


# ---- fix round 1: rounded mm values, warnings, numbering note ----------------------------------------------

def test_print_warnings_name_thin_parts_and_many_tiles():
    from tmaps import print3d
    ok = print3d.resolve_options()
    assert print3d.print_warnings(ok, 12) == []
    thin = print3d.resolve_options(cell_mm=5.0)
    said = " ".join(print3d.print_warnings(thin, 12))
    assert "base is 0.59 mm" in said and "walls are 0.79 mm" in said
    assert "101 tiles" in " ".join(print3d.print_warnings(ok, 101)) and print3d.print_warnings(ok, 100) == []


def test_print_warnings_name_a_tiny_or_huge_cell_and_its_rounded_raster():
    from tmaps import print3d
    assert not any("unusual size" in n for n in print3d.print_warnings(print3d.resolve_options(), 12))
    assert not any("unusual size" in n for n in print3d.print_warnings(print3d.resolve_options(cell_mm=5.0), 12))
    tiny = " ".join(print3d.print_warnings(print3d.resolve_options(cell_mm=1.3), 12))
    assert "--cell-mm 1.3 is under 5 mm" in tiny and "rounded to 0.650 mm" in tiny and "2 equal pixels" in tiny
    huge = " ".join(print3d.print_warnings(print3d.resolve_options(cell_mm=150.0), 12))
    assert "--cell-mm 150 is over 100 mm" in huge and "rounded to 0.500 mm" in huge and "300 equal pixels" in huge


def test_print_md_rounds_mm_to_a_tenth_and_explains_the_numbering(tmp_path, capsys):
    path = save(room(12, 6), tmp_path)
    assert run_export(path, "--to", "stl", "--cell-mm", "20", "--out", tmp_path / "o") == 0
    md = (tmp_path / "o" / "stl" / "PRINT.md").read_text(encoding="utf-8")
    assert "| Base thickness | 2.4 mm |" in md and "| Wall thickness | 3.1 mm |" in md
    assert "2.36" not in md and "Tile numbers (tile_ROW_COLUMN) start at 1" in md


def test_a_tiny_cell_size_warns_in_the_export_and_in_print_md(tmp_path, capsys):
    path = save(room(12, 6), tmp_path)
    assert run_export(path, "--to", "stl", "--cell-mm", "5", "--out", tmp_path / "o") == 0
    assert "under 0.8 mm" in capsys.readouterr().out
    assert "under 0.8 mm" in (tmp_path / "o" / "stl" / "PRINT.md").read_text(encoding="utf-8")

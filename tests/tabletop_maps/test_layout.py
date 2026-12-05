import copy
import json
from pathlib import Path

import pytest

import tabletop
from tmaps import layout
from tmaps.grid import Grid

SKILL = Path(__file__).resolve().parents[2] / "skills" / "tabletop-maps"
EXAMPLES = SKILL / "assets" / "examples"
SQUARE = EXAMPLES / "crypt-of-the-pale-lamp.layout.json"
HEX = EXAMPLES / "marsh-road-crossing.layout.json"
BOTH = [SQUARE, HEX]


def fresh(path):
    return layout.Layout(copy.deepcopy(layout.load(path).data))


def errors(lay):
    return [m for m in layout.validate(lay) if not m.startswith("warning: ")]


# ---- the shipped examples -------------------------------------------------

@pytest.mark.parametrize("path", BOTH, ids=lambda p: p.name)
def test_examples_validate_cleanly(path):
    assert layout.validate(layout.load(path)) == []


def test_examples_cover_a_square_and_a_hex_grid():
    assert layout.load(SQUARE).grid.type == "square"
    assert layout.load(HEX).grid.type.startswith("hex")


@pytest.mark.parametrize("path", BOTH, ids=lambda p: p.name)
def test_examples_use_known_materials_and_ship_no_personal_paths(path):
    mats = layout.materials()
    lay = layout.load(path)
    assert set(lay.data["legend"]) <= set(mats)
    assert "\\" not in path.read_text(encoding="utf-8")


def test_materials_file_is_complete():
    mats = layout.materials()
    for needed in ("stone-floor", "wood-floor", "dirt", "grass", "sand", "water", "deep-water", "lava", "rubble",
                   "wall-mass", "void", "roof", "road", "plaza"):
        assert needed in mats
    segs = set()
    for mid, m in mats.items():
        assert set(m) == {"name", "seg_color", "guide_color", "solid", "height"}, mid
        for key in ("seg_color", "guide_color"):
            assert layout.COLOR_RE.match(m[key]), (mid, key)
        assert isinstance(m["solid"], bool) and isinstance(m["height"], (int, float))
        segs.add(m["seg_color"].lower())
    assert len(segs) == len(mats), "segmentation colours must be distinct"


# ---- each fault gives one message naming its location ---------------------------

def _wall(lay, i=0):
    return lay.data["levels"][0]["walls"][i]


def _first_door(lay):
    walls = lay.data["levels"][0]["walls"]
    return next(w for w in walls if w["kind"] == "door")


def f_row_count(lay):
    lay.data["levels"][0]["cells"].pop()


def f_row_length(lay):
    lay.data["levels"][0]["cells"][2] += "."


def f_unknown_char(lay):
    row = lay.data["levels"][0]["cells"][1]
    lay.data["levels"][0]["cells"][1] = row[:3] + "Z" + row[4:]


def f_unknown_material(lay):
    lay.data["legend"]["moon-cheese"] = "M"


def f_wall_outside(lay):
    _wall(lay)["b"] = [99999, 10]


def f_wall_zero(lay):
    _wall(lay)["b"] = list(_wall(lay)["a"])


def f_light_radius(lay):
    lay.data["levels"][0]["lights"][0]["radius_px"] = 0


def f_prop_outside(lay):
    lay.data["levels"][0]["props"][0]["x"] = -50


def f_bad_kind(lay):
    _wall(lay)["kind"] = "portcullis"


def f_region_cell(lay):
    lay.data["levels"][0]["regions"][0]["cells"].append([999, 0])


@pytest.mark.parametrize("fault, pointer", [
    (f_row_count, "/levels/0/cells"),
    (f_row_length, "/levels/0/cells/2"),
    (f_unknown_char, "/levels/0/cells/1"),
    (f_unknown_material, "/legend/moon-cheese"),
    (f_wall_outside, "/levels/0/walls/0"),
    (f_wall_zero, "/levels/0/walls/0"),
    (f_light_radius, "/levels/0/lights/0"),
    (f_prop_outside, "/levels/0/props/0"),
    (f_bad_kind, "/levels/0/walls/0"),
    (f_region_cell, "/levels/0/regions/0/cells"),
])
def test_each_fault_gives_one_message_naming_its_location(fault, pointer):
    lay = fresh(SQUARE)
    fault(lay)
    msgs = layout.validate(lay)
    assert len(msgs) == 1, msgs
    assert msgs[0].startswith(pointer), msgs
    assert not msgs[0].startswith("warning: ")


def test_light_colour_and_intensity_are_checked():
    lay = fresh(SQUARE)
    lay.data["levels"][0]["lights"][0]["color"] = "orange"
    lay.data["levels"][0]["lights"][0]["intensity"] = 1.5
    msgs = layout.validate(lay)
    assert sorted(m.split(":")[0] for m in msgs) == ["/levels/0/lights/0/color", "/levels/0/lights/0/intensity"]


def test_a_rotated_prop_is_checked_by_its_rotated_extent():
    lay = fresh(SQUARE)
    w, h = lay.grid.size_px
    prop = lay.data["levels"][0]["props"][0]
    prop.update(x=w - 100, y=h - 100, w=100, h=100, rot_deg=0)
    assert errors(lay) == []
    prop["rot_deg"] = 45  # the corners swing out past the map edge
    assert [m.split(":")[0] for m in errors(lay)] == ["/levels/0/props/0"]


def test_wall_exactly_on_the_map_edge_is_inside():
    lay = fresh(SQUARE)
    w, h = lay.grid.size_px
    _wall(lay).update(a=[0, 0], b=[w, 0])
    assert errors(lay) == []
    _wall(lay).update(a=[0, h], b=[w, h])
    assert errors(lay) == []


def test_duplicate_ids_and_levels_are_named():
    lay = fresh(SQUARE)
    lay.data["levels"][0]["props"].append(copy.deepcopy(lay.data["levels"][0]["props"][0]))
    msgs = errors(lay)
    assert len(msgs) == 1 and msgs[0].startswith("/levels/0/props/")
    lay = fresh(SQUARE)
    lay.data["levels"].append(copy.deepcopy(lay.data["levels"][0]))
    msgs = errors(lay)
    assert any(m.startswith("/levels/1/id") for m in msgs), msgs


def test_wrong_types_are_reported_not_raised():
    lay = fresh(SQUARE)
    lvl = lay.data["levels"][0]
    lvl["walls"][0] = "nope"
    lvl["walls"][1]["a"] = [1]
    lvl["lights"][0]["radius_px"] = "big"
    lvl["props"][0]["w"] = None
    lvl["regions"][0]["cells"] = [[1, 2, 3]]
    msgs = layout.validate(lay)
    assert len(msgs) == 5, msgs
    assert all(m.startswith("/levels/0/") for m in msgs)


def test_heights_rows_follow_the_cell_shape():
    lay = fresh(HEX)
    assert layout.validate(lay) == []
    lay.data["levels"][0]["heights"][0] += "1"
    msgs = layout.validate(lay)
    assert len(msgs) == 1 and msgs[0].startswith("/levels/0/heights/0")


# ---- doors and windows ------------------------------------------------------------

def test_a_door_on_a_shared_edge_is_clean_and_a_free_standing_one_is_warned():
    lay = fresh(SQUARE)
    door = _first_door(lay)
    assert layout.validate(lay) == []
    door["a"] = [door["a"][0] + 20, door["a"][1]]  # now ends mid-cell
    door["b"] = [door["b"][0] + 20, door["b"][1]]
    msgs = layout.validate(lay)
    assert len(msgs) == 1 and msgs[0].startswith("warning: /levels/0/walls/")
    assert errors(lay) == []


def test_a_door_on_a_diagonal_is_warned_free_standing():
    lay = fresh(SQUARE)
    door = _first_door(lay)
    x, y = door["a"]
    door["b"] = [x + 70, y + 70]
    msgs = layout.validate(lay)
    assert len(msgs) == 1 and msgs[0].startswith("warning: ")


def test_a_door_on_a_hex_edge_between_two_cells_is_clean():
    lay = fresh(HEX)
    grid = lay.grid
    p, q, other = next(e for e in grid.edges(3, 3) if e[2] is not None)
    lay.data["levels"][0]["walls"].append(
        {"a": [p[0], p[1]], "b": [q[0], q[1]], "kind": "door", "open": False})
    assert layout.validate(lay) == []


def test_a_door_on_the_map_border_is_warned():
    lay = fresh(SQUARE)
    lay.data["levels"][0]["walls"].append({"a": [70, 0], "b": [140, 0], "kind": "window", "open": False})
    msgs = layout.validate(lay)
    assert len(msgs) == 1 and msgs[0].startswith("warning: ")


# ---- loading and saving -------------------------------------------------------------

def test_unicode_names_round_trip_through_save_and_load(tmp_path):
    lay = fresh(SQUARE)
    lay.data["name"] = "Grotte des Elfes — 地図 éè \U0001f5fa"
    lay.data["levels"][0]["name"] = "Cave à niveau"
    lay.data["levels"][0]["props"][0]["label"] = "Table de l’aubère 工具"
    lay.data["levels"][0]["regions"][0]["name"] = "Salle éclaboussure"
    out = tmp_path / "my maps" / "gré map.layout.json"
    out.parent.mkdir()
    layout.save(lay, out)
    back = layout.load(out)
    assert back.data == lay.data
    assert "Grotte des Elfes — 地図" in out.read_text(encoding="utf-8")  # not \u-escaped
    assert not out.read_bytes().startswith(b"\xef\xbb\xbf")


def test_save_is_atomic_and_leaves_no_temp_files(tmp_path):
    lay = fresh(SQUARE)
    out = tmp_path / "a.layout.json"
    out.write_text("old", encoding="utf-8")
    layout.save(lay, out)
    assert layout.load(out).data == lay.data
    assert [p.name for p in tmp_path.iterdir()] == ["a.layout.json"]


def test_a_failed_save_keeps_the_old_file(tmp_path):
    lay = fresh(SQUARE)
    out = tmp_path / "keep.layout.json"
    out.write_text("old", encoding="utf-8")
    lay.data["meta"]["seed"] = object()  # not JSON
    with pytest.raises(TypeError):
        layout.save(lay, out)
    assert out.read_text(encoding="utf-8") == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["keep.layout.json"]


def test_load_reads_a_bom(tmp_path):
    out = tmp_path / "bom.layout.json"
    out.write_bytes(b"\xef\xbb\xbf" + SQUARE.read_bytes())
    assert layout.validate(layout.load(out)) == []


@pytest.mark.parametrize("mutate, pointer", [
    (lambda d: d.update(version=2), "/version"),
    (lambda d: d.pop("version"), "/version"),
    (lambda d: d.pop("grid"), "/grid"),
    (lambda d: d["grid"].update(type="octagon"), "/grid"),
    (lambda d: d["grid"].update(px=0), "/grid"),
    (lambda d: d["grid"].update(cols="8"), "/grid"),
    (lambda d: d.update(levels={}), "/levels"),
    (lambda d: d.update(levels=[1]), "/levels/0"),
    (lambda d: d.update(name=""), "/name"),
    (lambda d: d.update(legend=[]), "/legend"),
])
def test_load_raises_layout_error_with_a_location(tmp_path, mutate, pointer):
    data = json.loads(SQUARE.read_text(encoding="utf-8"))
    mutate(data)
    out = tmp_path / "bad.json"
    out.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(layout.LayoutError) as e:
        layout.load(out)
    assert e.value.pointer == pointer
    assert str(e.value).startswith(pointer + ":")


def test_load_errors_on_non_json_and_missing_files(tmp_path):
    bad = tmp_path / "x.json"
    bad.write_text("{nope", encoding="utf-8")
    with pytest.raises(layout.LayoutError) as e:
        layout.load(bad)
    assert e.value.pointer == ""
    with pytest.raises(layout.LayoutError):
        layout.load(tmp_path / "missing.json")


def test_layout_grid_maps_one_to_one_onto_grid():
    lay = layout.load(HEX)
    g = lay.grid
    assert isinstance(g, Grid)
    d = lay.data["grid"]
    assert (g.type, g.px, g.cols, g.rows, g.offset) == (d["type"], d["px"], d["cols"], d["rows"], d["offset"])


# ---- hex row strings ------------------------------------------------------------------

def test_hex_rows_are_indexed_by_column_then_row():
    lay = layout.load(HEX)
    g = lay.grid
    rows = lay.data["levels"][0]["cells"]
    assert len(rows) == g.rows and all(len(r) == g.cols for r in rows)
    ch = {v: k for k, v in lay.data["legend"].items()}
    c, r = g.cols - 1, g.rows - 1  # the far corner exists and has a material
    assert rows[r][c] in ch


# ---- command line ------------------------------------------------------------------------

def test_cli_layout_check_ok(capsys):
    assert tabletop.main(["layout", "check", str(SQUARE)]) == 0
    assert "ok" in capsys.readouterr().out


def test_cli_layout_check_reports_problems_with_exit_1(tmp_path, capsys):
    lay = fresh(SQUARE)
    f_row_count(lay)
    out = tmp_path / "bad.layout.json"
    layout.save(lay, out)
    assert tabletop.main(["layout", "check", str(out)]) == 1
    assert "/levels/0/cells" in capsys.readouterr().out


def test_cli_layout_check_warnings_do_not_fail(tmp_path, capsys):
    lay = fresh(SQUARE)
    door = _first_door(lay)
    door["a"] = [door["a"][0] + 20, door["a"][1]]
    door["b"] = [door["b"][0] + 20, door["b"][1]]
    out = tmp_path / "warn.layout.json"
    layout.save(lay, out)
    assert tabletop.main(["layout", "check", str(out)]) == 0
    assert "warning" in capsys.readouterr().out


def test_cli_layout_check_unreadable_is_exit_1(tmp_path, capsys):
    assert tabletop.main(["layout", "check", str(tmp_path / "nope.json")]) == 1
    assert "nope.json" in capsys.readouterr().out


# ---- fix round 1 -----------------------------------------------------------------------

def _with_wall(a, b, kind):
    lay = fresh(SQUARE)
    lay.data["levels"][0]["walls"].append({"a": a, "b": b, "kind": kind, "open": False})
    return lay


def test_a_two_cell_double_door_on_shared_edges_is_clean():
    assert layout.validate(_with_wall([70, 210], [210, 210], "door")) == []
    assert layout.validate(_with_wall([210, 210], [70, 210], "window")) == []
    assert layout.validate(_with_wall([140, 70], [140, 210], "door")) == []  # vertical, 2 cells


def test_a_door_that_runs_past_the_shared_edges_still_warns():
    msgs = layout.validate(_with_wall([70, 210], [245, 210], "door"))  # ends mid-cell
    assert len(msgs) == 1 and msgs[0].startswith("warning: ")
    # a door on the map border has no shared edge
    msgs = layout.validate(_with_wall([0, 70], [0, 210], "door"))
    assert len(msgs) == 1 and msgs[0].startswith("warning: ")


def test_wall_shorter_than_half_a_pixel_is_an_error():
    msgs = layout.validate(_with_wall([70, 70], [70.4, 70], "wall"))
    assert len(msgs) == 1 and msgs[0].startswith("/levels/0/walls/") and "zero-length" in msgs[0]
    assert layout.validate(_with_wall([70, 70], [70.6, 70], "wall")) == []


def test_legend_character_must_be_printable():
    lay = fresh(SQUARE)
    lay.data["legend"]["lava"] = chr(0)
    msgs = layout.validate(lay)
    assert len(msgs) == 1 and msgs[0].startswith("/legend/lava")

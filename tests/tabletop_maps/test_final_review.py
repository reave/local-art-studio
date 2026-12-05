"""Fixes from the plan-4 final review: per-level paint records, roof's delete rule, art path helper,
anim/roof level ids, anim model, layout check size, engine hardening."""
import hashlib
import json

import pytest
from PIL import Image

import tabletop
from tmaps import engine, layout, profile

from .test_assets import arg, art, roof_layout, water_layout  # noqa: F401  (art is a fixture)
from .test_guides import make_layout
from .test_paint import make_lora, write_layout


def two_level(tmp_path):
    lay = make_layout(levels=2)
    return write_layout(tmp_path, lay)


def paint_cli(lay_path, level, tmp_path, *extra):
    return tabletop.main(["paint", str(lay_path), "--level", level, "--out", str(tmp_path / "maps" / f"{level}.png"),
                          *extra])


def manifest(tmp_path, lay_path):
    assert tabletop.main(["export", str(lay_path), "--to", "generic", "--out", str(tmp_path / "exp")]) == 0
    return json.loads((tmp_path / "exp" / "generic" / "manifest.json").read_text(encoding="utf-8"))


# ---- I1: paint records per level -----------------------------------------------------------------

def test_paint_records_per_level_and_manifest_lists_both(tmp_path, art):
    make_lora(tmp_path, "npcface", "no")
    make_lora(tmp_path, "okstyle", "yes")
    lay_path = two_level(tmp_path)
    assert paint_cli(lay_path, "L1", tmp_path, "--seed", "11", "--lora", "npcface", "--personal") == 0
    assert paint_cli(lay_path, "L2", tmp_path, "--seed", "22", "--lora", "okstyle", "--model", "noobai",
                     "--personal") == 0
    lay = layout.load(lay_path)
    assert layout.errors_of(layout.validate(lay)) == []
    data = lay.data
    assert str(data["levels"][0]["paint"]["seed"]) == "11"
    assert data["levels"][0]["paint"]["loras"] == ["npcface"]
    assert data["levels"][1]["paint"]["loras"] == ["okstyle"] and data["levels"][1]["paint"]["model"] == "noobai"
    assert data["meta"]["paint"] == data["levels"][1]["paint"]          # meta.paint is the last paint
    m = manifest(tmp_path, lay_path)
    got = {(x["kind"], x["id"]): x["commercial_output"] for x in m["models"]}
    assert got[("lora", "npcface")] == "no" and got[("lora", "okstyle")] == "yes"
    assert ("checkpoint", "sdxl_base") in got and ("checkpoint", "noobai") in got
    assert len(m["models"]) == len({(x["kind"], x["id"]) for x in m["models"]})
    used = {x["id"]: x["used_by"] for x in m["models"]}
    assert used["npcface"] == ["L1"] and used["okstyle"] == ["L2"]


def test_roof_writes_the_roof_levels_paint_record(tmp_path, art):
    make_lora(tmp_path, "noncom", "no")
    lay_path = roof_layout(tmp_path)
    assert tabletop.main(["paint", str(lay_path), "--seed", "1", "--lora", "noncom", "--personal",
                          "--out", str(tmp_path / "maps" / "MAP.png")]) == 0
    assert tabletop.main(["roof", str(lay_path), "--seed", "2", "--out-dir", str(tmp_path / "r")]) == 0
    data = layout.load(lay_path).data
    ground, roof_lv = data["levels"][0], data["levels"][1]
    assert ground["paint"]["loras"] == ["noncom"] and str(roof_lv["paint"]["seed"]) == "2"
    assert data["meta"]["paint"] == ground["paint"]            # roof does not replace the ground's record
    assert data["meta"]["paint_roof"] == roof_lv["paint"]
    m = manifest(tmp_path, lay_path)
    assert {(x["kind"], x["id"]): x["commercial_output"] for x in m["models"]}[("lora", "noncom")] == "no"


def test_validate_level_paint_must_be_object_or_null():
    lay = make_layout()
    lay.data["levels"][0]["paint"] = None
    assert layout.errors_of(layout.validate(lay)) == []
    lay.data["levels"][0]["paint"] = {"seed": 1}
    assert layout.errors_of(layout.validate(lay)) == []
    lay.data["levels"][0]["paint"] = "x"
    assert any("/levels/0/paint" in m for m in layout.errors_of(layout.validate(lay)))


# ---- I2: roof deletes only what the previous roofs.json recorded ------------------------------------

def test_roof_keeps_a_users_own_roof_file_and_removes_its_own_stale_ones(tmp_path, art):
    lay_path = roof_layout(tmp_path)
    d = tmp_path / "r"
    d.mkdir()
    Image.new("RGB", (8, 8), (200, 0, 0)).save(d / "roof-9.png")
    assert tabletop.main(["roof", str(lay_path), "--out-dir", str(d)]) == 0
    assert (d / "roof-9.png").is_file()
    entries = json.loads((d / "roofs.json").read_text(encoding="utf-8"))
    for e in entries:
        data = (d / e["file"]).read_bytes()
        assert e["bytes"] == len(data) and e["sha256"] == hashlib.sha256(data).hexdigest()
    # a stale roof-3.png that an earlier run listed is removed on the next run when its bytes are unchanged
    (d / "roof-3.png").write_bytes(b"old roof")
    prev = entries + [{"file": "roof-3.png", "bytes": 8, "sha256": hashlib.sha256(b"old roof").hexdigest()}]
    (d / "roofs.json").write_text(json.dumps(prev), encoding="utf-8")
    assert tabletop.main(["roof", str(lay_path), "--out-dir", str(d)]) == 0
    assert not (d / "roof-3.png").exists() and (d / "roof-9.png").is_file()


def test_roof_keeps_a_listed_stale_file_the_user_changed_or_that_has_no_hash(tmp_path, art):
    lay_path = roof_layout(tmp_path)
    d = tmp_path / "r"
    d.mkdir()
    (d / "roof-3.png").write_bytes(b"edited by hand")
    (d / "roof-4.png").write_bytes(b"no hash recorded")
    (d / "roofs.json").write_text(json.dumps([
        {"file": "roof-3.png", "bytes": 8, "sha256": hashlib.sha256(b"old roof").hexdigest()},
        {"file": "roof-4.png"}]), encoding="utf-8")
    assert tabletop.main(["roof", str(lay_path), "--out-dir", str(d)]) == 0
    assert (d / "roof-3.png").read_bytes() == b"edited by hand" and (d / "roof-4.png").is_file()


def test_roof_ignores_an_unreadable_previous_listing(tmp_path, art):
    lay_path = roof_layout(tmp_path)
    d = tmp_path / "r"
    d.mkdir()
    (d / "roofs.json").write_text("{not json", encoding="utf-8")
    (d / "roof-5.png").write_bytes(b"x")
    assert tabletop.main(["roof", str(lay_path), "--out-dir", str(d)]) == 0
    assert (d / "roof-5.png").is_file()


# ---- M4/M12: anim and roof layers carry a level; anim records its model --------------------------------

def test_roof_layers_carry_the_level_id(tmp_path, art):
    lay_path = roof_layout(tmp_path)
    assert tabletop.main(["roof", str(lay_path), "--out-dir", str(tmp_path / "r")]) == 0
    layers = layout.load(lay_path).data["art"]["layers"]
    assert layers and all(ly["level"] == "roof" for ly in layers)


def test_anim_layer_carries_the_level_and_the_video_model(tmp_path, art):
    lay_path = water_layout(tmp_path)
    assert tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(tmp_path / "L.mp4")]) == 0
    (layer,) = layout.load(lay_path).data["art"]["layers"]
    assert layer["level"] and layer["model"] == "wan"
    assert arg(art.of("animate")[0], "--model") == "wan"


def test_manifest_lists_the_anim_model(tmp_path, art):
    lay_path = water_layout(tmp_path)
    assert tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(tmp_path / "L.mp4")]) == 0
    m = manifest(tmp_path, lay_path)
    entry = [x for x in m["models"] if x["kind"] == "video"]
    assert [x["id"] for x in entry] == ["wan"] and entry[0]["used_by"] == ["anim"]
    assert entry[0]["commercial_output"] == "unknown"      # no local-ai-art catalogue in this test


def test_validate_layer_level_must_be_text():
    lay = make_layout()
    lay.data["art"] = {"map": None, "layers": [{"kind": "roof", "path": "r.png", "x": 0, "y": 0, "w": 5, "h": 5,
                                                "level": "roof"}]}
    assert layout.errors_of(layout.validate(lay)) == []
    lay.data["art"]["layers"][0]["level"] = 3
    assert any("/art/layers/0/level" in m for m in layout.validate(lay))


# ---- M3: layout check prints the image size ---------------------------------------------------------

def test_layout_check_prints_the_size(tmp_path, capsys):
    for gtype in ("square", "hex-flat", "hex-pointy"):
        lay = make_layout(15, 11, 54, gtype)
        p = write_layout(tmp_path, lay)
        assert tabletop.main(["layout", "check", str(p)]) == 0
        out = capsys.readouterr().out
        w, h = lay.grid.size_px
        assert f"size {w}x{h} px ({gtype} 15x11 @ 54)" in out and out.rstrip().endswith("ok")


# ---- engine hardening ----------------------------------------------------------------------------------

def test_art_python_rejects_a_non_object_profile(capsys):
    profile.profile_path("local-ai-art").write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        engine.art_python()
    assert e.value.code == 2 and "local-ai-art" in capsys.readouterr().err

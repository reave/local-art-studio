import json
import re
import tempfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import tabletop
from tmaps import assets, engine, layout
from tmaps.engine import EngineResult

from .test_guides import make_layout
from .test_paint import FakeEngine as PaintFake, gradient, make_lora, write_layout

MESSAGE = engine.MISSING_MESSAGE
RING_GOLD = (0xD4, 0xAF, 0x37)


def arg(call, flag):
    return call[call.index(flag) + 1]


class ArtFake:
    """Stands in for engine.run: txt2img, cutout, animate, repaint, status, guard and licence calls."""

    def __init__(self):
        self.calls = []
        self.fail = {}            # command -> (code, stderr)
        self.video = "wan"        # what `status` reports
        self.guard_code = 0
        self.alpha_clip = True

    def __call__(self, args, quiet=False):
        args = [str(a) for a in args]
        self.calls.append(args)
        cmd = args[0]
        if cmd in self.fail:
            code, err = self.fail[cmd]
            return EngineResult(code, [], "", err)
        if cmd == "status":
            return EngineResult(0, [], f"stack: x  tier: y  video models: {self.video}\n", "")
        if cmd == "guard":
            return EngineResult(self.guard_code, [], "", "")
        if cmd == "license":
            return EngineResult(0, [], "", "")
        if cmd == "txt2img":
            out = Path(arg(args, "--out")) / f"{arg(args, '--name')}_00001.png"
            Image.fromarray(gradient(64, 64)).save(out)
            return EngineResult(0, [out], f"output {out}\n", "")
        if cmd == "cutout":
            folder, name = Path(arg(args, "--out")), arg(args, "--name")
            raw, clean = folder / f"{name}_00001.png", folder / f"{name}_00001_clean.png"
            im = np.zeros((60, 40, 4), np.uint8)
            im[10:50, 5:35] = (200, 30, 30, 255)   # a 30x40 subject with transparent margins
            Image.fromarray(im, "RGBA").save(raw)
            Image.fromarray(im, "RGBA").save(clean)
            return EngineResult(0, [raw, clean], f"output {raw}\noutput {clean}\n", "")
        if cmd == "animate":
            folder = Path(arg(args, "--out"))
            raw, loop = folder / "layer_video.mp4", folder / "layer_video_loop.mp4"
            raw.write_bytes(b"raw")
            loop.write_bytes(b"loop-clip")
            return EngineResult(0, [raw, loop], f"output {raw}\noutput {loop}\n", "")
        if cmd == "repaint":
            src = Image.open(arg(args, "--image"))
            out = Path(arg(args, "--out"))
            Image.fromarray(gradient(*src.size)).save(out)
            return EngineResult(0, [out], f"output {out}\n", "")
        raise AssertionError(f"unexpected engine call {args}")

    def of(self, cmd):
        return [c for c in self.calls if c[0] == cmd]


@pytest.fixture
def art(monkeypatch, tmp_path):
    systmp = tmp_path / "systmp"
    systmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(systmp))
    monkeypatch.setattr(engine, "require_art", lambda: Path("art"))
    fake = ArtFake()
    monkeypatch.setattr(engine, "run", fake)
    fake.systmp = systmp
    return fake


def rgba(path):
    return np.asarray(Image.open(path).convert("RGBA"))


# ---- ring_token -----------------------------------------------------------------------------

def subject(w=80, h=100, alpha=255):
    return Image.fromarray(np.dstack([np.full((h, w), v, np.uint8) for v in (30, 160, 60, alpha)]), "RGBA")


@pytest.mark.parametrize("shape", ["square", "hex-flat", "hex-pointy"])
@pytest.mark.parametrize("d", [70, 140, 63])
def test_ring_token_corners_centre_and_ring(shape, d):
    tok = assets.ring_token(subject(), "gold", d, shape)
    cw, ch = assets.canvas_size(d, shape)
    assert tok.size == (cw, ch) and tok.mode == "RGBA"
    a = np.asarray(tok)
    for x, y in ((0, 0), (cw - 1, 0), (0, ch - 1), (cw - 1, ch - 1)):
        assert a[y, x, 3] == 0
    cx, cy = cw // 2, ch // 2
    assert a[cy, cx, 3] == 255 and tuple(a[cy, cx, :3]) == (30, 160, 60)
    rw = max(2, d / 32)
    xr = round(cw / 2 + d / 2 - rw / 2)          # the middle of the ring on the right
    px = a[ch // 2, xr]
    assert px[3] == 255 and tuple(int(v) for v in px[:3]) == RING_GOLD
    assert a[ch // 2, round(cw / 2 + d / 2) + 2 if cw > d + 3 else cw - 1, 3] in (0, a[ch // 2, cw - 1, 3])


def test_hex_canvas_is_the_bounding_box_and_circle_is_the_inner_circle():
    assert assets.canvas_size(70, "hex-flat") == (81, 70)      # 70 * 2/sqrt(3) = 80.8
    assert assets.canvas_size(70, "hex-pointy") == (70, 81)
    tok = np.asarray(assets.ring_token(subject(), "none", 70, "hex-flat"))
    row = tok[35, :, 3]
    assert row[0] == 0 and row[-1] == 0 and row[40] == 255   # transparent either side of the 70-wide disc
    col = tok[:, 40, 3]
    assert col[0] == 255 and col[-1] == 255                    # touches the flat sides


@pytest.mark.parametrize("ring,want", [("silver", (0xC0, 0xC0, 0xC0)), ("#10ab20", (0x10, 0xAB, 0x20))])
def test_ring_colours(ring, want):
    a = np.asarray(assets.ring_token(subject(), ring, 140))
    assert tuple(int(v) for v in a[70, 140 - 3][:3]) == want


def test_ring_none_has_no_ring_and_subject_reaches_the_edge():
    a = np.asarray(assets.ring_token(subject(), "none", 140))
    assert tuple(a[70, 138][:3]) == (30, 160, 60) and a[70, 138, 3] == 255


def test_ring_edge_is_anti_aliased():
    a = np.asarray(assets.ring_token(subject(), "none", 70))
    assert len(set(a[:, :, 3].ravel().tolist())) > 3          # partial alpha along the circle


def test_ring_width_is_at_least_two_pixels():
    a = np.asarray(assets.ring_token(subject(), "gold", 40))   # 40/32 = 1.25 -> 2 px
    ring_px = [x for x in range(40) if tuple(int(v) for v in a[20, x][:3]) == RING_GOLD and a[20, x, 3] == 255]
    assert 2 <= len(ring_px) <= 6                              # both sides, 2 px each (plus edge blending)


def test_bad_ring_rejected(tmp_path, art):
    code = tabletop.main(["token", "--prompt", "x", "--ring", "purple", "--out", str(tmp_path / "t.png")])
    assert code == 1 and art.calls == []


# ---- token command --------------------------------------------------------------------------

def test_token_prompt_call_sequence_and_size(tmp_path, art, capsys):
    out = tmp_path / "t.png"
    code = tabletop.main(["token", "--prompt", "orc guard", "--seed", "5", "--size", "2", "--out", str(out)])
    assert code == 0
    t2i, cut = art.calls
    assert t2i[0] == "txt2img"
    assert arg(t2i, "--prompt") == "orc guard, portrait bust, facing viewer, plain light grey background"
    assert (arg(t2i, "--model"), arg(t2i, "--size"), arg(t2i, "--seed")) == ("sdxl_base", "1024x1024", "5")
    assert "--lora" not in t2i and "--guard" not in t2i
    assert arg(t2i, "--negative") == "text, letters, numbers, watermark, signature"
    assert cut[0] == "cutout" and "--clean" in cut
    assert Path(arg(cut, "--image")).name == "token_00001.png"
    assert Image.open(out).size == (140, 140)                  # 2 cells * 70 px
    assert f"output {out.resolve()}" in capsys.readouterr().out
    assert list(art.systmp.iterdir()) == []                    # work folder removed


def test_token_hex_grid_and_profile_default(tmp_path, art):
    out = tmp_path / "t.png"
    assert tabletop.main(["token", "--prompt", "x", "--grid", "hex-flat:70", "--out", str(out)]) == 0
    assert Image.open(out).size == (81, 70)
    from tmaps import profile
    profile.save({"default_grid": {"type": "square", "px": 50}})
    out2 = tmp_path / "t2.png"
    assert tabletop.main(["token", "--prompt", "x", "--out", str(out2)]) == 0
    assert Image.open(out2).size == (50, 50)


def test_token_image_without_alpha_runs_only_cutout(tmp_path, art):
    src = tmp_path / "in.png"
    Image.fromarray(gradient(30, 30)).save(src)
    out = tmp_path / "t.png"
    assert tabletop.main(["token", "--image", str(src), "--ring", "none", "--out", str(out)]) == 0
    assert [c[0] for c in art.calls] == ["cutout"]
    assert Path(arg(art.calls[0], "--image")) == src and "--clean" in art.calls[0]


def test_token_image_with_alpha_skips_the_cutout(tmp_path, art):
    src = tmp_path / "in.png"
    subject(60, 60, alpha=255).save(src)
    im = np.asarray(Image.open(src)).copy()
    im[:5, :, 3] = 0                                            # some real transparency
    Image.fromarray(im, "RGBA").save(src)
    out = tmp_path / "t.png"
    assert tabletop.main(["token", "--image", str(src), "--out", str(out)]) == 0
    assert art.calls == [] and out.is_file()


def test_token_needs_exactly_one_source(tmp_path, art):
    assert tabletop.main(["token", "--out", str(tmp_path / "t.png")]) == 1
    assert art.calls == []


def test_token_without_local_ai_art_exits_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(engine, "art_skill", lambda: None)
    code = tabletop.main(["token", "--prompt", "x", "--out", str(tmp_path / "t.png")])
    assert code == 2 and MESSAGE in capsys.readouterr().err


def test_token_engine_exit_5_passes_through_and_leaves_no_file(tmp_path, art):
    art.fail["txt2img"] = (5, "licence")
    out = tmp_path / "t.png"
    assert tabletop.main(["token", "--prompt", "x", "--out", str(out)]) == 5
    assert not out.exists() and [p for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []


def test_token_cutout_failure_leaves_no_file(tmp_path, art):
    art.fail["cutout"] = (1, "boom")
    out = tmp_path / "t.png"
    assert tabletop.main(["token", "--prompt", "x", "--out", str(out)]) == 1
    assert not out.exists()


def test_token_lora_args_are_passed_through(tmp_path, art):
    make_lora(tmp_path, "npc", "yes")
    out = tmp_path / "t.png"
    assert tabletop.main(["token", "--prompt", "x", "--lora", "npc:0.8", "--lora", "npc:0.3", "--out", str(out)]) == 0
    assert [a for i, a in enumerate(art.calls[0]) if art.calls[0][i - 1] == "--lora"] == ["npc:0.8"]   # deduped


def test_token_restricted_lora_is_refused_with_5_before_any_engine_call(tmp_path, art, capsys):
    make_lora(tmp_path, "noncom", "no")
    code = tabletop.main(["token", "--prompt", "x", "--lora", "noncom", "--out", str(tmp_path / "t.png")])
    assert code == 5 and art.calls == []
    assert "noncom" in capsys.readouterr().err


def test_token_personal_allows_a_restricted_lora(tmp_path, art):
    make_lora(tmp_path, "noncom", "no")
    out = tmp_path / "t.png"
    assert tabletop.main(["token", "--prompt", "x", "--lora", "noncom:0.7", "--personal", "--out", str(out)]) == 0
    assert "noncom:0.7" in art.calls[0]


def test_token_guard_check_runs_when_artguard_json_exists_and_a_fail_rolls_back(tmp_path, art):
    (tmp_path / "artguard.json").write_text("{}", encoding="utf-8")
    out = tmp_path / "t.png"
    assert tabletop.main(["token", "--prompt", "x", "--out", str(out)]) == 0
    assert art.of("guard") == [["guard", "check", str(out)]]
    assert all("--guard" not in c for c in art.calls)           # txt2img and cutout do not take it
    first = out.read_bytes()
    art.guard_code = 1
    assert tabletop.main(["token", "--prompt", "x", "--ring", "silver", "--out", str(out)]) == 1
    assert out.read_bytes() == first                            # the rejected file was rolled back


def test_token_without_artguard_json_makes_no_guard_call(tmp_path, art):
    out = tmp_path / "sub" / "t.png"
    assert tabletop.main(["token", "--prompt", "x", "--out", str(out)]) == 0
    assert art.of("guard") == []


# ---- prop -----------------------------------------------------------------------------------

def test_prop_call_sequence_and_footprint(tmp_path, art):
    out = tmp_path / "p.png"
    code = tabletop.main(["prop", "--prompt", "oak table", "--kind", "furniture", "--cells", "2x1", "--seed", "9",
                          "--out", str(out)])
    assert code == 0
    t2i, cut = art.calls
    assert arg(t2i, "--prompt") == "oak table, top-down view, orthographic, single object, plain light grey background"
    assert (arg(t2i, "--model"), arg(t2i, "--size")) == ("sdxl_base", "1024x1024")
    assert cut[0] == "cutout" and "--clean" in cut
    im = Image.open(out)
    assert im.size == (140, 70)
    a = np.asarray(im.convert("RGBA"))
    assert a[0, 0, 3] == 0 and a[35, 70, 3] == 255             # transparent corner, opaque middle
    cols = np.where(a[:, :, 3].any(axis=0))[0]
    assert abs((cols.min() + cols.max()) / 2 - 70) <= 1        # centred


def test_prop_keeps_the_aspect_ratio(tmp_path, art):
    out = tmp_path / "p.png"
    tabletop.main(["prop", "--prompt", "x", "--cells", "3x3", "--out", str(out)])
    a = np.asarray(Image.open(out).convert("RGBA"))[:, :, 3]
    ys, xs = np.where(a > 0)
    w, h = xs.max() - xs.min() + 1, ys.max() - ys.min() + 1
    assert abs(w / h - 30 / 40) < 0.03 and h >= 205            # a 30x40 subject fills the 210 px height


def test_prop_place_writes_a_valid_layout(tmp_path, art):
    lay_path = write_layout(tmp_path)
    out = lay_path.parent / "props" / "table.png"
    args = ["prop", "--prompt", "oak table", "--kind", "furniture", "--cells", "2x1", "--place", str(lay_path),
            "--at", "2,1", "--label", "Long table", "--rot", "0", "--out", str(out)]
    assert tabletop.main(args) == 0
    lay = layout.load(lay_path)
    assert layout.errors_of(layout.validate(lay)) == []
    (p,) = lay.levels[0]["props"]
    assert p == {"id": "furniture-1", "kind": "furniture", "label": "Long table", "x": 105.0, "y": 70.0, "w": 140,
                 "h": 70, "rot_deg": 0.0, "asset": "props/table.png"}      # centre of (2,1) is (175,105)
    out2 = lay_path.parent / "props" / "table2.png"
    assert tabletop.main(args[:-1] + [str(out2), "--at", "4,2", "--label", "x"]) == 0
    ids = [q["id"] for q in layout.load(lay_path).levels[0]["props"]]
    assert ids == ["furniture-1", "furniture-2"]


def test_prop_label_defaults_to_the_kind_and_level_is_selectable(tmp_path, art):
    lay_path = write_layout(tmp_path, levels=2)
    out = lay_path.parent / "t.png"
    assert tabletop.main(["prop", "--prompt", "x", "--kind", "tree", "--place", str(lay_path), "--at", "0,0",
                          "--level", "L2", "--out", str(out)]) == 0
    lay = layout.load(lay_path)
    assert lay.levels[0]["props"] == [] and lay.levels[1]["props"][0]["label"] == "tree"


def test_prop_placed_outside_the_map_exits_1_and_changes_nothing(tmp_path, art):
    lay_path = write_layout(tmp_path)
    before = lay_path.read_bytes()
    out = lay_path.parent / "big.png"
    code = tabletop.main(["prop", "--prompt", "x", "--cells", "4x4", "--place", str(lay_path), "--at", "5,3",
                          "--out", str(out)])
    assert code == 1 and lay_path.read_bytes() == before
    assert not out.exists() and art.calls == []                 # refused before spending a generation


def test_prop_at_a_cell_off_the_grid_exits_1(tmp_path, art):
    lay_path = write_layout(tmp_path)
    before = lay_path.read_bytes()
    assert tabletop.main(["prop", "--prompt", "x", "--place", str(lay_path), "--at", "9,9",
                          "--out", str(lay_path.parent / "p.png")]) == 1
    assert lay_path.read_bytes() == before and art.calls == []


def test_prop_place_needs_at(tmp_path, art):
    lay_path = write_layout(tmp_path)
    assert tabletop.main(["prop", "--prompt", "x", "--place", str(lay_path), "--out", str(tmp_path / "p.png")]) == 1
    assert tabletop.main(["prop", "--prompt", "x", "--at", "1,1", "--out", str(tmp_path / "p.png")]) == 1


def test_prop_engine_failure_leaves_layout_and_file_alone(tmp_path, art):
    lay_path = write_layout(tmp_path)
    before = lay_path.read_bytes()
    art.fail["cutout"] = (1, "boom")
    out = lay_path.parent / "p.png"
    assert tabletop.main(["prop", "--prompt", "x", "--place", str(lay_path), "--at", "1,1", "--out", str(out)]) == 1
    assert lay_path.read_bytes() == before and not out.exists()


def test_prop_exit_5_passes_through(tmp_path, art):
    art.fail["txt2img"] = (5, "licence")
    assert tabletop.main(["prop", "--prompt", "x", "--out", str(tmp_path / "p.png")]) == 5


def test_prop_restricted_lora_refused_then_allowed_with_personal(tmp_path, art):
    make_lora(tmp_path, "noncom", "no")
    out = tmp_path / "p.png"
    assert tabletop.main(["prop", "--prompt", "x", "--lora", "noncom", "--out", str(out)]) == 5
    assert art.calls == []
    assert tabletop.main(["prop", "--prompt", "x", "--lora", "noncom", "--personal", "--out", str(out)]) == 0
    assert "noncom" in art.calls[0]


def test_prop_without_local_ai_art_exits_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(engine, "art_skill", lambda: None)
    assert tabletop.main(["prop", "--prompt", "x", "--out", str(tmp_path / "p.png")]) == 2
    assert MESSAGE in capsys.readouterr().err


def test_prop_unicode_label_and_kind_are_kept(tmp_path, art):
    lay_path = write_layout(tmp_path)
    out = lay_path.parent / "p.png"
    assert tabletop.main(["prop", "--prompt", "x", "--kind", "grande table", "--label", "Épée & café",
                          "--place", str(lay_path), "--at", "1,1", "--out", str(out)]) == 0
    p = layout.load(lay_path).levels[0]["props"][0]
    assert p["id"] == "grande-table-1" and p["label"] == "Épée & café"


# ---- roof -----------------------------------------------------------------------------------

def roof_layout(tmp_path, gtype="square", cols=8, rows=4):
    lay = make_layout(cols, rows, 70, gtype)
    lay.data["legend"]["roof"] = "^"
    cells = ["".join("^" if (r < 2 and c < 3) or (r >= 2 and 5 <= c) else "_" for c in range(cols)) for r in range(rows)]
    lay.data["levels"].append({"id": "roof", "name": "Roof", "elevation_ft": 20, "cells": cells, "walls": [],
                               "lights": [], "regions": [], "props": []})
    assert layout.errors_of(layout.validate(lay)) == []
    return write_layout(tmp_path, lay)


def test_roof_with_no_roof_level_exits_1(tmp_path, art, capsys):
    lay_path = write_layout(tmp_path)
    code = tabletop.main(["roof", str(lay_path), "--out-dir", str(tmp_path / "r")])
    assert code == 1 and art.calls == []
    assert "no roof level: generate the building with --roof" in capsys.readouterr().err


def test_roof_offsets_match_the_footprints(tmp_path, art):
    lay_path = roof_layout(tmp_path)
    d = tmp_path / "r"
    code = tabletop.main(["roof", str(lay_path), "--seed", "4", "--out-dir", str(d)])
    assert code == 0
    (call,) = art.of("repaint")
    assert arg(call, "--seed") == "4"
    roofs = json.loads((d / "roofs.json").read_text(encoding="utf-8"))
    assert [(r["file"], r["x"], r["y"], r["w"], r["h"]) for r in roofs] == \
           [("roof-1.png", 0, 0, 210, 140), ("roof-2.png", 350, 140, 210, 140)]
    assert roofs[0]["cells"] == [[0, 0], [1, 0], [2, 0], [0, 1], [1, 1], [2, 1]]
    for r in roofs:
        im = Image.open(d / r["file"])
        assert im.mode == "RGBA" and im.size == (r["w"], r["h"])
        assert np.asarray(im)[:, :, 3].min() == 255            # a rectangle of whole cells: fully opaque
    full = np.asarray(Image.open(d / "roof-map.png").convert("RGB"))
    assert (np.asarray(Image.open(d / "roof-2.png").convert("RGB")) == full[140:280, 350:560]).all()
    lay = layout.load(lay_path)
    assert layout.errors_of(layout.validate(lay)) == []
    layers = lay.data["art"]["layers"]
    assert [(ly["kind"], ly["path"], ly["x"], ly["y"], ly["w"], ly["h"]) for ly in layers] == \
           [("roof", "../r/roof-1.png", 0, 0, 210, 140), ("roof", "../r/roof-2.png", 350, 140, 210, 140)]


def test_roof_rerun_does_not_duplicate_layers(tmp_path, art):
    lay_path = roof_layout(tmp_path)
    d = tmp_path / "maps" / "r"
    for _ in range(2):
        assert tabletop.main(["roof", str(lay_path), "--out-dir", str(d)]) == 0
    assert len(layout.load(lay_path).data["art"]["layers"]) == 2


@pytest.mark.parametrize("gtype", ["hex-flat", "hex-pointy"])
def test_roof_cutouts_follow_hex_cell_shapes(tmp_path, art, gtype):
    lay_path = roof_layout(tmp_path, gtype)
    d = tmp_path / "r"
    assert tabletop.main(["roof", str(lay_path), "--out-dir", str(d)]) == 0
    for r in json.loads((d / "roofs.json").read_text(encoding="utf-8")):
        a = np.asarray(Image.open(d / r["file"]))[:, :, 3]
        assert a[0, 0] == 0 or a[-1, -1] == 0                    # hex outline leaves transparent corners
        assert a.any() and a.shape == (r["h"], r["w"])


def test_roof_passes_lora_and_gates_it(tmp_path, art):
    make_lora(tmp_path, "noncom", "no")
    lay_path = roof_layout(tmp_path)
    d = tmp_path / "r"
    assert tabletop.main(["roof", str(lay_path), "--lora", "noncom", "--out-dir", str(d)]) == 5
    assert art.calls == [] and not (d / "roofs.json").exists()
    make_lora(tmp_path, "house", "yes")
    assert tabletop.main(["roof", str(lay_path), "--lora", "house:0.6", "--out-dir", str(d)]) == 0
    assert "house:0.6" in art.of("repaint")[0]
    assert tabletop.main(["roof", str(lay_path), "--lora", "noncom", "--personal", "--out-dir", str(d)]) == 0


def test_roof_engine_failure_leaves_layout_and_no_roof_files(tmp_path, art):
    lay_path = roof_layout(tmp_path)
    before = lay_path.read_bytes()
    art.fail["repaint"] = (5, "licence")
    d = tmp_path / "r"
    assert tabletop.main(["roof", str(lay_path), "--out-dir", str(d)]) == 5
    assert lay_path.read_bytes() == before
    assert not list(d.glob("roof-*")) and not (d / "roofs.json").exists()


def test_roof_keeps_the_ground_paint_record(tmp_path, art):
    lay_path = roof_layout(tmp_path)
    assert tabletop.main(["paint", str(lay_path), "--seed", "1", "--out", str(tmp_path / "maps" / "MAP.png")]) == 0
    ground = layout.load(lay_path).data["meta"]["paint"]
    assert tabletop.main(["roof", str(lay_path), "--seed", "2", "--out-dir", str(tmp_path / "r")]) == 0
    meta = layout.load(lay_path).data["meta"]
    assert meta["paint"] == ground and meta["paint_roof"]["seed"] == 2


def test_roof_without_local_ai_art_exits_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(engine, "art_skill", lambda: None)
    lay_path = roof_layout(tmp_path)
    assert tabletop.main(["roof", str(lay_path), "--out-dir", str(tmp_path / "r")]) == 2
    assert MESSAGE in capsys.readouterr().err


# ---- anim -----------------------------------------------------------------------------------

def water_layout(tmp_path, cols=12, rows=10, px=70, gtype="square", with_water=True):
    cells = [("~" * 6 + "." * (cols - 6)) if with_water else "." * cols for _ in range(rows)]
    lay = make_layout(cols, rows, px, gtype, cells=cells)
    size = lay.grid.size_px
    lay_path = write_layout(tmp_path, lay)
    map_path = lay_path.parent / "MAP.png"
    Image.fromarray(gradient(*size)).save(map_path)
    lay.levels[0]["map"] = "MAP.png"
    layout.save(lay, lay_path)
    return lay_path


def test_anim_passes_the_animate_arguments_and_records_the_layer(tmp_path, art, monkeypatch):
    monkeypatch.setattr(assets, "find_ffmpeg", lambda: None)
    lay_path = water_layout(tmp_path)
    out = lay_path.parent / "LAYER.webm"
    assert tabletop.main(["anim", str(lay_path), "--material", "water", "--seed", "3", "--out", str(out)]) == 0
    (call,) = art.of("animate")
    assert arg(call, "--prompt") == "gentle ripples, no camera motion" and "--loop" in call
    assert arg(call, "--seed") == "3"
    lay = layout.load(lay_path)
    (ly,) = lay.data["art"]["layers"]
    assert ly["kind"] == "anim" and ly["material"] == "water" and ly["w"] == ly["h"] == 512
    assert ly["x"] == 0 and 0 <= ly["y"] <= 840 - 512 + 140


def test_anim_tile_is_a_crop_of_the_map_inside_the_water(tmp_path, art, monkeypatch):
    monkeypatch.setattr(assets, "find_ffmpeg", lambda: None)
    seen = {}
    orig = art.__call__

    def spy(args, quiet=False):
        if args[0] == "animate":
            seen["tile"] = np.asarray(Image.open(arg(args, "--image")).convert("RGB")).copy()
        return orig(args, quiet)

    monkeypatch.setattr(engine, "run", spy)
    lay_path = water_layout(tmp_path)
    assert tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(lay_path.parent / "L.webm")]) == 0
    ly = layout.load(lay_path).data["art"]["layers"][0]
    full = gradient(840, 700)
    assert (seen["tile"] == full[ly["y"]:ly["y"] + 512, ly["x"]:ly["x"] + 512]).all()


def test_anim_without_ffmpeg_writes_the_clip_and_a_mask_png(tmp_path, art, monkeypatch, capsys):
    monkeypatch.setattr(assets, "find_ffmpeg", lambda: None)
    lay_path = water_layout(tmp_path)
    out = lay_path.parent / "LAYER.webm"
    assert tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(out)]) == 0
    clip, mask = lay_path.parent / "LAYER.mp4", lay_path.parent / "LAYER.mask.png"
    assert clip.read_bytes() == b"loop-clip" and not out.exists()
    m = np.asarray(Image.open(mask))
    assert m.shape == (512, 512) and set(np.unique(m)) == {0, 255}
    ly = layout.load(lay_path).data["art"]["layers"][0]
    assert (ly["path"], ly["mask"]) == ("LAYER.mp4", "LAYER.mask.png")
    text = capsys.readouterr().out
    assert "no ffmpeg with VP9 alpha" in text and "LAYER.mask.png" in text
    assert layout.errors_of(layout.validate(layout.load(lay_path))) == []
    # the mask is white exactly on the water columns (x < 420 in the map)
    tile_x = ly["x"]
    assert m[0, 0] == (255 if tile_x < 420 else 0) and m[0, 511] == (255 if tile_x + 511 < 420 else 0)


def test_anim_with_ffmpeg_writes_a_masked_webm(tmp_path, art, monkeypatch):
    lay_path = water_layout(tmp_path)
    monkeypatch.setattr(assets, "find_ffmpeg", lambda: "ffmpeg")
    cmds = []

    class Done:
        def __init__(self, code=0, err=""):
            self.returncode, self.stdout, self.stderr = code, "", err

    def fake_tool(cmd, timeout=None):
        cmds.append([str(c) for c in cmd])
        if "-i" in cmd and len(cmd) == 4:   # the size probe
            return Done(1, "  Stream #0:0: Video: h264, yuv420p, 640x640, 16 fps\n")
        Path(cmd[-1]).write_bytes(b"webm-bytes")
        return Done()

    monkeypatch.setattr(assets, "_run_tool", fake_tool)
    out = lay_path.parent / "LAYER.webm"
    assert tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(out)]) == 0
    assert out.read_bytes() == b"webm-bytes" and not (lay_path.parent / "LAYER.mask.png").exists()
    enc = cmds[-1]
    assert "libvpx-vp9" in enc and "yuva420p" in enc and any("alphamerge" in c for c in enc)
    ly = layout.load(lay_path).data["art"]["layers"][0]
    assert ly["path"] == "LAYER.webm" and "mask" not in ly


def test_anim_alpha_webm_failure_falls_back(tmp_path, art, monkeypatch):
    lay_path = water_layout(tmp_path)
    monkeypatch.setattr(assets, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(assets, "apply_alpha_webm", lambda *a, **k: False)
    out = lay_path.parent / "LAYER.webm"
    assert tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(out)]) == 0
    assert (lay_path.parent / "LAYER.mp4").is_file() and (lay_path.parent / "LAYER.mask.png").is_file()


def test_find_ffmpeg_needs_vp9(monkeypatch):
    class Done:
        def __init__(self, text):
            self.returncode, self.stdout, self.stderr = 0, text, ""

    monkeypatch.setattr(assets.shutil, "which", lambda n: "C:/x/ffmpeg.exe")
    monkeypatch.setattr(assets, "_run_tool", lambda cmd: Done(" V....D libvpx-vp9  libvpx VP9"))
    assert assets.find_ffmpeg() == "C:/x/ffmpeg.exe"
    monkeypatch.setattr(assets, "_run_tool", lambda cmd: Done(" V....D libx264"))
    assert assets.find_ffmpeg() is None
    monkeypatch.setattr(assets.shutil, "which", lambda n: None)
    assert assets.find_ffmpeg() is None


def test_anim_without_the_video_group_exits_2_naming_it(tmp_path, art, capsys):
    art.video = "none"
    lay_path = water_layout(tmp_path)
    before = lay_path.read_bytes()
    code = tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(lay_path.parent / "L.webm")])
    assert code == 2 and art.of("animate") == []
    assert "video group" in capsys.readouterr().err and lay_path.read_bytes() == before


def test_anim_passes_through_an_exit_2_from_the_engine(tmp_path, art):
    art.fail["animate"] = (2, "not installed: wan (video group)")
    lay_path = water_layout(tmp_path)
    before = lay_path.read_bytes()
    out = lay_path.parent / "L.webm"
    assert tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(out)]) == 2
    assert lay_path.read_bytes() == before and not out.exists() and not (lay_path.parent / "L.mp4").exists()


def test_anim_maps_comfy_exit_1_for_missing_video_models_to_2(tmp_path, art, capsys):
    art.fail["animate"] = (1, "video model 'wan' is not installed here (installed: none).")
    lay_path = water_layout(tmp_path)
    assert tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(lay_path.parent / "L.webm")]) == 2
    assert "video group" in capsys.readouterr().err


def test_anim_other_engine_failures_pass_through(tmp_path, art):
    art.fail["animate"] = (3, "gpu too small")
    lay_path = water_layout(tmp_path)
    assert tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(lay_path.parent / "L.webm")]) == 3


def test_anim_material_not_on_the_level_exits_1_with_no_engine_call(tmp_path, art, capsys):
    lay_path = water_layout(tmp_path, with_water=False)
    code = tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(lay_path.parent / "L.webm")])
    assert code == 1 and art.calls == []
    assert "water" in capsys.readouterr().err
    code = tabletop.main(["anim", str(lay_path), "--material", "lava", "--out", str(lay_path.parent / "L.webm")])
    assert code == 1 and art.calls == []


def test_anim_needs_a_painted_map(tmp_path, art):
    lay_path = write_layout(tmp_path, make_layout(12, 10, 70, cells=["~" * 12] * 10))
    assert tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(tmp_path / "L.webm")]) == 1
    assert art.calls == []


def test_anim_small_map_uses_the_whole_map(tmp_path, art, monkeypatch):
    monkeypatch.setattr(assets, "find_ffmpeg", lambda: None)
    lay_path = water_layout(tmp_path, cols=6, rows=4)
    assert tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(lay_path.parent / "L.webm")]) == 0
    ly = layout.load(lay_path).data["art"]["layers"][0]
    assert (ly["x"], ly["y"], ly["w"], ly["h"]) == (0, 0, 280, 280)   # min(512, 420, 280)


def test_anim_picks_the_largest_connected_area(tmp_path, art, monkeypatch):
    monkeypatch.setattr(assets, "find_ffmpeg", lambda: None)
    rows = ["." * 12 for _ in range(10)]
    rows = ["~~" + "." * 10 if r < 2 else "." * 12 for r in range(10)]                  # a small pond top-left
    rows = [row[:8] + "~~~~" if 5 <= r else row for r, row in enumerate(rows)]         # a larger one bottom-right
    lay = make_layout(12, 10, 70, cells=rows)
    lay_path = write_layout(tmp_path, lay)
    Image.fromarray(gradient(840, 700)).save(lay_path.parent / "MAP.png")
    lay.levels[0]["map"] = "MAP.png"
    layout.save(lay, lay_path)
    assert tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(lay_path.parent / "L.webm")]) == 0
    ly = layout.load(lay_path).data["art"]["layers"][0]
    assert ly["x"] + 512 > 560 and ly["y"] + 512 > 350                   # covers the bottom-right pond


def test_anim_torch_uses_the_lights_and_fog_the_whole_map(tmp_path, art, monkeypatch):
    monkeypatch.setattr(assets, "find_ffmpeg", lambda: None)
    lay = make_layout(6, 4, 70, lights=[{"x": 100, "y": 100, "radius_px": 60, "color": "#ffaa00", "intensity": 0.8}])
    lay_path = write_layout(tmp_path, lay)
    Image.fromarray(gradient(420, 280)).save(lay_path.parent / "MAP.png")
    lay.levels[0]["map"] = "MAP.png"
    layout.save(lay, lay_path)
    assert tabletop.main(["anim", str(lay_path), "--material", "torch", "--out", str(lay_path.parent / "T.webm")]) == 0
    assert arg(art.of("animate")[0], "--prompt") == "flickering torchlight, no camera motion"
    assert tabletop.main(["anim", str(lay_path), "--material", "fog", "--out", str(lay_path.parent / "F.webm")]) == 0
    assert arg(art.of("animate")[1], "--prompt") == "slow drifting fog, no camera motion"
    plain = write_layout(tmp_path / "x", make_layout(6, 4, 70))
    Image.fromarray(gradient(420, 280)).save(plain.parent / "MAP.png")
    lay2 = layout.load(plain)
    lay2.levels[0]["map"] = "MAP.png"
    layout.save(lay2, plain)
    assert tabletop.main(["anim", str(plain), "--material", "torch", "--out", str(plain.parent / "T.webm")]) == 1


def test_anim_without_local_ai_art_exits_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(engine, "art_skill", lambda: None)
    lay_path = water_layout(tmp_path)
    assert tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(tmp_path / "L.webm")]) == 2
    assert MESSAGE in capsys.readouterr().err


# ---- layout schema --------------------------------------------------------------------------

def test_validate_accepts_roof_and_anim_layers_and_rejects_others():
    lay = make_layout()
    lay.data["art"] = {"map": None, "layers": [
        {"kind": "roof", "path": "r.png", "x": 0, "y": 0, "w": 10, "h": 10},
        {"kind": "anim", "path": "a.webm", "x": 0, "y": 0, "w": 10, "h": 10, "material": "water"}]}
    assert layout.errors_of(layout.validate(lay)) == []
    lay.data["art"]["layers"][0]["kind"] = "sparkle"
    assert any("/art/layers/0/kind" in m for m in layout.validate(lay))


# ---- final fix wave: roof first pass, prop negative ------------------------------------------------

def test_roof_over_1024_px_does_a_first_pass_and_records_it(tmp_path, art):
    lay_path = roof_layout(tmp_path, cols=16, rows=4)           # 1120 px wide
    assert tabletop.main(["roof", str(lay_path), "--seed", "3", "--out-dir", str(tmp_path / "r")]) == 0
    assert len(art.of("repaint")) == 2
    meta = layout.load(lay_path).data["meta"]
    assert meta["paint_roof"]["prepass_command"][0] == "repaint"
    assert "prepass_command" not in meta.get("paint", {})


def test_roof_no_prepass_does_one_pass(tmp_path, art):
    lay_path = roof_layout(tmp_path, cols=16, rows=4)
    assert tabletop.main(["roof", str(lay_path), "--no-prepass", "--out-dir", str(tmp_path / "r")]) == 0
    assert len(art.of("repaint")) == 1
    assert "prepass_command" not in layout.load(lay_path).data["meta"]["paint_roof"]


def test_prop_passes_the_text_and_watermark_negative(tmp_path, art):
    assert tabletop.main(["prop", "--prompt", "oak table", "--kind", "furniture", "--cells", "1x1",
                          "--out", str(tmp_path / "p.png")]) == 0
    neg = arg(art.of("txt2img")[0], "--negative")
    assert neg == assets.ASSET_NEGATIVE and "watermark" in neg and "text" in neg


def test_roof_level_without_a_roof_legend_entry_is_one_definition(tmp_path):
    from tmaps import guides
    lay = make_layout(cols=4, rows=2)
    lay.data["legend"]["void"] = "_"
    lay.data["levels"].append({"id": "roof", "name": "Roof", "elevation_ft": 20, "cells": ["..__", "..__"],
                               "walls": [], "lights": [], "regions": [], "props": []})
    roof_lv = lay.levels[1]
    assert "roof" not in lay.legend
    assert guides.is_roof_level(lay, roof_lv) is True
    assert sorted(c for g in assets.roof_components(lay, roof_lv) for c in g) == sorted(guides.roof_cells(lay, roof_lv))
    # the ground level is neither, and a level not called roof gets no fallback
    assert guides.is_roof_level(lay, lay.levels[0]) is False
    assert assets.roof_components(lay, lay.levels[0]) == []


def test_roof_level_named_with_level_works_without_a_roof_legend_entry(tmp_path, art):
    lay = make_layout(cols=4, rows=2)
    lay.data["legend"]["void"] = "_"
    lay.data["levels"].append({"id": "attic", "name": "Attic", "elevation_ft": 20, "cells": ["..__", "..__"],
                               "walls": [], "lights": [], "regions": [], "props": []})
    lay_path = write_layout(tmp_path, lay)
    d = tmp_path / "r"
    assert tabletop.main(["roof", str(lay_path), "--level", "attic", "--out-dir", str(d)]) == 0
    assert len(json.loads((d / "roofs.json").read_text(encoding="utf-8"))) == 1
    assert "roof seen from directly above" in arg(art.of("repaint")[0], "--prompt")   # painted as a roof
    # without naming it, the same level is a plain level
    assert tabletop.main(["roof", str(lay_path), "--out-dir", str(tmp_path / "r2")]) == 1

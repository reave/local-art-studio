import argparse
import re
import shutil
import sys
import tracemalloc
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import comfy
from lart_art import alpha, repaint


# ------------------------------------------------------------ pure pieces
def test_tile_starts_cover_and_clamp():
    assert repaint.tile_starts(500, 1024, 256) == [0]  # shorter than a tile: one tile
    assert repaint.tile_starts(1024, 1024, 256) == [0]
    s = repaint.tile_starts(2500, 1024, 256)
    assert s[0] == 0 and s[-1] == 2500 - 1024  # the last tile is clamped to the edge
    assert s == sorted(set(s))
    assert all(b - a <= 1024 - 256 for a, b in zip(s, s[1:]))  # every neighbour pair overlaps by >= overlap
    covered = np.zeros(2500, bool)
    for x in s:
        covered[x:x + 1024] = True
    assert covered.all()
    with pytest.raises(ValueError):
        repaint.tile_starts(2000, 256, 256)  # overlap must be below the tile size


def test_ramp_weights_sum_to_one_in_overlap():
    tile, over = 64, 16
    w = repaint.ramp_weights(tile, over)
    assert w.shape == (tile, tile) and w.dtype == np.float32 and w.min() > 0
    row = w[tile // 2]  # a row in the middle: the x profile of one tile
    # a second tile starting at tile-over: its left ramp covers the first tile's right ramp
    total = row[tile - over:] + row[:over]
    np.testing.assert_allclose(total, 1.0, atol=1e-5)
    assert np.isclose(row[over:tile - over], 1.0).all()  # flat in the middle


def _source(h, w, seed=1):
    return np.random.default_rng(seed).integers(0, 256, (h, w, 3), dtype=np.uint8)


def test_blend_identity_when_tiles_equal_source():
    src = _source(300, 500)
    tiles = [(x, y, src[y:y + 128, x:x + 128])
             for y in repaint.tile_starts(300, 128, 32) for x in repaint.tile_starts(500, 128, 32)]
    out = repaint.blend_tiles(tiles, (500, 300), overlap=32)
    assert out.shape == src.shape and out.dtype == np.uint8
    assert np.abs(out.astype(int) - src.astype(int)).max() <= 1


def test_blend_rejects_uncovered_canvas():
    src = _source(64, 64)
    with pytest.raises(ValueError, match="cover"):
        repaint.blend_tiles([(0, 0, src[:32, :32])], (64, 64), overlap=8)


def test_blend_is_memory_bounded():
    """Accumulates into one float32 canvas + one weight canvas, never a full-size array per tile."""
    w, h, t = 3000, 1200, 256
    src = np.zeros((h, w, 3), np.uint8)
    bl = repaint.TileBlender((w, h), overlap=64)
    tracemalloc.start()
    for y in repaint.tile_starts(h, t, 64):
        for x in repaint.tile_starts(w, t, 64):
            bl.add(x, y, src[y:y + t, x:x + t])
    out = bl.result()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert out.shape == (h, w, 3)
    assert peak < 24 * w * h  # 12 B (acc) + 4 B (weights) + 3 B (result) per pixel, plus slack


def test_huge_plate_tiles_count():
    # 12000x5000 at scale 1: the expected number of tiles, from the starts alone (no 60 MP array is built)
    xs, ys = repaint.tile_starts(12000), repaint.tile_starts(5000)
    assert (len(xs), len(ys)) == (16, 7) and xs[-1] == 12000 - 1024 and ys[-1] == 5000 - 1024
    assert repaint.plate_size(12000, 5000, 1.0) == (12000, 5000) and repaint.plate_size(101, 55, 2) == (202, 110)
    with pytest.raises(ValueError, match="megapixel"):
        repaint.plate_size(12000, 5000, 2.0)  # 240 MP: refused up front


def test_text_mask_finds_bright_saturated_glyph():
    img = np.full((120, 200, 3), 20, np.uint8)
    img[40:70, 40:100] = (255, 30, 200)  # a neon sign: bright and saturated, 60x30 px
    img[10:14, 150:154] = (255, 30, 200)  # a speck: too small to be lettering
    img[80:110, 120:190] = (250, 250, 250)  # bright but not saturated
    m = repaint.text_mask(img)
    assert m.dtype == bool and m.shape == img.shape[:2]
    assert m[55, 70] and not m[12, 152] and not m[95, 150] and not m[5, 5]
    assert not repaint.text_mask(np.full((50, 50, 3), 30, np.uint8)).any()  # nothing bright: empty, no error


def test_keep_boxes_pasted():
    dst = np.zeros((60, 80, 3), np.uint8)
    src = np.full((60, 80, 3), 200, np.uint8)
    out = repaint.paste_keep(dst, src, [(10, 10, 40, 40), (50, 30, 200, 200)])  # the second runs off the edge
    assert out is dst
    assert (dst[25, 25] == 200).all() and (dst[50, 70] >= 198).all()  # deep inside a box: the source
    assert (dst[2, 2] == 0).all() and (dst[55, 20] == 0).all()  # well outside: untouched
    with pytest.raises(ValueError, match="box"):
        repaint.paste_keep(dst, src, [(30, 30, 30, 40)])


def test_parse_helpers():
    assert repaint.parse_box("1,2,30,40") == (1, 2, 30, 40)
    assert repaint.parse_tone("10, 20,30") == (10, 20, 30)
    for bad in ("1,2,3", "a,b,c,d", "5,5,2,9"):
        with pytest.raises(ValueError):
            repaint.parse_box(bad)
    for bad in ("1,2", "300,0,0", "x,y,z"):
        with pytest.raises(ValueError):
            repaint.parse_tone(bad)


# ------------------------------------------------------------ plate pipeline (callback stands in for ComfyUI)
def identity(tile, x=0, y=0):
    return tile


def test_alpha_plate_unmix_roundtrip():
    rgba = np.zeros((90, 130, 4), np.uint8)
    rgba[..., :3] = (180, 60, 40)
    rgba[..., 3] = 255
    rgba[:, :30, 3] = 0  # a clear strip
    rgba[:, 30:50, 3] = 128  # semi-transparent glass
    rgba[:, :30, :3] = 0
    res = repaint.repaint_plate(Image.fromarray(rgba), identity, scale=1, tile=64, overlap=16)
    out = res["result"]
    assert out.shape == rgba.shape and (out[..., 3] == rgba[..., 3]).all()
    solid = rgba[..., 3] == 255
    assert np.abs(out[solid][:, :3].astype(int) - rgba[solid][:, :3].astype(int)).max() <= 2
    glass = rgba[..., 3] == 128
    assert np.abs(out[glass][:, :3].astype(int) - [180, 60, 40]).max() <= 4
    assert (out[~(rgba[..., 3] > 0)][:, :3] == 0).all()  # no colour under a clear pixel
    assert res["tiles"].shape == (90, 130, 3)


def test_opaque_and_grey_inputs():
    rgb = _source(40, 56)
    res = repaint.repaint_plate(Image.fromarray(rgb), identity, scale=1, tile=32, overlap=8)
    assert res["result"].shape == (40, 56, 3) and np.abs(res["result"].astype(int) - rgb).max() <= 1
    grey = Image.fromarray(rgb[..., 0], "L")
    res = repaint.repaint_plate(grey, identity, scale=1, tile=32, overlap=8)
    assert res["result"].shape == (40, 56, 3)


def test_fully_transparent_plate_errors():
    with pytest.raises(alpha.AlphaError, match="transparent"):
        repaint.repaint_plate(Image.fromarray(np.zeros((20, 20, 4), np.uint8)), identity, scale=1)
    with pytest.raises(alpha.AlphaError):  # tiny
        repaint.repaint_plate(Image.fromarray(np.full((2, 2, 3), 9, np.uint8)), identity, scale=1)


def test_keep_text_and_boxes_in_pipeline():
    rgb = np.full((96, 128, 3), 25, np.uint8)
    rgb[30:60, 30:90] = (255, 30, 200)
    changed = lambda tile, x, y: np.full_like(tile, 90)  # the "model" repaints everything flat grey
    res = repaint.repaint_plate(Image.fromarray(rgb), changed, scale=1, tile=64, overlap=16,
                                keep_text=True, keep=[(0, 0, 20, 20)])
    out = res["result"]
    assert (out[45, 60] == (255, 30, 200)).all()  # lettering restored from the source
    assert (out[5, 5] == 25).all()  # kept box
    assert (out[80, 100] == 90).all()  # elsewhere: the repaint
    assert res["textmask"] is not None
    plain = repaint.repaint_plate(Image.fromarray(rgb), changed, scale=1, tile=64, overlap=16)
    assert plain["textmask"] is None and (plain["result"][45, 60] == 90).all()  # keep-text is off by default


# ------------------------------------------------------------ commands
@pytest.fixture
def cli(monkeypatch, tmp_path):
    monkeypatch.setattr(comfy, "CONFIG", {"licenses_accepted": {"noobai": "test"}})
    monkeypatch.setattr(comfy, "DEFAULT_OUT", str(tmp_path / "default-out"))
    monkeypatch.setattr(comfy, "require_up", lambda: None)
    staged, graphs_seen, paths = [], [], {}

    def fake_stage(p):
        name = f"claude/staged{len(staged)}_{Path(p).name}"
        keep = tmp_path / "staged" / name.replace("/", "_")  # the command's temp dir goes away afterwards
        keep.parent.mkdir(exist_ok=True)
        shutil.copy(p, keep)
        staged.append(str(keep))
        paths[name] = str(keep)
        return name

    def fake_submit(wf, out, label):
        """'Repaints' by returning the staged init image."""
        graphs_seen.append(wf)
        Path(out).mkdir(parents=True, exist_ok=True)
        dst = Path(out) / f"{label}_result.png"
        Image.open(paths[wf["40"]["inputs"]["image"]]).save(dst)
        return [str(dst)]

    monkeypatch.setattr(comfy, "stage_input", fake_stage)
    monkeypatch.setattr(comfy, "submit", fake_submit)
    return staged, graphs_seen


def ns(**kw):
    d = dict(image=None, prompt="a tag", model=None, scale=1.0, denoise=0.38, tile=64, overlap=16, keep=None,
             keep_text=False, tone="14,12,30", control_tile=False, seed=5, out=None, negative=None, raw=False,
             steps=None, cfg=None)
    d.update(kw)
    return argparse.Namespace(**d)


def save(path, arr):
    Image.fromarray(arr).save(path)
    return str(path)


def test_repaint_command_writes_out_and_tiles(cli, tmp_path, capsys):
    staged, seen = cli
    rgb = _source(80, 100)
    out = tmp_path / "o" / "plate.png"
    comfy.cmd_repaint(ns(image=save(tmp_path / "in.png", rgb), out=str(out)))
    assert len(staged) == len(seen) == 4  # 2 x 2 tiles
    assert np.abs(np.array(Image.open(out)).astype(int) - rgb).max() <= 1
    assert (tmp_path / "o" / "plate.tiles.png").is_file() and not (tmp_path / "o" / "plate.textmask.png").exists()
    assert capsys.readouterr().out.strip().splitlines()[-1] == f"output {out}"
    assert seen[0]["1"]["inputs"]["ckpt_name"]  # the default model is noobai: licence accepted in CONFIG
    assert all(not any(n["class_type"] == "ControlNetLoader" for n in g.values()) for g in seen)


def test_repaint_control_tile_and_model_default_from_profile(cli, tmp_path, monkeypatch):
    staged, seen = cli
    monkeypatch.setitem(comfy.CONFIG, "style_defaults", {"repaint": "sdxl_base"})
    img = save(tmp_path / "in.png", _source(70, 70))
    comfy.cmd_repaint(ns(image=img, out=str(tmp_path / "p.png"), control_tile=True))
    wf = seen[0]
    types = [n["inputs"]["type"] for n in wf.values() if n["class_type"] == "SetUnionControlNetType"]
    assert types == ["tile"]
    assert "base" in wf["1"]["inputs"]["ckpt_name"].lower()  # style_defaults["repaint"] picked sdxl_base
    ctl = next(n for n in wf.values() if n["class_type"] == "LoadImage" and n is not wf["40"])
    assert ctl["inputs"]["image"] == wf["40"]["inputs"]["image"]  # each tile guides itself


def test_repaint_alpha_plate_and_keep_text_sidecar(cli, tmp_path):
    rgba = np.zeros((72, 90, 4), np.uint8)
    rgba[10:60, 10:80] = (30, 40, 50, 255)
    rgba[20:40, 20:50] = (255, 30, 200, 255)
    out = tmp_path / "a.png"
    comfy.cmd_repaint(ns(image=save(tmp_path / "in.png", rgba), out=str(out), keep_text=True, keep=["0,0,5,5"]))
    got = np.array(Image.open(out))
    assert got.shape == rgba.shape and (got[..., 3] == rgba[..., 3]).all()
    assert (tmp_path / "a.textmask.png").is_file()


def test_repaint_errors_before_any_staging(cli, tmp_path, monkeypatch):
    staged, seen = cli
    clear = save(tmp_path / "clear.png", np.zeros((30, 30, 4), np.uint8))
    with pytest.raises(SystemExit, match="transparent"):
        comfy.cmd_repaint(ns(image=clear))
    ok = save(tmp_path / "ok.png", _source(30, 30))
    with pytest.raises(SystemExit, match="--keep"):
        comfy.cmd_repaint(ns(image=ok, keep=["1,2,3"]))
    with pytest.raises(SystemExit, match="--tone"):
        comfy.cmd_repaint(ns(image=ok, tone="1,2"))
    with pytest.raises(SystemExit, match="unknown"):
        comfy.cmd_repaint(ns(image=ok, model="nope"))
    with pytest.raises(SystemExit, match="not found"):
        comfy.cmd_repaint(ns(image=str(tmp_path / "missing.png")))
    monkeypatch.setitem(comfy.CONFIG, "licenses_accepted", {})  # noobai is restricted: exit 5, nothing staged
    with pytest.raises(SystemExit) as e:
        comfy.cmd_repaint(ns(image=ok))
    assert e.value.code == 5
    assert not staged and not seen


def test_sprite_alpha_identical_to_source(cli, tmp_path, capsys):
    staged, seen = cli
    rgba = np.zeros((50, 40, 4), np.uint8)
    rgba[10:40, 8:32] = (200, 80, 60, 255)
    rgba[10:40, 8:12, 3] = 120  # a soft edge
    rgba[:, :, 3] = np.where(rgba[..., 3] > 0, rgba[..., 3], 0)
    out = tmp_path / "s" / "sprite.png"
    comfy.cmd_repaint_sprite(ns(image=save(tmp_path / "in.png", rgba), out=str(out), denoise=0.45))
    got = np.array(Image.open(out))
    assert got.shape == rgba.shape and (got[..., 3] == rgba[..., 3]).all()
    assert (got[rgba[..., 3] == 0][:, :3] == 0).all()
    assert len(staged) == 1
    init = Image.open(staged[0])
    assert init.width % 8 == 0 and init.height % 8 == 0 and 0.9e6 < init.width * init.height < 1.2e6
    assert seen[0]["6"]["inputs"]["denoise"] == 0.45
    assert capsys.readouterr().out.strip().splitlines()[-1] == f"output {out}"


def test_sprite_degenerate_inputs(cli, tmp_path):
    staged, seen = cli
    with pytest.raises(SystemExit, match="transparent"):
        comfy.cmd_repaint_sprite(ns(image=save(tmp_path / "c.png", np.zeros((20, 20, 4), np.uint8))))
    with pytest.raises(SystemExit, match="3x3"):
        comfy.cmd_repaint_sprite(ns(image=save(tmp_path / "t.png", np.full((2, 2, 4), 255, np.uint8))))
    assert not staged
    # a plain RGB sprite is fully opaque and works
    comfy.cmd_repaint_sprite(ns(image=save(tmp_path / "rgb.png", _source(24, 24)), out=str(tmp_path / "r.png")))
    assert np.array(Image.open(tmp_path / "r.png"))[..., 3].min() == 255


@pytest.mark.parametrize("cmd", ["cmd_repaint", "cmd_repaint_sprite"])
@pytest.mark.parametrize("kind", ["dir", "noext", "jpg"])
def test_bad_out_fails_before_any_work(cli, tmp_path, cmd, kind):
    staged, seen = cli
    img = save(tmp_path / "in.png", np.full((40, 40, 4), 200, np.uint8))
    folder = tmp_path / "folder"
    folder.mkdir()
    out = {"dir": str(folder), "noext": str(tmp_path / "result"), "jpg": str(tmp_path / "result.jpg")}[kind]
    with pytest.raises(SystemExit, match="--out"):
        getattr(comfy, cmd)(ns(image=img, out=out, keep_text=True))
    assert not staged and not seen
    assert not [p for p in tmp_path.iterdir() if "tiles" in p.name or "textmask" in p.name]
    assert not list(folder.iterdir())


# ------------------------------------------------------------ tiled guides (--guide)
def _coords(h, w):
    """An RGB image whose pixel value says where it is: R = x, G = y (so a crop's offset can be read back)."""
    a = np.zeros((h, w, 3), np.uint8)
    a[..., 0] = np.arange(w)[None, :] % 256
    a[..., 1] = np.arange(h)[:, None] % 256
    return a


@pytest.mark.parametrize("spec,want", [
    ("cn_depth=guide.png", {"model": "cn_depth", "image": "guide.png"}),
    ("cn_union:segment=seg.png:0.7", {"model": "cn_union", "image": "seg.png", "type": "segment", "strength": 0.7}),
    ("cn_union:canny=C:\\maps\\seg.png:0.7:0.9",
     {"model": "cn_union", "image": "C:\\maps\\seg.png", "type": "canny/lineart/anime_lineart/mlsd",
      "strength": 0.7, "end": 0.9}),
    ("cn_canny=C:\\my maps\\lines v2.png:0.5", {"model": "cn_canny", "image": "C:\\my maps\\lines v2.png",
                                                 "strength": 0.5}),
    ("cn_canny=C:\\my maps\\lines.png", {"model": "cn_canny", "image": "C:\\my maps\\lines.png"}),
])
def test_parse_guide_right_peels_numbers(spec, want):
    assert comfy.parse_guide(spec) == want


@pytest.mark.parametrize("spec", ["cn_depth", "=x.png", "cn_depth=", "cn_union:nonsense=a.png",
                                  "cn_depth:depth=a.png", "cn_union:=a.png"])
def test_parse_guide_rejects_bad_specs(spec):
    with pytest.raises(SystemExit):
        comfy.parse_guide(spec)


def test_two_guides_give_two_control_chains_per_tile_with_the_tiles_crop(cli, tmp_path):
    staged, seen = cli
    rgb = _source(80, 100)
    seg, depth = _coords(80, 100), _coords(80, 100)[..., ::-1].copy()
    out = tmp_path / "o" / "plate.png"
    comfy.cmd_repaint(ns(image=save(tmp_path / "in.png", rgb), out=str(out), guide=[
        f"cn_union:segment={save(tmp_path / 'seg.png', seg)}:0.7:0.9",
        f"cn_depth={save(tmp_path / 'depth.png', depth)}"]))
    assert len(seen) == 4  # 2 x 2 tiles, as without guides
    for wf in seen:
        loaders = [n for n in wf.values() if n["class_type"] == "ControlNetLoader"]
        applies = [n for n in wf.values() if n["class_type"] == "ControlNetApplyAdvanced"]
        assert len(loaders) == len(applies) == 2
        assert [n["inputs"]["strength"] for n in applies] == [0.7, 0.6]  # --control's default strength
        assert [n["inputs"]["end_percent"] for n in applies] == [0.9, 0.6]  # and its default end
        types = [n["inputs"]["type"] for n in wf.values() if n["class_type"] == "SetUnionControlNetType"]
        assert types == ["segment"]
    # the staged guide crops: tile origins for 100x80 with tile 64 / overlap 16 are x in {0,36}, y in {0,16}
    by_name = {re.sub(r"^claude_staged[0-9]+_", "", Path(p).name): p for p in staged}
    n = 0
    for ty in (0, 16):
        for tx in (0, 36):
            for k, full in ((0, seg), (1, depth)):
                got = np.array(Image.open(by_name[f"rp{tx}_{ty}_g{k}.png"]))
                assert got.shape == (64, 64, 3)  # the tile's size
                assert (got == full[ty:ty + 64, tx:tx + 64]).all()  # at the tile's offset
                n += 1
    assert n == 8 and len(staged) == 12  # per tile: the tile itself + two guide crops


def test_guides_follow_the_plate_scale_and_segment_stays_nearest(cli, tmp_path):
    staged, seen = cli
    rgb = _source(40, 50)
    palette = np.array([[255, 0, 0], [0, 255, 0], [0, 0, 255]], np.uint8)
    seg = palette[(np.arange(50)[None, :] // 7 + np.arange(40)[:, None] // 9) % 3]
    lines = _coords(40, 50)
    comfy.cmd_repaint(ns(image=save(tmp_path / "in.png", rgb), out=str(tmp_path / "s.png"), scale=2.0, tile=128,
                         overlap=16, guide=[f"cn_union:segment={save(tmp_path / 'seg.png', seg)}",
                                            f"cn_canny={save(tmp_path / 'lines.png', lines)}"]))
    assert len(seen) == 1  # the 100x80 canvas fits one tile
    by_name = {re.sub(r"^claude_staged[0-9]+_", "", Path(p).name): p for p in staged}
    got_seg = np.array(Image.open(by_name["rp0_0_g0.png"]))
    got_lines = np.array(Image.open(by_name["rp0_0_g1.png"]))
    assert got_seg.shape == got_lines.shape == (80, 100, 3)
    assert (got_seg == np.array(Image.fromarray(seg).resize((100, 80), Image.NEAREST))).all()
    assert {tuple(c) for c in got_seg.reshape(-1, 3)} <= {tuple(c) for c in palette}  # no blended colours
    assert (got_lines == np.array(Image.fromarray(lines).resize((100, 80), Image.LANCZOS))).all()


def test_guide_size_mismatch_exits_1_before_staging_and_licences(cli, tmp_path, monkeypatch):
    staged, seen = cli
    monkeypatch.setitem(comfy.CONFIG, "licenses_accepted", {})  # a licence prompt would exit 5: size comes first
    img = save(tmp_path / "plate.png", _source(100, 140))
    bad = save(tmp_path / "seg.png", _source(112, 140))
    with pytest.raises(SystemExit) as e:
        comfy.cmd_repaint(ns(image=img, guide=[f"cn_union:segment={bad}"]))
    assert e.value.code not in (0, 5, None) and "guide seg.png is 140x112 but --image is 140x100" in str(e.value.code)
    assert not staged and not seen


def test_guide_missing_file_and_unknown_model_fail_before_staging(cli, tmp_path):
    staged, seen = cli
    img = save(tmp_path / "plate.png", _source(30, 30))
    with pytest.raises(SystemExit, match="not found"):
        comfy.cmd_repaint(ns(image=img, guide=[f"cn_depth={tmp_path / 'nope.png'}"]))
    with pytest.raises(SystemExit, match="unknown"):
        comfy.cmd_repaint(ns(image=img, guide=[f"cn_nope={img}"]))
    assert not staged and not seen


def test_restricted_guide_model_exits_5_with_no_submit(cli, tmp_path, monkeypatch):
    staged, seen = cli
    real = comfy.load_manifest()
    for m in real["models"]:
        if m["id"] == "cn_depth":
            m.update(commercial_output="no", license="test-lic", license_summary="no", license_url="http://x")
    monkeypatch.setattr(comfy, "load_manifest", lambda: real)
    img = save(tmp_path / "plate.png", _source(40, 40))
    g = save(tmp_path / "d.png", _source(40, 40))
    with pytest.raises(SystemExit) as e:
        comfy.cmd_repaint(ns(image=img, guide=[f"cn_depth={g}"]))
    assert e.value.code == 5
    assert not staged and not seen
    monkeypatch.setitem(comfy.CONFIG, "licenses_accepted", {"noobai": "t", "cn_depth": "t"})  # accepted: it runs
    comfy.cmd_repaint(ns(image=img, out=str(tmp_path / "ok.png"), guide=[f"cn_depth={g}"], tile=64))
    assert seen


def test_guide_works_alongside_control_tile(cli, tmp_path):
    staged, seen = cli
    img = save(tmp_path / "plate.png", _source(40, 40))
    g = save(tmp_path / "l.png", _coords(40, 40))
    comfy.cmd_repaint(ns(image=img, out=str(tmp_path / "t.png"), tile=64, control_tile=True, guide=[f"cn_canny={g}"]))
    wf = seen[0]
    assert [n["inputs"]["type"] for n in wf.values() if n["class_type"] == "SetUnionControlNetType"] == ["tile"]
    assert sum(n["class_type"] == "ControlNetLoader" for n in wf.values()) == 2


def test_without_guide_the_graph_is_byte_identical_to_the_plain_build(cli, tmp_path):
    import json
    from lart_art import graphs
    staged, seen = cli
    comfy.cmd_repaint(ns(image=save(tmp_path / "in.png", _source(64, 64)), out=str(tmp_path / "p.png"), tile=64))
    expected = graphs.build_image(
        "noobai", comfy.noob_prompt(ns()), comfy.NOOB_NEGATIVE + ", 3d, realistic", (64, 64), 5,
        init="claude/" + Path(staged[0]).name.split("_", 1)[1], denoise=0.38, controls=[], steps=None, cfg=None,
        catalogue=comfy.load_manifest(), filename_prefix="claude/rp0_0", loras=[])
    assert json.dumps(seen[0], sort_keys=True) == json.dumps(expected, sort_keys=True)
    assert len(seen) == 1 and sum(n["class_type"] == "LoadImage" for n in seen[0].values()) == 1


def test_guide_crops_match_scaled_guide_on_odd_plate_with_fractional_scale(cli, tmp_path):
    staged, seen = cli
    rgb = _source(77, 131)
    seg = np.array([[255, 0, 0], [0, 255, 0], [0, 0, 255]], np.uint8)[
        (np.arange(131)[None, :] // 5 + np.arange(77)[:, None] // 6) % 3]
    lines = _coords(77, 131)
    comfy.cmd_repaint(ns(image=save(tmp_path / "in.png", rgb), out=str(tmp_path / "o.png"), scale=1.3, tile=64,
                         overlap=16, guide=[f"cn_union:segment={save(tmp_path / 'seg.png', seg)}",
                                            f"cn_canny={save(tmp_path / 'lines.png', lines)}"]))
    W, H = round(131 * 1.3), round(77 * 1.3)  # 170 x 100
    exp = [np.array(Image.fromarray(seg).resize((W, H), Image.NEAREST)),
           np.array(Image.fromarray(lines).resize((W, H), Image.LANCZOS))]
    xs, ys = repaint.tile_starts(W, 64, 16), repaint.tile_starts(H, 64, 16)
    assert xs[-1] == W - 64 and ys[-1] == H - 64 and len(seen) == len(xs) * len(ys) > 4
    by_name = {re.sub(r"^claude_staged[0-9]+_", "", Path(p).name): p for p in staged}
    for ty in ys:
        for tx in xs:
            for k in (0, 1):
                got = np.array(Image.open(by_name[f"rp{tx}_{ty}_g{k}.png"]))
                assert got.shape == (64, 64, 3)
                assert (got == exp[k][ty:ty + 64, tx:tx + 64]).all()

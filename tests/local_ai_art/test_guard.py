import argparse
import importlib.util
import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import comfy
from clips import make_clip
from lart_art import guard

needs_cv2 = pytest.mark.skipif(importlib.util.find_spec("cv2") is None, reason="needs opencv-python-headless")

N, CW, CH = 16, 32, 64


# ------------------------------------------------------------ fixtures: a tmp project and synthetic art
@pytest.fixture()
def proj(tmp_path):
    root = tmp_path / "proj"
    (root / "art").mkdir(parents=True)
    cfg = {"scope": ["art/*.png"],
           "kinds": {"art/walk*.png": "cycle", "art/sprite*.png": "sprite", "art/plate*.png": "plate"},
           "thresholds": {}}
    (root / "artguard.json").write_text(json.dumps(cfg), encoding="utf-8")
    return root


def set_config(root, **over):
    p = root / "artguard.json"
    cfg = json.loads(p.read_text(encoding="utf-8"))
    cfg.update(over)
    p.write_text(json.dumps(cfg), encoding="utf-8")


def figure_cell(i, ring=None, second=False, sole=60, dx=0):
    """One cell: a 10 px wide figure swaying with a soft-edged arm, soles on row `sole`. `ring` = (rgb, alpha)
    paints a one-pixel edge ring round the body; `second` adds a detached block."""
    c = np.zeros((CH, CW, 4), np.uint8)
    top = sole - 39
    c[top:sole + 1, 11 + dx:21 + dx] = (180, 150, 120, 255)
    ext = 5 + 3 * np.sin(2 * np.pi * i / N)  # an arm out of the body's right side, soft-tipped: every step differs smoothly
    for x in range(21 + dx, CW):
        cover = max(0.0, min(1.0, 21 + dx + ext - x))
        if cover > 0:
            c[top + 10:top + 20, x] = (150, 120, 100, round(255 * cover))
    if ring:
        rgb, a = ring
        body = c[..., 3] > 200
        from scipy import ndimage
        edge = ndimage.binary_dilation(body[:, :19 + dx + 2], iterations=1) & ~body[:, :19 + dx + 2]
        patch = c[:, :19 + dx + 2]
        patch[edge] = (*rgb, a)
    if second:
        c[2:10, 2:10] = (180, 150, 120, 255)
    return c


def strip_png(path, **kw):
    cells = [figure_cell(i, **kw) for i in range(N)]
    Image.fromarray(np.concatenate(cells, axis=1)).save(path)
    return path


def strip_info():
    return {"cells": N, "cell_w": CW, "cell_h": CH, "stand_cell": None, "baseline_y": 60, "torso_x": CW / 2,
            "period": 24, "start": 6, "metrics": {}, "source": "clip.mp4", "generation": {"tool": "cut-cycle"}}


def sprite_png(path, size=(40, 50), ring=None, colour=(200, 80, 60)):
    h, w = size
    c = np.zeros((h, w, 4), np.uint8)
    c[8:h - 4, 8:w - 8] = (*colour, 255)
    if ring:
        from scipy import ndimage
        body = c[..., 3] > 200
        edge = ndimage.binary_dilation(body, iterations=1) & ~body
        c[edge] = (*ring[0], ring[1])
    Image.fromarray(c).save(path)
    return path


def candidate_with_map(root, name="walk.png", info=None, **kw):
    cand = guard.candidate_path(str(root / "art" / name))
    strip_png(cand, **kw)
    Path(guard.sibling_map(cand)).write_text(json.dumps(info or strip_info()), encoding="utf-8")
    return cand


def codes(fails):
    return {f.code for f in fails}


# ------------------------------------------------------------ guard()
def test_pass_moves_candidate_and_writes_map(proj, capsys):
    kept = proj / "art" / "walk.png"
    strip_png(kept, dx=1)  # an older, different asset
    old_bytes = kept.read_bytes()
    cand = candidate_with_map(proj)
    cand_bytes = Path(cand).read_bytes()
    assert cand_bytes != old_bytes
    assert guard.guard(cand, str(kept)) is True
    assert not Path(cand).exists() and not Path(guard.sibling_map(cand)).exists()
    assert kept.read_bytes() == cand_bytes
    m = json.loads((proj / "art" / "walk.map.json").read_text(encoding="utf-8"))
    assert m["cells"] == N and m["cell_w"] == CW and m["baseline_y"] == 60 and m["generation"]["tool"] == "cut-cycle"
    assert m["kind"] == "cycle" and m["asset"] == "art/walk.png" and m["sha256"] == guard.sha256(kept)
    assert m["numbers"]["seq"]["pop"] <= guard.DEFAULTS["pop"] and "acceptedDespite" not in m
    assert capsys.readouterr().out.startswith("ok   art/walk.png")


def test_fail_keeps_old_and_writes_rejected(proj, capsys):
    kept = proj / "art" / "walk.png"
    strip_png(kept)
    before = kept.read_bytes()
    Path(guard.sibling_map(kept)).write_text('{"old": true}', encoding="utf-8")
    cand = candidate_with_map(proj, second=True)  # a detached piece in every cell
    assert guard.guard(cand, str(kept)) is False
    assert kept.read_bytes() == before
    assert json.loads((proj / "art" / "walk.map.json").read_text()) == {"old": True}
    rej = proj / "art" / "walk.rejected.png"
    assert rej.is_file() and not Path(cand).exists()
    assert (proj / "art" / "walk.rejected.map.json").is_file()
    out = capsys.readouterr().out
    assert "FAIL art/walk.png" in out and "blobs" in out and "REJECTED" in out


def test_accept_ships_anyway_and_records_why(proj):
    kept = proj / "art" / "walk.png"
    cand = candidate_with_map(proj, second=True)
    assert guard.guard(cand, str(kept), accept="the second piece is the dog") is True
    m = json.loads((proj / "art" / "walk.map.json").read_text(encoding="utf-8"))
    assert m["acceptedDespite"]["reason"] == "the second piece is the dog"
    assert m["acceptedDespite"]["fails"][0][0] == "blobs"
    assert not (proj / "art" / "walk.rejected.png").exists()


def test_known_fail_not_blocking_unless_worse(proj):
    kept = proj / "art" / "sprite.png"
    sprite_png(kept, ring=((30, 230, 30), 128))  # green spill all round
    assert "alpha-green-spill" in codes(guard.check_file(kept)[1].fails)
    guard.baseline([str(kept)])
    # the same fail again: known, reported, the candidate ships
    cand = guard.candidate_path(str(kept))
    sprite_png(cand, ring=((30, 230, 30), 128), colour=(205, 85, 65))
    cand_bytes, old_bytes = Path(cand).read_bytes(), kept.read_bytes()
    assert cand_bytes != old_bytes
    res = guard.inspect(cand, "sprite", approved=guard.approved_db(proj)["art/sprite.png"])
    assert [f.known for f in res.fails if f.code == "alpha-green-spill"] == [True] and not res.blocking
    assert guard.guard(cand, str(kept)) is True
    assert kept.read_bytes() == cand_bytes and not Path(cand).exists()
    # a new fail the baseline did not have still blocks: the colours moved to another person
    cand = guard.candidate_path(str(kept))
    sprite_png(cand, ring=((30, 230, 30), 128), colour=(20, 30, 220))
    assert guard.guard(cand, str(kept)) is False
    assert (proj / "art" / "sprite.rejected.png").is_file()


def test_known_fail_that_got_worse_blocks(proj):
    kept = proj / "art" / "sprite.png"
    g = np.zeros((50, 40, 4), np.uint8)
    g[8:46, 8:32] = (200, 80, 60, 255)
    g[8:46, 7] = (200, 80, 60, 128)   # a soft edge, left and right
    g[8:46, 32] = (200, 80, 60, 128)
    g[8:18, 7] = (30, 230, 30, 128)   # 10 of its 76 pixels are green (13%: over the 12% limit)
    Image.fromarray(g).save(kept)
    guard.baseline([str(kept)])
    worse = g.copy()
    worse[8:38, 7] = (30, 230, 30, 128)  # 30 green: a known fail that got worse
    cand = guard.candidate_path(str(kept))
    Image.fromarray(worse).save(cand)
    res = guard.inspect(cand, "sprite", approved=guard.approved_db(proj)["art/sprite.png"])
    assert [f.known for f in res.fails if f.code == "alpha-green-spill"] == [True]
    assert codes(res.blocking) == {"approved-worse"}
    assert guard.guard(cand, str(kept)) is False


# ------------------------------------------------------------ the checks
def test_dark_rim_detected(proj):
    p = strip_png(proj / "art" / "walk.png", ring=((5, 5, 5), 128))
    Path(guard.sibling_map(p)).write_text(json.dumps(strip_info()), encoding="utf-8")
    assert "alpha-dark-rim" in codes(guard.check_file(p)[1].fails)


def test_green_spill_detected(proj):
    p = strip_png(proj / "art" / "walk.png", ring=((30, 230, 30), 128))
    Path(guard.sibling_map(p)).write_text(json.dumps(strip_info()), encoding="utf-8")
    assert "alpha-green-spill" in codes(guard.check_file(p)[1].fails)


def test_two_blobs_detected(proj):
    p = strip_png(proj / "art" / "walk.png", second=True)
    Path(guard.sibling_map(p)).write_text(json.dumps(strip_info()), encoding="utf-8")
    fails = guard.check_file(p)[1].fails
    assert "blobs" in codes(fails) and "feet-baseline" not in codes(fails)


def test_clean_strip_passes_and_each_cycle_check_can_fail(proj):
    p = strip_png(proj / "art" / "walk.png")
    mp = Path(guard.sibling_map(p))
    mp.write_text(json.dumps(strip_info()), encoding="utf-8")
    key, res = guard.check_file(p)
    assert key == "art/walk.png" and not res.fails, res.fails
    th = dict(guard.DEFAULTS)
    # one cell's feet 10 px higher, one cell shorter, one cell another colour, one cell missing
    cells = [figure_cell(i) for i in range(N)]
    cells[3] = figure_cell(3, sole=50)
    bad = proj / "art" / "walk2.png"
    Image.fromarray(np.concatenate(cells, axis=1)).save(bad)
    assert "feet-baseline" in codes(guard.check(bad, "cycle", th, map_info=strip_info()))
    cells = [figure_cell(i) for i in range(N)]
    cells[5][..., :3] = (20, 30, 220)
    Image.fromarray(np.concatenate(cells, axis=1)).save(bad)
    assert "identity-drift" in codes(guard.check(bad, "cycle", th, map_info=strip_info()))
    cells = [figure_cell(i) for i in range(N)]
    cells[7] = np.zeros_like(cells[7])
    Image.fromarray(np.concatenate(cells, axis=1)).save(bad)
    assert codes(guard.check(bad, "cycle", th, map_info=strip_info())) == {"empty-cell"}
    cells = [figure_cell(i) for i in range(N)]
    cells[4] = cells[9]  # a frame that jumps
    Image.fromarray(np.concatenate(cells, axis=1)).save(bad)
    assert codes(guard.check(bad, "cycle", th, map_info=strip_info())) & {"continuity-pop", "continuity-spike",
                                                                          "smooth-jitter"}
    assert "format" in codes(guard.check(bad, "cycle", th, map_info={"cells": 15}))  # width isn't 15 cells
    assert "format" in codes(guard.check(bad, "cycle", th, map_info=None))


def test_degenerate_images_are_fails_not_tracebacks(proj):
    clear = proj / "art" / "sprite_clear.png"
    Image.fromarray(np.zeros((20, 20, 4), np.uint8)).save(clear)
    assert codes(guard.check(clear, "sprite")) == {"empty-cell"}
    tiny = proj / "art" / "sprite_tiny.png"
    Image.fromarray(np.full((2, 1, 4), 255, np.uint8)).save(tiny)
    guard.check(tiny, "sprite")  # a 2x1 sprite: a result or fails, never a traceback
    rgb = proj / "art" / "sprite_rgb.png"
    Image.fromarray(np.full((20, 20, 3), 90, np.uint8)).save(rgb)
    assert guard.check(rgb, "sprite") == []  # opaque RGB: no edges, nothing to fail
    assert codes(guard.check(proj / "art" / "missing.png", "sprite")) == {"format"}
    plate = proj / "art" / "plate_wide.png"
    Image.fromarray(np.full((50, 1200, 3), 60, np.uint8)).save(plate)
    assert guard.check(plate, "plate") == []
    Image.fromarray(np.zeros((10, 10, 4), np.uint8)).save(plate)
    assert codes(guard.check(plate, "plate")) == {"empty"}


# ------------------------------------------------------------ approve, baseline, project, config
def test_approve_records_words(proj):
    kept = proj / "art" / "sprite.png"
    sprite_png(kept)
    assert guard.approve([str(kept)], by="Sam", said="yes, ship that one") == ["art/sprite.png"]
    rec = json.loads((proj / "approved.json").read_text(encoding="utf-8"))["art/sprite.png"]
    assert set(rec) == {"sha256", "by", "said", "at", "numbers", "open_fails"}
    assert rec["by"] == "Sam" and rec["said"] == "yes, ship that one" and rec["sha256"] == guard.sha256(kept)
    assert rec["numbers"]["height"] == 28 and rec["open_fails"] == []
    with pytest.raises(guard.GuardError, match="--said"):
        guard.approve([str(kept)], by="Sam", said="  ")
    with pytest.raises(guard.GuardError, match="--by"):
        guard.approve([str(kept)], by="", said="ok")
    guard.baseline([str(kept)])  # never overwrites an approval
    assert json.loads((proj / "approved.json").read_text())["art/sprite.png"]["by"] == "Sam"


def test_approved_version_compared(proj):
    kept = proj / "art" / "sprite.png"
    sprite_png(kept, size=(40, 50))
    guard.approve([str(kept)], by="Sam", said="ok")
    taller = guard.candidate_path(str(kept))
    sprite_png(taller, size=(80, 50))
    assert "approved-size" in codes(guard.inspect(taller, "sprite", approved=guard.approved_db(proj)["art/sprite.png"]).fails)


def test_unregistered_in_scope_fails(proj):
    p = proj / "art" / "mystery.png"
    sprite_png(p)
    key, res = guard.check_file(p)
    assert codes(res.fails) == {"unregistered"} and "in scope" in res.fails[0].message
    cand = guard.candidate_path(str(p))
    sprite_png(cand)
    assert guard.guard(cand, str(p)) is False and (proj / "art" / "mystery.rejected.png").is_file()
    outside = proj / "other.png"
    sprite_png(outside)
    assert "not in scope" in guard.check_file(outside)[1].fails[0].message
    with pytest.raises(guard.GuardError, match="no kind is registered"):
        guard.prepare(str(p), "sprite")
    assert guard.prepare(str(outside), "sprite") == "sprite" and guard.prepare(str(proj / "art" / "walk3.png"), "plate") == "cycle"


def test_threshold_loosening_rejected_by_validator(proj):
    set_config(proj, thresholds={"jitter": 3.0})
    with pytest.raises(guard.GuardError, match="owner_ok"):
        guard.load_config(proj)
    set_config(proj, thresholds={"size": 0.5})  # a minimum: lower is looser
    with pytest.raises(guard.GuardError, match="size 0.5"):
        guard.load_config(proj)
    set_config(proj, thresholds={"jitter": 3.0, "size": 0.5}, owner_ok="Sam: the walk is meant to be uneven")
    th = guard.load_config(proj)["thresholds"]
    assert th["jitter"] == 3.0 and th["size"] == 0.5 and th["pop"] == guard.DEFAULTS["pop"]
    set_config(proj, thresholds={"jitter": 0.5, "size": 0.99, "feet": 0}, owner_ok="")
    del_ok = json.loads((proj / "artguard.json").read_text())
    del_ok.pop("owner_ok")
    (proj / "artguard.json").write_text(json.dumps(del_ok), encoding="utf-8")
    assert guard.load_config(proj)["thresholds"]["feet"] == 0  # tightening needs nobody's OK
    set_config(proj, thresholds={"nope": 1})
    with pytest.raises(guard.GuardError, match="unknown threshold"):
        guard.load_config(proj)


def test_no_project_file_says_how_to_make_one(tmp_path):
    lone = tmp_path / "lone" / "a.png"
    lone.parent.mkdir()
    sprite_png(lone)
    with pytest.raises(guard.GuardError, match=r"artguard\.example\.json"):
        guard.find_project(lone)
    ex = Path(guard.__file__).resolve().parents[2] / "assets" / "artguard.example.json"
    assert guard.load_config(_example_root(ex, tmp_path))["thresholds"] == guard.DEFAULTS


def _example_root(ex, tmp_path):
    d = tmp_path / "from-example"
    d.mkdir()
    shutil.copy(ex, d / "artguard.json")
    return d


# ------------------------------------------------------------ the guard CLI
def test_guard_cli_check_approve_baseline(proj, capsys):
    kept = proj / "art" / "sprite.png"
    sprite_png(kept)
    ns = lambda **kw: argparse.Namespace(**{"action": "check", "paths": [str(kept)], "by": None, "said": None,
                                            "json": False, **kw})
    comfy.cmd_guard(ns())
    assert "1/1 assets pass" in capsys.readouterr().out
    comfy.cmd_guard(ns(json=True))
    assert json.loads(capsys.readouterr().out)[0]["ok"] is True
    with pytest.raises(SystemExit, match="--said"):
        comfy.cmd_guard(ns(action="approve", by="Sam"))
    comfy.cmd_guard(ns(action="approve", by="Sam", said="looks right"))
    comfy.cmd_guard(ns(action="baseline"))
    assert "kept approved" in capsys.readouterr().out
    bad = proj / "art" / "mystery.png"
    sprite_png(bad)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_guard(ns(paths=[str(bad)]))
    assert e.value.code == 1


def test_guard_help_says_approve_is_for_typed_words():
    text = comfy.cmd_guard.__doc__ + (guard.approve.__doc__ or "") + (guard.__doc__ or "")
    assert "typed words in chat" in text


# ------------------------------------------------------------ --guard on the producing commands
def _walk_clip():
    return make_clip()


def _cyc_ns(**kw):
    base = dict(clip="walk.mp4", out=None, cells=8, height=64, min_cycle=20, skip=6, stand_clip=None, like=None,
                periods="22:26", guard=True, accept=None)
    base.update(kw)
    return argparse.Namespace(**base)


@pytest.fixture()
def clip_file(monkeypatch, tmp_path):
    frames = {}
    monkeypatch.setattr(comfy, "read_frames", lambda p: frames["clip"])
    (tmp_path / "walk.mp4").write_bytes(b"x")
    return frames, str(tmp_path / "walk.mp4")


def test_cut_cycle_guard_pass_merges_the_strip_map(proj, clip_file, capsys, monkeypatch):
    frames, clip = clip_file
    frames["clip"] = _walk_clip()
    out = proj / "art" / "walk.png"
    strip_png(out)
    old_bytes = out.read_bytes()
    real = guard.guard
    seen = {}

    def spy(cand, kept, **kw):
        seen["bytes"] = Path(cand).read_bytes()
        return real(cand, kept, **kw)

    monkeypatch.setattr(guard, "guard", spy)
    comfy.cmd_cut_cycle(_cyc_ns(clip=clip, out=str(out)))
    assert out.read_bytes() == seen["bytes"] != old_bytes
    assert out.is_file() and not (proj / "art" / "walk.candidate.png").exists()
    assert not (proj / "art" / "walk.candidate.map.json").exists()
    m = json.loads((proj / "art" / "walk.map.json").read_text(encoding="utf-8"))
    assert m["cells"] == 8 and m["generation"]["tool"] == "cut-cycle" and m["guard"] is not None and m["kind"] == "cycle"
    assert {"baseline_y", "torso_x", "period", "start", "metrics", "source", "numbers", "sha256"} <= set(m)
    assert capsys.readouterr().out.strip().splitlines()[-1].endswith(f"output {out}")


def test_cut_cycle_guard_reject_exits_1_and_keeps_old(proj, clip_file, capsys):
    frames, clip = clip_file
    frames["clip"] = _walk_clip()
    out = proj / "art" / "walk.png"
    strip_png(out)
    old = out.read_bytes()
    set_config(proj, thresholds={"pop": 0.5})  # tightened: no real strip can meet it
    with pytest.raises(SystemExit) as e:
        comfy.cmd_cut_cycle(_cyc_ns(clip=clip, out=str(out)))
    assert e.value.code == 1 and out.read_bytes() == old
    assert (proj / "art" / "walk.rejected.png").is_file() and (proj / "art" / "walk.rejected.map.json").is_file()
    assert "continuity-pop" in capsys.readouterr().out
    # --accept ships it anyway
    comfy.cmd_cut_cycle(_cyc_ns(clip=clip, out=str(out), accept="tight on purpose"))
    m = json.loads((proj / "art" / "walk.map.json").read_text(encoding="utf-8"))
    assert m["acceptedDespite"]["reason"] == "tight on purpose" and out.read_bytes() != old


def test_a_clipped_figure_fails_before_the_guard_and_leaves_the_kept_strip(proj, clip_file):
    frames, clip = clip_file
    frames["clip"] = make_clip(dx=-50)  # touches the frame edge
    out = proj / "art" / "walk.png"
    strip_png(out)
    old = out.read_bytes()
    with pytest.raises(SystemExit, match="edge"):
        comfy.cmd_cut_cycle(_cyc_ns(clip=clip, out=str(out)))
    assert out.read_bytes() == old and not (proj / "art" / "walk.candidate.png").exists()


@needs_cv2
def test_loop_repick_guard(proj, clip_file, capsys):
    from lart_art import cycle
    frames, clip = clip_file
    frames["clip"] = _walk_clip()
    like_strip, like_info = cycle.cut_cycle(frames["clip"], cells=8, height=64)
    like = proj / "like.png"
    Image.fromarray(like_strip).save(like)
    (proj / "like.map.json").write_text(json.dumps(like_info), encoding="utf-8")
    out = proj / "art" / "walk.png"
    comfy.cmd_loop_repick(_cyc_ns(clip=clip, out=str(out), like=str(like)))
    m = json.loads((proj / "art" / "walk.map.json").read_text(encoding="utf-8"))
    assert m["generation"]["tool"] == "loop-repick" and m["kind"] == "cycle"
    assert capsys.readouterr().out.strip().splitlines()[-1].endswith(f"output {out}")


@pytest.mark.parametrize("cmd", ["cmd_cut_cycle", "cmd_loop_repick"])
def test_guard_without_a_project_fails_before_decoding(tmp_path, monkeypatch, cmd):
    def boom(p):
        raise AssertionError("the clip was read")
    monkeypatch.setattr(comfy, "read_frames", boom)
    like = tmp_path / "like.png"
    sprite_png(like)
    (tmp_path / "walk.mp4").write_bytes(b"x")
    with pytest.raises(SystemExit, match=r"artguard\.json"):
        getattr(comfy, cmd)(_cyc_ns(clip=str(tmp_path / "walk.mp4"), out=str(tmp_path / "o" / "s.png"), like=str(like)))


def test_accept_without_guard_is_refused(tmp_path):
    with pytest.raises(SystemExit, match="--accept needs --guard"):
        comfy.cmd_cut_cycle(_cyc_ns(clip="x.mp4", out=str(tmp_path / "s.png"), guard=False, accept="why"))


@pytest.mark.parametrize("cmd", ["cut-cycle", "loop-repick", "repaint", "repaint-sprite"])
def test_every_producing_command_takes_guard_and_accept(monkeypatch, tmp_path, cmd):
    seen = {}
    for fn in ("cmd_cut_cycle", "cmd_loop_repick", "cmd_repaint", "cmd_repaint_sprite"):
        monkeypatch.setattr(comfy, fn, lambda a: seen.update(a=a))
    monkeypatch.setattr(comfy, "init", lambda: None)
    extra = {"cut-cycle": ["c.mp4"], "loop-repick": ["c.mp4", "--like", "l.png"],
             "repaint": ["--image", "i.png", "--prompt", "p"], "repaint-sprite": ["--image", "i.png", "--prompt", "p"]}
    comfy.main([cmd, *extra[cmd], "--out", "o.png", "--guard", "--accept", "because"])
    assert seen["a"].guard is True and seen["a"].accept == "because"
    comfy.main([cmd, *extra[cmd], "--out", "o.png"])
    assert seen["a"].guard is False and seen["a"].accept is None


# ------------------------------------------------------------ repaint and repaint-sprite with --guard
@pytest.fixture
def paint(monkeypatch, tmp_path):
    monkeypatch.setattr(comfy, "CONFIG", {"licenses_accepted": {"noobai": "test"}})
    monkeypatch.setattr(comfy, "DEFAULT_OUT", str(tmp_path / "default-out"))
    monkeypatch.setattr(comfy, "require_up", lambda: None)
    paths = {}

    def fake_stage(p):
        name = f"claude/staged{len(paths)}_{Path(p).name}"
        keep = tmp_path / "staged" / name.replace("/", "_")
        keep.parent.mkdir(exist_ok=True)
        shutil.copy(p, keep)
        paths[name] = str(keep)
        return name

    def fake_submit(wf, out, label):
        Path(out).mkdir(parents=True, exist_ok=True)
        dst = Path(out) / f"{label}_result.png"
        Image.open(paths[wf["40"]["inputs"]["image"]]).save(dst)
        return [str(dst)]

    monkeypatch.setattr(comfy, "stage_input", fake_stage)
    monkeypatch.setattr(comfy, "submit", fake_submit)


def _paint_ns(**kw):
    d = dict(image=None, prompt="a tag", model=None, scale=1.0, denoise=0.38, tile=64, overlap=16, keep=None,
             keep_text=False, tone="14,12,30", control_tile=False, seed=5, out=None, negative=None, raw=False,
             steps=None, cfg=None, guard=True, accept=None)
    d.update(kw)
    return argparse.Namespace(**d)


def test_repaint_guard_pass_moves_sidecars_too(proj, paint, capsys, monkeypatch):
    plate = np.random.default_rng(3).integers(0, 256, (80, 100, 3), dtype=np.uint8)
    src = proj / "src.png"
    Image.fromarray(plate).save(src)
    out = proj / "art" / "plate.png"
    real = guard.guard
    seen = {}

    def spy(cand, kept, **kw):
        seen["bytes"] = Path(cand).read_bytes()
        seen["tiles"] = Path(guard._base(cand) + ".tiles.png").read_bytes()
        return real(cand, kept, **kw)

    monkeypatch.setattr(guard, "guard", spy)
    comfy.cmd_repaint(_paint_ns(image=str(src), out=str(out), keep_text=True))
    assert out.read_bytes() == seen["bytes"]
    assert (proj / "art" / "plate.tiles.png").read_bytes() == seen["tiles"]
    assert out.is_file() and (proj / "art" / "plate.tiles.png").is_file() and (proj / "art" / "plate.textmask.png").is_file()
    assert not list((proj / "art").glob("*candidate*"))
    m = json.loads((proj / "art" / "plate.map.json").read_text(encoding="utf-8"))
    assert m["kind"] == "plate" and m["size"] == [100, 80]
    assert capsys.readouterr().out.strip().splitlines()[-1].endswith(f"output {out}")


def test_repaint_sprite_guard_reject_leaves_kept_sprite(proj, paint, capsys):
    kept = proj / "art" / "sprite.png"
    sprite_png(kept, size=(40, 50))
    guard.approve([str(kept)], by="Sam", said="ok")
    old = kept.read_bytes()
    src = proj / "src.png"
    sprite_png(src, size=(90, 50))  # a much taller sprite than the approved one
    with pytest.raises(SystemExit) as e:
        comfy.cmd_repaint_sprite(_paint_ns(image=str(src), out=str(kept), denoise=0.45))
    assert e.value.code == 1 and kept.read_bytes() == old
    assert (proj / "art" / "sprite.rejected.png").is_file() and "approved-size" in capsys.readouterr().out
    comfy.cmd_repaint_sprite(_paint_ns(image=str(src), out=str(kept), denoise=0.45, accept="new size is intended"))
    assert kept.read_bytes() != old
    m = json.loads((proj / "art" / "sprite.map.json").read_text(encoding="utf-8"))
    assert m["acceptedDespite"]["reason"] == "new size is intended"


@pytest.mark.parametrize("cmd", ["cmd_repaint", "cmd_repaint_sprite"])
def test_repaint_guard_without_project_fails_before_staging(tmp_path, paint, cmd):
    src = tmp_path / "src.png"
    sprite_png(src)
    with pytest.raises(SystemExit, match=r"artguard\.json"):
        getattr(comfy, cmd)(_paint_ns(image=str(src), out=str(tmp_path / "x" / "o.png")))
    assert not (tmp_path / "staged").exists()


# ------------------------------------------------------------ fix round: locked files, stale candidates, worse numbers
def test_reject_prints_the_report_even_when_the_rejected_name_is_locked(proj, capsys, monkeypatch):
    kept = proj / "art" / "walk.png"
    strip_png(kept)
    cand = candidate_with_map(proj, second=True)
    real = guard.os.replace
    locked = str(proj / "art" / "walk.rejected.png")

    def replace(src, dst):
        if str(dst) == locked:
            raise PermissionError("in use by a viewer")
        return real(src, dst)

    monkeypatch.setattr(guard.os, "replace", replace)
    assert guard.guard(cand, str(kept)) is False
    out = capsys.readouterr().out
    assert "blobs" in out and "walk.rejected2.png" in out
    assert (proj / "art" / "walk.rejected2.png").is_file() and not Path(cand).exists()


def test_pass_with_a_locked_kept_file_exits_8_and_keeps_the_candidate(proj, clip_file, monkeypatch, capsys):
    frames, clip = clip_file
    frames["clip"] = _walk_clip()
    out = proj / "art" / "walk.png"
    strip_png(out)
    old = out.read_bytes()
    real = guard.os.replace

    def replace(src, dst):
        if str(dst) == str(out):
            raise PermissionError("kept file is open elsewhere")
        return real(src, dst)

    monkeypatch.setattr(guard.os, "replace", replace)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_cut_cycle(_cyc_ns(clip=clip, out=str(out)))
    assert e.value.code == comfy.GUARD_IO_EXIT == 8
    assert out.read_bytes() == old and (proj / "art" / "walk.candidate.png").is_file()
    assert "candidate is still at" in capsys.readouterr().err


def test_a_known_fail_blocks_only_when_its_number_is_worse(proj):
    kept = proj / "art" / "walk.png"
    strip_png(kept, second=True)  # two pieces in every cell: the baseline's open blobs fail
    Path(guard.sibling_map(kept)).write_text(json.dumps(strip_info()), encoding="utf-8")
    guard.baseline([str(kept)])
    ap = guard.approved_db(proj)["art/walk.png"]
    assert {c for c, _ in ap["open_fails"]} == {"blobs"} and ap["numbers"]["blobs"] == 2
    same = guard.inspect(kept, "cycle", approved=ap, map_info=strip_info())
    assert [f.code for f in same.fails] == ["blobs"] and same.fails[0].known and not same.blocking
    worse = proj / "art" / "walk_worse.png"
    cells = [figure_cell(i, second=True) for i in range(N)]
    for c in cells:
        c[2:10, 22:30] = (180, 150, 120, 255)  # a third piece
    Image.fromarray(np.concatenate(cells, axis=1)).save(worse)
    res = guard.inspect(worse, "cycle", approved=ap, map_info=strip_info())
    assert codes(res.blocking) == {"approved-worse"} and "blobs" in res.blocking[0].message


def test_no_worse_check_for_a_code_the_approved_version_did_not_fail(proj):
    kept = proj / "art" / "sprite.png"
    sprite_png(kept, ring=((30, 230, 30), 128))
    guard.baseline([str(kept)])
    ap = guard.approved_db(proj)["art/sprite.png"]
    # a sprite's dark rim only warns, so a rim is never a blocking fail, with or without a baseline
    rim = guard.candidate_path(str(kept))
    sprite_png(rim, ring=((5, 5, 5), 128))
    res = guard.inspect(rim, "sprite", approved=ap)
    assert not [f for f in res.blocking if "rim" in f.code or "dark" in f.code]
    # a baseline with no spill: a new spill is an ordinary absolute fail, not an approved-worse one
    clean = proj / "art" / "sprite2.png"
    sprite_png(clean)
    guard.baseline([str(clean)])
    spill = guard.candidate_path(str(clean))
    sprite_png(spill, ring=((30, 230, 30), 128))
    res = guard.inspect(spill, "sprite", approved=guard.approved_db(proj)["art/sprite2.png"])
    assert "alpha-green-spill" in codes(res.blocking) and "approved-worse" not in codes(res.fails)


def test_stale_candidate_files_are_cleared_before_producing(proj, paint):
    art = proj / "art"
    stale = [art / "plate.candidate.textmask.png", art / "plate.candidate.tiles.png",
             art / "plate.candidate.map.json", art / "plate.candidate.png"]
    for f in stale:
        f.write_bytes(b"stale")
    src = proj / "src.png"
    Image.fromarray(np.random.default_rng(4).integers(0, 256, (70, 70, 3), dtype=np.uint8)).save(src)
    comfy.cmd_repaint(_paint_ns(image=str(src), out=str(art / "plate.png"), keep_text=False))
    assert not (art / "plate.textmask.png").exists()  # the stale mask was not moved over the kept sidecar
    assert (art / "plate.tiles.png").read_bytes() != b"stale"
    assert "stale" not in (art / "plate.map.json").read_text() and not any(f.exists() for f in stale)


def test_clear_candidate_leaves_other_files_alone(tmp_path):
    (tmp_path / "a b.candidate.png").write_bytes(b"x")
    (tmp_path / "a b.candidate.map.json").write_bytes(b"x")
    (tmp_path / "a b.png").write_bytes(b"keep")
    (tmp_path / "a b.rejected.png").write_bytes(b"keep")
    guard.clear_candidate(str(tmp_path / "a b.png"))
    assert sorted(f.name for f in tmp_path.iterdir()) == ["a b.png", "a b.rejected.png"]


def test_a_failed_map_write_after_the_image_moved_says_so_and_exits_8(proj, clip_file, monkeypatch, capsys):
    frames, clip = clip_file
    frames["clip"] = _walk_clip()
    out = proj / "art" / "walk.png"
    strip_png(out)
    old = out.read_bytes()

    def no_map(path, data):
        raise PermissionError("map is read-only")

    monkeypatch.setattr(guard, "_write_json", no_map)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_cut_cycle(_cyc_ns(clip=clip, out=str(out)))
    assert e.value.code == 8
    cap = capsys.readouterr()
    assert out.read_bytes() != old and not (proj / "art" / "walk.candidate.png").exists()  # the image did move
    assert "already in place" in cap.err and "still at" not in cap.err and "re-run the command" in cap.err
    assert "ok   art/walk.png" in cap.out  # the report was printed before any move


def test_a_failed_companion_move_after_the_image_moved_says_so(proj, paint, monkeypatch, capsys):
    src = proj / "src.png"
    Image.fromarray(np.random.default_rng(5).integers(0, 256, (70, 70, 3), dtype=np.uint8)).save(src)
    out = proj / "art" / "plate.png"
    real = guard.os.replace

    def replace(a, b):
        if str(b).endswith("plate.tiles.png"):
            raise PermissionError("tiles file is open elsewhere")
        return real(a, b)

    monkeypatch.setattr(guard.os, "replace", replace)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_repaint(_paint_ns(image=str(src), out=str(out)))
    assert e.value.code == 8
    assert out.is_file() and "already in place" in capsys.readouterr().err


def test_the_report_is_printed_before_a_failed_pass_move(proj, capsys, monkeypatch):
    kept = proj / "art" / "walk.png"
    strip_png(kept)
    old = kept.read_bytes()
    cand = candidate_with_map(proj)
    real = guard.os.replace

    def replace(a, b):
        if str(b) == str(kept):
            raise PermissionError("locked")
        return real(a, b)

    monkeypatch.setattr(guard.os, "replace", replace)
    with pytest.raises(guard.ShipError, match="untouched and the candidate is still at"):
        guard.guard(cand, str(kept))
    assert kept.read_bytes() == old and Path(cand).is_file()
    assert "ok   art/walk.png" in capsys.readouterr().out


def test_clear_candidate_spares_a_sibling_with_a_longer_stem(tmp_path):
    for n in ("walk.candidate.png", "walk.candidate.map.json", "walk_fast.candidate.png", "walk_fast.candidate.map.json"):
        (tmp_path / n).write_bytes(b"x")
    guard.clear_candidate(str(tmp_path / "walk.png"))
    assert sorted(f.name for f in tmp_path.iterdir()) == ["walk_fast.candidate.map.json", "walk_fast.candidate.png"]


def test_a_faint_plate_gets_a_finite_colour(proj):
    """Alpha above 0 but never above 127: no pixel counts as opaque. The colour must still be a number (a NaN would
    be written into the map as invalid JSON)."""
    plate = proj / "art" / "plate_faint.png"
    img = np.zeros((30, 40, 4), np.uint8)
    img[..., :3] = (200, 100, 50)
    img[..., 3] = 60
    Image.fromarray(img).save(plate)
    res = guard.inspect(plate, "plate")
    json.dumps(res.summary, allow_nan=False)
    assert res.summary["colour"] == [[200.0, 100.0, 50.0]]
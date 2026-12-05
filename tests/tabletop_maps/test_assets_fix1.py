import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import tabletop
from tmaps import assets, engine, layout

from .test_assets import ArtFake, art, roof_layout, water_layout  # noqa: F401
from .test_paint import make_lora, write_layout


def _real_ffmpeg():
    ff = shutil.which("ffmpeg")
    if not ff:
        return None
    out = subprocess.run([ff, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    return ff if "libvpx-vp9" in out and "libx264" in out else None


@pytest.mark.skipif(_real_ffmpeg() is None, reason="needs ffmpeg with libvpx-vp9 and libx264")
def test_real_ffmpeg_makes_a_vp9_alpha_webm_quickly(tmp_path):
    ff = _real_ffmpeg()
    clip = tmp_path / "clip.mp4"
    subprocess.run([ff, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=48x48:rate=16:duration=1",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)], check=True, timeout=60)
    mask = np.zeros((48, 48), np.uint8)
    mask[:, :24] = 255                                          # left half is material
    dest = tmp_path / "out.webm"
    t0 = time.time()
    assert assets.apply_alpha_webm(ff, clip, Image.fromarray(mask, "L"), dest, tmp_path)
    assert time.time() - t0 < 20
    info = subprocess.run([ff, "-hide_banner", "-i", str(dest)], capture_output=True, text=True).stderr
    assert "vp9" in info and re.search(r"alpha_mode\s*:\s*1", info)
    raw = subprocess.run([ff, "-v", "error", "-c:v", "libvpx-vp9", "-i", str(dest), "-frames:v", "1", "-f", "rawvideo",
                          "-pix_fmt", "rgba", "-"], capture_output=True, timeout=60).stdout
    alpha = np.frombuffer(raw, np.uint8).reshape(48, 48, 4)[:, :, 3]
    assert abs((alpha > 128).mean() - 0.5) < 0.05 and alpha[:, :20].min() > 200 and alpha[:, 28:].max() < 50


class Done:
    def __init__(self, code=0, err="", out=""):
        self.returncode, self.stdout, self.stderr = code, out, err


def test_alpha_filter_stops_on_the_shorter_input_and_has_a_timeout(tmp_path, monkeypatch):
    seen = {}

    def fake_tool(cmd, timeout=None):
        if len(cmd) == 4:
            return Done(1, "  Duration: 00:00:05.06, start: 0\n  Stream #0:0: Video: h264, yuv420p, 640x640, 16 fps\n")
        seen["cmd"], seen["timeout"] = [str(c) for c in cmd], timeout
        Path(cmd[-1]).write_bytes(b"x")
        return Done()

    monkeypatch.setattr(assets, "_run_tool", fake_tool)
    assert assets.apply_alpha_webm("ff", tmp_path / "c.mp4", Image.new("L", (8, 8), 255), tmp_path / "o.webm", tmp_path)
    graph = seen["cmd"][seen["cmd"].index("-filter_complex") + 1]
    assert "alphamerge=shortest=1" in graph and "-shortest" not in seen["cmd"]
    assert seen["timeout"] == pytest.approx(60 + 10 * 5.06)


def test_alpha_timeout_is_capped(tmp_path, monkeypatch):
    seen = {}

    def fake_tool(cmd, timeout=None):
        if len(cmd) == 4:
            return Done(1, "  Duration: 10:00:00.00\n  Video: h264, 640x640, 16 fps\n")
        seen["timeout"] = timeout
        Path(cmd[-1]).write_bytes(b"x")
        return Done()

    monkeypatch.setattr(assets, "_run_tool", fake_tool)
    assets.apply_alpha_webm("ff", tmp_path / "c.mp4", Image.new("L", (8, 8), 255), tmp_path / "o.webm", tmp_path)
    assert seen["timeout"] == 600


def test_ffmpeg_timeout_exits_1_cleanly(tmp_path, art, monkeypatch, capsys):
    lay_path = water_layout(tmp_path)
    before = lay_path.read_bytes()
    monkeypatch.setattr(assets, "find_ffmpeg", lambda: "ffmpeg")

    def fake_tool(cmd, timeout=None):
        if len(cmd) == 4:
            return Done(1, "Video: h264, 640x640, 16 fps\n")
        Path(cmd[-1]).write_bytes(b"partial")
        raise subprocess.TimeoutExpired(cmd, timeout)

    monkeypatch.setattr(assets, "_run_tool", fake_tool)
    out = lay_path.parent / "L.webm"
    assert tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(out)]) == 1
    assert "timed out" in capsys.readouterr().err
    assert lay_path.read_bytes() == before and not list(lay_path.parent.glob("L.*"))


def ground_painted_roof(tmp_path):
    lay_path = roof_layout(tmp_path)
    assert tabletop.main(["paint", str(lay_path), "--seed", "1", "--out", str(tmp_path / "maps" / "MAP.png")]) == 0
    return lay_path


def test_roof_cut_failure_is_all_or_nothing(tmp_path, art, monkeypatch, capsys):
    lay_path = ground_painted_roof(tmp_path)
    before, d = lay_path.read_bytes(), tmp_path / "new" / "r"

    def boom(*a):
        raise RuntimeError("boom")

    monkeypatch.setattr(assets, "cut_roofs", boom)
    assert tabletop.main(["roof", str(lay_path), "--out-dir", str(d)]) == 1
    assert lay_path.read_bytes() == before and not (tmp_path / "new").exists()
    assert "boom" in capsys.readouterr().err
    assert not list(tmp_path.rglob("*.tmp"))


def test_roof_replace_failure_part_way_restores_everything(tmp_path, art, monkeypatch):
    lay_path = ground_painted_roof(tmp_path)
    d = tmp_path / "r"
    assert tabletop.main(["roof", str(lay_path), "--seed", "5", "--out-dir", str(d)]) == 0
    before = lay_path.read_bytes()
    snap = {p.name: p.read_bytes() for p in d.iterdir()}
    real = os.replace

    def flaky(src, dst):
        if Path(dst).name == "roof-2.png":
            raise OSError("disk full")
        return real(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    code = tabletop.main(["roof", str(lay_path), "--seed", "6", "--out-dir", str(d)])
    monkeypatch.setattr(os, "replace", real)
    assert code == 1 and lay_path.read_bytes() == before
    assert {p.name: p.read_bytes() for p in d.iterdir()} == snap


def test_roof_layout_save_failure_restores_everything(tmp_path, art, monkeypatch):
    lay_path = ground_painted_roof(tmp_path)
    before, d = lay_path.read_bytes(), tmp_path / "new" / "r"
    real, calls = layout.save, []

    def flaky(lay, path):
        calls.append(path)
        if len(calls) == 2:      # the first save belongs to paint itself
            raise OSError("locked")
        return real(lay, path)

    monkeypatch.setattr(layout, "save", flaky)
    code = tabletop.main(["roof", str(lay_path), "--out-dir", str(d)])
    monkeypatch.setattr(layout, "save", real)
    assert code == 1 and lay_path.read_bytes() == before and not (tmp_path / "new").exists()


def test_roof_rerun_with_fewer_buildings_removes_the_stale_roof(tmp_path, art):
    lay_path = roof_layout(tmp_path)
    d = tmp_path / "r"
    assert tabletop.main(["roof", str(lay_path), "--out-dir", str(d)]) == 0
    assert (d / "roof-2.png").is_file()
    lay = layout.load(lay_path)
    lay.levels[1]["cells"] = ["^^^" + "_" * 5] * 2 + ["_" * 8] * 2                     # one building
    layout.save(lay, lay_path)
    assert tabletop.main(["roof", str(lay_path), "--out-dir", str(d)]) == 0
    assert sorted(p.name for p in d.glob("roof-[0-9]*.png")) == ["roof-1.png"]
    layers = layout.load(lay_path).data["art"]["layers"]
    assert [ly["path"] for ly in layers] == ["../r/roof-1.png"]
    assert len(json.loads((d / "roofs.json").read_text(encoding="utf-8"))) == 1


def test_a_refused_roof_makes_no_new_folders_and_keeps_old_ones(tmp_path, art):
    make_lora(tmp_path, "noncom", "no")
    lay_path = roof_layout(tmp_path)
    assert tabletop.main(["roof", str(lay_path), "--lora", "noncom", "--out-dir", str(tmp_path / "a" / "b")]) == 5
    assert not (tmp_path / "a").exists()
    (tmp_path / "keep").mkdir()
    assert tabletop.main(["roof", str(lay_path), "--lora", "noncom", "--out-dir", str(tmp_path / "keep")]) == 5
    assert (tmp_path / "keep").is_dir()


def test_failed_token_and_prop_make_no_new_folders(tmp_path, art):
    art.fail["cutout"] = (1, "boom")
    assert tabletop.main(["token", "--prompt", "x", "--out", str(tmp_path / "n1" / "t.png")]) == 1
    assert tabletop.main(["prop", "--prompt", "x", "--out", str(tmp_path / "n2" / "p.png")]) == 1
    assert not (tmp_path / "n1").exists() and not (tmp_path / "n2").exists()


def test_prop_guard_looks_at_the_prop_file_only(tmp_path, art):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "artguard.json").write_text("{}", encoding="utf-8")
    lay_path = write_layout(proj)
    unguarded = tmp_path / "elsewhere" / "p.png"
    assert tabletop.main(["prop", "--prompt", "x", "--place", str(lay_path), "--at", "1,1", "--out", str(unguarded)]) == 0
    assert art.of("guard") == []
    guarded = proj / "p2.png"
    assert tabletop.main(["prop", "--prompt", "x", "--out", str(guarded)]) == 0
    assert art.of("guard") == [["guard", "check", str(guarded)]]


def test_roof_map_gets_the_guard_check_and_a_fail_rolls_back_the_roof(tmp_path, art):
    lay_path = ground_painted_roof(tmp_path)
    (tmp_path / "artguard.json").write_text("{}", encoding="utf-8")
    d = tmp_path / "r"
    assert tabletop.main(["roof", str(lay_path), "--out-dir", str(d)]) == 0
    assert art.of("guard") == [["guard", "check", str(d / "roof-map.png")]]
    good = lay_path.read_bytes()
    art.guard_code = 1
    assert tabletop.main(["roof", str(lay_path), "--seed", "9", "--out-dir", str(d)]) == 1
    assert lay_path.read_bytes() == good


def test_only_final_output_lines_are_printed_for_files_that_exist(tmp_path, art, capsys):
    orig = art.__call__

    def loud(args, quiet=False):
        res = orig(args, quiet)
        res.stdout += "done in 1.0s\n"
        return res

    engine.run = loud   # the art fixture restores engine.run through monkeypatch's own undo
    tabletop.main(["token", "--prompt", "x", "--out", str(tmp_path / "t.png")])
    lines = capsys.readouterr().out.splitlines()
    outs = [ln[7:] for ln in lines if ln.startswith("output ")]
    assert outs == [str((tmp_path / "t.png").resolve())] and "done in 1.0s" in lines


def test_roof_prints_only_surviving_outputs(tmp_path, art, capsys):
    lay_path = roof_layout(tmp_path)
    assert tabletop.main(["roof", str(lay_path), "--out-dir", str(tmp_path / "r")]) == 0
    outs = [ln[7:] for ln in capsys.readouterr().out.splitlines() if ln.startswith("output ")]
    assert sorted(Path(p).name for p in outs) == ["roof-1.png", "roof-2.png", "roof-map.png", "roofs.json"]
    assert all(Path(p).is_file() for p in outs)


def test_anim_rerun_with_another_extension_replaces_the_material_layer(tmp_path, art, monkeypatch):
    lay_path = water_layout(tmp_path)
    monkeypatch.setattr(assets, "find_ffmpeg", lambda: None)
    assert tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(lay_path.parent / "W.webm")]) == 0
    assert tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(lay_path.parent / "W.mp4")]) == 0
    assert [ly["path"] for ly in layout.load(lay_path).data["art"]["layers"]] == ["W.mp4"]


@pytest.mark.parametrize("size", ["inf", "nan", "0.1", "21", "-1"])
def test_token_size_must_be_finite_and_in_range(tmp_path, art, size):
    assert tabletop.main(["token", "--prompt", "x", "--size", size, "--out", str(tmp_path / "t.png")]) == 1
    assert art.calls == []


def test_token_diameter_below_the_minimum_exits_1(tmp_path, art, capsys):
    assert tabletop.main(["token", "--prompt", "x", "--size", "0.25", "--grid", "square:20",
                          "--out", str(tmp_path / "t.png")]) == 1
    assert "too small" in capsys.readouterr().err and art.calls == []
    assert tabletop.main(["token", "--prompt", "x", "--size", "0.25", "--out", str(tmp_path / "t.png")]) == 0


def test_token_default_backdrop_fills_inside_the_ring_and_none_keeps_transparency():
    bust = np.zeros((100, 100, 4), np.uint8)
    for y, x in ((0, 0), (0, 96), (96, 0), (96, 96)):
        bust[y:y + 4, x:x + 4] = (200, 30, 30, 255)      # opaque corners only: the box is full, the middle empty
    im = Image.fromarray(bust, "RGBA")
    a = np.asarray(assets.ring_token(im, "gold", 140))
    yy, xx = np.mgrid[0:140, 0:140]
    inside = (xx - 69.5) ** 2 + (yy - 69.5) ** 2 < (70 - 8) ** 2
    assert (a[:, :, 3][inside] == 255).all()
    assert tuple(a[70, 70][:3]) == (0x3A, 0x36, 0x32)
    bare = np.asarray(assets.ring_token(im, "gold", 140, backdrop="none"))
    assert (bare[:, :, 3][inside] < 255).any()


def test_token_backdrop_colour_is_validated(tmp_path, art):
    out = tmp_path / "t.png"
    assert tabletop.main(["token", "--prompt", "x", "--backdrop", "teal", "--out", str(out)]) == 1
    assert tabletop.main(["token", "--prompt", "x", "--backdrop", "#102030", "--out", str(out)]) == 0
    assert tabletop.main(["token", "--prompt", "x", "--backdrop", "none", "--out", str(out)]) == 0

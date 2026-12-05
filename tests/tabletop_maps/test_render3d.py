"""render3d: previews and STL tokens. Blender is patched at tmaps.tools for the logic tests; the real-Blender tests run
the scripts headless with Cycles on the CPU at tiny sizes and are skipped when Blender is not installed. local-ai-art
is patched to fail the test on any call: this flow never uses it."""
import json
import re
import os
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import tabletop
from tmaps import assets, engine, layout, prop3d, sidecar, tools
from tmaps.gltf import Mesh
from tmaps.stl import write_stl

from .test_assets import ArtFake, arg, water_layout
from .test_export import square_dungeon, save

SAY = "this file comes from a miniature you own; it is never sent to AI tools (the seller's terms)"
NO_BLENDER = "this step needs Blender; run Setup-Tabletop.ps1 -Plan -Blender"


class FakeBlender:
    """Stands in for tools.run_blender: records the call and 'renders' a picture into the output path."""

    def __init__(self):
        self.calls = []
        self.code = 0
        self.write = True
        self.size = None
        self.blank = False

    def __call__(self, script, args, timeout_s=1800):
        args = [str(a) for a in args]
        self.calls.append((Path(script).name, args))
        name = Path(script).name
        if self.write:
            out = Path(args[1])
            if name == "render_stl_token.py":
                px = int(args[3])
                im = np.zeros((px, px, 4), np.uint8)
                if not self.blank:
                    im[px // 4:3 * px // 4, px // 3:2 * px // 3] = (150, 150, 150, 255)    # a tall figure on clear film
                Image.fromarray(im, "RGBA").save(out, format="PNG")
            else:
                w, h = (int(v) for v in args[3].split("x"))
                Image.new("RGB", self.size or (w, h), (120, 130, 140)).save(out, format="PNG")
        return subprocess.CompletedProcess([], self.code, "", "boom: something broke\n" if self.code else "")


@pytest.fixture
def blender(monkeypatch):
    fake = FakeBlender()
    monkeypatch.setattr(tools, "blender", lambda: Path("blender.exe"))
    monkeypatch.setattr(tools, "require_blender", lambda: Path("blender.exe"))
    monkeypatch.setattr(tools, "run_blender", fake)
    return fake


@pytest.fixture
def no_ai(monkeypatch):
    """Any local-ai-art call fails the test."""
    def boom(*a, **k):
        raise AssertionError("local-ai-art was called")

    monkeypatch.setattr(engine, "run", boom)
    monkeypatch.setattr(engine, "require_art", boom)


def tok(*a):
    return tabletop.main(["render3d", "stl-token", *map(str, a)])


def prev(*a):
    return tabletop.main(["render3d", "preview", *map(str, a)])


def stl_file(tmp_path, name="hero.stl"):
    n = 12
    ang = np.linspace(0, 2 * np.pi, n, endpoint=False)
    ring = np.stack([10 * np.cos(ang), 10 * np.sin(ang), np.zeros(n)], axis=1)
    pos = np.concatenate([ring, ring + [0, 0, 20], [[0, 0, 0]], [[0, 0, 20]]]).astype(np.float32)
    idx = []
    for i in range(n):
        j = (i + 1) % n
        idx += [[i, j, n + i], [j, n + j, n + i], [2 * n, j, i], [2 * n + 1, n + i, n + j]]
    p = tmp_path / name
    write_stl(Mesh(positions=pos, normals=None, uvs=None, colors=None, indices=np.array(idx, np.uint32)), p)
    return p


def leftovers(folder):
    return sorted(p.name for p in Path(folder).iterdir() if p.name.endswith(".tmp"))


# ---- stl-token --------------------------------------------------------------------------------------

def test_stl_token_writes_a_ringed_transparent_token_marked_as_user_stl(tmp_path, blender, no_ai, capsys):
    out = tmp_path / "t" / "TOKEN.png"
    assert tok(stl_file(tmp_path), "--px", 140, "--out", out) == 0
    a = np.asarray(Image.open(out).convert("RGBA"))
    assert a.shape == (140, 140, 4)
    assert all(a[y, x, 3] == 0 for y, x in ((0, 0), (0, -1), (-1, 0), (-1, -1)))        # transparent corners
    assert tuple(int(v) for v in a[70, 140 - 3][:3]) == (0xD4, 0xAF, 0x37)             # the gold ring
    side = out.with_name("TOKEN.png.source.json")
    assert json.loads(side.read_text(encoding="utf-8")) == {"ai": False, "source": "user-stl", "file": "hero.stl"}
    assert sidecar.png_has_marker(out) is True                                          # the text chunk is in the file
    assert Image.open(out).text[sidecar.PNG_KEY] == "user-stl"
    assert sorted(p.name for p in out.parent.iterdir()) == ["TOKEN.png", "TOKEN.png.source.json"]
    said = capsys.readouterr().out
    assert f"output {out.resolve()}" in said and f"output {side.resolve()}" in said


def test_stl_token_blender_call_uses_cycles_on_the_cpu_by_default(tmp_path, blender, no_ai):
    assert tok(stl_file(tmp_path), "--out", tmp_path / "t.png") == 0
    (script, args), = blender.calls
    assert script == "render_stl_token.py"
    assert args[0].endswith("hero.stl") and args[2:] == ["top", "560", "cycles", "32"]      # 280 px token, 2x render


def test_stl_token_options_pass_through(tmp_path, blender, no_ai, capsys):
    assert tok(stl_file(tmp_path), "--view", "front", "--engine", "eevee", "--samples", 8, "--px", 100,
               "--out", tmp_path / "t.png") == 0
    (script, args), = blender.calls
    assert args[2:] == ["front", "256", "eevee", "8"]
    assert "GPU" in capsys.readouterr().out


@pytest.mark.parametrize("shape,size", [("hex-flat", (81, 70)), ("hex-pointy", (70, 81)), ("square", (70, 70))])
def test_stl_token_grid_sets_the_shape_and_default_size(tmp_path, blender, no_ai, shape, size):
    out = tmp_path / "t.png"
    assert tok(stl_file(tmp_path), "--grid", f"{shape}:70", "--out", out) == 0
    assert Image.open(out).size == size


def test_stl_token_ring_none_and_backdrop_none(tmp_path, blender, no_ai):
    out = tmp_path / "t.png"
    assert tok(stl_file(tmp_path), "--ring", "none", "--backdrop", "none", "--px", 100, "--out", out) == 0
    a = np.asarray(Image.open(out).convert("RGBA"))
    assert a[50, 3, 3] == 0                                  # no backdrop disc and no ring at the edge of the circle
    assert a[50, 50, 3] == 255


def test_stl_token_shows_the_whole_figure_inside_the_ring(tmp_path, blender, no_ai):
    out = tmp_path / "t.png"
    assert tok(stl_file(tmp_path), "--px", 200, "--view", "front", "--out", out) == 0
    a = np.asarray(Image.open(out).convert("RGBA")).astype(int)
    grey = (abs(a[:, :, :3] - 150).max(axis=2) < 6) & (a[:, :, 3] == 255)
    ys, xs = np.nonzero(grey)
    assert ys.min() > 6 and ys.max() < 194                   # the figure's top and bottom are inside the ring (6 px)


@pytest.mark.parametrize("bad", [["--ring", "purple"], ["--px", 3], ["--backdrop", "red"], ["--grid", "tri:70"]])
def test_stl_token_bad_options_exit_1_before_blender(tmp_path, blender, no_ai, bad):
    assert tok(stl_file(tmp_path), *bad, "--out", tmp_path / "t.png") == 1
    assert blender.calls == [] and not (tmp_path / "t.png").exists()


def test_stl_token_bad_size_names_size(tmp_path, blender, no_ai, capsys):
    for bad in ("0.01", "50", "20"):         # outside 0.25-20 cells, and one that makes a token over 4096 px
        assert tok(stl_file(tmp_path), "--size", bad, "--grid", "square:300", "--out", tmp_path / "t.png") == 1
        assert "--size" in capsys.readouterr().err
    assert blender.calls == []


def test_stl_token_bad_input_exits_1(tmp_path, blender, no_ai, capsys):
    assert tok(tmp_path / "missing.stl", "--out", tmp_path / "t.png") == 1
    (tmp_path / "a.obj").write_text("x")
    assert tok(tmp_path / "a.obj", "--out", tmp_path / "t.png") == 1
    assert tok(stl_file(tmp_path), "--out", tmp_path / "t.jpg") == 1
    assert tok(stl_file(tmp_path), "--out", tmp_path) == 1
    assert blender.calls == []


def test_stl_token_without_blender_exits_2_and_writes_nothing(tmp_path, monkeypatch, no_ai, capsys):
    monkeypatch.setattr(tools, "blender", lambda: None)
    out = tmp_path / "new" / "t.png"
    assert tok(stl_file(tmp_path), "--out", out) == 2
    assert NO_BLENDER in capsys.readouterr().err
    assert not out.exists() and not out.parent.exists() and not out.with_name("t.png.source.json").exists()


@pytest.mark.parametrize("mode", ["fail", "no-file", "empty-film"])
def test_stl_token_render_failure_leaves_nothing(tmp_path, blender, no_ai, capsys, mode):
    blender.code = 1 if mode == "fail" else 0
    blender.write = mode != "no-file"
    blender.blank = mode == "empty-film"
    out = tmp_path / "new" / "TOKEN.png"
    assert tok(stl_file(tmp_path), "--out", out) == 1
    assert not out.parent.exists()
    assert capsys.readouterr().err.strip()


def test_stl_token_failure_keeps_an_earlier_token_and_its_record(tmp_path, blender, no_ai):
    out = tmp_path / "TOKEN.png"
    assert tok(stl_file(tmp_path), "--out", out) == 0
    before = (out.read_bytes(), out.with_name("TOKEN.png.source.json").read_bytes())
    blender.code = 1
    assert tok(stl_file(tmp_path), "--out", out) == 1
    assert (out.read_bytes(), out.with_name("TOKEN.png.source.json").read_bytes()) == before
    assert leftovers(tmp_path) == []


def test_stl_token_leaves_no_work_folder_behind(tmp_path, blender, no_ai, monkeypatch):
    systmp = tmp_path / "systmp"
    systmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(systmp))
    assert tok(stl_file(tmp_path), "--out", tmp_path / "t.png") == 0
    assert list(systmp.iterdir()) == []


# ---- the rule: what a token from an STL can never do -----------------------------------------------

@pytest.fixture
def art(monkeypatch, tmp_path):
    monkeypatch.setattr(engine, "require_art", lambda: Path("art"))
    fake = ArtFake()
    monkeypatch.setattr(engine, "run", fake)
    return fake


def made_token(tmp_path, blender, name="TOKEN.png"):
    out = tmp_path / name
    assert tok(stl_file(tmp_path), "--out", out) == 0
    return out


def test_a_rendered_token_is_refused_by_token_image_with_zero_engine_calls(tmp_path, blender, art, capsys):
    t = made_token(tmp_path, blender)
    capsys.readouterr()
    assert tabletop.main(["token", "--image", str(t), "--out", str(tmp_path / "again.png")]) == 1
    assert capsys.readouterr().err == SAY + "\n"
    assert art.calls == [] and not (tmp_path / "again.png").exists()


def test_a_copy_without_the_record_is_refused_by_its_text_chunk(tmp_path, blender, art):
    t = made_token(tmp_path, blender)
    (tmp_path / "other").mkdir()
    copy = tmp_path / "other" / "mine.png"
    copy.write_bytes(t.read_bytes())
    assert tabletop.main(["token", "--image", str(copy), "--out", str(tmp_path / "again.png")]) == 1
    assert art.calls == []


def test_the_marker_survives_a_token_made_from_a_transparent_render(tmp_path, blender, art):
    """token --image of an untagged picture is fine; only the marked file is refused."""
    t = made_token(tmp_path, blender)
    plain = tmp_path / "plain.png"
    Image.open(t).save(plain)                                # a re-save drops the chunk: the documented limit
    assert tabletop.main(["token", "--image", str(plain), "--out", str(tmp_path / "ok.png")]) == 0
    assert art.of("cutout") == []                            # real alpha: ringed with no model


def test_token_image_refuses_an_stl_path_and_a_record_without_a_png_chunk(tmp_path, art, capsys):
    assert tabletop.main(["token", "--image", str(tmp_path / "x.stl"), "--out", str(tmp_path / "o.png")]) == 1
    img = tmp_path / "r.png"
    Image.new("RGBA", (8, 8), (1, 2, 3, 255)).save(img)
    sidecar.write_user_stl_sidecar(img, "m.stl")
    assert tabletop.main(["token", "--image", str(img), "--out", str(tmp_path / "o.png")]) == 1
    assert art.calls == []
    assert capsys.readouterr().err.count(SAY) == 2


def test_the_check_runs_before_a_missing_local_ai_art(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(engine, "art_skill", lambda: None)
    img = tmp_path / "r.png"
    Image.new("RGBA", (8, 8), (1, 2, 3, 255)).save(img)
    sidecar.write_user_stl_sidecar(img, "m.stl")
    assert tabletop.main(["token", "--image", str(img), "--out", str(tmp_path / "o.png")]) == 1
    assert capsys.readouterr().err == SAY + "\n"


def test_prop3d_refuses_a_rendered_token_with_the_exact_message(tmp_path, blender, art, capsys):
    t = made_token(tmp_path, blender)
    capsys.readouterr()
    assert tabletop.main(["prop3d", "--image", str(t), "--out", str(tmp_path / "p.glb")]) == 1
    assert capsys.readouterr().err == SAY + "\n"
    assert art.calls == []


def test_anim_refuses_a_painted_map_that_is_a_rendered_token(tmp_path, art, capsys):
    lay_path = water_layout(tmp_path)
    map_path = lay_path.parent / "MAP.png"
    sidecar.write_user_stl_sidecar(map_path, "m.stl")
    assert tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(tmp_path / "L.webm")]) == 1
    assert SAY in capsys.readouterr().err
    assert art.of("animate") == [] and art.of("status") == []


def test_paint_roof_and_prop_take_no_user_image(tmp_path):
    """The commands that have no image input cannot be handed a tagged file: their parsers have no such flag."""
    for words in (["paint"], ["roof"], ["prop"]):
        helped = subprocess.run([os.sys.executable, "-I", str(Path(tabletop.__file__)), *words, "--help"],
                                capture_output=True, text=True, encoding="utf-8").stdout
        assert "--image" not in helped and "--style-image" not in helped, words


# ---- preview ---------------------------------------------------------------------------------------

def glb_file(tmp_path, name="map.glb"):
    p = tmp_path / name
    p.write_bytes(b"glTF" + b"\0" * 20)
    return p


def test_preview_calls_the_script_and_moves_the_png_into_place(tmp_path, blender, capsys):
    out = tmp_path / "o" / "P.png"
    assert prev(glb_file(tmp_path), "--size", "320x200", "--out", out) == 0
    (script, args), = blender.calls
    assert script == "render_preview.py" and args[2:] == ["iso", "320x200", "cycles", "32"]
    assert Image.open(out).size == (320, 200) and leftovers(out.parent) == []
    assert f"output {out.resolve()}" in capsys.readouterr().out


def test_preview_view_engine_and_samples(tmp_path, blender, capsys):
    assert prev(glb_file(tmp_path), "--view", "top", "--engine", "eevee", "--samples", 4, "--size", "64x64",
                "--out", tmp_path / "P.png") == 0
    assert blender.calls[0][1][2:] == ["top", "64x64", "eevee", "4"]
    assert "GPU" in capsys.readouterr().out


def test_preview_default_size_is_1600x1000(tmp_path, blender):
    assert prev(glb_file(tmp_path), "--out", tmp_path / "P.png") == 0
    assert blender.calls[0][1][3] == "1600x1000"


@pytest.mark.parametrize("bad", [["--size", "wide"], ["--size", "5x5"], ["--size", "99999x100"], ["--samples", 0],
                                 ["--view", "side"], ["--engine", "gpu"]])
def test_preview_bad_options_exit_1(tmp_path, blender, bad):
    assert prev(glb_file(tmp_path), *bad, "--out", tmp_path / "P.png") == 1
    assert blender.calls == []


def test_preview_bad_input_exits_1(tmp_path, blender):
    assert prev(tmp_path / "none.glb", "--out", tmp_path / "P.png") == 1
    (tmp_path / "m.gltf").write_text("{}")
    assert prev(tmp_path / "m.gltf", "--out", tmp_path / "P.png") == 1
    assert prev(glb_file(tmp_path), "--out", tmp_path / "P.jpg") == 1
    assert blender.calls == []


def test_preview_without_blender_exits_2_with_the_message(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(tools, "blender", lambda: None)
    out = tmp_path / "new" / "P.png"
    assert prev(glb_file(tmp_path), "--out", out) == 2
    assert NO_BLENDER in capsys.readouterr().err
    assert not out.parent.exists()


@pytest.mark.parametrize("mode", ["fail", "no-file", "wrong-size"])
def test_preview_failure_leaves_no_partial_png(tmp_path, blender, capsys, mode):
    blender.code = 1 if mode == "fail" else 0
    blender.write = mode != "no-file"
    blender.size = (7, 7) if mode == "wrong-size" else None
    out = tmp_path / "new" / "P.png"
    assert prev(glb_file(tmp_path), "--size", "64x64", "--out", out) == 1
    assert not out.parent.exists()
    assert capsys.readouterr().err.strip()


def test_preview_failure_keeps_an_earlier_preview(tmp_path, blender):
    out = tmp_path / "P.png"
    assert prev(glb_file(tmp_path), "--size", "64x64", "--out", out) == 0
    before = out.read_bytes()
    blender.code = 1
    assert prev(glb_file(tmp_path), "--size", "64x64", "--out", out) == 1
    assert out.read_bytes() == before and leftovers(tmp_path) == []


# ---- real Blender (headless, Cycles on the CPU, tiny sizes) ---------------------------------------------

real = pytest.mark.skipif(tools.blender() is None, reason="Blender is not installed")


@real
def test_real_preview_renders_the_exported_scene_on_the_cpu(tmp_path):
    lay = square_dungeon()
    lay_path = save(lay, tmp_path)
    assert tabletop.main(["export", str(lay_path), "--to", "glb", "--out", str(tmp_path / "exp")]) == 0
    glb = next((tmp_path / "exp").rglob("map.glb"))
    for view, size in (("iso", (320, 200)), ("top", (200, 200))):
        out = tmp_path / f"{view}.png"
        assert prev(glb, "--view", view, "--size", f"{size[0]}x{size[1]}", "--samples", 4, "--out", out) == 0
        im = Image.open(out)
        assert im.size == size
        a = np.asarray(im.convert("RGB")).astype(int)
        assert a.std() > 8                                   # the scene is in the picture, not a blank frame
    # the scripts report the engine they used: Cycles on the CPU, never the GPU
    probe = tools.run_blender(Path(tools.__file__).parents[1] / "blender" / "render_preview.py",
                              [glb, tmp_path / "probe.png", "iso", "64x64", "cycles", 2])
    assert probe.returncode == 0 and "engine CYCLES device CPU" in probe.stdout, probe.stdout + probe.stderr


@real
def test_real_stl_token_has_transparent_corners_a_ring_and_the_marks(tmp_path):
    out = tmp_path / "TOKEN.png"
    assert tok(stl_file(tmp_path), "--px", 96, "--samples", 4, "--out", out) == 0
    a = np.asarray(Image.open(out).convert("RGBA"))
    assert a.shape == (96, 96, 4)
    assert all(a[y, x, 3] == 0 for y, x in ((0, 0), (0, -1), (-1, 0), (-1, -1)))
    assert tuple(int(v) for v in a[48, 96 - 2][:3]) == (0xD4, 0xAF, 0x37)
    assert a[48, 48, 3] == 255
    assert sidecar.is_user_stl(out) and sidecar.png_has_marker(out)


@real
def test_real_front_view_token_renders(tmp_path):
    out = tmp_path / "front.png"
    assert tok(stl_file(tmp_path), "--view", "front", "--px", 96, "--samples", 4, "--ring", "none", "--out", out) == 0
    a = np.asarray(Image.open(out).convert("RGBA"))
    assert a[48, 48, 3] == 255 and a[0, 0, 3] == 0


@real
def test_real_broken_stl_fails_cleanly(tmp_path):
    bad = tmp_path / "bad.stl"
    bad.write_bytes(b"this is not an stl")
    out = tmp_path / "o" / "TOKEN.png"
    assert tok(bad, "--samples", 2, "--out", out) == 1
    assert not out.parent.exists()


# ---- fix round 1: --hide-roof, --px note, cycles denoiser on the CPU -------------------------------------

def test_preview_hide_roof_is_off_by_default_and_passed_when_asked(tmp_path, blender):
    assert prev(glb_file(tmp_path), "--size", "64x64", "--out", tmp_path / "a.png") == 0
    assert "hide-roof" not in blender.calls[0][1]
    assert prev(glb_file(tmp_path), "--size", "64x64", "--hide-roof", "--out", tmp_path / "b.png") == 0
    assert blender.calls[1][1][-1] == "hide-roof" and blender.calls[1][1][2:6] == ["iso", "64x64", "cycles", "32"]


def test_blender_scripts_hide_roof_nodes_and_keep_the_denoiser_on_the_cpu():
    root = Path(tools.__file__).parents[1] / "blender"
    preview_src = (root / "render_preview.py").read_text(encoding="utf-8")
    common_src = (root / "_common.py").read_text(encoding="utf-8")
    assert "hide-roof" in preview_src and 'startswith("roof")' in preview_src
    assert "denoising_use_gpu = False" in common_src


@real
def test_real_preview_hide_roof_removes_roof_nodes(tmp_path):
    lay = square_dungeon()
    Image.new("RGBA", (70, 70), (200, 50, 50, 255)).save(tmp_path / "roof.png")
    lay.data["art"]["layers"] = [{"kind": "roof", "path": "roof.png", "x": 70, "y": 70, "w": 140, "h": 140,
                                  "level": lay.data["levels"][0]["id"]}]
    lay_path = save(lay, tmp_path)
    assert tabletop.main(["export", str(lay_path), "--to", "glb", "--out", str(tmp_path / "exp")]) == 0
    glb = next((tmp_path / "exp").rglob("map.glb"))
    script = Path(tools.__file__).parents[1] / "blender" / "render_preview.py"
    shown = tools.run_blender(script, [glb, tmp_path / "s.png", "top", "64x64", "cycles", 2])
    hidden = tools.run_blender(script, [glb, tmp_path / "h.png", "top", "64x64", "cycles", 2, "hide-roof"])
    assert shown.returncode == 0 and hidden.returncode == 0, shown.stderr + hidden.stderr
    assert "roof objects" not in shown.stdout
    assert re.search(r"hid [1-9]\d* roof", hidden.stdout), hidden.stdout
    a = np.asarray(Image.open(tmp_path / "s.png").convert("RGB")).astype(int)
    b = np.asarray(Image.open(tmp_path / "h.png").convert("RGB")).astype(int)
    assert np.abs(a - b).mean() > 1


def test_stl_token_size_in_cells_scales_the_cell_and_conflicts_with_px(tmp_path, blender, no_ai, capsys):
    out = tmp_path / "big.png"
    assert tok(stl_file(tmp_path), "--grid", "square:70", "--size", 2, "--out", out) == 0
    assert Image.open(out).size == (140, 140)
    assert tok(stl_file(tmp_path), "--grid", "square:70", "--size", 2, "--px", 100, "--out", tmp_path / "x.png") == 1
    assert "not both" in capsys.readouterr().err
    assert tok(stl_file(tmp_path), "--grid", "square:70", "--size", 99, "--out", tmp_path / "y.png") == 1
    assert not (tmp_path / "y.png").exists()


def test_stl_token_says_when_px_overrides_the_grid_cell(tmp_path, blender, no_ai, capsys):
    assert tok(stl_file(tmp_path), "--grid", "square:70", "--px", 100, "--out", tmp_path / "a.png") == 0
    assert "--px 100 sets the diameter" in capsys.readouterr().out
    assert tok(stl_file(tmp_path), "--grid", "square:70", "--out", tmp_path / "b.png") == 0
    assert "sets the diameter" not in capsys.readouterr().out


# ---- fix round 1: the refusal comes first and reads the marks leniently -----------------------------------

def test_anim_refuses_a_tagged_map_even_when_local_ai_art_is_missing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(engine, "art_skill", lambda: None)
    lay_path = water_layout(tmp_path)
    sidecar.write_user_stl_sidecar(lay_path.parent / "MAP.png", "m.stl")
    assert tabletop.main(["anim", str(lay_path), "--material", "water", "--out", str(tmp_path / "L.webm")]) == 1
    assert capsys.readouterr().err == SAY + "\n"


@pytest.mark.parametrize("body", ['{"ai": false, "source": "USER-STL"}', '{"ai": false}', '{"ai": false, "source": " User-Stl "}'])
def test_a_source_file_is_read_leniently(tmp_path, body):
    img = tmp_path / "r.png"
    Image.new("RGBA", (8, 8), (1, 2, 3, 255)).save(img)
    sidecar.sidecar_path(img).write_text(body, encoding="utf-8")
    assert sidecar.is_user_stl(img)


def test_a_source_file_that_says_ai_is_fine_stays_allowed(tmp_path):
    img = tmp_path / "r.png"
    Image.new("RGBA", (8, 8), (1, 2, 3, 255)).save(img)
    sidecar.sidecar_path(img).write_text('{"ai": true, "source": "txt2img"}', encoding="utf-8")
    assert not sidecar.is_user_stl(img)

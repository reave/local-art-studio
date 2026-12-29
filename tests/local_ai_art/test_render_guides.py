"""render-guides: finding Blender, the command's refusals, and turning Blender's passes into guide images. The last
tests run the real script and are skipped when Blender isn't installed."""
import json
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import comfy
import lart_profile
from lart_art import blender, guided, passes
from lart_art.lora import dataset

SIZE = (320, 256)


def _disk(size=SIZE):
    w, h = size
    y, x = np.mgrid[:h, :w]
    return (x - w / 2) ** 2 + (y - h / 2) ** 2 < (h / 3) ** 2


def _passes(size=SIZE, depth=None):
    """One view's depth and normal passes: a flat disk facing the camera."""
    m = _disk(size)
    d = np.zeros((*m.shape, 4), np.uint8)
    d[m] = (200, 200, 200, 255)
    if depth is not None:
        d[m, :3] = depth[m][:, None]
    n = np.zeros_like(d)
    n[m] = (128, 128, 255, 255)
    return d, n


class FakeBlender:
    """Stands in for blender.run: writes the passes the job asks for."""

    def __init__(self, code=0, said="", skip=()):
        self.code, self.said, self.skip, self.jobs = code, said, skip, []

    def __call__(self, exe, script, args, timeout_s=1800):
        job = json.loads(Path(args[0]).read_text(encoding="utf-8"))
        self.jobs.append(job)
        out = Path(job["out"])
        depth, normal = _passes(tuple(job["size"]))
        for v in job["views"]:
            for kind, a in (("depth", depth), ("normal", normal)):
                if f"{v}_{kind}" not in self.skip:
                    Image.fromarray(a).save(out / f"{v}_{kind}.png")
        if not self.code:
            (out / "scene.json").write_text(json.dumps({
                "blender": "5.2.5",
                "views": {v: {"projection": "orthographic", "metres_per_pixel": 0.01} for v in job["views"]},
                "objects": [{"name": "hull", "min": [0, 0, 0], "max": [4, 1, 1]},
                            {"name": "lamp", "min": [1, 0, 3], "max": [1.2, 0.2, 3.2]}]}), encoding="utf-8")
        return subprocess.CompletedProcess([], self.code, "", self.said)


@pytest.fixture
def fake(monkeypatch):
    f = FakeBlender()
    monkeypatch.setattr(blender, "find", lambda cfg: Path("blender.exe"))
    monkeypatch.setattr(blender, "run", lambda *a, **k: f(*a, **k))
    return f


@pytest.fixture
def cli(monkeypatch, tmp_path):
    monkeypatch.setattr(comfy, "init", lambda: None)
    monkeypatch.setattr(comfy, "CONFIG", {})

    def run(*args):
        with pytest.raises(SystemExit) as e:
            comfy.main(["render-guides", *map(str, args)])
            raise SystemExit(0)
        return e.value.code

    return run


@pytest.fixture
def model(tmp_path):
    p = tmp_path / "ship é.glb"
    p.write_bytes(b"glb")
    return p


# ---------------------------------------------------------------- finding Blender
def _exe(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


@pytest.fixture
def no_blender(monkeypatch, tmp_path):
    monkeypatch.setattr(blender.shutil, "which", lambda name: None)
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "pf"))
    monkeypatch.delenv("ProgramW6432", raising=False)
    return tmp_path / "pf" / "Blender Foundation"


def test_blender_search_order(no_blender, monkeypatch, tmp_path):
    with pytest.raises(blender.BlenderMissing, match="needs Blender"):
        blender.find({})
    _exe(no_blender / "Blender 5.3" / "blender.exe")
    newest = _exe(no_blender / "Blender 5.10" / "blender.exe")
    _exe(no_blender / "Blender beta" / "blender.exe")
    assert blender.find({}) == newest
    monkeypatch.setattr(blender.shutil, "which", lambda name: "from-path")
    assert blender.find({}) == Path("from-path")
    theirs = _exe(tmp_path / "tabletop" / "blender.exe")
    lart_profile.save("tabletop-maps", {"blender": str(theirs)})
    assert blender.find({"blender": None}) == theirs
    mine = _exe(tmp_path / "mine" / "blender.exe")
    assert blender.find({"blender": str(mine)}) == mine


@pytest.mark.parametrize("skill", ["local-ai-art", "tabletop-maps"])
def test_a_configured_blender_that_is_gone_is_named_not_replaced(skill, no_blender, tmp_path):
    _exe(no_blender / "Blender 5.3" / "blender.exe")
    gone = {"blender": str(tmp_path / "gone.exe")}
    if skill == "tabletop-maps":
        lart_profile.save(skill, gone)
    with pytest.raises(blender.BlenderMissing) as e:
        blender.find(gone if skill == "local-ai-art" else {})
    assert "gone.exe" in str(e.value) and f"{skill}.json" in str(e.value)


def test_blender_runs_without_the_users_settings_or_blend_scripts(monkeypatch):
    seen = []
    monkeypatch.setattr(blender.subprocess, "run", lambda cmd, **k: seen.append(cmd))
    blender.run("b.exe", "s.py", ["job.json"])
    cmd = seen[0]
    assert cmd[-2:] == ["--", "job.json"] and cmd[cmd.index("-P") + 1] == "s.py"
    for flag in ("-b", "--factory-startup", "--disable-autoexec"):
        assert flag in cmd[:cmd.index("-P")]

    def slow(cmd, **k):
        raise subprocess.TimeoutExpired(cmd, 5)

    monkeypatch.setattr(blender.subprocess, "run", slow)
    r = blender.run("b.exe", "s.py", [], timeout_s=5)
    assert r.returncode == 1 and "timed out" in r.stderr


# ---------------------------------------------------------------- the command
def test_writes_every_guide_and_the_measurements(cli, fake, model, tmp_path, capsys):
    out = tmp_path / "new" / "guides"
    assert cli(model, "--out", out, "--views", "side,top,side", "--size", "320x256", "--rotate", "0,0,90") == 0
    job = fake.jobs[0]
    assert (job["views"], job["size"], job["objects"], job["rotate"]) == (["side", "top"], [320, 256], [], [0, 0, 90])
    assert {p.name for p in out.iterdir()} == {f"{v}_{k}.png" for v in ("side", "top") for k in passes.KINDS} | {"guides.json"}
    data = json.loads((out / "guides.json").read_text(encoding="utf-8"))
    assert data["source"] == model.name and data["floating"] == ["lamp"]
    assert data["views"]["side"]["metres_per_pixel"] == 0.01 and 0.2 < data["views"]["side"]["coverage"] < 0.4
    said = capsys.readouterr().out
    assert "WARNING: 1 object(s)" in said and "lamp" in said and said.count("output ") == 13


def test_picked_objects_are_not_called_floating(cli, fake, model, tmp_path, capsys):
    assert cli(model, "--out", tmp_path / "g", "--size", "320x256", "--object", "hull", "--object", "lamp") == 0
    assert fake.jobs[0]["objects"] == ["hull", "lamp"] and "WARNING" not in capsys.readouterr().out


def test_the_guides_fit_the_lora_headings(cli, fake, model, tmp_path):
    assert cli(model, "--out", tmp_path / "g", "--size", "320x256") == 0
    assert set(passes.VIEWS) == set(dataset.HEADING_VIEW_TAGS)
    pairs = dataset.heading_pairs(tmp_path / "g")
    assert {t for t, *_ in pairs} == set(passes.VIEWS)
    assert all(depth.name.endswith("_depthguide.png") and clay for _, depth, _, clay in pairs)


def test_no_blender_is_exit_2(cli, no_blender, model, tmp_path, capsys):
    assert cli(model, "--out", tmp_path / "g") == 2
    assert "needs Blender" in capsys.readouterr().err and not (tmp_path / "g").exists()


@pytest.mark.parametrize("args, why", [(("--size", "1000x1000"), "multiples of 16"), (("--size", "big"), "multiples of 16"),
                                       (("--views", "side,back"), "threequarter"), (("--views", ","), "threequarter"),
                                       (("--rotate", "90"), "three angles"), (("--rotate", "0,nan,0"), "three angles")])
def test_bad_options_never_start_blender(cli, fake, model, tmp_path, args, why):
    assert why in cli(model, "--out", tmp_path / "g", *args)
    assert not fake.jobs


def test_a_users_miniature_is_refused(cli, fake, model, tmp_path):
    stl = tmp_path / "mini.stl"
    stl.write_bytes(b"x")
    assert "never sent to AI" in cli(stl, "--out", tmp_path / "g")
    Path(str(model) + ".source.json").write_text('{"ai": false, "source": "user-stl"}')
    assert "never sent to AI" in cli(model, "--out", tmp_path / "g")
    assert not fake.jobs


def test_wrong_or_missing_model(cli, fake, tmp_path):
    (tmp_path / "a.fbx").write_bytes(b"x")
    assert "must be one of" in cli(tmp_path / "a.fbx", "--out", tmp_path / "g")
    assert "not found" in cli(tmp_path / "b.glb", "--out", tmp_path / "g")
    assert not fake.jobs


@pytest.mark.parametrize("fake_args, why", [
    ({"code": 1, "said": "noise\nrender_guides failed: no object named x\nmore"}, "no object named x"),
    ({"code": 1}, "no reason"), ({"skip": ("top_normal",)}, "top_normal.png")])
def test_a_failed_render_leaves_earlier_guides_alone(cli, fake, model, tmp_path, fake_args, why):
    out = tmp_path / "g"
    out.mkdir()
    (out / "side_depth.png").write_bytes(b"kept")
    fake.__init__(**fake_args)
    assert why in cli(model, "--out", out)
    assert [p.name for p in out.iterdir()] == ["side_depth.png"] and (out / "side_depth.png").read_bytes() == b"kept"


# ---------------------------------------------------------------- the images
def test_a_flat_disk_gives_an_outline_only(tmp_path):
    g = passes.guide_images(*_passes())
    lines, solid = np.asarray(g["lineart"]) > 0, _disk()
    assert lines.any() and not (lines & ~solid).any()
    assert not lines[128 - 40:128 + 40, 160 - 40:160 + 40].any()
    g["mask"].save(tmp_path / "m.png")
    assert (guided.load_mask(tmp_path / "m.png") == solid).all()
    assert guided.passes(guided.score(np.asarray(g["clay"]), solid))
    assert (np.asarray(g["depthguide"])[~solid] == 0).all()


def test_a_steep_slope_is_not_a_line_but_a_step_is():
    x = np.tile(np.arange(SIZE[0]), (SIZE[1], 1))
    inner = (slice(128 - 30, 128 + 30), slice(160 - 30, 160 + 30))
    slope = np.asarray(passes.guide_images(*_passes(depth=np.clip((x - 75) * 1.5, 25, 255)))["lineart"])
    assert not slope[inner].any()
    step = np.asarray(passes.guide_images(*_passes(depth=np.where(x < 160, 100, 120)))["lineart"])
    assert step[inner].any(axis=1).all()


def test_a_grainy_surface_is_not_drawn_but_a_crease_on_it_is():
    """An image3d mesh has bumpy normals; the line guide must not turn that into speckle."""
    depth, normal = _passes()
    solid = _disk()
    x = np.tile(np.arange(SIZE[0]), (SIZE[1], 1))
    tilt = np.where(x < 160, -0.7, 0.7) + np.random.default_rng(0).normal(0, 0.12, x.shape)
    n = np.stack([tilt, np.zeros_like(tilt), np.sqrt(np.clip(1 - tilt ** 2, 0, 1))], -1)
    normal[solid, :3] = ((n[solid] * 0.5 + 0.5) * 255).clip(0, 255).astype(np.uint8)
    lines = np.asarray(passes.guide_images(depth, normal)["lineart"]) > 0
    assert lines[98:158, 156:164].any(axis=1).all()
    assert not lines[98:158, 110:150].any() and not lines[98:158, 170:210].any()


def test_floating_follows_chains_of_touching_boxes():
    def box(name, z0, z1, x=0.0):
        return {"name": name, "min": [x, 0, z0], "max": [x + 1, 1, z1]}

    base, tower, roof = box("base", 0, 1), box("tower", 1, 4), box("roof", 4, 5)
    assert passes.floating([roof, tower, base]) == []
    assert passes.floating([base, roof]) == ["roof"]
    assert passes.floating([base, roof, box("flag", 5, 6)]) == ["roof", "flag"]
    assert passes.floating([base, box("other", 0, 1, x=9)]) == []
    assert passes.floating([base]) == []


# ---------------------------------------------------------------- real Blender
@pytest.fixture(scope="module")
def real_blender():
    try:
        return blender.find({})
    except blender.BlenderMissing:
        pytest.skip("Blender is not installed")


def _obj(path, boxes):
    """An OBJ file (Y up, as Blender's importer expects) of named boxes given as ((x0, y0, z0), (x1, y1, z1)), Z up."""
    text, n = [], 0
    for name, (lo, hi) in boxes.items():
        text.append(f"o {name}")
        for i in range(8):
            x, y, z = (hi if i >> a & 1 else lo for a in range(3))
            x, y, z = x[0], y[1], z[2]
            text.append(f"v {x} {z} {-y}")
        for f in ((1, 3, 4, 2), (5, 6, 8, 7), (1, 2, 6, 5), (3, 7, 8, 4), (1, 5, 7, 3), (2, 4, 8, 6)):
            text.append("f " + " ".join(str(n + i) for i in f))
        n += 8
    path.write_text("\n".join(text) + "\n")
    return path


def _width_height(path):
    ys, xs = np.nonzero(guided.load_mask(path))
    return np.ptp(xs) + 1, np.ptp(ys) + 1


def test_real_blender_views_scale_and_rotation(real_blender, tmp_path):
    # 4 long (X), 2 wide (Y), 1 high (Z), with a mast near the +X end
    src = _obj(tmp_path / "ship.obj", {"hull": ((-2, -1, 0), (2, 1, 1)), "mast": ((1, -0.2, 1), (1.4, 0.2, 2)),
                                       "buoy": ((-1.5, 0, 1.5), (-1.3, 0.2, 1.7))})
    res = passes.render(src, tmp_path / "g", {}, size=(320, 256))
    assert res["floating"] == ["buoy"]
    for view, (w, h) in {"side": (4, 2), "front": (2, 2), "rear": (2, 2), "top": (4, 2)}.items():
        mpp = res["views"][view]["metres_per_pixel"]
        got = _width_height(tmp_path / "g" / f"{view}_mask.png")
        assert np.allclose(np.array(got) * mpp, (w, h), atol=4 * mpp), (view, got, mpp)     # soft edges add up to 2 px a side
    side = np.asarray(Image.open(tmp_path / "g" / "side_depth.png"))
    hull = side[side.shape[0] // 2 + 40, side.shape[1] // 2]
    top_row = np.nonzero(side[..., 3].any(axis=1))[0][0] + 3
    mast = np.nonzero(side[top_row, :, 3])[0]
    assert mast.min() > side.shape[1] // 2, "the +X end should be on the right of the side view"
    assert hull[0] > 250 > side[top_row, mast[len(mast) // 2], 0] > 25, "near should be white, and the mast farther"
    normal = np.asarray(Image.open(tmp_path / "g" / "side_normal.png"))[side.shape[0] // 2 + 40, side.shape[1] // 2]
    assert np.allclose(normal[:3], (128, 128, 255), atol=2)

    turned = passes.render(src, tmp_path / "t", {}, views=["side"], size=(320, 256), objects=["hull"], rotate=[0, 0, 90])
    w, h = _width_height(tmp_path / "t" / "side_mask.png")
    assert abs(w / h - 2) < 0.05 and [o["name"] for o in turned["objects"]] == ["hull"]


MAKE_BLEND = """
import bpy, sys
bpy.ops.wm.read_factory_settings(use_empty=True)
root = bpy.context.scene.collection
def cube(name, x, col):
    me = bpy.data.meshes.new(name)
    me.from_pydata([(x + a, b, c) for a in (0, 1) for b in (0, 1) for c in (0, 1)], [],
                   [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
    o = bpy.data.objects.new(name, me)
    col.objects.link(o)
    return o
cube("seen", 0, root)
cube("hidden", 5, root).hide_render = True
off = bpy.data.collections.new("off")
root.children.link(off)
off.hide_render = True
cube("in-hidden-collection", 9, off)
copies = bpy.data.objects.new("copies", None)
copies.instance_type, copies.instance_collection = "COLLECTION", off
root.objects.link(copies)
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[-1])
"""


def test_real_blender_leaves_out_what_a_blend_file_hides_and_never_saves_it(real_blender, tmp_path):
    (tmp_path / "make.py").write_text(MAKE_BLEND)
    src = tmp_path / "scene.blend"
    made = blender.run(real_blender, tmp_path / "make.py", [src])
    assert src.is_file(), made.stderr
    before = src.read_bytes()
    res = passes.render(src, tmp_path / "g", {}, views=["side"], size=(256, 256))
    assert [o["name"] for o in res["objects"]] == ["seen"] and res["instancers"] == ["copies"]
    w, h = _width_height(tmp_path / "g" / "side_mask.png")
    assert abs(w - h) <= 2 and w > 200, "a hidden object must not shrink the view"
    assert src.read_bytes() == before


def test_real_blender_names_a_missing_object(real_blender, tmp_path):
    src = _obj(tmp_path / "a.obj", {"hull": ((0, 0, 0), (1, 1, 1))})
    with pytest.raises(passes.PassError, match="no object named keel.*hull"):
        passes.render(src, tmp_path / "g", {}, views=["side"], size=(320, 256), objects=["keel"])

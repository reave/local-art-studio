"""render-shots: the shot file's checks, the camera path, VRM licences, and the hand-off to Blender. The last tests run
the real script and are skipped when Blender isn't installed."""
import json
import math
import struct
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import comfy
from lart_art import blender, shots
from lart_art.shots import shot_math

SUBJECT = {"base": (0, 0, 0), "height": 1.7, "face": (0, 0, 1.56), "facing": 0.0, "middle": (0, 0, 0.85), "size": 1.9}


def _glb(path, extensions=None, materials=(), nodes=()):
    g = {"asset": {"version": "2.0"}, "nodes": [{"name": n} for n in nodes], "materials": list(materials)}
    if extensions:
        g["extensions"] = extensions
    j = json.dumps(g).encode()
    j += b" " * (-len(j) % 4)
    path.write_bytes(struct.pack("<4sIIII", b"glTF", 2, 20 + len(j), len(j), 0x4E4F534A) + j)
    return path


def _vrm1(path, **meta):
    return _glb(path, {"VRMC_vrm": {"meta": {"authors": ["A"], **meta}, "humanoid": {"humanBones": {"head": {"node": 1}}}}},
                [{"name": "hair", "extensions": {"VRMC_materials_mtoon": {"shadeColorFactor": [0.5, 0.4, 0.3],
                                                                            "outlineWidthMode": "worldCoordinates"}}}],
                ["root", "J_Head"])


@pytest.fixture
def film(tmp_path):
    """Write a shot file and return its path; keys replace the defaults."""
    (tmp_path / "hero.glb").write_bytes(b"glb")

    def make(**keys):
        data = {"size": "320x180", "fps": 12, "models": [{"file": "hero.glb"}], "shots": [{"name": "one", "seconds": 1}]}
        data.update(keys)
        p = tmp_path / "shots.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        return p

    return make


class FakeBlender:
    def __init__(self, fail_on=None):
        self.jobs, self.fail_on = [], fail_on

    def __call__(self, exe, script, args, timeout_s=0):
        job = json.loads(Path(args[0]).read_text(encoding="utf-8"))
        self.jobs.append(job)
        if job["name"] == self.fail_on:
            return subprocess.CompletedProcess([], 1, "", "noise\nrender_shots failed: no such luck\nmore")
        for i in job["render"]:
            Image.new("RGB", job["size"], (i, 0, 0)).save(Path(job["out"]) / f"f_{i + 1:05d}.png")
        (Path(job["out"]) / "shot.json").write_text(json.dumps(
            {"clips": {m["name"]: ["Idle", "Run"] for m in job["models"]}, "seconds_per_frame": 0.5}))
        return subprocess.CompletedProcess([], 0, "", "")


@pytest.fixture
def fake(monkeypatch):
    f = FakeBlender()
    monkeypatch.setattr(blender, "find", lambda cfg: Path("blender.exe"))
    monkeypatch.setattr(blender, "run", lambda *a, **k: f(*a, **k))
    monkeypatch.setitem(__import__("sys").modules, "av", object())
    monkeypatch.setattr(shots, "write_video", lambda path, pngs, size, fps: Path(path).write_bytes(b"%d" % len(pngs)))
    return f


@pytest.fixture
def cli(monkeypatch):
    monkeypatch.setattr(comfy, "init", lambda: None)
    monkeypatch.setattr(comfy, "CONFIG", {})

    def run(*args):
        with pytest.raises(SystemExit) as e:
            comfy.main(["render-shots", *map(str, args)])
            raise SystemExit(0)
        return e.value.code

    return run


def test_a_crash_partway_goes_on_with_the_missing_frames(film, fake, monkeypatch, tmp_path):
    crashes = []

    def run(exe, script, args, timeout_s=0):
        job = json.loads(Path(args[0]).read_text(encoding="utf-8"))
        if len(crashes) < 2:
            crashes.append(job["render"])
            for i in job["render"][:4]:
                Image.new("RGB", job["size"]).save(Path(job["out"]) / f"f_{i + 1:05d}.png")
            (Path(job["out"]) / f"f_{i + 1:05d}.png").write_bytes(b"half a pict")
            return subprocess.CompletedProcess([], -11, "", "a warning")
        return fake(exe, script, args)

    monkeypatch.setattr(blender, "run", run)
    said = []
    shots.render(shots.load(film()), tmp_path / "o", {}, say=said.append)
    assert crashes == [list(range(12)), list(range(3, 12))] and fake.jobs[0]["render"] == list(range(6, 12))
    assert sum("stopped partway" in s for s in said) == 2 and (tmp_path / "o" / "one.mp4").read_bytes() == b"12"


def test_a_crash_that_makes_no_progress_ends_the_run(film, fake, monkeypatch, tmp_path):
    monkeypatch.setattr(blender, "run", lambda *a, **k: subprocess.CompletedProcess([], -11, "", "a warning"))
    with pytest.raises(shots.ShotError, match=r"without a reason \(code -11\)"):
        shots.render(shots.load(film()), tmp_path / "o", {})


# ---------------------------------------------------------------- the shot file
@pytest.mark.parametrize("keys, why", [
    ({"shot": []}, "unknown key shot"), ({"shots": []}, "1 to 100"), ({"models": []}, "at least one model"),
    ({"fps": 23.5}, "whole number"), ({"size": "321x180"}, "even pixels"), ({"look": "noir"}, "look.preset must be one of"),
    ({"look": {"key": [1, 2]}}, "list of 3"), ({"look": {"glow": -1}}, "from 0 to 20"), ({"air": "ash"}, "unknown key ash"),
    ({"models": [{"file": "gone.glb"}]}, "not found"), ({"models": [{"file": "hero.fbx"}]}, "must be one of"),
    ({"models": [{"file": "hero.glb"}] * 2}, "two models are called hero"),
    ({"models": [{"file": "hero.glb", "height": 1, "scale": 2}]}, "not both"),
    ({"shots": [{"name": "../x"}]}, "letters, digits"), ({"shots": [{"name": "A"}, {"name": "a"}]}, "already called"),
    ({"shots": [{"seconds": True}]}, "must be a number"), ({"shots": [{"seconds": 61}]}, "0.1 to 60"),
    ({"shots": [{"camera": {"move": "zoom"}}]}, "must be one of static, push"),
    ({"shots": [{"camera": {"subject": "villain"}}]}, "not one of the models"),
    ({"shots": [{"camera": {"from": [0, 0, 1]}}]}, "both"),
    ({"shots": [{"camera": {"from": [0, 0, 1], "look_from": [0, 1, 1], "move": "push"}}]}, "can't be combined"),
    ({"shots": [{"camera": {"from": [0, 0, 1], "look_from": [0, 0, 1]}}]}, "point it looks at"),
    ({"shots": [{"clips": {"villain": "Run"}}]}, "unknown key villain"), ({"blend": "x.blend"}, "not found")])
def test_a_wrong_shot_file_names_the_place_and_never_starts_blender(cli, fake, film, tmp_path, keys, why):
    assert why in cli(film(**keys), "--out", tmp_path / "o")
    assert not fake.jobs and not (tmp_path / "o").exists()


def test_defaults_and_a_shot_changing_only_part_of_the_look(film, tmp_path):
    (tmp_path / "hall.glb").write_bytes(b"glb")
    got = shots.load(film(models=[{"file": "hall.glb", "set": True}, {"file": "hero.glb"}],
                          look={"preset": "storm", "glow": 1}, air="rain",
                          shots=[{}, {"look": {"rim_strength": 3}, "air": {}, "camera": {"subject": "hall"}}]))
    first, second = got["shots"]
    assert (first["name"], second["name"]) == ("shot01", "shot02")
    assert first["camera"]["subject"] == "hero", "a character is the subject before a set, whatever the order"
    assert first["look"]["glow"] == second["look"]["glow"] == 1
    assert second["look"]["key"] == shots.LOOKS["storm"]["key"] and second["look"]["rim_strength"] == 3
    assert first["air"] == {"rain": 1} and second["air"] == {} and first["frames"] == 48


# ---------------------------------------------------------------- the camera
def _cam(**keys):
    return {"frame": "full", "move": "static", "amount": 1.0, "angle": 0.0, "tilt": 0.0, "lens": 50.0, "ease": "smooth",
            "seconds": 4.0, **keys}


def test_the_camera_stands_in_front_and_the_frame_fits():
    where, at, shown = shot_math.camera(_cam(), SUBJECT, 0)
    assert where[1] < 0 and abs(where[0]) < 1e-9 and where[2] == pytest.approx(at[2])
    assert shown == pytest.approx(1.25 * 1.7) and math.dist(where, at) == pytest.approx(shown * 50 / 24)
    assert shot_math.camera(_cam(angle=90), SUBJECT, 0)[0][0] > 1
    assert shot_math.camera(_cam(), {**SUBJECT, "facing": 90}, 0)[0][0] > 1, "a subject that turns takes the camera along"
    assert shot_math.camera(_cam(tilt=30), SUBJECT, 0)[0][2] > 2
    assert shot_math.camera(_cam(frame="face"), SUBJECT, 0)[1] == SUBJECT["face"]


def test_each_move_goes_the_way_its_name_says():
    def ends(move):
        return [shot_math.camera(_cam(move=move), SUBJECT, t)[:2] for t in (0, 1)]

    for move, sign in (("push", -1), ("pull", 1)):
        (a, x), (b, y) = ends(move)
        assert (math.dist(b, y) - math.dist(a, x)) * sign > 0.5
    for move, axis, sign in (("crane-up", 2, 1), ("crane-down", 2, -1), ("truck-left", 0, -1), ("truck-right", 0, 1),
                             ("orbit-left", 0, -1), ("orbit-right", 0, 1)):
        (a, _), (b, _) = ends(move)
        assert (b[axis] - a[axis]) * sign > 0.5, move
    assert ends("static")[0] == ends("static")[1]
    shaky = [shot_math.camera(_cam(move="handheld"), SUBJECT, t / 50)[0] for t in range(51)]
    assert 0 < max(math.dist(a, b) for a, b in zip(shaky, shaky[1:])) < 0.03


def test_a_crane_never_starts_under_the_floor():
    for move in ("crane-up", "crane-down"):
        for frame in shot_math.FRAMES:
            path = [shot_math.camera(_cam(move=move, frame=frame, amount=3, tilt=-10), SUBJECT, t / 10)[0][2] for t in range(11)]
            assert min(path) > 0.09 and max(path) - min(path) > 0.5


def test_fit_shows_all_of_a_long_flat_subject_from_any_side():
    ship = {**SUBJECT, "height": 10, "middle": (0, 0, 5), "size": math.hypot(100, 10)}
    for angle in (0, 45, 90):
        for aspect in (16 / 9, 9 / 16):
            shown = shot_math.camera({**_cam(move="static", frame="fit", angle=angle), "aspect": aspect}, ship, 0)[2]
            assert shown * aspect > 100 and shown > 10


def test_an_explicit_path_starts_and_ends_where_it_says():
    cam = _cam(**{"from": [0, -4, 1], "to": [2, -4, 2], "look_from": [0, 0, 1], "look_to": [0, 0, 1.5]})
    assert shot_math.camera(cam, SUBJECT, 0)[:2] == ((0, -4, 1), (0, 0, 1))
    assert shot_math.camera(cam, SUBJECT, 1)[:2] == ((2, -4, 2), (0, 0, 1.5))


# ---------------------------------------------------------------- VRM files and licences
def test_a_vrm_1_file_is_read(tmp_path):
    v = shots.read_vrm(_vrm1(tmp_path / "a.vrm", commercialUsage="corporation"))
    assert (v["use"], v["front"], v["bones"]) == ("yes", 0, {"head": "J_Head"})
    assert v["materials"] == {"hair": {"shade": [0.5, 0.4, 0.3], "outline": True}}


def test_a_vrm_0_file_is_read_and_faces_the_other_way(tmp_path):
    ext = {"VRM": {"meta": {"author": "B", "commercialUssageName": "Allow"},
                   "humanoid": {"humanBones": [{"bone": "head", "node": 0}, {"bone": "jaw", "node": -1}]},
                   "materialProperties": [{"name": "skin", "shader": "VRM/MToon", "floatProperties": {"_OutlineWidthMode": 0},
                                           "vectorProperties": {"_ShadeColor": [1, 0.5, 0, 1]}},
                                          {"name": "x", "shader": "Standard"}]}}
    v = shots.read_vrm(_glb(tmp_path / "a.vrm", ext, nodes=["Head"]))
    assert (v["use"], v["front"], v["bones"]) == ("yes", 180, {"head": "Head"})
    assert list(v["materials"]) == ["skin"] and not v["materials"]["skin"]["outline"]
    assert v["materials"]["skin"]["shade"] == pytest.approx([1, 0.218, 0], abs=1e-3)


@pytest.mark.parametrize("meta, code", [({}, 5), ({"commercialUsage": "personalNonProfit"}, 5), ({"commercialUsage": "?"}, 5),
                                        ({"commercialUsage": "personalProfit"}, 0), ({"commercialUsage": "corporation"}, 0)])
def test_a_commercial_film_refuses_a_non_commercial_vrm(cli, fake, film, tmp_path, capsys, meta, code):
    _vrm1(tmp_path / "a.vrm", **meta)
    path = film(models=[{"file": "a.vrm"}], commercial=True)
    assert cli(path, "--out", tmp_path / "o") == code
    assert bool(fake.jobs) == (code == 0)
    assert ("CHECK a" in capsys.readouterr().out) == (meta.get("commercialUsage") == "personalProfit")
    assert cli(film(models=[{"file": "a.vrm"}]), "--out", tmp_path / "p") == 0
    assert cli(film(models=[{"file": "a.vrm"}]), "--out", tmp_path / "q", "--commercial") == code


def test_a_vrm_without_vrm_data_is_refused(cli, fake, film, tmp_path):
    _glb(tmp_path / "a.vrm")
    assert "no VRM data" in cli(film(models=[{"file": "a.vrm"}]), "--out", tmp_path / "o")
    (tmp_path / "a.vrm").write_bytes(b"nonsense")
    assert "not a VRM file" in cli(film(models=[{"file": "a.vrm"}]), "--out", tmp_path / "o")
    assert not fake.jobs


# ---------------------------------------------------------------- the command
def test_a_film_makes_a_video_per_shot_and_the_scene_list(cli, fake, film, tmp_path, capsys):
    path = film(shots=[{"name": "a", "seconds": 1}, {"name": "b", "seconds": 2, "clips": {"hero": "Run"}}])
    assert cli(path, "--out", tmp_path / "o") == 0
    assert (tmp_path / "o" / "a.mp4").read_bytes() == b"12" and (tmp_path / "o" / "b.mp4").read_bytes() == b"24"
    assert [j["models"][0]["clip"] for j in fake.jobs] == [None, "Run"]
    assert json.loads((tmp_path / "o" / "scenes.json").read_text()) == {
        "size": "320x180", "fps": 12, "fade": 0, "commercial": False, "scenes": [{"media": "a.mp4"}, {"media": "b.mp4"}]}
    said = capsys.readouterr().out
    assert "CHECK hero: hero.glb carries no licence record" in said and "Idle, Run" in said and said.count("output ") == 3


def test_still_renders_three_frames_and_a_sheet(cli, fake, film, tmp_path):
    assert cli(film(), "--out", tmp_path / "o", "--still", "--size", "640x360") == 0
    assert fake.jobs[0]["render"] == [0, 5, 11] and fake.jobs[0]["size"] == [640, 360]
    assert {p.name for p in (tmp_path / "o").iterdir()} == {"one_start.png", "one_middle.png", "one_end.png", "sheet.jpg"}


def test_a_failed_shot_keeps_the_finished_ones(cli, fake, film, tmp_path):
    fake.fail_on = "b"
    path = film(shots=[{"name": "a", "seconds": 1}, {"name": "b", "seconds": 1}])
    assert "shot b: render_shots failed: no such luck" in cli(path, "--out", tmp_path / "o")
    assert [p.name for p in (tmp_path / "o").iterdir()] == ["a.mp4"]
    fake.fail_on = None
    assert cli(path, "--out", tmp_path / "o", "--only", "b") == 0
    assert len(fake.jobs) == 3 and (tmp_path / "o" / "scenes.json").is_file(), "the last missing shot completes the film"
    assert "no shot called c" in cli(path, "--out", tmp_path / "o", "--only", "c")


def test_no_blender_is_exit_2(cli, film, monkeypatch, tmp_path):
    def none(cfg):
        raise blender.BlenderMissing(blender.MISSING)

    monkeypatch.setitem(__import__("sys").modules, "av", object())
    monkeypatch.setattr(blender, "find", none)
    assert cli(film(), "--out", tmp_path / "o") == 2


# ---------------------------------------------------------------- real Blender
@pytest.fixture(scope="module")
def real_blender():
    try:
        return blender.find({})
    except blender.BlenderMissing:
        pytest.skip("Blender is not installed")


MAKE = """
import bpy, sys
from mathutils import Vector
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.5, location=(0, 0, 0.5))
o = bpy.context.object
m = bpy.data.materials.new("red")
m.use_nodes = True
m.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.8, 0.02, 0.02, 1)
o.data.materials.append(m)
for f, x in ((1, 0), (25, 2)):
    o.location.x = x
    o.keyframe_insert("location", frame=f)
o.animation_data.action.name = "Slide"
bpy.ops.export_scene.gltf(filepath=sys.argv[-1], export_format="GLB")
"""


def test_real_blender_draws_two_tones_and_an_outline_and_plays_a_clip(real_blender, tmp_path):
    (tmp_path / "make.py").write_text(MAKE)
    made = blender.run(real_blender, tmp_path / "make.py", [tmp_path / "ball.glb"])
    assert (tmp_path / "ball.glb").is_file(), made.stderr
    look = {"sun": [-60, 30], "haze": 0, "glow": 0, "rim_strength": 0, "sky": [0, 0.5, 0], "horizon": [0, 0.5, 0], "outline": 20}
    cam = {"from": [0, -5, 0.5], "look_from": [0, 0, 0.5], "fstop": 0, "lens": 60}
    (tmp_path / "s.json").write_text(json.dumps({
        "size": "256x144", "fps": 24, "look": look, "models": [{"file": "ball.glb"}],
        "shots": [{"name": "still", "seconds": 1, "camera": cam},
                  {"name": "slide", "seconds": 1, "camera": cam, "clips": {"ball": "Slide"}}]}))
    said = []
    shots.render(shots.load(tmp_path / "s.json"), tmp_path / "o", {}, still=True, samples=8, say=said.append)
    assert any("Slide" in s for s in said)
    a = np.asarray(Image.open(tmp_path / "o" / "still_start.png").convert("RGB")).astype(int)
    ball = (a[..., 0] > 60) & (a[..., 1] < 100)
    ys, xs = np.nonzero(ball)
    assert abs(xs.mean() - 128) < 3 and abs(ys.mean() - 72) < 3
    left, right = a[72, xs.min() + 6], a[72, xs.max() - 6]
    assert left[0] > right[0] * 1.3, "lit from the left, in shadow on the right"
    red = np.bincount(a[ball][:, 0] // 8)
    assert np.sort(red)[-4:].sum() > 0.75 * ball.sum(), "a few flat tones, not a smooth ramp"
    assert a[72, xs.max() - 3:xs.max() + 5].max(axis=1).min() < 60, "an ink outline round the ball"
    assert a[3, 3, 1] > 150, "the sky keeps its own colour"
    b = np.asarray(Image.open(tmp_path / "o" / "slide_end.png").convert("RGB")).astype(int)
    moved = np.nonzero((b[..., 0] > 60) & (b[..., 1] < 100))[1]
    assert not len(moved) or moved.mean() > 200, "the clip carried the ball out to the right"


MAKE_UNLIT = """
import bpy, json, struct, sys
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.5, location=(-0.8, 0, 0.5))
ball = bpy.context.object
bpy.ops.mesh.primitive_plane_add(size=1, location=(0.8, 0, 0.5), rotation=(1.5708, 0, 0))
card = bpy.context.object
img = bpy.data.images.new("half", 8, 8, alpha=True)
img.pixels = [c for y in range(8) for x in range(8) for c in (0.05, 0.05, 0.8, float(y > 3))]
img.pack()
for o, name in ((ball, "ball"), (card, "card")):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (0.8, 0.02, 0.02, 1)
    if name == "card":
        t = m.node_tree.nodes.new("ShaderNodeTexImage")
        t.image = img
        m.node_tree.links.new(t.outputs[0], b.inputs["Base Color"])
        m.node_tree.links.new(t.outputs[1], b.inputs["Alpha"])
    o.data.materials.append(m)
bpy.ops.export_scene.gltf(filepath=sys.argv[-1], export_format="GLB")
d = open(sys.argv[-1], "rb").read()
n = struct.unpack("<I", d[12:16])[0]
g = json.loads(d[20:20 + n])
g["extensionsUsed"] = ["KHR_materials_unlit"]
for m in g["materials"]:
    m["extensions"] = {"KHR_materials_unlit": {}}
    m["alphaMode"] = "MASK" if m["name"] == "card" else "OPAQUE"
j = json.dumps(g).encode()
j += b" " * (-len(j) % 4)
open(sys.argv[-1], "wb").write(struct.pack("<4sIIII", b"glTF", 2, 20 + len(j) + len(d) - 20 - n, len(j), 0x4E4F534A) + j + d[20 + n:])
"""


def test_real_blender_reads_unlit_materials_the_way_vrm_files_carry_them(real_blender, tmp_path):
    (tmp_path / "make.py").write_text(MAKE_UNLIT)
    made = blender.run(real_blender, tmp_path / "make.py", [tmp_path / "a.glb"])
    assert made.returncode == 0, made.stderr
    (tmp_path / "s.json").write_text(json.dumps({
        "size": "320x180", "models": [{"file": "a.glb"}],
        "look": {"sun": [-60, 30], "haze": 0, "glow": 0, "rim_strength": 0, "sky": [0, 0.5, 0], "horizon": [0, 0.5, 0], "outline": 20},
        "shots": [{"name": "a", "seconds": 0.1, "camera": {"from": [0, -5, 0.5], "look_from": [0, 0, 0.5], "fstop": 0, "lens": 40}}]}))
    shots.render(shots.load(tmp_path / "s.json"), tmp_path / "o", {}, still=True, samples=8)
    a = np.asarray(Image.open(tmp_path / "o" / "a_start.png").convert("RGB")).astype(int)
    ball, card = a[:, :160], a[:, 160:]
    red = (ball[..., 0] > 100) & (ball[..., 1] < 80)
    assert red.sum() > 1500 and np.ptp(ball[red][:, 0]) > 40, "an unlit material still gets a lit and a shadow tone"
    assert (ball.max(axis=2) < 60).sum() > 60, "and an outline"
    blue = np.nonzero((card[..., 2] > 80) & (card[..., 1] < 100))
    assert 0.4 < np.ptp(blue[0]) / np.ptp(blue[1]) < 0.6, "the cut-out half of the picture is clear"


def test_real_blender_names_a_missing_clip(real_blender, tmp_path):
    (tmp_path / "make.py").write_text(MAKE)
    blender.run(real_blender, tmp_path / "make.py", [tmp_path / "ball.glb"])
    (tmp_path / "s.json").write_text(json.dumps({"models": [{"file": "ball.glb", "clip": "Run"}], "shots": [{}]}))
    with pytest.raises(shots.ShotError, match="no animation called 'Run'.*Slide"):
        shots.render(shots.load(tmp_path / "s.json"), tmp_path / "o", {}, still=True)


def test_real_blender_stops_when_the_time_limit_is_too_short(real_blender, tmp_path):
    (tmp_path / "make.py").write_text(MAKE)
    blender.run(real_blender, tmp_path / "make.py", [tmp_path / "ball.glb"])
    (tmp_path / "s.json").write_text(json.dumps({"size": "128x128", "models": [{"file": "ball.glb"}], "shots": [{"seconds": 60}]}))
    film = shots.load(tmp_path / "s.json")
    film["models"][0].update(staged=tmp_path / "ball.glb", vrm=None)
    job = shots.job_for(film, film["shots"][0], tmp_path, False, 5, 4, None)
    (tmp_path / "job.json").write_text(json.dumps(job, default=str))
    r = blender.run(real_blender, shots.SCRIPT, [tmp_path / "job.json"])
    assert r.returncode != 0 and "over the time limit" in r.stderr
    assert len(list(tmp_path.glob("f_*.png"))) == 3

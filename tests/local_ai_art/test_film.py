"""film and build-model: what counts as passed, that consistency is a gate, and when the loop stops. A stand-in plays
Blender; the last tests run the real one and are skipped when it isn't installed."""
import json
import struct
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import comfy
from lart_art import blender, film, modelling, shots


def _glb(path, tag="", clips=()):
    data = b"".join(struct.pack("<2f", 0, s) for _, s in clips)
    g = {"asset": {"version": "2.0", "generator": tag}, "buffers": [{"byteLength": len(data)}],
         "bufferViews": [{"buffer": 0, "byteOffset": 8 * i, "byteLength": 8} for i in range(len(clips))],
         "accessors": [{"bufferView": i, "componentType": 5126, "type": "SCALAR", "count": 2, "max": [s]} for i, (_, s) in enumerate(clips)],
         "animations": [{"name": n, "channels": [], "samplers": [{"input": i, "output": i}]} for i, (n, _) in enumerate(clips)]}
    j = json.dumps(g).encode()
    j += b" " * (-len(j) % 4)
    path.write_bytes(struct.pack("<4sIIII", b"glTF", 2, 28 + len(j) + len(data), len(j), 0x4E4F534A) + j
                     + struct.pack("<II", len(data), 0x004E4942) + data)


class FakeBlender:
    version, hidden, dark = "5.3.0", (), False

    def __init__(self):
        self.jobs = []

    def __call__(self, exe, script, args, timeout_s=0):
        job = json.loads(Path(args[0]).read_text(encoding="utf-8"))
        self.jobs.append(job)
        for i in job["render"]:
            Image.new("RGB", job["size"], (0, 0, 0) if self.dark else (200, 200, i)).save(Path(job["out"]) / f"f_{i + 1:05d}.png")
        seen = {m["name"]: [{"share": 0.0 if m["name"] in self.hidden else 1.0, "width": 0.5, "height": 0.5}] * 3 for m in job["models"]}
        (Path(job["out"]) / "shot.json").write_text(json.dumps(
            {"clips": {}, "seconds_per_frame": 0.1, "in_view": seen, "blender": self.version}))
        return subprocess.CompletedProcess([], 0, "", "")


@pytest.fixture
def fake(monkeypatch):
    f = FakeBlender()
    monkeypatch.setattr(blender, "find", lambda cfg: Path("blender.exe"))
    monkeypatch.setattr(blender, "run", lambda *a, **k: f(*a, **k))
    monkeypatch.setitem(__import__("sys").modules, "av", object())
    monkeypatch.setattr(shots, "write_video", lambda path, pngs, size, fps: Path(path).write_bytes(b"mp4"))
    monkeypatch.setattr(film, "measure_video", lambda path, strip: (Path(strip).write_bytes(b"jpg"), ([], []))[1])
    monkeypatch.setattr(film, "join", lambda videos, out: Path(out).write_bytes(b"".join(Path(v).read_bytes() for v in videos)))
    return f


@pytest.fixture
def project(tmp_path, fake):
    folder = tmp_path / "film"
    film.new(folder, "a battle", ["a ship is destroyed"], {})
    for n in ("hero", "foe"):
        _glb(folder / "models" / f"{n}.glb", n, [("fly", 1.0)])
    write_shots(folder)
    return folder


def write_shots(folder, **first):
    (folder / "shots.json").write_text(json.dumps({
        "size": "320x180", "fps": 12, "models": [{"file": "models/hero.glb"}, {"file": "models/foe.glb"}],
        "shots": [{"name": "a", "seconds": 1, **first}, {"name": "b", "seconds": 1, "camera": {"tilt": 5}}]}))


def go(folder, video=False):
    said = []
    film.round_(folder, {}, video=video, say=said.append)
    return said


def verdict(folder, no=(), better=True, must="yes", **changes):
    """Answer yes to everything, except the (shot, model or question) pairs in `no`."""
    path = film._verdict_path(folder, film.load(folder))
    v = json.loads(path.read_text())
    v["judge"], v["better"], v["must"] = "a test", better, {m: must for m in v["must"]}
    for name, s in v["shots"].items():
        for part in ("same", "answers"):
            s[part] = {q: dict(((n, q), a) for n, q, a in no).get((name, q), "yes") for q in s[part]}
        s["see"], s["fix"] = "two ships in dark space", "paint it again"
    v.update(changes)
    path.write_text(json.dumps(v))
    said = []
    film.judge(folder, say=said.append)
    return said


def test_a_film_goes_from_stills_to_video_to_a_joined_file(project, fake):
    go(project)
    sheet = Image.open(project / "rounds" / "01" / "sheet.jpg")
    assert sheet.height == 4 * (270 + 18), "two reference rows and two shots"
    assert "finish" not in film.status(project)[-1]
    verdict(project)
    assert "--video" in film.status(project)[-1]
    go(project, video=True)
    verdict(project)
    assert "every shot passed" in film.status(project)[-1]
    files, left = film.finish(project, {})
    assert left == {} and files[0] == project / "final" / "film.mp4" and files[0].read_bytes() == b"mp4mp4"
    assert [s["media"] for s in json.loads(files[1].read_text())["scenes"]] == ["a.mp4", "b.mp4"]


def test_only_the_changed_shot_is_rendered_again(project, fake):
    go(project)
    verdict(project, no=[("a", "plan", "no")])
    before = len(fake.jobs)
    write_shots(project, camera={"frame": "wide"})
    go(project)
    assert [j["name"] for j in fake.jobs[before:]] == ["a"]
    assert list(json.loads((project / "rounds" / "02" / "verdict.json").read_text())["shots"]) == ["a"]


def test_a_changed_model_reopens_every_shot(project, fake):
    go(project)
    verdict(project)
    _glb(project / "models" / "hero.glb", "another hero")
    before = len(fake.jobs)
    go(project)
    assert [j["name"] for j in fake.jobs[before:]] == ["ref", "a", "b"]


def test_a_changed_animation_reopens_only_the_shots_that_play_it(project, fake):
    write_shots(project, clips={"hero": "fly"})
    go(project)
    verdict(project)
    _glb(project / "models" / "hero.glb", "hero", [("land", 9.0), ("fly", 1.5)])
    before = len(fake.jobs)
    go(project)
    assert [j["name"] for j in fake.jobs[before:]] == ["a"]


def test_rounds_render_from_their_own_copy_of_the_models(project, fake):
    go(project)
    used = {m["path"] for j in fake.jobs for m in j["models"]}
    assert all(Path(p).parent == (project / "store").resolve() for p in used)
    _glb(project / "models" / "hero.glb", "another hero")
    data = shots.load(project / "rounds" / "01" / "shots.json")
    assert b"another" not in data["models"][0]["path"].read_bytes()


@pytest.mark.parametrize("answer", ["no", "unsure"])
def test_drift_fails_the_film_whatever_else_is_good(project, answer):
    go(project)
    verdict(project, no=[("b", "foe", answer)])
    left = film.problems(film.load(project), 1, project)
    assert left["b"][0] == f"CONSISTENCY foe: {answer}. paint it again"
    with pytest.raises(film.FilmError, match="nothing new to judge"):
        go(project)
    go(project, video=True)
    assert list(film.load(project)["rounds"][-1]["asked"]) == ["a"], "a drifted shot gets no video"


def test_a_less_consistent_round_never_becomes_the_best(project):
    go(project)
    verdict(project, no=[("a", "plan", "no")])
    write_shots(project, camera={"frame": "wide"})
    go(project)
    said = verdict(project, no=[("a", "hero", "unsure")], better=True)
    assert "less consistent" in said[0] and film.load(project)["best"] == 1


def test_finish_calls_an_unfinished_film_a_draft_and_lists_why(project):
    go(project)
    verdict(project, no=[("a", "hero", "no")])
    files, left = film.finish(project, {})
    assert files[0].name == "draft.mp4" and "CONSISTENCY hero" in left["a"][0] and not (project / "final").exists()


def test_a_measured_fault_can_not_be_judged_away(project, fake):
    fake.dark = True
    assert any("FAIL a: start: too dark" in s for s in go(project))
    verdict(project)
    assert any("measured" in w for w in film.problems(film.load(project), 1, project)["a"])


def test_a_model_that_is_not_there_is_reported(project, fake):
    fake.hidden = ("foe",)
    with pytest.raises(film.FilmError, match="foe can't be seen even on its own"):
        go(project)


def test_the_user_can_fail_a_shot_that_the_judge_passed(project):
    go(project)
    verdict(project)
    film.person(project, "a", "bad", "the left ship jumps")
    film.person(project, "b", "good", "nice")
    assert "the user said no: the left ship jumps" in film.problems(film.load(project), 1, project)["a"]
    assert "the user agreed with the judge on 1 of 2 shots" in film.status(project)


@pytest.mark.parametrize("changes, why", [
    ({"judge": ""}, "who looked"), ({"round": 7}, "for round 1"), ({"must": {}}, "every must-have"),
    ({"shots": {}}, "no verdict for shot a"), ({"better": None}, "true or false")])
def test_an_incomplete_verdict_is_refused(project, changes, why):
    go(project)
    with pytest.raises(film.FilmError, match=why):
        verdict(project, **changes)
    assert not film.load(project)["rounds"][0].get("judged")


def test_an_unanswered_question_is_not_a_yes(project):
    go(project)
    v = json.loads((project / "rounds" / "01" / "verdict.json").read_text())
    with pytest.raises(film.FilmError, match="must answer foe, hero"):
        v["shots"]["a"].update(see="two ships in space", same={"hero": "yes", "foe": None})
        verdict(project, shots=v["shots"])


def test_the_loop_stops_at_each_limit(project, tmp_path):
    go(project)
    with pytest.raises(film.FilmError, match="not judged yet"):
        go(project)
    verdict(project, no=[("a", "plan", "no")])
    record = film.load(project)
    assert film.stopped(record, project) is None
    for limits, why in (({"rounds": 1}, "all 1 rounds"), ({"disk_gb": 1e-9}, "over 1e-09 GB"), ({"minutes": 0}, "minutes")):
        assert why in film.stopped({**record, "limits": {**record["limits"], **limits}}, project)
    for i in range(film.STUCK):
        write_shots(project, camera={"angle": i + 1})
        go(project)
        verdict(project, better=False)
    write_shots(project, camera={"angle": 90})
    with pytest.raises(film.FilmError, match="STOP: the last 3 rounds were no better than round 1"):
        go(project)


def test_what_would_surprise_later_is_said_at_once(project):
    write_shots(project, clips={"hero": "fly"}, seconds=2, look={"key": [1, 0, 0]})
    said = go(project)
    assert any("hero's animation fly lasts 1.0 s, so it starts again" in s for s in said)
    assert any(s.startswith("LOOK b: its light has other colours than a (key)") for s in said)
    write_shots(project, clips={"hero": "land"})
    with pytest.raises(film.FilmError, match="hero has no animation called 'land'.*fly"):
        film.snapshot(project, False, 8)


def test_two_blender_versions_do_not_mix(project, fake):
    go(project)
    verdict(project, no=[("a", "plan", "no")])
    fake.version = "6.0.0"
    write_shots(project, camera={"frame": "wide"})
    go(project)
    verdict(project)
    assert "different Blender versions" in film.problems(film.load(project), 2, project)["film"][0]


def test_command_line(tmp_path, monkeypatch, capsys, fake):
    monkeypatch.setattr(comfy, "init", lambda: None)
    monkeypatch.setattr(comfy, "CONFIG", {})
    monkeypatch.setattr("lart_art.lora.train.games_running", lambda cfg: cfg.get("games", []))
    d = str(tmp_path / "f")
    comfy.main(["film", "new", d, "--prompt", "p", "--must", "m", "--rounds", "2"])
    assert "0 of 2 rounds" in capsys.readouterr().out
    with pytest.raises(SystemExit) as e:
        comfy.main(["film", "round", d])
    assert "write the shot file first" in e.value.code
    monkeypatch.setattr(comfy, "CONFIG", {"games": ["a.exe"]})
    with pytest.raises(SystemExit) as e:
        comfy.main(["film", "round", d])
    assert "a game is running (a.exe)" in e.value.code
    with pytest.raises(SystemExit) as e:
        comfy.main(["film", "new", d, "--prompt", "p", "--must", "m"])
    assert "already holds a film" in e.value.code


def test_an_unfinished_film_exits_1(project, monkeypatch, capsys):
    monkeypatch.setattr(comfy, "init", lambda: None)
    go(project)
    verdict(project, must="no")
    with pytest.raises(SystemExit) as e:
        comfy.main(["film", "finish", str(project)])
    assert e.value.code == 1 and "NOT FINISHED" in capsys.readouterr().err


# ---------------------------------------------------------------- measuring
def test_stills_are_measured(tmp_path):
    for name, value in (("dark", 10), ("white", 255), ("fine", 120)):
        Image.new("RGB", (64, 36), (value,) * 3).save(tmp_path / f"{name}.png")
    out = [{"share": 0.0, "width": 0, "height": 0}]
    bad, look = film.measure_stills([tmp_path / f"{n}.png" for n in ("dark", "white", "fine")], {"in_view": {"s": out * 3, "x": out * 3}}, "s")
    assert ["too dark" in bad[0], "burnt out" in bad[1], "s, is out of the picture in 3 of 3" in bad[2]] == [True] * 3 and len(bad) == 3
    assert look == ["x is never in the picture"]


def test_video_is_measured_and_joined(tmp_path):
    av = pytest.importorskip("av")

    def clip(name, levels):
        pngs = []
        for i, v in enumerate(levels):
            a = np.full((90, 160, 3), 40, np.uint8)
            a[20:60, 10 + i:50 + i] = v
            Image.fromarray(a).save(tmp_path / f"{i}.png")
            pngs.append(tmp_path / f"{i}.png")
        shots.write_video(tmp_path / name, pngs, (160, 90), 24)
        return tmp_path / name

    moving = clip("a.mp4", [200] * 24)
    assert film.measure_video(moving, tmp_path / "s.jpg") == ([], [])
    popped = clip("b.mp4", [200] * 10 + [0] * 14)
    bad, look = film.measure_video(popped, tmp_path / "s.jpg")
    assert not bad and "sudden change at frame 10 of 24" in look[0]
    film.join([moving, popped], tmp_path / "all.mp4")
    with av.open(str(tmp_path / "all.mp4")) as c:
        times = [f.time for f in c.decode(video=0)]
    assert len(times) == 48 and np.allclose(np.diff(times), 1 / 24, atol=1e-3)


# ---------------------------------------------------------------- the real Blender
@pytest.fixture
def real_blender():
    try:
        return blender.find({})
    except blender.BlenderMissing:
        pytest.skip("Blender is not installed")


BUILD = """
import bpy
def cube(name, coll, size, loc, parent=None):
    bpy.ops.mesh.primitive_cube_add(size=size)
    o = bpy.context.object
    o.name, o.location, o.parent = name, loc, parent
    for c in list(o.users_collection):
        c.objects.unlink(o)
    model(coll).objects.link(o)
    o.data.materials.append(material(name, (0.8, 0.1, 0.1)))
    return o
ship = cube("ship", "ship", 2, (0, 0, 0))
gun = cube("gun", "ship", 1, (0, 0, 3), ship)
clip("gone", ship, [(0, {"scale": 0}), (1, {"scale": 0})])
clip("fly", ship, [(0, {"location": (0, 0, 0)}), (1, {"location": (0, -8, 0)})])
clip("spin", gun, [(0, {"rotation": (0, 0, -179)}), (1, {"rotation": (0, 0, 180)})])
clip("aim", gun, [(0, {"location": (0, 0, 3)}), (1, {"rotation": (0, 0, 90), "location": (4, 0, 3)})])
"""


def test_a_part_never_keeps_the_pose_of_another_clip(real_blender, tmp_path):
    """Found by the first real film: a ship lost its guns in the shots whose clip did not move them."""
    (tmp_path / "build.py").write_text(BUILD)
    said = []
    assert modelling.build(tmp_path / "build.py", tmp_path, {}, say=said.append) == [tmp_path / "ship.glb"]
    assert "clips: aim, fly, gone, spin" in said[0] and "2 x 2 x 4.5 m" in said[0]
    assert said[1].startswith("LOOK gun makes a whole turn before second 1 of spin")
    cam = {"from": [0, -30, 1.5], "look_from": [0, 0, 1.5], "fstop": 0}
    (tmp_path / "s.json").write_text(json.dumps({
        "size": "128x128", "fps": 4, "models": [{"file": "ship.glb", "clip": c, "name": c} if c else {"file": "ship.glb", "name": "rest"}
                                                 for c in (None, "fly", "aim", "gone")],
        "shots": [{"name": "x", "seconds": 1, "camera": cam}]}))
    facts = {}
    shots.render(shots.load(tmp_path / "s.json"), tmp_path / "o", {}, still=True, samples=1, say=lambda s: None, facts=facts)
    seen = facts["x"]["in_view"]
    assert seen["rest"][0] == seen["rest"][2] == seen["fly"][0] == seen["aim"][0], "at rest and at a clip's start: the same"
    assert seen["aim"][2]["width"] > 1.5 * seen["rest"][0]["width"], "the gun has moved aside"
    assert seen["fly"][2]["height"] > 1.1 * seen["rest"][0]["height"], "the ship came closer with its gun"
    assert max(v["share"] for v in seen["gone"]) == 0


def test_the_same_script_makes_the_same_model_and_a_small_change_another(real_blender, tmp_path):
    script = """
bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=16, radius=5)
o = bpy.context.object
for p in o.data.polygons: p.use_smooth = True
o.users_collection[0].objects.unlink(o)
model("ball").objects.link(o)
o.data.materials.append(material("red", (0.8, 0.1, RED)))
clip("roll", o, [(0, {"rotation": (0, 0, 0)}), (1, {"rotation": (0, 0, ROLL)})])
"""
    seen = {}
    for name, red, roll in (("a", 0.1, 90), ("b", 0.1, 90), ("c", 0.2, 90), ("d", 0.1, 80)):
        (tmp_path / f"{name}.py").write_text(script.replace("RED", str(red)).replace("ROLL", str(roll)))
        seen[name] = film._content(modelling.build(tmp_path / f"{name}.py", tmp_path / name, {}, say=lambda s: None)[0])
        assert seen[name][0] != film._sha(tmp_path / name / "ball.glb"), "read in full, not the whole-file fallback"
    assert seen["a"] == seen["b"]
    assert seen["c"][0] != seen["a"][0] and seen["c"][1] == seen["a"][1]
    assert seen["d"][0] == seen["a"][0] and seen["d"][1] != seen["a"][1]


def test_a_broken_modelling_script_names_its_line_and_replaces_nothing(real_blender, tmp_path):
    (tmp_path / "ship.glb").write_bytes(b"old")
    (tmp_path / "build.py").write_text("x = 1\nboom()\n")
    with pytest.raises(modelling.BuildError, match="line 2 NameError"):
        modelling.build(tmp_path / "build.py", tmp_path, {})
    (tmp_path / "build.py").write_text("bpy.ops.mesh.primitive_cube_add()\n")
    with pytest.raises(modelling.BuildError, match="not in any model: Cube"):
        modelling.build(tmp_path / "build.py", tmp_path, {})
    assert (tmp_path / "ship.glb").read_bytes() == b"old"

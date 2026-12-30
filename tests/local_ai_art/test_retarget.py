"""`retarget` and `fight` on two made-up skeletons: other names, other proportions, arms down instead of out."""
import json
import struct

import numpy as np
import pytest

from lart_art import fight, film
from lart_art import retarget as rt

SIDES = (("left", 1), ("right", -1))


def body(leg=0.8, arm=0.5, down=0):
    """{bone: (parent, where its joint stands)} of a figure that looks along +Z. down: degrees its arms hang below level."""
    out = np.array([np.cos(np.radians(down)), -np.sin(np.radians(down)), 0])
    top = leg + 0.08
    j = {"hips": (None, (0, top, 0)), "spine": ("hips", (0, top + 0.1, 0)), "chest": ("spine", (0, top + 0.25, 0)),
         "head": ("chest", (0, top + 0.5, 0))}
    for s, x in SIDES:
        hip, shoulder = np.array([0.1 * x, leg + 0.06, 0]), np.array([0.18 * x, top + 0.42, 0])
        j[s + "UpperLeg"] = ("hips", hip)
        j[s + "LowerLeg"] = (s + "UpperLeg", hip - [0, leg / 2, 0])
        j[s + "Foot"] = (s + "LowerLeg", hip - [0, leg, 0])
        j[s + "Toes"] = (s + "Foot", hip - [0, leg + 0.04, -0.12])
        j[s + "UpperArm"] = ("chest", shoulder)
        j[s + "LowerArm"] = (s + "UpperArm", shoulder + out * [x, 1, 1] * arm / 2)
        j[s + "Hand"] = (s + "LowerArm", shoulder + out * [x, 1, 1] * arm)
    return {k: (p, np.array(v, float)) for k, (p, v) in j.items()}


def glb(path, bones, names=None, vrm=False, clips=(), look=0):
    """Write such a figure with a small box round each joint. look: degrees the whole file is turned."""
    order = list(bones)
    q = rt.about([0, 1, 0], look)
    at = {k: rt.turn(q, v) for k, (_, v) in bones.items()}
    nodes = [{"name": (names or {}).get(k, k), "translation": (at[k] - (at[bones[k][0]] if bones[k][0] else 0)).tolist(),
              "children": [i for i, c in enumerate(order) if bones[c][0] == k]} for k in order]
    nodes.append({"name": "Body", "mesh": 0, "skin": 0})
    data, views, accessors = bytearray(), [], []

    def add(x, kind, component=5126):
        x = np.asarray(x, "<f4" if component == 5126 else "<u2")
        views.append({"buffer": 0, "byteOffset": len(data), "byteLength": x.nbytes})
        data.extend(x.tobytes())
        accessors.append({"bufferView": len(views) - 1, "componentType": component, "count": len(x), "type": kind})
        return len(accessors) - 1

    grid = np.array([(x, y, z) for x in np.linspace(-1, 1, 5) for y in np.linspace(-1, 1, 7) for z in (-1, 1)], float)
    size = {"chest": (0.16, 0.16, 0.1), "spine": (0.14, 0.1, 0.1), "hips": (0.14, 0.1, 0.1), "head": (0.09, 0.12, 0.09)}
    points = np.concatenate([at[k] + grid * size.get(k, (0.04, 0.04, 0.04)) for k in order])
    joints = np.repeat(np.arange(len(order)), len(grid))
    back = np.tile(np.eye(4), (len(order), 1, 1))
    back[:, 3, :3] = [-at[k] for k in order]
    mesh = {"POSITION": add(points, "VEC3"), "JOINTS_0": add(np.c_[joints, np.zeros((len(joints), 3))], "VEC4", 5123),
            "WEIGHTS_0": add(np.tile([1, 0, 0, 0], (len(joints), 1)), "VEC4")}
    g = {"asset": {"version": "2.0"}, "nodes": nodes, "meshes": [{"primitives": [{"attributes": mesh, "mode": 0}]}],
         "skins": [{"joints": list(range(len(order))), "inverseBindMatrices": add(back.reshape(-1, 16), "MAT4")}], "animations": []}
    for name, times, turns, moves in clips:
        a = {"name": name, "samplers": [], "channels": []}
        clock = add(times, "SCALAR")
        for bone, values in [*turns.items(), *moves.items()]:
            path_ = "rotation" if bone in turns else "translation"
            values = np.array(values, float) + (nodes[order.index(bone)]["translation"] if path_ == "translation" else 0)
            a["channels"].append({"sampler": len(a["samplers"]), "target": {"node": order.index(bone), "path": path_}})
            a["samplers"].append({"input": clock, "output": add(values, "VEC4" if path_ == "rotation" else "VEC3")})
        g["animations"].append(a)
    if vrm:
        g["extensions"] = {"VRMC_vrm": {"meta": {"name": "Ann", "authors": ["someone"], "modification": "allowModification"},
                                        "humanoid": {"humanBones": {k: {"node": i} for i, k in enumerate(order)}}}}
    g["bufferViews"], g["accessors"], g["buffers"] = views, accessors, [{"byteLength": len(data)}]
    text = json.dumps(g).encode()
    text += b" " * (-len(text) % 4)
    path.write_bytes(struct.pack("<4sIIII", b"glTF", 2, 28 + len(text) + len(data), len(text), 0x4E4F534A) + text
                     + struct.pack("<II", len(data), 0x004E4942) + bytes(data))
    return path


NAMES = {"hips": "mixamorig:Hips", "spine": "mixamorig:Spine", "chest": "mixamorig:Spine2", "head": "mixamorig:Head",
         **{s + b: f"mixamorig:{s.title()}{n}" for s, _ in SIDES for b, n in (
             ("UpperArm", "Arm"), ("LowerArm", "ForeArm"), ("Hand", "Hand"), ("UpperLeg", "UpLeg"), ("LowerLeg", "Leg"), ("Foot", "Foot"), ("Toes", "ToeBase"))}}
ONE = (0, 0, 0, 1)


def moves(tmp_path, look=0):
    """A short thick source with hanging arms: it punches, crouches and stands."""
    figure = body(leg=0.4, arm=0.4, down=50)
    way = figure["rightLowerArm"][1] - figure["rightUpperArm"][1]
    jab = rt.between(way, [0, 0, 1.0])
    if look:
        q = rt.about([0, 1, 0], look)
        jab = rt.mul(rt.mul(q, jab), rt.inv(q))
    return glb(tmp_path / "moves.glb", figure, NAMES, look=look, clips=[
        ("jab", [0, 0.5, 1], {"rightUpperArm": [ONE, jab, ONE]}, {}),
        ("crouch", [0, 1], {}, {"hips": [(0, 0, 0), (0, -0.1, 0)]}),
        ("stand", [0, 1], {"head": [ONE, ONE]}, {})])


def pose(path, clip):
    r = rt.Rig(path)
    rot, pos = r.pose(clip)
    return r, pos


@pytest.fixture
def ann(tmp_path):
    return glb(tmp_path / "ann.vrm", body(), vrm=True)


def test_the_character_stays_the_same_and_only_gains_animations(tmp_path, ann):
    out = rt.build(rt.Rig(moves(tmp_path)), ann, tmp_path / "out.vrm", say=lambda s: None)
    before, after = film._content(ann), film._content(out)
    assert before[0] == after[0] and before[0] != film._sha(ann)
    assert set(after[1]) == {"jab", "crouch", "stand"}
    assert out.read_bytes().find(rt.Rig(ann).bin) > 0, "its own data is still there, byte for byte"


@pytest.mark.parametrize("look", [0, 90, 180])
def test_arms_point_where_the_source_points_them_whatever_its_pose_at_rest(tmp_path, ann, look):
    out = rt.build(rt.Rig(moves(tmp_path, look)), ann, tmp_path / "out.vrm", say=lambda s: None)
    r, pos = pose(out, "jab")
    arm = pos[:, r.bones["rightHand"]] - pos[:, r.bones["rightUpperArm"]]
    assert np.allclose(rt.unit(arm[15]), [0, 0, 1], atol=1e-3), "a punch goes forward"
    hang = np.radians(50)
    assert np.allclose(rt.unit(arm[0]), [-np.cos(hang), -np.sin(hang), 0], atol=1e-3), "not the T-pose it was drawn in"


def test_feet_stay_planted_and_the_hips_move_by_the_length_of_the_legs(tmp_path, ann):
    said = []
    out = rt.build(rt.Rig(moves(tmp_path)), ann, tmp_path / "out.vrm", ["crouch"], say=said.append)
    r, pos = pose(out, "crouch")
    rest = r.rest()[1]
    for s, _ in SIDES:
        foot = pos[:, r.bones[s + "Foot"]]
        assert np.abs(foot - foot[0]).max() < 0.002
        knee = pos[-1, r.bones[s + "LowerLeg"]]
        assert knee[2] > 0.1, "a knee bends forward"
        assert abs(np.linalg.norm(knee - foot[-1]) - 0.4) < 1e-3, "and no bone gets longer"
    assert 0.17 < rest[r.bones["hips"], 1] - pos[-1, r.bones["hips"], 1] < 0.27
    assert not [s for s in said if s.startswith("LOOK")]


def test_a_joint_that_jumps_is_reported(tmp_path, ann, monkeypatch):
    said, real = [], rt.move
    monkeypatch.setattr(rt, "move", lambda *a: (lambda m: (m[0], m[1], {**m[2], "jump": 0.3, "jump_at": 0.5}))(real(*a)))
    rt.build(rt.Rig(moves(tmp_path)), ann, tmp_path / "out.vrm", ["stand"], say=said.append)
    assert any("a joint jumps 30 cm at 0.5 s" in s for s in said)


@pytest.mark.parametrize("name, want", [("mixamorig:LeftForeArm", ("left", "forearm")), ("upperarm.l", ("left", "upperarm")),
                                        ("thigh_r", ("right", "thigh")), ("DEF-shin.R", ("right", "shin")), ("spine_01", ("", "spine01")),
                                        ("J_Bip_C_Head", ("", "jbipchead"))])
def test_names_of_other_tools(name, want):
    assert rt._plain(name) == want


def test_what_it_refuses(tmp_path, ann):
    source = rt.Rig(moves(tmp_path))
    with pytest.raises(rt.RetargetError, match="overwrite"):
        rt.build(source, ann, ann)
    with pytest.raises(rt.RetargetError, match="no animation called fly.*jab"):
        rt.build(source, ann, tmp_path / "o.vrm", ["fly"])
    once = rt.build(source, ann, tmp_path / "o.vrm", ["jab"], say=lambda s: None)
    with pytest.raises(rt.RetargetError, match="already has"):
        rt.build(source, once, tmp_path / "p.vrm", ["jab"], say=lambda s: None)
    odd = glb(tmp_path / "odd.glb", body(), {k: f"bone{i}" for i, k in enumerate(body())})
    with pytest.raises(rt.RetargetError, match="can't tell which bones are hips"):
        rt.build(rt.Rig(odd), ann, tmp_path / "q.vrm")


def test_the_licence_and_the_credit_are_named(tmp_path):
    g = rt.Rig(glb(tmp_path / "x.vrm", body(), vrm=True))
    g.g["extensions"]["VRMC_vrm"]["meta"].pop("modification")
    lines = rt.sources(rt.Rig(moves(tmp_path)), g)
    assert "doesn't allow changed copies" in lines[0] and lines[1].startswith("CREDIT x.vrm: someone") and "moves.glb" in lines[2]


# ---------------------------------------------------------------- fight
def write_fight(tmp_path, shot, **more):
    glb(tmp_path / "ann.vrm", body(), vrm=True)
    glb(tmp_path / "bea.vrm", body(leg=0.7), vrm=True)
    moves(tmp_path)
    path = tmp_path / "fight.json"
    path.write_text(json.dumps({"moves": "moves.glb", "fighters": {"ann": "ann.vrm", "bea": "bea.vrm"}, "shots": [
        {"name": "s1", "seconds": 1.5, "ann": [{"clip": "stand", "at": 0}, {"clip": "jab", "lands": 0.9}],
         "bea": [{"clip": "stand", "at": 0}, {"clip": "crouch", "at": 0.9}], **shot}], **more}))
    return path


HIT = {"at": 0.9, "by": "ann", "on": "head"}


def test_a_blow_lands_where_and_when_the_file_says(tmp_path):
    said = []
    files, failed = fight.build(write_fight(tmp_path, {"hits": [HIT]}), tmp_path / "out", say=said.append)
    assert not failed and any("rightHand meets the head at 0.9 s, gap -2 cm" in s for s in said), said
    (a, pa), (b, pb) = (pose(f, "s1") for f in files)
    fist = pa[27, a.bones["rightHand"]]
    head = pb[27, b.bones["head"]] * [-1, 1, -1]            # the opponent stands turned half round in the shot
    assert 0.05 < head[2] - fist[2] < 0.2 and abs(head[0] - fist[0]) < 0.02


def test_a_miss_and_a_limb_that_goes_through_fail(tmp_path):
    _, failed = fight.build(write_fight(tmp_path, {"hits": [HIT], "apart": 1.2}), tmp_path / "far", say=lambda s: None)
    assert "stops" in failed["s1"][0] and "short of bea's head" in failed["s1"][0]
    _, failed = fight.build(write_fight(tmp_path, {"hits": [HIT], "apart": 0.45}), tmp_path / "near", say=lambda s: None)
    assert any("inside bea" in f for f in failed["s1"])
    with pytest.raises(rt.RetargetError, match="passes at .* bea's legs is at"):
        fight.build(write_fight(tmp_path, {"hits": [{**HIT, "on": "legs"}]}), tmp_path / "low", say=lambda s: None)


def test_no_file_of_theirs_is_overwritten(tmp_path):
    path = write_fight(tmp_path, {"hits": [HIT]}, fighters={"ann": "bea.vrm", "bea": "ann.vrm"})
    before = {p.name: p.read_bytes() for p in tmp_path.glob("*.*")}
    with pytest.raises(rt.RetargetError, match="overwrite"):          # each one's new file has the name of the other's own
        fight.build(path, tmp_path, say=lambda s: None)
    write_fight(tmp_path, {"hits": [HIT]}, fighters={"../ann": "ann.vrm", "bea": "bea.vrm"})
    with pytest.raises(rt.RetargetError, match="letters"):
        fight.build(path, tmp_path / "out", say=lambda s: None)
    glb(tmp_path / "plain.glb", body(), names=None)
    with pytest.raises(rt.RetargetError, match="overwrite"):
        rt.build(rt.Rig(tmp_path / "moves.glb"), tmp_path / "plain.glb", tmp_path / "moves.glb", ["jab"], say=lambda s: None)
    assert all((tmp_path / n).read_bytes() == b for n, b in before.items() if n != "fight.json")


def test_a_clip_that_jumps_is_named_in_a_fight_too(tmp_path, monkeypatch):
    said, move = [], rt.move
    monkeypatch.setattr(rt, "move", lambda *a: (lambda r, h, f: (r, h, {**f, "jump": 0.3, "jump_at": 0.4}))(*move(*a)))
    fight.build(write_fight(tmp_path, {"hits": [HIT]}), tmp_path / "out", say=said.append)
    assert any(s.startswith("LOOK ann, jab: a joint jumps 30 cm at 0.4 s") for s in said), said


def test_a_blow_and_the_reaction_to_it_play_once(tmp_path):
    f = fight.load(write_fight(tmp_path, {"hits": [HIT]}))
    m = rt.Rig(f["moves"])
    who = fight.Fighter("ann", f["fighters"]["ann"], m, "fist")
    jab = who.clip("jab")
    assert jab["loops"] and jab["facts"]["frames"] < 60
    arm = who.rig.bones["rightUpperArm"]

    def swing(beats, hits=()):
        r = who.perform(beats, 4, hits)[0][arm]
        return np.abs((r[-60:] * r[-1]).sum(-1)).min()       # 1 when the arm stays where it is to the end

    assert swing([{"clip": "jab", "lands": 0.9}]) > 0.9999
    assert swing([{"clip": "jab", "at": 0.9}], [0.9]) > 0.9999
    assert swing([{"clip": "jab", "at": 0.9}]) < 0.99


def test_a_foot_that_stands_elsewhere_in_the_next_move_steps_there(tmp_path):
    f = fight.load(write_fight(tmp_path, {}))
    who = fight.Fighter("ann", f["fighters"]["ann"], rt.Rig(f["moves"]), "fist")
    b = who.rig.bones
    n = 31
    now = np.arange(n) / fight.FPS
    rots = {b[s + x]: np.tile(who.rig.r[b[s + x]], (n, 1)) for s in ("left", "right") for x in ("UpperLeg", "LowerLeg", "Foot")}
    w = np.clip((now - 0.5) / fight.BLEND, 0, 1)[:, None]
    hips = who.rig.t[b["hips"]] + w * [0, 0, 0.3]             # both feet go 30 cm forward in one blend
    before = who.pose(rots, hips)[1][:, b["leftFoot"]]
    who.step(rots, hips, now, [0.5])
    turned, pos, _ = who.pose(rots, hips)
    after = pos[:, b["leftFoot"]]
    assert 0.06 < (after - before)[:, 1].max() <= 0.1
    assert np.abs((after - before)[:, [0, 2]]).max() < 0.01   # it still goes to the same place
    assert np.allclose(after[[0, 14, -1]], before[[0, 14, -1]], atol=1e-3)
    level = np.abs((turned[:, b["leftFoot"]] * turned[0, b["leftFoot"]]).sum(-1))
    assert level.min() > 0.9999
    front = pos[:, b["leftLowerLeg"], 2] - (pos[:, b["leftUpperLeg"], 2] + after[:, 2]) / 2
    assert front.min() > -0.01                                # and the knee bends forward


def test_moves_blend_without_a_jump(tmp_path):
    files, _ = fight.build(write_fight(tmp_path, {"hits": [HIT]}), tmp_path / "out", say=lambda s: None)
    for f in files:
        r, pos = pose(f, "s1")
        assert np.linalg.norm(np.diff(pos[:, r.bones["head"]], 2, axis=0), axis=-1).max() < 0.05


@pytest.mark.parametrize("shot, says", [({"hits": [{"at": 1, "by": "cat", "on": "head"}]}, "hits"), ({"ann": []}, "at least one move"),
                                        ({"ann": [{"clip": "jab"}]}, "lands"), ({"seconds": 0}, "seconds"), ({"speed": 1}, "takes"),
                                        ({"ann": [{"clip": "stand", "lands": 1}]}, "doesn't strike|never reaches"),
                                        ({"hits": [{**HIT, "at": 0.2}]}, "has no move that lands"),
                                        ({"hits": [{**HIT, "at": 9}]}, "after the shot ends"),
                                        ({"seconds": float("inf")}, "seconds"), ({"ann": [{"clip": "stand", "at": float("inf")}]}, "at least|must be")])
def test_a_bad_fight_file_says_what_is_wrong(tmp_path, shot, says):
    with pytest.raises(rt.RetargetError, match=says):
        fight.build(write_fight(tmp_path, shot), tmp_path / "out", say=lambda s: None)


def test_the_commands(tmp_path, monkeypatch, capsys):
    import comfy
    monkeypatch.setattr(comfy, "init", lambda: None, raising=False)
    path = write_fight(tmp_path, {"hits": [HIT], "apart": 1.2})
    with pytest.raises(SystemExit) as e:
        comfy.main(["fight", str(path), "--out", str(tmp_path / "o")])
    assert "1 of the shots don't hold up" in str(e.value)
    comfy.main(["retarget", str(tmp_path / "moves.glb"), "--list"])
    assert capsys.readouterr().out.split()[-3:] == ["jab", "crouch", "stand"]

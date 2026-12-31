"""`act` on the made-up skeleton of test_retarget, with hair, a face, eyes and a sleeve bone added."""
import json
import math
import struct
import wave

import comfy
import numpy as np
import pytest
from test_retarget import body, glb

from lart_art import act
from lart_art import retarget as rt

FACES = ["blink", "happy", "aa", "ih", "ou", "ee", "oh", "lookLeft"]


def parts(path):
    raw = path.read_bytes()
    end = 20 + struct.unpack("<I", raw[12:16])[0]
    return json.loads(raw[20:end]), raw[end:]


def save(path, g, rest):
    text = json.dumps(g).encode()
    text += b" " * (-len(text) % 4)
    path.write_bytes(struct.pack("<4sIIII", b"glTF", 2, 20 + len(text) + len(rest), len(text), 0x4E4F534A) + text + rest)


def actor(tmp_path, name="ann.vrm", old=False, happy=None, clips=(), ball=None, eyes="bone"):
    """A character with four hair bones on its head, a face of its own, two eyes, and a sleeve that aims at the elbow."""
    bones = body()
    for s, x in (("left", 1), ("right", -1)):
        bones[s + "Eye"] = ("head", bones["head"][1] + [0.03 * x, 0.06, 0.08])
    path = tmp_path / name
    glb(path, bones, vrm=True, clips=clips)
    g, rest = parts(path)
    n, order = g["nodes"], list(bones)
    head = order.index("head")
    first = len(n)
    for i in range(5):
        n.append({"name": f"hair{i}", "translation": [0, 0, -0.1] if i == 0 else [0, -0.08, 0], "children": [first + i + 1] if i < 4 else []})
    n[head]["children"].append(first)
    mesh = g["meshes"][0]["primitives"][0]["attributes"]["POSITION"]
    g["meshes"].append({"primitives": [{"attributes": {"POSITION": mesh}, "targets": [{"POSITION": mesh}] * len(FACES)}]})
    face = len(n)
    n.append({"name": "Face", "mesh": 1})
    sleeve = len(n)
    upper = order.index("leftUpperArm")
    shoulder = next(i for i, k in enumerate(n) if upper in k.get("children", []))
    n.append({"name": "sleeve", "translation": n[upper]["translation"],
              "extensions": {"VRMC_node_constraint": {"constraint": {"aim": {"aimAxis": "PositiveX", "source": order.index("leftLowerArm"), "weight": 1}}}}})
    n[shoulder]["children"].append(sleeve)
    ext = g["extensions"]
    if old:
        human = ext.pop("VRMC_vrm")["humanoid"]["humanBones"]
        names = dict(zip(FACES, ("blink", "joy", "a", "i", "u", "e", "o", "lookleft")))
        ext["VRM"] = {"meta": {}, "humanoid": {"humanBones": [{"bone": k, "node": v["node"]} for k, v in human.items()]},
                      "blendShapeMaster": {"blendShapeGroups": [{"name": k, "presetName": v, "binds": [{"mesh": 1, "index": i, "weight": 100}]}
                                                                for i, (k, v) in enumerate(names.items())]},
                      "secondaryAnimation": {"boneGroups": [{"stiffiness": 0.5, "dragForce": 0.4, "gravityPower": 0, "hitRadius": 0.01,
                                                             "center": -1, "bones": [first], "colliderGroups": [0] if ball else []}],
                                             "colliderGroups": [{"node": head, "colliders": [{"offset": dict(zip("xyz", ball[0])), "radius": ball[1]}]}] if ball else []}}
    else:
        ext["VRMC_vrm"]["expressions"] = {"preset": {k: {"morphTargetBinds": [{"node": face, "index": i, "weight": 1}], **((happy or {}) if k == "happy" else {})}
                                                     for i, k in enumerate(FACES)}}
        ext["VRMC_vrm"]["lookAt"] = {"type": eyes, **{f"rangeMap{k}": {"inputMaxValue": 90, "outputScale": 10 if eyes == "bone" else 1}
                                                      for k in ("HorizontalInner", "HorizontalOuter", "VerticalDown", "VerticalUp")}}
        ext["VRMC_springBone"] = {
            "colliders": [{"node": head, "shape": {"sphere": {"offset": ball[0], "radius": ball[1]}}}] if ball else [],
            "colliderGroups": [{"colliders": [0]}] if ball else [],
            "springs": [{"joints": [{"node": first + i, "stiffness": 0.5, "dragForce": 0.4, "hitRadius": 0.01} for i in range(5)],
                         "colliderGroups": [0] if ball else []}]}
    save(path, g, rest)
    return path


def spin(degrees=170, still=0.5):
    """An animation that turns the whole body quickly, then stands."""
    times = [0, still, still + 0.4, 2.5]
    turns = [rt.about([0, 1, 0], d) for d in (0, 0, degrees, degrees)]
    return ("Spin", times, {"hips": turns}, {})


def plan(tmp_path, *clips):
    path = tmp_path / "acting.json"
    path.write_text(json.dumps({"clips": list(clips)}), encoding="utf-8")
    return path


def run(tmp_path, character, *clips):
    """(the new file, everything it said)."""
    said = []
    out = act.build(character, plan(tmp_path, *clips), tmp_path / "out.vrm", said.append)
    return rt.Rig(out), "\n".join(said)


def weights(rig, clip):
    a = rig.g["animations"][rig.clips().index(clip)]
    c = next(c for c in a["channels"] if c["target"]["path"] == "weights")
    return rig._numbers(a["samplers"][c["sampler"]]["output"]).reshape(-1, len(FACES))


def voice(path, *vowels, seconds=0.5, pitch=140, rate=16000, loud=0.5):
    """A buzz through two resonances for each vowel, None for silence."""
    out = []
    for v in vowels:
        n = int(rate * seconds)
        x = np.zeros(n)
        if v:
            x[::rate // pitch] = 1
            for hz in (*act.VOWELS[v], 3300):
                r, w = math.exp(-math.pi * 80 / rate), 2 * math.pi * hz / rate
                y = np.zeros(n)
                for i in range(n):
                    y[i] = x[i] + 2 * r * math.cos(w) * y[i - 1] - r * r * y[i - 2] if i > 1 else x[i]
                x = y
            x = x / np.abs(x).max() * loud
        out.append(x)
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes((np.concatenate(out) * 32767).astype("<i2").tobytes())
    return path


def bone(rig, name):
    return next(i for i, n in enumerate(rig.g["nodes"]) if n.get("name") == name)


# ---------------------------------------------------------------- the character stays the same
def test_the_file_is_copied_and_only_animations_are_added(tmp_path):
    character = actor(tmp_path)
    before = character.read_bytes()
    rig, _ = run(tmp_path, character, {"name": "idle"})
    g, _ = parts(character)
    assert character.read_bytes() == before
    old = rt.Rig(character)
    assert rig.bin[:len(old.bin)] == old.bin
    for k in ("nodes", "meshes", "skins", "extensions"):
        assert rig.g[k] == g[k], k
    assert rig.clips() == ["idle"]


@pytest.mark.parametrize("old", [False, True])
def test_same_input_gives_the_same_file(tmp_path, old):
    character = actor(tmp_path, old=old)
    a = act.build(character, plan(tmp_path, {"name": "x", "wind": {}}), tmp_path / "a.vrm", lambda s: None).read_bytes()
    assert a == act.build(character, plan(tmp_path, {"name": "x", "wind": {}}), tmp_path / "b.vrm", lambda s: None).read_bytes()


# ---------------------------------------------------------------- hair
@pytest.mark.parametrize("old", [False, True])
def test_hair_trails_a_fast_turn_then_settles_and_never_stretches(tmp_path, old):
    rig, said = run(tmp_path, actor(tmp_path, old=old, clips=[spin()]), {"name": "live", "base": "Spin"})
    rot, pos = rig.pose("live")
    head, root, tip = rig.bones["head"], bone(rig, "hair0"), bone(rig, "hair4")
    lag = rt.turn(rt.inv(rot[:, head]), pos[:, tip] - pos[:, root])
    assert np.linalg.norm(lag[0] - [0, -0.32, 0]) < 0.01                    # at rest it hangs as modeled
    assert np.linalg.norm(lag[15:35] - [0, -0.32, 0], axis=-1).max() > 0.08
    assert np.linalg.norm(lag[-1] - [0, -0.32, 0]) < 0.02
    for a, b in zip(range(4), range(1, 5)):
        long = np.linalg.norm(pos[:, bone(rig, f"hair{a}")] - pos[:, bone(rig, f"hair{b}")], axis=-1)
        assert np.ptp(long) < 1e-5
    assert "4 hair and cloth bones" in said or "5 hair and cloth bones" in said


def test_swing_off_leaves_the_hair_stiff(tmp_path):
    rig, _ = run(tmp_path, actor(tmp_path, clips=[spin()]), {"name": "live", "base": "Spin", "swing": False})
    _, r = rig.local("live")
    assert np.ptp(r[:, bone(rig, "hair1")], axis=0).max() < 1e-6


@pytest.mark.parametrize("old", [False, True])
def test_hair_stays_out_of_the_collision_shapes(tmp_path, old):
    # a ball right behind the hair, and wind that blows the hair into it. VRM 0 counts z the other way
    z = -0.22
    ball = ([0, -0.2, -z if old else z], 0.08)
    gust = {"name": "x", "seconds": 3, "wind": {"from": 0, "strength": 4}}
    free, _ = run(tmp_path, actor(tmp_path, "free.vrm", old=old), gust)
    held, _ = run(tmp_path, actor(tmp_path, "held.vrm", old=old, ball=ball), gust)

    def depth(rig):
        rot, pos = rig.pose("x")
        middle = pos[:, rig.bones["head"]] + rt.turn(rot[:, rig.bones["head"]], [0, -0.2, z])
        return max((0.09 - np.linalg.norm(pos[:, bone(rig, f"hair{i}")] - middle, axis=-1)).max() for i in range(2, 5))

    assert depth(free) > 0.03
    assert depth(held) < 0.005


def test_hair_stays_off_the_body_where_the_author_left_a_gap(tmp_path, monkeypatch):
    """The only shape in the file is far away, and the wind blows the hair at the neck."""
    char = actor(tmp_path, ball=([0, 3, 0], 0.01))
    windy = {"name": "w", "seconds": 3, "wind": {"from": 180, "strength": 3}}
    closest = []
    for thick in (0, 0.06):
        rig = rt.Rig(char)
        neck, up = rig.bones["head"], np.array([0, 0.4, 0])
        monkeypatch.setattr(act, "limbs", lambda r: [(neck, -up, up * 0, thick)] if thick else [])  # noqa: B023
        out, _ = run(tmp_path, char, windy)
        rot, pos = out.pose("w")
        ends = [k["name"] for k in out.g["nodes"]]
        points = np.stack([pos[:, ends.index(f"hair{i}")] for i in range(1, 5)], 1)
        a, b = (pos[:, neck] + rt.turn(rot[:, neck], up * k) for k in (-1, 0))
        closest.append(min(act._gap(p, x[None], y[None])[0].min() for p, x, y in zip(points, a, b)))
    assert closest[0] < 0.05 and closest[1] > 0.058


def test_a_sleeve_swings_less_than_the_gap_round_the_arm(tmp_path, monkeypatch):
    char = actor(tmp_path)
    g, rest = parts(char)
    sleeve = next(i for i, k in enumerate(g["nodes"]) if k["name"] == "sleeve")
    first = len(g["nodes"])
    g["nodes"] += [{"name": "cuff", "translation": [0, 0.05, 0], "children": [first + 1]}, {"name": "hem", "translation": [0.2, 0, 0]}]
    g["nodes"][sleeve]["children"] = [first]
    g["extensions"]["VRMC_springBone"]["springs"].append({"joints": [{"node": first, "stiffness": 0.3}, {"node": first + 1}]})
    save(char, g, rest)
    most = []
    for thick in (0, 0.03):
        monkeypatch.setattr(act, "limbs", lambda r: [(r.bones["leftUpperArm"], np.zeros(3), r.t[r.bones["leftLowerArm"]], thick)] if thick else [])  # noqa: B023
        out, _ = run(tmp_path, char, {"name": "w", "seconds": 3, "wind": {"from": 0, "strength": 3}})
        q = out.local("w")[1][:, first]
        most.append(np.degrees(act._angles(q, np.broadcast_to(out.r[first], q.shape)).max()))
    room = np.degrees(np.arcsin((0.05 - 0.03) / 0.2))
    assert most[0] > 2 * room and 1 < most[1] <= room + 0.01


def test_limbs_are_measured_from_the_mesh(tmp_path, monkeypatch):
    rig = rt.Rig(actor(tmp_path))
    arm, along = rig.bones["leftUpperArm"], rig.t[rig.bones["leftLowerArm"]]
    side = rt.unit(np.cross(along, [0, 0, 1]))
    monkeypatch.setattr(rt.Rig, "skin", (np.full(40, arm), np.linspace(0, 1, 40)[:, None] * along + 0.04 * side))
    assert [(n, round(r, 4)) for n, _, _, r in act.limbs(rig)] == [(arm, 0.04)]


def test_wind_blows_away_from_where_it_comes(tmp_path):
    for side, sign in ((90, -1), (-90, 1)):
        rig, _ = run(tmp_path, actor(tmp_path), {"name": "x", "wind": {"from": side, "strength": 2}})
        _, pos = rig.pose("x")
        assert np.sign((pos[:, bone(rig, "hair4")] - pos[:, bone(rig, "hair0")])[:, 0].mean()) == sign


def test_wind_is_told_from_the_character_that_looks_the_other_way(tmp_path):
    (tmp_path / "b").mkdir()
    character = actor(tmp_path / "b")
    g, rest = parts(character)
    q = rt.about([0, 1, 0], 180)
    g["nodes"].append({"name": "root", "rotation": q.tolist(), "children": [0]})      # the whole figure turned round, as in VRM 0
    save(character, g, rest)
    rig, _ = run(tmp_path, character, {"name": "x", "wind": {"from": 90, "strength": 2}})
    _, pos = rig.pose("x")
    left = rt.turn(q, [1.0, 0, 0])
    assert ((pos[:, bone(rig, "hair4")] - pos[:, bone(rig, "hair0")]) @ left).mean() < -0.02


def test_a_look_still_on_its_way_at_the_end_does_not_loop(tmp_path):
    for at, loops in ((1, True), (2.8, False)):
        _, said = run(tmp_path, actor(tmp_path), {"name": "x", "seconds": 3, "gaze": [{"at": 0.2, "yaw": 20}, {"at": at, "yaw": 0}]})
        assert ("loops" in said) == loops


def test_a_loop_closes_and_a_turn_does_not_claim_to(tmp_path):
    rig, said = run(tmp_path, actor(tmp_path, clips=[spin()]), {"name": "idle", "seconds": 4, "wind": {"strength": 2}}, {"name": "live", "base": "Spin"})
    _, r = rig.local("idle")
    same = act._angles(r[0], r[-1])
    assert np.degrees(same.max()) < 0.2
    speed = act._angles(r[1:], r[:-1])
    assert speed[-1].max() < 1.5 * speed.max(-1)[:-1].max()                 # and no snap at the join
    lines = said.splitlines()
    assert any(k.startswith("idle") and k.endswith("loops") for k in lines)
    assert not any(k.startswith("live") and "loops" in k for k in lines)


# ---------------------------------------------------------------- sleeves
def test_helper_bones_follow_the_arm(tmp_path):
    rig, _ = run(tmp_path, actor(tmp_path), {"name": "idle"})
    rot, pos = rig.pose("idle")
    i = bone(rig, "sleeve")
    along = rt.unit(pos[:, rig.bones["leftLowerArm"]] - pos[:, i])
    assert along[:, 1].max() < -0.9                                         # the arm hangs
    assert (rt.turn(rot[:, i], [1, 0, 0]) * along).sum(-1).min() > 0.999


def test_render_shots_gets_the_sleeve_turns_only_for_a_figure_at_rest(tmp_path):
    from lart_art import shots
    done = rt.hanging(rt.Rig(actor(tmp_path)))
    assert list(done) == ["sleeve"]
    assert rt.turn(np.array(done["sleeve"]), [1, 0, 0])[1] < -0.9
    assert shots._hanging(tmp_path / "ann.vrm") == done
    glb(tmp_path / "plain.vrm", body(), vrm=True)
    assert shots._hanging(tmp_path / "plain.vrm") == {}


# ---------------------------------------------------------------- the face
@pytest.mark.parametrize("old", [False, True])
def test_blinks_open_and_shut_fully_and_not_at_the_ends(tmp_path, old):
    rig, said = run(tmp_path, actor(tmp_path, old=old), {"name": "idle", "seconds": 10})
    shut = weights(rig, "idle")[:, FACES.index("blink")]
    assert shut[0] == shut[-1] == 0
    assert shut.max() > 0.95
    assert 2 <= ((shut[1:] >= 0.5) & (shut[:-1] < 0.5)).sum() <= 6
    rig, _ = run(tmp_path, actor(tmp_path, old=old), {"name": "idle", "seconds": 10, "blink": False})
    assert not any(c["target"]["path"] == "weights" for c in rig.g["animations"][0]["channels"])


def test_faces_ease_in_and_hand_over(tmp_path):
    rig, _ = run(tmp_path, actor(tmp_path), {"name": "x", "seconds": 3, "blink": False,
                                             "face": [{"at": 0.5, "is": "happy", "amount": 0.6, "over": 0.3}, {"at": 2, "is": "neutral"}]})
    w = weights(rig, "x")[:, FACES.index("happy")]
    assert w[14] < 0.01 and abs(w[30] - 0.6) < 0.01 and w[-1] < 0.01
    assert np.abs(np.diff(w)).max() < 0.15


def shaped(path, moves):
    """Gives the made-up face real shapes: {name of the shape: [x of six points]}, stored the sparse way."""
    g, rest = parts(path)
    views, numbers = g["bufferViews"], g["accessors"]
    targets = []
    for x in moves.values():
        at = np.flatnonzero(x)
        for data, kind in ((at.astype("<u2"), 0), (np.c_[np.array(x)[at], at * 0, at * 0].astype("<f4"), 1)):
            raw = data.tobytes() + b"\0" * (-data.nbytes % 4)
            views.append({"buffer": 0, "byteOffset": len(rest) - 8, "byteLength": data.nbytes})
            rest += raw
        numbers.append({"componentType": 5126, "count": 6, "type": "VEC3",
                        "sparse": {"count": len(at), "indices": {"bufferView": len(views) - 2, "componentType": 5123}, "values": {"bufferView": len(views) - 1}}})
        targets.append({"POSITION": len(numbers) - 1})
    g["meshes"][1]["primitives"][0]["targets"] = targets
    g["buffers"][0]["byteLength"] = len(rest) - 8
    save(path, g, struct.pack("<II", len(rest) - 8, 0x004E4942) + rest[8:])


@pytest.mark.parametrize("apart", [True, False])
def test_a_smile_lets_go_of_the_mouth_in_speech(tmp_path, apart):
    """Points 0 to 2 are the eyes, 3 to 5 the lips. `happy` moves both; `lookLeft` stands in for its eyes alone."""
    char = actor(tmp_path)
    vowel = [0, 0, 0, 1, 1, 1]
    shaped(char, {"blink": [0, 3, 0, 0, 0, 0], "happy": [1, 1, 1, 0.8, 0.8, 0.8], **dict.fromkeys(("aa", "ih", "ou", "ee", "oh"), vowel),
                  "lookLeft": [1, 1, 1, 0, 0, 0] if apart else [0, 0, 9, 0, 0, 0]})
    voice(tmp_path / "v.wav", None, None, "aa", "aa", None, None, None)
    rig, said = run(tmp_path, char, {"name": "x", "say": "v.wav", "blink": False, "face": [{"at": 0, "is": "happy", "amount": 0.6}]})
    w = weights(rig, "x")
    happy, eyes = w[:, FACES.index("happy")], w[:, FACES.index("lookLeft")]
    if apart:
        assert happy[45] < 0.01 and abs(eyes[45] - 0.6) < 0.01
        assert abs(happy[-1] - 0.6) < 0.01 and eyes[-1] < 0.01
    else:
        assert abs(happy[45] - 0.6) < 0.01 and eyes.max() == 0
    assert ("can't be taken apart" in said) is not apart


def test_no_strand_whips_round(tmp_path):
    rig, _ = run(tmp_path, actor(tmp_path, clips=[spin(still=0.5)]), {"name": "x", "base": "Spin", "wind": {"from": 60, "strength": 4}})
    q = rig.local("x")[1][:, [bone(rig, f"hair{i}") for i in range(4)]]
    assert np.degrees(act._angles(q[1:], q[:-1])).max() <= math.degrees(act.FASTEST) / rt.FPS + 0.1


def test_a_face_that_shuts_the_eyes_stops_the_blinks(tmp_path):
    clip = {"name": "x", "seconds": 10, "face": [{"at": 0, "is": "happy", "over": 0.01}]}
    rig, _ = run(tmp_path, actor(tmp_path, happy={"overrideBlink": "block"}), clip)
    assert weights(rig, "x")[2:, FACES.index("blink")].max() == 0


def test_an_unknown_face_lists_the_ones_there_are(tmp_path):
    with pytest.raises(rt.RetargetError, match="no shapes for furious. It can show: blink, happy"):
        run(tmp_path, actor(tmp_path), {"name": "x", "face": [{"at": 0, "is": "furious"}]})


def test_the_head_follows_the_eyes(tmp_path):
    rig, _ = run(tmp_path, actor(tmp_path), {"name": "x", "seconds": 3, "swing": False, "gaze": [{"at": 1, "yaw": 40, "head": 0.5}]})
    rot, _ = rig.pose("x")
    face, eye = (rt.turn(rot[:, rig.bones[b]], [0, 0, 1.0]) for b in ("head", "leftEye"))
    turned = np.degrees(np.arctan2(face[:, 0], face[:, 2]))                 # the left is +X
    assert abs(turned[0]) < 1.5 and abs(turned[-1] - 20) < 1.5
    far = np.degrees(np.arctan2(eye[:, 0], eye[:, 2]))
    assert far[33] - turned[33] > 2 and turned[33] < 4                            # the eyes are there first


def test_eyes_made_of_shapes(tmp_path):
    rig, _ = run(tmp_path, actor(tmp_path, eyes="expression"), {"name": "x", "gaze": [{"at": 1, "yaw": 60, "head": 0}]})
    w = weights(rig, "x")[:, FACES.index("lookLeft")]
    assert w[0] == 0 and abs(w[-1] - 60 / 90) < 0.02


# ---------------------------------------------------------------- speech
@pytest.mark.parametrize("rate", [16000, 44100])
def test_each_vowel_gets_its_own_mouth(tmp_path, rate):
    order = ["aa", "ih", "ou", "ee", "oh"]
    shapes, opened = act.mouth(voice(tmp_path / "v.wav", *order, rate=rate, seconds=0.4), 60)
    for k, v in enumerate(order):
        middle = slice(k * 12 + 4, k * 12 + 9)
        assert max(shapes, key=lambda s: shapes[s][middle].sum()) == v
    assert opened.max() <= 1


def test_the_mouth_shuts_in_a_pause_and_opens_on_time(tmp_path):
    voice(tmp_path / "v.wav", None, "aa", None, "aa", None)
    rig, said = run(tmp_path, actor(tmp_path), {"name": "x", "say": "v.wav"})
    w = weights(rig, "x")[:, FACES.index("aa")]
    assert w[:13].max() < 0.05 and w[18:28].min() > 0.5 and w[34:42].max() < 0.05 and w[48:58].min() > 0.5
    assert len(w) == round(2.8 * 30) + 1                                    # the recording and a breath
    assert "CHECK v.wav" in said


def test_a_quiet_recording_opens_the_mouth_as_far(tmp_path):
    a, b = (act.mouth(voice(tmp_path / f"{v}.wav", "aa", None, loud=v), 30)[1] for v in (0.8, 0.05))
    assert np.abs(a - b).max() < 0.05


def test_speech_problems_are_named(tmp_path):
    character = actor(tmp_path)
    voice(tmp_path / "quiet.wav", None)
    (tmp_path / "not.wav").write_bytes(b"ID3 not a wave file")
    voice(tmp_path / "long.wav", "aa", "aa", "aa")
    for clip, words in (({"say": "quiet.wav"}, "silent"), ({"say": "not.wav"}, "ffmpeg -i"), ({"say": "gone.wav"}, "no file"),
                        ({"say": "long.wav", "seconds": 1}, "longer than the clip")):
        with pytest.raises(rt.RetargetError, match=words):
            run(tmp_path, character, {"name": "x", **clip})


# ---------------------------------------------------------------- the plan and the command
@pytest.mark.parametrize("clip, words", [
    ({}, "needs a name"), ({"name": "x", "mood": "sad"}, "unknown keys: mood"), ({"name": "x", "base": "Run"}, "no animation called Run"),
    ({"name": "x", "face": [{"is": "happy"}]}, "at must be a number"), ({"name": "x", "seconds": 0}, "from 0.2 to 120"),
    ({"name": "x", "seconds": 2, "gaze": [{"at": 3, "yaw": 5}]}, "after the clip's end"),
    ({"name": "x", "face": [{"at": 1, "is": "happy"}, {"at": 1, "is": "neutral"}]}, "in order of time"),
    ({"name": "x", "wind": {"speed": 3}}, "unknown keys: speed"), ({"name": "x", "blink": "no"}, "true or false")])
def test_a_wrong_plan_is_refused(tmp_path, clip, words):
    with pytest.raises(rt.RetargetError, match=words):
        run(tmp_path, actor(tmp_path), clip)
    assert not (tmp_path / "out.vrm").exists()


def test_the_command(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(comfy, "init", lambda: None)
    character = actor(tmp_path)
    comfy.main(["act", str(character), "--list"])
    said = capsys.readouterr().out
    assert "faces: happy" in said and "bones that swing: 4" in said and "blinks: yes" in said
    comfy.main(["act", str(character), str(plan(tmp_path, {"name": "idle"})), "--out", str(tmp_path / "o.vrm")])
    assert "output" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="would overwrite"):
        comfy.main(["act", str(character), str(plan(tmp_path, {"name": "idle"})), "--out", str(character)])
    with pytest.raises(SystemExit, match="give the acting file"):
        comfy.main(["act", str(character)])

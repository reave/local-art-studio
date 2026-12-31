"""scene: the two files and their lock, the shot check, frame-exact timing, beats, effects and the cut."""
import json
import re
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import comfy
from lart_art import juice, scene, strike, timing

GUIDE = Path(__file__).resolve().parents[2] / "skills" / "local-ai-art" / "references" / "scene.md"
STYLE = """# Style
Free text: with a colon, which is no token.
## Look
- look: 90s cel-shaded OVA, hard shadow edges
  and a muted warm palette
- never: blood
## Palette
- shadow: #1A1B26 for the dark side
- light: #F2EDE4
- accent: #FF4655
## Motion
- snap: cubic-bezier(0.2, 1, 0.3, 1)
## Files
- file hall: hall.png
"""
CAST = """# Characters
## fighter-a
- look: tall swordsman in a red coat
- file front: a.png
- palette: coat #AA2222, hair #101018
- lag: hair 3, cape 5
## fighter-b
- look: spearwoman in grey
- file front: b.png
"""


def guide_shot():
    return json.loads(re.search(r"```json\n(.+?)```", GUIDE.read_text(encoding="utf-8"), re.S)[1])


@pytest.fixture
def home(tmp_path, monkeypatch):
    d = tmp_path / "duel"
    (d / "shots").mkdir(parents=True)
    (d / "style.md").write_text(STYLE, encoding="utf-8")
    (d / "characters.md").write_text(CAST, encoding="utf-8")
    for n, c in (("hall", (90, 80, 70)), ("a", (170, 34, 34)), ("b", (120, 120, 120))):
        Image.new("RGB", (64, 64), c).save(d / f"{n}.png")
    monkeypatch.setattr(comfy, "init", lambda *a, **k: None, raising=False)
    return d


def put(d, shot, name="01-cut"):
    (d / "shots" / f"{name}.json").write_text(json.dumps(shot), encoding="utf-8")


def faults(d, **change):
    put(d, {**guide_shot(), **change})
    return "\n".join(scene.check(d)[1][0][1])


# ---------------------------------------------------------------- the two files
def test_a_new_scene_cannot_be_locked_before_it_is_filled_in(tmp_path):
    scene.new(tmp_path / "s", "Duel")
    with pytest.raises(scene.SceneError, match="still to do"):
        scene.lock(tmp_path / "s", "yes")
    with pytest.raises(scene.SceneError, match="already exists"):
        scene.new(tmp_path / "s", "Duel")


def test_tokens_are_read_and_free_text_is_left_alone(home):
    s = scene.load(home)
    assert s["look"]["look"].endswith("hard shadow edges and a muted warm palette")
    assert s["palette"] == {"shadow": "#1A1B26", "light": "#F2EDE4", "accent": "#FF4655"}
    assert s["cast"]["fighter-a"]["lag"] == {"hair": 3, "cape": 5}
    assert s["fps"] == 24


@pytest.mark.parametrize("old, new, says", [
    ("#1A1B26", "dark blue", "needs one hex colour"), ("hall.png", "gone.png", "no such file"),
    ("cubic-bezier(0.2, 1, 0.3, 1)", "linear", "weightless")])
def test_a_wrong_token_is_named(home, old, new, says):
    (home / "style.md").write_text(STYLE.replace(old, new), encoding="utf-8")
    with pytest.raises(scene.SceneError, match=says):
        scene.load(home)


def test_a_changed_file_or_picture_breaks_the_lock(home):
    put(home, guide_shot())
    with pytest.raises(scene.SceneError, match="not locked yet"):
        scene.check(home)
    with pytest.raises(scene.SceneError, match="own words"):
        scene.lock(home, " ")
    scene.lock(home, "yes, that is them")
    scene.check(home)
    Image.new("RGB", (64, 64), (0, 0, 255)).save(home / "a.png")
    with pytest.raises(scene.SceneError, match="fighter-a/front"):
        scene.check(home)
    scene.lock(home, "blue is fine")
    assert [p["said"] for p in json.loads((home / scene.LOCK).read_text(encoding="utf-8"))["past"]] == ["yes, that is them"]


def test_a_style_bible_works_under_its_other_name(home):
    (home / "style.md").rename(home / "STYLE_BIBLE.md")
    assert scene.lock(home, "ok")["style"].name == "STYLE_BIBLE.md"


# ---------------------------------------------------------------- pushing back
@pytest.mark.parametrize("text, says", [
    ("make an epic, fluid sword fight", "no single move"), ("animate a fight between 2 anime characters", "no single move"),
    ("She parries his blade and kicks him", "2 actions"), ("He stabs and then he runs off", "chain of events"),
    ("A 12 second shot in which he stabs her", "12 seconds"), ("He stabs her. " + "the hall is dark " * 40, "words")])
def test_a_request_that_would_come_out_generic_is_refused(text, says):
    assert any(says in w for w in scene.vet(text)), scene.vet(text)


@pytest.mark.parametrize("text", [
    "Fighter A dashes across the hall and slashes Fighter B across the chest", "nods gently to the music",
    "She thrusts her lance to the left, then holds the pose", "Close on her eyes as they widen"])
def test_one_clear_action_passes(text):
    assert scene.vet(text) == []


# ---------------------------------------------------------------- shots
def test_the_shot_in_the_guide_passes(home):
    scene.lock(home, "ok")
    assert faults(home) == ""


def _phases(**frames):
    out = guide_shot()["phases"]
    for p in out:
        p["frames"] = frames.get(p["name"].replace("-", "_"), p["frames"])
    return out


def test_what_makes_a_shot_weightless_or_wrong_is_named(home):
    scene.lock(home, "ok")
    assert "Frames count from 0" in faults(home, phases=_phases(follow_through=[21, 72]))
    assert "must start at 18" in faults(home, phases=_phases(impact=[19, 20]))
    assert "looks like a slide" in faults(home, phases=_phases(anticipation=[0, 9], strike=[10, 17]))
    assert "at least twice as long" in faults(home, phases=_phases(anticipation=[0, 3], strike=[4, 17]))
    assert "missing: anticipation" in faults(home, phases=[{**p, "name": "hold", "ease": None} if p["name"] == "anticipation" else p
                                                           for p in _phases()])
    assert "weightless" in faults(home, phases=[{**p, **({"ease": "linear"} if p["name"] == "strike" else {})} for p in _phases()])
    assert "split it" in faults(home, frames=144)
    assert "why_short" in faults(home, frames=30)
    assert "why_short" not in faults(home, frames=30, why_short="a cut on the beat")
    assert "can't be drawn" in faults(home, beat="Fighter A slashes Fighter B in an epic way")
    assert "not in characters.md" in faults(home, characters=["fighter-c"])
    assert "before the hit" in faults(home, effects=[{"kind": "impact", "frames": [16, 16]}])
    assert "1 or 2 frames" in faults(home, effects=[{"kind": "impact", "frames": [18, 21]}])
    assert "neither in the palette" in faults(home, effects=[{"kind": "lines", "frames": [15, 16], "color": "teal"}])


def test_a_dodge_needs_no_impact_and_a_reaction_needs_no_strike(home):
    scene.lock(home, "ok")
    dodge = [p for p in _phases(follow_through=[18, 71]) if p["name"] != "impact"]
    assert "contact" in faults(home, phases=dodge, effects=[])
    assert faults(home, phases=dodge, effects=[], contact=False, beat="Fighter B leans back out of the way") == ""
    look = [{"name": "move", "frames": [0, 47], "does": "Her eyes widen slowly"}]
    assert faults(home, kind="reaction", phases=look, effects=[], frames=48, beat="Fighter B sees the opening") == ""


def test_more_than_three_impact_frames_in_a_second_fail(home):
    scene.lock(home, "ok")
    put(home, {**guide_shot(), "effects": [{"kind": "impact", "frames": [f, f]} for f in (18, 22, 26, 30)]})
    assert any("seizures" in w for w in scene.check(home)[2])


def test_the_prompt_comes_from_the_files_and_has_no_hex_codes(home):
    scene.lock(home, "ok")
    put(home, guide_shot())
    s, rows, _ = scene.check(home)
    words, never, pictures = scene.prompt(s, rows[0][0], still=True)
    assert "red coat" in words and "90s cel-shaded" in words and "#" not in words
    assert never == "blood"
    assert [Path(p).name for p in pictures] == ["a.png", "b.png"]
    assert "red coat" not in scene.prompt(s, rows[0][0])[0]        # a clip starts from a picture that shows it


# ---------------------------------------------------------------- curves
def test_curves_start_at_0_end_at_1_and_springs_overshoot():
    for name in ("easeOutExpo", "ease-in-cubic", "into-hit", "cubic-bezier(.3,0,.2,1)"):
        f = timing.ease(name)
        assert f(0, 1) == 0 and f(1, 1) == 1
    assert timing.ease("ease-out-expo")(0.33, 1) > 0.85
    assert timing.ease("into-hit")(0.33, 1) < 0.25
    loose, tight = (timing.ease(f"spring(300,{d})") for d in (10, 60))
    assert max(loose(p / 50, 1) for p in range(51)) > 1.2
    assert max(tight(p / 50, 1) for p in range(51)) <= 1
    for bad in ("linear", "cubic-bezier(0.3,0.3,0.7,0.7)", "spring(0,1)", "spring(1)", "cubic-bezier(2,0,1,1)", "fast"):
        with pytest.raises(timing.TimingError):
            timing.ease(bad)


# ---------------------------------------------------------------- beats
def drums(bpm, first=0.3, seconds=12, hats=0.15):
    r, x = np.random.default_rng(0), np.zeros(int(seconds * timing.RATE), np.float32)
    n = np.arange(1700) / timing.RATE
    for i, t in enumerate(np.arange(first, seconds - 0.2, 60 / bpm)):
        j = int(t * timing.RATE)
        x[j:j + 1700] += np.sin(2 * np.pi * (200 if i % 2 else 60) * n) * np.exp(-40 * n) + 0.3 * r.normal(size=1700) * np.exp(-80 * n)
        k = j + int(30 / bpm * timing.RATE)
        x[k:k + 400] += hats * r.normal(size=400)
    return x


@pytest.mark.parametrize("bpm", [90, 120, 128, 160])
def test_the_beats_are_within_half_a_frame(bpm):
    b = timing.beats(drums(bpm))
    assert abs(b["bpm"] - bpm) < 0.2 and b["steady"]
    off = [(t - 0.3) * bpm / 60 for t in b["beats"]]
    assert max(abs(x - round(x)) for x in off) * 60 / bpm < 0.5 / 24
    assert len(b["beats"]) > 10


def test_160_bpm_is_nine_frames_a_beat_and_128_does_not_drift():
    fast = timing.beats(np.zeros(timing.RATE * 20, np.float32), 160, 0.0)["beats"]
    assert set(np.diff(timing.frames_of(fast, 24))) == {9}
    b = timing.frames_of(timing.beats(np.zeros(timing.RATE * 60, np.float32), 128, 0.0)["beats"], 24)
    assert set(np.diff(b)) == {11, 12} and b[100] == 1125


def test_silence_and_noise_have_no_beat():
    assert timing.beats(np.zeros(timing.RATE * 4, np.float32))["bpm"] is None
    assert timing.beats(np.random.default_rng(1).normal(size=timing.RATE * 8).astype(np.float32))["bpm"] is None


def _wav(path, x):
    import wave
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(timing.RATE)
        w.writeframes((np.clip(x, -1, 1) * 30000).astype("<i2").tobytes())


def test_cuts_and_hits_off_the_beat_fail_and_a_changed_track_is_noticed(home):
    pytest.importorskip("av")
    scene.lock(home, "ok")
    _wav(home / "track.wav", drums(160, 0.0))
    b = scene.save_beats(home, home / "track.wav")
    assert b["beat_frames"][:4] == [0, 9, 18, 27]
    put(home, guide_shot(), "01-a")
    put(home, guide_shot(), "02-b")
    assert [r[1] for r in scene.check(home)[1]] == [[], []]          # cut at 72, hits at 18 and 90
    put(home, {**guide_shot(), "frames": 74, "phases": _phases(follow_through=[21, 73])}, "01-a")
    second = "\n".join(scene.check(home)[1][1][1])
    assert "cut into it is at frame 74" in second and "72" in second and "hit is at frame 92" in second
    _wav(home / "track.wav", drums(120))
    with pytest.raises(scene.SceneError, match="beats` again"):
        scene.check(home)


# ---------------------------------------------------------------- frames
def _shot(home, **change):
    scene.lock(home, "ok")
    put(home, {**guide_shot(), **change})
    s, rows, _ = scene.check(home)
    assert not rows[0][1], rows[0][1]
    return s, rows[0][0]


def test_the_plan_freezes_the_hit_and_ends_each_part_on_its_last_frame(home):
    s, d = _shot(home)
    rows = scene.plan(s, d, {"takes/03a.mp4": 17, "takes/03b.mp4": 9, "takes/03c.mp4": 33})
    assert len(rows) == 72
    assert rows[14] == ("takes/03a.mp4", 16) and rows[17] == ("takes/03b.mp4", 8)
    assert rows[18:21] == [("takes/03b.mp4", 8)] * 3
    with pytest.raises(scene.SceneError, match="has frames 0 to 3"):
        scene.plan(s, d, {"takes/03a.mp4": 4, "takes/03b.mp4": 9, "takes/03c.mp4": 33})


def test_the_track_lags_hair_and_cape_and_stops_everything_in_the_freeze(home):
    s, d = _shot(home)
    t = scene.track(s, d)
    assert [r["frame"] for r in t] == list(range(72))
    assert t[14]["lag"]["fighter-a"] == {"hair": 11, "cape": 9}
    assert t[18]["lag"] == t[19]["lag"] == t[20]["lag"]
    assert t[24]["lag"]["fighter-a"]["hair"] == 21 and t[21]["lag"]["fighter-a"]["hair"] == 15
    assert t[17]["shake"] == [0, 0] and t[18]["shake"][0] > 0 > t[19]["shake"][0]
    assert t[18]["effects"] == ["impact"] and t[18]["progress"] is None and t[17]["progress"] == 1


def test_a_frozen_ending_is_noticed(home):
    s, d = _shot(home)
    rows = [("a", min(i, 40)) for i in range(72)]
    assert scene.stalls(rows, d, 24) == [(40, 71)]
    assert scene.stalls([("a", 0 if 18 <= i <= 20 else i) for i in range(72)], d, 24) == []


def _picture(w=320, h=180):
    x = np.linspace(20, 230, w)[None, :, None]
    return np.repeat(np.repeat(x, h, 0), 3, 2).astype(np.uint8)


def test_the_impact_frame_is_two_tones_and_inverted():
    out = juice.impact(_picture(), dark="#1A1B26", light="#F2EDE4")
    assert tuple(out[90, 5]) == (0xF2, 0xED, 0xE4) and tuple(out[90, 315]) == (0x1A, 0x1B, 0x26)
    assert tuple(juice.impact(_picture(), inverted=False)[90, 5]) == (0, 0, 0)


@pytest.mark.parametrize("draw", [
    lambda f: juice.lines(f, 1), lambda f: juice.lines(f, 1, angle=180), lambda f: juice.smear(f, 0, 2, [[0.2, 0.3], [0.5, 0.1], [0.8, 0.5]]),
    lambda f: juice.particles(f, 4, 1.5, 24, 1), lambda f: juice.particles(f, 6, 1.5, 24, 1, kind="dust")])
def test_every_effect_shows_and_comes_out_the_same_twice(draw):
    f = np.full((180, 320, 3), 60, np.uint8)
    a = draw(f)
    assert a.shape == f.shape and (np.abs(a.astype(int) - 60).max(2) > 20).sum() > 30
    assert (a == draw(f)).all() and (f == 60).all()


def test_lines_stay_off_the_figure_and_embers_fall():
    f = np.zeros((180, 320, 3), np.uint8)
    assert juice.lines(f, 1, clear=0.3)[70:110, 130:190].max() == 0

    def middle(age):
        y = np.nonzero(juice.particles(f, age, 3, 24, 1, at=(0.5, 0.2), count=60).max(2) > 60)[0]
        return y.mean()
    assert middle(30) > middle(10)


def test_a_faster_blow_shakes_more_and_the_approved_one_shakes_as_before():
    assert juice.shake(180, 0.43, 3)[0][0] == pytest.approx(strike.SHAKE[0][0])
    assert abs(juice.shake(0, 0.8, 3)[0][0]) > abs(juice.shake(0, 0.4, 3)[0][0])
    up = juice.shake(90, 0.43, 3)[0]
    assert up[1] == pytest.approx(-14) and abs(up[0]) < 3


def test_a_shake_straight_up_never_shows_an_edge():
    f = np.full((180, 320, 3), 200, np.uint8)
    f[60:120, 150:170] = 20
    out = strike.camera([f] * 8, 2, juice.shake(90, 1.5, 3))
    assert all(o[[0, -1]].min() > 150 for o in out) and (out[2] != out[1]).any()


def test_flashes_are_counted_in_pairs_within_a_second():
    dark, bright = np.zeros((54, 96, 3), np.uint8), np.full((54, 96, 3), 255, np.uint8)
    assert timing.flashes([dark, bright, dark] + [dark] * 20, 24) == 1
    assert timing.flashes([dark, dark, bright, bright] * 6, 24) > 3
    assert timing.flashes([dark, bright] + [bright] * 30 + [dark, bright, dark], 24) <= 2
    small = dark.copy()
    small[:10, :10] = 255
    assert timing.flashes([dark, small] * 10, 24) == 0


def test_colours_finds_a_small_emblem_and_a_missing_colour(tmp_path):
    a = np.full((200, 200, 3), (30, 30, 60), np.uint8)
    a[90:110, 90:110] = (250, 210, 40)
    Image.fromarray(a).save(tmp_path / "p.png")
    found, shares = scene.colours(tmp_path / "p.png", 4, ["#1E1E3C", "#FAD228", "#C02020"])
    assert {h for h, _ in found} == {"#1E1E3C", "#FAD228"}
    assert shares["#1E1E3C"] > 0.9 and 0 < shares["#FAD228"] < 0.05 and shares["#C02020"] == 0


# ---------------------------------------------------------------- the whole thing
def _run(*args):
    comfy.main(["scene", *map(str, args)])


def _takes(home, made=()):
    (home / "takes").mkdir()
    for n, count in (("03a", 17), ("03b", 9), ("03c", 33)):
        frames = []
        for i in range(count):
            f = _picture()
            f[60:120, 20 + 5 * i:60 + 5 * i] = (200, 40, 40)
            frames.append(f)
        comfy.write_frames(str(home / "takes" / f"{n}.mp4"), frames, 16, made_with=made)


def test_cut_makes_the_film_with_its_music(home, monkeypatch, capsys):
    av = pytest.importorskip("av")
    from lart_art import provenance
    monkeypatch.setattr(comfy, "CONFIG", {})
    _takes(home, ["wan2.2_i2v_high_noise.safetensors"])
    _wav(home / "track.wav", drums(160, 0.0))
    put(home, guide_shot(), "01-a")
    put(home, guide_shot(), "02-b")
    _run("lock", home, "--said", "ok")
    _run("beats", home, home / "track.wav")
    _run("check", home)
    assert "PASS 02-b" in capsys.readouterr().out
    _run("cut", home)
    film = home / "out" / "film.mp4"
    with av.open(str(film)) as c:
        assert sum(1 for _ in c.decode(video=0)) == 144
        assert c.streams.video[0].average_rate == 24
        sound = c.streams.audio[0]
        assert abs(float(sound.duration * sound.time_base) - 6) < 0.1
    assert provenance.read(film) == ["wan2.2_i2v_high_noise.safetensors"]
    hit = comfy.read_frames(str(film))[18]
    assert ((hit < 60) | (hit > 200)).all(2).mean() > 0.9         # the impact frame is on its frame
    assert (home / "out" / "01-a_keys.jpg").is_file()


def test_a_failing_plan_is_neither_prompted_nor_cut(home, monkeypatch, capsys):
    monkeypatch.setattr(comfy, "CONFIG", {})
    scene.lock(home, "ok")
    put(home, {**guide_shot(), "beat": "An epic and fluid sword fight breaks out"})
    for args in (("check", home), ("prompt", home, "01-cut"), ("cut", home)):
        with pytest.raises(SystemExit) as e:
            _run(*args)
        assert e.value.code not in (0, None)
    assert not (home / "out" / "01-cut.mp4").exists()
    with pytest.raises(SystemExit) as e:
        _run("vet", "make an epic, fluid sword fight")
    assert e.value.code == 1 and "no single move" in capsys.readouterr().out


def test_a_commercial_scene_refuses_a_clip_from_a_restricted_model(home, monkeypatch):
    pytest.importorskip("av")
    monkeypatch.setattr(comfy, "CONFIG", {})
    manifest = comfy.load_manifest()
    name = next(Path(m["dest"]).name for m in manifest["models"] if m["id"] == "noobai")
    _takes(home, [name])
    (home / "style.md").write_text(STYLE + "## Frame\n- commercial: yes\n", encoding="utf-8")
    scene.lock(home, "ok")
    put(home, guide_shot())
    with pytest.raises(SystemExit) as e:
        _run("cut", home)
    assert e.value.code == 5 and not (home / "out" / "01-cut.mp4").exists()

"""strike-cut: the parts get their times, the stab is fast and ends on full reach, and bad input stops cleanly."""
import pathlib

import numpy as np
import pytest
from PIL import Image

import comfy
from lart_art import provenance, strike


def test_the_plan_pulls_back_waits_and_stabs_fast():
    rows = strike.plan((20, 29), (0, 16), (0, 24), None, 24)
    by = {n: [i for p, _, i in rows if p == n] for n in ("stance", "pull", "hold", "stab", "reach", "recover")}
    assert by["stance"] == [20] * 16
    assert by["pull"][-1] == 29 and len(by["pull"]) == 8
    assert by["hold"] == [0] * 8
    assert len(by["stab"]) == 3 and by["stab"][-1] == 16
    steps = np.diff([0, *by["stab"]])
    assert (np.diff(steps) > 0).all()  # it speeds up towards the hit
    assert by["reach"][0] == 0 and by["reach"][-1] == 24 and len(by["reach"]) == 14
    assert by["recover"][9] == 0 and by["recover"][-1] == 20 and len(by["recover"]) == 20


def test_a_part_can_play_backwards_and_reach_can_freeze():
    rows = strike.plan((0, 4), (16, 0), None, (9, 5), 24)
    assert [i for p, _, i in rows if p == "stab"][-1] == 0
    assert {(s, i) for p, s, i in rows if p == "reach"} == {("stab", 0)}
    assert [i for p, _, i in rows if p == "recover"] == [9, 8, 7, 6, 5]


def test_a_windows_path_keeps_its_drive():
    assert strike.part(r"E:\art\take.mp4:20-29", "--pull") == (r"E:\art\take.mp4", 20, 29)


@pytest.mark.parametrize("bad", ["take.mp4", "take.mp4:5", "take.mp4:a-b", ":1-2"])
def test_a_bad_part_is_refused(bad):
    with pytest.raises(strike.StrikeError):
        strike.part(bad, "--pull")


def test_the_key_frames_hold_every_stab_frame_and_both_sides_of_each_join():
    rows = strike.plan((0, 9), (0, 16), (0, 24), None, 24)
    shown = strike.key_frames(rows)
    assert {0, len(rows) - 1} <= set(shown)
    assert {i for i, r in enumerate(rows) if r[0] == "stab"} <= set(shown)
    for i in range(1, len(rows)):
        if rows[i][1] != rows[i - 1][1]:
            assert {i - 1, i} <= set(shown)


def test_the_camera_shakes_only_from_the_hit_and_never_shows_an_edge():
    f = np.full((180, 320, 3), 200, np.uint8)
    f[60:120, 150:170] = 20
    out = strike.camera([f] * 12, 6)
    assert all(o.shape == f.shape and o[[0, -1]].min() > 150 and o[:, [0, -1]].min() > 150 for o in out)
    assert all((o == out[0]).all() for o in out[:6])
    assert (out[6] != out[5]).any() and (out[7] != out[6]).any()


def clip(path, n, start, w=320, video=False):
    """A bright bar that moves 10 px a frame, so a frame's number can be read back from the picture."""
    frames = []
    for i in range(n):
        f = np.full((180, w, 3), 40, np.uint8)
        f[60:120, start + i * 10:start + i * 10 + 20] = 230
        frames.append(f)
    if video:
        comfy.write_frames(str(path), frames, 16, made_with=["wan.safetensors"])
        return
    path = pathlib.Path(path)  # a folder of frames, which needs no PyAV (CI has none)
    path.mkdir()
    for i, f in enumerate(frames):
        Image.fromarray(f).save(path / f"{i:03}.png")


def where(f):
    return int(round(np.flatnonzero(f[90, :, 0] > 135)[0] / 10))


@pytest.mark.parametrize("video", [False, True])
def test_the_command_cuts_the_clip_and_keeps_the_licence_record(monkeypatch, tmp_path, capsys, video):
    monkeypatch.setattr(comfy, "init", lambda *a, **k: None)
    shown = []
    if video:
        pytest.importorskip("av")
    else:
        monkeypatch.setattr(comfy, "write_frames", lambda path, frames, *a, **k: shown.extend(frames))
    clip(tmp_path / "sketch.mp4", 10, 0, video=video)
    clip(tmp_path / "stab.mp4", 17, 100, video=video)
    out = tmp_path / "strike.mp4"
    comfy.main(["strike-cut", "--pull", f"{tmp_path / 'sketch.mp4'}:0-9", "--stab", f"{tmp_path / 'stab.mp4'}:0-16",
                "--still-camera", "--out", str(out)])
    got = [where(f) for f in shown or comfy.read_frames(str(out))]
    assert got[:8] == [0] * 8 and got[15] == 9
    assert got[16:24] == [10] * 8                      # held drawn back
    assert got[26] == 26 and got[27:41] == [26] * 14  # full reach on the third stab frame
    assert got[50] == 10 and got[-1] == 0             # back by the stab, then the pull
    if video:
        assert list(provenance.read(str(out))) == ["wan.safetensors"]
    said = capsys.readouterr().out
    assert "stab 3" in said and "frozen" in said and "join at frame 16 (pull to hold)" in said
    assert Image.open(tmp_path / "strike_strike.jpg").width == 4 * 480


@pytest.mark.parametrize("change, says", [
    (["--pull", "sketch.mp4:0-10"], "frames 0 to 9"), (["--stab", "stab.mp4:4-4"], "two different frames"),
    (["--reach", "wide.mp4:0-3"], "differ in size"), (["--hold-for", "0"], "above 0"),
    (["--out", "stab.mp4"], "one of the clips"), (["--pull", "none.mp4:0-3"], "not found")])
def test_bad_input_stops_before_anything_is_written(monkeypatch, tmp_path, change, says):
    monkeypatch.setattr(comfy, "init", lambda *a, **k: None)
    monkeypatch.chdir(tmp_path)
    clip("sketch.mp4", 10, 0)
    clip("stab.mp4", 17, 100)
    clip("wide.mp4", 4, 0, w=400)
    before = sorted(p.name for p in tmp_path.iterdir())
    with pytest.raises(SystemExit) as e:
        comfy.main(["strike-cut", "--pull", "sketch.mp4:0-9", "--stab", "stab.mp4:0-16", "--out", "s.mp4", *change])
    assert says in str(e.value)
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_a_slow_stab_is_named(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(comfy, "init", lambda *a, **k: None)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(comfy, "write_frames", lambda *a, **k: None)
    clip("stab.mp4", 17, 100)
    comfy.main(["strike-cut", "--pull", "stab.mp4:3-0", "--stab", "stab.mp4:0-16", "--stab-for", "0.6", "--out", "s.mp4"])
    assert "looks like a slide" in capsys.readouterr().out

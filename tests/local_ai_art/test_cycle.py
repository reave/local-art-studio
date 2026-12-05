import argparse
import importlib.util
import json

import numpy as np
import pytest
from PIL import Image

import comfy
from lart_art import cycle, metrics

from clips import GREEN, H, W, make_clip, make_front_clip, put  # noqa: F401


@pytest.fixture(scope="module")
def clip():
    return make_clip()


def split(strip, cell_w):
    return [strip[:, i * cell_w:(i + 1) * cell_w] for i in range(strip.shape[1] // cell_w)]


# ------------------------------------------------------------ find_period
def test_find_period_24(clip):
    keyed = cycle.key_frames(clip)
    assert cycle.find_period(keyed) == 24


def test_period_doubled_when_short():
    strip, info = cycle.cut_cycle(make_clip(period=10), cells=8, height=64)
    assert info["period"] == 20  # one step found: a cycle is two steps
    assert strip.shape[1] == 8 * info["cell_w"]


def test_no_period_raises():
    rng = np.random.default_rng(3)
    noise = [rng.integers(0, 256, (H, W, 3), dtype=np.uint8) for _ in range(81)]
    with pytest.raises(cycle.CycleError, match="period"):
        cycle.cut_cycle(noise, cells=8, height=64)


def test_a_clip_with_no_figure_or_too_short_raises_cycle_error():
    green = [np.full((H, W, 3), GREEN, np.uint8)] * 40
    with pytest.raises(cycle.CycleError, match="figure"):
        cycle.cut_cycle(green)
    with pytest.raises(cycle.CycleError, match="frames"):
        cycle.cut_cycle(make_clip(n=12), cells=8, height=64)  # shorter than any cycle


# ------------------------------------------------------------ cut_cycle
def test_cut_cycle_cells_and_baseline(clip):
    strip, info = cycle.cut_cycle(clip, cells=16, height=96)
    cw = info["cell_w"]
    cells = split(strip, cw)
    assert strip.dtype == np.uint8 and strip.shape == (96, 16 * cw, 4) and len(cells) == 16
    assert metrics.feet_baseline_spread(cells) <= 2
    assert info["cells"] == 16 and info["cell_h"] == 96 and info["period"] == 24
    assert info["baseline_y"] == 95 and info["torso_x"] == pytest.approx(cw / 2)
    # the torso is on the centre column in every cell, nothing touches the cell edges
    for c in cells:
        cols = np.where(c[..., 3].max(0) > 128)[0]
        assert cols.min() > 0 and cols.max() < cw - 1
        body = np.where(c[: int(96 * 0.55), :, 3].max(0) > 128)[0]
        assert abs((body.min() + body.max()) / 2 - cw / 2) <= 2
    assert (strip[strip[..., 3] == 0][:, :3] == 0).all()
    assert set(info["metrics"]) >= {"pop", "spike", "seam", "jitter", "feet_spread", "size_consistency"}


def test_size_consistency(clip):
    strip, info = cycle.cut_cycle(clip, cells=16, height=96)
    cells = split(strip, info["cell_w"])
    assert metrics.size_consistency(cells) > 0.95
    assert info["metrics"]["size_consistency"] > 0.95


def test_cut_cycle_pins_a_drifting_figure():
    """The whole figure drifts sideways over the clip; torso centring cancels it out."""
    frames = []
    for t, f in enumerate(make_clip()):
        frames.append(np.roll(f, round(20 * np.sin(2 * np.pi * t / 81)), axis=1))
    strip, info = cycle.cut_cycle(frames, cells=8, height=64)
    cells = split(strip, info["cell_w"])
    centres = [np.where(c[:36, :, 3].max(0) > 128)[0].mean() for c in cells]
    assert max(centres) - min(centres) <= 2


def test_clipped_figure_warns_or_raises():
    with pytest.raises(cycle.CycleError, match="edge"):
        cycle.cut_cycle(make_clip(dx=-50), cells=8, height=64)  # leg swing runs off the left edge
    with pytest.raises(cycle.CycleError, match="edge"):
        cycle.cut_cycle(make_clip(h=150, soles=150), cells=8, height=64)  # soles on the bottom row


def test_append_stand_adds_one_cell(clip):
    strip, info = cycle.cut_cycle(clip, cells=8, height=96)
    stand = make_clip(n=5, period=1000, soles=150)  # legs together-ish, at rest
    out = cycle.append_stand(strip, 8, stand)
    cw = info["cell_w"]
    assert out.shape == (96, 9 * cw, 4)
    assert (out[:, :8 * cw] == strip).all()
    last = out[:, 8 * cw:]
    ys = np.where(last[..., 3].max(1) > 128)[0]
    ref = np.where(strip[:, :cw, 3].max(1) > 128)[0]
    assert abs(ys.max() - ref.max()) <= 1 and abs((ys.max() - ys.min()) - (ref.max() - ref.min())) <= 2
    with pytest.raises(cycle.CycleError, match="cells"):
        cycle.append_stand(strip, 7, stand)  # not a whole number of cells


# ------------------------------------------------------------ loop_repick
needs_cv2 = pytest.mark.skipif(importlib.util.find_spec("cv2") is None,
                                reason="loop-repick needs opencv-python-headless")


def ratio_of(strip, cw):
    return metrics.worst_ratio(metrics.smoothness(split(strip, cw)))


@needs_cv2
def test_loop_repick_smoother_than_naive(clip):
    naive, ninfo = cycle.cut_cycle(clip, cells=16, height=96)
    strip, info = cycle.loop_repick(clip, cells=16, periods=(23, 25), height=96)
    cw = info["cell_w"]
    assert strip.shape == (96, 16 * cw, 4)
    assert ratio_of(strip, cw) <= ratio_of(naive, ninfo["cell_w"]) + 1e-9
    assert 23 <= info["period"] <= 25
    assert metrics.feet_baseline_spread(split(strip, cw)) <= 2
    assert set(info["metrics"]) >= {"pop", "spike", "seam", "jitter"}


@needs_cv2
def test_loop_repick_keeps_the_like_strip_geometry(clip):
    like_strip, like_info = cycle.cut_cycle(clip, cells=8, height=64)
    like = cycle.like_geometry(like_strip, 8, like_info)
    strip, info = cycle.loop_repick(clip, cells=8, periods=(22, 26), like=like)
    assert strip.shape == like_strip.shape
    assert info["cell_w"] == like_info["cell_w"] and info["baseline_y"] == like_info["baseline_y"]


def test_loop_repick_without_cv2_exits_6(clip, monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "cv2", None)
    with pytest.raises(SystemExit) as e:
        cycle.loop_repick(clip, cells=8, periods=(22, 26))
    assert e.value.code == 6


# ------------------------------------------------------------ CLI
def ns(**kw):
    base = dict(clip="clip.mp4", out=None, cells=8, height=64, min_cycle=20, skip=6, stand_clip=None,
                like=None, periods="22:26")
    base.update(kw)
    return argparse.Namespace(**base)


@pytest.fixture()
def frames_from(monkeypatch, tmp_path):
    """read_frames patched: any path ending .mp4 gives the clip registered under its file name."""
    clips = {}
    monkeypatch.setattr(comfy, "read_frames", lambda p: clips[str(p).replace("\\", "/").rsplit("/", 1)[-1]])
    for name in ("walk.mp4", "stand.mp4"):
        (tmp_path / name).write_bytes(b"x")
    return clips


def test_cut_cycle_cli_writes_strip_and_map(frames_from, tmp_path, capsys):
    frames_from["walk.mp4"] = make_clip()
    frames_from["stand.mp4"] = make_clip(n=4, period=1000)
    out = tmp_path / "out" / "STRIP.png"
    comfy.cmd_cut_cycle(ns(clip=str(tmp_path / "walk.mp4"), out=str(out), stand_clip=str(tmp_path / "stand.mp4")))
    meta = json.loads((tmp_path / "out" / "STRIP.map.json").read_text(encoding="utf-8"))
    img = Image.open(out)
    assert img.mode == "RGBA"
    assert img.width == (meta["cells"] + 1) * meta["cell_w"] and img.height == meta["cell_h"] == 64
    assert meta["cells"] == 8 and meta["stand_cell"] == 8 and meta["period"] == 24
    assert {"baseline_y", "torso_x", "start", "metrics", "source", "generation"} <= set(meta)
    assert meta["source"].endswith("walk.mp4") and meta["generation"]["tool"] == "cut-cycle"
    assert capsys.readouterr().out.strip().splitlines()[-1] == f"output {out}"


def test_cut_cycle_cli_failures_are_clean_exits_with_no_files(frames_from, tmp_path):
    frames_from["walk.mp4"] = [np.random.default_rng(1).integers(0, 256, (H, W, 3), dtype=np.uint8)] * 3
    clip = str(tmp_path / "walk.mp4")
    out = tmp_path / "STRIP.png"
    with pytest.raises(SystemExit, match="frames"):
        comfy.cmd_cut_cycle(ns(clip=clip, out=str(out)))
    frames_from["walk.mp4"] = make_clip(dx=-50)
    with pytest.raises(SystemExit, match="edge"):
        comfy.cmd_cut_cycle(ns(clip=clip, out=str(out)))
    assert not out.exists() and not (tmp_path / "STRIP.map.json").exists()


@pytest.mark.parametrize("kind", ["dir", "noext", "jpg"])
@pytest.mark.parametrize("cmd", ["cmd_cut_cycle", "cmd_loop_repick"])
def test_bad_out_fails_before_reading_the_clip(monkeypatch, tmp_path, cmd, kind):
    def boom(p):
        raise AssertionError("the clip was read")
    monkeypatch.setattr(comfy, "read_frames", boom)
    (tmp_path / "walk.mp4").write_bytes(b"x")
    folder = tmp_path / "folder"
    folder.mkdir()
    out = {"dir": str(folder), "noext": str(tmp_path / "strip"), "jpg": str(tmp_path / "strip.jpg")}[kind]
    with pytest.raises(SystemExit, match="--out"):
        getattr(comfy, cmd)(ns(clip=str(tmp_path / "walk.mp4"), out=out, like=str(tmp_path / "walk.mp4")))
    assert not list(folder.iterdir())


def test_missing_inputs_exit_cleanly(frames_from, tmp_path):
    with pytest.raises(SystemExit, match="not found"):
        comfy.cmd_cut_cycle(ns(clip=str(tmp_path / "nope.mp4"), out=str(tmp_path / "s.png")))
    (tmp_path / "walk.mp4").write_bytes(b"x")
    with pytest.raises(SystemExit, match="not found"):
        comfy.cmd_cut_cycle(ns(clip=str(tmp_path / "walk.mp4"), out=str(tmp_path / "s.png"),
                               stand_clip=str(tmp_path / "gone.mp4")))


def test_read_frames_accepts_a_folder_of_pngs(tmp_path):
    d = tmp_path / "frames"
    d.mkdir()
    for i, f in enumerate(make_clip(n=3)):
        Image.fromarray(f).save(d / f"{i:03d}.png")
    got = comfy.read_frames(str(d))
    assert len(got) == 3 and got[0].shape == (H, W, 3) and got[0].dtype == np.uint8
    (tmp_path / "empty").mkdir()
    with pytest.raises(ValueError, match="no image"):
        comfy.read_frames(str(tmp_path / "empty"))


@needs_cv2
def test_loop_repick_cli(frames_from, tmp_path, capsys):
    frames_from["walk.mp4"] = make_clip()
    like_strip, like_info = cycle.cut_cycle(frames_from["walk.mp4"], cells=8, height=64)
    like = tmp_path / "like.png"
    Image.fromarray(like_strip).save(like)
    (tmp_path / "like.map.json").write_text(json.dumps(like_info), encoding="utf-8")
    out = tmp_path / "new" / "STRIP.png"
    comfy.cmd_loop_repick(ns(clip=str(tmp_path / "walk.mp4"), like=str(like), out=str(out)))
    meta = json.loads((tmp_path / "new" / "STRIP.map.json").read_text(encoding="utf-8"))
    assert Image.open(out).size == like_strip.shape[1::-1]
    assert meta["generation"]["tool"] == "loop-repick" and 22 <= meta["period"] <= 26
    assert meta["cell_w"] == like_info["cell_w"] and meta["source"].endswith("walk.mp4")
    assert capsys.readouterr().out.strip().splitlines()[-1] == f"output {out}"


@needs_cv2
def test_loop_repick_cli_bad_periods_and_like(frames_from, tmp_path):
    frames_from["walk.mp4"] = make_clip()
    clip, out = str(tmp_path / "walk.mp4"), str(tmp_path / "s.png")
    with pytest.raises(SystemExit, match="--periods"):
        comfy.cmd_loop_repick(ns(clip=clip, out=out, like=clip, periods="40:14"))
    with pytest.raises(SystemExit, match="--like"):
        comfy.cmd_loop_repick(ns(clip=clip, out=out, like=str(tmp_path / "missing.png")))


# ------------------------------------------------------------ fix round 1
def test_a_static_figure_has_no_period():
    still = [make_clip(n=1, period=1000)[0]] * 81
    with pytest.raises(cycle.CycleError, match="period"):
        cycle.cut_cycle(still, cells=8, height=64)


def test_a_drifting_stride_is_still_accepted():
    """A gait whose pace drifts about 20% over the clip is still a walk: the no-period rule must not reject it."""
    n, frames = 81, []
    for t in range(n):
        f = make_clip(n=1, period=1000)[0]
        phase = 2 * np.pi * (t + 0.2 * t * t / n) / 24
        s = np.sin(phase)
        f[:] = GREEN
        put(f, 40, 118, W // 2 - 14, W // 2 + 14, (120, 120, 130))
        put(f, 110, 150, W // 2 - 6 + round(8 * s) - 5, W // 2 - 6 + round(8 * s) + 5, (90, 90, 100))
        put(f, 110, 150, W // 2 + 6 - round(6 * s) - 3, W // 2 + 6 - round(6 * s) + 3, (150, 150, 160))
        frames.append(f)
    strip, info = cycle.cut_cycle(frames, cells=8, height=64)
    assert 8 <= info["period"] <= 40


@needs_cv2
def test_loop_repick_rejects_a_clipped_figure(clip):
    with pytest.raises(cycle.CycleError, match="edge"):
        cycle.loop_repick(make_clip(dx=-50), cells=8, periods=(23, 25), height=64)


# ------------------------------------------------------------ fix round 2: the stride is a dip
def lag_curve(frames, skip=6):
    st = cycle._alpha_stack(cycle._Aligned(cycle.key_frames(frames)))
    n = len(st)
    return {p: float(np.abs(st[skip:n - p] - st[skip + p:]).mean()) for p in range(8, (n - skip) // 2 + 1)}


def test_a_front_view_stride_is_found_as_a_dip():
    """The live-check failure: a fluttering cape keeps short lags low (lag 8 is under the typical mismatch) and the
    stride at 30 is only a moderate dip (well above 0.6 of typical). The period is the dip, not lag 8."""
    frames = make_front_clip(period=30)
    m = lag_curve(frames)
    typical = float(np.median(list(m.values())))
    assert m[8] < typical and min(m.values()) > 0.7 * typical  # the shape that broke the old search
    assert abs(cycle.find_period(cycle.key_frames(frames)) - 30) <= 1
    strip, info = cycle.cut_cycle(frames, cells=8, height=64)
    assert abs(info["period"] - 30) <= 1


def test_flutter_without_a_stride_has_no_period():
    with pytest.raises(cycle.CycleError, match="period"):
        cycle.cut_cycle(make_front_clip(period=None), cells=8, height=64)


def test_a_static_figure_with_pixel_flicker_has_no_period():
    """Compression-like noise on a still figure flickers the key's edge: tiny mismatches, not a stride."""
    base = make_clip(n=1, period=1000)[0].astype(int)
    rng = np.random.default_rng(0)
    still = [np.clip(base + rng.normal(0, 15, base.shape).round().astype(int), 0, 255).astype(np.uint8)
             for _ in range(81)]
    with pytest.raises(cycle.CycleError, match="period"):
        cycle.cut_cycle(still, cells=8, height=64)


_REAL = {"front": (("walk", "video_00049_.mp4"), (29, 31)),
         "side": (("walk_side", "video_00050_.mp4"), (23, 23))}


@pytest.mark.parametrize("view", sorted(_REAL))
def test_real_live_check_clips(view):
    """The two clips from the plan 2 live check (not in the repo): set LART_LIVE_CHECK to the live-check folder
    (<stack>/live-check-plan2) and run with a Python that has PyAV."""
    import os
    parts, (lo, hi) = _REAL[view]
    path = os.path.join(os.environ.get("LART_LIVE_CHECK", ""), *parts)
    if not os.environ.get("LART_LIVE_CHECK") or not os.path.isfile(path) or importlib.util.find_spec("av") is None:
        pytest.skip("LART_LIVE_CHECK unset, live-check clip missing, or PyAV not installed")
    strip, info = cycle.cut_cycle(comfy.read_frames(path), cells=16, height=200)
    assert lo <= info["period"] <= hi


# ------------------------------------------------------------ final review: the period search, pinned down
def curve(knots, end):
    """A hand-made lag curve {lag: mismatch} for lags 1..end, straight lines between the (lag, value) knots."""
    xs, ys = zip(*knots)
    return {p: float(np.interp(p, xs, ys)) for p in range(1, end + 1)}


def test_dips_ignores_a_ripple_on_the_rising_flank():
    m = curve([(1, 0.02), (45, 0.20)], 45)
    m[15] = m[14] - 0.0005  # a local minimum, but its shoulder is barely above its bottom
    assert cycle._dips(m, 8, 37) == {}


def test_dips_a_plateau_is_not_a_dip_and_a_flat_floor_counts_once():
    assert cycle._dips(curve([(1, 0.02), (20, 0.15), (45, 0.15)], 45), 8, 37) == {}
    m = curve([(1, 0.02), (12, 0.20), (24, 0.12), (26, 0.12), (36, 0.20), (45, 0.20)], 45)
    d = cycle._dips(m, 8, 37)
    assert list(d) == [24] and d[24] == pytest.approx(0.20)


def test_dips_a_dip_at_top_needs_its_right_shoulder():
    knots = [(1, 0.02), (20, 0.20), (30, 0.10), (34, 0.20)]
    assert cycle._dips(curve(knots, 34), 8, 30) == {30: pytest.approx(0.20)}
    assert cycle._dips(curve(knots, 30), 8, 30) == {}  # the curve ends falling: no right shoulder, no dip


def test_dips_reports_a_fundamental_and_its_double_and_the_fundamental_wins():
    def two(deep):
        return curve([(1, 0.02), (8, 0.20), (12, 0.10), (18, 0.20), (24, deep), (30, 0.20), (45, 0.20)], 45)
    d = cycle._dips(two(0.095), 8, 37)
    assert set(d) == {12, 24}
    assert cycle._choose(two(0.095), 8, 37, 0.92)[0] == 12  # the double is not clearly deeper: the stride is 12
    assert cycle._choose(two(0.05), 8, 37, 0.92)[0] == 24  # the double is far deeper: 12 was a false dip


def test_floor_tie_break_stays_within_3_percent_of_the_period():
    for p, reach in ((30, 1), (50, 2), (12, 1)):
        m = curve([(1, 0.02), (p - 8, 0.20), (p, 0.10), (p + 8, 0.20), (p + 20, 0.20)], p + 20)
        for q in range(p - 6, p + 7):  # a wide, nearly flat floor: every lag is within _FLOOR of the bottom
            m[q] = 0.10 + 0.0005 * abs(q - p)
        assert cycle._floor(m, p, 0.20, 8, p + 15) == (p - reach, p + reach)


def test_cut_cycle_records_the_dip_prominence(clip):
    _, info = cycle.cut_cycle(clip, cells=8, height=64)
    assert 0.16 < info["prominence"] <= 1


def test_cut_cycle_cli_prints_the_prominence_and_warns_on_a_weak_stride(tmp_path, capsys):
    strip, info = cycle.cut_cycle(make_clip(), cells=8, height=64)
    out = tmp_path / "s.png"
    comfy._write_strip(str(out), strip, info, "walk.mp4", "cut-cycle", {})
    text = capsys.readouterr().out
    assert f"prominence {info['prominence']:.3f}" in text.splitlines()[0] and "WARNING" not in text
    assert json.loads((tmp_path / "s.map.json").read_text(encoding="utf-8"))["prominence"] == info["prominence"]
    comfy._write_strip(str(out), strip, dict(info, prominence=0.12), "walk.mp4", "cut-cycle", {})
    text = capsys.readouterr().out
    assert "WARNING: weak stride (prominence 0.120 < 0.16): check the strip by eye" in text


# Measured on 2026-11-28 with the 3% floor rule, seeds 0-19 per stride: (clips whose period is found within one
# frame, clips found two frames off). Every miss is a reject whose whole mismatch curve stays under _MOTION (the
# stride is too small next to the cape); the one two-off is seed 12 at 30 (a flat floor 30..34 whose bottom is 33,
# so the period comes out 32). Before the 3% rule, 34 seed 3 came out 37. Tuning that loses one fails here.
_DETECTED = {22: (15, 0), 26: (17, 0), 30: (16, 1), 34: (18, 0)}


@pytest.mark.parametrize("period", sorted(_DETECTED))
def test_front_view_stride_detection_rate(period):
    found, off = 0, []
    for seed in range(20):
        try:
            got = cycle.cut_cycle(make_front_clip(period=period, seed=seed), cells=8, height=64)[1]["period"]
        except cycle.CycleError:
            continue
        if abs(got - period) <= 1:
            found += 1
        else:
            off.append((seed, got))
    want_found, max_off = _DETECTED[period]
    assert all(abs(got - period) <= 2 for _, got in off), f"periods off by more than 2 (seed, got): {off}"
    assert len(off) <= max_off, f"periods two frames off (seed, got): {off}"
    assert found >= want_found

def test_front_view_flutter_without_a_stride_false_accept_ceiling():
    """40 clips of cape flutter with no stride: measured 2 accepted (seeds 31 and 39, both weak dips under the
    0.16 warning line)."""
    accepted = []
    for seed in range(40):
        try:
            info = cycle.cut_cycle(make_front_clip(period=None, seed=seed), cells=8, height=64)[1]
        except cycle.CycleError:
            continue
        accepted.append((seed, info["period"], info["prominence"]))
    assert len(accepted) <= 2, accepted
    assert all(prom < 0.16 for _, _, prom in accepted), accepted  # each would print the weak-stride warning

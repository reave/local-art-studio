"""layer-start and layer-shot: the set never changes, the edges stay clean, and the licence record survives."""
import numpy as np
import pytest
from PIL import Image

import comfy
from lart_art import layers, provenance

H, W = 96, 160


def clip_frames(n=5, body=(90, 90, 130)):
    """A soft-edged figure, grey-blue by default, that slides over flat green."""
    yy, xx = np.mgrid[:H, :W]
    out = []
    for i in range(n):
        a = np.clip((26 - np.hypot(xx - 60 - 4 * i, yy - 50)) / 2 + 0.5, 0, 1)[..., None]
        out.append((np.array(body) * a + np.array([0, 255, 0]) * (1 - a)).round().astype(np.uint8))
    return out


def plate():
    return np.random.default_rng(1).integers(0, 255, (50, 90, 3), np.uint8)


def test_the_set_is_the_same_pixels_in_every_frame():
    out = list(layers.compose(clip_frames(), plate(), wrap=0))
    far = np.s_[:, 115:]
    assert all((f[far] == out[0][far]).all() for f in out)
    assert (out[0][50, 60] == [90, 90, 130]).all() and (out[4][50, 76] == [90, 90, 130]).all()


def test_no_green_or_purple_edge_over_a_grey_set():
    grey = np.full((H, W, 3), 110, np.uint8)
    f = next(layers.compose(clip_frames(1), grey)).astype(int)
    assert (f[..., 1] - np.maximum(f[..., 0], f[..., 2])).max() <= 2
    assert (np.minimum(f[..., 0], f[..., 2]) - f[..., 1]).max() <= 2


def test_thin_hair_stays_and_specks_go():
    f = clip_frames(1)[0]
    f[20:26, 84:130] = (90, 90, 130)       # a loose lock, 6 px thick
    f[70, 140] = (90, 90, 130)             # a compression speck
    f[48:50, 86:120] = (90, 170, 130)      # a 2 px strand touching the body, half green
    grey = np.full((H, W, 3), 110, np.uint8)
    out = next(layers.compose([f], grey, wrap=0)).astype(int)
    assert abs(out[23, 110] - [90, 90, 130]).max() <= 2 and (out[70, 140] == 110).all()
    strand = out[48, 95]
    assert strand[2] > 112 and strand[1] <= max(strand[0], strand[2])


def test_the_outline_is_soft_and_a_see_through_strand_takes_the_figures_hue():
    f = clip_frames(1)[0]
    f[48:50, 86:120] = (50, 165, 60)  # half green, with a dark strand's teal-olive cast
    a, colour = layers.key(f, np.array([0, 255, 0], np.float32))
    row = a[50, 80:92]
    assert ((row > 0.05) & (row < 0.95)).sum() >= 2 and a[48, 100] > 0.2
    c = colour[48, 100]
    assert c[2] > c[1] * 1.2 and abs(c[0] - c[1]) < 3  # the body's grey-blue, 90 90 130


def test_teal_and_olive_light_on_the_outline_is_removed_but_not_inside():
    f = clip_frames(1)[0]
    ys, xs = np.nonzero((f == (90, 90, 130)).all(axis=2))
    y, x0, x1 = 50, xs[ys == 50].min(), xs[ys == 50].max()
    f[y, x0:x0 + 2] = (60, 120, 120)
    f[y, x1 - 1:x1 + 1] = (120, 120, 60)
    mid = (x0 + x1) // 2
    f[y, mid] = (60, 120, 120)
    _, c = layers.key(f, np.array([0, 255, 0], np.float32))
    for x in (x0, x0 + 1, x1 - 1, x1):
        assert c[y, x, 1] <= (c[y, x, 0] + c[y, x, 2]) / 2 + 4.01
    assert tuple(c[y, mid].astype(int)) == (60, 120, 120)


@pytest.mark.parametrize("body", [(150, 90, 160), (240, 205, 120), (250, 215, 205), (120, 60, 90)])
def test_plum_blonde_and_skin_keep_their_colour_up_to_the_edge(body):
    a, c = layers.key(clip_frames(1, body)[0], np.array([0, 255, 0], np.float32))
    assert (a > 0.97).sum() > 1500
    assert abs(c[a > 0.5] - body).max() <= 6


def test_a_narrow_strip_keeps_its_own_colour():
    f = clip_frames(1)[0]
    f[70:73, 60:130] = (120, 40, 60)  # 3 px of dark red cloth: its middle row is the only solid part
    f[71, 100:110] = (60, 20, 90)
    _, c = layers.key(f, np.array([0, 255, 0], np.float32))
    assert abs(c[70, 95:115] - (120, 40, 60)).max() <= 3


def test_the_set_can_be_moved_and_enlarged():
    wide = np.zeros((40, 160, 3), np.uint8)
    wide[:, 80:] = 200
    assert layers.cover(wide, (40, 40), at=(0, 0.5)).max() == 0
    assert layers.cover(wide, (40, 40), at=(1, 0.5)).min() == 200
    assert layers.cover(wide, (160, 40), zoom=2, at=(1, 0))[:, 10:].min() == 200


def test_layer_start_warns_about_a_figure_cut_by_its_picture(tmp_path, capsys):
    fig = np.zeros((200, 100, 4), np.uint8)
    fig[:, 40:60] = (200, 40, 40, 255)
    Image.fromarray(fig).save(tmp_path / "f.png")
    comfy.cmd_layer_start(comfy.argparse.Namespace(image=str(tmp_path / "f.png"), out=str(tmp_path / "s.png"),
                                                   size="160x96", fill=0.9))
    assert "runs off the top of f.png" in capsys.readouterr().err


def test_the_green_may_be_off_and_noisy():
    rng = np.random.default_rng(3)
    f = np.where(clip_frames(1)[0] == [0, 255, 0], [30, 215, 45], clip_frames(1)[0]).astype(int)
    f = np.clip(f + rng.integers(-6, 7, f.shape), 0, 255).astype(np.uint8)
    out = next(layers.compose([f], np.full((H, W, 3), 110, np.uint8)))
    assert (out[:, 115:] == 110).all()


def test_a_clip_that_is_not_on_green_is_refused():
    with pytest.raises(layers.LayerError, match="green"):
        list(layers.compose([np.full((H, W, 3), 80, np.uint8)], plate()))


def test_start_picture_stands_on_the_bottom_edge_with_margin():
    fig = np.zeros((200, 100, 4), np.uint8)
    fig[20:180, 30:70] = (200, 40, 40, 255)
    out = layers.start_picture(fig, (W, H), 0.75)
    red = out[..., 0] > 128
    assert red[-1].any() and not red[:H // 4 - 1].any() and (out[0, 0] == [0, 255, 0]).all()
    with pytest.raises(layers.LayerError, match="cutout"):
        layers.start_picture(np.full((9, 9, 4), 255, np.uint8), (W, H))


def test_commands_end_to_end_keep_rate_and_licence_record(tmp_path, monkeypatch, capsys):
    pytest.importorskip("av")
    monkeypatch.setattr(comfy, "init", lambda: None)
    clip, pic, out = tmp_path / "c.mp4", tmp_path / "set.png", tmp_path / "s" / "shot.mp4"
    comfy.write_frames(str(clip), clip_frames(), 12, made_with=["noob.safetensors"])
    Image.fromarray(plate()).save(pic, **provenance.save_args(["z.safetensors"], "x.png"))
    comfy.main(["layer-shot", str(clip), "--set", str(pic), "--out", str(out)])
    assert f"output {out}" in capsys.readouterr().out
    assert provenance.read(out) == ["noob.safetensors", "z.safetensors"]
    import av
    with av.open(str(out)) as f:
        v = f.streams.video[0]
        assert (v.width, v.height, v.average_rate) == (W, H, 12)
        assert sum(1 for _ in f.decode(video=0)) == 5
    with pytest.raises(SystemExit, match="another name"):
        comfy.main(["layer-shot", str(clip), "--set", str(pic), "--out", str(clip)])


def test_a_polished_loop_keeps_its_model_record(tmp_path):
    """layer-shot reads the record from the clip, so a loop that dropped it would hide a restricted model."""
    src, dst = tmp_path / "raw.mp4", tmp_path / "loop.mp4"
    frames = clip_frames(5)
    comfy.write_frames(str(src), frames + frames[3::-1], 16, made_with=["wan.safetensors"])
    comfy.polish(str(src), str(dst), blend=2)
    assert list(provenance.read(str(dst))) == list(provenance.read(str(src))) != []

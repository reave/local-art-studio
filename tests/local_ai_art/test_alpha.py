import numpy as np
import pytest

from lart_art import alpha


def _disc(size=64, r=20, soft=3.0, colour=(220, 30, 30), matte=True):
    """Red disc on transparent black with a soft alpha edge. With matte=True the edge RGB is darkened by
    alpha (the dark rim that cut-outs usually carry)."""
    yy, xx = np.mgrid[:size, :size]
    d = np.hypot(yy - size / 2, xx - size / 2)
    a = np.clip((r - d) / soft + 0.5, 0, 1)
    rgb = np.empty((size, size, 3), np.float32)
    rgb[:] = colour
    if matte:
        rgb *= a[..., None]
    return np.dstack([rgb, a * 255]).round().astype(np.uint8)


def _luma(rgb):
    rgb = rgb.astype(np.float32)
    return 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]


def test_premultiply_roundtrip():
    rng = np.random.default_rng(1)
    rgba = rng.integers(0, 256, (16, 16, 4), dtype=np.uint8)
    rgba[0, 0, 3] = 0
    p = alpha.premultiply(rgba)
    assert p.dtype == np.float32 and p.shape == (16, 16, 4)
    assert np.all(p[rgba[..., 3] == 0, :3] == 0)
    back = alpha.unpremultiply(p)
    assert back.dtype == np.uint8
    opaque = rgba[..., 3] >= 128  # low alpha loses precision by nature
    assert np.abs(back[opaque].astype(int) - rgba[opaque].astype(int)).max() <= 1
    assert np.all(back[rgba[..., 3] == 0, :3] == 0)


def test_clean_edges_no_dark_rim():
    img = _disc()
    a = img[..., 3]
    ring = (a > 0) & (a < 250)
    interior = a == 255
    assert ring.any() and interior.any()
    assert _luma(img[..., :3])[ring].mean() < 0.9 * _luma(img[..., :3])[interior].mean()  # input has the rim
    out = alpha.clean_edges(img)
    assert np.array_equal(out[..., 3], a)
    assert _luma(out[..., :3])[ring].mean() >= 0.9 * _luma(out[..., :3])[interior].mean()
    assert np.all(out[a == 0, :3] == 0)


def test_unmix_flat_recovers_colour():
    tone = (14, 12, 30)
    colour = np.array([200, 80, 40], np.uint8)
    rgba = np.zeros((8, 8, 4), np.uint8)
    rgba[..., :3] = colour
    rgba[..., 3] = 128
    rgba[0, 0, 3] = 0
    flat = alpha.flatten_on(rgba, tone)
    assert flat.dtype == np.uint8 and flat.shape == (8, 8, 3)
    out = alpha.unmix_flat(flat, rgba[..., 3], tone)
    assert out.shape == (8, 8, 4)
    assert np.array_equal(out[..., 3], rgba[..., 3])
    assert np.abs(out[1:, 1:, :3].astype(int) - colour.astype(int)).max() <= 2
    # the clear pixel takes the nearest visible pixel's colour (and is then zeroed, as alpha is 0)
    assert np.all(out[0, 0, :3] == 0)


def test_unmix_flat_fills_nearly_clear_from_nearest_visible():
    tone = (14, 12, 30)
    rgba = np.zeros((8, 8, 4), np.uint8)
    rgba[4:, :, :3] = (90, 160, 220)
    rgba[4:, :, 3] = 255
    rgba[3, :, 3] = 6  # alpha 0.02 < 0.06: not visible
    flat = alpha.flatten_on(rgba, tone)
    out = alpha.unmix_flat(flat, rgba[..., 3], tone)
    assert np.all(out[3, :, :3] == (90, 160, 220))


def _green_scene():
    rgb = np.zeros((80, 80, 3), np.uint8)
    rgb[:] = (0, 255, 0)
    rgb[20:60, 25:55] = (128, 128, 128)
    rgb[20:60, 25] = (100, 190, 100)  # green-tinted edge column (spill)
    rgb[2:4, 2:4] = (130, 130, 130)  # stray speck, removed by the opening
    return rgb


def test_key_green_cuts_figure():
    out = alpha.key_green(_green_scene())
    assert out.dtype == np.uint8 and out.shape == (80, 80, 4)
    a = out[..., 3] / 255
    assert a[25:55, 30:50].min() > 0.95
    assert a[:12, :].max() < 0.05 and a[:, :15].max() < 0.05 and a[70:, :].max() < 0.05
    vis = out[..., 3] > 0
    assert np.all(out[vis, 1].astype(int) <= np.maximum(out[vis, 0], out[vis, 2]).astype(int) + 12)


def test_largest_blob():
    a = np.zeros((20, 20), np.float32)
    a[1:4, 1:4] = 1
    a[8:18, 8:18] = 1
    m = alpha.largest_blob(a)
    assert m.dtype == bool
    assert m[10, 10] and not m[2, 2]
    assert m.sum() == 100
    assert alpha.largest_blob((a * 255).astype(np.uint8), thresh=128).sum() == 100


def test_empty_alpha_raises():
    clear = np.zeros((16, 16, 4), np.uint8)
    with pytest.raises(alpha.AlphaError, match="opaque"):
        alpha.clean_edges(clear)
    with pytest.raises(alpha.AlphaError):
        alpha.largest_blob(np.zeros((16, 16), np.float32))
    with pytest.raises(alpha.AlphaError):
        alpha.key_green(np.full((16, 16, 3), (0, 255, 0), np.uint8))  # nothing but green screen
    with pytest.raises(alpha.AlphaError):
        alpha.unmix_flat(np.zeros((16, 16, 3), np.uint8), np.zeros((16, 16), np.uint8), (0, 0, 0))
    assert issubclass(alpha.AlphaError, ValueError)


@pytest.mark.parametrize("shape", [(1, 1), (2, 2), (1, 9), (2, 40)])
def test_tiny_image_raises(shape):
    h, w = shape
    with pytest.raises(alpha.AlphaError, match="3x3"):
        alpha.clean_edges(np.full((h, w, 4), 255, np.uint8))
    with pytest.raises(alpha.AlphaError, match="3x3"):
        alpha.key_green(np.zeros((h, w, 3), np.uint8))
    with pytest.raises(alpha.AlphaError, match="3x3"):
        alpha.premultiply(np.full((h, w, 4), 255, np.uint8))


def test_non_rgba_input_converted_or_raises():
    rgb = np.full((8, 8, 3), (10, 200, 30), np.uint8)
    out = alpha.clean_edges(rgb)  # RGB uint8 = fully opaque
    assert out.shape == (8, 8, 4) and np.all(out[..., 3] == 255)
    assert np.array_equal(out[..., :3], rgb)
    assert alpha.premultiply(rgb).shape == (8, 8, 4)
    for bad in (np.zeros((8, 8), np.uint8),
                np.zeros((8, 8, 3), np.float32),
                np.zeros((8, 8, 5), np.uint8),
                np.zeros((2, 8, 8, 4), np.uint8)):
        with pytest.raises(alpha.AlphaError, match="RGB|RGBA|uint8"):
            alpha.clean_edges(bad)
    with pytest.raises(alpha.AlphaError):
        alpha.key_green(np.zeros((8, 8, 4), np.uint8))

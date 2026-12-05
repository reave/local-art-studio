import numpy as np
import pytest

from lart_art import metrics


def _cell(x, h=40, w=60, top=5, bottom=35, width=12):
    c = np.zeros((h, w, 4), np.uint8)
    c[top:bottom, x:x + width] = (120, 120, 130, 255)
    return c


def _swing(n=16, amp=8):
    """A block swinging smoothly left and right: one clean loop."""
    return [_cell(24 + round(amp * np.sin(2 * np.pi * i / n))) for i in range(n)]


def test_step_series_includes_the_wrap():
    cells = _swing()
    steps = metrics.step_series(cells)
    assert len(steps) == len(cells)  # n steps for n cells: the last is cell n-1 -> cell 0
    assert all(s >= 0 for s in steps)
    same = metrics.step_series([_cell(10)] * 4)
    assert same == [0.0] * 4


def test_step_series_ignores_colour_under_clear_pixels():
    a = _cell(10)
    b = a.copy()
    b[a[..., 3] == 0, :3] = 200  # hidden colour in fully transparent pixels
    assert metrics.step_series([a, b, a])[0] == 0.0


def test_smoothness_of_a_clean_loop_is_inside_the_limits():
    s = metrics.smoothness(_swing())
    assert set(s) == {"pop", "spike", "seam", "jitter"}
    for k, limit in metrics.LIMITS.items():
        assert s[k] <= limit, (k, s)
    assert metrics.LIMITS == {"pop": 2.6, "spike": 2.0, "seam": 1.8, "jitter": 0.9}
    assert metrics.worst_ratio(s) <= 1.0


def test_metrics_flags_pop():
    cells = _swing()
    cells[5] = _cell(24 + 22)  # one displaced cell
    s = metrics.smoothness(cells)
    assert s["pop"] > metrics.LIMITS["pop"]
    assert s["spike"] > metrics.LIMITS["spike"]
    assert metrics.worst_ratio(s) > 1.0


def test_smoothness_needs_three_cells():
    with pytest.raises(ValueError, match="3"):
        metrics.smoothness(_swing(2))


def test_feet_baseline_spread_and_size_consistency():
    cells = [_cell(20, bottom=35), _cell(22, bottom=36), _cell(24, bottom=34)]
    assert metrics.feet_baseline_spread(cells) == 2
    assert metrics.feet_baseline_spread([_cell(5)] * 3) == 0
    tall = [_cell(20, top=5, bottom=35), _cell(20, top=5, bottom=35), _cell(20, top=15, bottom=35)]
    assert metrics.size_consistency(tall) == pytest.approx(20 / 30)
    assert metrics.size_consistency([_cell(20)] * 4) == 1.0


def test_empty_cell_is_an_error_not_nan():
    with pytest.raises(ValueError, match="cell 1"):
        metrics.feet_baseline_spread([_cell(5), np.zeros((40, 60, 4), np.uint8)])
    with pytest.raises(ValueError, match="cell 0"):
        metrics.size_consistency([np.zeros((40, 60, 4), np.uint8)])

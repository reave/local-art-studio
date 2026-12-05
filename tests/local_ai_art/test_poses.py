import numpy as np
import pytest
from scipy import ndimage

from lart_art import poses


def _joint_blobs(rgb):
    """Blobs of pixels in the exact full-strength joint colours (limbs are drawn at 60%, so they don't match)."""
    mask = np.zeros(rgb.shape[:2], bool)
    for c in poses.COLORS:
        mask |= (rgb == np.array(c, np.uint8)).all(-1)
    return ndimage.label(mask)[1]


def test_pose_sheet_has_four_skeletons():
    rgb = poses.turnaround_sheet((1536, 768))
    assert rgb.shape == (768, 1536, 3) and rgb.dtype == np.uint8
    q = 1536 // 4
    counts = [_joint_blobs(rgb[:, i * q:(i + 1) * q]) for i in range(4)]
    assert counts[0] == 18  # front: all 18 COCO joints
    assert all(c >= 10 for c in counts)  # side and back lose overlapped / hidden face joints, not the skeleton
    assert counts[3] < counts[0]  # the back view hides the nose and eyes
    for i in range(4):  # each skeleton stays inside its own quarter
        ys, xs = np.nonzero(rgb[:, i * q:(i + 1) * q].any(-1))
        assert xs.min() > 0 and xs.max() < q - 1
    assert not np.array_equal(rgb[:, :q], rgb[:, q:2 * q])  # four different views


def test_pose_sheet_builds_differ_and_validate():
    f, m = poses.turnaround_sheet((1536, 768), "female"), poses.turnaround_sheet((1536, 768), "male")
    assert not np.array_equal(f, m)
    with pytest.raises(ValueError, match="build"):
        poses.turnaround_sheet((1536, 768), "giant")
    with pytest.raises(ValueError, match="size"):
        poses.turnaround_sheet((10, 768))
    with pytest.raises(ValueError, match="size"):
        poses.turnaround_sheet((1536, 0))


def test_pose_sheet_limb_colours_are_openpose_standard():
    assert len(poses.COLORS) == 18 and poses.COLORS[0] == [255, 0, 0] and poses.COLORS[17] == [255, 0, 85]
    assert len(poses.LIMBS) == 17


def test_parse_size():
    assert poses.parse_size("1536x768") == (1536, 768)
    assert poses.parse_size("640X320") == (640, 320)
    for bad in ("1536", "ax768", "1536x", "0x5"):
        with pytest.raises(ValueError):
            poses.parse_size(bad)


# ------------------------------------------------------------ CLI --out checks (make-pose-sheet, review)
@pytest.mark.parametrize("name", ["pose", "pose.jpg", "pose.PNG.txt"])
def test_make_pose_sheet_out_must_be_a_png(tmp_path, name):
    import argparse
    import comfy
    with pytest.raises(SystemExit, match=r"--out must end in \.png"):
        comfy.cmd_make_pose_sheet(argparse.Namespace(out=str(tmp_path / name), size="1536x768", build="neutral"))
    assert not list(tmp_path.iterdir())


def test_review_out_must_be_an_html_file(tmp_path):
    import argparse
    import comfy
    for f in ("m.json", "s.json"):
        (tmp_path / f).write_text("{}", encoding="utf-8")
    for bad in ("review", "review.png"):
        with pytest.raises(SystemExit, match=r"--out must end in \.html"):
            comfy.cmd_review(argparse.Namespace(manifest=str(tmp_path / "m.json"), selection=str(tmp_path / "s.json"),
                                                out=str(tmp_path / bad)))
    assert not (tmp_path / "review").exists() and not (tmp_path / "review_files").exists()
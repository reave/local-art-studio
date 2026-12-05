import json
import re
from pathlib import Path

import pytest
from PIL import Image

from lart_art import review


def make_manifest(tmp_path, entries):
    d = tmp_path / "proj"
    (d / "imgs").mkdir(parents=True)
    assets = []
    for i, (rid, code, seed) in enumerate(entries):
        Image.new("RGB", (1600, 900), (i * 40 % 256, 50, 90)).save(d / "imgs" / f"{rid}.png")
        assets.append({"id": rid, "code": code, "seed": seed, "status": "candidate", "file": f"imgs/{rid}.png"})
    m = d / "assets.json"
    m.write_text(json.dumps({"assets": assets}), encoding="utf-8")
    return m


def selection(tmp_path, sel):
    p = tmp_path / "sel.json"
    p.write_text(json.dumps(sel), encoding="utf-8")
    return p


def test_review_standalone_html_has_css_and_groups(tmp_path):
    m = make_manifest(tmp_path, [("a1", "A", 11), ("a2", "A", 12), ("b1", "B", 13)])
    s = selection(tmp_path, {"intro": "Pick the best.", "shown": {"a1": "good pose", "a2": "soft", "b1": "wide"},
                             "rejected": {}, "groups": [["Heroes", ["A"], "the heroes"], ["Sets", ["B"], ""]]})
    out = tmp_path / "out" / "review.html"
    res = review.build(str(m), str(s), str(out))
    page = out.read_text(encoding="utf-8")
    assert page.lstrip().lower().startswith("<!doctype html>") and "<style>" in page
    assert not re.search(r"<script|<link|@import|https?://|//cdn", page, re.I)  # standalone: no CDN, font or script
    assert page.index("Heroes") < page.index("a1") < page.index("a2") < page.index("Sets") < page.index("b1")
    assert "Pick the best." in page and "good pose" in page and "seed 11" in page and "the heroes" in page
    assert res["shown"] == 3
    for rid in ("a1", "a2", "b1"):
        t = Image.open(out.parent / "review_files" / f"{rid}_t.jpg")
        assert t.format == "JPEG" and max(t.size) == 1100
        assert f"{rid}_t.jpg" in page
    for ref in re.findall(r'(?:src|href)="([^"#]+)"', page):  # every link points at a file that exists
        assert (out.parent / ref).exists(), ref


def test_review_marks_rejected(tmp_path):
    m = make_manifest(tmp_path, [("a1", "A", 1), ("a2", "A", 2), ("a3", "A", 3)])
    data = json.loads(m.read_text(encoding="utf-8"))
    data["assets"][2]["status"] = "superseded"
    m.write_text(json.dumps(data), encoding="utf-8")
    s = selection(tmp_path, {"intro": "", "shown": {"a1": "ok"}, "rejected": {"a2": "extra arm", "a3": "stale"},
                             "groups": [["G", ["A"], ""]]})
    out = tmp_path / "review.html"
    res = review.build(str(m), str(s), str(out))
    assets = {a["id"]: a for a in json.loads(m.read_text(encoding="utf-8"))["assets"]}
    assert assets["a2"]["status"] == "rejected" and assets["a2"]["reject_reason"] == "extra arm"
    assert assets["a3"]["status"] == "superseded" and "reject_reason" not in assets["a3"]  # only candidates
    assert assets["a1"]["status"] == "candidate" and assets["a1"]["shown"] is True
    assert "extra arm" in out.read_text(encoding="utf-8") and res["rejected"] == 1
    review.build(str(m), str(s), str(out))  # re-running replaces the page rather than appending
    assert out.read_text(encoding="utf-8").count("<h1") == 1


def test_review_escapes_user_text(tmp_path):
    evil = '<script>alert(1)</script>"&'
    m = make_manifest(tmp_path, [("x y", "A", 1)])
    s = selection(tmp_path, {"intro": evil, "shown": {"x y": evil}, "rejected": {"x y": evil},
                             "groups": [[evil, ["A"], evil]]})
    out = tmp_path / "r.html"
    review.build(str(m), str(s), str(out))
    page = out.read_text(encoding="utf-8")
    assert "<script" not in page.lower() and "&lt;script&gt;" in page
    assert 'src="r_files/x%20y_t.jpg"' in page  # spaces in ids are percent-encoded in URLs


def test_review_lists_ungrouped_and_flags_unknown_ids(tmp_path):
    m = make_manifest(tmp_path, [("a1", "A", 1), ("c1", "C", 2)])
    s = selection(tmp_path, {"intro": "", "shown": {"a1": "n", "c1": "loose"}, "rejected": {},
                             "groups": [["Only A", ["A"], ""]]})
    out = tmp_path / "r.html"
    review.build(str(m), str(s), str(out))
    assert "loose" in out.read_text(encoding="utf-8")  # a shown id outside every group is still listed
    bad = selection(tmp_path, {"intro": "", "shown": {"ghost": "n"}, "rejected": {}, "groups": []})
    with pytest.raises(ValueError, match="ghost"):
        review.build(str(m), str(bad), str(out))


def test_review_handles_rgba_and_missing_file(tmp_path, capsys):
    m = make_manifest(tmp_path, [("a1", "A", 1), ("a2", "A", 2)])
    Image.new("RGBA", (50, 30), (255, 0, 0, 0)).save(m.parent / "imgs" / "a1.png")  # fully transparent
    (m.parent / "imgs" / "a2.png").unlink()
    s = selection(tmp_path, {"intro": "", "shown": {"a1": "n", "a2": "m"}, "rejected": {}, "groups": [["G", ["A"], ""]]})
    out = tmp_path / "r.html"
    review.build(str(m), str(s), str(out))
    assert "file missing" in out.read_text(encoding="utf-8")
    assert "a2" in capsys.readouterr().err

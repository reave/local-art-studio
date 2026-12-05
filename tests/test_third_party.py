import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import third_party  # noqa: E402


def _committed():
    return (ROOT / "THIRD-PARTY.md").read_bytes().decode("utf-8").replace("\r\n", "\n")


def test_committed_file_matches_a_fresh_generation():
    assert _committed() == third_party.render(third_party.load_catalogue())


def test_every_catalogue_model_is_in_the_committed_file():
    cat = third_party.load_catalogue()
    assert cat["models"]
    assert third_party.missing_models(_committed(), cat) == []


def test_a_new_catalogue_model_is_reported_missing_and_rendered():
    cat = third_party.load_catalogue()
    extra = copy.deepcopy(cat["models"][0])
    extra.update(id="brand_new_model", repo="someone/brand-new", license="made-up-licence")
    cat["models"].append(extra)
    assert third_party.missing_models(_committed(), cat) == ["brand_new_model"]
    assert third_party.missing_models(third_party.render(cat), cat) == []


def test_each_model_row_has_commercial_output():
    text = _committed()
    for m in third_party.load_catalogue()["models"]:
        row = next(line for line in text.splitlines() if f"`{m['id']}`" in line and line.startswith("|"))
        assert f"| {m['commercial_output']} |" in row


def test_extra_tools_and_plain_words_are_present():
    text = _committed()
    for name in ("ComfyUI", "Blender", "Node.js", "gltf-transform", "KTX-Software", "ffmpeg", "Hero Forge", "sd-scripts"):
        assert name in text
    assert "not legal advice" in text
    assert "What \"restricted\" means for selling" in text
    assert "DINOv3" in text and "TRELLIS.2" in text


def test_no_personal_paths_in_notices():
    text = _committed()
    assert "C:\\Users" not in text


def test_every_model_has_a_readable_name():
    for m in third_party.load_catalogue()["models"]:
        assert m["id"] in third_party.MODEL_NAMES, m["id"]
    assert "NoobAI-XL" in _committed()


def test_help_and_check_do_not_rewrite_the_file():
    before = (ROOT / "THIRD-PARTY.md").read_bytes()
    try:
        third_party.main(["--help"])
    except SystemExit as e:
        assert e.code == 0
    assert third_party.main(["--check"]) == 0
    assert (ROOT / "THIRD-PARTY.md").read_bytes() == before

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import leakpatterns  # noqa: E402


def test_public_names_are_allowed_but_keep_numbering(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(tmp_path))
    (tmp_path / "leak-denylist.txt").write_text("first secret\nReave\nthird secret\n", encoding="utf-8")
    deny = leakpatterns.denylist()
    assert len(deny) == 3 and deny[0] == "first secret" and deny[2] == "third secret"
    assert deny[1] == leakpatterns.PUBLIC_SENTINEL
    found = leakpatterns.text_leaks("by reave, see third secret", deny=deny, detail=False)
    assert found == ["deny-listed string #3"]


def test_the_manifest_lists_the_maintainer_handle():
    assert "reave" in leakpatterns.public_names()

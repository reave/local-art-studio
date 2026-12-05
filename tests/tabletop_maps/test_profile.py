import json
from pathlib import Path

from tmaps import profile


def test_profile_dir_follows_the_override(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(tmp_path))
    assert profile.profile_dir() == tmp_path
    assert profile.profile_path() == tmp_path / "tabletop-maps.json"


def test_profile_dir_default_is_under_the_user_home(monkeypatch):
    monkeypatch.delenv("LOCAL_ART_STUDIO_HOME")
    assert profile.profile_dir() == Path.home() / ".claude" / "local-art-studio"


def test_load_without_a_profile_is_empty():
    assert profile.load() == {}


def test_round_trip_keeps_unicode(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(tmp_path))
    data = {"python": "C:\\py\\python.exe", "art_skill_dir": None, "default_grid": {"type": "hex", "px": 64},
            "platforms": ["foundry", "roll20"], "style_defaults": {"tabletop-map": "sdxl_base", "tabletop-map-loras": []},
            "rules": ["Grotte des Elfes \u2014 \u5730\u56f3"]}
    path = profile.save(data)
    assert path == tmp_path / "tabletop-maps.json"
    assert profile.load() == data


def test_save_writes_no_bom_and_leaves_no_temp_files(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(tmp_path))
    path = profile.save({"a": 1})
    assert not path.read_bytes().startswith(b"\xef\xbb\xbf")
    assert [p.name for p in tmp_path.iterdir()] == ["tabletop-maps.json"]


def test_save_replaces_an_existing_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(tmp_path))
    profile.save({"a": 1})
    profile.save({"b": 2})
    assert profile.load() == {"b": 2}


def test_load_accepts_a_bom(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(tmp_path))
    (tmp_path / "tabletop-maps.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"python": "p"}).encode("utf-8"))
    assert profile.load() == {"python": "p"}


def test_save_failure_cleans_up_the_temp_file(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(tmp_path))
    try:
        profile.save({"bad": object()})
    except TypeError:
        pass
    assert list(tmp_path.iterdir()) == []


def test_defaults_match_the_example_profile():
    root = Path(__file__).resolve().parents[2]
    example = json.loads((root / "skills" / "tabletop-maps" / "profile.example.json").read_text(encoding="utf-8"))
    assert example["default_grid"] == profile.DEFAULTS["default_grid"] == {"type": "square", "px": 70}
    assert set(example) == set(profile.DEFAULTS)


def test_defaults_match_the_example_profile():
    example = json.loads((Path(__file__).resolve().parents[2] / "skills" / "tabletop-maps" / "profile.example.json")
                         .read_text(encoding="utf-8"))
    assert profile.DEFAULTS["style_defaults"] == example["style_defaults"] ==         {"tabletop-map": "sdxl_base", "tabletop-map-loras": []}
    assert "use" not in profile.DEFAULTS["style_defaults"]

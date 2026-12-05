import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("bump_version", Path(__file__).resolve().parents[1] / "tools" / "bump_version.py")
bump = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bump)


@pytest.mark.parametrize("how,expected", [("patch", "1.2.4"), ("minor", "1.3.0"), ("major", "2.0.0"), ("1.10.0", "1.10.0")])
def test_next_version(how, expected):
    assert bump.next_version("1.2.3", how) == expected


@pytest.mark.parametrize("how", ["1.2.3", "1.2.2", "banana", "1.2"])
def test_next_version_refuses(how):
    with pytest.raises(ValueError):
        bump.next_version("1.2.3", how)


def test_main_bumps_plugin_and_opens_a_changelog_section(tmp_path, monkeypatch):
    plugin = tmp_path / "plugin.json"
    plugin.write_text('{"name": "x", "version": "0.5.0"}', encoding="utf-8")
    log = tmp_path / "CHANGELOG.md"
    log.write_text("# Changelog\n\nIntro.\n\n## 0.5.0 (2026-01-01)\n\n- first\n", encoding="utf-8")
    monkeypatch.setattr(bump, "PLUGIN", plugin)
    monkeypatch.setattr(bump, "CHANGELOG", log)
    assert bump.main(["minor"]) == 0
    assert '"version": "0.6.0"' in plugin.read_text(encoding="utf-8")
    text = log.read_text(encoding="utf-8")
    assert text.index("## 0.6.0") < text.index("## 0.5.0") and "Intro." in text


def test_the_repo_version_is_semver_and_in_the_changelog():
    import json
    repo = Path(__file__).resolve().parents[1]
    v = json.loads((repo / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]
    assert bump.SEMVER.match(v)
    assert f"## {v} " in (repo / "CHANGELOG.md").read_text(encoding="utf-8")

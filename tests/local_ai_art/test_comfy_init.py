"""comfy.init(): profile lookup (incl. an old zip install), skill_dir refresh after a plugin update."""
import json
import subprocess

import pytest

import comfy
import lart_profile

SKILL = "local-ai-art"


def _profile(tmp_path, monkeypatch, **data):
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(tmp_path / "home"))
    base = {"stack_dir": str(tmp_path / "stack"), "platform": "windows"}
    base.update(data)
    lart_profile.save(SKILL, base)


def test_stale_skill_dir_is_rewritten(tmp_path, monkeypatch):
    # The plugin cache is versioned: after an update the profile still names the old, deleted folder.
    new = tmp_path / "cache" / "1.1.0" / "skills" / SKILL
    new.mkdir(parents=True)
    monkeypatch.setattr(comfy, "SKILL_DIR", str(new))
    _profile(tmp_path, monkeypatch, skill_dir=str(tmp_path / "cache" / "1.0.0" / "skills" / SKILL),
             licenses_accepted={"noobai": "2026-11-27"})
    comfy.init()
    saved = lart_profile.load(SKILL)
    assert saved["skill_dir"] == str(new)
    assert saved["licenses_accepted"] == {"noobai": "2026-11-27"}  # the rest is kept
    assert comfy.CONFIG["skill_dir"] == str(new)


def test_other_existing_folder_is_rewritten(tmp_path, monkeypatch):
    other, new = tmp_path / "other", tmp_path / "new"
    other.mkdir()
    new.mkdir()
    monkeypatch.setattr(comfy, "SKILL_DIR", str(new))
    _profile(tmp_path, monkeypatch, skill_dir=str(other))
    comfy.init()
    assert lart_profile.load(SKILL)["skill_dir"] == str(new)


def test_missing_skill_dir_key_is_added(tmp_path, monkeypatch):
    monkeypatch.setattr(comfy, "SKILL_DIR", str(tmp_path))
    _profile(tmp_path, monkeypatch)
    comfy.init()
    assert lart_profile.load(SKILL)["skill_dir"] == str(tmp_path)


def test_same_folder_is_not_rewritten(tmp_path, monkeypatch):
    skill = tmp_path / "skill"
    skill.mkdir()
    monkeypatch.setattr(comfy, "SKILL_DIR", str(skill))
    _profile(tmp_path, monkeypatch, skill_dir=str(skill))
    path = lart_profile.profile_path(SKILL)
    before = path.stat().st_mtime_ns
    assert comfy.refresh_skill_dir(lart_profile.load(SKILL)) is False
    assert path.stat().st_mtime_ns == before


def test_junction_to_the_same_folder_counts_as_the_same(tmp_path, monkeypatch):
    # The owner's skill is reached through junctions; their skill_dir must not flip between spellings.
    real = tmp_path / "real skill"
    real.mkdir()
    link = tmp_path / "junction"
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(real)], capture_output=True, text=True)
    if r.returncode != 0:
        pytest.skip(f"could not create a junction: {r.stdout}{r.stderr}")
    try:
        monkeypatch.setattr(comfy, "SKILL_DIR", str(link))
        assert comfy.refresh_skill_dir({"skill_dir": str(real)}) is False
    finally:
        subprocess.run(["cmd", "/c", "rmdir", str(link)], capture_output=True)


def test_init_migrates_an_old_zip_install_for_the_plugin(tmp_path, monkeypatch):
    # Plugin copy without config.json; the old zip folder in ~/.claude/skills still has the settings.
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(tmp_path / "home"))
    home = tmp_path / "user"
    old = home / ".claude" / "skills" / SKILL
    old.mkdir(parents=True)
    (old / "config.json").write_text(json.dumps({"stack_dir": str(tmp_path / "stack"), "port": 8190}),
                                     encoding="utf-8")
    monkeypatch.setattr(lart_profile, "user_home", lambda: home)
    plugin = tmp_path / "plugin" / "skills" / SKILL
    plugin.mkdir(parents=True)
    monkeypatch.setattr(comfy, "SKILL_DIR", str(plugin))
    comfy.init()
    saved = lart_profile.load(SKILL)
    assert saved["port"] == 8190 and comfy.PORT == 8190
    assert saved["migrated_from"] == str(old / "config.json")
    assert saved["skill_dir"] == str(plugin)  # not the old zip folder the user is told to delete


def test_not_set_up_without_profile_or_legacy(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(comfy, "SKILL_DIR", str(tmp_path / "plugin"))
    with pytest.raises(SystemExit) as e:
        comfy.init()
    assert e.value.code == 2
    assert "not set up" in capsys.readouterr().err


# ------------------------------------------------------------ piped output on a non-ASCII path
def _run_piped(tmp_path, monkeypatch, *args):
    """comfy.py the way comfy.ps1 runs it (python -I, which also ignores PYTHONIOENCODING/PYTHONUTF8), with stdout
    and stderr piped as an agent's shell does: Python's default stream encoding is then the ANSI code page."""
    import os
    import sys
    _profile(tmp_path, monkeypatch)
    script = os.path.join(os.path.dirname(comfy.__file__), "comfy.py")
    r = subprocess.run([sys.executable, "-I", script, *args], capture_output=True, env=dict(os.environ), timeout=120)
    return r.returncode, r.stdout.decode("utf-8"), r.stderr.decode("utf-8")


def test_piped_stdout_prints_a_cjk_path(tmp_path, monkeypatch):
    out = tmp_path / "日本語 フォルダ" / "ポーズ.png"
    code, stdout, stderr = _run_piped(tmp_path, monkeypatch, "make-pose-sheet", "--out", str(out))
    assert code == 0, stderr
    assert stdout.strip().splitlines()[-1] == f"output {out}"
    assert out.is_file()


def test_piped_stderr_keeps_a_cjk_path_readable(tmp_path, monkeypatch):
    missing = tmp_path / "見つからない" / "assets.json"
    code, _, stderr = _run_piped(tmp_path, monkeypatch, "review", "--manifest", str(missing), "--selection",
                                 str(missing), "--out", str(tmp_path / "r.html"))
    assert code == 1 and f"manifest file not found: {missing}" in stderr

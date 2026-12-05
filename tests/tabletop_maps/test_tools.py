"""tmaps.tools: finding Blender and running a script in it. No test needs a real Blender."""
import subprocess
from pathlib import Path

import pytest

from tmaps import profile, tools

MESSAGE = "this step needs Blender; run Setup-Tabletop.ps1 -Plan -Blender"


@pytest.fixture
def bare(tmp_path, monkeypatch):
    """No Blender anywhere: empty Program Files, empty PATH."""
    pf = tmp_path / "pf"
    pf.mkdir()
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("ProgramFiles", str(pf))
    monkeypatch.setenv("ProgramW6432", str(pf))
    monkeypatch.setenv("PATH", str(empty))
    return pf


def fake_blender(root: Path, version: str) -> Path:
    exe = root / "Blender Foundation" / f"Blender {version}" / "blender.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("x")
    return exe


def test_require_blender_exits_2_with_the_exact_message(bare, capsys):
    assert tools.blender() is None
    with pytest.raises(SystemExit) as e:
        tools.require_blender()
    assert e.value.code == 2
    assert capsys.readouterr().err.strip() == MESSAGE


def test_profile_entry_wins(bare, tmp_path):
    mine = tmp_path / "my blender" / "blender.exe"
    mine.parent.mkdir()
    mine.write_text("x")
    fake_blender(bare, "5.3")
    profile.save({"blender": str(mine)})
    assert tools.blender() == mine
    assert tools.require_blender() == mine


def test_a_profile_entry_that_is_gone_is_configured_but_missing(bare, tmp_path, capsys):
    """Plan 5 Task 4 fix round 1: no silent fall-back to another Blender; exit 2 names the path."""
    fake_blender(bare, "5.3")
    gone = tmp_path / "moved" / "blender.exe"
    profile.save({"blender": str(gone)})
    assert tools.blender() is None
    assert tools.configured_but_missing() == gone
    with pytest.raises(SystemExit) as e:
        tools.require_blender()
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert str(gone) in err and "does not exist" in err and "Setup-Tabletop.ps1 -Plan -Blender" in err


def test_path_comes_before_program_files(bare, tmp_path, monkeypatch):
    fake_blender(bare, "5.3")
    on_path = tmp_path / "bin"
    on_path.mkdir()
    (on_path / "blender.exe").write_text("x")
    monkeypatch.setenv("PATH", str(on_path))
    assert tools.blender() == on_path / "blender.exe"


def test_newest_standard_install_wins_numerically(bare):
    fake_blender(bare, "4.5")
    fake_blender(bare, "5.3")
    newest = fake_blender(bare, "5.10")
    fake_blender(bare, "5.2")
    assert tools.blender() == newest


def test_unparseable_folder_names_are_ignored(bare):
    fake_blender(bare, "Beta")
    good = fake_blender(bare, "5.2")
    assert tools.blender() == good


def test_run_blender_builds_the_command(bare, tmp_path, monkeypatch):
    exe = fake_blender(bare, "5.3")
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw
        return subprocess.CompletedProcess(cmd, 0, "out", "")

    monkeypatch.setattr(tools.subprocess, "run", fake_run)
    script = tmp_path / "s cript.py"
    r = tools.run_blender(script, ["--in", "a b.json"])
    assert r.returncode == 0
    assert seen["cmd"] == [str(exe), "-b", "--factory-startup", "-P", str(script), "--", "--in", "a b.json"]
    assert seen["kw"]["timeout"] == 1800
    assert seen["kw"]["encoding"] == "utf-8" and seen["kw"]["errors"] == "replace"
    assert not seen["kw"].get("shell")


def test_run_blender_without_blender_exits_2(bare, tmp_path):
    with pytest.raises(SystemExit) as e:
        tools.run_blender(tmp_path / "s.py", [])
    assert e.value.code == 2


def test_run_blender_timeout_is_a_failed_result(bare, tmp_path, monkeypatch):
    fake_blender(bare, "5.3")

    def boom(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    monkeypatch.setattr(tools.subprocess, "run", boom)
    r = tools.run_blender(tmp_path / "s.py", [], timeout_s=5)
    assert r.returncode == 1 and "timed out after 5" in r.stderr

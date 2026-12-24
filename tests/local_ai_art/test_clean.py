"""`clean` lists the copies left in ComfyUI's input\\claude and output\\claude, and deletes only with --yes."""
import argparse
import os
import time

import pytest

import comfy

DAY = 86400


@pytest.fixture
def stack(tmp_path, monkeypatch):
    home = tmp_path / "ComfyUI"
    files = {}
    for rel, age in (("input/claude/old.png", 30), ("input/claude/new.png", 0), ("output/claude/sub/old.png", 30),
                     ("input/mine.png", 30), ("output/mine.png", 30)):
        p = home / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
        os.utime(p, (time.time() - age * DAY,) * 2)
        files[rel] = p
    monkeypatch.setattr(comfy, "COMFY", str(home))
    monkeypatch.setattr(comfy, "is_up", lambda: False)
    return files


def run(**kw):
    comfy.cmd_clean(argparse.Namespace(**{"days": 7, "list": False, "yes": False, **kw}))


def left(stack):
    return {rel for rel, p in stack.items() if p.exists()}


def test_without_yes_it_only_lists(stack, capsys):
    run(list=True)
    out = capsys.readouterr().out
    assert left(stack) == set(stack)
    assert "nothing deleted" in out and out.count("old.png") == 2 and "new.png" not in out and "mine.png" not in out


def test_yes_deletes_only_old_files_in_the_skills_own_folders(stack, capsys):
    run(yes=True)
    assert left(stack) == {"input/claude/new.png", "input/mine.png", "output/mine.png"}
    assert "deleted 2 file(s)" in capsys.readouterr().out


def test_yes_waits_for_a_queued_job(stack, monkeypatch):
    monkeypatch.setattr(comfy, "is_up", lambda: True)
    monkeypatch.setattr(comfy, "call", lambda *a, **k: {"queue_running": [], "queue_pending": [["x"]]})
    with pytest.raises(SystemExit, match="queued"):
        run(yes=True)
    assert left(stack) == set(stack)


def test_a_file_younger_than_a_day_can_never_be_cleaned(stack):
    with pytest.raises(SystemExit, match="1 or more"):
        run(days=0, yes=True)
    assert left(stack) == set(stack)


def test_a_linked_folder_is_left_alone(stack, tmp_path, capsys):
    album = tmp_path / "album"
    out = tmp_path / "ComfyUI" / "output" / "claude"
    out.rename(album)
    try:
        out.symlink_to(album, target_is_directory=True)
    except OSError:
        pytest.skip("no right to make links on this PC")
    run(yes=True)
    assert (album / "sub" / "old.png").exists()
    assert "left alone" in capsys.readouterr().err


def test_an_empty_stack_has_nothing_to_clean(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(comfy, "COMFY", str(tmp_path))
    run()
    assert "nothing to clean" in capsys.readouterr().out

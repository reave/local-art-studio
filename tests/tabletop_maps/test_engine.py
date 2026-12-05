import json
import subprocess
import sys
from pathlib import Path

import pytest

from tmaps import engine, profile

SCRIPTS = Path(__file__).resolve().parents[2] / "skills" / "tabletop-maps" / "scripts"
MESSAGE = "painting needs the local-ai-art skill; install it or paint the guide image yourself"


def _fake_art(tmp_path, body="", name="art skill"):
    """A stand-in local-ai-art folder whose comfy.py runs the given Python body."""
    art = tmp_path / name
    (art / "scripts").mkdir(parents=True)
    (art / "scripts" / "comfy.py").write_text(body, encoding="utf-8")
    return art


def _art_profile(data):
    (profile.profile_dir() / "local-ai-art.json").write_text(json.dumps(data), encoding="utf-8")


def test_art_skill_is_none_without_any_profile():
    assert engine.art_skill() is None


def test_art_skill_reads_the_tabletop_profile(tmp_path):
    art = _fake_art(tmp_path, "")
    profile.save({"art_skill_dir": str(art)})
    assert engine.art_skill() == art


def test_art_skill_falls_back_to_the_local_ai_art_profile(tmp_path):
    art = _fake_art(tmp_path, "")
    (profile.profile_dir() / "local-ai-art.json").write_text(
        "\ufeff" + json.dumps({"skill_dir": str(art)}), encoding="utf-8")  # a BOM, as PowerShell 5.1 writes
    assert engine.art_skill() == art


def test_art_skill_prefers_the_tabletop_profile(tmp_path):
    mine = _fake_art(tmp_path, "", "mine")
    theirs = _fake_art(tmp_path, "", "theirs")
    profile.save({"art_skill_dir": str(mine)})
    _art_profile({"skill_dir": str(theirs)})
    assert engine.art_skill() == mine


def test_art_skill_ignores_a_folder_that_has_no_launcher(tmp_path):
    (tmp_path / "gone").mkdir()
    profile.save({"art_skill_dir": str(tmp_path / "gone")})
    assert engine.art_skill() is None


def test_art_skill_skips_a_stale_tabletop_entry_for_a_good_local_ai_art_one(tmp_path):
    good = _fake_art(tmp_path, "")
    profile.save({"art_skill_dir": str(tmp_path / "moved")})
    _art_profile({"skill_dir": str(good)})
    assert engine.art_skill() == good


def test_art_skill_survives_a_broken_local_ai_art_profile():
    (profile.profile_dir() / "local-ai-art.json").write_text("{not json", encoding="utf-8")
    assert engine.art_skill() is None


def test_require_art_exits_2_with_the_message(capsys):
    with pytest.raises(SystemExit) as stop:
        engine.require_art()
    assert stop.value.code == 2
    seen = capsys.readouterr()
    assert MESSAGE in seen.out + seen.err


def test_require_art_returns_the_folder(tmp_path):
    art = _fake_art(tmp_path, "")
    profile.save({"art_skill_dir": str(art)})
    assert engine.require_art() == art


def test_run_without_local_ai_art_exits_2():
    with pytest.raises(SystemExit) as stop:
        engine.run(["txt2img"])
    assert stop.value.code == 2


def _wire(tmp_path, body):
    art = _fake_art(tmp_path, body)
    profile.save({"art_skill_dir": str(art)})
    _art_profile({"python": sys.executable, "platform": "windows"})
    return art


UTF8 = 'import sys\nsys.stdout.reconfigure(encoding="utf-8")\n'


def test_run_parses_output_lines_including_non_ascii_paths(tmp_path):
    _wire(tmp_path, UTF8 + (
        'print("output C:/maps/one.png")\n'
        'print("not an output line")\n'
        'print("output   C:/maps/caf\\u00e9 \\u5730\\u56f3.png  ")\n'))
    result = engine.run(["txt2img"], quiet=True)
    assert result.code == 0
    assert result.outputs == [Path("C:/maps/one.png"), Path("C:/maps/caf\u00e9 \u5730\u56f3.png")]


def test_run_passes_awkward_arguments_through_unchanged(tmp_path):
    _wire(tmp_path, UTF8 + 'import json\nprint("ARGS" + json.dumps(sys.argv[1:]))\n')
    args = ["txt2img", 'say "hi"', "it's", "caf\u00e9 \u5730\u56f3", "", "C:\\my maps\\", "--lora", "a:0.5"]
    result = engine.run(args, quiet=True)
    assert json.loads(result.stdout.split("ARGS", 1)[1]) == args


@pytest.mark.parametrize("code", [2, 5])
def test_run_passes_exit_codes_through(tmp_path, code, capsys):
    _wire(tmp_path, 'import sys\nprint("model needs a licence")\nprint("licence refused", file=sys.stderr)\n'
                    f'sys.exit({code})\n')
    result = engine.run(["txt2img"], quiet=True)
    assert result.code == code
    assert result.outputs == []
    assert "licence" in result.stdout and "licence refused" in result.stderr
    assert capsys.readouterr().out == ""  # quiet


def test_run_echoes_the_output_unless_quiet(tmp_path, capsys):
    _wire(tmp_path, 'print("hello from art")\n')
    engine.run(["status"])
    assert "hello from art" in capsys.readouterr().out


def test_run_resolves_the_stack_python_like_comfy_ps1(tmp_path):
    art = _fake_art(tmp_path, 'print("x")\n')
    profile.save({"art_skill_dir": str(art)})
    stack = tmp_path / "stack"
    emb = stack / "ComfyUI_windows_portable" / "python_embeded"
    emb.mkdir(parents=True)
    (emb / "python.exe").write_text("x")
    _art_profile({"stack_dir": str(stack)})
    assert engine.art_python() == emb / "python.exe"


@pytest.mark.parametrize("cfg", [None, {"platform": "linux", "python": sys.executable},
                                 {"python": "Z:/nowhere/python.exe"}, {"stack_dir": "Z:/nowhere"}, {}])
def test_run_exits_2_when_art_python_is_unusable(tmp_path, cfg, capsys):
    art = _fake_art(tmp_path, 'print("x")\n')
    profile.save({"art_skill_dir": str(art)})
    if cfg is not None:
        _art_profile(cfg)
    with pytest.raises(SystemExit) as stop:
        engine.run(["status"])
    assert stop.value.code == 2
    assert capsys.readouterr().err.strip()


def _tabletop(*args):
    return subprocess.run([sys.executable, "-I", str(SCRIPTS / "tabletop.py"), *args],
                          capture_output=True, text=True, encoding="utf-8")


def test_version_command_prints_the_version():
    done = _tabletop("version")
    assert done.returncode == 0
    assert done.stdout.strip().startswith("tabletop-maps ")


def test_unknown_command_exits_1():
    assert _tabletop("frobnicate").returncode == 1


class _TimedSink:
    """A stand-in sys.stdout that records when each piece of text was written."""

    def __init__(self):
        self.writes = []

    def write(self, text):
        import time
        self.writes.append((time.monotonic(), text))

    def flush(self):
        pass


def test_run_echoes_each_line_as_comfy_prints_it(tmp_path, monkeypatch):
    # comfy.py prints without flushing; only -u and a line pump get "first" out before the sleep ends
    _wire(tmp_path, 'import time\nprint("first")\ntime.sleep(1.2)\nprint("second")\n')
    sink = _TimedSink()
    monkeypatch.setattr(sys, "stdout", sink)
    engine.run(["status"])
    times = {text.strip(): t for t, text in sink.writes if text.strip()}
    assert times["second"] - times["first"] >= 0.9


def test_run_keeps_progress_frames_and_echoes_stderr(tmp_path, capsys):
    _wire(tmp_path, 'import sys\nsys.stdout.write("\\rframe 1\\rframe 2\\n")\nprint("done")\n'
                    'print("a warning", file=sys.stderr)\n')
    result = engine.run(["status"])
    seen = capsys.readouterr()
    assert "\rframe 1\rframe 2\n" in seen.out and "done" in seen.out
    assert "a warning" in seen.err
    assert result.stdout.endswith("done\n") and "\r\n" not in result.stdout
    assert result.stderr.strip() == "a warning"


def test_run_waits_for_comfy_after_an_interrupt(tmp_path, monkeypatch):
    _wire(tmp_path, 'import time\nprint("working", flush=True)\ntime.sleep(0.5)\nprint("cleaned up")\n')
    waited = []
    real_popen = subprocess.Popen

    def recording_popen(*a, **kw):
        proc = real_popen(*a, **kw)
        real_wait = proc.wait

        def wait(timeout=None):
            waited.append(timeout)
            if len(waited) == 1:
                raise KeyboardInterrupt   # Ctrl-C arrives while run() waits
            return real_wait(timeout)

        proc.wait = wait
        return proc

    monkeypatch.setattr(subprocess, "Popen", recording_popen)
    with pytest.raises(KeyboardInterrupt):
        engine.run(["status"])
    assert waited == [None, engine.CTRL_C_GRACE_S]   # it waited for the child instead of killing it at once


def test_run_keeps_draining_when_the_echo_fails(tmp_path, monkeypatch):
    _wire(tmp_path, 'for i in range(3000):\n    print("line %d" % i)\nprint("output C:/maps/done.png")\n')

    class Broken:
        def write(self, text):
            raise OSError("the console went away")

        def flush(self):
            pass

    monkeypatch.setattr(sys, "stdout", Broken())
    result = engine.run(["status"])
    assert result.code == 0 and result.outputs == [Path("C:/maps/done.png")]
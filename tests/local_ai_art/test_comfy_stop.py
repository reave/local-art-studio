"""comfy.py stop: refuses with jobs queued (unless --force), reports honestly whether ComfyUI really stopped,
turns timeouts into stop failures; gpu_apps reads nvidia-smi's table."""
import argparse
import subprocess

import pytest

import comfy
import lart_profile

NO_FORCE = argparse.Namespace(force=False)
KILL_PID = comfy.kill_pid  # the real one, before the fixture patches it


@pytest.fixture
def stopper(monkeypatch):
    """Patch the port check, queue, PID lookup and kill; `state` drives what is_up() and /queue return."""
    state = {"up": [True], "killed": [], "pids": [4242], "queue": {"queue_running": [], "queue_pending": []}}

    def call(path, body=None, timeout=60):
        assert path == "/queue"
        q = state["queue"]
        if isinstance(q, Exception):
            raise q
        return q

    def is_up():
        seq = state["up"]
        return seq.pop(0) if len(seq) > 1 else seq[0]

    monkeypatch.setattr(comfy, "PORT", 8188)
    monkeypatch.setattr(comfy, "is_up", is_up)
    monkeypatch.setattr(comfy, "listening_pids", lambda port: list(state["pids"]))
    monkeypatch.setattr(comfy, "kill_pid", lambda pid: state["killed"].append(pid))
    monkeypatch.setattr(comfy, "call", call)
    monkeypatch.setattr(comfy.time, "sleep", lambda s: None)
    return state


def test_stop_not_running(stopper, capsys):
    stopper["up"] = [False]
    comfy.cmd_stop(NO_FORCE)
    assert "was not running" in capsys.readouterr().out
    assert stopper["killed"] == []


def test_stop_verified(stopper, capsys):
    stopper["up"] = [True, True, False]  # up before the kill, then the port closes
    comfy.cmd_stop(NO_FORCE)
    assert "stopped ComfyUI" in capsys.readouterr().out
    assert stopper["killed"] == [4242]


def test_stop_reports_failure_when_port_stays_open(stopper, capsys):
    stopper["up"] = [True]  # never goes down, even after the forced kill
    with pytest.raises(SystemExit) as e:
        comfy.cmd_stop(NO_FORCE)
    msg = str(e.value.code)
    assert "still running" in msg.lower() and "4242" in msg and "8188" in msg
    assert "stopped ComfyUI" not in capsys.readouterr().out
    assert stopper["killed"] == [4242, 4242]  # a second attempt before giving up


def test_stop_reports_kill_errors(stopper, monkeypatch):
    stopper["up"] = [True]

    def denied(pid):
        raise PermissionError("access denied")

    monkeypatch.setattr(comfy, "kill_pid", denied)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_stop(NO_FORCE)
    assert "access denied" in str(e.value.code)


def test_stop_no_pid_found(stopper):
    stopper["pids"] = []
    with pytest.raises(SystemExit) as e:
        comfy.cmd_stop(NO_FORCE)
    assert "8188" in str(e.value.code) and "could not find" in str(e.value.code).lower()


WINDOWS_SMI = """\
+-----------------------------------------------------------------------------------------+
| Processes:                                                                              |
|  GPU   GI   CI              PID   Type   Process name                        GPU Memory |
|        ID   ID                                                               Usage      |
|=========================================================================================|
|    0   N/A  N/A            1460    C+G   C:\\Windows\\System32\\dwm.exe              N/A      |
|    0   N/A  N/A            7716    C+G   C:\\Windows\\explorer.exe                     N/A      |
|    0   N/A  N/A           12044      C   ...\\python_embeded\\python.exe                N/A      |
|    0   N/A  N/A           20480    C+G   D:\\Games\\SomeGame\\SomeGame.exe              N/A      |
|    0   N/A  N/A           21312    C+G   ...les\\Blender Foundation\\blender.exe        N/A      |
+-----------------------------------------------------------------------------------------+
"""


def test_gpu_apps_windows_table():
    apps = comfy.parse_gpu_apps(WINDOWS_SMI)
    assert "SomeGame.exe" in apps and "blender.exe" in apps
    assert "dwm.exe" not in apps and "explorer.exe" not in apps and "python.exe" not in apps


def test_gpu_apps_no_nvidia_smi(monkeypatch):
    def missing(*a, **k):
        raise FileNotFoundError("nvidia-smi")

    monkeypatch.setattr(comfy.subprocess, "run", missing)
    assert comfy.gpu_apps() == []


# ---------------------------------------------------------------- queue check (same as free) and --force
def test_stop_refuses_with_jobs_queued_and_names_the_counts(stopper):
    stopper["queue"] = {"queue_running": [["a"]], "queue_pending": [["b"], ["c"]]}
    with pytest.raises(SystemExit) as e:
        comfy.cmd_stop(NO_FORCE)
    msg = str(e.value.code)
    assert "1 running and 2 pending" in msg and "--force" in msg
    assert stopper["killed"] == []


def test_stop_refuses_when_the_queue_cannot_be_read(stopper):
    stopper["queue"] = TimeoutError("timed out")
    with pytest.raises(SystemExit) as e:
        comfy.cmd_stop(NO_FORCE)
    assert "could not be read" in str(e.value.code) and "--force" in str(e.value.code)
    assert stopper["killed"] == []


def test_stop_force_skips_the_queue_check(stopper, capsys):
    stopper["queue"] = {"queue_running": [["a"]], "queue_pending": []}
    stopper["up"] = [True, True, False]
    comfy.cmd_stop(argparse.Namespace(force=True))
    assert "stopped ComfyUI" in capsys.readouterr().out
    assert stopper["killed"] == [4242]


def test_stop_force_flag_parses(stopper, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(tmp_path))
    lart_profile.save("local-ai-art", {"stack_dir": str(tmp_path / "stack"), "platform": "windows"})
    stopper["queue"] = {"queue_running": [], "queue_pending": [["x"]]}
    stopper["up"] = [True, True, False]
    comfy.main(["stop", "--force"])
    assert "stopped ComfyUI" in capsys.readouterr().out


# ---------------------------------------------------------------- timeouts are stop failures, not tracebacks
def _timeout(*a, **k):
    raise subprocess.TimeoutExpired(cmd="x", timeout=30)


def test_kill_pid_timeout_is_oserror(monkeypatch):
    monkeypatch.setattr(comfy.subprocess, "run", _timeout)
    with pytest.raises(OSError, match="timed out"):
        comfy.kill_pid(4242)


def test_listening_pids_timeout_is_oserror(monkeypatch):
    monkeypatch.setattr(comfy.subprocess, "run", _timeout)
    with pytest.raises(OSError, match="timed out"):
        comfy.listening_pids(8188)


def test_stop_reports_a_pid_lookup_timeout(stopper, monkeypatch):
    def slow(port):
        raise OSError("looking up the process on the port timed out after 30 s")

    monkeypatch.setattr(comfy, "listening_pids", slow)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_stop(NO_FORCE)
    msg = str(e.value.code)
    assert msg.startswith("Stopping ComfyUI failed") and "timed out" in msg


def test_stop_reports_a_taskkill_timeout(stopper, monkeypatch):
    stopper["up"] = [True]
    monkeypatch.setattr(comfy.subprocess, "run", _timeout)
    monkeypatch.setattr(comfy, "kill_pid", KILL_PID)  # the real kill_pid, with taskkill timing out
    with pytest.raises(SystemExit) as e:
        comfy.cmd_stop(NO_FORCE)
    assert "taskkill timed out" in str(e.value.code)

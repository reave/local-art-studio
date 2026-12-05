import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "local-ai-art" / "scripts"))

import lart_profile  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_profile(tmp_path_factory, monkeypatch):
    """Keep every test away from the real profile and the real ~/.claude/skills: comfy.init() can now write
    the profile (skill_dir refresh) and looks for an old zip install's config.json in the user's home.
    Tests that need a profile set LOCAL_ART_STUDIO_HOME again (later setenv wins)."""
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(tmp_path_factory.mktemp("lart-home")))
    fake_home = tmp_path_factory.mktemp("user-home")
    monkeypatch.setattr(lart_profile, "user_home", lambda: fake_home)


class LiveStateLeak(AssertionError):
    """A test reached the real GPU tools or the real ComfyUI port. Patch them explicitly."""


@pytest.fixture(autouse=True)
def _no_live_gpu_or_comfy(monkeypatch):
    """Tests must never read live machine state (nvidia-smi, a ComfyUI on 127.0.0.1:8188): their result would depend
    on whether a game or ComfyUI happens to be running. A test that needs either patches it explicitly (for example
    monkeypatch.setattr(comfy, "gpu_apps", ...)); a test of the real call itself patches subprocess.run or
    socket.create_connection itself, which replaces this guard for that call."""
    import socket
    import subprocess

    leaks = []  # product code wraps these calls in `except Exception`, so a raise alone could be swallowed

    def leak(what):
        leaks.append(what)
        raise LiveStateLeak(what)

    real_run, real_popen = subprocess.run, subprocess.Popen
    real_create, real_connect = socket.create_connection, socket.socket.connect

    def is_smi(argv):
        first = argv if isinstance(argv, (str, bytes)) else (argv[0] if argv else "")
        if isinstance(first, bytes):
            first = first.decode(errors="replace")
        words = str(first).replace("\\", "/").split("/")[-1].split()
        return bool(words) and words[0].lower() in ("nvidia-smi", "nvidia-smi.exe")

    def guard_run(args, *a, **kw):
        if is_smi(args):
            leak(f"test ran nvidia-smi for real: {args!r}")
        return real_run(args, *a, **kw)

    class GuardPopen(real_popen):
        def __init__(self, args, *a, **kw):
            if is_smi(args):
                leak(f"test ran nvidia-smi for real: {args!r}")
            super().__init__(args, *a, **kw)

    def port_of(address):
        try:
            return int(address[1])
        except (TypeError, IndexError, ValueError):
            return None

    def guard_create(address, *a, **kw):
        if port_of(address) == 8188:
            leak(f"test connected to port 8188 for real: {address!r}")
        return real_create(address, *a, **kw)

    def guard_connect(self, address):
        if port_of(address) == 8188:
            leak(f"test connected to port 8188 for real: {address!r}")
        return real_connect(self, address)

    monkeypatch.setattr(subprocess, "run", guard_run)
    monkeypatch.setattr(subprocess, "Popen", GuardPopen)
    monkeypatch.setattr(socket, "create_connection", guard_create)
    monkeypatch.setattr(socket.socket, "connect", guard_connect)
    yield
    if leaks:
        pytest.fail("test read live machine state (patch it explicitly): " + "; ".join(leaks), pytrace=False)

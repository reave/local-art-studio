"""The bridge to the local-ai-art skill, which does all the painting.

Layout, guides, checks and exports never need it. ``paint``, ``token``, ``prop`` and ``anim`` call
``require_art()`` and run the art skill's launcher through ``run()``; tests patch ``run``.
"""
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

from . import profile

MISSING_MESSAGE = "painting needs the local-ai-art skill; install it or paint the guide image yourself"
ART_PROFILE = "local-ai-art"


@dataclass
class EngineResult:
    code: int
    outputs: list = field(default_factory=list)
    stdout: str = ""
    stderr: str = ""


def _launcher(folder) -> Path | None:
    """The folder when it holds local-ai-art's comfy.py, else None."""
    if not folder:
        return None
    path = Path(str(folder))
    return path if (path / "scripts" / "comfy.py").is_file() else None


def art_skill() -> Path | None:
    """The local-ai-art folder: this profile's ``art_skill_dir``, else local-ai-art's own ``skill_dir``.
    A folder that no longer holds ``scripts\\comfy.py`` (moved or uninstalled) counts as absent."""
    try:
        mine = profile.load().get("art_skill_dir")
    except (OSError, ValueError):
        mine = None
    found = _launcher(mine)
    if found:
        return found
    try:
        theirs = profile.read_json(profile.profile_path(ART_PROFILE)).get("skill_dir")
    except (OSError, ValueError, AttributeError):
        return None
    return _launcher(theirs)


def require_art() -> Path:
    """The local-ai-art folder; exits 2 with the standard message when it is missing."""
    art = art_skill()
    if art is None:
        print(MISSING_MESSAGE, file=sys.stderr)
        raise SystemExit(2)
    return art


def _fail(message: str):
    print(message, file=sys.stderr)
    raise SystemExit(2)


def art_python() -> Path:
    """local-ai-art's Python, resolved the way its comfy.ps1 does: the profile's ``python``, else the stack's
    embedded one. Exits 2 when there is no profile, it is not a Windows profile, or the Python is gone."""
    try:
        cfg = profile.read_json(profile.profile_path(ART_PROFILE))
    except (OSError, ValueError):
        _fail("local-ai-art is not set up on this PC yet (no profile); " + MISSING_MESSAGE)
    if not isinstance(cfg, dict):
        _fail("the local-ai-art profile is not a JSON object; " + MISSING_MESSAGE)
    if cfg.get("platform") and cfg["platform"] != "windows":
        _fail(f"the local-ai-art profile is for platform '{cfg['platform']}'; this version supports Windows only")
    py = cfg.get("python")
    if not py and cfg.get("stack_dir"):
        py = str(Path(cfg["stack_dir"]) / "ComfyUI_windows_portable" / "python_embeded" / "python.exe")
    if not py or not Path(py).is_file():
        _fail(f"local-ai-art's Python was not found at {py}; re-run its Install-Stack.ps1")
    return Path(py)


CTRL_C_GRACE_S = 60  # after Ctrl-C, how long comfy.py may take to cancel its ComfyUI job before it is killed


def _pump(stream, sink, keep: list) -> None:
    """Copy a binary pipe to ``sink`` line by line as each line arrives, and keep the text. Lines split on
    ``\\n`` only, so a progress bar's ``\\r`` frames pass through unchanged (the launcher collapses them)."""
    for raw in iter(stream.readline, b""):
        text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
        keep.append(text)
        if sink is not None:
            try:
                sink.write(text)
                sink.flush()
            except Exception:  # noqa: BLE001 - a sink that cannot take the text stops echoing; the pipe is still drained
                sink = None


def run(args: list, *, quiet: bool = False) -> EngineResult:
    """Run ``python -I -u comfy.py <args>`` and collect its ``output <path>`` lines. No PowerShell hop (comfy.ps1
    now quotes its arguments for Windows PowerShell 5.1 too, but a direct call is simpler and faster). The exit
    code passes through (5 is a licence refusal). Unless ``quiet``, its output is echoed line by line as it runs
    (``-u`` keeps comfy.py from holding it back), so a long paint shows its progress."""
    art = require_art()
    py = art_python()
    cmd = [str(py), "-I", "-u", str(art / "scripts" / "comfy.py"), *[str(a) for a in args]]
    out_lines: list = []
    err_lines: list = []
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    # Both pipes are drained on their own threads, so comfy.py never blocks on a full pipe, not even while it
    # cleans up after Ctrl-C.
    pumps = [threading.Thread(target=_pump, args=(proc.stdout, None if quiet else sys.stdout, out_lines), daemon=True),
             threading.Thread(target=_pump, args=(proc.stderr, None if quiet else sys.stderr, err_lines), daemon=True)]
    for t in pumps:
        t.start()
    try:
        proc.wait()
    except BaseException:
        # Ctrl-C reaches comfy.py too (same console): let it cancel its ComfyUI job and exit before giving up on it.
        # A second Ctrl-C while waiting ends the wait and kills it.
        try:
            proc.wait(timeout=CTRL_C_GRACE_S)
        except BaseException:  # noqa: BLE001 - the timeout or a second Ctrl-C
            proc.kill()
            proc.wait()
        raise
    finally:
        for t, pipe in zip(pumps, (proc.stdout, proc.stderr)):
            t.join(timeout=5)
            if not t.is_alive():   # a pipe still held open elsewhere is left to the collector, not closed under its reader
                pipe.close()
    stdout, stderr = "".join(out_lines), "".join(err_lines)
    outputs = []
    for line in stdout.splitlines():
        if line.startswith("output ") and line[7:].strip():
            outputs.append(Path(line[7:].strip()))
    return EngineResult(proc.returncode, outputs, stdout, stderr)

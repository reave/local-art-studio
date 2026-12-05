"""Optional 3D tools: finding Blender and running a script inside it (stdlib only).

Blender is never required for 2D work. A command that needs it calls ``require_blender()``, which exits 2
with a message that names the next step. ``blender()`` looks, in order, at: the profile's ``blender``, a
``blender`` on PATH, then the standard install folders ``%ProgramFiles%\\Blender Foundation\\Blender *\\blender.exe``
(newest version first). A profile ``blender`` that is set but no longer exists means "configured, but missing":
there is no Blender then (no silent fall-back to another one), and the message names that path.
"""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from . import profile

MISSING_MESSAGE = "this step needs Blender; run Setup-Tabletop.ps1 -Plan -Blender"


def _version_key(folder_name: str):
    m = re.fullmatch(r"Blender (\d+(?:\.\d+)*)", folder_name)
    return tuple(int(p) for p in m.group(1).split(".")) if m else None


def _standard_installs() -> list:
    """Blender installs under Program Files, newest first. Folders not named 'Blender <numbers>' are skipped."""
    roots = []
    for var in ("ProgramFiles", "ProgramW6432"):
        value = os.environ.get(var)
        if value and Path(value) not in roots:
            roots.append(Path(value))
    found = []
    for root in roots:
        try:
            children = list((root / "Blender Foundation").iterdir())
        except OSError:
            continue
        for child in children:
            key = _version_key(child.name)
            exe = child / "blender.exe"
            if key is not None and exe.is_file():
                found.append((key, exe))
    found.sort(key=lambda t: t[0], reverse=True)
    return [exe for _, exe in found]


def _configured():
    """The profile's ``blender`` entry (a path text), or None when it has none."""
    try:
        mine = profile.load().get("blender")
    except (OSError, ValueError, AttributeError):
        return None
    return str(mine) if mine else None


def configured_but_missing() -> Path | None:
    """The profile's ``blender`` path when it is set but no file is there, else None."""
    mine = _configured()
    return Path(mine) if mine and not Path(mine).is_file() else None


def missing_message() -> str:
    """Why there is no Blender, with the next step."""
    gone = configured_but_missing()
    if gone is not None:
        return (f"this step needs Blender, and the profile's blender ({gone}) does not exist; fix that path in "
                "tabletop-maps.json, or run Setup-Tabletop.ps1 -Plan -Blender")
    return MISSING_MESSAGE


def blender() -> Path | None:
    """The Blender executable, or None when there is none (also when the profile names one that is gone)."""
    mine = _configured()
    if mine:
        return Path(mine) if Path(mine).is_file() else None
    on_path = shutil.which("blender")
    if on_path:
        return Path(on_path)
    installs = _standard_installs()
    return installs[0] if installs else None


def require_blender() -> Path:
    """The Blender executable; exits 2 with `missing_message` when it is missing."""
    exe = blender()
    if exe is None:
        print(missing_message(), file=sys.stderr)
        raise SystemExit(2)
    return exe


def run_blender(script, args, timeout_s: int = 1800) -> subprocess.CompletedProcess:
    """Run ``blender -b --factory-startup -P script -- args``. Exits 2 when Blender is missing. A timeout comes
    back as a CompletedProcess with returncode 1, so callers treat it as a failed step."""
    exe = require_blender()
    cmd = [str(exe), "-b", "--factory-startup", "-P", str(script), "--", *[str(a) for a in args]]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 1, "", f"Blender timed out after {timeout_s} s")

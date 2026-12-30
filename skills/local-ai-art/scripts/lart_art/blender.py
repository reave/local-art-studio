"""Finding Blender and running a script inside it (stdlib only). Only `render-guides` and `render-shots` need it.

The first of these that is set or found wins: `blender` in this skill's profile, `blender` in the tabletop-maps profile
(that skill's setup can install one), `blender` on PATH, then the newest `Blender Foundation\\Blender <version>` folder
under Program Files. A profile path that no longer exists is an error naming it, never a silent switch to another one.
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

import lart_profile

MISSING = ("this step needs Blender (free, https://www.blender.org/download/). Install it, or put the path of blender.exe "
           "in the profile's \"blender\"; the tabletop-maps skill can also fetch it (Setup-Tabletop.ps1 -Plan -Blender)")


class BlenderMissing(Exception):
    """No usable Blender (comfy turns it into exit 2)."""


def _installs():
    """blender.exe files under Program Files, newest version first."""
    found = {}
    for var in ("ProgramFiles", "ProgramW6432"):
        base = os.environ.get(var)
        if not base:
            continue
        for exe in (Path(base) / "Blender Foundation").glob("Blender */blender.exe"):
            m = re.fullmatch(r"Blender (\d+(?:\.\d+)*)", exe.parent.name)
            if m:
                found[exe] = tuple(int(n) for n in m.group(1).split("."))
    return sorted(found, key=found.get, reverse=True)


def find(cfg):
    """The Blender program. Raises BlenderMissing with the next step."""
    try:
        tabletop = lart_profile.load("tabletop-maps")
    except (OSError, ValueError):
        tabletop = {}
    for name, profile in (("local-ai-art", cfg), ("tabletop-maps", tabletop)):
        path = profile.get("blender") if isinstance(profile, dict) else None
        if path:
            if not Path(path).is_file():
                raise BlenderMissing(f"this step needs Blender, and the path in {name}.json ({path}) does not exist; "
                                     "fix that path, or set it to null to search for Blender")
            return Path(path)
    on_path = shutil.which("blender")
    if on_path:
        return Path(on_path)
    installs = _installs()
    if not installs:
        raise BlenderMissing(MISSING)
    return installs[0]


def run(exe, script, args, timeout_s=1800):
    """Run `script` in a background Blender with the user's add-ons, settings and .blend scripts left out.
    A timeout comes back as a failed CompletedProcess."""
    cmd = [str(exe), "-b", "--factory-startup", "--disable-autoexec", "--python-exit-code", "1",
           "-P", str(script), "--", *map(str, args)]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 1, "", f"Blender timed out after {timeout_s} s")

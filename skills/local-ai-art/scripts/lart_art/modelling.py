"""`build-model`: run a modelling script in Blender (scripts/blender/build_model.py) and put its GLBs in a folder."""
import json
import shutil
import tempfile
from pathlib import Path

from lart_art import blender, shots

SCRIPT = Path(__file__).resolve().parents[1] / "blender" / "build_model.py"


class BuildError(Exception):
    """The script failed or made nothing usable (exit 1). No earlier model was replaced."""


def build(script, out, cfg, minutes=10, say=print):
    script, out = Path(script), Path(out)
    if script.suffix.lower() != ".py" or not script.is_file():
        raise BuildError(f"give a Python script: {script}")
    if out.exists() and not out.is_dir():
        raise BuildError(f"--out must be a folder, not a file: {out}")
    exe = blender.find(cfg)
    work = Path(tempfile.mkdtemp(prefix="lart-build-"))
    try:
        proc = blender.run(exe, SCRIPT, [script.resolve(), work], timeout_s=minutes * 60)
        if proc.returncode != 0 or not (work / "build.json").is_file():
            said = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip().splitlines()
            why = [s for s in said if s.startswith("build_model failed:")] or said[-3:]
            raise BuildError(" | ".join(why) or "Blender gave no reason")
        files = []
        out.mkdir(parents=True, exist_ok=True)
        told = json.loads((work / "build.json").read_text(encoding="utf-8"))
        for name, facts in told["models"].items():
            files.append(shots._place(work / f"{name}.glb", out / f"{name}.glb"))
            size = " x ".join(f"{s:g}" for s in facts["size"])
            say(f"{name}: {size} m (X x Y x Z), {facts['triangles']} triangles"
                + (f", clips: {', '.join(facts['clips'])}" if facts["clips"] else ""))
        for line in told["spins"][:10]:
            say(f"LOOK {line}: a spin, or a heading that crossed from -180 to 180?")
        return files
    finally:
        shutil.rmtree(work, ignore_errors=True)

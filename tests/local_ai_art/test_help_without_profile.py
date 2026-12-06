import os
import shutil
import subprocess
import sys

import comfy


def _run(tmp_path, *args):
    # A PC (or a CI runner) where local-ai-art is not set up yet: empty profile and user homes, and a copy of
    # the scripts with no config.json beside them, because find_legacy migrates a config.json from the
    # skill's own folder or from an old zip install in the user home as if it were a profile
    scripts = tmp_path / "skill" / "scripts"
    if not scripts.exists():
        shutil.copytree(comfy.SCRIPTS_DIR, scripts, ignore=shutil.ignore_patterns("__pycache__"))
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {**os.environ, "LOCAL_ART_STUDIO_HOME": str(home / "profile"), "USERPROFILE": str(home),
           "HOME": str(home), "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, str(scripts / "comfy.py"), *args], capture_output=True, text=True,
                          encoding="utf-8", env=env, timeout=60)


def test_help_works_before_setup(tmp_path):
    for args in (["--help"], ["lora", "--help"], ["animate", "--help"], ["txt2img", "--help"]):
        r = _run(tmp_path, *args)
        assert r.returncode == 0, (args, r.stderr)
        assert "usage:" in r.stdout


def test_a_real_command_still_asks_for_setup(tmp_path):
    r = _run(tmp_path, "status")
    assert r.returncode == 2
    assert "not set up on this PC yet" in r.stderr

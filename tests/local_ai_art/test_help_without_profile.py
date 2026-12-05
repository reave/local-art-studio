import os
import subprocess
import sys

import comfy


def _run(tmp_path, *args):
    # An empty profile home and user home stand in for a PC (or a CI runner) where local-ai-art is not set up
    # yet; the user home matters because an old zip install's config.json there is migrated as a profile
    env = {**os.environ, "LOCAL_ART_STUDIO_HOME": str(tmp_path / "profile"), "USERPROFILE": str(tmp_path),
           "HOME": str(tmp_path), "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, comfy.__file__, *args], capture_output=True, text=True,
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

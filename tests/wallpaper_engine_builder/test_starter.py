"""The starter wallpaper: its own guard passes, and its build has what Install-Guarded.ps1 and Wallpaper Engine need."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

STARTER = Path(__file__).resolve().parents[2] / "skills" / "wallpaper-engine-builder" / "starter"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="needs Node.js")


@pytest.fixture
def project(tmp_path):
    return Path(shutil.copytree(STARTER, tmp_path / "my wallpaper"))


def node(project, tool):
    return subprocess.run([NODE, f"tools/{tool}.mjs"], cwd=project, capture_output=True, encoding="utf-8", timeout=120)


def test_guard_passes_and_leaves_no_build(project):
    r = node(project, "guard")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "guard passed" in r.stdout
    assert not (project / "dist").exists()


def test_guard_fails_when_a_test_fails(project):
    core = project / "src" / "core.js"
    core.write_text(core.read_text("utf-8").replace("LOOP_MS = 120000", "LOOP_MS = 0"), "utf-8")
    assert node(project, "guard").returncode == 1


def test_guard_refuses_a_web_address(project):
    with (project / "src" / "main.js").open("a", encoding="utf-8") as f:
        f.write("\nfetch('https://example.com/');\n")
    r = node(project, "guard")
    assert r.returncode == 1 and "web address" in r.stderr


def test_build(project):
    (project / "art" / "plate.png").write_bytes(b"not a real picture")
    (project / "art" / "preview.jpg").write_bytes(b"x")
    r = node(project, "build")
    assert r.returncode == 0, r.stderr
    dist = project / "dist"
    assert sorted(p.name for p in dist.iterdir()) == ["index.html", "preview.jpg", "project.json", "wallpaper.js"]
    meta = json.loads((dist / "project.json").read_text("utf-8"))
    assert meta["type"] == "web" and meta["file"] == "index.html" and meta["preview"] == "preview.jpg"
    assert 'type="module"' not in (dist / "index.html").read_text("utf-8")
    script = (dist / "wallpaper.js").read_text("utf-8")
    assert "data:image/png;base64," in script
    assert "setInterval" not in script  # the pretend music belongs to `npm start` only


def test_dist_is_ignored():
    assert "dist/" in (STARTER / ".gitignore").read_text("utf-8").split()

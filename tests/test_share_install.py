"""Clean-profile install test of the share package (opt-in: ``pytest -m share``).

Without ``-m share`` these tests are reported as skipped with that reason.

Builds a share zip from a fresh clone of HEAD with a synthetic deny-list (the owner's real one is never read),
then runs tools/check-share.ps1 on it. The check runs every step in pwsh 7 and powershell.exe 5.1 with the
profile, home and temp folders pointed into a fresh temp root. It installs nothing and starts no ComfyUI.
Set LAS_SHARE_INSTALL_TABLETOP=1 to let it run the real Setup-Tabletop -Install (a venv and three pip packages
in the temp root) when the system Python lacks them; then the map steps must PASS in each shell. Otherwise those
steps report SKIP and the check says "map pipeline NOT exercised".
"""
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.share

ROOT = Path(__file__).resolve().parent.parent
CHECK = ROOT / "tools" / "check-share.ps1"
SHELL = shutil.which("pwsh") or shutil.which("powershell")

if SHELL is None or sys.platform != "win32":
    pytest.skip("needs Windows PowerShell", allow_module_level=True)

ROW = re.compile(r"^(PASS|FAIL|SKIP)\s+(pwsh 7|ps 5\.1)\s+(.+?)\s{2,}", re.M)
SHELLS = ("pwsh 7", "ps 5.1") if shutil.which("pwsh") else ("ps 5.1",)
ALWAYS = ("isolation", "extract zip", "legacy config", "Install-Stack -Plan", "Install-Stack wrote nothing",
          "comfy.ps1 status", "Setup-Tabletop -Plan", "claude plugin validate")
MAP_STEPS = ("profile", "tabletop version", "brief check", "layout gen", "guides", "export all", "export glb")
GLB_ROWS = ("export glb wrote map.glb", "generic package lists map.glb")
INSTALL = os.environ.get("LAS_SHARE_INSTALL_TABLETOP") == "1"


def _run_check(zip_path, *extra, timeout=1800, env=None):
    return subprocess.run([SHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(CHECK),
                           "-Zip", str(zip_path), *extra],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          env=env or dict(os.environ), timeout=timeout)


def _rows(text):
    table = {}
    for status, shell, step in ROW.findall(text):
        table.setdefault(shell, {})[step] = status
    return table


@pytest.fixture(scope="module")
def built_zip(tmp_path_factory):
    base = tmp_path_factory.mktemp("share")
    home = base / "home"
    home.mkdir()
    (home / "leak-denylist.txt").write_text("# synthetic\nZorblax Quimby\n", encoding="utf-8")
    env = dict(os.environ, LOCAL_ART_STUDIO_HOME=str(home))
    clone = base / "clone"
    subprocess.run(["git", "clone", "--quiet", str(ROOT), str(clone)], check=True, capture_output=True)
    done = subprocess.run([sys.executable, str(clone / "tools" / "build_share.py"), "build", "--out",
                           str(base / "out" / "local-art-studio")],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    assert done.returncode == 0, done.stdout + done.stderr
    zips = list((base / "out").glob("local-art-studio-*.zip"))
    assert len(zips) == 1
    return zips[0]


def test_check_share_passes_in_both_shells(built_zip):
    done = _run_check(built_zip, *(["-InstallTabletop"] if INSTALL else []))
    table = _rows(done.stdout)
    assert set(table) == set(SHELLS), done.stdout
    for shell in SHELLS:
        rows = table[shell]
        fails = [s for s, st in rows.items() if st == "FAIL"]
        assert not fails, f"{shell}: {fails}\n" + done.stdout[-3000:]
        for step in ALWAYS:
            assert rows.get(step) == "PASS", f"{shell}: {step} is {rows.get(step)}"
        for step in MAP_STEPS:
            expected = "PASS" if INSTALL else rows.get(step)
            assert rows.get(step) == expected and rows.get(step) in ("PASS", "SKIP"), f"{shell}: {step}"
        if rows.get("export glb") == "PASS":
            for step in GLB_ROWS:
                assert rows.get(step) == "PASS", f"{shell}: {step} is {rows.get(step)}"
    assert done.returncode == 0, done.stdout[-3000:]
    if not INSTALL:
        skipped = any(st == "SKIP" for r in table.values() for s, st in r.items() if s in MAP_STEPS)
        assert ("map pipeline NOT exercised" in done.stdout) == skipped


def test_require_full_exits_3_when_a_map_step_is_skipped(built_zip):
    if INSTALL:
        pytest.skip("the map steps run in this configuration")
    done = _run_check(built_zip, "-Shell", "pwsh" if "pwsh 7" in SHELLS else "powershell", "-RequireFull")
    table = _rows(done.stdout)
    if all(st == "PASS" for r in table.values() for s, st in r.items() if s in MAP_STEPS):
        pytest.skip("this PC's Python already has the packages: nothing is skipped")
    assert done.returncode == 3, done.stdout[-2000:]


def test_isolation_holds_from_a_non_utf8_launcher(built_zip):
    git = shutil.which("git")
    bash = None
    if git:
        for rel in ("bin/bash.exe", "../bin/bash.exe", "../../bin/bash.exe"):
            cand = (Path(git).parent / rel).resolve()
            if cand.is_file():
                bash = str(cand)
                break
    if not bash:
        pytest.skip("Git Bash not found")
    cmd = f'"{SHELL}" -NoProfile -File "{CHECK}" -Zip "{built_zip}" -Shell {"pwsh" if "pwsh 7" in SHELLS else "powershell"}'
    done = subprocess.run([bash, "-c", cmd.replace("\\", "/")], capture_output=True, text=True, encoding="utf-8",
                          errors="replace")
    assert _rows(done.stdout)[SHELLS[0]].get("isolation") == "PASS", done.stdout[-2000:]


def test_a_shipped_file_that_prints_the_owners_real_profile_path_fails(built_zip, tmp_path):
    planted = tmp_path / "planted.zip"
    real = Path.home() / ".claude" / "local-art-studio" / "local-ai-art.json"
    with zipfile.ZipFile(built_zip) as src, zipfile.ZipFile(planted, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            data = src.read(info)
            if info.filename == "skills/local-ai-art/scripts/comfy.ps1":
                data = f"Write-Host 'see {real}'\r\n".encode() + data
            dst.writestr(info, data)
    done = _run_check(planted, "-Shell", "pwsh" if "pwsh 7" in SHELLS else "powershell")
    assert _rows(done.stdout)[SHELLS[0]]["comfy.ps1 status"] == "FAIL", done.stdout[-2000:]
    assert done.returncode == 1


def test_a_timeout_fails_the_step_and_does_not_hang(built_zip):
    start = time.time()
    done = _run_check(built_zip, "-Shell", "powershell" if "ps 5.1" in SHELLS else "pwsh", "-TimeoutSec", "1", timeout=300)
    assert "timed out" in done.stdout and done.returncode == 1, done.stdout[-1500:]
    assert time.time() - start < 120


def test_missing_zip_is_bad_input(tmp_path):
    assert _run_check(tmp_path / "nope.zip").returncode == 2

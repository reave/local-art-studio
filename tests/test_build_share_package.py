"""The share build: whitelist, generated plugin files, leak refusal, deterministic zip.

Deny-list strings are synthetic; the owner's real deny-list is never read by these tests.
"""
import io
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import build_share  # noqa: E402

SECRET = "Zorblax Quimby"
_REAL_VALIDATE = build_share.validate_plugin


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "leak-denylist.txt").write_text(f"# synthetic\n{SECRET}\n", encoding="utf-8")
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(home))
    monkeypatch.setattr(build_share, "validate_plugin", lambda folder: ("skipped", "test"))
    return home


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                    "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)


def _write(repo, rel, text="x\n"):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8", newline="\n")


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init", "-q")
    _write(r, ".claude-plugin/plugin.json",
           json.dumps({"name": "local-art-studio", "version": "9.8.7", "description": "Wallpaper Engine too"}))
    _write(r, ".gitignore", "ignored-dir/\n*.log\n__pycache__/\n")
    _write(r, "README.md", "# readme\n")
    _write(r, ".gitattributes", "* text=auto eol=lf\n*.ps1 text eol=crlf\n")
    _write(r, "skills/local-ai-art/scripts/run.ps1", "Write-Host 1\nWrite-Host 2\n")
    for rel in ("skills/local-ai-art/SKILL.md", "skills/local-ai-art/scripts/a.py",
                "skills/tabletop-maps/SKILL.md", "skills/tabletop-maps/assets/m.json",
                "skills/wallpaper-engine-builder/SKILL.md", "docs/plan.md", "tests/test_x.py",
                ".superpowers/note.md", "tools/build_share.py"):
        _write(r, rel)
    _git(r, "add", "-A")
    _git(r, "commit", "-q", "-m", "init")
    return r


def _tree(folder):
    return sorted(p.relative_to(folder).as_posix() for p in Path(folder).rglob("*")
                  if p.is_file() and p.name != build_share.MARKER)


def _build(repo, out, **kw):
    return build_share.build(out, repo=repo, **kw)


def test_output_is_exactly_the_whitelisted_tree(repo, tmp_path):
    r = _build(repo, tmp_path / "out" / "pkg")
    assert _tree(r["out"]) == [
        ".claude-plugin/marketplace.json", ".claude-plugin/plugin.json", "README.md", "VERSION",
        "skills/local-ai-art/SKILL.md", "skills/local-ai-art/scripts/a.py", "skills/local-ai-art/scripts/run.ps1",
        "skills/tabletop-maps/SKILL.md", "skills/tabletop-maps/assets/m.json"]
    assert r["zip"] == tmp_path / "out" / "local-art-studio-9.8.7.zip"
    with zipfile.ZipFile(r["zip"]) as zf:
        assert sorted(zf.namelist()) == _tree(r["out"])


def test_plugin_files(repo, tmp_path):
    out = _build(repo, tmp_path / "pkg")["out"]
    plugin = json.loads((out / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert plugin["name"] == "local-art-studio" and plugin["version"] == "9.8.7"
    assert "wallpaper" not in plugin["description"].lower()
    market = json.loads((out / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    assert [(p["name"], p["source"]) for p in market["plugins"]] == [("local-art-studio", "./")]
    assert "wallpaper" not in json.dumps(market).lower()
    for name in ("plugin.json", "marketplace.json"):  # the repo's own descriptions mention it; the share's must not
        assert "wallpaper" not in (out / ".claude-plugin" / name).read_text(encoding="utf-8").lower()
    commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    assert (out / "VERSION").read_text(encoding="utf-8") == commit + "\n"


def test_real_worktree_build_ships_only_the_two_skills(tmp_path):
    r = build_share.build(tmp_path / "pkg", allow_dirty=True)  # the worktree may hold uncommitted docs
    tree = _tree(r["out"])
    for rel in tree:
        assert rel.startswith(("skills/local-ai-art/", "skills/tabletop-maps/", ".claude-plugin/")) \
            or rel in ("VERSION", "README.md", "INSTALL.md", "THIRD-PARTY.md", "LICENSE", "LICENSE.md", "LICENSE.txt")
    assert not any(p.startswith(("docs/", "tests/", ".superpowers/", ".worktrees/", ".venv/", "tools/"))
                   or "wallpaper-engine-builder" in p or "__pycache__" in p or p.endswith(".pyc") for p in tree)
    assert "skills/local-ai-art/SKILL.md" in tree and "skills/tabletop-maps/SKILL.md" in tree
    for name in ("plugin.json", "marketplace.json"):
        assert "wallpaper" not in (r["out"] / ".claude-plugin" / name).read_text(encoding="utf-8").lower()
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert r["version"] == plugin["version"]


def test_two_builds_give_identical_zips(repo, tmp_path):
    a = _build(repo, tmp_path / "a" / "pkg")["zip"]
    # touch a file so mtimes differ between the two builds
    (repo / "README.md").touch()
    b = _build(repo, tmp_path / "b" / "pkg")["zip"]
    assert a.read_bytes() == b.read_bytes()


def test_zip_is_normalized(repo, tmp_path):
    zip_path = _build(repo, tmp_path / "pkg")["zip"]
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        assert names == sorted(names) and not any("\\" in n or n.startswith("/") for n in names)
        assert zf.comment == b""
        for info in zf.infolist():
            assert info.date_time == (2026, 1, 1, 0, 0, 0)
            assert info.external_attr == 0o100644 << 16
            assert info.comment == b"" and info.create_system == 3 and info.compress_type == zipfile.ZIP_DEFLATED


def test_no_zip_option(repo, tmp_path):
    r = _build(repo, tmp_path / "out" / "pkg", make_zip=False)
    assert r["zip"] is None and not list((tmp_path / "out").glob("*.zip"))


def test_untracked_ignored_and_cache_files_never_ship(repo, tmp_path):
    _write(repo, "skills/local-ai-art/untracked.md")  # untracked
    _write(repo, "skills/local-ai-art/notes.log")  # untracked and ignored
    _write(repo, "skills/local-ai-art/forced.log")  # tracked although ignored
    _write(repo, "skills/local-ai-art/__pycache__/m.cpython-312.pyc", "pyc")
    _write(repo, "skills/tabletop-maps/mod.pyc", "pyc")
    _git(repo, "add", "-f", "skills/local-ai-art/forced.log", "skills/local-ai-art/__pycache__/m.cpython-312.pyc",
         "skills/tabletop-maps/mod.pyc")
    _git(repo, "commit", "-q", "-m", "more")
    tree = _tree(_build(repo, tmp_path / "pkg")["out"])
    assert not any(n.endswith(("untracked.md", "notes.log", "forced.log", ".pyc")) or "__pycache__" in n for n in tree)


def test_optional_root_documents_ship_once_they_exist(repo, tmp_path):
    first = _tree(_build(repo, tmp_path / "one")["out"])
    assert "INSTALL.md" not in first and "THIRD-PARTY.md" not in first
    _write(repo, "INSTALL.md", "# install\n")
    _write(repo, "THIRD-PARTY.md", "# third party\n")
    _write(repo, "LICENSE", "licence\n")
    _write(repo, "docs/INSTALL.md", "# not at the root\n")
    # untracked: still not shipped
    assert "INSTALL.md" not in _tree(_build(repo, tmp_path / "two")["out"])
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "docs")
    tree = _tree(_build(repo, tmp_path / "three")["out"])
    assert {"README.md", "INSTALL.md", "THIRD-PARTY.md", "LICENSE"} <= set(tree)
    assert "docs/INSTALL.md" not in tree


def test_a_planted_leak_refuses_and_leaves_no_output(repo, tmp_path, capsys):
    _write(repo, "skills/tabletop-maps/references/x.md", f"made by {SECRET}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "leak")
    out = tmp_path / "out" / "pkg"
    with pytest.raises(build_share.LeakRefusal) as exc:
        _build(repo, out)
    assert exc.value.hits == ["skills/tabletop-maps/references/x.md: content: deny-listed string #1"]
    assert not out.exists() and not list((tmp_path / "out").glob("*.zip"))


def _cli_in(repo, monkeypatch):
    real_build = build_share.build
    monkeypatch.setattr(build_share, "REPO", repo)
    monkeypatch.setattr(build_share, "build",
                        lambda out, z, **kw: real_build(out, z, repo=repo, **kw))


def test_leak_via_cli_exits_1_without_printing_the_string(repo, tmp_path, monkeypatch, capsys):
    _write(repo, "skills/local-ai-art/SKILL.md", f"by {SECRET.lower()}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "leak")
    _cli_in(repo, monkeypatch)
    out = tmp_path / "out" / "pkg"
    assert build_share.main(["--out", str(out)]) == 1
    captured = capsys.readouterr()
    assert "deny-listed string #1" in captured.out
    assert SECRET.lower() not in (captured.out + captured.err).lower()
    assert not out.exists() and not list((tmp_path / "out").glob("*.zip"))


def test_missing_denylist_refuses_with_exit_2(repo, tmp_path, monkeypatch, _home):
    (_home / "leak-denylist.txt").unlink()
    out = tmp_path / "out" / "pkg"
    with pytest.raises(build_share.BuildError):
        _build(repo, out)
    assert not out.exists()
    _cli_in(repo, monkeypatch)
    assert build_share.main(["--out", str(tmp_path / "o2" / "pkg")]) == 2
    assert not (tmp_path / "o2").exists()


def test_output_folder_rules(repo, tmp_path, monkeypatch):
    with pytest.raises(build_share.BuildError):
        _build(repo, repo / "share-out")  # inside the repo
    full = tmp_path / "full"
    full.mkdir()
    (full / "keep.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(build_share.BuildError):
        _build(repo, full)  # never wipes a folder it did not make
    assert (full / "keep.txt").read_text(encoding="utf-8") == "mine"
    empty = tmp_path / "empty"
    empty.mkdir()
    assert _build(repo, empty)["out"] == Path(os.path.abspath(empty))


def test_default_output_is_outside_the_repo():
    assert ROOT.resolve() not in build_share.DEFAULT_OUT.resolve().parents
    assert build_share.DEFAULT_OUT.parent.name == "local-art-studio-share"


def test_cli_prints_paths_and_reports_validate_failure(repo, tmp_path, monkeypatch, capsys):
    _cli_in(repo, monkeypatch)
    out = tmp_path / "out" / "pkg"
    assert build_share.main(["--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert f"folder: {out.resolve()}" in text and "local-art-studio-9.8.7.zip" in text
    monkeypatch.setattr(build_share, "validate_plugin", lambda folder: ("failed", "bad manifest"))
    assert build_share.main(["--out", str(tmp_path / "out2" / "pkg")]) == build_share.EXIT_VALIDATE_FAILED


def test_validate_is_skipped_without_claude(monkeypatch, tmp_path):
    monkeypatch.setattr(build_share.shutil, "which", lambda name: None)
    status, _ = _REAL_VALIDATE(tmp_path)
    assert status == "skipped"


# ---- fix round 1 -------------------------------------------------------------------------------

def _junction(link, target):
    """A directory junction (no admin rights needed); skips the test where it cannot be made."""
    if os.name != "nt":
        os.symlink(target, link, target_is_directory=True)
        return
    done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
    if done.returncode != 0:
        pytest.skip("cannot create a junction here")


def test_marker_is_in_the_folder_not_in_the_zip(repo, tmp_path):
    r = _build(repo, tmp_path / "out" / "pkg")
    assert (r["out"] / build_share.MARKER).is_file()
    with zipfile.ZipFile(r["zip"]) as zf:
        assert build_share.MARKER not in zf.namelist()


def test_an_earlier_build_is_replaced_but_a_foreign_folder_is_not(repo, tmp_path):
    out = tmp_path / "out" / "pkg"
    _build(repo, out)
    (out / "stale.txt").write_text("old", encoding="utf-8")
    _build(repo, out)  # carries the marker: replaced
    assert not (out / "stale.txt").exists()
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "mydoc.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(build_share.BuildError, match="not an earlier share build"):
        _build(repo, foreign)
    assert (foreign / "mydoc.txt").read_text(encoding="utf-8") == "keep"


def test_default_output_with_a_decoy_is_refused(repo, tmp_path, monkeypatch, capsys):
    default = tmp_path / "tmpdir" / "local-art-studio-share" / "local-art-studio"
    default.mkdir(parents=True)
    (default / "mydoc.txt").write_text("keep", encoding="utf-8")
    monkeypatch.setattr(build_share, "DEFAULT_OUT", default)
    _cli_in(repo, monkeypatch)
    assert build_share.main(["build"]) == 2
    assert (default / "mydoc.txt").read_text(encoding="utf-8") == "keep"


def test_links_are_refused_as_out_or_parent(repo, tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    _junction(link, real)
    with pytest.raises(build_share.BuildError, match="link"):
        _build(repo, link)
    with pytest.raises(build_share.BuildError, match="link"):
        _build(repo, link / "pkg")
    assert list(real.iterdir()) == []


def test_a_foreign_zip_is_refused_up_front_and_survives(repo, tmp_path):
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    foreign = out_dir / "local-art-studio-9.8.7.zip"
    foreign.write_bytes(b"not mine")
    with pytest.raises(build_share.BuildError, match="zip path already exists"):
        _build(repo, out_dir / "pkg")
    assert foreign.read_bytes() == b"not mine" and not (out_dir / "pkg").exists()
    # --no-zip never touches it, even when the build is refused for a leak
    _write(repo, "skills/tabletop-maps/leak.md", f"{SECRET}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "leak")
    with pytest.raises(build_share.LeakRefusal):
        _build(repo, out_dir / "pkg", make_zip=False)
    assert foreign.read_bytes() == b"not mine"


def test_our_own_earlier_zip_is_replaced_and_leak_cleanup_removes_only_this_runs_files(repo, tmp_path, monkeypatch):
    out = tmp_path / "out" / "pkg"
    first = _build(repo, out)["zip"]
    assert first.with_name(first.name + build_share.ZIP_MARKER_SUFFIX).is_file()
    assert _build(repo, out)["zip"] == first
    _write(repo, "skills/tabletop-maps/leak.md", f"{SECRET}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "leak")
    with pytest.raises(build_share.LeakRefusal):
        _build(repo, out)  # refused on the folder scan: our own earlier zip (sidecar matches) goes too
    side = first.with_name(first.name + build_share.ZIP_MARKER_SUFFIX)
    assert not first.exists() and not side.exists()
    # a leak that only the zip scan can see: the zip this run wrote is removed with its sidecar
    monkeypatch.setattr(build_share, "leak_scan", lambda root, notes=None, **kw:
                        ["x: zip-comment: deny-listed string #1"] if str(root).endswith(".zip") else [])
    with pytest.raises(build_share.LeakRefusal):
        _build(repo, tmp_path / "out2" / "pkg")
    assert not list((tmp_path / "out2").glob("*"))


def test_a_leak_refusal_leaves_a_zip_whose_sidecar_does_not_match(repo, tmp_path):
    out = tmp_path / "out" / "pkg"
    first = _build(repo, out)["zip"]
    side = first.with_name(first.name + build_share.ZIP_MARKER_SUFFIX)
    first.write_bytes(first.read_bytes() + b"edited by someone")   # the sidecar no longer matches
    _write(repo, "skills/tabletop-maps/leak.md", f"{SECRET}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "leak")
    with pytest.raises(build_share.BuildError, match="zip path already exists"):
        _build(repo, out)
    with pytest.raises(build_share.LeakRefusal):
        _build(repo, out, make_zip=False)
    assert first.read_bytes().endswith(b"edited by someone") and side.is_file()


def test_a_preexisting_empty_out_survives_a_failed_build(repo, tmp_path):
    out = tmp_path / "empty-out"
    out.mkdir()
    _write(repo, "skills/tabletop-maps/leak.md", f"{SECRET}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "leak")
    with pytest.raises(build_share.LeakRefusal):
        _build(repo, out)
    assert out.is_dir() and list(out.iterdir()) == []


def test_dirty_tree_is_refused_listing_the_paths(repo, tmp_path, monkeypatch, capsys):
    (repo / "README.md").write_text("# edited\n", encoding="utf-8")
    with pytest.raises(build_share.BuildError, match="README.md"):
        _build(repo, tmp_path / "out" / "pkg")
    assert not (tmp_path / "out").exists()
    _cli_in(repo, monkeypatch)
    assert build_share.main(["--out", str(tmp_path / "out" / "pkg")]) == 2
    assert "README.md" in capsys.readouterr().err


def test_allow_dirty_builds_the_working_tree_and_marks_version(repo, tmp_path):
    (repo / "README.md").write_text("# edited\n", encoding="utf-8", newline="\n")
    r = _build(repo, tmp_path / "pkg", allow_dirty=True)
    assert (r["out"] / "README.md").read_text(encoding="utf-8") == "# edited\n"
    assert (r["out"] / "VERSION").read_text(encoding="utf-8").strip().endswith("-dirty")


def test_a_deleted_tracked_file_fails_the_build(repo, tmp_path):
    (repo / "skills" / "local-ai-art" / "scripts" / "a.py").unlink()
    with pytest.raises(build_share.BuildError):
        _build(repo, tmp_path / "a" / "pkg")
    with pytest.raises(build_share.BuildError, match="missing"):
        _build(repo, tmp_path / "b" / "pkg", allow_dirty=True)
    assert not (tmp_path / "a").exists() and not (tmp_path / "b").exists()


def test_bytes_come_from_the_commit_with_attribute_eol_rules(repo, tmp_path):
    zip_path = _build(repo, tmp_path / "pkg")["zip"]
    with zipfile.ZipFile(zip_path) as zf:
        assert zf.read("skills/local-ai-art/scripts/run.ps1") == b"Write-Host 1\r\nWrite-Host 2\r\n"
        assert zf.read("skills/local-ai-art/scripts/a.py") == b"x\n"


def test_a_fresh_clone_of_the_commit_gives_a_byte_identical_zip(repo, tmp_path):
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(repo), str(clone)], check=True, capture_output=True)
    try:
        a = _build(repo, tmp_path / "a" / "pkg")["zip"]
        b = _build(clone, tmp_path / "b" / "pkg")["zip"]
        assert a.read_bytes() == b.read_bytes()
    finally:
        shutil.rmtree(clone, ignore_errors=True)


def test_dangerous_out_folders_are_refused(repo, tmp_path, monkeypatch):
    home = tmp_path / "fakehome"
    (home / "Downloads").mkdir(parents=True)
    monkeypatch.setattr(build_share.Path, "home", staticmethod(lambda: home))
    for bad in (Path(tmp_path.anchor), home, home / "Downloads", home / "Desktop", tmp_path):
        with pytest.raises(build_share.BuildError):
            _build(repo, bad)
    assert _build(repo, home / "Downloads" / "share")["out"].is_dir()  # a sub-folder is fine


def test_leak_report_survives_a_narrow_console(repo, tmp_path, monkeypatch):
    _write(repo, "skills/tabletop-maps/caf\u00e9-\u00f1-\u65e5\u672c.md", f"{SECRET}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "leak")
    _cli_in(repo, monkeypatch)
    raw = io.BytesIO()
    console = io.TextIOWrapper(raw, encoding="ascii")  # strict: would raise on the file name
    monkeypatch.setattr(sys, "stdout", console)
    code = build_share.main(["--out", str(tmp_path / "out" / "pkg")])
    console.flush()
    assert code == 1
    text = raw.getvalue().decode("ascii")
    assert "deny-listed string #1" in text and SECRET.lower() not in text.lower()


def _commit_png(repo, rel, text):
    """Commit a small PNG whose iTXt chunk (compressed, so the raw bytes do not show it) holds `text`."""
    from PIL import Image, PngImagePlugin
    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", text, zip=True)
    target = repo / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (4, 4), "white").save(target, pnginfo=info)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "png")


def test_without_pillow_the_scan_notes_the_image_and_the_build_refuses(repo, tmp_path, monkeypatch):
    _commit_png(repo, "skills/tabletop-maps/assets/pic.png", SECRET)
    monkeypatch.setitem(sys.modules, "PIL", None)   # `from PIL import ...` now raises ImportError
    notes = []
    build_share.leak_scan(repo / "skills", notes, require_denylist=True)
    assert any("not scanned" in n and "pic.png" in n for n in notes), notes
    out = tmp_path / "out" / "pkg"
    with pytest.raises(build_share.BuildError, match="could not check"):
        _build(repo, out)
    assert not out.exists() and not list((tmp_path / "out").glob("*.zip"))


def test_without_pillow_the_raw_byte_pass_still_runs(repo, monkeypatch):
    from PIL import Image
    target = repo / "skills" / "tabletop-maps" / "assets" / "raw.png"
    target.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(buf, format="PNG")
    target.write_bytes(buf.getvalue() + SECRET.encode("utf-8"))   # trailing data, which no parser reads
    monkeypatch.setitem(sys.modules, "PIL", None)
    hits = build_share.leak_scan(repo / "skills", [], require_denylist=True)
    assert any("deny-listed string #1" in h for h in hits), hits


def test_a_note_alone_refuses_with_exit_2_through_the_cli(repo, tmp_path, monkeypatch, capsys):
    _commit_png(repo, "skills/tabletop-maps/assets/pic.png", "harmless")
    monkeypatch.setitem(sys.modules, "PIL", None)
    _cli_in(repo, monkeypatch)
    assert build_share.main(["build", "--out", str(tmp_path / "out" / "pkg")]) == 2
    assert "could not check" in capsys.readouterr().err


def test_build_share_ps1_stops_with_exit_2_when_its_python_has_no_pillow(tmp_path):
    shell = shutil.which("pwsh") or shutil.which("powershell")
    if shell is None or sys.platform != "win32":
        pytest.skip("needs PowerShell on Windows")
    base = Path(sys.base_prefix) / "python.exe"
    if not base.is_file():
        pytest.skip("no base python.exe")
    if subprocess.run([str(base), "-I", "-c", "import PIL"], capture_output=True).returncode == 0:
        pytest.skip("the base Python has Pillow, so there is nothing to refuse")
    env = dict(os.environ, LAS_BUILD_PYTHON=str(base))
    done = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                           str(ROOT / "tools" / "build-share.ps1"), "--out", str(tmp_path / "out" / "pkg")],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    assert done.returncode == 2, done.stdout + done.stderr
    assert "Pillow" in done.stdout and not (tmp_path / "out").exists()


def test_a_refused_zip_path_leaves_the_earlier_build_folder_untouched(repo, tmp_path):
    out = tmp_path / "out" / "pkg"
    first = _build(repo, out)
    zip_path = first["zip"]
    before = _tree(out)
    assert before
    zip_path.with_name(zip_path.name + build_share.ZIP_MARKER_SUFFIX).unlink()   # the zip is now "foreign"
    with pytest.raises(build_share.BuildError, match="zip path already exists"):
        _build(repo, out)
    assert _tree(out) == before


def test_build_share_ps1_exits_2_when_las_build_python_is_not_a_file(tmp_path):
    shell = shutil.which("pwsh") or shutil.which("powershell")
    if shell is None or sys.platform != "win32":
        pytest.skip("needs PowerShell on Windows")
    env = dict(os.environ, LAS_BUILD_PYTHON=str(tmp_path / "no-such-python.exe"))
    done = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                           str(ROOT / "tools" / "build-share.ps1"), "--out", str(tmp_path / "out" / "pkg")],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    assert done.returncode == 2, done.stdout + done.stderr   # no fallback to the repo .venv or PATH
    assert "LAS_BUILD_PYTHON" in done.stdout and not (tmp_path / "out").exists()

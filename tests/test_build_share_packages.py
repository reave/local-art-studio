"""Named share packages (friend, full) and the claude.ai skill zips.

Deny-list strings are synthetic; the owner's real deny-list is never read by these tests.
"""
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import build_share  # noqa: E402

SECRET = "Zorblax Quimby"
SKILLS = ("local-ai-art", "tabletop-maps", "wallpaper-engine-builder", "motion-video")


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


def _skill_md(name, description="Does a thing."):
    return f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n"


def _commit_repo(r, descriptions=None):
    descriptions = descriptions or {}
    _git(r, "init", "-q")
    _write(r, ".claude-plugin/plugin.json",
           json.dumps({"name": "local-art-studio", "version": "9.8.7", "description": "repo description"}))
    _write(r, ".gitignore", "__pycache__/\n*.log\n")
    _write(r, ".gitattributes", "* text=auto eol=lf\n")
    _write(r, "README.md", "# readme\n")
    for skill in SKILLS:
        _write(r, f"skills/{skill}/SKILL.md", _skill_md(skill, descriptions.get(skill, "Does a thing.")))
        _write(r, f"skills/{skill}/scripts/run.ps1", f"Write-Host {skill}\n")
        _write(r, f"skills/{skill}/references/a.md", "reference\n")
    _write(r, "docs/plan.md")
    _write(r, "tests/test_x.py")
    _git(r, "add", "-A")
    _git(r, "commit", "-q", "-m", "init")


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    _commit_repo(r)
    return r


def _tree(folder):
    return sorted(p.relative_to(folder).as_posix() for p in Path(folder).rglob("*")
                  if p.is_file() and p.name != build_share.MARKER)


def _build(repo, out, **kw):
    return build_share.build(out, repo=repo, **kw)


def test_manifest_declares_friend_and_full():
    manifest = build_share.load_manifest()
    assert list(manifest["packages"]) == ["friend", "full"]
    assert manifest["packages"]["friend"]["skills"] == ["local-ai-art", "tabletop-maps"]
    assert manifest["packages"]["full"]["skills"] == ["local-ai-art", "tabletop-maps", "wallpaper-engine-builder",
                                                      "motion-video"]
    description = manifest["packages"]["full"]["description"]
    assert "wallpaper" in description.lower() and len(description) <= 200
    assert "wallpaper" not in manifest["plugin"]["description"].lower()


def test_unknown_package_is_refused(repo, tmp_path):
    with pytest.raises(build_share.BuildError, match="unknown package"):
        _build(repo, tmp_path / "pkg", package="nope")


def test_friend_is_the_default_and_byte_identical_to_the_old_path(repo, tmp_path):
    default = _build(repo, tmp_path / "a" / "pkg")
    named = _build(repo, tmp_path / "b" / "pkg", package="friend")
    # the old path: a manifest with a top-level "skills" list and no "packages"
    old_manifest = build_share.load_manifest()
    old_manifest["skills"] = old_manifest["packages"]["friend"]["skills"]
    del old_manifest["packages"]
    old_path = tmp_path / "old-manifest.json"
    old_path.write_text(json.dumps(old_manifest), encoding="utf-8")
    old = _build(repo, tmp_path / "c" / "pkg", manifest_path=old_path)
    assert default["zip"].name == "local-art-studio-9.8.7.zip"
    assert default["zip"].read_bytes() == named["zip"].read_bytes() == old["zip"].read_bytes()
    assert _tree(default["out"]) == _tree(old["out"])
    assert not any("wallpaper" in p for p in _tree(default["out"]))
    plugin = json.loads((default["out"] / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert "wallpaper" not in plugin["description"].lower()
    assert default["claude_ai"] == [] and not (tmp_path / "a" / "claude-ai").exists()


def test_full_package_holds_all_three_skills(repo, tmp_path):
    r = _build(repo, tmp_path / "out" / "pkg", package="full")
    assert r["zip"] == tmp_path / "out" / "local-art-studio-full-9.8.7.zip"
    tree = _tree(r["out"])
    for skill in SKILLS:
        assert f"skills/{skill}/SKILL.md" in tree
    assert not any(p.startswith(("docs/", "tests/")) for p in tree)
    manifest = build_share.load_manifest()
    description = manifest["packages"]["full"]["description"]
    plugin = json.loads((r["out"] / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    market = json.loads((r["out"] / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    assert plugin["description"] == description == market["description"] == market["plugins"][0]["description"]
    assert "wallpaper" in plugin["description"].lower() and len(plugin["description"]) <= 200
    with zipfile.ZipFile(r["zip"]) as zf:
        assert sorted(zf.namelist()) == tree


def test_full_and_friend_zips_do_not_collide(repo, tmp_path):
    a = _build(repo, tmp_path / "out" / "friend")
    b = _build(repo, tmp_path / "out" / "full", package="full")
    assert a["zip"] != b["zip"] and a["zip"].exists() and b["zip"].exists()


def test_cli_package_flag(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(build_share, "REPO", repo)
    seen = {}

    def fake_build(out, make_zip, **kw):
        seen.update(kw, out=out)
        return {"out": out, "zip": None, "files": 0, "version": "1", "notes": [], "validate": "skipped",
                "validate_text": "", "dirty": False, "claude_ai": []}
    monkeypatch.setattr(build_share, "build", fake_build)
    assert build_share.main(["--package", "full", "--claude-ai", "--no-zip"]) == 0
    assert seen["package"] == "full" and seen["claude_ai"] is True
    assert seen["out"] == build_share.default_out("full") != build_share.default_out("friend")
    assert build_share.main(["--no-zip"]) == 0 and seen["package"] == "friend" and seen["claude_ai"] is False


# ---- claude.ai zips ---------------------------------------------------------------------------------------

def test_claude_ai_zips_hold_one_skill_each(repo, tmp_path):
    r = _build(repo, tmp_path / "out" / "pkg", package="full", claude_ai=True)
    zdir = tmp_path / "out" / "claude-ai"
    assert sorted(p.name for p in zdir.glob("*.zip")) == sorted(f"{s}.zip" for s in SKILLS)
    assert [p.name for p in r["claude_ai"]] == [f"{s}.zip" for s in SKILLS]
    for skill in SKILLS:
        with zipfile.ZipFile(zdir / f"{skill}.zip") as zf:
            names = zf.namelist()
            assert names == sorted(names)
            assert names == [f"{skill}/SKILL.md", f"{skill}/references/a.md", f"{skill}/scripts/run.ps1"]
            short = build_share.load_manifest()["claude_ai_descriptions"][skill]
            md = zf.read(f"{skill}/SKILL.md").decode("utf-8")
            assert md == _skill_md(skill, json.dumps(short))
            assert build_share.skill_description(md) == short
            assert zf.read(f"{skill}/scripts/run.ps1") == (f"Write-Host {skill}" + chr(10)).encode()
            assert not any(n.startswith(("docs", "tests", ".claude-plugin", "README")) or "/skills/" in n
                           for n in names)
            for info in zf.infolist():
                assert info.date_time == (2026, 1, 1, 0, 0, 0) and info.comment == b""


def test_claude_ai_friend_package_writes_two_zips(repo, tmp_path):
    _build(repo, tmp_path / "out" / "pkg", claude_ai=True)
    assert sorted(p.name for p in (tmp_path / "out" / "claude-ai").glob("*.zip")) \
        == ["local-ai-art.zip", "tabletop-maps.zip"]


def test_claude_ai_zips_apply_the_plugin_exclusions(repo, tmp_path):
    _write(repo, "skills/local-ai-art/__pycache__/m.cpython-312.pyc", "pyc")
    _write(repo, "skills/local-ai-art/mod.pyc", "pyc")
    _write(repo, "skills/local-ai-art/forced.log", "log")
    _git(repo, "add", "-f", "skills/local-ai-art/__pycache__/m.cpython-312.pyc", "skills/local-ai-art/mod.pyc",
         "skills/local-ai-art/forced.log")
    _git(repo, "commit", "-q", "-m", "more")
    _build(repo, tmp_path / "out" / "pkg", claude_ai=True)
    with zipfile.ZipFile(tmp_path / "out" / "claude-ai" / "local-ai-art.zip") as zf:
        assert not any("pyc" in n or "__pycache__" in n or n.endswith(".log") for n in zf.namelist())


def test_claude_ai_zips_are_deterministic(repo, tmp_path):
    _build(repo, tmp_path / "a" / "pkg", claude_ai=True)
    _build(repo, tmp_path / "b" / "pkg", claude_ai=True)
    for skill in ("local-ai-art", "tabletop-maps"):
        assert (tmp_path / "a" / "claude-ai" / f"{skill}.zip").read_bytes() \
            == (tmp_path / "b" / "claude-ai" / f"{skill}.zip").read_bytes()


def _manifest_with(tmp_path, **shorts):
    manifest = build_share.load_manifest()
    for skill, value in shorts.items():
        skill = skill.replace("_", "-")
        if value is None:
            manifest["claude_ai_descriptions"].pop(skill)
        else:
            manifest["claude_ai_descriptions"][skill] = value
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


def test_manifest_claude_ai_descriptions_fit_the_limit():
    shorts = build_share.load_manifest()["claude_ai_descriptions"]
    assert sorted(shorts) == sorted(SKILLS)
    assert all(0 < len(v) <= 200 for v in shorts.values())


def test_claude_ai_description_over_200_fails_and_names_the_skill(repo, tmp_path):
    path = _manifest_with(tmp_path, tabletop_maps="y" * 201)
    out = tmp_path / "out" / "pkg"
    with pytest.raises(build_share.BuildError) as exc:
        _build(repo, out, claude_ai=True, manifest_path=path)
    assert "tabletop-maps" in str(exc.value) and "201" in str(exc.value) and "local-ai-art" not in str(exc.value)
    assert not out.exists() and not list((tmp_path / "out").glob("**/*.zip"))
    _build(repo, out, manifest_path=path)  # without --claude-ai the map is not checked


def test_claude_ai_description_of_exactly_200_passes(repo, tmp_path):
    path = _manifest_with(tmp_path, tabletop_maps="y" * 200)
    _build(repo, tmp_path / "out" / "pkg", claude_ai=True, manifest_path=path)


def test_claude_ai_skill_without_a_description_entry_fails(repo, tmp_path):
    path = _manifest_with(tmp_path, tabletop_maps=None)
    with pytest.raises(build_share.BuildError, match="tabletop-maps"):
        _build(repo, tmp_path / "out" / "pkg", claude_ai=True, manifest_path=path)


def test_wallpaper_entry_only_matters_for_full(repo, tmp_path):
    path = _manifest_with(tmp_path, wallpaper_engine_builder="w" * 250)
    _build(repo, tmp_path / "a" / "pkg", claude_ai=True, manifest_path=path)
    with pytest.raises(build_share.BuildError, match="wallpaper-engine-builder"):
        _build(repo, tmp_path / "b" / "pkg", package="full", claude_ai=True, manifest_path=path)


def test_plugin_build_keeps_the_long_description_and_the_zip_carries_the_short_one(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    long = ("Long routing text for Claude Code. " * 20).strip()
    _commit_repo(r, {"tabletop-maps": long})
    res = _build(r, tmp_path / "out" / "pkg", claude_ai=True)
    plugin_md = (res["out"] / "skills" / "tabletop-maps" / "SKILL.md").read_text(encoding="utf-8")
    assert build_share.skill_description(plugin_md) == long and len(long) > 200
    with zipfile.ZipFile(res["zip"]) as zf:
        assert build_share.skill_description(zf.read("skills/tabletop-maps/SKILL.md")) == long
    short = build_share.load_manifest()["claude_ai_descriptions"]["tabletop-maps"]
    with zipfile.ZipFile(tmp_path / "out" / "claude-ai" / "tabletop-maps.zip") as zf:
        assert build_share.skill_description(zf.read("tabletop-maps/SKILL.md")) == short
        assert "Long routing" not in zf.read("tabletop-maps/SKILL.md").decode("utf-8")


def test_replace_description_changes_only_that_value():
    body = "name: a\nother: keep me\n"
    for front in ("description: plain", 'description: "quoted: x"', "description: >\n  folded\n  more"):
        src = f"---\n{body}{front}\nlast: 1\n---\n\nBody text\n"
        out = build_share.replace_description(src.encode(), 'new: "d"').decode()
        assert out == f'---\n{body}description: "new: \\"d\\""\nlast: 1\n---\n\nBody text\n'
        assert build_share.skill_description(out) == 'new: "d"'


def test_replace_description_takes_a_whole_block_with_blank_lines():
    for mark in (">", "|"):
        pre = "name: a\nother: keep me\n"
        block = f"description: {mark}\n  one\n  two\n\n  three\n"
        for tail in ("last: 1\n", "\nlast: 1\n", ""):
            src = f"---\n{pre}{block}{tail}---\n\nBody text\n"
            assert build_share.skill_description(src) == ("one two three" if mark == ">" else "one\ntwo\nthree")
            out = build_share.replace_description(src.encode(), "new").decode()
            assert out == f'---\n{pre}description: "new"\n{tail}---\n\nBody text\n', (mark, tail)
            assert build_share.skill_description(out) == "new"
    crlf = "---\r\nname: a\r\ndescription: >\r\n  one\r\n\r\n  two\r\nlast: 1\r\n---\r\n".encode()
    assert build_share.replace_description(crlf, "n").decode() == \
        '---\r\nname: a\r\ndescription: "n"\r\nlast: 1\r\n---\r\n'


def test_replace_description_keeps_crlf_and_bom():
    src = "﻿---\r\nname: a\r\ndescription: old\r\n---\r\nbody\r\n".encode()
    out = build_share.replace_description(src, "new").decode()
    assert out == '﻿---\r\nname: a\r\ndescription: "new"\r\n---\r\nbody\r\n'


def test_replace_description_without_frontmatter_fails():
    with pytest.raises(build_share.BuildError):
        build_share.replace_description(b"no frontmatter", "x")
    with pytest.raises(build_share.BuildError):
        build_share.replace_description(b"---\nname: a\n---\n", "x")


@pytest.mark.parametrize("front,expected", [
    ("description: plain text", "plain text"),
    ('description: "quoted: text"', "quoted: text"),
    ("description: 'it''s fine'", "it's fine"),
    ("description: >\n  folded over\n  two lines\nother: 1", "folded over two lines"),
    ("description: |\n  literal\n  lines", "literal\nlines"),
])
def test_skill_description_parsing(front, expected):
    assert build_share.skill_description(f"---\nname: a\n{front}\n---\nbody\n") == expected


def test_skill_description_missing():
    assert build_share.skill_description("no frontmatter") is None
    assert build_share.skill_description("---\nname: a\n---\n") is None


def test_leak_in_a_skill_refuses_everything(repo, tmp_path):
    _write(repo, "skills/tabletop-maps/references/b.md", f"made for {SECRET}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "leak")
    out = tmp_path / "out" / "pkg"
    with pytest.raises(build_share.LeakRefusal) as exc:
        _build(repo, out, claude_ai=True)
    assert SECRET not in "".join(exc.value.hits)
    assert not out.exists() and not list((tmp_path / "out").glob("**/*.zip"))


def test_claude_ai_leak_scan_runs_over_each_zip(repo, tmp_path, monkeypatch):
    """Even when the plugin folder looks clean, a leak in a claude.ai zip is refused and nothing is left."""
    real = build_share.claude_ai_entries

    def tainted(sources, skill, manifest=None):
        entries = real(sources, skill, manifest)
        if skill == "tabletop-maps":
            entries[f"{skill}/extra.md"] = f"hello {SECRET}\n".encode()
        return entries
    monkeypatch.setattr(build_share, "claude_ai_entries", tainted)
    out = tmp_path / "out" / "pkg"
    with pytest.raises(build_share.LeakRefusal) as exc:
        _build(repo, out, claude_ai=True)
    assert any(h.startswith("claude-ai/") and "tabletop-maps.zip" in h for h in exc.value.hits)
    assert SECRET not in "".join(exc.value.hits)
    assert not out.exists()
    assert not list((tmp_path / "out").glob("**/*.zip")) and not list((tmp_path / "out").glob("**/*.share-marker"))


def test_claude_ai_never_overwrites_a_foreign_zip(repo, tmp_path):
    zdir = tmp_path / "out" / "claude-ai"
    zdir.mkdir(parents=True)
    (zdir / "local-ai-art.zip").write_bytes(b"not ours")
    with pytest.raises(build_share.BuildError, match="not an earlier share build"):
        _build(repo, tmp_path / "out" / "pkg", claude_ai=True)
    assert (zdir / "local-ai-art.zip").read_bytes() == b"not ours"


def test_claude_ai_rebuild_replaces_its_own_zips(repo, tmp_path):
    _build(repo, tmp_path / "out" / "pkg", claude_ai=True)
    _build(repo, tmp_path / "out" / "pkg", claude_ai=True)
    assert len(list((tmp_path / "out" / "claude-ai").glob("*.zip"))) == 2


def test_claude_ai_removes_its_own_zips_of_skills_the_package_no_longer_has(repo, tmp_path):
    zdir = tmp_path / "out" / "claude-ai"
    _build(repo, tmp_path / "out" / "full", package="full", claude_ai=True)
    assert (zdir / "wallpaper-engine-builder.zip").is_file()
    foreign = zdir / "notes.zip"
    foreign.write_bytes(b"not ours")
    forged = zdir / "other-skill.zip"
    forged.write_bytes(b"has a wrong marker")
    forged.with_name(forged.name + build_share.ZIP_MARKER_SUFFIX).write_text("0" * 64 + "\n", encoding="utf-8")
    _build(repo, tmp_path / "out" / "pkg", claude_ai=True)    # friend: two skills
    assert not (zdir / "wallpaper-engine-builder.zip").exists()
    assert not (zdir / ("wallpaper-engine-builder.zip" + build_share.ZIP_MARKER_SUFFIX)).exists()
    assert sorted(p.name for p in zdir.glob("*.zip")) == ["local-ai-art.zip", "notes.zip", "other-skill.zip",
                                                           "tabletop-maps.zip"]
    assert foreign.read_bytes() == b"not ours" and forged.is_file()


def test_a_refused_claude_ai_build_keeps_the_earlier_zips(repo, tmp_path):
    zdir = tmp_path / "out" / "claude-ai"
    _build(repo, tmp_path / "out" / "full", package="full", claude_ai=True)
    _write(repo, "skills/tabletop-maps/references/b.md", f"made for {SECRET}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "leak")
    with pytest.raises(build_share.LeakRefusal):
        _build(repo, tmp_path / "out" / "pkg", claude_ai=True)
    assert (zdir / "wallpaper-engine-builder.zip").is_file()


def test_real_manifest_full_build_from_the_worktree(tmp_path):
    r = build_share.build(tmp_path / "pkg", allow_dirty=True, package="full")
    tree = _tree(r["out"])
    assert "skills/wallpaper-engine-builder/SKILL.md" in tree
    assert r["zip"].name.startswith("local-art-studio-full-")

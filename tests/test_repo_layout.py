import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import leakpatterns  # noqa: E402
from leakpatterns import GPU_NAMES, HARD_CODED_SKILL_PATH, PERSONAL_HOME  # noqa: E402,F401


def test_plugin_manifest():
    data = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert data["name"] == "local-art-studio"
    assert data["description"]
    assert data["version"]


def test_marketplace_lists_plugin():
    data = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    assert len(data["plugins"]) == 1
    assert data["plugins"][0]["name"] == "local-art-studio"
    assert data["plugins"][0]["source"] == "./"


def _frontmatter(path):
    """(name, description) from a SKILL.md's YAML frontmatter; description whitespace-normalised."""
    text = path.read_text(encoding="utf-8")
    match = re.match(r"---\r?\n(.*?)\r?\n---", text, re.DOTALL)
    assert match, f"{path} has no frontmatter"
    block = match.group(1)
    name = re.search(r"^name:\s*(.+?)\s*$", block, re.MULTILINE)
    desc = re.search(r"^description:\s*(.+?)(?=^\S|\Z)", block, re.MULTILINE | re.DOTALL)
    assert desc, f"{path} has no description"
    value = " ".join(desc.group(1).strip().strip(">|-").split())
    return (name.group(1).strip("\"'") if name else None), value


def test_each_skill_has_frontmatter():
    skill_files = sorted((ROOT / "skills").glob("*/SKILL.md"))
    assert skill_files, "expected at least one skill"
    for path in skill_files:
        name, value = _frontmatter(path)
        assert name == path.parent.name
        assert 0 < len(value) <= 1024, f"{path} description length {len(value)}"


ENGINE = ROOT / "skills" / "local-ai-art"
SECTIONS = ("## Setup", "## Making art", "## Licences and model choice", "## Using it from other skills")


def _denylist():
    return leakpatterns.denylist()


def _leaks(path):
    return leakpatterns.text_leaks(path.read_text(encoding="utf-8"))


def test_denylist_is_used_only_when_present(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(tmp_path))
    doc = tmp_path / "doc.md"
    doc.write_text("Made by Somebody Example.\n", encoding="utf-8")
    assert _leaks(doc) == []  # no deny-list file: that check is skipped
    (tmp_path / "leak-denylist.txt").write_text("# comment\n\nsomebody example\n", encoding="utf-8-sig")
    assert _leaks(doc) == ["deny-listed string #1"]  # case-insensitive, comments and blanks ignored


def test_skill_sections():
    text = (ENGINE / "SKILL.md").read_text(encoding="utf-8")
    for heading in SECTIONS:
        assert re.search(rf"^{re.escape(heading)}\s*$", text, re.MULTILINE), f"SKILL.md lacks '{heading}'"
    assert not _leaks(ENGINE / "SKILL.md"), _leaks(ENGINE / "SKILL.md")


def test_skill_states_licence_and_profile_rules():
    text = (ENGINE / "SKILL.md").read_text(encoding="utf-8")
    assert "~/.claude/local-art-studio/" in text
    assert "license accept" in text and "exit code 5" in text.lower()
    assert "skill_dir" in text
    assert "-Groups" in text


def test_shared_docs_have_no_owner_details():
    docs = [ENGINE / "README.md", *sorted((ENGINE / "references").glob("*.md"))]
    leaks = {p.name: _leaks(p) for p in docs}
    assert not any(leaks.values()), leaks


def test_config_json_ignored():
    result = subprocess.run(
        ["git", "check-ignore", "skills/local-ai-art/config.json"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


WE = ROOT / "skills" / "wallpaper-engine-builder"
WE_REFERENCES = ("art-pipeline", "engine-architecture", "environment-probe", "pitfalls",
                 "regression-guard", "smooth-motion", "testing-and-budget", "we-web-api",
                 "span-and-layout", "ground-map", "glossary")
WE_SCRIPTS = ("Get-WallpaperHostInfo.ps1", "Install-Wallpaper.ps1", "Measure-WallpaperGpuMemory.ps1",
              "Test-InstalledWallpaper.ps1", "Read-ProbeOverCdp.mjs", "WallpaperEngine.ps1",
              "Install-Guarded.ps1", "Restore-Wallpaper.ps1")


def test_we_builder_layout():
    needed = [WE / "SKILL.md", WE / "README.md", WE / "profile.example.json",
              WE / "probe" / "index.html", WE / "probe" / "project.json", WE / "probe" / "probe.txt",
              *(WE / "references" / f"{n}.md" for n in WE_REFERENCES),
              *(WE / "scripts" / n for n in WE_SCRIPTS)]
    missing = [str(p.relative_to(ROOT)) for p in needed if not p.is_file()]
    assert not missing, missing


# Facts about one person's machine that must never ship. Only generic patterns live in the repo; each
# developer's own names, screens and project titles go in their personal deny-list (see CONTRIBUTING.md),
# which these tests read when it exists and never print.
WE_OWNER_PATTERNS = {
    "drive path": r"(?<![A-Za-z0-9])[A-Z]:[\\/]",
    # Any Windows user-profile folder, not one person's name (placeholders like <you>, %USERNAME%, $env: and Public pass).
    "user profile path": r"[A-Za-z]:[\\/]Users[\\/](?!<|%|\$|Public\b)[^\\/\s]+",
}
for _i, _s in enumerate(leakpatterns.denylist()):
    WE_OWNER_PATTERNS[f"deny-listed string #{_i + 1}"] = r"\s+".join(map(re.escape, _s.split()))
WE_OWNER_PATTERNS = {label: "(?i)" + pat for label, pat in WE_OWNER_PATTERNS.items()}
WE_TEXT_SUFFIXES = {".md", ".json", ".html", ".txt", ".ps1", ".mjs", ".py", ".js", ".css", ".yml", ".yaml"}


def _we_text_files():
    return sorted(p for p in WE.rglob("*") if p.is_file() and (p.suffix.lower() in WE_TEXT_SUFFIXES or p.name == ".gitignore"))


def _we_owner_hits_in(path):
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    return [label for label, pat in WE_OWNER_PATTERNS.items() if re.search(pat, text)]


def _we_owner_hits():
    hits = {}
    for p in _we_text_files():
        found = _we_owner_hits_in(p)
        if found:
            hits[str(p.relative_to(WE)).replace("\\", "/")] = found
    return hits


# Files the text scan may skip: none today. A binary asset added later must be listed here on purpose.
WE_BINARY_ALLOWED = set()


def test_we_leak_scan_covers_every_shipped_file():
    """No extension is silently skipped: every file under the skill is scanned or explicitly allowed as binary."""
    walked = {p.relative_to(WE).as_posix() for p in WE.rglob("*") if p.is_file()}
    tracked = subprocess.run(["git", "ls-files", "skills/wallpaper-engine-builder"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout.split()
    tracked = {t.removeprefix("skills/wallpaper-engine-builder/") for t in tracked}
    assert tracked <= walked, sorted(tracked - walked)
    scanned = {p.relative_to(WE).as_posix() for p in _we_text_files()}
    skipped = walked - scanned
    assert skipped <= WE_BINARY_ALLOWED, f"unscanned files (add the suffix or list as binary): {sorted(skipped - WE_BINARY_ALLOWED)}"
    for name in scanned:
        assert b"\x00" not in (WE / name).read_bytes(), f"{name} looks binary but is scanned as text"


def test_we_denylist_patterns_catch_and_spare():
    assert re.search(WE_OWNER_PATTERNS["drive path"], r"saved to D:\art\x")
    assert not re.search(WE_OWNER_PATTERNS["drive path"], "a ratio of 16:9")
    profile_path = WE_OWNER_PATTERNS["user profile path"]
    for leak in (r"C:\Users\someone\Documents", "d:/users/a.b/x", r"C:\Users\Admin"):
        assert re.search(profile_path, leak), f"user profile path misses {leak!r}"
    for generic in (r"C:\Users\<you>\.claude", r"C:\Users\%USERNAME%", r"C:\Users\$env:USERNAME",
                    r"C:\Users\Public\Documents", "the users of this skill"):
        assert not re.search(profile_path, generic), f"user profile path flags {generic!r}"


def test_we_profile_docs_update_one_key_with_update_web_profile():
    """Save-WebProfile replaces the whole file; saving one key goes through Update-WebProfile."""
    text = _flat(_we_skill_text())
    assert "Update-WebProfile" in text
    assert not re.search(r"\bsave\b[^.]{0,80}\bwith `?Save-WebProfile", text, re.IGNORECASE), "SKILL.md saves a key with Save-WebProfile"


def test_we_skill_has_no_owner_strings():
    hits = _we_owner_hits()
    assert not hits, hits


def test_we_skill_generic_leaks():
    leaks = {str(p.relative_to(WE)): _leaks(p) for p in _we_text_files()}
    leaks = {k: v for k, v in leaks.items() if v}
    assert not leaks, leaks


WE_SECTIONS = ("## Platforms", "## Files in this skill", "## Hard rules",
               "## Phase 1: Discovery and probing", "## Phase 2: Mockups", "## Phase 3: Plan",
               "## Phase 4: Engine", "## Phase 5: Art", "## Phase 5b: Smooth motion",
               "## Phase 6: Budget and regression guard", "## Phase 7: Install",
               "## Phase 8: Real-desk testing", "## Wallpaper Engine facts", "## The profile",
               "## Handing over")
# Each hard rule as key phrases (all must appear in the Hard rules section, case-insensitive),
# so the wording can change without breaking the test.
WE_HARD_RULES = {
    "free only": (r"nothing may cost money", r"\bfree\b"),
    "mockups first": (r"mockups? (first|before)",),
    "map before you move": (r"map before you move",),
    "smooth over clever": (r"smooth over clever",),
    "guard every install": (r"guard every install",),
    "approvals only on the user's own typed words": (r"own typed words", r"\bin (the )?chat\b", r"\brelayed\b"),
    "ask before generating while the user games": (r"\bgam(e|es|ing)\b", r"\b(same|this) PC\b",
                                                    r"\bask\b.{0,60}\bbefore generating\b"),
}
WE_ART_COMMANDS = ("repaint", "repaint-sprite", "cutout", "upscale", "cut-cycle", "loop-repick",
                   "guard", "batch", "review", "txt2img", "img2img")


def _we_skill_text():
    return (WE / "SKILL.md").read_text(encoding="utf-8")


def _flat(text):
    """Collapse whitespace so key phrases match across Markdown line wraps."""
    return " ".join(text.split())


def _section(text, heading):
    start = re.search(rf"^{re.escape(heading)}\s*$", text, re.MULTILINE)
    assert start, f"SKILL.md lacks '{heading}'"
    end = re.search(r"^## ", text[start.end():], re.MULTILINE)
    return text[start.end(): start.end() + end.start()] if end else text[start.end():]


def test_we_builder_skill_sections():
    text = _we_skill_text()
    positions = []
    for heading in WE_SECTIONS:
        m = re.search(rf"^{re.escape(heading)}\s*$", text, re.MULTILINE)
        assert m, f"SKILL.md lacks '{heading}'"
        positions.append(m.start())
    assert positions == sorted(positions), "SKILL.md headings are out of order"

    rules = _flat(_section(text, "## Hard rules"))
    for label, phrases in WE_HARD_RULES.items():
        missing = [p for p in phrases if not re.search(p, rules, re.IGNORECASE)]
        assert not missing, f"hard rule '{label}' lacks {missing}"

    # Art goes through local-ai-art, found via its profile's skill_dir, never a fixed install path.
    assert "local-ai-art" in text
    assert "local-ai-art.json" in text and "skill_dir" in text and "comfy.ps1" in text
    assert not re.search(r"\.claude[\\/]skills[\\/]", text), "hard-coded skill install path"
    assert not HARD_CODED_SKILL_PATH.search(text), "hard-coded local-ai-art install path"
    for cmd in WE_ART_COMMANDS:
        assert re.search(rf"`{re.escape(cmd)}[` ]", text), f"SKILL.md does not name the `{cmd}` command"
    for flag in ("--model", "--control"):
        assert flag in text, f"SKILL.md does not name {flag}"

    _, desc = _frontmatter(WE / "SKILL.md")
    assert len(desc) <= 1024, f"description length {len(desc)}"
    assert re.search(r"use (it )?whenever", desc, re.IGNORECASE), "description lost its 'use whenever' triggers"


def test_we_builder_skill_lessons():
    text = _flat(_we_skill_text())
    lessons = {
        "audio one packet behind": r"one packet behind",
        "span-lost fix": r"layout: null",
        "span-lost layout 1": r"layout: 1",
        "span-lost verify": r"WPEDesktopCEFWindow",
        "getWallpaper prints nothing": r"getWallpaper.{0,80}prints nothing",
        "stop rules show Windows' wallpaper": r"stop rule.{0,120}Windows' own wallpaper",
        "harness reads lower than the desk": r"harness.{0,80}(lower|less)",
        "threshold calibration then baseline": r"calibrate.{0,200}baseline",
        "guarded installer ships": r"scripts/Install-Guarded\.ps1",
        "restore ships": r"scripts/Restore-Wallpaper\.ps1",
        "profile file": r"wallpaper-engine-builder\.json",
    }
    missing = [label for label, pat in lessons.items() if not re.search(pat, text, re.IGNORECASE | re.DOTALL)]
    assert not missing, missing


def test_we_skill_md_is_leak_free():
    path = WE / "SKILL.md"
    assert not _we_owner_hits_in(path), _we_owner_hits_in(path)
    assert not _leaks(path), _leaks(path)


def _we_reference_text(*names):
    """The named references (all of them when none are named), whitespace-collapsed."""
    paths = [WE / "references" / f"{n}.md" for n in names] if names else sorted((WE / "references").glob("*.md"))
    return _flat("\n".join(p.read_text(encoding="utf-8") for p in paths if p.is_file()))


# Each lesson the references must teach, as key phrases (all must appear, case-insensitive,
# across Markdown line wraps), so the wording can change without breaking the test.
WE_REFERENCE_LESSONS = {
    "workshop study: bone puppets": (r"bone puppet",),
    "workshop study: masked warps": (r"masked warps?", r"soft (grayscale )?mask"),
    "workshop study: desynced loops dividing the main loop": (r"desynced", r"divides? the wallpaper'?s? (main )?loop"),
    "workshop study: audio one packet behind": (r"one packet behind",),
    "image-bitmap memory: close bitmaps": (r"close (the )?ImageBitmaps?",),
    "image-bitmap memory: bitmaps are GPU-resident": (r"bitmaps are GPU-resident too",),
    "audio level: silence level and AGC floor": (r"silence level", r"AGC floor"),
    "audio device: WE's recording device": (r"recording device",),
    "audio device: per-app routers hide players": (r"per-app audio routers?.{0,120}hide players",),
    "stop rules vs the Windows background": (r"stop rule.{0,160}Windows' own wallpaper",),
    "harness vs real desk": (r"harness.{0,120}(lower|less) than the real desk", r"Measure-WallpaperGpuMemory"),
}
# The span-lost fix must be complete in span-and-layout.md itself (SKILL.md points there for it).
WE_SPAN_FIX_LESSONS = {
    "span fix: where it lives": (r"\.general\.wallpaperconfig", r"selectedwallpapers\.Monitor"),
    "span fix: the broken state": (r"layout: null",),
    "span fix: the repair": (r"layout: 1", r"back up `?config\.json", r"stop(ped)? `?wallpaper64"),
    "span fix: verify": (r"WPEDesktopCEFWindow", r"boundingBox"),
    "span fix: never while WE runs": (r"never edit `?config\.json`? while Wallpaper Engine runs",),
}


def test_we_builder_references_cover_lessons():
    gaps = {}
    for lessons, text in ((WE_REFERENCE_LESSONS, _we_reference_text()),
                          (WE_SPAN_FIX_LESSONS, _we_reference_text("span-and-layout"))):
        for label, phrases in lessons.items():
            missing = [p for p in phrases if not re.search(p, text, re.IGNORECASE)]
            if missing:
                gaps[label] = missing
    assert not gaps, "references lack these lessons (lesson: unmatched phrases): " + "; ".join(
        f"{label}: {missing}" for label, missing in gaps.items())


def test_we_ground_map_reference_has_format():
    text = _we_reference_text("ground-map")
    for key in ("horizon.vp", "personHeight", "floors", "doors", "occluders", "depthOrder", "places",
                "lanes", "far", "paths"):
        assert f"`{key}`" in text, f"ground-map.md does not define `{key}`"
    for formula in (r"x = vp\.x \+ X \* 1000 / z", r"y = vp\.y \+ camera \* 1000 / z",
                    r"z = camera \* 1000 / \(y - vp\.y\)", r"X = \(x - vp\.x\) \* z / 1000"):
        assert re.search(formula, text), f"ground-map.md lacks the projection formula /{formula}/"
    # The procedure, in order: horizon and two size references, then floors and occluders, then paths.
    proc = text[text.find("## Measuring procedure"):]
    assert proc.startswith("## Measuring procedure"), "ground-map.md lacks '## Measuring procedure'"
    steps = [r"horizon.{0,40}two.{0,60}(size )?references? first", r"floors and occluders", r"then the paths"]
    found = [re.search(s, proc, re.IGNORECASE) for s in steps]
    assert all(found), f"ground-map.md procedure lacks {[s for s, m in zip(steps, found) if not m]}"
    starts = [m.start() for m in found]
    assert starts == sorted(starts), "ground-map.md procedure is out of order (horizon, floors/occluders, paths)"


def test_we_art_pipeline_is_local_by_default():
    text = _we_reference_text("art-pipeline")
    assert re.search(r"local by default", text, re.IGNORECASE)
    for needle in ("local-ai-art", "skill_dir", "comfy.ps1"):
        assert needle in text, f"art-pipeline.md does not name {needle}"
    for cmd in WE_ART_COMMANDS:
        assert re.search(rf"`{re.escape(cmd)}[` ]", text), f"art-pipeline.md does not name the `{cmd}` command"
    assert re.search(r"hosted.{0,120}user'?s? (choice|picks?|chooses)", text, re.IGNORECASE), \
        "art-pipeline.md must say a hosted generator is only the user's choice"


PROFILE_KEYS = ("span", "vram_cap_mb", "harness_cap_mb", "wallpapers", "install_ignore", "backup_root",
                "rules", "games_on_this_pc", "local_ai_art")


def test_we_profile_example_has_every_key_and_only_placeholders():
    import json
    path = WE / "profile.example.json"
    assert path.is_file(), "profile.example.json missing"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data) == set(PROFILE_KEYS), set(data) ^ set(PROFILE_KEYS)
    assert not _we_owner_hits_in(path), _we_owner_hits_in(path)
    assert not _leaks(path), _leaks(path)
    span = data["span"]
    assert set(span) == {"width", "height", "screens", "dpr"}
    assert span["screens"] and set(span["screens"][0]) == {"x", "y", "w", "h", "rotation"}
    assert set(data["wallpapers"][0]) == {"name", "repo", "installed_build"}
    assert isinstance(data["local_ai_art"], bool)
    assert "my-wallpaper" in json.dumps(data)
    # Caps are unmistakably placeholders (no number to copy as a real cap); rotation is the host probe's string.
    assert data["vram_cap_mb"] is None and data["harness_cap_mb"] is None
    assert all(isinstance(s["rotation"], str) for s in span["screens"])


def test_we_docs_point_at_profile_example():
    for name in ("README.md", "SKILL.md"):
        assert "profile.example.json" in (WE / name).read_text(encoding="utf-8"), name


# ---------------------------------------------------------------- technique and knowledge references (plan 2)
NEW_REFERENCES = ("brief-format.md", "comfyui-basics.md", "repaint-recipes.md", "animation-recipes.md",
                  "guided-3d.md", "batch-and-queue.md", "lora.md", "pixel-art.md", "cinematic.md", "film-loop.md", "fight.md",
                  "acting.md", "scene.md")
NEW_COMMANDS = ("repaint", "repaint-sprite", "upscale", "cutout", "image3d", "cut-cycle", "loop-repick", "guard",
                "batch", "review", "make-pose-sheet", "check-guided", "pixelate", "pixel-export", "render-guides",
                "render-shots", "build-model", "retarget", "act", "fight", "film", "scene new")
BRIEF_USES = ("anime", "paint", "tabletop-map", "tabletop-token", "tabletop-prop", "wallpaper-plate", "sprite",
              "loop", "model3d")
BRIEF_KEYS = ("subject", "use", "style", "references", "size", "transparent", "grid", "commercial", "loras", "notes")
REFS = ENGINE / "references"


def _text(path):
    return path.read_text(encoding="utf-8")


def test_new_references_exist_and_are_clean():
    for name in NEW_REFERENCES:
        path = REFS / name
        assert path.is_file(), f"references/{name} is missing"
        text = _text(path)
        assert text.startswith("# "), f"{name} should start with a title"
        assert len(text.strip().splitlines()) > 20, f"{name} looks empty"
        assert not _leaks(path), (name, _leaks(path))
        assert not PERSONAL_HOME.search(text), f"{name} names a personal Windows folder"


def test_skill_recipe_table_names_every_new_command():
    text = _text(ENGINE / "SKILL.md")
    for cmd in NEW_COMMANDS:
        assert re.search(rf"`{re.escape(cmd)}[ `]", text), f"SKILL.md does not name `{cmd}`"
    assert not PERSONAL_HOME.search(text)


def test_skill_points_at_every_new_reference():
    text = _text(ENGINE / "SKILL.md")
    for name in NEW_REFERENCES:
        assert f"references/{name}" in text, f"SKILL.md does not point at references/{name}"


def test_reference_links_resolve():
    for path in [ENGINE / "SKILL.md", *sorted(REFS.glob("*.md"))]:
        for name in re.findall(r"references/([\w.-]+\.md)", _text(path)):
            assert (REFS / name).is_file(), f"{path.name} links to references/{name}, which does not exist"


def test_brief_format_lists_every_use_and_field():
    text = _text(REFS / "brief-format.md")
    for use in BRIEF_USES:
        assert f"`{use}`" in text, f"brief-format.md does not name the use '{use}'"
        assert text.count(f'"use": "{use}"') >= 1, f"brief-format.md has no example for '{use}'"
    for key in BRIEF_KEYS:
        assert f"`{key}`" in text, f"brief-format.md does not describe `{key}`"
    for kind in ("square", "hex-flat", "hex-pointy"):
        assert kind in text


def test_docs_state_the_exit_codes():
    text = _text(ENGINE / "SKILL.md")
    for code in (1, 2, 3, 5, 6, 7, 8):
        assert re.search(rf"exit code {code}\b", text, re.IGNORECASE), f"SKILL.md does not explain exit code {code}"


def test_guard_rules_are_documented():
    text = (_text(ENGINE / "SKILL.md") + _text(REFS / "repaint-recipes.md") + _text(REFS / "animation-recipes.md")
            + _text(REFS / "batch-and-queue.md"))
    for needle in ("artguard.json", "approved.json", "owner_ok", "tighten", "guard approve", ".rejected"):
        assert needle in text, f"the docs never mention {needle!r}"
    assert re.search(r"own (typed )?words", text, re.IGNORECASE)
    assert re.search(r"never (?:from |on )?a relayed", text, re.IGNORECASE)


def test_image3d_limits_are_documented():
    text = _text(REFS / "guided-3d.md") + _text(ENGINE / "SKILL.md")
    assert "vertex-colour" in text and "untextured" in text and "700k" in text
    assert "DINOv3" in text and "manual" in text.lower()


def test_tabletop_default_is_sdxl_base_and_links_the_why():
    text = _text(REFS / "brief-format.md")
    assert "sdxl_base" in text and "model-picks.md" in text
    assert "--out" in _text(REFS / "repaint-recipes.md") and "file" in _text(REFS / "repaint-recipes.md")


# ---------------------------------------------------------------- consistency with LoRAs (plan 3b)
LORA_SUBCOMMANDS = ("list", "register", "new", "add", "expand", "gate", "sheet", "mark", "calibrate", "build", "prune",
                    "config", "approve", "train", "stop", "status", "eval", "pick")
# The developer's own project names (from their personal deny-list) must never reach shipped docs or code
_DENY = leakpatterns.denylist()
LORA_DOC_FORBIDDEN = re.compile("|".join(re.escape(s) for s in _DENY), re.IGNORECASE) if _DENY else re.compile(r"(?!x)x")
# the guard docs predate this page and say "the owner's"; the new page says "the user's"
LORA_REF_FORBIDDEN = re.compile(r"the owner's|owner's own", re.IGNORECASE)
LORA_DOC_FILES = ("SKILL.md", "README.md", "references/lora.md", "references/setup.md",
                  "references/troubleshooting.md", "references/brief-format.md", "references/batch-and-queue.md")


def test_lora_reference_is_leak_free_and_generic():
    path = REFS / "lora.md"
    assert path.is_file(), "references/lora.md is missing"
    text = _text(path)
    assert not _leaks(path), _leaks(path)
    assert not PERSONAL_HOME.search(text)
    assert "<stack>" in text, "lora.md should write the stack folder as <stack>"
    assert not LORA_REF_FORBIDDEN.search(text), "lora.md says the owner's; write the user's"
    for name in LORA_DOC_FILES:
        found = LORA_DOC_FORBIDDEN.search(_text(ENGINE / name))
        assert not found, f"{name} names {found.group(0)!r}"


LEAK_SCAN_SUFFIXES = {".py", ".ps1", ".json", ".md", ".txt", ".html", ".css", ".js", ".toml", ".yml", ".yaml"}


def _engine_code_files():
    """Every text file of the skill's scripts and assets (no __pycache__)."""
    return sorted(p for d in (ENGINE / "scripts", ENGINE / "assets") for p in d.rglob("*")
                  if p.is_file() and p.suffix.lower() in LEAK_SCAN_SUFFIXES and "__pycache__" not in p.parts)


def test_scripts_and_assets_name_no_deny_listed_project():
    """The same names as the docs scan, in the code that ships: scripts\\** and assets\\**."""
    files = _engine_code_files()
    assert any(p.name == "train.py" for p in files) and any(p.name == "Train-Lora.ps1" for p in files)
    hits = {}
    for p in files:
        found = LORA_DOC_FORBIDDEN.findall(p.read_text(encoding="utf-8-sig", errors="replace"))
        if found:
            hits[p.relative_to(ENGINE).as_posix()] = sorted(set(found))
    assert not hits, hits


def test_skill_names_every_lora_subcommand():
    text = _text(ENGINE / "SKILL.md")
    for sub in LORA_SUBCOMMANDS:
        assert re.search(rf"`lora {sub}[ `]", text), f"SKILL.md does not name `lora {sub}`"
    assert "references/lora.md" in text


def test_skill_description_still_fits_after_lora_rows():
    _, value = _frontmatter(ENGINE / "SKILL.md")
    assert len(value) <= 1024, len(value)
    assert re.search(r"consisten|LoRA", value), "the description should say the skill can keep a subject consistent"


def test_skill_states_the_lora_rules():
    text = _text(ENGINE / "SKILL.md")
    assert "lora train --detach" in text
    for cmd in ("lora approve", "lora register", "license accept"):
        assert cmd in text
    assert re.search(r"own typed (words|yes)", text)
    assert re.search(r"lora eval.{0,200}`?(comfy |\$comfy )?free", text, re.DOTALL), "eval must be followed by free"
    assert re.search(r"exit code 6", text, re.IGNORECASE) and re.search(r"exit code 3", text, re.IGNORECASE)
    for w in ("train", "training"):
        assert w in text.lower()


def test_lora_reference_covers_the_lessons():
    text = _text(REFS / "lora.md")
    lowered = text.lower()
    for needle in ("controlnet", "seed", "49,408", "0xc0000142", "nvlddmkm", "reboot", "tokenizer",
                   "gradient checkpointing", "0.7 s/step", "hero forge", "publisher art", "0.85", "0.45",
                   "needs-eyes", "dinov3", "lora register", "commercial_output", "lora train --detach", "lora stop",
                   "lora eval", "lora pick", "comfy free", "train.lock", "timing.jsonl", "noobai", "sdxl_base",
                   "zk_hero", "<stack>"):
        assert needle in lowered, f"lora.md never mentions {needle!r}"
    for heading in ("When to use a LoRA", "Kinds", "Before training", "Settings", "Time", "Eval", "Licences",
                    "Incidents"):
        assert re.search(rf"^#+ .*{re.escape(heading)}", text, re.MULTILINE | re.IGNORECASE), f"lora.md lacks '{heading}'"
    assert not re.search(r"restricted\|no", text), "a raw | inside a table cell breaks the table"
    assert not re.search(r"yes\|restricted", text), "write the choices in words, not with a raw |"


def test_other_docs_cover_lora():
    assert "loras" in _text(REFS / "brief-format.md") and "lora.md" in _text(REFS / "brief-format.md")
    setup = _text(REFS / "setup.md")
    assert "training" in setup and re.search(r"reuse", setup, re.IGNORECASE)
    trouble = _text(REFS / "troubleshooting.md")
    assert "lora" in trouble.lower() and "0xC0000142" in trouble and "lora.md" in trouble


def _table_blocks(text):
    block = []
    for line in text.splitlines() + [""]:
        if line.startswith("|"):
            block.append(line)
        elif block:
            yield block
            block = []


def test_no_raw_pipe_inside_a_table_cell():
    for path in (ENGINE / "SKILL.md", REFS / "lora.md", REFS / "brief-format.md", REFS / "troubleshooting.md",
                 REFS / "setup.md"):
        if not path.is_file():
            continue
        for block in _table_blocks(_text(path)):
            counts = {len(re.findall(r"(?<!\\)\|", row)) for row in block}
            assert len(counts) == 1, f"{path.name}: a table row has a different number of cells: {block[0][:60]}"


def test_lora_docs_answer_the_cold_reader_questions():
    text = _text(REFS / "lora.md")
    for needle in ("--prompts", "--no-trigger", "train.launch.log", "dinov3_hf", "Common mistakes", "additive",
                   "--subset", "wildcards", "model.safetensors", "--model sdxl_base", "sheet_files", "--from-manifest"):
        assert needle.lower() in text.lower() or needle in text, f"lora.md never mentions {needle!r}"
    skill = _text(ENGINE / "SKILL.md")
    assert "--prompts" in skill and "`training`" in skill and "additive" in skill
    assert "train.launch.log" in _text(REFS / "troubleshooting.md")


TM = ROOT / "skills" / "tabletop-maps"
TM_SECTIONS = ("## Setup", "## Making a map", "## Exporting to a tabletop", "## Using it from other skills")
TM_TEXT_SUFFIXES = {".md", ".json", ".txt", ".ps1", ".py"}


def _tm_files():
    return sorted(p for p in TM.rglob("*") if p.is_file() and "__pycache__" not in p.parts)


def test_tabletop_maps_layout():
    needed = [TM / "SKILL.md", TM / "README.md", TM / "profile.example.json",
              *(TM / "scripts" / n for n in ("tabletop.ps1", "tabletop.py", "Setup-Tabletop.ps1", "SetupLogic.ps1")),
              *(TM / "scripts" / "tmaps" / n for n in ("__init__.py", "profile.py", "engine.py"))]
    missing = [str(p.relative_to(ROOT)) for p in needed if not p.is_file()]
    assert not missing, missing
    assert not (TM / ".keep").exists()
    text = (TM / "SKILL.md").read_text(encoding="utf-8")
    for heading in TM_SECTIONS:
        assert re.search(rf"^{re.escape(heading)}\s*$", text, re.MULTILINE), f"SKILL.md lacks '{heading}'"


def test_tabletop_maps_leak_scan_covers_every_file():
    """Every shipped file is a text type the leak scan reads; a binary asset added later must be listed on purpose."""
    skipped = [p.relative_to(TM).as_posix() for p in _tm_files() if p.suffix.lower() not in TM_TEXT_SUFFIXES]
    assert not skipped, f"unscanned files: {skipped}"
    tracked = subprocess.run(["git", "ls-files", "skills/tabletop-maps"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout.split()
    walked = {p.relative_to(ROOT).as_posix() for p in _tm_files()}
    assert set(tracked) <= walked, sorted(set(tracked) - walked)


def test_tabletop_maps_has_no_leaks():
    leaks = {p.relative_to(TM).as_posix(): _leaks(p) for p in _tm_files()}
    leaks = {k: v for k, v in leaks.items() if v}
    assert not leaks, leaks
    for p in _tm_files():
        assert not _we_owner_hits_in(p), (p.name, _we_owner_hits_in(p))


def test_tabletop_maps_profile_example_is_not_a_real_profile():
    data = json.loads((TM / "profile.example.json").read_text(encoding="utf-8"))
    assert set(data) == {"python", "art_skill_dir", "blender", "default_grid", "platforms", "style_defaults", "rules"}
    assert "<" in data["python"], "the example's Python path must be a placeholder"


# ---------------------------------------------------------------- tabletop-maps docs (plan 4, task 13)
TM_REFERENCES = ("pipeline", "layout-format", "grids", "painting", "formats", "platforms", "scale",
                 "licences-output", "handoffs", "optimise", "blender", "talespire", "print")
# every CLI command (and subcommand) the parser knows; each must be in SKILL.md's command table
TM_COMMANDS = ("version", "brief check", "layout check", "layout gen", "layout show", "guides", "paint", "token",
               "prop", "prop3d", "render3d preview", "render3d stl-token", "optimise", "roof", "anim", "check", "overlay",
               "export")
TM_PLATFORMS = ("Foundry", "Roll20", "TaleSpire", "Owlbear Rodeo", "custom app")
TM_FLAGS = ("--lora", "--personal", "--allow-no-art", "--out-dir", "--mode", "--denoise")


def _tm_text(path):
    return path.read_text(encoding="utf-8")


def test_tabletop_maps_headings_in_order_and_description_fits():
    text = _tm_text(TM / "SKILL.md")
    positions = []
    for heading in TM_SECTIONS:
        m = re.search(rf"^{re.escape(heading)}\s*$", text, re.MULTILINE)
        assert m, f"SKILL.md lacks '{heading}'"
        positions.append(m.start())
    assert positions == sorted(positions), "SKILL.md headings are out of order"
    _, desc = _frontmatter(TM / "SKILL.md")
    assert 0 < len(desc) <= 1024, f"description length {len(desc)}"
    for word in ("battle map", "VTT", "token", "prop", "hex", "square", "Foundry", "Roll20", "TaleSpire", "D&D"):
        assert word.lower() in desc.lower(), f"description lacks {word!r}"
    assert not re.search(r"\bStub\b", text), "SKILL.md still says it is a stub"


def test_tabletop_maps_skill_command_table_names_every_command():
    text = _tm_text(TM / "SKILL.md")
    table = "\n".join(line for line in text.splitlines() if line.startswith("|"))
    for cmd in TM_COMMANDS:
        assert re.search(rf"`{re.escape(cmd)}[ `]", table), f"SKILL.md's command table lacks `{cmd}`"
    for flag in TM_FLAGS:
        assert flag in text, f"SKILL.md never names {flag}"
    assert "exit 2" in text.lower() or "exit code 2" in text.lower()
    assert "painting needs the local-ai-art skill" in text


def _tm_help(*words):
    result = subprocess.run([sys.executable, "-I", str(TM / "scripts" / "tabletop.py"), *words, "--help"],
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, (words, result.stderr)
    return result.stdout


def test_tabletop_maps_commands_match_the_parser():
    """Commands, subcommands and flags in SKILL.md's table are exactly the parser's own."""
    top = re.search(r"\{([a-z0-9,-]+)\}", _tm_help()).group(1).split(",")
    assert sorted(top) == sorted({c.split()[0] for c in TM_COMMANDS}), top
    for parent in ("brief", "layout", "render3d"):
        subs = re.search(r"\{([a-z0-9,-]+)\}", _tm_help(parent)).group(1).split(",")
        assert sorted(subs) == sorted(c.split()[1] for c in TM_COMMANDS if c.startswith(parent + " ")), subs
    rows = [line for line in _tm_text(TM / "SKILL.md").splitlines() if line.startswith("| `")]
    seen = set()
    for row in rows:
        first = row.split("`")[1]
        cmd = max((c for c in TM_COMMANDS if first == c or first.startswith(c + " ")), key=len, default=None)
        if cmd is None:
            continue
        seen.add(cmd)
        flags = set(re.findall(r"--[a-z][a-z-]*", first))
        helped = set(re.findall(r"--[a-z][a-z-]*", _tm_help(*cmd.split())))
        assert flags == helped - {"--help"}, f"`{cmd}` row flags differ from --help: {sorted(flags ^ (helped - {'--help'}))}"
    assert seen == set(TM_COMMANDS), sorted(set(TM_COMMANDS) - seen)


def test_tabletop_maps_references_exist_and_are_linked():
    skill = _tm_text(TM / "SKILL.md")
    for name in TM_REFERENCES:
        path = TM / "references" / f"{name}.md"
        assert path.is_file(), f"references/{name}.md is missing"
        text = _tm_text(path)
        assert text.startswith("# "), f"{name}.md should start with a title"
        assert len(text.strip().splitlines()) > 12, f"{name}.md looks empty"
        assert f"references/{name}.md" in skill, f"SKILL.md does not point at references/{name}.md"
        assert not PERSONAL_HOME.search(text), f"{name}.md names a personal Windows folder"
    for path in [TM / "SKILL.md", *sorted((TM / "references").glob("*.md"))]:
        text = _tm_text(path)
        for m in re.finditer(r"references/([\w.-]+\.md)", text):
            before, after = text[max(0, m.start() - 40):m.start()], text[m.end():m.end() + 12]
            if "local-ai-art" in before or re.search(r"\bits `$", before) or after.lstrip("` ").startswith("there"):
                continue  # a reference in local-ai-art's own folder
            assert (TM / "references" / m.group(1)).is_file(),                 f"{path.name} links to references/{m.group(1)}, which is missing"
    assert "assets/layout.schema.md" in _tm_text(TM / "references" / "layout-format.md")


def test_tabletop_maps_platforms_names_all_five_targets():
    text = _flat(_tm_text(TM / "references" / "platforms.md"))
    for target in TM_PLATFORMS:
        assert re.search(re.escape(target), text, re.IGNORECASE), f"platforms.md does not name {target!r}"
    assert "dd-import" in text and "levels[0].background" in text.replace(" ", "")
    assert re.search(r"no map import", text, re.IGNORECASE), "platforms.md must say TaleSpire has no map import"
    assert "manifest.json" in text and "layout.json" in text


def test_tabletop_maps_docs_do_not_overclaim():
    skill = _flat(_tm_text(TM / "SKILL.md"))
    painting = _flat(_tm_text(TM / "references" / "painting.md"))
    assert re.search(r"synthetic", painting, re.IGNORECASE) and re.search(r"overlay", painting)
    assert "WALL_PASS_SCORE" in painting or "1.5" in painting
    assert re.search(r"sdxl_base", skill) and re.search(r"--personal", skill)
    licences = _flat(_tm_text(TM / "references" / "licences-output.md"))
    assert "commercial_output" in licences and "license list" in licences
    handoffs = _flat(_tm_text(TM / "references" / "handoffs.md"))
    assert re.search(r"Hero Forge", handoffs) and re.search(r"publisher", handoffs, re.IGNORECASE)
    assert re.search(r"never.{0,80}(artist|imitate)", handoffs, re.IGNORECASE)


def test_tabletop_maps_docs_leak_patterns_fire_on_bad_text(tmp_path):
    """The scan must actually catch what it is for (a placeholder-only doc passes, a real path or name fails)."""
    B = chr(92)
    bad = tmp_path / "bad.md"
    bad.write_text("Saved to E:" + B + "maps" + B + "crypt.png on an RTX card, see C:" + B + "Users" + B + "someone." + chr(10), encoding="utf-8")
    assert _leaks(bad) and PERSONAL_HOME.search(bad.read_text(encoding="utf-8"))
    home_only = tmp_path / "home.md"
    home_only.write_text("Copy it to C:" + B + "Users" + B + "someone" + B + "maps." + chr(10), encoding="utf-8")
    assert _leaks(home_only) == ["personal Windows home folder"], _leaks(home_only)
    forward = tmp_path / "forward.md"
    forward.write_text("See C:/Users/someone/maps." + chr(10), encoding="utf-8")
    assert _leaks(forward) == ["personal Windows home folder"], _leaks(forward)
    good = tmp_path / "good.md"
    good.write_text("Saved to my-maps" + B + "crypt.png under %USERPROFILE%, stack <stack>." + chr(10), encoding="utf-8")
    assert not _leaks(good) and not PERSONAL_HOME.search(good.read_text(encoding="utf-8"))


def _tm_docs():
    return [TM / "SKILL.md", *sorted((TM / "references").glob("*.md")), TM / "assets" / "layout.schema.md"]


def test_tabletop_maps_docs_have_no_planning_talk():
    for path in [*_tm_docs(), TM / "README.md"]:
        text = _tm_text(path)
        found = re.search(r"\b[Pp]lan \d|\bTask \d+|\bsidecar\b|Ruling T\d", text)
        assert not found, f"{path.name} mentions {found.group(0)!r}: describe current behaviour only"


def test_tabletop_maps_profile_example_uses_documented_keys():
    data = json.loads((TM / "profile.example.json").read_text(encoding="utf-8"))
    assert set(data["style_defaults"]) <= {"tabletop-map", "tabletop-map-loras"}, data["style_defaults"]


def test_tabletop_maps_docs_answer_the_cold_reader_questions():
    docs = _flat(chr(10).join(_tm_text(p) for p in _tm_docs()))
    pipeline = _flat(_tm_text(TM / "references" / "pipeline.md"))
    platforms = _flat(_tm_text(TM / "references" / "platforms.md"))
    painting = _flat(_tm_text(TM / "references" / "painting.md"))
    licences = _flat(_tm_text(TM / "references" / "licences-output.md"))
    needed = {
        "building level ids": (pipeline, (r"`l0`", r"`l1`", r"`roof`")),
        "what roof writes": (pipeline, (r"meta\.paint_roof", r"art\.layers", r"roofs\.json")),
        "export skips the roof": (docs, (r"roof layer source", r"--level roof")),
        "generator materials": (pipeline, (r"stone-floor", r"deep-water", r"wood-floor", r"plaza", r"water words")),
        "generator grids": (pipeline, (r"hex-flat", r"hex-pointy")),
        "hex orientation for Roll20": (platforms, (r"flat-top", r"pointy-top", r"flat-to-flat")),
        "foundry levels": (platforms, (r"one scene per level",)),
        "prop placement": (pipeline, (r"0-based", r"centre of the cell", r"even")),
        "grid for tokens and props": (pipeline, (r"--grid", r"profile", r"square:70")),
        "hand-made art": (pipeline, (r'"map": "', r"art\.map")),
        "token --image needs local-ai-art": (docs, (r"still needs local-ai-art",)),
        "personal vs commercial": (licences, (r"either", r"not recorded", r"trigger", r"0\.85")),
        "personal never changes exit 5": (licences, (r"neither `--personal` nor",)),
        "wall drift route": (painting, (r"--mode control", r"cn_canny=", r"repaint")),
        "platforms are a note": (pipeline, (r"nothing reads",)),
        "out folders": (pipeline, (r"creates? (the )?(missing )?(parent )?folders",)),
        "exit 2 causes": (docs, (r"exit code 2 means a set-up or a tool is missing",)),
        "artguard": (pipeline, (r"artguard\.json", r"guard check")),
        "foundry background path": (platforms, (r"background path",)),
        "markdown brief nesting": (pipeline, (r'grid: \{"type"',)),
        "roofs on Roll20": (platforms, (r"Roll20.{0,400}roof|roof.{0,400}Roll20",)),
        "install-stack": (_flat(_tm_text(TM / "SKILL.md")), (r"Install-Stack\.ps1",)),
        "unregistered lora": (docs, (r"unregistered LoRA",)),
        "tokens and props use txt2img": (docs, (r"txt2img",)),
    }
    gaps = {}
    for label, (text, pats) in needed.items():
        missing = [pt for pt in pats if not re.search(pt, text, re.IGNORECASE)]
        if missing:
            gaps[label] = missing
    assert not gaps, gaps


# ---------------------------------------------------------------- tabletop-maps 3D docs (plan 5)
def _tm_scripts_on_path():
    scripts = str(TM / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)


def test_tabletop_maps_talespire_doc_names_route_and_manual_steps():
    text = _flat(_tm_text(TM / "references" / "talespire.md"))
    assert "2026-11-29" in text
    assert re.search(r"Route this skill chooses", text, re.IGNORECASE) and re.search(r"reference only", text, re.IGNORECASE)
    assert re.search(r"\bmanual\b", text, re.IGNORECASE) and re.search(r"Unity", text) and re.search(r"unverified", text, re.IGNORECASE)
    assert re.search(r"https://thunderstore\.io/c/talespire/p/PluginMasters/Custom_Assets_Library_Plugin", text)
    assert re.search(r"never promise", text, re.IGNORECASE)
    platforms = _flat(_tm_text(TM / "references" / "platforms.md"))
    assert "levels-3d-preview" in platforms and "unverified" in platforms.lower()
    assert re.search(r"Owlbear Rodeo.{0,300}unverified", platforms, re.IGNORECASE)
    assert re.search(r"Roll20.{0,200}unverified", platforms, re.IGNORECASE)


def test_tabletop_maps_blender_doc_says_a_missing_configured_path_exits_2():
    text = _flat(_tm_text(TM / "references" / "blender.md"))
    assert not re.search(r"no longer exists is skipped", text)
    assert re.search(r"configured path that no longer exists is not skipped", text)
    assert re.search(r"exits 2", text)
    assert "ktx" in text and "not `toktx`" in text


def test_tabletop_maps_3d_docs_quote_the_code_messages():
    _tm_scripts_on_path()
    from tmaps import sidecar, tools
    skill = _flat(_tm_text(TM / "SKILL.md"))
    handoffs = _flat(_tm_text(TM / "references" / "handoffs.md"))
    pipeline = _flat(_tm_text(TM / "references" / "pipeline.md"))
    assert sidecar.REFUSAL in skill and sidecar.REFUSAL in handoffs
    assert tools.MISSING_MESSAGE in skill and tools.MISSING_MESSAGE in _flat(_tm_text(TM / "references" / "blender.md"))
    assert tools.MISSING_MESSAGE in pipeline


def test_tabletop_maps_documented_exit_codes_match_the_code(monkeypatch):
    """Every exit code the 3D docs name is the one the code uses, where a constant or a path exists."""
    _tm_scripts_on_path()
    from tmaps import prop3d, tools
    pipeline = _tm_text(TM / "references" / "pipeline.md")
    table = pipeline[pipeline.index("### 3D exit codes"):]
    rows = {int(m.group(1)): m.group(2) for m in re.finditer(r"^\| (\d) \| (.*)$", table, re.MULTILINE)}
    assert set(rows) == {0, 1, 2, 3, 5, 7}, sorted(rows)
    # the codes prop3d passes through, each with its own next step, are the documented ones
    assert set(prop3d.NEXT_STEP) == {3, 5, 7}
    assert "DINOv3" in prop3d.NEXT_STEP[7] and "DINOv3" in rows[7] and re.search(r"7, not 2", rows[7])
    assert "video-memory" in prop3d.NEXT_STEP[3] and re.search(r"hardware tier", rows[3])
    assert "licence" in prop3d.NEXT_STEP[5] and re.search(r"licence", rows[5])
    # no Blender is exit 2 (also a configured path that is gone)
    monkeypatch.setattr(tools, "blender", lambda: None)
    try:
        tools.require_blender()
    except SystemExit as e:
        assert e.code == 2
    else:
        raise AssertionError("require_blender did not exit")
    assert re.search(r"no Blender", rows[2]) and re.search(r"configured but missing", rows[2])
    # the same claims in SKILL.md
    skill = _flat(_tm_text(TM / "SKILL.md"))
    assert re.search(r"DINOv3 encoder is not placed.{0,80}7, not 2", skill)
    assert re.search(r"Exit code 2 means a set-up or a tool is missing", skill)
    assert not re.search(r"(No|no) DINOv3[^.]{0,40}exit (code )?2\b", skill + _flat(_tm_text(TM / "references" / "licences-output.md")))


def test_tabletop_maps_print_and_3d_docs_state_the_geometry_choices():
    pipeline = _flat(_tm_text(TM / "references" / "pipeline.md"))
    formats = _flat(_tm_text(TM / "references" / "formats.md"))
    print_md = _flat(_tm_text(TM / "references" / "print.md"))
    for pat in (r"low lip", r"reach the next storey", r"hideable node"):
        assert re.search(pat, pipeline, re.IGNORECASE), pat
    assert re.search(r"reach(es)? the next|one storey high", formats) and re.search(r"0\.5 m lip", formats)
    for pat in (r"one closed piece", r"--clearance-mm", r"default 0\.2", r"0-based", r"no supports", r"gaps", r"sill",
                r"next to a floor", r"0\.25 mm voxel", r"automatically"):
        assert re.search(pat, print_md, re.IGNORECASE), pat
    helped = _tm_help("export")
    assert "default 0.2" in helped and "220x220" in helped
    licences = _flat(_tm_text(TM / "references" / "licences-output.md"))
    assert re.search(r"DINOv3", licences) and re.search(r"not legal advice", licences, re.IGNORECASE)
    assert re.search(r"does not forbid commercial use", licences)
    assert "PROP.glb.json" in licences


def test_tabletop_maps_3d_docs_state_tools_and_engine_facts():
    optimise = _flat(_tm_text(TM / "references" / "optimise.md"))
    assert re.search(r"4\.4", optimise) and re.search(r"npx --no-install", optimise) and re.search(r"network", optimise)
    assert re.search(r"never installs", optimise, re.IGNORECASE)
    skill = _flat(_tm_text(TM / "SKILL.md"))
    assert re.search(r"Cycles on the \*\*CPU\*\*", skill) and re.search(r"--engine eevee.{0,60}GPU", skill)
    assert re.search(r"m_per_px.{0,80}cell_m", _flat(_tm_text(TM / "references" / "platforms.md")))
    assert re.search(r"--to glb. is the standalone 3D-only target", _flat(_tm_text(TM / "references" / "pipeline.md")))


def test_tabletop_maps_docs_have_no_tab_characters():
    tabs = {p.relative_to(TM).as_posix(): [i + 1 for i, line in enumerate(p.read_text(encoding="utf-8").splitlines())
                                         if "	" in line]
            for p in _tm_files() if p.suffix == ".md"}
    assert not {k: v for k, v in tabs.items() if v}, tabs
    assert "DIR" + chr(92) + "stl" + chr(92) + "tile_<r>_<c>.stl" in _tm_text(TM / "SKILL.md")


def test_tabletop_maps_exit_2_is_worded_the_same_everywhere():
    skill = _flat(_tm_text(TM / "SKILL.md"))
    pipeline = _flat(_tm_text(TM / "references" / "pipeline.md"))
    lead = "Exit code 2 means a set-up or a tool is missing, and the message says which:"
    assert lead in skill and lead in pipeline
    assert not re.search(r"exit code 2 has (two|three)", skill + pipeline, re.IGNORECASE)
    raw = _tm_text(TM / "references" / "pipeline.md")
    row2 = raw[raw.index("### 3D exit codes"):]
    row2 = re.search(r"^\| 2 \| (.*)$", row2, re.MULTILINE).group(1)
    assert "export --to stl" not in row2 and "prop3d" in row2 and "render3d" in row2 and "optimise" in row2
    assert re.search(r"needs Blender only to repair.{0,80}exits 1", _flat(_tm_text(TM / "references" / "blender.md")))
    assert re.search(r"no repair: that is exit 1", _flat(_tm_text(TM / "references" / "print.md")))


def test_tabletop_maps_cold_reader_gaps_are_documented():
    pipeline = _flat(_tm_text(TM / "references" / "pipeline.md"))
    skill = _flat(_tm_text(TM / "SKILL.md"))
    platforms = _flat(_tm_text(TM / "references" / "platforms.md"))
    print_md = _flat(_tm_text(TM / "references" / "print.md"))
    licences = _flat(_tm_text(TM / "references" / "licences-output.md"))
    optimise = _flat(_tm_text(TM / "references" / "optimise.md"))
    talespire = _flat(_tm_text(TM / "references" / "talespire.md"))
    needed = {
        "hide roof": (pipeline + skill, (r"--hide-roof", r"scratch folder")),
        "hand-painted roofs": (pipeline, (r'"kind": "roof"', r"has no option to take an existing image")),
        "image3d setup": (pipeline, (r"Install-Stack\.ps1 -Plan -Groups paint,control,upscale,cutout,image3d",
                                     r"clip_vision.dino_v3_vit_l\.safetensors", r"comfy\.ps1 status", r"24 GB video memory",
                                     r"7.{0,40}then .{0,5}5.{0,5}.{0,80}then 1.{0,200}then .{0,5}3")),
        "from raw": (pipeline + skill, (r"--from-raw", r"no GPU", r"layout is left unchanged")),
        "optimise use": (optimise, (r"EXT_meshopt_compression", r"KHR_texture_basisu", r"placeholder box", r"outside the export.s manifest", r"22 or newer")),
        "token placement": (platforms, (r"\(c \+ 0\.5\) \* px", r"hex-flat", r"hex-pointy", r"1\.524 m", r"top-left of the map image at \(0, y_m, 0\)", r"\+Z = image down")),
        "tile numbering": (skill + print_md, (r"numbered from 1", r"cell ranges from 0|cell ranges from \*\*0\*\*|from \*\*0\*\*")),
        "footprint": (pipeline, (r"tighter\*\* of width and depth", r"cells WxH. \(default \*\*1x1\*\*\)|default \*\*1x1\*\*", r"export again", r"labelled box")),
        "print": (print_md, (r"8 across on a 220 mm bed", r"known levels", r"What does not print", r"props", r"stairs", r"record models")),
        "stl-token": (skill + platforms, (r"--view front", r"--size", r"personal use", r"large creature")),
        "licence records": (licences, (r"written into the paint records", r"inherits the restriction")),
        "talespire": (talespire, (r"one TaleSpire tile per cell", r"informational only", r"does not name Unity")),
    }
    gaps = {k: [pt for pt in pats if not re.search(pt, text, re.IGNORECASE)] for k, (text, pats) in needed.items()}
    gaps = {k: v for k, v in gaps.items() if v}
    assert not gaps, gaps


def test_tabletop_maps_scene_block_quotes_in_the_docs_match_the_code():
    src = (TM / "scripts" / "tmaps" / "export" / "generic.py").read_text(encoding="utf-8")
    platforms = _flat(_tm_text(TM / "references" / "platforms.md"))
    for text in ("top-left of the map image at (0, y_m, 0)", "+X = image right", "+Z = image down"):
        assert text in src and text in platforms, text

"""The shipped Markdown must be plain text, and the install commands must name real files.

A backslash-t in a Windows path can be turned into a TAB by an editing tool; a TAB inside a command makes the
command fail when the friend copies it. These tests catch that, and a path in INSTALL.md that does not exist.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTROL = re.compile("[\x00-\x08\x09\x0b\x0c\x0e-\x1f\x7f]")


def _shipped_markdown():
    files = [ROOT / "README.md", ROOT / "INSTALL.md", ROOT / "THIRD-PARTY.md"]
    for skill in ("local-ai-art", "tabletop-maps", "wallpaper-engine-builder", "motion-video"):
        files += sorted((ROOT / "skills" / skill).rglob("*.md"))
    return files


def _control_characters(text):
    """(line number, repr of the character) for each control character other than a line feed or carriage return."""
    found = []
    for number, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        for match in CONTROL.finditer(line):
            found.append((number, repr(match.group())))
    return found


def test_the_checker_flags_a_tab_and_a_bell_but_not_line_ends():
    assert _control_characters("a\tb\nc\x07d\r\ne") == [(1, "'\\t'"), (2, "'\\x07'")]
    assert _control_characters("plain\r\ntext\n") == []


def test_no_shipped_markdown_file_has_a_control_character():
    bad = {}
    for path in _shipped_markdown():
        found = _control_characters(path.read_text(encoding="utf-8"))
        if found:
            bad[str(path.relative_to(ROOT))] = found[:5]
    assert not bad, bad


def test_every_skill_path_in_install_md_exists():
    text = (ROOT / "INSTALL.md").read_text(encoding="utf-8")
    paths = set(re.findall(r"<skill>\\([A-Za-z0-9_.\\-]+\.(?:ps1|py|md|mjs))", text))
    assert paths, "INSTALL.md names no <skill>\\... file"
    for rel in sorted(paths):
        target = ROOT / "skills" / Path(*rel.split("\\"))
        assert target.is_file(), rel

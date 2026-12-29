"""The skill evals must ask for commands that exist, and long reference files must list what they contain."""
import argparse
import json
import re
import shlex
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ("local-ai-art", "tabletop-maps", "wallpaper-engine-builder", "motion-video")
for folder in (ROOT / "skills" / "local-ai-art" / "scripts", ROOT / "skills" / "tabletop-maps" / "scripts",
               ROOT / "tests" / "evals"):
    if str(folder) not in sys.path:
        sys.path.append(str(folder))

import run_evals  # noqa: E402

CASES = json.loads((ROOT / "tests" / "evals" / "prompts.json").read_text(encoding="utf-8"))


def test_at_least_three_prompts_per_skill_with_unique_ids():
    assert len({c["id"] for c in CASES}) == len(CASES)
    for skill in SKILLS:
        assert sum(c["skill"] == skill for c in CASES) >= 3


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_the_example_is_a_real_command(case, monkeypatch):
    launcher, *args = shlex.split(case["example"].replace("\\", "/"))
    if case["skill"] == "wallpaper-engine-builder":
        assert (ROOT / "skills" / case["skill"] / launcher).is_file()
        return
    if case["skill"] == "motion-video":
        script = ROOT / "skills" / "motion-video" / "scripts" / "video.mjs"
        assert (launcher, args[0]) == ("node", "video.mjs")
        assert re.search(rf"^//   node video\.mjs (\S+\|)*{re.escape(args[1])}(\|| )", script.read_text(encoding="utf-8"), re.MULTILINE)
        return
    if case["skill"] == "tabletop-maps":
        import tabletop
        tabletop.build_parser().parse_args(args)  # exits on an unknown command or flag
        return

    class Parsed(Exception):
        pass

    real = argparse.ArgumentParser.parse_args

    def stop_after_parsing(self, *a, **kw):
        real(self, *a, **kw)
        raise Parsed

    import comfy
    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", stop_after_parsing)
    with pytest.raises(Parsed):
        comfy.main(args)


def test_the_verdict_needs_the_skill_the_command_and_nothing_rejected():
    case = {"skill": "local-ai-art", "expect": [r"\bclean\b"], "reject": ["--yes"]}
    assert run_evals.verdict(case, ["local-art-studio:local-ai-art"], "comfy.ps1 clean") == []
    assert len(run_evals.verdict(case, [], "comfy.ps1 status")) == 2
    assert run_evals.verdict(case, ["local-ai-art"], "comfy.ps1 clean --yes") == ["should not say /--yes/"]


def _headings(text):
    return re.findall(r"^## (.+?)\s*$", re.sub(r"^```.*?^```", "", text, flags=re.DOTALL | re.MULTILINE), re.MULTILINE)


@pytest.mark.parametrize("path", sorted((ROOT / "skills").glob("*/references/*.md")), ids=lambda p: p.stem)
def test_a_long_reference_file_lists_its_sections(path):
    text = path.read_text(encoding="utf-8")
    headings = _headings(text)
    if len(text.splitlines()) <= 100 and "Contents" not in headings:
        return
    assert headings[0] == "Contents", "a file over 100 lines starts with a '## Contents' list"
    listed = re.findall(r"^- (.+?)\s*$", text.split("## Contents", 1)[1].split("\n## ", 1)[0], re.MULTILINE)
    assert listed == headings[1:]

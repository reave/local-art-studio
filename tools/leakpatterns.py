"""Leak patterns shared by the repo-layout tests and the share-package leak scan.

One definition of what counts as an owner-specific leak in shipped text. The owner's
personal deny-list lives outside the repo and is never read into a report: findings
name only "deny-listed string #N".
"""
import json
import os
import re
from pathlib import Path

# The launcher is found via the profile's skill_dir or the skill's own folder, never a fixed install path.
HARD_CODED_SKILL_PATH = re.compile(r"(%USERPROFILE%|\$env:USERPROFILE|\$HOME|~)[\\/]\.claude[\\/]skills[\\/]local-ai-art",
                                   re.IGNORECASE)
GPU_NAMES = re.compile(r"\b(RTX|GTX|Quadro|Titan|Radeon|GeForce)\b|\b[2-5]0[5-9]0\b", re.IGNORECASE)
# a real Windows account folder (the placeholders <you>, <name> and you are fine)
PERSONAL_HOME = re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+(?!you\b|<|%)", re.IGNORECASE)


def denylist_path():
    home = os.environ.get("LOCAL_ART_STUDIO_HOME")
    base = Path(home) if home else Path.home() / ".claude" / "local-art-studio"
    return base / "leak-denylist.txt"


# Stands in for a deny-list entry the project publishes on purpose, so later entries keep their numbers.
PUBLIC_SENTINEL = "\x00public-name\x00"


def public_names():
    """Names the project publishes on purpose (share-manifest.json "public_names", such as the maintainer's
    handle in LICENSE and README). A deny-list entry equal to one of them is not a leak in this repo."""
    try:
        data = json.loads((Path(__file__).resolve().with_name("share-manifest.json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {str(s).strip().lower() for s in data.get("public_names", []) if str(s).strip()}


def denylist():
    """Personal strings the owner keeps outside the repo; [] (check skipped) when the file is absent.
    Entries equal to a public name are replaced by a sentinel that never matches, keeping the numbering."""
    path = denylist_path()
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    entries = [s.strip() for s in lines if s.strip() and not s.strip().startswith("#")]
    public = public_names()
    return [PUBLIC_SENTINEL if s.lower() in public else s for s in entries]


def text_leaks(text, deny=None, detail=True):
    """Leak labels found in `text`. With detail=False no matched text appears in a label."""
    deny = denylist() if deny is None else deny
    found = []
    if HARD_CODED_SKILL_PATH.search(text):
        found.append("hard-coded skill install path")
    gpu = GPU_NAMES.search(text)
    if gpu:
        found.append(f"GPU model name {gpu.group(0)!r}" if detail else "GPU model name")
    if PERSONAL_HOME.search(text):
        found.append("personal Windows home folder")
    lowered = text.lower()
    found += [f"deny-listed string #{i + 1}" for i, s in enumerate(deny) if s.lower() in lowered]
    return found

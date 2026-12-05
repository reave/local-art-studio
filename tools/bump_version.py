"""Bump the plugin version: python tools/bump_version.py patch|minor|major|X.Y.Z

The version lives in one place, .claude-plugin/plugin.json (semantic versioning). This script
rewrites it and opens a new section at the top of CHANGELOG.md for you to fill in. Commit both,
merge to main, and the release workflow builds the zips and publishes GitHub Release vX.Y.Z.
"""
import datetime
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PLUGIN = REPO / ".claude-plugin" / "plugin.json"
CHANGELOG = REPO / "CHANGELOG.md"
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def next_version(current: str, how: str) -> str:
    m = SEMVER.match(current)
    if not m:
        raise ValueError(f"current version {current!r} is not X.Y.Z")
    major, minor, patch = map(int, m.groups())
    if how == "major":
        return f"{major + 1}.0.0"
    if how == "minor":
        return f"{major}.{minor + 1}.0"
    if how == "patch":
        return f"{major}.{minor}.{patch + 1}"
    if SEMVER.match(how):
        if tuple(map(int, how.split("."))) <= (major, minor, patch):
            raise ValueError(f"{how} is not newer than {current}")
        return how
    raise ValueError("use patch, minor, major or an explicit X.Y.Z")


def main(argv) -> int:
    if len(argv) != 1:
        print(__doc__.strip().splitlines()[0])
        return 2
    data = json.loads(PLUGIN.read_text(encoding="utf-8"))
    try:
        new = next_version(data["version"], argv[0])
    except ValueError as e:
        print(f"bump_version: {e}")
        return 2
    data["version"] = new
    PLUGIN.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    text = CHANGELOG.read_text(encoding="utf-8") if CHANGELOG.exists() else "# Changelog\n"
    head, sep, rest = text.partition("\n## ")
    section = f"\n## {new} ({datetime.date.today().isoformat()})\n\n- \n"
    CHANGELOG.write_text(head.rstrip("\n") + "\n" + section + (("\n## " + rest) if sep else ""), encoding="utf-8")
    print(f"version {data.get('name', 'plugin')} -> {new}; fill in the new CHANGELOG.md section, then commit")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

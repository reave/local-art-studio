import json

import pytest

import tabletop
from tmaps import brief, profile

GOOD = {
    "subject": "a flooded crypt under a ruined chapel",
    "place": "Crypt of the Pale Lamp",
    "mood": "damp, eerie, lamplit",
    "style": "painted top-down map, muted colours, soft shadows",
    "scale": "5 ft",
    "encounter": {"cover": ["pillars", "sarcophagi"], "chokepoints": "one door", "elevation": "a dais"},
    "platforms": ["foundry", "generic"],
    "grid": {"type": "square", "px": 70},
    "size": {"cols": 12, "rows": 8},
    "levels": 1,
    "kind": "dungeon",
    "commercial": True,
}


def write(tmp_path, data, name="b.json"):
    p = tmp_path / name
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


def test_a_full_brief_loads_unchanged(tmp_path):
    data = brief.load_brief(write(tmp_path, GOOD))
    for k, v in GOOD.items():
        assert data[k] == v
    assert data["use"] == "tabletop-map"


def test_missing_grid_takes_default_grid_from_the_profile(tmp_path):
    profile.save({"default_grid": {"type": "hex-pointy", "px": 96}})
    src = {k: v for k, v in GOOD.items() if k != "grid"}
    assert brief.load_brief(write(tmp_path, src))["grid"] == {"type": "hex-pointy", "px": 96}


def test_missing_grid_with_no_profile_is_square_70(tmp_path):
    src = {k: v for k, v in GOOD.items() if k != "grid"}
    assert brief.load_brief(write(tmp_path, src))["grid"] == {"type": "square", "px": 70}


def test_a_broken_profile_grid_falls_back_to_the_builtin_default(tmp_path):
    profile.save({"default_grid": {"type": "triangle", "px": "x"}})
    src = {k: v for k, v in GOOD.items() if k != "grid"}
    assert brief.load_brief(write(tmp_path, src))["grid"] == {"type": "square", "px": 70}


def test_defaults_commercial_is_true_levels_one_scale_five_feet(tmp_path):
    data = brief.load_brief(write(tmp_path, {"subject": "a tavern", "size": {"cols": 6, "rows": 6}}))
    assert data["commercial"] is True
    assert data["levels"] == 1
    assert data["scale"] == "5 ft"
    assert data["use"] == "tabletop-map"


def test_commercial_false_is_kept(tmp_path):
    data = brief.load_brief(write(tmp_path, {**GOOD, "commercial": False}))
    assert data["commercial"] is False


@pytest.mark.parametrize("change, pointer", [
    ({"subject": None}, "/subject"),
    ({"subject": ""}, "/subject"),
    ({"size": "1216x832"}, "/size"),
    ({"size": {"cols": 0, "rows": 4}}, "/size/cols"),
    ({"size": {"cols": 4, "rows": 2.5}}, "/size/rows"),
    ({"size": None}, "/size"),
    ({"kind": "spaceship"}, "/kind"),
    ({"platforms": ["foundry", "paper"]}, "/platforms/1"),
    ({"platforms": "foundry"}, "/platforms"),
    ({"grid": {"type": "octagon", "px": 70}}, "/grid/type"),
    ({"grid": {"type": "square", "px": 70.5}}, "/grid/px"),
    ({"grid": {"type": "hex-flat", "px": 70, "offset": "left"}}, "/grid/offset"),
    ({"levels": 0}, "/levels"),
    ({"commercial": "yes"}, "/commercial"),
    ({"scale": "five feet"}, "/scale"),
    ({"encounter": {"cover": 3}}, "/encounter/cover"),
    ({"encounter": {"traps": "x"}}, "/encounter/traps"),
    ({"use": "anime"}, "/use"),
    ({"loras": ["hero"]}, "/loras/0"),
])
def test_each_problem_names_its_field(tmp_path, change, pointer):
    data = {**GOOD, **change}
    data = {k: v for k, v in data.items() if v is not None}
    with pytest.raises(brief.BriefError) as e:
        brief.load_brief(write(tmp_path, data))
    assert len(e.value.problems) == 1, e.value.problems
    assert e.value.problems[0].startswith(pointer + ":")


def test_every_problem_is_listed_at_once(tmp_path):
    with pytest.raises(brief.BriefError) as e:
        brief.load_brief(write(tmp_path, {"kind": "x", "levels": 0}))
    names = [p.split(":")[0] for p in e.value.problems]
    assert {"/subject", "/size", "/kind", "/levels"} <= set(names)


def test_markdown_front_matter(tmp_path):
    p = tmp_path / "my brief.md"
    p.write_text(
        "---\n"
        "subject: a hooded merchant's market square\n"
        "place: Marché des Brumes\n"
        "scale: 5 ft\n"
        'size: {"cols": 20, "rows": 14}\n'
        'grid: {"type": "hex-flat", "px": 64}\n'
        'platforms: ["foundry"]\n'
        "kind: district\n"
        "commercial: false\n"
        'references: ["refs/sketch.png"]\n'
        "---\n"
        "Leave the north edge calm.\n",
        encoding="utf-8")
    data = brief.load_brief(p)
    assert data["place"] == "Marché des Brumes"
    assert data["size"] == {"cols": 20, "rows": 14}
    assert data["grid"] == {"type": "hex-flat", "px": 64}
    assert data["commercial"] is False
    assert data["notes"] == "Leave the north edge calm."
    assert data["references"] == [str(tmp_path / "refs/sketch.png")]


def test_markdown_numeric_looking_text_stays_text(tmp_path):
    p = tmp_path / "b.md"
    p.write_text('---\nsubject: 1984\nsize: {"cols": 3, "rows": 3}\n---\n', encoding="utf-8")
    assert brief.load_brief(p)["subject"] == "1984"


def test_unknown_keys_are_kept(tmp_path):
    assert brief.load_brief(write(tmp_path, {**GOOD, "whatever": [1, 2]}))["whatever"] == [1, 2]


def test_unreadable_briefs_are_brief_errors(tmp_path):
    for name, text in (("a.json", "{bad"), ("b.json", "[]"), ("c.md", "no front matter"), ("d.md", "---\nsubject: x\n")):
        p = tmp_path / name
        p.write_text(text, encoding="utf-8")
        with pytest.raises(brief.BriefError):
            brief.load_brief(p)
    with pytest.raises(brief.BriefError):
        brief.load_brief(tmp_path / "missing.json")


def test_cli_brief_check(tmp_path, capsys):
    ok = write(tmp_path, GOOD)
    assert tabletop.main(["brief", "check", str(ok)]) == 0
    assert "ok" in capsys.readouterr().out
    bad = write(tmp_path, {**GOOD, "kind": "spaceship"}, "bad.json")
    assert tabletop.main(["brief", "check", str(bad)]) == 1
    assert "/kind" in capsys.readouterr().out
    assert tabletop.main(["brief", "check", str(tmp_path / "nope.json")]) == 1


def test_the_shipped_example_brief_is_valid_and_generates_a_layout(tmp_path):
    from pathlib import Path
    ex = Path(tabletop.__file__).resolve().parent.parent / "assets" / "examples" / "crypt.brief.json"
    assert brief.check(ex) == []
    text = ex.read_text(encoding="utf-8")
    assert "\\" not in text and ":/" not in text
    out = tmp_path / "crypt.layout.json"
    assert tabletop.main(["layout", "gen", "--brief", str(ex), "--seed", "1", "--out", str(out)]) == 0

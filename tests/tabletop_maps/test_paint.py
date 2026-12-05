import json
import os
import re
import tempfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import tabletop
from tmaps import engine, layout, paint, profile
from tmaps.engine import EngineResult

from .test_guides import make_layout

MESSAGE = engine.MISSING_MESSAGE


def gradient(w, h):
    """An image whose every pixel encodes its own position, so a wrong crop origin cannot pass."""
    ys, xs = np.mgrid[0:h, 0:w]
    return np.dstack([xs % 251, ys % 241, (xs // 251) * 40 + (ys // 241) * 90 + 5]).astype(np.uint8)


class FakeEngine:
    """Stands in for engine.run: records calls, writes a padded-size gradient PNG to the --out file."""

    def __init__(self, code=0, outputs=True, licence_text=""):
        self.code, self.outputs, self.licence_text = code, outputs, licence_text
        self.calls = []
        self.grow = (0, 0)
        self.missing = False
        self.boom = None

    def __call__(self, args, quiet=False):
        self.calls.append(list(args))
        if args[0] == "license":
            return EngineResult(0, [], self.licence_text, "")
        if self.boom:
            raise self.boom
        if self.code != 0:
            return EngineResult(self.code, [], "", "failed")
        if not self.outputs:
            return EngineResult(0, [], "", "")
        src = Image.open(args[args.index("--image") + 1])
        out = Path(args[args.index("--out") + 1])
        if self.missing:
            return EngineResult(0, [out], f"output {out}\n", "")
        Image.fromarray(gradient(src.size[0] + self.grow[0], src.size[1] + self.grow[1])).save(out)
        return EngineResult(0, [out], f"output {out}\n", "")

    @property
    def repaints(self):
        return [c for c in self.calls if c[0] == "repaint"]


@pytest.fixture
def art(monkeypatch, tmp_path):
    systmp = tmp_path / "systmp"
    systmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(systmp))
    monkeypatch.setattr(engine, "require_art", lambda: Path("art"))
    fake = FakeEngine()
    monkeypatch.setattr(engine, "run", fake)
    fake.systmp = systmp
    return fake


def write_layout(tmp_path, lay=None, **kw):
    lay = lay or make_layout(**kw)
    p = tmp_path / "maps" / "m.json"
    layout.save(lay, p)
    return p


def write_brief(tmp_path, **fields):
    brief = tmp_path / "maps" / "b.json"
    brief.parent.mkdir(exist_ok=True)
    brief.write_text(json.dumps({"subject": "x", "size": {"cols": 6, "rows": 4}, **fields}), encoding="utf-8")
    return brief


def arg(call, flag):
    return call[call.index(flag) + 1]


def guide_args(call):
    return [call[i + 1] for i, a in enumerate(call) if a == "--guide"]


def loras_of(call):
    return [call[i + 1] for i, a in enumerate(call) if a == "--lora"]


def run_paint(tmp_path, *extra, lay_path=None, out=None):
    lay_path = lay_path or write_layout(tmp_path)
    out = out or tmp_path / "maps" / "MAP.png"
    code = tabletop.main(["paint", str(lay_path), "--out", str(out), *extra])
    return code, out, lay_path


def no_leftovers(art, lay_path):
    assert list(art.systmp.iterdir()) == []
    assert not [p for p in lay_path.parent.iterdir() if p.suffix == ".tmp" or p.name.startswith(".paint-tmp")]


def test_colour_mode_arguments(tmp_path, art):
    code, out, lay_path = run_paint(tmp_path, "--mode", "colour", "--style", "warm lantern light", "--seed", "7")
    assert code == 0 and out.is_file()
    (call,) = art.repaints
    assert call[0] == "repaint"
    assert arg(call, "--model") == "sdxl_base"
    assert arg(call, "--denoise") == "0.65"
    assert arg(call, "--scale") == "1"
    assert arg(call, "--seed") == "7"
    g = guide_args(call)
    assert re.fullmatch(r".*lines_padded\.png:0\.8:0\.8", g[0]) and g[0].startswith("cn_canny=")
    assert re.fullmatch(r".*seg_padded\.png:0\.5:0\.6", g[1]) and g[1].startswith("cn_union:segment=")
    assert Path(arg(call, "--image")).name == "colour_padded.png"
    assert "--lora" not in call
    no_leftovers(art, lay_path)


def test_control_mode_and_denoise_override(tmp_path, art):
    run_paint(tmp_path, "--mode", "control")
    assert arg(art.repaints[-1], "--denoise") == "0.9"
    run_paint(tmp_path, "--mode", "control", "--denoise", "0.5")
    assert arg(art.repaints[-1], "--denoise") == "0.5"
    run_paint(tmp_path, "--denoise", "0.7")
    assert arg(art.repaints[-1], "--denoise") == "0.7"


def test_default_mode_is_control(tmp_path, art):
    code, _, lay_path = run_paint(tmp_path)
    assert code == 0
    assert arg(art.repaints[-1], "--denoise") == "0.9"
    assert layout.load(lay_path).data["meta"]["paint"]["mode"] == "control"


def test_seed_is_chosen_passed_recorded_and_printed_when_omitted(tmp_path, art, capsys):
    code, _, lay_path = run_paint(tmp_path)
    assert code == 0
    seed = int(arg(art.repaints[0], "--seed"))
    assert 0 <= seed < 2 ** 31
    assert layout.load(lay_path).data["meta"]["paint"]["seed"] == seed
    assert f"seed {seed}" in capsys.readouterr().out


@pytest.mark.parametrize("gtype", ["square", "hex-flat", "hex-pointy"])
@pytest.mark.parametrize("cols,rows,px,offset", [(7, 5, 61, "odd"), (5, 7, 53, "even"), (1, 3, 51, "odd")])
def test_odd_sizes_pad_with_black_and_edges_then_crop_from_the_top_left(tmp_path, art, monkeypatch,
                                                                         gtype, cols, rows, px, offset):
    lay = make_layout(cols, rows, px, gtype, offset)
    w, h = lay.grid.size_px
    seen = {}
    real = engine.run

    def spy(args, quiet=False):
        if args[0] == "repaint":
            seen["colour"] = np.asarray(Image.open(arg(args, "--image")))
            for g in guide_args(args):
                path = g.split("=", 1)[1].rsplit(":", 2)[0]
                seen[Path(path).name] = np.asarray(Image.open(path))
        return real(args, quiet)

    monkeypatch.setattr(engine, "run", spy)
    code, out, _ = run_paint(tmp_path, lay_path=write_layout(tmp_path, lay))
    assert code == 0
    pw, ph = paint.pad8(w), paint.pad8(h)
    for im in seen.values():
        assert im.shape[:2] == (ph, pw)
    for name in ("lines_padded.png", "seg_padded.png"):
        im = seen[name]
        assert not im[h:, :].any() and not im[:, w:].any()  # padding is black (seg black = void)
    col = seen["colour"]
    if ph > h:
        assert (col[h:, :w] == col[h - 1:h, :w]).all()
    if pw > w:
        assert (col[:h, w:] == col[:h, w - 1:w]).all()
    got = np.asarray(Image.open(out))
    assert got.shape == (h, w, 3)
    assert (got == gradient(pw, ph)[:h, :w]).all()  # exact top-left crop


@pytest.mark.parametrize("code", [1, 5])
def test_failed_engine_run_leaves_no_map_and_passes_code(tmp_path, art, code):
    art.code = code
    lay_path = write_layout(tmp_path)
    before = lay_path.read_bytes()
    out = lay_path.parent / "MAP.png"
    out.write_bytes(b"old map")
    got, _, _ = run_paint(tmp_path, lay_path=lay_path)
    assert got == code
    assert out.read_bytes() == b"old map"
    assert lay_path.read_bytes() == before
    no_leftovers(art, lay_path)


@pytest.mark.parametrize("how", ["no-output", "missing-file", "too-large", "too-small"])
def test_bad_engine_result_is_exit_1_and_changes_nothing(tmp_path, art, how):
    if how == "no-output":
        art.outputs = False
    elif how == "missing-file":
        art.missing = True
    else:
        art.grow = (8, 0) if how == "too-large" else (-8, 0)
    lay_path = write_layout(tmp_path)
    before = lay_path.read_bytes()
    out = lay_path.parent / "MAP.png"
    out.write_bytes(b"old map")
    code, _, _ = run_paint(tmp_path, lay_path=lay_path)
    assert code == 1
    assert out.read_bytes() == b"old map" and lay_path.read_bytes() == before
    no_leftovers(art, lay_path)


def test_size_mismatch_message_names_both_sizes(tmp_path, art, capsys):
    art.grow = (8, 0)
    run_paint(tmp_path)
    err = capsys.readouterr().err
    assert "432x280" in err and "424x280" in err


def _crash(monkeypatch, art, kind):
    if kind == "interrupt":
        art.boom = KeyboardInterrupt()
    elif kind == "crop":
        monkeypatch.setattr(Image.Image, "crop", lambda self, box: (_ for _ in ()).throw(RuntimeError("crop")))
    elif kind == "replace":
        real = os.replace

        def replace(src, dst, *a, **k):
            if str(dst).endswith("MAP.png"):
                raise PermissionError("locked")
            return real(src, dst, *a, **k)

        monkeypatch.setattr(os, "replace", replace)
    elif kind == "save":
        real = layout.save

        def save(lay, path):
            raise OSError("disk full")

        monkeypatch.setattr(layout, "save", save)


@pytest.mark.parametrize("kind", ["interrupt", "crop", "replace", "save"])
def test_crash_cleans_up_and_leaves_old_map_and_layout(tmp_path, art, monkeypatch, kind):
    lay_path = write_layout(tmp_path)
    before = lay_path.read_bytes()
    out = lay_path.parent / "MAP.png"
    out.write_bytes(b"old map")
    _crash(monkeypatch, art, kind)
    exc = KeyboardInterrupt if kind == "interrupt" else (RuntimeError, PermissionError, OSError)
    with pytest.raises(exc):
        run_paint(tmp_path, lay_path=lay_path)
    assert out.read_bytes() == b"old map"
    assert lay_path.read_bytes() == before
    no_leftovers(art, lay_path)


def test_failed_move_restores_the_layout_that_was_already_saved(tmp_path, art, monkeypatch):
    """Commit order: layout first, then the image; a failed image move puts the old layout bytes back."""
    lay_path = write_layout(tmp_path)
    before = lay_path.read_bytes()
    saved = []
    real_save = layout.save
    monkeypatch.setattr(layout, "save", lambda lay, path: saved.append(real_save(lay, path)))
    _crash(monkeypatch, art, "replace")
    with pytest.raises(PermissionError):
        run_paint(tmp_path, lay_path=lay_path)
    assert saved, "the layout was saved before the move"
    assert lay_path.read_bytes() == before


def test_no_local_ai_art_is_exit_2_with_the_exact_message(tmp_path, capsys):
    lay_path = write_layout(tmp_path)
    code = tabletop.main(["paint", str(lay_path), "--out", str(tmp_path / "MAP.png")])
    assert code == 2
    assert capsys.readouterr().err.strip() == MESSAGE
    assert not (tmp_path / "MAP.png").exists()


def test_unknown_level_lists_known_ids(tmp_path, art, capsys):
    code, out, _ = run_paint(tmp_path, "--level", "nope")
    assert code == 1 and not out.exists() and art.calls == []
    assert "L1" in capsys.readouterr().err


def test_prompt_has_suffix_materials_and_brief(tmp_path, art):
    brief = write_brief(tmp_path, mood="eerie", place="a flooded crypt")
    run_paint(tmp_path, "--style", "hand-painted", "--brief", str(brief))
    prompt = arg(art.repaints[0], "--prompt")
    assert prompt == ("hand-painted, eerie, a flooded crypt, featuring Stone floor, "
                      "top-down map, orthographic view")
    assert "battle map" not in prompt         # "battle map" made the model paint a faint grid of its own


def test_brief_style_is_used_when_no_style_flag(tmp_path, art):
    brief = write_brief(tmp_path, style="ink wash")
    run_paint(tmp_path, "--brief", str(brief))
    assert arg(art.repaints[0], "--prompt").startswith("ink wash, featuring")
    run_paint(tmp_path, "--brief", str(brief), "--style", "oil")
    assert arg(art.repaints[1], "--prompt").startswith("oil, featuring")


def test_brief_from_layout_meta_resolved_beside_the_layout(tmp_path, art):
    lay = make_layout()
    lay.data["meta"] = {"seed": None, "generator": None, "brief": "b.json", "created": None}
    write_brief(tmp_path, mood="grim")
    run_paint(tmp_path, lay_path=write_layout(tmp_path, lay))
    assert "grim" in arg(art.repaints[0], "--prompt")


def test_prompt_is_only_user_words_materials_and_the_fixed_suffix(tmp_path, art):
    """An allowlist, not a name blacklist: every chunk must be the user's style, the brief's mood or place,
    'featuring <materials>', or one of the fixed suffix parts. The user's own words pass through as typed."""
    mood, place, style = "moody", "a mill", "in the style of someone I typed"
    brief = write_brief(tmp_path, mood=mood, place=place)
    lay = make_layout(cells=[".~,___", "......", "......", "......"])
    run_paint(tmp_path, "--brief", str(brief), "--style", style, lay_path=write_layout(tmp_path, lay))
    prompt = arg(art.repaints[0], "--prompt")
    suffix = paint.SUFFIX.split(", ")
    allowed_words = set(re.split(r",\s*", f"{style}")) | {mood, place} | set(suffix)
    mats = {"Grass", "Shallow water", "Stone floor"}
    chunks = re.split(r",\s*", prompt)
    for i, chunk in enumerate(chunks):
        if chunk in allowed_words or chunk in mats or chunk == "featuring " + "Grass":
            continue
        pytest.fail(f"unexpected chunk {chunk!r} in {prompt!r}")
    assert prompt.endswith(paint.SUFFIX)
    # without --style and a brief: nothing but the fixed vocabulary
    run_paint(tmp_path, lay_path=write_layout(tmp_path, make_layout()))
    assert arg(art.repaints[1], "--prompt") == "featuring Stone floor, " + paint.SUFFIX


def test_materials_exclude_void_and_are_sorted(tmp_path, art):
    lay = make_layout(cells=[".~,___", "......", "......", "......"])
    run_paint(tmp_path, lay_path=write_layout(tmp_path, lay))
    prompt = arg(art.repaints[0], "--prompt")
    assert "featuring Grass, Shallow water, Stone floor," in prompt
    assert "void" not in prompt.lower()


def test_layout_updated_with_art_map_and_paint_meta(tmp_path, art):
    make_lora(tmp_path, "house", "yes")
    code, out, lay_path = run_paint(tmp_path, "--seed", "3", "--lora", "house:0.8", "--style", "ink wash")
    assert code == 0
    data = layout.load(lay_path).data
    assert data["art"]["map"] == "MAP.png"
    assert data["levels"][0]["map"] == "MAP.png"
    p = data["meta"]["paint"]
    assert (p["model"], p["mode"], p["seed"], p["loras"], p["denoise"], p["style"]) == \
        ("sdxl_base", "control", 3, ["house:0.8"], 0.9, "ink wash")
    assert p["command"][0] == "repaint" and "--lora" in p["command"]
    assert all(not a.startswith(str(tmp_path)) for a in p["command"])
    assert re.match(r"\d{4}-\d\d-\d\dT", p["painted"])
    assert layout.errors_of(layout.validate(layout.load(lay_path))) == []


def test_command_record_rewrites_paths_by_flag_not_the_prompt(tmp_path, art):
    code, out, lay_path = run_paint(tmp_path, "--style", "C:\\ink wash")
    cmd = layout.load(lay_path).data["meta"]["paint"]["command"]
    assert arg(cmd, "--prompt").startswith("C:\\ink wash, ")
    assert arg(cmd, "--image") == ".paint-tmp/colour_padded.png"
    assert arg(cmd, "--out") == ".paint-tmp/painted.png"
    assert guide_args(cmd) == ["cn_canny=.paint-tmp/lines_padded.png:0.8:0.8",
                               "cn_union:segment=.paint-tmp/seg_padded.png:0.5:0.6"]


def test_each_level_records_its_own_map_and_art_map_follows_the_first(tmp_path, art):
    lay_path = write_layout(tmp_path, make_layout(levels=2))
    out1, out0 = tmp_path / "maps" / "L2.png", tmp_path / "maps" / "L1.png"
    assert run_paint(tmp_path, "--level", "L2", lay_path=lay_path, out=out1)[0] == 0
    data = layout.load(lay_path).data
    assert data["levels"][1]["map"] == "L2.png" and data["levels"][0].get("map") is None
    assert data.get("art", {}).get("map") is None
    assert run_paint(tmp_path, "--level", "L1", lay_path=lay_path, out=out0)[0] == 0
    data = layout.load(lay_path).data
    assert [lv["map"] for lv in data["levels"]] == ["L1.png", "L2.png"]
    assert data["art"]["map"] == "L1.png"
    assert layout.errors_of(layout.validate(layout.load(lay_path))) == []


def test_level_map_must_be_text_or_null():
    lay = make_layout()
    lay.data["levels"][0]["map"] = 5
    assert any("/levels/0/map" in e for e in layout.errors_of(layout.validate(lay)))
    lay.data["levels"][0]["map"] = None
    assert layout.errors_of(layout.validate(lay)) == []


def make_lora(tmp_path, name, commercial, key="stack_dir"):
    stack = tmp_path / "stack"
    d = stack / "models" / "loras" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "lora.json").write_text(json.dumps({"commercial_output": commercial}), encoding="utf-8")
    cfg = {"stack_dir": str(stack)} if key == "stack_dir" else {"models_dir": str(stack / "models")}
    (profile.profile_dir() / "local-ai-art.json").write_text(json.dumps(cfg), encoding="utf-8")


def test_restricted_lora_with_commercial_brief_exits_5_without_calling_the_engine(tmp_path, art, capsys):
    make_lora(tmp_path, "noncom", "no")
    code, out, _ = run_paint(tmp_path, "--lora", "noncom:0.7")
    assert code == 5 and art.calls == [] and not out.exists()
    err = capsys.readouterr().err
    assert "noncom" in err and "--personal" in err and "no" in err


@pytest.mark.parametrize("spec", ["noncom@final", "noncom@step500", "noncom:0.8", "noncom@final:0.5", "noncom"])
def test_gate_covers_checkpoint_and_strength_forms(tmp_path, art, spec):
    make_lora(tmp_path, "noncom", "no")
    code, _, _ = run_paint(tmp_path, "--lora", spec)
    assert code == 5 and art.calls == []


@pytest.mark.parametrize("spec", ["../loras/noncom", "..", "a/b","\\\\host\\share\\x", "-bad", ""])
def test_bad_lora_names_exit_1_and_never_touch_the_engine(tmp_path, art, spec):
    make_lora(tmp_path, "noncom", "no")
    code, _, _ = run_paint(tmp_path, "--lora", spec)
    assert code == 1 and art.calls == []


def test_gate_uses_models_dir_when_the_profile_sets_it(tmp_path, art):
    make_lora(tmp_path, "noncom", "no", key="models_dir")
    code, _, _ = run_paint(tmp_path, "--lora", "noncom")
    assert code == 5 and art.calls == []


def test_loras_on_a_commercial_job_without_a_located_registry_exit_2(tmp_path, art, capsys):
    (profile.profile_dir() / "local-ai-art.json").write_text("{}", encoding="utf-8")
    code, _, _ = run_paint(tmp_path, "--lora", "any")
    assert code == 2 and art.calls == []
    assert "cannot check LoRA licences: local-ai-art is not set up" in capsys.readouterr().err
    code, _, _ = run_paint(tmp_path)  # no LoRAs: nothing to check
    assert code == 0
    code, _, _ = run_paint(tmp_path, "--lora", "any", "--personal")  # personal: no gate
    assert code == 0


def test_restricted_lora_with_personal_runs(tmp_path, art):
    make_lora(tmp_path, "noncom", "no")
    code, out, _ = run_paint(tmp_path, "--lora", "noncom:0.7", "--personal")
    assert code == 0 and out.is_file()
    assert loras_of(art.repaints[0]) == ["noncom:0.7"]


def test_restricted_lora_with_non_commercial_brief_runs(tmp_path, art):
    make_lora(tmp_path, "noncom", "no")
    brief = write_brief(tmp_path, commercial=False)
    code, _, _ = run_paint(tmp_path, "--lora", "noncom", "--brief", str(brief))
    assert code == 0


def test_clear_and_unknown_loras_pass_through(tmp_path, art):
    make_lora(tmp_path, "good", "yes")
    code, _, _ = run_paint(tmp_path, "--lora", "good", "--lora", "mystery:0.5")
    assert code == 0
    assert loras_of(art.repaints[0]) == ["good", "mystery:0.5"]


def test_profile_loras_are_added_and_gated(tmp_path, art):
    make_lora(tmp_path, "house", "yes")
    profile.save({"style_defaults": {"tabletop-map-loras": ["house:0.6", "extra"]}})
    code, _, _ = run_paint(tmp_path, "--lora", "mine")
    assert code == 0
    assert loras_of(art.repaints[0]) == ["mine", "house:0.6", "extra"]
    make_lora(tmp_path, "extra", "attribution")
    art.calls.clear()
    code, _, _ = run_paint(tmp_path)
    assert code == 5 and art.calls == []


def test_duplicate_lora_by_name_keeps_the_command_line_spec(tmp_path, art):
    make_lora(tmp_path, "good", "yes")
    profile.save({"style_defaults": {"tabletop-map-loras": ["good:0.5", "other"]}})
    code, _, _ = run_paint(tmp_path, "--lora", "good@final")
    assert code == 0
    assert loras_of(art.repaints[0]) == ["good@final", "other"]


def test_non_default_model_prints_its_licence_line_first(tmp_path, art, capsys):
    art.licence_text = ("sdxl_base            yes         no acceptance needed     OpenRAIL++\n"
                        "noobai               restricted  not accepted             fair-ai\n")
    code, _, _ = run_paint(tmp_path, "--model", "noobai", "--personal")
    assert code == 0
    assert art.calls[0] == ["license", "list"]
    out = capsys.readouterr().out
    assert "noobai" in out and "fair-ai" in out and "OpenRAIL" not in out
    assert arg(art.repaints[0], "--model") == "noobai"


def test_default_model_makes_no_licence_call(tmp_path, art):
    run_paint(tmp_path)
    assert all(c[0] != "license" for c in art.calls)


def test_profile_model_default(tmp_path, art):
    profile.save({"style_defaults": {"tabletop-map": "other_model"}})
    run_paint(tmp_path, "--personal")
    assert art.calls[0] == ["license", "list"]
    assert arg(art.repaints[0], "--model") == "other_model"


def test_output_line_names_the_map(tmp_path, art, capsys):
    code, out, _ = run_paint(tmp_path)
    assert f"output {out.resolve()}" in capsys.readouterr().out


def test_corrupt_profile_exits_1_with_a_message(tmp_path, art, capsys):
    profile.profile_path().write_text("{not json", encoding="utf-8")
    code, _, _ = run_paint(tmp_path)
    assert code == 1 and art.calls == []
    assert "tabletop-maps profile" in capsys.readouterr().err


@pytest.mark.parametrize("d", ["0", "-0.1", "1.5"])
def test_denoise_out_of_range_exits_1(tmp_path, art, d):
    code, _, _ = run_paint(tmp_path, "--denoise", d)
    assert code == 1 and art.calls == []


def test_out_that_is_a_folder_exits_1(tmp_path, art, capsys):
    folder = tmp_path / "maps" / "dir"
    folder.mkdir(parents=True)
    code, _, lay_path = run_paint(tmp_path, out=folder)
    assert code == 1 and art.calls == []
    assert "not a folder" in capsys.readouterr().err


# ---- the commercial checkpoint gate ---------------------------------------------------------------------

def make_catalogue(monkeypatch, tmp_path, models):
    art = tmp_path / "art-skill"
    (art / "assets").mkdir(parents=True, exist_ok=True)
    entries = [{"id": k, "commercial_output": v} for k, v in models.items()]
    (art / "assets" / "models.json").write_text(json.dumps({"models": entries}), encoding="utf-8")
    monkeypatch.setattr(engine, "art_skill", lambda: art)


def test_restricted_checkpoint_on_a_commercial_job_exits_5_before_any_engine_call(tmp_path, art, capsys,
                                                                                    monkeypatch):
    make_catalogue(monkeypatch, tmp_path, {"sdxl_base": "yes", "noobai": "restricted"})
    lay_path = write_layout(tmp_path)
    before = lay_path.read_bytes()
    code, out, _ = run_paint(tmp_path, "--model", "noobai", lay_path=lay_path)
    assert code == 5 and art.calls == [] and not out.exists()
    assert lay_path.read_bytes() == before
    err = capsys.readouterr().err
    assert "checkpoint 'noobai'" in err and "restricted" in err and "--personal" in err


def test_restricted_checkpoint_from_the_profile_default_is_gated_too(tmp_path, art, monkeypatch):
    make_catalogue(monkeypatch, tmp_path, {"noobai": "restricted"})
    profile.save({"style_defaults": {"tabletop-map": "noobai"}})
    code, _, _ = run_paint(tmp_path)
    assert code == 5 and art.calls == []


def test_restricted_checkpoint_runs_when_personal_or_the_brief_is_not_commercial(tmp_path, art, monkeypatch):
    make_catalogue(monkeypatch, tmp_path, {"noobai": "restricted"})
    code, _, _ = run_paint(tmp_path, "--model", "noobai", "--personal")
    assert code == 0 and arg(art.repaints[-1], "--model") == "noobai"
    brief = write_brief(tmp_path, commercial=False)
    code, _, _ = run_paint(tmp_path, "--model", "noobai", "--brief", str(brief))
    assert code == 0


def test_cleared_and_unlisted_checkpoints_pass_on_a_commercial_job(tmp_path, art, monkeypatch):
    make_catalogue(monkeypatch, tmp_path, {"okmodel": "yes"})
    assert run_paint(tmp_path, "--model", "okmodel")[0] == 0
    assert run_paint(tmp_path, "--model", "not_in_catalogue")[0] == 0   # local-ai-art reports unknown ids itself


def test_checkpoint_gate_without_a_catalogue_exits_2_on_a_commercial_job(tmp_path, art, capsys, monkeypatch):
    monkeypatch.setattr(engine, "art_skill", lambda: None)
    code, _, _ = run_paint(tmp_path, "--model", "noobai")
    assert code == 2 and art.calls == []
    assert "model catalogue was not found" in capsys.readouterr().err
    assert run_paint(tmp_path, "--model", "noobai", "--personal")[0] == 0
    assert run_paint(tmp_path)[0] == 0   # the default sdxl_base is never looked up


def test_roof_gates_a_restricted_checkpoint(tmp_path, art, monkeypatch):
    from .test_assets import roof_layout
    make_catalogue(monkeypatch, tmp_path, {"noobai": "restricted"})
    lay_path = roof_layout(tmp_path)
    before = lay_path.read_bytes()
    code = tabletop.main(["roof", str(lay_path), "--model", "noobai", "--out-dir", str(tmp_path / "r")])
    assert code == 5 and art.calls == []
    assert not (tmp_path / "r").exists() and lay_path.read_bytes() == before


def test_plain_level_argv_has_the_negative_and_no_grid_words_in_the_prompt(tmp_path, art):
    code, _, _ = run_paint(tmp_path, "--seed", "5", "--style", "ink")
    assert code == 0
    (call,) = art.repaints
    assert arg(call, "--negative") == paint.NEGATIVE
    assert paint.NEGATIVE == ("grid, grid lines, square grid, hex grid, text, letters, numbers, watermark, signature, "
                              "frame, border, isometric, perspective")
    assert "grid" not in arg(call, "--prompt")


def test_negative_is_in_the_paint_record_and_old_records_load(tmp_path, art):
    code, _, lay_path = run_paint(tmp_path, "--seed", "5")
    assert code == 0
    data = json.loads(lay_path.read_text(encoding="utf-8"))
    cmd = data["meta"]["paint"]["command"]
    assert cmd[cmd.index("--negative") + 1] == paint.NEGATIVE
    del cmd[cmd.index("--negative"):cmd.index("--negative") + 2]
    lay_path.write_text(json.dumps(data), encoding="utf-8")
    assert layout.errors_of(layout.validate(layout.load(lay_path))) == []


def test_profile_negative_replaces_the_default(tmp_path, art):
    profile.save({"style_defaults": {"tabletop-map-negative": "blurry"}})
    run_paint(tmp_path)
    assert arg(art.repaints[0], "--negative") == "blurry"


def test_empty_profile_negative_means_no_negative(tmp_path, art):
    profile.save({"style_defaults": {"tabletop-map-negative": ""}})
    run_paint(tmp_path)
    assert "--negative" not in art.repaints[0]


def roof_layout_file(tmp_path):
    lay = make_layout(cols=6, rows=4)
    lay.data["legend"]["roof"] = "^"
    cells = ["^^^^__", "^^^^__", "^^^^__", "______"]
    lay.data["levels"].append({"id": "roof", "name": "Roof", "elevation_ft": 20, "cells": cells,
                               "walls": [{"a": [140, 0], "b": [140, 210], "kind": "wall", "open": False}],
                               "lights": [], "regions": [], "props": []})
    lay.data["legend"]["void"] = "_"
    assert layout.errors_of(layout.validate(lay)) == []
    return write_layout(tmp_path, lay)


def test_roof_level_argv(tmp_path, art):
    lay_path = roof_layout_file(tmp_path)
    code, _, _ = run_paint(tmp_path, "--level", "roof", "--style", "ink", "--seed", "5", lay_path=lay_path)
    assert code == 0
    (call,) = art.repaints
    assert arg(call, "--prompt") == "ink, " + paint.ROOF_PROMPT
    assert arg(call, "--prompt") == ("ink, roof seen from directly above, roof tiles or shingles following the ridge, "
                                     "eaves overhanging the walls, top-down orthographic")
    assert arg(call, "--negative") == paint.NEGATIVE + ", floor plan, furniture, room interior"


def test_default_mode_is_colour_on_a_building_level_and_control_elsewhere(tmp_path, art):
    # A wall with floor on both sides (an interior wall) makes the level a building level: control mode painted
    # those walls over as plank seams (plan 8 house), colour mode keeps them.
    inner = {"a": [140, 0], "b": [140, 280], "kind": "wall", "open": False}
    lay_path = write_layout(tmp_path, make_layout(walls=[inner]))
    code, _, lay_path = run_paint(tmp_path, lay_path=lay_path)
    assert code == 0
    assert arg(art.repaints[-1], "--denoise") == "0.65"
    assert layout.load(lay_path).data["meta"]["paint"]["mode"] == "colour"
    run_paint(tmp_path, "--mode", "control", lay_path=lay_path)          # an explicit mode still wins
    assert arg(art.repaints[-1], "--denoise") == "0.9"
    # the same wall against rock is a dungeon wall: control
    rock = write_layout(tmp_path / "rock", make_layout(walls=[inner], cells=["..##..", "..##..", "..##..", "..##.."]))
    run_paint(tmp_path, lay_path=rock, out=tmp_path / "rock" / "MAP.png")
    assert layout.load(rock).data["meta"]["paint"]["mode"] == "control"


def test_roof_level_defaults_to_control_mode(tmp_path, art):
    lay_path = roof_layout_file(tmp_path)
    code, _, lay_path = run_paint(tmp_path, "--level", "roof", lay_path=lay_path)
    assert code == 0
    assert layout.load(lay_path).data["levels"][1]["paint"]["mode"] == "control"


def test_empty_profile_negative_on_a_roof_level_sends_no_negative(tmp_path, art):
    profile.save({"style_defaults": {"tabletop-map-negative": ""}})
    lay_path = roof_layout_file(tmp_path)
    code, _, _ = run_paint(tmp_path, "--level", "roof", lay_path=lay_path)
    assert code == 0
    assert "--negative" not in art.repaints[0]


# --- whole-map first pass ---------------------------------------------------------------------------------------

def big_layout(tmp_path, cols=30, rows=20, px=50):
    return write_layout(tmp_path, make_layout(cols, rows, px))


class SpyEngine:
    """Wraps the fake engine; keeps each repaint's input, guides, padded plate and result as arrays, in call order."""

    def __init__(self, real):
        self.real, self.seen = real, []

    def __call__(self, args, quiet=False):
        res = self.real(args, quiet)
        if args[0] == "repaint":
            image = Path(arg(args, "--image"))
            entry = {"image": np.asarray(Image.open(image)).copy(), "result": np.asarray(Image.open(arg(args, "--out"))).copy()}
            if (image.parent / "colour_padded.png").exists():
                entry["plate"] = np.asarray(Image.open(image.parent / "colour_padded.png")).copy()
            for g in guide_args(args):
                path = g.split("=", 1)[1].rsplit(":", 2)[0]
                entry[Path(path).name.split("_")[0]] = np.asarray(Image.open(path)).copy()
            self.seen.append(entry)
        return res


def test_big_map_does_a_whole_map_first_pass_then_the_tiled_pass(tmp_path, art):
    code, out, lay_path = run_paint(tmp_path, "--seed", "4", lay_path=big_layout(tmp_path))  # 1500x1000
    assert code == 0
    pre, main = art.repaints
    assert Image.open(out).size == (1500, 1000)
    # same model, prompt, negative, seed and denoise in both passes
    for flag in ("--model", "--prompt", "--negative", "--seed", "--denoise", "--scale"):
        assert arg(pre, flag) == arg(main, flag)
    assert arg(pre, "--seed") == "4"
    rec = json.loads(lay_path.read_text(encoding="utf-8"))["meta"]["paint"]
    assert rec["command"][rec["command"].index("--image") + 1].endswith("colour_blend.png")
    assert rec["prepass_command"][0] == "repaint"
    assert rec["prepass_command"][rec["prepass_command"].index("--image") + 1].endswith("colour_small.png")
    level_rec = json.loads(lay_path.read_text(encoding="utf-8"))["levels"][0]["paint"]
    assert level_rec["prepass_command"] == rec["prepass_command"]
    no_leftovers(art, lay_path)


@pytest.mark.parametrize("cols,rows,px,expect", [(30, 20, 50, (1024, 688)), (20, 30, 50, (688, 1024)),
                                                 (21, 41, 50, (528, 1024)), (41, 41, 51, (1024, 1024))])
def test_first_pass_size_has_a_1024_long_side_and_multiples_of_8(tmp_path, art, monkeypatch, cols, rows, px, expect):
    spy = SpyEngine(art)
    monkeypatch.setattr(engine, "run", spy)
    code, _, _ = run_paint(tmp_path, lay_path=big_layout(tmp_path, cols, rows, px))
    assert code == 0
    first = spy.seen[0]
    for key in ("image", "lines", "seg"):
        h, w = first[key].shape[:2]
        assert (w, h) == expect
    assert max(expect) == 1024 and expect[0] % 8 == 0 and expect[1] % 8 == 0
    assert paint.prepass_size((cols * px, rows * px)) == expect


def test_tiled_pass_starts_from_the_blend_of_the_plate_and_the_first_pass(tmp_path, art, monkeypatch):
    spy = SpyEngine(art)
    monkeypatch.setattr(engine, "run", spy)
    code, _, _ = run_paint(tmp_path, lay_path=big_layout(tmp_path))
    assert code == 0
    pre, main = spy.seen
    plate = pre["plate"]
    assert main["image"].shape == plate.shape == (1000, 1504, 3)
    up = np.asarray(Image.fromarray(pre["result"]).resize((plate.shape[1], plate.shape[0]), Image.LANCZOS))
    want = plate.astype(float) * (1 - paint.PREPASS_BLEND) + up.astype(float) * paint.PREPASS_BLEND
    assert np.abs(main["image"].astype(float) - want).max() <= 1.5
    assert not np.array_equal(main["image"], plate)


def test_seg_guide_is_shrunk_without_inventing_colours(tmp_path, art, monkeypatch):
    spy = SpyEngine(art)
    monkeypatch.setattr(engine, "run", spy)
    code, _, _ = run_paint(tmp_path, lay_path=big_layout(tmp_path))
    assert code == 0
    full = {tuple(c) for c in np.unique(spy.seen[1]["seg"].reshape(-1, 3), axis=0)}
    small = {tuple(c) for c in np.unique(spy.seen[0]["seg"].reshape(-1, 3), axis=0)}
    assert small <= full


def test_thin_lines_keep_their_ink_when_shrunk():
    lines = Image.new("L", (3000, 2000), 0)
    arr = np.asarray(lines).copy()
    arr[1000, :] = 255  # one pixel tall
    small = np.asarray(paint._shrink(Image.fromarray(arr), (1024, 688), "lines"))
    assert (small.max(axis=1) == 255).sum() >= 1
    assert small.max() == 255


def test_no_prepass_flag_does_one_pass(tmp_path, art):
    code, _, lay_path = run_paint(tmp_path, "--no-prepass", lay_path=big_layout(tmp_path))
    assert code == 0
    (call,) = art.repaints
    assert arg(call, "--image").endswith("colour_padded.png")
    data = json.loads(lay_path.read_text(encoding="utf-8"))
    assert "prepass_command" not in data["meta"]["paint"]
    assert "prepass_command" not in data["levels"][0]["paint"]


@pytest.mark.parametrize("cols,rows,px", [(6, 4, 70), (20, 20, 51), (16, 16, 64)])
def test_maps_of_1024_or_less_do_one_pass(tmp_path, art, cols, rows, px):
    code, _, lay_path = run_paint(tmp_path, lay_path=big_layout(tmp_path, cols, rows, px))
    assert code == 0
    assert len(art.repaints) == 1
    assert "prepass_command" not in json.loads(lay_path.read_text(encoding="utf-8"))["meta"]["paint"]


def test_just_over_1024_does_two_passes(tmp_path, art):
    code, _, _ = run_paint(tmp_path, lay_path=big_layout(tmp_path, 21, 10, 49))  # 1029 wide
    assert code == 0 and len(art.repaints) == 2


def test_failed_first_pass_stops_before_the_tiled_pass_and_leaves_nothing(tmp_path, art):
    art.code = 3
    code, out, lay_path = run_paint(tmp_path, lay_path=big_layout(tmp_path))
    assert code == 3 and not out.exists()
    assert len(art.repaints) == 1
    no_leftovers(art, lay_path)


def test_wrong_size_first_pass_is_exit_1(tmp_path, art, capsys):
    art.grow = (8, 0)
    code, out, _ = run_paint(tmp_path, lay_path=big_layout(tmp_path))
    assert code == 1 and not out.exists()
    assert "first-pass image" in capsys.readouterr().err


def test_restricted_model_on_a_big_map_makes_no_engine_call(tmp_path, art, monkeypatch, capsys):
    make_catalogue(monkeypatch, tmp_path, {"sdxl_base": "yes", "noobai": "restricted"})
    code, out, _ = run_paint(tmp_path, "--model", "noobai", lay_path=big_layout(tmp_path))
    assert code == 5 and art.calls == [] and not out.exists()


def test_restricted_lora_on_a_big_map_makes_no_engine_call(tmp_path, art):
    make_lora(tmp_path, "noncom", "no")
    code, out, _ = run_paint(tmp_path, "--lora", "noncom:0.7", lay_path=big_layout(tmp_path))
    assert code == 5 and art.calls == [] and not out.exists()

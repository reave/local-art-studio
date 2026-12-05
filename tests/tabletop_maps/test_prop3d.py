"""prop3d: a 3D prop from a prompt or an image. local-ai-art is patched at tmaps.engine.run and Blender at
tmaps.tools; one test runs the real decimate script in Blender (CPU, headless) and is skipped without it."""
import io
import json
import struct
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import tabletop
from tmaps import engine, layout, mesh3d, prop3d, sidecar, tools
from tmaps.engine import EngineResult
from tmaps.export import generic
from tmaps.gltf import Material, Mesh, Node, flat_shaded, write_glb

from .test_assets import ArtFake, arg
from .test_paint import make_lora, write_layout

CATALOGUE = {"sdxl_base": "yes", "birefnet": "yes", "trellis2": "yes", "dinov3_vitl": "restricted"}


def dense_glb(path, n_u=24, n_v=12, centre=(5.0, 3.0, -2.0), radii=(2.0, 1.0, 1.0), colours=True, texture=True):
    """An ellipsoid with 2 * n_u * n_v triangles, UVs, vertex colours and a texture, away from the origin."""
    u, v = np.meshgrid(np.linspace(0, 2 * np.pi, n_u + 1), np.linspace(0, np.pi, n_v + 1))
    unit = np.stack([np.sin(v) * np.cos(u), np.cos(v), np.sin(v) * np.sin(u)], axis=-1).reshape(-1, 3)
    pos = (unit * radii + centre).astype(np.float32)
    nrm = (unit / np.linalg.norm(unit, axis=1, keepdims=True).clip(1e-9)).astype(np.float32)
    uv = np.stack([u / (2 * np.pi), v / np.pi], axis=-1).reshape(-1, 2).astype(np.float32)
    idx = []
    w = n_u + 1
    for j in range(n_v):
        for i in range(n_u):
            a, b, c, d = j * w + i, j * w + i + 1, (j + 1) * w + i, (j + 1) * w + i + 1
            idx += [[a, c, b], [b, c, d]]
    col = (np.clip((unit + 1) * 127, 0, 255).astype(np.uint8))
    col = np.concatenate([col, np.full((len(col), 1), 255, np.uint8)], axis=1) if colours else None
    png = None
    if texture:
        buf = io.BytesIO()
        Image.fromarray(np.tile(np.arange(32, dtype=np.uint8) * 8, (32, 1))[..., None].repeat(3, axis=2)).save(buf, "PNG")
        png = buf.getvalue()
    mesh = Mesh(positions=pos, normals=nrm, uvs=uv, colors=col, indices=np.array(idx, np.uint32), material="m")
    write_glb([Node("blob", mesh)], {"m": Material(base_color_png=png)}, path)
    return 2 * n_u * n_v


class P3Fake(ArtFake):
    """ArtFake plus image3d, which writes a dense GLB into --out and reports it."""

    def __init__(self):
        super().__init__()
        self.glb_faces = 2 * 24 * 12

    def __call__(self, args, quiet=False):
        args = [str(a) for a in args]
        if args[0] == "image3d" and "image3d" not in self.fail:
            self.calls.append(args)
            folder = Path(arg(args, "--out"))
            glb = folder / f"{arg(args, '--name')}_00001.glb"
            dense_glb(glb)
            return EngineResult(0, [glb], f"output {glb}\n", "")
        return super().__call__(args, quiet)


@pytest.fixture
def p3(monkeypatch, tmp_path):
    systmp = tmp_path / "systmp"
    systmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(systmp))
    monkeypatch.setattr(engine, "require_art", lambda: Path("art"))
    fake = P3Fake()
    fake.systmp = systmp
    monkeypatch.setattr(engine, "run", fake)
    monkeypatch.setattr(generic, "_catalogue", lambda: dict(CATALOGUE))
    fake.blender_calls = []

    def fake_blender(script, args, timeout_s=1800):
        fake.blender_calls.append((Path(script).name, [str(a) for a in args]))
        shutil.copyfile(args[0], args[1])
        return subprocess.CompletedProcess([], 0, "faces 100\n", "")

    monkeypatch.setattr(tools, "blender", lambda: Path("blender.exe"))
    monkeypatch.setattr(tools, "run_blender", fake_blender)
    return fake


def main(*a):
    return tabletop.main(["prop3d", *map(str, a)])


def bounds(path):
    parts, _, _ = mesh3d._load_glb_parts(path)
    pos = np.concatenate([p["pos"] for p in parts])
    return pos.min(axis=0), pos.max(axis=0)


# ---- the sidecar check ------------------------------------------------------------------------

def test_is_user_stl(tmp_path):
    png = tmp_path / "a.png"
    png.write_bytes(b"x")
    assert sidecar.is_user_stl(png) is False
    side = tmp_path / "a.png.source.json"
    side.write_text(json.dumps({"source": "user-stl", "ai": False}), encoding="utf-8")
    assert sidecar.is_user_stl(png) is True
    side.write_text(json.dumps({"source": "image3d"}), encoding="utf-8")
    assert sidecar.is_user_stl(png) is False
    side.write_text("{not json", encoding="utf-8")
    assert sidecar.is_user_stl(png) is True                     # malformed fails safe
    side.write_text("[]", encoding="utf-8")
    assert sidecar.is_user_stl(png) is True
    assert sidecar.is_user_stl(tmp_path / "x.STL") is True


def test_a_user_stl_input_exits_1_before_any_engine_call(tmp_path, p3, capsys):
    img = tmp_path / "render.png"
    Image.new("RGB", (8, 8)).save(img)
    (tmp_path / "render.png.source.json").write_text(json.dumps({"source": "user-stl"}), encoding="utf-8")
    out = tmp_path / "p.glb"
    assert main("--image", img, "--out", out) == 1
    assert p3.calls == [] and p3.blender_calls == [] and not out.exists()
    assert capsys.readouterr().err.strip() == sidecar.REFUSAL
    assert main("--image", tmp_path / "hero.stl", "--out", out) == 1 and p3.calls == []


def test_a_malformed_sidecar_also_refuses(tmp_path, p3):
    img = tmp_path / "render.png"
    Image.new("RGB", (8, 8)).save(img)
    (tmp_path / "render.png.source.json").write_text("{oops", encoding="utf-8")
    assert main("--image", img, "--out", tmp_path / "p.glb") == 1 and p3.calls == []


# ---- the call sequence ------------------------------------------------------------------------

def test_prompt_call_sequence(tmp_path, p3):
    out = tmp_path / "p.glb"
    assert main("--prompt", "oak chest", "--seed", "7", "--out", out) == 0
    assert [c[0] for c in p3.calls] == ["txt2img", "cutout", "image3d"]
    t2i, cut, i3d = p3.calls
    assert arg(t2i, "--prompt") == ("oak chest, single object, three-quarter view, plain light grey background, "
                                    "studio light")
    assert (arg(t2i, "--model"), arg(t2i, "--seed")) == ("sdxl_base", "7")
    assert "--clean" in cut and arg(cut, "--image").endswith("_00001.png")
    assert arg(i3d, "--image").endswith("_00001_clean.png")      # the cleaned cut-out, the last cutout output
    assert arg(i3d, "--seed") == "7"
    assert p3.blender_calls[0][0] == "decimate.py"
    assert p3.blender_calls[0][1][2] == "20000"
    assert out.is_file() and out.with_name("p.glb.json").is_file()


def test_the_work_folder_is_in_system_temp_and_removed(tmp_path, p3):
    assert main("--prompt", "x", "--out", tmp_path / "p.glb") == 0
    folders = {Path(arg(c, "--out")).parent for c in p3.calls if "--out" in c}
    assert folders == {p3.systmp}
    assert list(p3.systmp.iterdir()) == []


def test_image_input_goes_straight_to_image3d(tmp_path, p3):
    img = tmp_path / "chest.png"
    Image.new("RGBA", (16, 16), (200, 10, 10, 255)).save(img)
    out = tmp_path / "p.glb"
    assert main("--image", img, "--faces", "500", "--out", out) == 0
    assert [c[0] for c in p3.calls] == ["image3d"] and arg(p3.calls[0], "--image") == str(img)
    assert p3.blender_calls[0][1][2] == "500"
    rec = json.loads(out.with_name("p.glb.json").read_text(encoding="utf-8"))
    assert [m["id"] for m in rec["models"]] == ["birefnet", "trellis2", "dinov3_vitl"]   # no alpha: image3d cuts out


def test_prompt_and_image_together_or_neither_exit_1(tmp_path, p3):
    assert main("--out", tmp_path / "p.glb") == 1
    img = tmp_path / "a.png"
    Image.new("RGB", (8, 8)).save(img)
    assert main("--prompt", "x", "--image", img, "--out", tmp_path / "p.glb") == 1
    assert p3.calls == []


def test_art_skill_missing_exits_2(tmp_path, monkeypatch):
    monkeypatch.undo()   # the real require_art, with the isolated (empty) profile
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(tmp_path / "empty"))
    assert main("--prompt", "x", "--out", tmp_path / "p.glb") == 2


# ---- passthrough failures -----------------------------------------------------------------------

@pytest.mark.parametrize("code,words", [(7, "DINOv3"), (3, "minimum"), (5, "license")])
def test_image3d_exit_codes_pass_through_with_the_next_step(tmp_path, p3, capsys, code, words):
    p3.fail["image3d"] = (code, "engine says no")
    out = tmp_path / "p.glb"
    assert main("--prompt", "x", "--out", out) == code
    err = capsys.readouterr().err
    assert "next step:" in err and words in err
    assert not out.exists() and not out.with_name("p.glb.json").exists() and not out.with_name("p.raw.glb").exists()
    assert p3.blender_calls == [] and list(p3.systmp.iterdir()) == []


def test_other_engine_failure_leaves_nothing(tmp_path, p3):
    p3.fail["cutout"] = (1, "boom")
    out = tmp_path / "p.glb"
    assert main("--prompt", "x", "--out", out) == 1
    assert list(tmp_path.glob("p*")) == []


# ---- no Blender ---------------------------------------------------------------------------------

def test_no_blender_keeps_the_raw_glb_and_exits_2(tmp_path, p3, monkeypatch, capsys):
    monkeypatch.setattr(tools, "blender", lambda: None)
    out = tmp_path / "p.glb"
    assert main("--prompt", "x", "--out", out) == 2
    err = capsys.readouterr().err
    assert "heavy" in err and "576 faces" in err and tools.MISSING_MESSAGE in err
    assert (tmp_path / "p.raw.glb").is_file() and not out.exists() and not out.with_name("p.glb.json").exists()
    assert list(p3.systmp.iterdir()) == []


def test_no_blender_leaves_the_layout_untouched(tmp_path, p3, monkeypatch):
    monkeypatch.setattr(tools, "blender", lambda: None)
    lay_path = write_layout(tmp_path)
    before = lay_path.read_bytes()
    assert main("--prompt", "x", "--place", lay_path, "--at", "1,1", "--out", lay_path.parent / "p.glb") == 2
    assert lay_path.read_bytes() == before


def _only_raw(tmp_path, p3, stem="p"):
    assert sorted(f.name for f in tmp_path.glob(stem + "*")) == [f"{stem}.raw.glb", f"{stem}.raw.glb.json"]
    assert list(p3.systmp.iterdir()) == []
    rec = json.loads((tmp_path / f"{stem}.raw.glb.json").read_text(encoding="utf-8"))
    assert rec["source"] == "image3d" and rec["prompt"] == "x"


def test_a_failed_decimate_keeps_the_raw_glb_and_exits_1(tmp_path, p3, monkeypatch, capsys):
    monkeypatch.setattr(tools, "run_blender", lambda *a, **k: subprocess.CompletedProcess([], 1, "", "kaboom"))
    assert main("--prompt", "x", "--out", tmp_path / "p.glb") == 1
    err = capsys.readouterr().err
    assert "kaboom" in err and "p.raw.glb" in err and "--from-raw p.raw.glb" in err
    _only_raw(tmp_path, p3)                                      # no final PROP.glb, no PROP.glb.json


def test_a_shrunk_mesh_keeps_the_raw_glb(tmp_path, p3, monkeypatch):
    def tiny(script, args, timeout_s=1800):
        dense_glb(args[1], n_u=6, n_v=4, radii=(0.1, 0.1, 0.1))
        return subprocess.CompletedProcess([], 0, "", "")

    monkeypatch.setattr(tools, "run_blender", tiny)
    assert main("--prompt", "x", "--out", tmp_path / "p.glb") == 1
    _only_raw(tmp_path, p3)


def test_a_place_failure_after_image3d_keeps_the_raw_glb(tmp_path, p3, monkeypatch):
    from tmaps import artcommon

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(artcommon, "commit_files", boom)
    lay_path = write_layout(tmp_path)
    before = lay_path.read_bytes()
    out = lay_path.parent / "p.glb"
    with pytest.raises(OSError):
        main("--prompt", "x", "--place", lay_path, "--at", "1,1", "--out", out)
    assert lay_path.read_bytes() == before and not out.exists()
    assert (lay_path.parent / "p.raw.glb").is_file() and (lay_path.parent / "p.raw.glb.json").is_file()


def test_from_raw_finishes_what_a_failed_decimate_kept(tmp_path, p3, monkeypatch):
    real = tools.run_blender
    monkeypatch.setattr(tools, "run_blender", lambda *a, **k: subprocess.CompletedProcess([], 1, "", "kaboom"))
    assert main("--prompt", "x", "--out", tmp_path / "p.glb") == 1
    monkeypatch.setattr(tools, "run_blender", real)
    calls = len(p3.calls)
    assert main("--from-raw", tmp_path / "p.raw.glb", "--out", tmp_path / "p.glb") == 0
    assert len(p3.calls) == calls and (tmp_path / "p.glb").is_file()


# ---- commercial gate and --lora ---------------------------------------------------------------------

def test_lora_is_passed_to_txt2img_only(tmp_path, p3):
    make_lora(tmp_path, "inks", "yes")
    assert main("--prompt", "x", "--lora", "inks:0.6", "--out", tmp_path / "p.glb") == 0
    t2i = p3.of("txt2img")[0]
    assert arg(t2i, "--lora") == "inks:0.6"
    assert "--lora" not in p3.of("image3d")[0]
    rec = json.loads((tmp_path / "p.glb.json").read_text(encoding="utf-8"))
    assert {"id": "inks", "commercial_output": "yes"} in rec["models"]


def test_restricted_lora_exits_5_before_any_engine_call_unless_personal(tmp_path, p3):
    make_lora(tmp_path, "noncom", "no")
    out = tmp_path / "p.glb"
    assert main("--prompt", "x", "--lora", "noncom", "--out", out) == 5
    assert p3.calls == [] and not out.exists()
    assert main("--prompt", "x", "--lora", "noncom", "--personal", "--out", out) == 0
    assert arg(p3.of("txt2img")[0], "--lora") == "noncom"


def test_lora_with_an_image_is_refused(tmp_path, p3):
    img = tmp_path / "a.png"
    Image.new("RGBA", (8, 8)).save(img)
    assert main("--image", img, "--lora", "x", "--out", tmp_path / "p.glb") == 1 and p3.calls == []


# ---- the record -------------------------------------------------------------------------------------

def test_the_json_record_and_licence_note(tmp_path, p3, capsys):
    out = tmp_path / "p.glb"
    assert main("--prompt", "oak chest", "--seed", "11", "--faces", "300", "--out", out) == 0
    text = capsys.readouterr().out
    assert "DINOv3" in text and "restricted" in text and "p.glb.json" in text
    rec = json.loads(out.with_name("p.glb.json").read_text(encoding="utf-8"))
    assert rec["models"] == [{"id": "sdxl_base", "commercial_output": "yes"},
                             {"id": "birefnet", "commercial_output": "yes"},
                             {"id": "trellis2", "commercial_output": "yes"},
                             {"id": "dinov3_vitl", "commercial_output": "restricted"}]
    assert (rec["prompt"], rec["seed"], rec["source"]) == ("oak chest", 11, "image3d")
    assert rec["faces"] == 576                                  # the fake Blender does not decimate


def test_the_restricted_encoder_is_recorded_even_for_personal_jobs(tmp_path, p3):
    assert main("--prompt", "x", "--personal", "--out", tmp_path / "p.glb") == 0
    rec = json.loads((tmp_path / "p.glb.json").read_text(encoding="utf-8"))
    assert {"id": "dinov3_vitl", "commercial_output": "restricted"} in rec["models"]


# ---- recentre and scale ---------------------------------------------------------------------------

def test_the_prop_is_based_on_the_floor_centred_and_fitted(tmp_path, p3):
    out = tmp_path / "p.glb"
    assert main("--prompt", "x", "--cells", "2x1", "--out", out) == 0
    lo, hi = bounds(out)
    assert lo[1] == pytest.approx(0, abs=1e-5)
    assert (lo[0] + hi[0]) / 2 == pytest.approx(0, abs=1e-5) and (lo[2] + hi[2]) / 2 == pytest.approx(0, abs=1e-5)
    # the 4 x 1 x 2 ellipsoid (x radius 2, z radius 1) fits 2 x 1 cells = 3.048 x 1.524 m, width-limited
    assert hi[0] - lo[0] == pytest.approx(3.048, abs=1e-3)
    assert (hi[2] - lo[2]) / (hi[0] - lo[0]) == pytest.approx(0.5, abs=1e-3)     # proportions kept
    assert (hi[1] - lo[1]) / (hi[0] - lo[0]) == pytest.approx(0.5, abs=1e-3)


def test_fit_keeps_colours_uvs_and_texture(tmp_path):
    src, dst = tmp_path / "a.glb", tmp_path / "b.glb"
    dense_glb(src)
    assert prop3d.fit_glb(src, dst, 1.524, 1.524) == 576
    parts, mats, _ = mesh3d._load_glb_parts(dst)
    assert parts[0]["col"] is not None and parts[0]["uv"] is not None and parts[0]["nrm"] is not None
    assert mats[0].base_color_png is not None


# ---- placing ----------------------------------------------------------------------------------------

def test_place_writes_a_valid_layout_with_the_models(tmp_path, p3):
    lay_path = write_layout(tmp_path)
    out = lay_path.parent / "props" / "chest.glb"
    assert main("--prompt", "chest", "--kind", "chest", "--cells", "2x1", "--place", lay_path, "--at", "2,1",
                "--label", "Chest", "--out", out) == 0
    lay = layout.load(lay_path)
    assert layout.errors_of(layout.validate(lay)) == []
    (p,) = lay.levels[0]["props"]
    assert p["asset"] == "props/chest.glb" and (p["x"], p["y"], p["w"], p["h"]) == (105.0, 70.0, 140, 70)
    assert p["kind"] == "chest" and p["label"] == "Chest"
    assert [m["id"] for m in p["models"]] == ["sdxl_base", "birefnet", "trellis2", "dinov3_vitl"]
    assert p["models"][-1]["commercial_output"] == "restricted"


def test_place_outside_the_map_exits_1_before_generating(tmp_path, p3):
    lay_path = write_layout(tmp_path)
    before = lay_path.read_bytes()
    assert main("--prompt", "x", "--cells", "4x4", "--place", lay_path, "--at", "5,3",
                "--out", lay_path.parent / "p.glb") == 1
    assert lay_path.read_bytes() == before and p3.calls == []


def test_layout_validates_prop_models(tmp_path):
    lay = layout.load(write_layout(tmp_path))
    lay.levels[0]["props"] = [{"id": "a", "kind": "k", "label": "k", "x": 0, "y": 0, "w": 70, "h": 70,
                               "rot_deg": 0, "models": [{"id": "trellis2", "commercial_output": "yes"}]}]
    assert layout.errors_of(layout.validate(lay)) == []
    for bad in ("nope", [{"id": "x"}], [3], [{"id": "", "commercial_output": "yes"}]):
        lay.levels[0]["props"][0]["models"] = bad
        errs = layout.errors_of(layout.validate(lay))
        assert any("props/0/models" in e for e in errs), bad


def test_the_generic_manifest_models_include_a_placed_prop3d_prop(tmp_path, p3):
    lay_path = write_layout(tmp_path)
    assert main("--prompt", "chest", "--place", lay_path, "--at", "1,1", "--out", lay_path.parent / "c.glb") == 0
    assert main("--prompt", "barrel", "--place", lay_path, "--at", "3,2", "--out", lay_path.parent / "b.glb") == 0
    lay = layout.load(lay_path)
    models = {m["id"]: m for m in generic.model_licences(lay.data)}
    assert models["dinov3_vitl"]["commercial_output"] == "restricted"
    assert models["dinov3_vitl"]["kind"] == "prop3d" and len(models["dinov3_vitl"]["used_by"]) == 2
    assert set(models) == {"sdxl_base", "birefnet", "trellis2", "dinov3_vitl"}


def test_the_real_generic_export_lists_the_prop_models(tmp_path, p3):
    lay_path = write_layout(tmp_path)
    Image.new("RGB", (6 * 70, 4 * 70), (90, 90, 90)).save(lay_path.parent / "map.png")
    lay = layout.load(lay_path)
    lay.data["art"] = {"map": "map.png"}
    layout.save(lay, lay_path)
    assert main("--prompt", "chest", "--place", lay_path, "--at", "1,1", "--out", lay_path.parent / "c.glb") == 0
    out = tmp_path / "exp"
    code = tabletop.main(["export", str(lay_path), "--to", "generic", "--out", str(out)])
    assert code == 0
    manifest = json.loads(next(out.rglob("manifest.json")).read_text(encoding="utf-8"))
    byid = {m["id"]: m for m in manifest["models"]}
    assert byid["dinov3_vitl"]["commercial_output"] == "restricted"


# ---- the real Blender decimate ---------------------------------------------------------------------

def test_real_blender_decimates_keeping_colours_and_texture(tmp_path):
    if tools.blender() is None:
        pytest.skip("no Blender on this machine")
    src, dec, fin = tmp_path / "dense.glb", tmp_path / "dec.glb", tmp_path / "fit.glb"
    n = dense_glb(src, n_u=120, n_v=60)                          # 14,400 triangles
    proc = tools.run_blender(prop3d.DECIMATE_SCRIPT, [src, dec, 2000], timeout_s=300)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    parts, mats, _ = mesh3d._load_glb_parts(dec)
    faces = sum(len(p["idx"]) for p in parts)
    assert 1200 <= faces <= 2600 < n
    assert all(p["col"] is not None for p in parts) and all(p["uv"] is not None for p in parts)
    assert any(m.base_color_png for m in mats.values())
    prop3d.fit_glb(dec, fin, 1.524, 1.524)
    lo, hi = bounds(fin)
    assert lo[1] == pytest.approx(0, abs=1e-4) and (hi[0] - lo[0]) == pytest.approx(1.524, abs=1e-3)


def triangle_soup_glb(path, n_u=60, n_v=30):
    """The dense ellipsoid with every triangle split off on its own (no shared vertices), like image-to-3D output."""
    dense_glb(path, n_u=n_u, n_v=n_v)
    parts, mats, _ = mesh3d._load_glb_parts(path)
    p = parts[0]
    soup = flat_shaded(p["pos"], p["idx"], material="m", uvs=p["uv"], colors=p["col"])
    write_glb([Node("blob", soup)], {"m": mats.get(p["mat"]) or Material()}, path)
    return len(p["idx"])


def test_real_blender_reaches_the_target_on_a_mesh_split_per_triangle(tmp_path):
    if tools.blender() is None:
        pytest.skip("no Blender on this machine")
    src, dec = tmp_path / "soup.glb", tmp_path / "dec.glb"
    n = triangle_soup_glb(src)                                   # 3,600 triangles, 10,800 vertices
    proc = tools.run_blender(prop3d.DECIMATE_SCRIPT, [src, dec, 800], timeout_s=300)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    parts, mats, _ = mesh3d._load_glb_parts(dec)
    faces = sum(len(p["idx"]) for p in parts)
    assert 400 <= faces <= 800 * 1.25 < n
    assert all(p["col"] is not None and p["uv"] is not None for p in parts)
    assert any(m.base_color_png for m in mats.values())
    prop3d.check_decimated_bounds(src, dec)


def test_real_blender_drops_loose_crumbs_and_keeps_the_body(tmp_path):
    if tools.blender() is None:
        pytest.skip("no Blender on this machine")
    src, dec = tmp_path / "body.glb", tmp_path / "dec.glb"
    dense_glb(src, n_u=60, n_v=30)
    parts, mats, _ = mesh3d._load_glb_parts(src)
    p = parts[0]
    far = p["pos"][:3] + np.array([50, 50, 50], np.float32)      # one lone triangle far away: a crumb
    pos = np.concatenate([p["pos"], far])
    idx = np.concatenate([p["idx"], [[len(p["pos"]), len(p["pos"]) + 1, len(p["pos"]) + 2]]])
    write_glb([Node("blob", flat_shaded(pos, idx, material="m"))], {"m": Material()}, src)
    proc = tools.run_blender(prop3d.DECIMATE_SCRIPT, [src, dec, 800], timeout_s=300)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    lo, hi = bounds(dec)
    assert hi.max() < 20                                         # the crumb at 50 is gone


def plated_blob_glb(path):
    """The dense ellipsoid plus a closed thin plate (0.1 thick, thicker than the voxel) standing clear of its end."""
    dense_glb(path, n_u=60, n_v=30)
    parts, _, _ = mesh3d._load_glb_parts(path)
    p = parts[0]
    lo, hi = np.array([7.2, 2.2, -2.05]), np.array([9.2, 3.8, -1.95])          # clear of the ellipsoid, which ends at x = 7
    c = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])], np.float32)
    quads = [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]]
    tri = np.array([t for q in quads for t in ([q[0], q[1], q[2]], [q[0], q[2], q[3]])])
    # winding does not matter to the voxel remesh; the plate is a flat orange
    pos = np.concatenate([p["pos"], c])
    idx = np.concatenate([p["idx"], tri + len(p["pos"])])
    col = np.concatenate([p["col"], np.tile(np.array([[255, 128, 0, 255]], np.uint8), (8, 1))])
    mesh = flat_shaded(pos.astype(np.float32), idx.astype(np.uint32), material="m", colors=col)
    write_glb([Node("blob", mesh)], {"m": Material()}, path)
    return float(hi[0])


def test_real_blender_voxel_path_keeps_a_thin_part_and_the_colours(tmp_path, monkeypatch):
    if tools.blender() is None:
        pytest.skip("no Blender on this machine")
    monkeypatch.setenv("TMAPS_TEST_MODE", "1")
    monkeypatch.setenv("TMAPS_DECIMATE_FORCE_VOXEL", "1")
    src, dec = tmp_path / "plate.glb", tmp_path / "dec.glb"
    plate_end = plated_blob_glb(src)
    proc = tools.run_blender(prop3d.DECIMATE_SCRIPT, [src, dec, 1500], timeout_s=300)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "path: voxel" in proc.stdout and "accepted" in proc.stdout
    parts, _, _ = mesh3d._load_glb_parts(dec)
    assert sum(len(p["idx"]) for p in parts) <= 1500 * 1.25
    assert all(p["col"] is not None for p in parts)
    assert np.ptp(np.concatenate([p["col"][:, :3] for p in parts]).astype(int), axis=0).max() > 40   # not one flat colour
    assert bounds(dec)[1][0] >= plate_end - 0.1                                       # the thin plate survived


def test_real_blender_voxel_result_that_fails_the_guard_falls_back_to_the_collapse(tmp_path, monkeypatch):
    if tools.blender() is None:
        pytest.skip("no Blender on this machine")
    monkeypatch.setenv("TMAPS_TEST_MODE", "1")
    monkeypatch.setenv("TMAPS_DECIMATE_FORCE_VOXEL", "1")
    monkeypatch.setenv("TMAPS_DECIMATE_COVERAGE_P99", "0")
    src, dec = tmp_path / "plate.glb", tmp_path / "dec.glb"
    plated_blob_glb(src)
    proc = tools.run_blender(prop3d.DECIMATE_SCRIPT, [src, dec, 1500], timeout_s=300)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "path: collapse" in proc.stdout and proc.stdout.count("rejected") == 2
    parts, _, _ = mesh3d._load_glb_parts(dec)
    assert 700 <= sum(len(p["idx"]) for p in parts) <= 1500 * 1.25


def test_real_blender_env_hooks_are_ignored_without_test_mode(tmp_path, monkeypatch):
    if tools.blender() is None:
        pytest.skip("no Blender on this machine")
    monkeypatch.delenv("TMAPS_TEST_MODE", raising=False)
    monkeypatch.setenv("TMAPS_DECIMATE_FORCE_VOXEL", "1")
    monkeypatch.setenv("TMAPS_DECIMATE_COVERAGE_P99", "not-a-number")
    src, dec = tmp_path / "plate.glb", tmp_path / "dec.glb"
    plated_blob_glb(src)
    proc = tools.run_blender(prop3d.DECIMATE_SCRIPT, [src, dec, 1500], timeout_s=300)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "path: collapse" in proc.stdout and "voxel 0." not in proc.stdout


def test_real_blender_a_bad_coverage_value_in_test_mode_is_ignored(tmp_path, monkeypatch):
    if tools.blender() is None:
        pytest.skip("no Blender on this machine")
    monkeypatch.setenv("TMAPS_TEST_MODE", "1")
    monkeypatch.setenv("TMAPS_DECIMATE_FORCE_VOXEL", "1")
    monkeypatch.setenv("TMAPS_DECIMATE_COVERAGE_P99", "not-a-number")
    src, dec = tmp_path / "plate.glb", tmp_path / "dec.glb"
    plated_blob_glb(src)
    proc = tools.run_blender(prop3d.DECIMATE_SCRIPT, [src, dec, 1500], timeout_s=300)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "path: voxel" in proc.stdout


def test_real_blender_a_voxel_exception_keeps_the_collapse_result(tmp_path, monkeypatch):
    if tools.blender() is None:
        pytest.skip("no Blender on this machine")
    monkeypatch.setenv("TMAPS_TEST_MODE", "1")
    monkeypatch.setenv("TMAPS_DECIMATE_FORCE_VOXEL", "1")
    monkeypatch.setenv("TMAPS_DECIMATE_FAIL_VOXEL", "1")
    src, dec = tmp_path / "plate.glb", tmp_path / "dec.glb"
    plated_blob_glb(src)
    proc = tools.run_blender(prop3d.DECIMATE_SCRIPT, [src, dec, 1500], timeout_s=300)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert proc.stdout.count("failed (forced voxel failure") == 2 and "path: collapse" in proc.stdout
    parts, _, _ = mesh3d._load_glb_parts(dec)
    assert 700 <= sum(len(p["idx"]) for p in parts) <= 1500 * 1.25


def shelled_blob_glb(path):
    """The dense ellipsoid with a smaller one inside it (an inner shell, as image-to-3D meshes have) and an inner
    shell of the same kind sunk further in: neither touches the outside."""
    dense_glb(path, n_u=60, n_v=30)
    parts, _, _ = mesh3d._load_glb_parts(path)
    p = parts[0]
    centre = np.array([5.0, 3.0, -2.0], np.float32)
    pos, idx, col = [p["pos"]], [p["idx"]], [p["col"]]
    for k, scale in enumerate((0.6, 0.3), start=1):
        pos.append(((p["pos"] - centre) * scale + centre).astype(np.float32))
        idx.append(p["idx"] + k * len(p["pos"]))
        col.append(p["col"])
    mesh = flat_shaded(np.concatenate(pos), np.concatenate(idx).astype(np.uint32), material="m",
                       colors=np.concatenate(col))
    write_glb([Node("blob", mesh)], {"m": Material()}, path)


def test_real_blender_the_guard_ignores_inner_shells_the_voxel_remesh_removes(tmp_path, monkeypatch):
    if tools.blender() is None:
        pytest.skip("no Blender on this machine")
    monkeypatch.setenv("TMAPS_TEST_MODE", "1")
    monkeypatch.setenv("TMAPS_DECIMATE_FORCE_VOXEL", "1")
    src, dec = tmp_path / "shelled.glb", tmp_path / "dec.glb"
    shelled_blob_glb(src)
    proc = tools.run_blender(prop3d.DECIMATE_SCRIPT, [src, dec, 1500], timeout_s=300)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "path: voxel" in proc.stdout and "accepted" in proc.stdout, proc.stdout
    skipped = int(proc.stdout.split("exterior samples; ")[1].split(" of ")[0])
    assert skipped > 5000                                    # two of the three shells are inside the result
    parts, _, _ = mesh3d._load_glb_parts(dec)
    assert sum(len(p["idx"]) for p in parts) <= 1500 * 1.25


def test_real_blender_a_stalled_collapse_takes_the_best_voxel_candidate_with_a_warning(tmp_path, monkeypatch):
    if tools.blender() is None:
        pytest.skip("no Blender on this machine")
    monkeypatch.setenv("TMAPS_TEST_MODE", "1")
    monkeypatch.setenv("TMAPS_DECIMATE_STALL_COLLAPSE", "1")       # the collapse leaves all 14,400 faces: over 2x
    monkeypatch.setenv("TMAPS_DECIMATE_COVERAGE_P99", "0")         # and every voxel candidate fails the guard
    src, dec = tmp_path / "dense.glb", tmp_path / "dec.glb"
    dense_glb(src, n_u=120, n_v=60)
    proc = tools.run_blender(prop3d.DECIMATE_SCRIPT, [src, dec, 1500], timeout_s=300)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert proc.stdout.count("rejected") == 2 and "path: voxel" in proc.stdout
    assert "WARNING: the collapse stalled" in proc.stdout and "using the best one" in proc.stdout
    assert "meshes 1" in [l.strip() for l in proc.stdout.splitlines()]
    parts, _, _ = mesh3d._load_glb_parts(dec)
    assert sum(len(p["idx"]) for p in parts) <= 1500 * 1.25


def test_real_blender_a_stalled_collapse_with_no_voxel_candidate_keeps_the_collapse(tmp_path, monkeypatch):
    if tools.blender() is None:
        pytest.skip("no Blender on this machine")
    monkeypatch.setenv("TMAPS_TEST_MODE", "1")
    monkeypatch.setenv("TMAPS_DECIMATE_STALL_COLLAPSE", "1")
    monkeypatch.setenv("TMAPS_DECIMATE_FAIL_VOXEL", "1")
    src, dec = tmp_path / "dense.glb", tmp_path / "dec.glb"
    n = dense_glb(src, n_u=120, n_v=60)
    proc = tools.run_blender(prop3d.DECIMATE_SCRIPT, [src, dec, 1500], timeout_s=300)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "path: collapse" in proc.stdout and "WARNING" not in proc.stdout
    parts, _, _ = mesh3d._load_glb_parts(dec)
    assert sum(len(p["idx"]) for p in parts) > 1500 * 2          # nothing was collapsed (the weld drops a few)
    assert n > 1500 * 2


def _quat_matrix(q):
    x, y, z, w = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def parented_blob_glb(path):
    """The dense ellipsoid on a node that is itself under a parent; both carry a translation and a rotation and the
    parent a uniform scale. Returns the world-space (min, max) of the mesh worked out by hand."""
    dense_glb(path, n_u=60, n_v=30, centre=(0.0, 0.0, 0.0))
    parts, _, _ = mesh3d._load_glb_parts(path)
    p = parts[0]
    s2 = float(np.sqrt(0.5))
    child_q, child_t = (0.0, s2, 0.0, s2), (1.0, 2.0, 3.0)          # 90 degrees about y
    parent_q, parent_t, parent_s = (0.0, 0.0, s2, s2), (10.0, 0.0, -5.0), 1.5   # 90 degrees about z
    mesh = Mesh(positions=p["pos"], normals=p["nrm"], uvs=p["uv"], colors=p["col"], indices=p["idx"], material="m")
    write_glb([Node("blob", mesh, translation=child_t, rotation_quat=child_q)], {"m": Material()}, path)
    raw = path.read_bytes()
    jlen = struct.unpack("<I", raw[12:16])[0]
    doc = json.loads(raw[20:20 + jlen])
    tail = raw[20 + jlen:]
    doc["nodes"].append({"name": "parent", "children": [0], "translation": list(parent_t),
                         "rotation": list(parent_q), "scale": [parent_s] * 3})
    doc["scenes"][0]["nodes"] = [len(doc["nodes"]) - 1]
    j = json.dumps(doc).encode()
    j += b" " * (-len(j) % 4)
    body = struct.pack("<II", len(j), 0x4E4F534A) + j + tail
    path.write_bytes(struct.pack("<III", 0x46546C67, 2, 12 + len(body)) + body)
    world = (_quat_matrix(parent_q) @ (_quat_matrix(child_q) @ p["pos"].T.astype(float) + np.array(child_t)[:, None])
             + np.array(parent_t)[:, None] / parent_s) * parent_s
    return world.min(axis=1), world.max(axis=1)


def test_real_blender_voxel_path_keeps_the_world_position_of_a_parented_object(tmp_path, monkeypatch):
    if tools.blender() is None:
        pytest.skip("no Blender on this machine")
    monkeypatch.setenv("TMAPS_TEST_MODE", "1")
    monkeypatch.setenv("TMAPS_DECIMATE_FORCE_VOXEL", "1")
    src, dec = tmp_path / "parented.glb", tmp_path / "dec.glb"
    want_lo, want_hi = parented_blob_glb(src)
    proc = tools.run_blender(prop3d.DECIMATE_SCRIPT, [src, dec, 1500], timeout_s=300)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "path: voxel" in proc.stdout
    lo, hi = bounds(dec)
    np.testing.assert_allclose(lo, want_lo, atol=0.05)
    np.testing.assert_allclose(hi, want_hi, atol=0.05)


def test_real_blender_a_degenerate_mesh_fails_the_voxel_candidates_and_falls_back(tmp_path, monkeypatch):
    if tools.blender() is None:
        pytest.skip("no Blender on this machine")
    monkeypatch.setenv("TMAPS_TEST_MODE", "1")
    monkeypatch.setenv("TMAPS_DECIMATE_FORCE_VOXEL", "1")
    src, dec = tmp_path / "flat.glb", tmp_path / "dec.glb"
    x = np.linspace(0, 2, 40).astype(np.float32)               # every point on one line: all triangles have no area
    pos = np.stack([x, np.zeros_like(x), np.zeros_like(x)], axis=1)
    idx = np.array([[i, i + 1, i + 2] for i in range(len(x) - 2)], np.uint32)
    mesh = Mesh(positions=pos, normals=np.tile(np.array([[0, 1, 0]], np.float32), (len(x), 1)), uvs=None,
                colors=None, indices=idx, material="m")
    write_glb([Node("line", mesh)], {"m": Material()}, src)
    proc = tools.run_blender(prop3d.DECIMATE_SCRIPT, [src, dec, 20], timeout_s=300)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "path: collapse" in proc.stdout and "nan" not in proc.stdout.lower()
    assert proc.stdout.count("voxel 0.") == 2 and "not used" in proc.stdout and "accepted" not in proc.stdout
    assert dec.is_file()


def test_real_blender_failed_and_rejected_voxel_candidates_leave_no_mesh_datablock(tmp_path, monkeypatch):
    if tools.blender() is None:
        pytest.skip("no Blender on this machine")
    monkeypatch.setenv("TMAPS_TEST_MODE", "1")
    monkeypatch.setenv("TMAPS_DECIMATE_FORCE_VOXEL", "1")
    src = tmp_path / "plate.glb"
    plated_blob_glb(src)
    for env, key in (({"TMAPS_DECIMATE_FAIL_VOXEL": "1"}, "failed"), ({"TMAPS_DECIMATE_COVERAGE_P99": "0"}, "rejected"),
                     ({}, "accepted")):
        for k in ("TMAPS_DECIMATE_FAIL_VOXEL", "TMAPS_DECIMATE_COVERAGE_P99"):
            monkeypatch.delenv(k, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        proc = tools.run_blender(prop3d.DECIMATE_SCRIPT, [src, tmp_path / "d.glb", 1500], timeout_s=300)
        assert proc.returncode == 0 and key in proc.stdout, proc.stderr + proc.stdout
        assert "meshes 1" in [l.strip() for l in proc.stdout.splitlines()], (key, proc.stdout[-400:])


def test_real_blender_failure_leaves_no_output(tmp_path):
    if tools.blender() is None:
        pytest.skip("no Blender on this machine")
    bad, dst = tmp_path / "bad.glb", tmp_path / "out.glb"
    bad.write_bytes(b"not a glb")
    proc = tools.run_blender(prop3d.DECIMATE_SCRIPT, [bad, dst, 1000], timeout_s=300)
    assert proc.returncode != 0 and not dst.exists()


# ---- fix round 1: --from-raw, the bounds guard, seed for --image, the licence note after the record ----------

def _no_blender_then_blender(monkeypatch, p3):
    monkeypatch.setattr(tools, "blender", lambda: None)


def test_no_blender_keeps_a_record_and_names_from_raw(tmp_path, p3, monkeypatch, capsys):
    _no_blender_then_blender(monkeypatch, p3)
    assert main("--prompt", "oak chest", "--seed", "5", "--out", tmp_path / "p.glb") == 2
    err = capsys.readouterr().err
    assert "--from-raw p.raw.glb" in err
    rec = json.loads((tmp_path / "p.raw.glb.json").read_text(encoding="utf-8"))
    assert rec["prompt"] == "oak chest" and rec["seed"] == 5
    assert [m["id"] for m in rec["models"]][-1] == "dinov3_vitl"


def test_from_raw_finishes_the_prop_with_no_gpu_work_and_places_it(tmp_path, p3, monkeypatch, capsys):
    lay_path = write_layout(tmp_path)
    out = lay_path.parent / "props" / "chest.glb"
    monkeypatch.setattr(tools, "blender", lambda: None)
    assert main("--prompt", "oak chest", "--seed", "5", "--out", out) == 2
    raw = out.with_name("chest.raw.glb")
    monkeypatch.setattr(tools, "blender", lambda: Path("blender.exe"))
    p3.calls.clear()
    monkeypatch.setattr(engine, "require_art", lambda: (_ for _ in ()).throw(SystemExit(2)))   # art is not needed
    capsys.readouterr()
    assert main("--from-raw", raw, "--cells", "2x1", "--place", lay_path, "--at", "2,1", "--kind", "chest",
                "--out", out) == 0
    assert p3.calls == [] and p3.blender_calls[0][0] == "decimate.py"
    rec = json.loads(out.with_name("chest.glb.json").read_text(encoding="utf-8"))
    assert rec["prompt"] == "oak chest" and rec["seed"] == 5
    assert [m["id"] for m in rec["models"]] == ["sdxl_base", "birefnet", "trellis2", "dinov3_vitl"]
    lo, hi = bounds(out)
    assert hi[0] - lo[0] == pytest.approx(3.048, abs=1e-3)
    lay = layout.load(lay_path)
    (pr,) = lay.levels[0]["props"]
    assert pr["asset"] == "props/chest.glb" and pr["models"][-1]["commercial_output"] == "restricted"
    assert "export the scene again" in capsys.readouterr().out


def test_from_raw_without_a_record_notes_it_and_records_the_image3d_models(tmp_path, p3, capsys):
    raw = tmp_path / "x.raw.glb"
    dense_glb(raw)
    assert main("--from-raw", raw, "--out", tmp_path / "x.glb") == 0
    assert "so only image3d's own models" in capsys.readouterr().err
    rec = json.loads((tmp_path / "x.glb.json").read_text(encoding="utf-8"))
    assert [m["id"] for m in rec["models"]] == ["trellis2", "dinov3_vitl"]


def test_from_raw_failure_leaves_the_layout_and_files_unchanged(tmp_path, p3, monkeypatch):
    lay_path = write_layout(tmp_path)
    before = lay_path.read_bytes()
    raw = tmp_path / "x.raw.glb"
    dense_glb(raw)
    monkeypatch.setattr(tools, "run_blender", lambda *a, **k: subprocess.CompletedProcess([], 1, "", "kaboom"))
    assert main("--from-raw", raw, "--place", lay_path, "--at", "1,1", "--out", tmp_path / "x.glb") == 1
    assert lay_path.read_bytes() == before and not (tmp_path / "x.glb").exists()
    assert raw.is_file()


def test_from_raw_exclusive_and_checked(tmp_path, p3, capsys):
    raw = tmp_path / "x.raw.glb"
    dense_glb(raw)
    assert main("--from-raw", raw, "--prompt", "x", "--out", tmp_path / "x.glb") == 1
    assert main("--from-raw", tmp_path / "missing.glb", "--out", tmp_path / "x.glb") == 1
    assert main("--from-raw", raw, "--lora", "L", "--out", tmp_path / "x.glb") == 1
    assert p3.calls == []


def test_from_raw_with_no_blender_exits_2_without_touching_the_raw(tmp_path, p3, monkeypatch):
    raw = tmp_path / "x.raw.glb"
    dense_glb(raw)
    before = raw.read_bytes()
    monkeypatch.setattr(tools, "blender", lambda: None)
    assert main("--from-raw", raw, "--out", tmp_path / "x.glb") == 2
    assert raw.read_bytes() == before and not (tmp_path / "x.glb").exists()


def test_a_decimate_that_shrinks_the_mesh_is_refused(tmp_path, p3, monkeypatch, capsys):
    def squash(script, args, timeout_s=1800):
        dense_glb(args[1], radii=(0.2, 0.1, 0.1))           # a tenth of the size
        return subprocess.CompletedProcess([], 0, "", "")

    monkeypatch.setattr(tools, "run_blender", squash)
    out = tmp_path / "p.glb"
    assert main("--prompt", "x", "--out", out) == 1
    assert "bounds changed" in capsys.readouterr().err
    assert not out.exists() and not out.with_name("p.glb.json").exists()


def _decimate_to(n_u, n_v):
    def fake(script, args, timeout_s=1800):
        dense_glb(args[1], n_u=n_u, n_v=n_v)
        return subprocess.CompletedProcess([], 0, "", "")
    return fake


def test_a_decimate_over_twice_the_budget_fails_and_keeps_the_raw_glb(tmp_path, p3, monkeypatch, capsys):
    monkeypatch.setattr(tools, "run_blender", _decimate_to(30, 20))          # 1,200 faces, budget 500
    assert main("--prompt", "x", "--faces", "500", "--out", tmp_path / "p.glb") == 1
    err = capsys.readouterr().err
    assert "twice --faces 500" in err and "--faces" in err and "--from-raw p.raw.glb" in err
    _only_raw(tmp_path, p3)


def test_a_decimate_between_1_25_and_2_times_the_budget_warns_and_is_accepted(tmp_path, p3, monkeypatch, capsys):
    monkeypatch.setattr(tools, "run_blender", _decimate_to(20, 20))          # 800 faces, budget 500
    out = tmp_path / "p.glb"
    assert main("--prompt", "x", "--faces", "500", "--out", out) == 0
    assert "warning" in capsys.readouterr().err and out.is_file()


def test_a_decimate_within_1_25_times_the_budget_is_silent(tmp_path, p3, monkeypatch, capsys):
    monkeypatch.setattr(tools, "run_blender", _decimate_to(17, 18))          # 612 faces, budget 500
    assert main("--prompt", "x", "--faces", "500", "--out", tmp_path / "p.glb") == 0
    assert "warning" not in capsys.readouterr().err


def test_the_bounds_guard_lets_a_normal_decimate_through():
    # same shape, different face count: sorted extents are equal
    import tempfile as _t
    d = Path(_t.mkdtemp())
    a, b = d / "a.glb", d / "b.glb"
    dense_glb(a, n_u=24, n_v=12)
    dense_glb(b, n_u=12, n_v=6)
    prop3d.check_decimated_bounds(a, b)                      # no exception
    shutil.rmtree(d, ignore_errors=True)


def test_an_image_prop_records_and_prints_no_seed(tmp_path, p3, capsys):
    img = tmp_path / "chest.png"
    Image.new("RGBA", (16, 16), (200, 10, 10, 255)).save(img)
    out = tmp_path / "p.glb"
    assert main("--image", img, "--seed", "9", "--out", out) == 0
    assert "seed" not in capsys.readouterr().out
    rec = json.loads(out.with_name("p.glb.json").read_text(encoding="utf-8"))
    assert "seed" not in rec and rec["image"] == "chest.png"


def test_the_licence_note_is_printed_before_the_work_and_on_failure_too(tmp_path, p3, monkeypatch, capsys):
    out = tmp_path / "p.glb"
    assert main("--prompt", "x", "--out", out) == 0
    text = capsys.readouterr().out
    assert text.index("DINOv3") < text.index("output ")
    assert text.count("DINOv3") == 1
    monkeypatch.setattr(tools, "run_blender", lambda *a, **k: subprocess.CompletedProcess([], 1, "", "kaboom"))
    assert main("--prompt", "x", "--out", tmp_path / "q.glb") == 1
    assert "DINOv3" in capsys.readouterr().out


def test_real_blender_bad_faces_exits_nonzero_with_a_message(tmp_path):
    if tools.blender() is None:
        pytest.skip("no Blender on this machine")
    src, dst = tmp_path / "a.glb", tmp_path / "o.glb"
    dense_glb(src)
    for bad in ("many", "2"):
        proc = tools.run_blender(prop3d.DECIMATE_SCRIPT, [src, dst, bad], timeout_s=300)
        assert proc.returncode != 0 and not dst.exists()
        assert "FACES" in proc.stderr + proc.stdout


def test_the_generic_package_does_not_nest_props_twice(tmp_path, p3):
    lay_path = write_layout(tmp_path)
    Image.new("RGB", (6 * 70, 4 * 70), (90, 90, 90)).save(lay_path.parent / "map.png")
    lay = layout.load(lay_path)
    lay.data["art"] = {"map": "map.png"}
    layout.save(lay, lay_path)
    assert main("--prompt", "chest", "--place", lay_path, "--at", "1,1", "--out", lay_path.parent / "props" / "c.glb") == 0
    out = tmp_path / "exp"
    assert tabletop.main(["export", str(lay_path), "--to", "generic", "--out", str(out)]) == 0
    pkg = next(out.rglob("manifest.json")).parent
    assert (pkg / "props" / "c.glb").is_file() and not (pkg / "props" / "props").exists()
    placed = json.loads((pkg / "layout.json").read_text(encoding="utf-8"))["levels"][0]["props"][0]["asset"]
    assert placed == "props/c.glb"

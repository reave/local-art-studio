"""Using LoRAs: the registry, --lora on the image commands, batch `loras`, and the licence gate.
No GPU and no ComfyUI: every call that would reach ComfyUI is replaced."""
import argparse
import json
from pathlib import Path

import pytest
from PIL import Image

import comfy
import lart_profile
from lart_art import batch, graphs
from lart_art.lora import registry

ROOT = Path(__file__).resolve().parents[2]
CAT = json.loads((ROOT / "skills" / "local-ai-art" / "assets" / "models.json").read_text(encoding="utf-8-sig"))


def code(e):
    """The exit status of a SystemExit (sys.exit("message") exits 1)."""
    return 1 if isinstance(e.value.code, str) else e.value.code


@pytest.fixture
def models(tmp_path, monkeypatch):
    d = tmp_path / "models"
    d.mkdir()
    monkeypatch.setattr(comfy, "MODELS", str(d))
    registry.use(d)
    return d


def add(models, name, base="sdxl_base", triggers=("zk_hero",), strength=0.85, commercial="yes", licence=None):
    """A registered LoRA, written the way training will write it (no catalogue lookups of its own)."""
    (models / "loras" / name).mkdir(parents=True, exist_ok=True)
    (models / "loras" / name / f"{name}.safetensors").write_bytes(b"x")
    lo = registry.Lora(name=name, base=base, triggers=list(triggers), strength=strength, commercial_output=commercial,
                       licence=licence or base, source="trained")
    registry.save(lo, models)
    return registry.load(name, models)


# ------------------------------------------------------------ registry
def test_register_copies_the_file_and_writes_lora_json(models, tmp_path):
    src = tmp_path / "dl" / "cool.safetensors"
    src.parent.mkdir()
    src.write_bytes(b"weights")
    lo = registry.register(str(src), "cool", "openrail++", "yes", "https://example.com/cool", "sdxl_base",
                           triggers=["cool style"])
    assert (models / "loras" / "cool" / "cool.safetensors").read_bytes() == b"weights"
    data = json.loads((models / "loras" / "cool" / "lora.json").read_text(encoding="utf-8"))
    assert data["name"] == "cool" and data["base"] == "sdxl_base" and data["licence"] == "openrail++"
    assert data["source"] == "https://example.com/cool" and data["triggers"] == ["cool style"]
    assert data["strength"] == 0.85 and data["kind"] == "style" and data["created"]
    assert lo.file == "cool\\cool.safetensors"
    assert registry.load("cool").commercial_output == "yes"
    assert [x.name for x in registry.all()] == ["cool"]


def test_commercial_output_is_derived_from_the_base(models, tmp_path):
    src = tmp_path / "a.safetensors"
    src.write_bytes(b"x")
    # the file's licence says yes, but NoobAI's own licence only gives restricted: never more than the base
    assert registry.register(str(src), "on_noob", "FAIPL", "yes", "https://e/x", "noobai").commercial_output == "restricted"
    assert registry.register(str(src), "on_sdxl", "openrail++", "yes", "https://e/x", "sdxl_base").commercial_output == "yes"
    # a stricter declaration wins over a permissive base
    assert registry.register(str(src), "no_use", "own", "no", "https://e/x", "sdxl_base").commercial_output == "no"
    assert registry.register(str(src), "restr", "own", "restricted", "https://e/x", "sdxl_base").commercial_output == "restricted"
    # a hand edit cannot raise it either: load derives again
    meta = models / "loras" / "on_noob" / "lora.json"
    data = json.loads(meta.read_text(encoding="utf-8"))
    data["commercial_output"] = "yes"
    meta.write_text(json.dumps(data), encoding="utf-8")
    assert registry.load("on_noob").commercial_output == "restricted"


def test_register_refuses_bad_input(models, tmp_path):
    src = tmp_path / "a.safetensors"
    src.write_bytes(b"x")
    args = (str(src), "ok", "own", "yes", "https://e/x", "sdxl_base")
    with pytest.raises(registry.LoraError, match="--commercial"):
        registry.register(str(src), "ok", "own", "maybe", "https://e/x", "sdxl_base")
    with pytest.raises(registry.LoraError, match="not a usable LoRA name"):
        registry.register(str(src), "a/b", "own", "yes", "https://e/x", "sdxl_base")
    with pytest.raises(registry.LoraError, match="not found"):
        registry.register(str(tmp_path / "gone.safetensors"), "ok", "own", "yes", "https://e/x", "sdxl_base")
    (tmp_path / "w.ckpt").write_bytes(b"x")
    with pytest.raises(registry.LoraError, match="safetensors"):
        registry.register(str(tmp_path / "w.ckpt"), "ok", "own", "yes", "https://e/x", "sdxl_base")
    with pytest.raises(registry.LoraError, match="--source"):
        registry.register(str(src), "ok", "own", "yes", "", "sdxl_base")
    registry.register(*args)
    with pytest.raises(registry.LoraError, match="already registered"):
        registry.register(*args)


def test_register_refuses_a_base_that_is_not_sdxl(models, tmp_path):
    src = tmp_path / "a.safetensors"
    src.write_bytes(b"x")
    flux = json.loads(json.dumps(CAT))
    next(m for m in flux["models"] if m["id"] == "sdxl_base")["family"] = "flux"
    with pytest.raises(registry.LoraError, match="SDXL"):
        registry.register(str(src), "f", "own", "yes", "https://e/x", "sdxl_base", catalogue=flux)
    with pytest.raises(registry.LoraError, match="not a catalogue checkpoint"):
        registry.register(str(src), "g", "own", "yes", "https://e/x", "cn_depth")
    assert not (models / "loras" / "f").exists() and not (models / "loras" / "g").exists()


def test_load_raises_lora_error_for_bad_json_and_missing_fields(models):
    d = models / "loras" / "bad"
    d.mkdir(parents=True)
    (d / "lora.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(registry.LoraError, match="cannot read"):
        registry.load("bad")
    (d / "lora.json").write_text(json.dumps({"name": "bad"}), encoding="utf-8")  # no base
    with pytest.raises(registry.LoraError, match="malformed"):
        registry.load("bad")
    (d / "lora.json").write_text("[1]", encoding="utf-8")
    with pytest.raises(registry.LoraError, match="not a JSON object"):
        registry.load("bad")


def test_for_file_maps_registered_files_only(models):
    add(models, "hero")
    for rel in ("hero\\hero.safetensors", "hero/hero.safetensors"):
        assert registry.for_file(rel).name == "hero"
    assert registry.for_file("hero\\other.safetensors") is None
    assert registry.for_file("stranger\\stranger.safetensors") is None
    assert registry.for_file("wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors") is None  # a catalogue LoRA
    with pytest.raises(registry.LoraError, match="unknown LoRA"):
        registry.load("nobody")


def test_parse_spec_and_triggers():
    assert registry.parse_spec("hero") == ("hero", None)
    assert registry.parse_spec("hero:0.6") == ("hero", 0.6)
    with pytest.raises(registry.LoraError):
        registry.parse_spec("hero:strong")
    a = registry.Lora(name="a", base="sdxl_base", triggers=["zk_a", "shared"])
    b = registry.Lora(name="b", base="sdxl_base", triggers=["shared", "zk_b"])
    assert registry.apply_triggers("a castle", [a, b]) == "zk_a, shared, zk_b, a castle"
    assert registry.apply_triggers("a castle", [a, b], no_trigger=True) == "a castle"
    assert registry.apply_triggers("a castle", [registry.Lora(name="c", base="sdxl_base")]) == "a castle"


# ------------------------------------------------------------ the image commands
@pytest.fixture
def cli(models, monkeypatch):
    monkeypatch.setattr(comfy, "CONFIG", {"licenses_accepted": {"noobai": "test"}})
    monkeypatch.setattr(comfy, "require_up", lambda: None)
    submitted, staged = [], []
    monkeypatch.setattr(comfy, "submit", lambda wf, out, label: submitted.append(wf) or [])
    monkeypatch.setattr(comfy, "stage_input", lambda p: staged.append(p) or f"claude/staged_{Path(p).name}")
    return submitted, staged


def ns(**kw):
    d = dict(prompt="a castle", raw=False, negative=None, size="1024x1024", count=1, seed=5, steps=None, cfg=None,
             out="out", name="", model="sdxl_base", control=None, mask=None, hires=0.0, hires_denoise=0.4,
             image=None, denoise=0.5, init2=None, blend=0.5, lora=None, no_trigger=False)
    d.update(kw)
    return argparse.Namespace(**d)


def loaders(wf):
    return graphs.node_ids(wf, "LoraLoader")


def test_txt2img_lora_builds_the_chain_and_prepends_triggers(cli, models):
    submitted, _ = cli
    add(models, "hero", triggers=["zk_hero", "red scarf"], strength=0.7)
    add(models, "painty", triggers=[], strength=0.5)
    comfy.cmd_txt2img(ns(lora=["hero", "painty:0.3"]))
    wf = submitted[0]
    first, second = loaders(wf)
    assert wf[first]["inputs"]["lora_name"] == "hero\\hero.safetensors"
    assert (wf[first]["inputs"]["strength_model"], wf[first]["inputs"]["strength_clip"]) == (0.7, 0.7)  # its registered strength
    assert wf[second]["inputs"]["lora_name"] == "painty\\painty.safetensors"
    assert wf[second]["inputs"]["strength_model"] == 0.3  # NAME:STRENGTH wins
    assert wf[second]["inputs"]["model"] == [first, 0]
    assert wf["2"]["inputs"]["text"] == "zk_hero, red scarf, a castle"
    assert wf["6"]["inputs"]["model"] == [second, 0] and wf["2"]["inputs"]["clip"] == [second, 1]


def test_no_trigger_skips_the_trigger_words(cli, models):
    submitted, _ = cli
    add(models, "hero")
    comfy.cmd_txt2img(ns(lora=["hero"], no_trigger=True))
    assert submitted[0]["2"]["inputs"]["text"] == "a castle"
    assert loaders(submitted[0])


def test_noobai_lora_keeps_the_quality_tags_after_the_triggers(cli, models):
    submitted, _ = cli
    add(models, "nlora", base="noobai", triggers=["zk_n"])
    comfy.cmd_txt2img(ns(model="noobai", lora=["nlora"]))
    assert submitted[0]["2"]["inputs"]["text"] == f"zk_n, {comfy.NOOB_QUALITY}, a castle"


def test_no_lora_flag_leaves_the_graph_as_it_was(cli, models):
    submitted, _ = cli
    add(models, "hero")
    comfy.cmd_txt2img(ns())
    comfy.cmd_txt2img(ns(lora=None))
    comfy.cmd_txt2img(ns(lora=[]))
    assert submitted[0] == submitted[1] == submitted[2]
    assert not loaders(submitted[0])


def test_lora_switches_the_default_noobai_path_to_the_builder(cli, models):
    submitted, _ = cli
    add(models, "nlora", base="noobai")
    comfy.cmd_txt2img(ns(model="noobai", lora=["nlora"]))
    assert loaders(submitted[0])  # the bundled workflow file has no LoRA nodes


def test_img2img_takes_loras(cli, models, tmp_path, monkeypatch):
    submitted, _ = cli
    monkeypatch.setattr(comfy, "image_size", lambda p: (512, 512))
    add(models, "hero")
    img = tmp_path / "a.png"
    img.write_bytes(b"x")
    comfy.cmd_img2img(ns(image=str(img), lora=["hero"]))
    assert len(loaders(submitted[0])) == 1 and submitted[0]["2"]["inputs"]["text"].startswith("zk_hero, ")


def test_unknown_lora_exits_1_before_anything_is_staged(cli, models, tmp_path):
    submitted, staged = cli
    with pytest.raises(SystemExit) as e:
        comfy.cmd_txt2img(ns(lora=["nobody"]))
    assert code(e) == 1 and "unknown LoRA 'nobody'" in str(e.value.code)
    assert not submitted and not staged


def test_a_lora_on_a_non_sdxl_base_exits_1(cli, models):
    submitted, _ = cli
    add(models, "odd", base="wan_high")  # a catalogue model, but not an SDXL checkpoint
    with pytest.raises(SystemExit) as e:
        comfy.cmd_txt2img(ns(lora=["odd"]))
    assert code(e) == 1 and "SDXL" in str(e.value.code)
    assert not submitted


def test_a_bad_strength_exits_1(cli, models):
    add(models, "hero")
    with pytest.raises(SystemExit) as e:
        comfy.cmd_txt2img(ns(lora=["hero:strong"]))
    assert code(e) == 1


def test_base_mismatch_warns_and_still_runs(cli, models, capsys):
    submitted, _ = cli
    add(models, "nlora", base="noobai")
    comfy.cmd_txt2img(ns(model="sdxl_base", lora=["nlora"]))  # NoobAI is restricted: accepted in the cli fixture
    assert submitted
    err = capsys.readouterr().err
    assert "warning: LoRA nlora was trained on noobai; with sdxl_base identity is weaker" in err
    add(models, "slora", base="sdxl_base")
    comfy.cmd_txt2img(ns(model="noobai", lora=["slora"]))
    assert "LoRA slora was trained on sdxl_base; with noobai identity is weaker" in capsys.readouterr().err
    comfy.cmd_txt2img(ns(model="sdxl_base", lora=["slora"]))
    assert "warning" not in capsys.readouterr().err


def test_restricted_base_lora_needs_the_base_licence_before_staging(cli, models, tmp_path):
    submitted, staged = cli
    comfy.CONFIG["licenses_accepted"] = {}
    add(models, "nlora", base="noobai", commercial="restricted")
    g = tmp_path / "g.png"
    g.write_bytes(b"x")
    with pytest.raises(SystemExit) as e:  # the checkpoint (sdxl_base) is fine: only the LoRA's base needs the user's OK
        comfy.cmd_txt2img(ns(model="sdxl_base", lora=["nlora"], control=[f"cn_depth={g}"]))
    assert e.value.code == 5 and not submitted and not staged
    comfy.CONFIG["licenses_accepted"] = {"noobai": "2026-11-28"}
    comfy.cmd_txt2img(ns(model="sdxl_base", lora=["nlora"]))
    assert len(submitted) == 1


def test_repaint_prepare_takes_loras(cli, models, tmp_path, capsys):
    """repaint and repaint-sprite share _repaint_prepare: an unknown LoRA stops them before any work."""
    img = tmp_path / "in.png"
    Image.new("RGB", (40, 40)).save(img)
    a = argparse.Namespace(image=str(img), prompt="p", model=None, scale=1.0, denoise=0.38, tile=64, overlap=16,
                           keep=None, keep_text=False, tone=None, control_tile=False, seed=1, out=str(tmp_path / "o.png"),
                           negative=None, raw=False, steps=None, cfg=None, lora=["nobody"], no_trigger=False)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_repaint(a)
    assert code(e) == 1 and "unknown LoRA" in str(e.value.code)
    add(models, "hero")
    a.lora = ["hero:0.6"]
    manifest, controls, tone, boxes = comfy._repaint_prepare(a, "repaint")
    assert [(lo["name"], lo["strength"]) for lo in a.loras] == [("hero", 0.6)]


def test_repaint_job_builds_the_lora_graph(cli, models, tmp_path):
    submitted, _ = cli
    import numpy as np
    add(models, "hero")
    a = ns(lora=["hero"], model="sdxl_base", prompt="paint it", made_with=set())
    comfy._prepare_loras(a, CAT, "sdxl_base")
    (tmp_path / "w").mkdir()
    with pytest.raises(SystemExit, match="no image"):  # the fake submit returns nothing: the graph is what we look at
        comfy._repaint_job(a, CAT, "sdxl_base", np.zeros((16, 16, 3), np.uint8), (16, 16), 0.4, [], "t", str(tmp_path / "w"))
    wf = submitted[0]
    assert len(loaders(wf)) == 1 and wf["2"]["inputs"]["text"] == "zk_hero, paint it"


# ------------------------------------------------------------ run workflows
def lora_wf(file):
    return {"1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "sd_xl_base_1.0.safetensors"}},
            "2": {"class_type": "LoraLoader", "inputs": {"model": ["1", 0], "clip": ["1", 1], "lora_name": file,
                                                          "strength_model": 1.0, "strength_clip": 1.0}}}


def test_run_workflow_with_an_unregistered_lora_exits_5(models, capsys):
    with pytest.raises(SystemExit) as e:
        comfy.check_workflow_licenses(lora_wf("some_download.safetensors"), {"licenses_accepted": {}}, CAT)
    assert e.value.code == 5
    err = capsys.readouterr().err
    assert "some_download.safetensors" in err and "comfy lora register" in err
    add(models, "stray")  # a folder in the registry but another file name
    with pytest.raises(SystemExit) as e:
        comfy.check_workflow_licenses(lora_wf("stray\\other.safetensors"), {"licenses_accepted": {}}, CAT)
    assert e.value.code == 5


def test_run_workflow_with_a_registered_lora_passes_unless_its_base_needs_acceptance(models, capsys):
    add(models, "hero")
    comfy.check_workflow_licenses(lora_wf("hero\\hero.safetensors"), {"licenses_accepted": {}}, CAT)
    add(models, "nlora", base="noobai", commercial="restricted")
    with pytest.raises(SystemExit) as e:
        comfy.check_workflow_licenses(lora_wf("nlora\\nlora.safetensors"), {"licenses_accepted": {}}, CAT)
    assert e.value.code == 5 and "comfy license accept noobai" in capsys.readouterr().err
    comfy.check_workflow_licenses(lora_wf("nlora\\nlora.safetensors"), {"licenses_accepted": {"noobai": "x"}}, CAT)


def test_catalogue_wan_loras_still_map_by_file_name(models):
    wf = {"1": {"class_type": "LoraLoaderModelOnly",
                "inputs": {"lora_name": "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors"}}}
    assert comfy.models_in_workflow(wf, CAT) == ["lora_high"]
    comfy.check_workflow_licenses(wf, {"licenses_accepted": {}}, CAT)  # catalogue entry, commercial yes: no registry lookup


# ------------------------------------------------------------ batch
class Rig:
    def __init__(self, tmp_path, accepted=None):
        self.tmp, self.graphs = tmp_path, []
        self.cfg = {"licenses_accepted": dict(accepted or {})}

    def submit(self, wf, out_dir, label, front=False):
        self.graphs.append(wf)
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        dst = Path(out_dir) / f"{label}_out.png"
        Image.new("RGB", (64, 64)).save(dst)
        return [str(dst)]

    def run(self, jobs, **kw):
        return batch.run(jobs, str(self.tmp / "out"), str(self.tmp / "m.json"), submit=self.submit,
                         stage_input=lambda p: p, catalogue=CAT,
                         check_license=lambda mid: comfy.require_license(mid, self.cfg, CAT),
                         check_workflow=lambda wf: comfy.check_workflow_licenses(wf, self.cfg, CAT), **kw)


def bjob(**kw):
    d = {"id": "a", "prompt": "a castle", "size": [64, 64], "model": "sdxl_base", "hires": 0}
    d.update(kw)
    return d


def test_batch_job_loras_build_the_chain_and_record_it(models, tmp_path):
    add(models, "hero", triggers=["zk_hero"], strength=0.7)
    add(models, "painty", triggers=["zk_paint"])
    rig = Rig(tmp_path)
    jobs = [bjob(loras=[{"name": "hero"}, {"name": "painty", "strength": 0.4}]),
            bjob(id="b", loras=[{"name": "hero"}], no_trigger=True), bjob(id="c")]
    res = rig.run(jobs)
    assert res["done"] == ["a", "b", "c"]
    a, b, c = rig.graphs
    first, second = loaders(a)
    assert a[first]["inputs"]["strength_model"] == 0.7 and a[second]["inputs"]["strength_model"] == 0.4
    assert a["2"]["inputs"]["text"] == "zk_hero, zk_paint, a castle"
    assert b["2"]["inputs"]["text"] == "a castle" and not loaders(c)
    entries = {e["id"]: e for e in json.loads((tmp_path / "m.json").read_text(encoding="utf-8"))["assets"]}
    assert entries["a"]["loras"] == [{"name": "hero", "strength": 0.7}, {"name": "painty", "strength": 0.4}]
    assert "loras" not in entries["c"]


def test_batch_commercial_job_refuses_a_restricted_lora_before_any_work(models, tmp_path, capsys):
    add(models, "nlora", base="noobai", commercial="restricted")
    rig = Rig(tmp_path, accepted={"noobai": "x"})  # even with NoobAI accepted: restricted output is not commercial
    with pytest.raises(SystemExit) as e:
        rig.run([bjob(id="ok"), bjob(id="bad", commercial=True, loras=[{"name": "nlora"}])])
    assert e.value.code == 5 and not rig.graphs
    err = capsys.readouterr().err
    assert "nlora" in err and "noobai" in err and "commercial" in err
    assert not (tmp_path / "out").exists()
    rig.run([bjob(id="fine", loras=[{"name": "nlora"}])])  # not marked commercial: allowed
    assert len(rig.graphs) == 1


def test_batch_tabletop_use_is_commercial_unless_it_says_otherwise(models, tmp_path, capsys):
    add(models, "nlora", base="noobai", commercial="restricted")
    rig = Rig(tmp_path, accepted={"noobai": "x"})
    with pytest.raises(SystemExit) as e:
        rig.run([bjob(use="tabletop-token", loras=[{"name": "nlora"}])])
    assert e.value.code == 5 and not rig.graphs and "nlora" in capsys.readouterr().err
    assert rig.run([bjob(use="tabletop-token", commercial=False, loras=[{"name": "nlora"}])])["done"] == ["a"]
    with pytest.raises(SystemExit) as e2:  # null is "not given": the tabletop default applies
        rig.run([bjob(id="n", use="tabletop-token", commercial=None, loras=[{"name": "nlora"}])])
    assert e2.value.code == 5
    assert rig.run([bjob(id="b", use="anime", loras=[{"name": "nlora"}])])["done"] == ["b"]
    assert rig.run([bjob(id="c", loras=[{"name": "nlora"}])])["done"] == ["c"]  # no use, no commercial key
    with pytest.raises(SystemExit):  # explicit true still wins on a non-tabletop use
        rig.run([bjob(id="d", use="anime", commercial=True, loras=[{"name": "nlora"}])])


def test_lora_list_shows_an_unreadable_entry(tmp_path, monkeypatch, capsys):
    md = _profile(tmp_path, monkeypatch)
    (md / "loras" / "broken").mkdir(parents=True)
    (md / "loras" / "broken" / "lora.json").write_text("{not json", encoding="utf-8")
    comfy.main(["lora", "list"])
    out = capsys.readouterr().out
    assert "broken" in out and "UNREADABLE" in out


def test_batch_commercial_job_allows_a_yes_lora(models, tmp_path):
    add(models, "hero")
    rig = Rig(tmp_path)
    assert rig.run([bjob(commercial=True, loras=[{"name": "hero"}])])["done"] == ["a"]


def test_batch_restricted_base_lora_needs_the_base_licence(models, tmp_path):
    add(models, "nlora", base="noobai", commercial="restricted")
    rig = Rig(tmp_path)
    with pytest.raises(SystemExit) as e:
        rig.run([bjob(loras=[{"name": "nlora"}])])
    assert e.value.code == 5 and not rig.graphs


def test_batch_validates_lora_fields(models, tmp_path):
    f = tmp_path / "jobs.json"
    for bad, msg in (({"loras": "hero"}, "loras"), ({"loras": [{"strength": 0.5}]}, "name"),
                     ({"loras": [{"name": "hero", "strength": "x"}]}, "strength"), ({"no_trigger": "yes"}, "no_trigger"),
                     ({"commercial": "yes"}, "commercial")):
        f.write_text(json.dumps([bjob(**bad)]), encoding="utf-8")
        with pytest.raises(ValueError, match=msg):
            batch.load_jobs(str(f))


def test_batch_unknown_and_non_sdxl_loras_are_clear_errors(models, tmp_path):
    rig = Rig(tmp_path)
    with pytest.raises(ValueError, match="unknown LoRA 'nobody'"):
        rig.run([bjob(loras=[{"name": "nobody"}])])
    add(models, "odd", base="wan_high")
    with pytest.raises(ValueError, match="SDXL"):
        rig.run([bjob(loras=[{"name": "odd"}])])
    assert not rig.graphs


def test_batch_base_mismatch_warns(models, tmp_path, capsys):
    add(models, "nlora", base="noobai", commercial="restricted")
    Rig(tmp_path, accepted={"noobai": "x"}).run([bjob(loras=[{"name": "nlora"}])])
    assert "warning: LoRA nlora was trained on noobai; with sdxl_base identity is weaker" in capsys.readouterr().err


# ------------------------------------------------------------ lora list / register
def _profile(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(tmp_path / "home"))
    lart_profile.save("local-ai-art", {"stack_dir": str(tmp_path / "stack"), "platform": "windows"})
    return tmp_path / "stack" / "models"


def test_lora_register_then_list(tmp_path, monkeypatch, capsys):
    md = _profile(tmp_path, monkeypatch)
    src = tmp_path / "dl.safetensors"
    src.write_bytes(b"w")
    comfy.main(["lora", "register", str(src), "--name", "cool", "--base", "noobai", "--licence", "FAIPL",
                "--commercial", "yes", "--source", "https://example.com/cool", "--trigger", "cool style",
                "--strength", "0.6"])
    out = capsys.readouterr().out
    assert "cool" in out and (md / "loras" / "cool" / "cool.safetensors").is_file()
    comfy.main(["lora", "list"])
    line = next(ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("cool"))
    for part in ("style", "noobai", "cool style", "0.6", "restricted"):  # kind, base, triggers, strength, commercial_output
        assert part in line


def test_lora_list_with_none_registered(tmp_path, monkeypatch, capsys):
    _profile(tmp_path, monkeypatch)
    comfy.main(["lora", "list"])
    assert "no LoRAs registered" in capsys.readouterr().out


def test_lora_register_errors_exit_1(tmp_path, monkeypatch):
    _profile(tmp_path, monkeypatch)
    with pytest.raises(SystemExit) as e:
        comfy.main(["lora", "register", str(tmp_path / "gone.safetensors"), "--name", "x", "--base", "sdxl_base",
                    "--licence", "own", "--commercial", "yes", "--source", "https://e/x"])
    assert code(e) == 1 and "not found" in str(e.value.code)


@pytest.mark.parametrize("argv", [
    ["txt2img", "--prompt", "x"],
    ["img2img", "--prompt", "x", "--image", "a.png"],
    ["repaint", "--prompt", "x", "--image", "a.png"],
    ["repaint-sprite", "--prompt", "x", "--image", "a.png"],
])
def test_the_image_commands_take_lora_flags(argv, tmp_path, monkeypatch):
    """--lora (repeatable) and --no-trigger parse on all four commands; the unknown name is what stops them (exit 1)."""
    _profile(tmp_path, monkeypatch)
    with pytest.raises(SystemExit) as e:
        comfy.main(argv + ["--lora", "nobody", "--lora", "other:0.5", "--no-trigger"])
    assert code(e) == 1 and "unknown LoRA 'nobody'" in str(e.value.code)


# ------------------------------------------------------------ --commercial on the single commands
class _Parsed(Exception):
    pass


def _real_parser(monkeypatch):
    """The argparse parser comfy.main builds, caught just before it parses."""
    def grab(self, *a, **kw):
        raise _Parsed(self)
    monkeypatch.setattr(comfy, "init", lambda: None)
    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", grab)
    with pytest.raises(_Parsed) as e:
        comfy.main([])
    monkeypatch.undo()
    return e.value.args[0]


def _lora_commands(parser):
    subs = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction)).choices
    return {n: p for n, p in subs.items() if any("--lora" in a.option_strings for a in p._actions)}


def test_every_command_with_lora_takes_commercial_defaulting_off(monkeypatch):
    cmds = _lora_commands(_real_parser(monkeypatch))
    assert set(cmds) == {"txt2img", "img2img", "repaint", "repaint-sprite"}  # a new --lora command must be listed here
    for name, p in cmds.items():
        assert any("--commercial" in a.option_strings for a in p._actions), name
        assert p.get_default("commercial") is False, name


@pytest.fixture
def single(cli, models, tmp_path, monkeypatch):
    submitted, _ = cli
    monkeypatch.setattr(comfy, "init", lambda: None)
    Image.new("RGBA", (16, 16), (200, 50, 50, 255)).save(tmp_path / "in.png")
    add(models, "nlora", base="noobai", commercial="restricted")
    add(models, "slora", base="sdxl_base", commercial="yes")
    argv = {"txt2img": ["txt2img", "--prompt", "a castle"],
            "img2img": ["img2img", "--prompt", "a castle", "--image", str(tmp_path / "in.png")],
            "repaint": ["repaint", "--prompt", "a castle", "--image", str(tmp_path / "in.png"), "--scale", "1",
                        "--tile", "64", "--overlap", "16", "--out", str(tmp_path / "r.png")],
            "repaint-sprite": ["repaint-sprite", "--prompt", "a castle", "--image", str(tmp_path / "in.png"),
                               "--out", str(tmp_path / "s.png")]}
    return submitted, argv


@pytest.mark.parametrize("cmd", ["txt2img", "img2img", "repaint", "repaint-sprite"])
def test_commercial_with_a_restricted_lora_exits_5_before_any_submit(single, cmd, capsys):
    submitted, argv = single
    with pytest.raises(SystemExit) as e:
        comfy.main(argv[cmd] + ["--lora", "nlora", "--commercial"])
    assert e.value.code == 5 and not submitted
    err = capsys.readouterr().err
    assert "--commercial is set, but LoRA nlora (trained on noobai) has commercial_output restricted" in err
    assert f"{cmd} stopped before anything was staged or submitted" in err


@pytest.mark.parametrize("cmd", ["txt2img", "img2img", "repaint", "repaint-sprite"])
def test_without_commercial_the_same_lora_runs(single, cmd, capsys):
    submitted, argv = single
    try:
        comfy.main(argv[cmd] + ["--lora", "nlora"])  # non-commercial is the default, as in batch
    except SystemExit as e:  # the fake submit returns no image, which the repaint commands report after submitting
        assert e.code != 5
    assert submitted
    assert "stopped before anything" not in capsys.readouterr().err


@pytest.mark.parametrize("cmd", ["txt2img", "img2img", "repaint", "repaint-sprite"])
def test_commercial_with_a_commercial_ok_lora_runs(single, cmd):
    submitted, argv = single
    try:
        comfy.main(argv[cmd] + ["--lora", "slora", "--model", "sdxl_base", "--commercial"])
    except SystemExit as e:
        assert e.code != 5
    assert submitted


def test_a_refused_lora_does_not_print_the_base_mismatch_warning_first(single, capsys):
    submitted, argv = single
    with pytest.raises(SystemExit) as e:
        comfy.main(argv["txt2img"] + ["--model", "sdxl_base", "--lora", "nlora", "--commercial"])  # noobai LoRA on sdxl: mismatch
    assert e.value.code == 5
    assert "identity is weaker" not in capsys.readouterr().err


# ------------------------------------------------------------ the commercial gate on checkpoints
def test_batch_commercial_job_refuses_a_restricted_checkpoint_even_when_accepted(models, tmp_path, capsys):
    rig = Rig(tmp_path, accepted={"noobai": "x"})  # an accepted licence does not make the output commercial
    with pytest.raises(SystemExit) as e:
        rig.run([bjob(id="ok", commercial=True), bjob(id="bad", commercial=True, model="noobai")])
    assert e.value.code == 5 and not rig.graphs
    err = capsys.readouterr().err
    assert "job 'bad' is marked commercial, but model noobai has commercial_output restricted" in err
    assert "job 'ok'" not in err
    assert not (tmp_path / "out").exists()


def test_batch_tabletop_job_refuses_a_restricted_style_default(models, tmp_path):
    rig = Rig(tmp_path, accepted={"noobai": "x"})
    job = bjob(use="tabletop-token")
    del job["model"]
    with pytest.raises(SystemExit) as e:
        rig.run([job], style_defaults={"tabletop-token": "noobai"})
    assert e.value.code == 5 and not rig.graphs
    assert rig.run([dict(job, commercial=False)], style_defaults={"tabletop-token": "noobai"})["done"] == ["a"]


@pytest.mark.parametrize("cmd", ["txt2img", "img2img", "repaint", "repaint-sprite"])
def test_commercial_without_a_lora_refuses_a_restricted_checkpoint(single, cmd, capsys):
    submitted, argv = single  # no --model: NoobAI is the default, and its licence is accepted in this rig
    with pytest.raises(SystemExit) as e:
        comfy.main(argv[cmd] + ["--commercial"])
    assert e.value.code == 5 and not submitted
    err = capsys.readouterr().err
    assert "--commercial is set, but model noobai has commercial_output restricted" in err
    assert f"{cmd} stopped before anything was staged or submitted" in err


@pytest.mark.parametrize("cmd", ["txt2img", "img2img", "repaint", "repaint-sprite"])
def test_commercial_without_a_lora_runs_a_commercial_ok_checkpoint(single, cmd):
    submitted, argv = single
    try:
        comfy.main(argv[cmd] + ["--model", "sdxl_base", "--commercial"])
    except SystemExit as e:  # the fake submit returns no image, which the repaint commands report after submitting
        assert e.code != 5
    assert submitted


# ------------------------------------------------------------ run: LoRAs in custom nodes
def power_wf(entry, ct="Power Lora Loader (rgthree)"):
    return {"1": {"class_type": ct, "inputs": {"model": ["2", 0], "lora_1": entry}}}


@pytest.mark.parametrize("wf", [
    power_wf({"on": True, "lora": "x.safetensors", "strength": 1}),
    {"1": {"class_type": "CR LoRA Stack", "inputs": {"switch_1": "On", "lora_name_1": "x.safetensors"}}},
    {"1": {"class_type": "Efficient Loader", "inputs": {"ckpt_name": "mine.safetensors", "lora_name": "x.safetensors"}}},
    {"1": {"class_type": "MyLoRAApply", "inputs": {"files": [["x.safetensors", 0.8]]}}},
])
def test_an_unregistered_lora_in_a_custom_node_exits_5(models, wf, capsys):
    with pytest.raises(SystemExit) as e:
        comfy.check_workflow_licenses(wf, {"licenses_accepted": {}}, CAT)
    assert e.value.code == 5
    err = capsys.readouterr().err
    assert "x.safetensors is not registered" in err and "mine.safetensors" not in err


def test_a_custom_node_lora_that_is_registered_catalogued_or_off_passes(models):
    add(models, "hero")
    for entry in ({"on": True, "lora": "hero\\hero.safetensors"}, {"on": False, "lora": "x.safetensors"},
                  {"on": True, "lora": "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors"}):
        comfy.check_workflow_licenses(power_wf(entry), {"licenses_accepted": {}}, CAT)


def test_a_custom_lora_node_may_name_the_users_own_checkpoint(models):
    wf = {"1": {"class_type": "Lora Checkpoint Combo", "inputs": {"ckpt_name": "mine.safetensors", "lora": "None"}}}
    comfy.check_workflow_licenses(wf, {"licenses_accepted": {}}, CAT)

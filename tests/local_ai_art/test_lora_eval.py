"""LoRA eval grid and checkpoint pick (Task 7). No GPU, no ComfyUI: the batch's submit is a fake that writes a PNG, and
the DINOv3 embedder is a function. The licence gate, the graph builder, the batch and the review page are the real ones."""
import argparse
import json
import os
import re
import subprocess
import sys
import zlib
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import comfy
from lart_art import batch
from lart_art.lora import dataset, evaluate, registry, train
from test_lora_captions import cfg, ds_dir, seed  # noqa: F401  (fixture and helpers)
from test_lora_registry import CAT, code

STEPS = (500, 1000)
TRAINED = 1800


@pytest.fixture
def rig(cfg, monkeypatch):
    models = Path(cfg["stack_dir"]) / "models"
    models.mkdir(parents=True)
    monkeypatch.setattr(comfy, "MODELS", str(models))
    registry.use(models)
    monkeypatch.setattr(comfy, "gpu_apps", lambda: [])
    monkeypatch.setattr(comfy, "_comfy_queue_busy", lambda: False)
    monkeypatch.setattr(train, "running_processes", lambda: set())
    monkeypatch.setattr(train, "process_identity", lambda pid: (5, "python.exe") if int(pid) == 999 else None)

    class Rig:
        pass

    r = Rig()
    r.cfg, r.models, r.graphs, r.submitted = cfg, models, [], []
    r.out = Path(cfg["stack_dir"]) / "training" / "eval" / "hero"
    return r


def trained(rig, name="hero", base="sdxl_base", kind="character", triggers=("zkhero",), steps=STEPS,
            picked=None, created="2026-11-28T10:00:00"):
    """A trained, unpicked LoRA: <name>.safetensors (the last step) plus a checkpoint per saved step."""
    d = rig.models / "loras" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.safetensors").write_bytes(b"final-weights")
    for n in steps:
        (d / registry.step_file(name, n)).write_bytes(f"step-{n}".encode())
    lo = registry.Lora(name=name, base=base, kind=kind, triggers=list(triggers),
                       commercial_output=registry.derive_commercial("yes", base), licence=base, source="trained",
                       picked_step=picked, trained={"steps": TRAINED, "settings": {}, "minutes": 1.0}, created=created)
    registry.save(lo, rig.models)
    return registry.load(name, rig.models)


def real_batch(rig, accepted=None, count=None):
    """comfy.run_batch_file with a fake ComfyUI: the real licence gate and graph builder, a PNG per job."""
    lic = {"licenses_accepted": dict(accepted or {})}

    def submit(wf, out_dir, label, front=False):
        rig.graphs.append(wf)
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        dst = Path(out_dir) / f"{label}_out.png"
        Image.new("RGB", (64, 64), (len(rig.graphs) * 7 % 255, 20, 20)).save(dst)
        return [str(dst)]

    def run_batch(jobs_path, out, manifest, resume=False, **kw):
        rig.submitted.append(resume)
        return batch.run(batch.load_jobs(jobs_path), out, manifest, resume=resume, submit=submit,
                         stage_input=lambda p: p, catalogue=CAT,
                         check_license=lambda mid: comfy.require_license(mid, lic, CAT),
                         check_workflow=lambda wf: comfy.check_workflow_licenses(wf, lic, CAT))
    return run_batch


def lora_nodes(wf):
    return [n for n in wf.values() if n["class_type"] == "LoraLoader"]


# ------------------------------------------------------------ prompts file
def test_prompts_file_has_six_prompts_per_kind_with_placeholders():
    table = evaluate.load_prompts()
    for kind in ("character", "style", "object", "outfit"):
        entries = table[kind]
        assert len(entries) == 6, kind
        assert len({e["id"] for e in entries}) == 6
        assert all("{trigger}" in e["prompt"] for e in entries), kind
    assert any("{class}" in e["prompt"] for e in table["character"])
    assert any("{class}" in e["prompt"] for e in table["object"])


# ------------------------------------------------------------ the jobs
def test_job_count_is_prompts_times_checkpoints_plus_the_baseline(rig):
    lo = trained(rig)
    jobs, labels = evaluate.build_jobs(lo, ["1girl"], 0.85, rig.models)
    assert labels == ["base", "step500", "step1000", "final"]  # 1800 is not a saved step, so final is a column
    assert len(jobs) == 6 * (3 + 1)
    assert len({j["id"] for j in jobs}) == len(jobs)


def test_a_saved_last_step_is_not_rendered_twice(rig):
    lo = trained(rig, steps=(500, 1000, 1800))
    _, labels = evaluate.build_jobs(lo, [], 0.85, rig.models)
    assert labels == ["base", "step500", "step1000", "step1800"]


def test_every_prompt_has_one_seed_across_the_baseline_and_all_checkpoints(rig):
    lo = trained(rig)
    jobs, labels = evaluate.build_jobs(lo, ["1girl"], 0.85, rig.models)
    ids = [e["id"] for e in evaluate.load_prompts()["character"]]
    seeds, texts = {}, {}
    for j in jobs:
        pid = next(p for p in ids if j["id"].endswith("-" + p))
        seeds.setdefault(pid, set()).add(j["seed"])
        texts.setdefault(pid, set()).add(j["prompt"])
    assert set(seeds) == set(ids)
    assert all(len(v) == 1 for v in seeds.values()) and all(len(v) == 1 for v in texts.values())
    assert len({next(iter(v)) for v in seeds.values()}) == 6  # six prompts, six different seeds
    assert all(len([j for j in jobs if j["id"].endswith("-" + p)]) == len(labels) for p in ids)


def test_baseline_jobs_come_first_have_no_lora_and_the_same_words(rig):
    lo = trained(rig)
    jobs, _ = evaluate.build_jobs(lo, ["1girl"], 0.85, rig.models)
    base = [j for j in jobs if j["code"] == "base"]
    assert jobs[:6] == base and len(base) == 6
    assert all(j["loras"] == [] and "no_trigger" not in j for j in base)
    by_prompt = {}
    for j in jobs:
        by_prompt.setdefault(re.sub(r"^hero-[a-z0-9]+(-s85)?-", "", j["id"]), set()).add(j["prompt"])
    assert all(len(v) == 1 for v in by_prompt.values())
    assert "zkhero, 1girl, front portrait" in base[0]["prompt"]


def test_checkpoint_jobs_name_the_checkpoint_by_alias_at_the_strength_without_a_second_trigger(rig):
    lo = trained(rig)
    jobs, _ = evaluate.build_jobs(lo, [], 0.7, rig.models)
    j = next(j for j in jobs if j["code"] == "step500")
    assert j["loras"] == [{"name": "hero@step500", "strength": 0.7}] and j["no_trigger"] is True
    assert j["model"] == "sdxl_base" and j["batch"] == "grid" and "-s70-" in j["id"]
    assert not re.search(r",\s*,|^\s*,", j["prompt"])  # no class words: no empty comma parts


def test_an_outfit_runs_every_prompt_for_each_subset_trigger(rig):
    lo = trained(rig, kind="outfit", triggers=("zkcoat", "zkarmor"))
    jobs, labels = evaluate.build_jobs(lo, [], 0.85, rig.models)
    assert len(jobs) == 6 * 2 * len(labels)
    prompts = {j["prompt"] for j in jobs if j["code"] == "base"}
    assert sum("zkcoat" in p for p in prompts) == 6 and sum("zkarmor" in p for p in prompts) == 6


def test_kind_sets_the_prompts_and_unknown_kinds_are_refused(rig):
    style = trained(rig, name="paint", kind="style", triggers=("zkpaint",))
    jobs, _ = evaluate.build_jobs(style, [], 0.85, rig.models)
    assert any("landscape" in j["id"] or "mountain lake" in j["prompt"] for j in jobs)
    concept = trained(rig, name="idea", kind="concept", triggers=("zkidea",))
    with pytest.raises(evaluate.EvalError, match="no eval prompts for a concept"):
        evaluate.build_jobs(concept, [], 0.85, rig.models)


def test_no_checkpoints_is_an_error(rig):
    d = rig.models / "loras" / "bare"
    d.mkdir(parents=True)
    registry.save(registry.Lora(name="bare", base="sdxl_base", picked_step=None, trained={"steps": 100}), rig.models)
    with pytest.raises(evaluate.EvalError, match="no saved checkpoints"):
        evaluate.build_jobs(registry.load("bare", rig.models), [], 0.85, rig.models)


# ------------------------------------------------------------ the licence gate sees checkpoints
def test_for_file_recognises_checkpoints_of_a_registered_lora_only(rig):
    trained(rig)
    for fn in ("hero\\hero.safetensors", "hero\\hero-step00000500.safetensors", "hero/hero-step00001000.safetensors",
               "hero\\hero-final.safetensors"):
        assert registry.for_file(fn, rig.models).name == "hero", fn
    for fn in ("hero\\hero-step500.safetensors", "hero\\hero-step00000500.ckpt", "hero\\other.safetensors",
               "other\\hero-step00000500.safetensors", "hero-step00000500.safetensors"):
        assert registry.for_file(fn, rig.models) is None, fn


def test_the_grid_runs_through_the_real_licence_gate(rig, capsys):
    trained(rig)
    r = evaluate.run(rig.cfg, "hero", run_batch=real_batch(rig))
    assert len(r["done"]) == 24 and r["failed"] == []
    files = {n["inputs"]["lora_name"] for wf in rig.graphs for n in lora_nodes(wf)}
    assert files == {"hero\\hero-step00000500.safetensors", "hero\\hero-step00001000.safetensors",
                     "hero\\hero.safetensors"}  # final = the unpicked <name>.safetensors
    assert sum(1 for wf in rig.graphs if not lora_nodes(wf)) == 6  # the baseline: no LoraLoader at all
    assert registry.all(rig.models)[0].picked_step is None  # nothing was registered or changed


def test_a_restricted_base_still_needs_its_licence_for_the_grid(rig, capsys):
    trained(rig, base="noobai")
    with pytest.raises(SystemExit) as e:
        evaluate.run(rig.cfg, "hero", run_batch=real_batch(rig))
    assert code(e) == 5
    assert rig.graphs == []  # refused before anything was submitted
    evaluate.run(rig.cfg, "hero", run_batch=real_batch(rig, accepted={"noobai": "x"}))
    assert rig.graphs


def test_an_unregistered_checkpoint_file_is_still_refused(rig, capsys):
    (rig.models / "loras" / "stray").mkdir(parents=True)
    wf = {"2": {"class_type": "LoraLoader", "inputs": {"lora_name": "stray\\stray-step00000500.safetensors"}}}
    with pytest.raises(SystemExit) as e:
        comfy.check_workflow_licenses(wf, {"licenses_accepted": {}}, CAT)
    assert code(e) == 5


# ------------------------------------------------------------ the review page and resume
def test_the_review_page_groups_by_checkpoint_baseline_first(rig):
    trained(rig)
    r = evaluate.run(rig.cfg, "hero", strength=0.8, run_batch=real_batch(rig))
    html = Path(r["html"]).read_text(encoding="utf-8")
    heads = re.findall(r"<h2>(.*?)</h2>", html)
    assert heads == ["No LoRA (baseline)", "Checkpoint step500", "Checkpoint step1000", "Checkpoint final"]
    assert html.count("<figure>") == 24
    sel = json.loads((rig.out / "selection.json").read_text(encoding="utf-8"))
    assert sel["groups"][0][1] == ["base"] and "comfy lora pick hero" in sel["intro"]
    assert (rig.out / "grid").is_dir() and (rig.out / "manifest.json").is_file()


def test_a_second_run_resumes_but_a_retrained_lora_starts_fresh(rig):
    trained(rig)
    run = real_batch(rig)
    evaluate.run(rig.cfg, "hero", run_batch=run)
    n = len(rig.graphs)
    evaluate.run(rig.cfg, "hero", run_batch=run)
    assert len(rig.graphs) == n and rig.submitted == [False, True]  # everything was already done
    trained(rig, created="2026-11-29T09:00:00")  # trained again
    evaluate.run(rig.cfg, "hero", run_batch=run)
    assert rig.submitted[-1] is False and len(rig.graphs) == 2 * n


def test_failed_jobs_are_reported_not_hidden(rig):
    trained(rig)

    def partial(jobs_path, out, manifest, resume=False, **kw):
        jobs = batch.load_jobs(jobs_path)[:5]  # only the first five of 24 made an image
        return real_batch(rig)(_write(jobs, out), out, manifest, resume=resume)

    def _write(jobs, out):
        p = Path(out) / "part.json"
        p.write_text(json.dumps(jobs), encoding="utf-8")
        return str(p)

    r = evaluate.run(rig.cfg, "hero", run_batch=partial)
    assert len(r["done"]) == 5 and len(r["failed"]) == 19


# ------------------------------------------------------------ identity similarity
def dino(cfg, tmp_path):
    hf = tmp_path / "dinov3"
    hf.mkdir()
    cfg["licenses_accepted"] = {"dinov3_vitl": "2026-11-28"}
    cfg["dinov3_hf"] = str(hf)


def fake_embed(cfg, paths):
    """Reference images (raw/) point along x; step500 images match them, step1000 are off by 53 degrees, the rest orthogonal."""
    rows = []
    for p in paths:
        name = str(p).replace("\\", "/")
        if "/raw/" in name or "-step500-" in name or "step500" in os.path.basename(name):
            rows.append([1.0, 0.0])
        elif "step1000" in name:
            rows.append([0.6, 0.8])
        else:
            rows.append([0.0, 1.0])
    return np.array(rows, np.float32)


def test_identity_similarity_per_checkpoint_when_dinov3_is_ready(rig, tmp_path):
    seed(rig.cfg, prompts=["a", "b"])
    dino(rig.cfg, tmp_path)
    trained(rig)
    r = evaluate.run(rig.cfg, "hero", run_batch=real_batch(rig), embed=fake_embed)
    assert r["notes"] == [evaluate.NO_BASELINE]  # the fake ComfyUI draws flat images: nothing to compare diversity to
    assert r["scores"]["step500"][0] == pytest.approx(1.0)
    assert r["scores"]["step1000"] == pytest.approx((0.6, 0.6))
    assert r["scores"]["base"][0] == pytest.approx(0.0)
    assert "similarity 1.00" in Path(r["html"]).read_text(encoding="utf-8")


def test_identity_similarity_is_skipped_quietly_without_dinov3(rig):
    seed(rig.cfg, prompts=["a"])
    trained(rig)
    r = evaluate.run(rig.cfg, "hero", run_batch=real_batch(rig), embed=fake_embed)
    assert r["scores"] == {} and len(r["done"]) == 24
    assert "dinov3_vitl" in r["notes"][0]


def test_identity_similarity_survives_a_crashing_embedder(rig, tmp_path):
    from lart_art.lora import gate
    seed(rig.cfg, prompts=["a"])
    dino(rig.cfg, tmp_path)
    trained(rig)

    def boom(cfg, paths):
        raise gate.EmbedError("it crashed")
    r = evaluate.run(rig.cfg, "hero", run_batch=real_batch(rig), embed=boom)
    assert r["scores"] == {} and "it crashed" in r["notes"][0] and len(r["done"]) == 24


# ------------------------------------------------------------ pick
def test_pick_copies_the_checkpoint_and_updates_the_registry(rig):
    trained(rig)
    d = rig.models / "loras" / "hero"
    lo = evaluate.pick(rig.cfg, "hero", 1000, strength=0.7)
    assert (d / "hero.safetensors").read_bytes() == b"step-1000"
    assert (d / "hero-final.safetensors").read_bytes() == b"final-weights"  # the last step stays reachable
    assert (d / "hero-step00000500.safetensors").is_file()
    again = registry.load("hero", rig.models)
    assert again.picked_step == 1000 and again.strength == 0.7 and lo.picked_step == 1000
    assert [x.name for x in registry.all(rig.models)] == ["hero"]  # no junk registrations


def test_pick_final_then_another_step_then_final_again(rig):
    trained(rig)
    d = rig.models / "loras" / "hero"
    assert evaluate.pick(rig.cfg, "hero", "final").picked_step == TRAINED
    assert (d / "hero.safetensors").read_bytes() == b"final-weights"
    evaluate.pick(rig.cfg, "hero", 500)
    assert (d / "hero.safetensors").read_bytes() == b"step-500"
    evaluate.pick(rig.cfg, "hero", "final")
    assert (d / "hero.safetensors").read_bytes() == b"final-weights"
    assert registry.load("hero", rig.models).strength == registry.DEFAULT_STRENGTH  # strength unchanged without the flag


def test_the_last_step_number_means_final_when_it_has_no_step_file(rig):
    trained(rig)
    assert evaluate.pick(rig.cfg, "hero", TRAINED).picked_step == TRAINED


def test_pick_refuses_a_missing_step_a_bad_step_and_a_registered_file(rig, tmp_path):
    trained(rig)
    with pytest.raises(evaluate.EvalError, match="saved steps: 500, 1000"):
        evaluate.pick(rig.cfg, "hero", 700)
    for bad in ("abc", "0", "-5"):
        with pytest.raises(evaluate.EvalError, match="--step"):
            evaluate.pick(rig.cfg, "hero", bad)
    with pytest.raises(evaluate.EvalError, match="between 0 and 2"):
        evaluate.pick(rig.cfg, "hero", 500, strength=5)
    src = tmp_path / "dl.safetensors"
    src.write_bytes(b"x")
    registry.register(str(src), "dl", "openrail++", "yes", "https://e/x", "sdxl_base", models_dir=rig.models)
    with pytest.raises(evaluate.EvalError, match="not trained here"):
        evaluate.pick(rig.cfg, "dl", "final")


# ------------------------------------------------------------ an unpicked LoRA cannot be used
def test_an_unpicked_lora_with_dash_dash_lora_exits_1_pick_a_checkpoint_first(rig, capsys):
    trained(rig)
    a = argparse.Namespace(lora=["hero"])
    with pytest.raises(SystemExit) as e:
        comfy._prepare_loras(a, CAT, "sdxl_base")
    assert code(e) == 1 and "pick a checkpoint first" in str(e.value.code)
    evaluate.pick(rig.cfg, "hero", 500)
    comfy._prepare_loras(a, CAT, "sdxl_base")
    assert a.loras[0]["name"] == "hero"


def test_an_unpicked_lora_in_a_batch_job_is_refused_but_a_checkpoint_alias_is_not(rig, tmp_path):
    trained(rig)
    job = {"id": "x", "prompt": "a castle", "size": [64, 64], "model": "sdxl_base", "hires": 0}
    run = real_batch(rig)
    jobs_path = tmp_path / "jobs.json"
    jobs_path.write_text(json.dumps([{**job, "loras": [{"name": "hero"}]}]), encoding="utf-8")
    with pytest.raises(ValueError, match="pick a checkpoint first"):
        run(str(jobs_path), str(tmp_path / "o"), str(tmp_path / "m.json"))
    jobs_path.write_text(json.dumps([{**job, "loras": [{"name": "hero@step500"}]}]), encoding="utf-8")
    run(str(jobs_path), str(tmp_path / "o"), str(tmp_path / "m.json"))
    assert lora_nodes(rig.graphs[-1])[0]["inputs"]["lora_name"] == "hero\\hero-step00000500.safetensors"
    entry = batch.read_manifest(str(tmp_path / "m.json"))["assets"][0]
    assert entry["loras"] == [{"name": "hero", "strength": 0.85, "checkpoint": "step500"}]


def test_a_checkpoint_alias_must_exist_and_be_well_formed(rig):
    trained(rig)
    for spec, why in (("hero@step700", "no checkpoint step700"), ("hero@latest", "NAME@step500"),
                      ("nobody@step500", "unknown LoRA")):
        with pytest.raises(registry.LoraError, match=why):
            registry.load_spec(spec, rig.models)
    assert registry.load_spec("hero@500", rig.models).file == "hero\\hero-step00000500.safetensors"
    assert registry.load_spec("hero", rig.models).file == "hero\\hero.safetensors"


# ------------------------------------------------------------ the command line
def test_cli_eval_and_pick(rig, capsys, monkeypatch):
    trained(rig)
    monkeypatch.setattr(comfy, "run_batch_file", real_batch(rig))
    ns = dict(file="hero", rest=[], strength=None, step=None, kind=None, subset=None)
    comfy.cmd_lora(argparse.Namespace(action="eval", **ns))
    out = capsys.readouterr().out
    assert "24 image(s) on the grid" in out and "review.html" in out and "comfy lora pick hero" in out
    assert "24 jobs (6 prompts x 3 checkpoints + baseline)" in out and "run `comfy free` when done" in out
    comfy.cmd_lora(argparse.Namespace(action="pick", **{**ns, "step": "500", "strength": 0.9}))
    out = capsys.readouterr().out
    assert "--lora hero" in out and "run `comfy free` so ComfyUI reloads it" in out
    assert registry.load("hero", rig.models).picked_step == 500


def test_cli_pick_needs_a_step_and_eval_needs_a_name(rig):
    for a in (argparse.Namespace(action="pick", file="hero", step=None, strength=None),
              argparse.Namespace(action="eval", file=None, strength=None, subset=None)):
        with pytest.raises(SystemExit) as e:
            comfy.cmd_lora(a)
        assert code(e) == 1 and "usage" in str(e.value.code)


def test_cli_errors_are_exit_1(rig):
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(argparse.Namespace(action="pick", file="ghost", step="500", strength=None))
    assert code(e) == 1 and "unknown LoRA" in str(e.value.code)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(argparse.Namespace(action="eval", file="ghost", strength=None, subset=None))
    assert code(e) == 1


def test_cli_help_lists_eval_pick_and_step():
    r = subprocess.run([sys.executable, comfy.__file__, "lora", "--help"], capture_output=True, text=True,
                       encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 0
    for word in ("eval", "pick", "--step"):
        assert word in r.stdout


# ------------------------------------------------------------ fix round 1: busy GPU, training, subsets, stale files
def go_live(rig, name="hero"):
    """A live training record for `name` (the rig's process_identity says PID 999 is alive)."""
    train.write_record(train.pid_file(rig.cfg, name), {"pid": 999, "created": 5, "image": "python.exe", "dataset": name})


def eval_ns(**kw):
    return argparse.Namespace(**{**dict(action="eval", file="hero", rest=[], strength=None, step=None, kind=None,
                                        subset=None), **kw})


def test_pick_and_eval_refuse_while_the_lora_is_training(rig):
    trained(rig)
    go_live(rig)
    with pytest.raises(evaluate.EvalError, match="comfy lora stop hero"):
        evaluate.pick(rig.cfg, "hero", 500)
    with pytest.raises(evaluate.EvalError, match="comfy lora stop hero"):
        evaluate.run(rig.cfg, "hero", run_batch=real_batch(rig))
    assert registry.load("hero", rig.models).picked_step is None and rig.graphs == []
    for a in (argparse.Namespace(action="pick", file="hero", step="500", strength=None), eval_ns()):
        with pytest.raises(SystemExit) as e:
            comfy.cmd_lora(a)
        assert code(e) == 1 and "comfy lora stop hero" in str(e.value.code)


# ------------------------------------------------------------ F2: a retrain that stopped or crashed part way
def unfinished_retrain(rig, status="failed", same_hash=False, same_settings=True, name="hero"):
    """lora.json from an earlier run, and this tool's record of a newer run that has not finished."""
    lo = registry.load(name, rig.models)
    lo.dataset_hash = "a" * 64
    registry.save(lo, rig.models)
    rec = {"dataset_hash": "a" * 64 if same_hash else "b" * 64, "base": lo.base, "status": status,
           "settings_digest": train.settings_digest(lo.trained["settings"] if same_settings else {"seed": 9}),
           "started": "2026-11-28T11:00:00", "offset": 0}
    train._write_run(registry.folder(name, rig.models), name, rec)


@pytest.mark.parametrize("status", ["running", "failed"])
@pytest.mark.parametrize("change", ["dataset", "settings"])
def test_eval_and_pick_refuse_while_a_retrain_is_unfinished(rig, status, change):
    trained(rig)
    unfinished_retrain(rig, status, same_hash=change != "dataset", same_settings=change != "settings")
    main = (rig.models / "loras" / "hero" / "hero.safetensors").read_bytes()
    for call in (lambda: evaluate.pick(rig.cfg, "hero", 500),
                 lambda: evaluate.run(rig.cfg, "hero", run_batch=real_batch(rig))):
        with pytest.raises(evaluate.EvalError) as e:
            call()
        assert "comfy lora train hero" in str(e.value) and "comfy lora status" in str(e.value)
    assert rig.graphs == [] and registry.load("hero", rig.models).picked_step is None
    assert (rig.models / "loras" / "hero" / "hero.safetensors").read_bytes() == main
    for a in (argparse.Namespace(action="pick", file="hero", step="500", strength=None), eval_ns()):
        with pytest.raises(SystemExit) as e:
            comfy.cmd_lora(a)
        assert code(e) == 1 and "comfy lora train hero" in str(e.value.code)


@pytest.mark.parametrize("how", ["finished", "wrote lora.json"])
def test_eval_and_pick_still_work_after_a_finished_run(rig, how):
    """A finished record, or one whose run wrote lora.json and died before marking itself finished."""
    trained(rig)
    if how == "finished":
        unfinished_retrain(rig, status="finished")
    else:
        unfinished_retrain(rig, status="running", same_hash=True)
    evaluate.pick(rig.cfg, "hero", 500)
    assert registry.load("hero", rig.models).picked_step == 500


def test_eval_refuses_while_a_game_runs_training_holds_the_lock_or_the_queue_is_busy(rig, monkeypatch, capsys):
    trained(rig)
    monkeypatch.setattr(comfy, "run_batch_file", real_batch(rig))
    rig.cfg["games"] = ["game.exe"]
    monkeypatch.setattr(train, "running_processes", lambda: {"game.exe"})
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(eval_ns())
    assert code(e) == 1 and "game.exe" in str(e.value.code)
    assert "other GPU apps" in capsys.readouterr().out
    monkeypatch.setattr(train, "running_processes", lambda: set())
    train.write_record(train.lock_path(rig.cfg), {"pid": 999, "created": 5, "image": "python.exe", "dataset": "other"})
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(eval_ns())
    assert code(e) == 1 and "training is already running for 'other'" in str(e.value.code)
    train.lock_path(rig.cfg).unlink()
    monkeypatch.setattr(comfy, "_comfy_queue_busy", lambda: True)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(eval_ns())
    assert code(e) == 1 and "queued" in str(e.value.code)
    assert rig.graphs == []
    monkeypatch.setattr(comfy, "_comfy_queue_busy", lambda: False)
    comfy.cmd_lora(eval_ns())
    assert rig.graphs


def test_the_job_count_is_printed_and_a_big_grid_is_warned_about(rig, capsys):
    trained(rig, kind="outfit", triggers=("zkcoat", "zkarmor", "zkhat"))
    evaluate.run(rig.cfg, "hero", run_batch=lambda *a, **k: {})
    out = capsys.readouterr().out
    assert "72 jobs (18 prompts x 3 checkpoints + baseline)" in out and "warning: 72 jobs" in out and "--subset" in out
    trained(rig, name="small")
    evaluate.run(rig.cfg, "small", run_batch=lambda *a, **k: {})
    out = capsys.readouterr().out
    assert "24 jobs (6 prompts x 3 checkpoints + baseline)" in out and "warning" not in out


def test_subset_limits_an_outfit_to_some_triggers(rig, capsys):
    seed(rig.cfg, kind="outfit", prompts=["a"], triggers=["coat=zkcoat", "armor=zkarmor"], subsets={0: "coat"})
    trained(rig, kind="outfit", triggers=("zkcoat", "zkarmor"))
    seen = []

    def spy(jobs_path, *a, **k):
        seen.extend(json.loads(Path(jobs_path).read_text(encoding="utf-8")))
        return {}
    evaluate.run(rig.cfg, "hero", run_batch=spy, subset="armor")  # a subset name
    assert len(seen) == 6 * 4 and all("zkarmor" in j["prompt"] for j in seen)
    seen.clear()
    evaluate.run(rig.cfg, "hero", run_batch=spy, subset="zkcoat")  # or the trigger word
    assert len(seen) == 6 * 4 and all("zkcoat" in j["prompt"] for j in seen)
    with pytest.raises(evaluate.EvalError, match="--subset names cape; hero has: coat=zkcoat, armor=zkarmor"):
        evaluate.run(rig.cfg, "hero", run_batch=spy, subset="cape")
    trained(rig, name="plain")
    with pytest.raises(evaluate.EvalError, match="outfit"):
        evaluate.run(rig.cfg, "plain", run_batch=spy, subset="x")


def test_a_locked_main_file_gives_a_clear_message_and_changes_nothing(rig, monkeypatch):
    trained(rig)
    real = evaluate._copy_over

    def locked(src, dst):
        if dst.name == "hero.safetensors":
            raise PermissionError("in use")
        return real(src, dst)
    monkeypatch.setattr(evaluate, "_copy_over", locked)
    with pytest.raises(evaluate.EvalError, match="in use .ComfyUI.*; run comfy free and retry"):
        evaluate.pick(rig.cfg, "hero", 500)
    assert registry.load("hero", rig.models).picked_step is None


def test_pick_final_after_a_stale_final_copy_uses_the_new_main(rig):
    lo = trained(rig)
    d = rig.models / "loras" / "hero"
    (d / "hero-final.safetensors").write_bytes(b"stale-from-an-old-run")  # left on disk, picked_step is None
    assert lo.picked_step is None
    # the eval grid's `final` column and the pick read the new main, never the old run's copy
    assert registry.final_file(lo, rig.models) == "hero.safetensors"
    assert registry.load_spec("hero@final", rig.models).checkpoint_file == "hero.safetensors"
    evaluate.pick(rig.cfg, "hero", "final")
    assert (d / "hero.safetensors").read_bytes() == b"final-weights"
    assert (d / "hero-final.safetensors").read_bytes() == b"final-weights"


def test_picked_step_is_written_before_the_main_copy(rig, monkeypatch):
    trained(rig)
    seen = []
    real = evaluate._copy_over

    def spy(src, dst):
        if dst.name == "hero.safetensors":
            seen.append(registry.load("hero", rig.models).picked_step)
        return real(src, dst)
    monkeypatch.setattr(evaluate, "_copy_over", spy)
    evaluate.pick(rig.cfg, "hero", 500)
    assert seen == [500]


def test_a_retrain_starts_the_grid_fresh_and_drops_the_old_manifest(rig):
    trained(rig)
    run = real_batch(rig)
    evaluate.run(rig.cfg, "hero", run_batch=run)
    trained(rig, created="2026-11-29T09:00:00")
    evaluate.run(rig.cfg, "hero", run_batch=run)
    assets = batch.read_manifest(str(rig.out / "manifest.json"))["assets"]
    assert len(assets) == 24 and all(a["status"] != "superseded" for a in assets)


# ------------------------------------------------------------ fix round 2: eval --prompts FILE
def prompts_file(tmp_path, data, name="prompts.json"):
    p = tmp_path / name
    p.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return str(p)


def test_a_prompts_file_replaces_the_built_in_six(rig, tmp_path):
    lo = trained(rig, kind="style", triggers=("zkmap",))
    f = prompts_file(tmp_path, ["{trigger}, a top-down battle map of a ruined chapel", "{trigger}, a village map, {class}"])
    jobs, labels = evaluate.build_jobs(lo, ["a map"], 0.85, rig.models, custom=evaluate.load_prompt_file(f))
    assert len(jobs) == 2 * len(labels)
    texts = {j["prompt"] for j in jobs}
    assert texts == {"zkmap, a top-down battle map of a ruined chapel", "zkmap, a village map, a map"}
    assert {j["seed"] for j in jobs if j["code"] == "base"} == {j["seed"] for j in jobs if j["code"] == "step500"}


def test_a_prompts_file_works_through_run_and_the_cli(rig, tmp_path, monkeypatch):
    trained(rig, kind="style", triggers=("zkmap",))
    f = prompts_file(tmp_path, ["{trigger}, a map"])
    seen = []

    def spy(jobs_path, *a, **k):
        seen.extend(json.loads(Path(jobs_path).read_text(encoding="utf-8")))
        return {}
    evaluate.run(rig.cfg, "hero", run_batch=spy, prompts=f)
    assert len(seen) == 1 * 4 and all("zkmap, a map" == j["prompt"] for j in seen)
    monkeypatch.setattr(comfy, "run_batch_file", real_batch(rig))
    comfy.cmd_lora(eval_ns(prompts=f))
    assert len(rig.graphs) == 4


def test_a_changed_prompts_file_renders_again_and_never_reuses_an_image_of_the_old_prompt(rig, tmp_path):
    """Batch resume skips a job whose id it has done, so the id of a custom prompt must change with its text."""
    trained(rig, kind="style", triggers=("zkmap",))
    run = real_batch(rig)
    f = prompts_file(tmp_path, ["{trigger}, a desert map", "{trigger}, a forest map"])
    first = evaluate.run(rig.cfg, "hero", run_batch=run, prompts=f)
    rendered = len(rig.graphs)
    assert rendered == 2 * 4
    prompts_file(tmp_path, ["{trigger}, a desert map", "{trigger}, a harbour map"])  # the second prompt changed
    second = evaluate.run(rig.cfg, "hero", run_batch=run, prompts=f)
    assert len(rig.graphs) - rendered == 4  # the harbour prompt for the baseline and each checkpoint, nothing else
    assert rig.submitted[-1] is True  # the same LoRA, so the batch resumed
    harbour = [i for i in second["done"] if i not in first["done"]]
    assert len(harbour) == 4
    sel = json.loads((rig.out / "selection.json").read_text(encoding="utf-8"))["shown"]
    assert sum("harbour" in t for t in sel.values()) == 4 and not any("forest" in t for t in sel.values())


def test_a_prompts_file_for_an_outfit_runs_once_per_trigger(rig, tmp_path):
    lo = trained(rig, kind="outfit", triggers=("zkcoat", "zkarmor"))
    f = prompts_file(tmp_path, ["{trigger}, a knight, full body"])
    jobs, labels = evaluate.build_jobs(lo, [], 0.85, rig.models, custom=evaluate.load_prompt_file(f))
    assert len(jobs) == 2 * len(labels)


@pytest.mark.parametrize("data", ["not json", "{}", "[]", '["no placeholder here"]', "[1, 2]", '[""]'])
def test_a_bad_prompts_file_exits_1(rig, tmp_path, data):
    trained(rig)
    f = prompts_file(tmp_path, data)
    with pytest.raises(evaluate.EvalError):
        evaluate.run(rig.cfg, "hero", run_batch=lambda *a, **k: {}, prompts=f)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(eval_ns(prompts=f))
    assert code(e) == 1 and not rig.graphs


def test_a_missing_prompts_file_exits_1(rig, tmp_path):
    trained(rig)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(eval_ns(prompts=str(tmp_path / "ghost.json")))
    assert code(e) == 1 and "cannot read the prompts file" in str(e.value.code)


def test_help_lists_prompts():
    r = subprocess.run([sys.executable, comfy.__file__, "lora", "--help"], capture_output=True, text=True,
                       encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert "--prompts" in r.stdout


# ------------------------------------------------------------ collapse signal and the recommendation
def grid_batch(rig, collapsed=()):
    """A fake ComfyUI whose images differ per prompt (noise) except for the labels in `collapsed`, which return one
    picture for every prompt (a collapsed LoRA)."""
    def submit(wf, out_dir, label, front=False):
        rig.graphs.append(wf)
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        dst = Path(out_dir) / f"{label}_out.png"
        used = " ".join(str(n["inputs"].get("lora_name")) for n in lora_nodes(wf))
        files = {"step500": "step00000500", "step1000": "step00001000", "final": "hero.safetensors"}
        if any(files[c] in used for c in collapsed):
            arr = np.full((64, 64, 3), 90, np.uint8)
        else:
            arr = np.random.default_rng(zlib.crc32(label.encode())).integers(0, 255, (64, 64, 3), dtype=np.uint8)
        Image.fromarray(arr).save(dst)
        return [str(dst)]

    def run_batch(jobs_path, out, manifest, resume=False, **kw):
        lic = {"licenses_accepted": {}}
        return batch.run(batch.load_jobs(jobs_path), out, manifest, resume=resume, submit=submit,
                         stage_input=lambda p: p, catalogue=CAT,
                         check_license=lambda mid: comfy.require_license(mid, lic, CAT),
                         check_workflow=lambda wf: comfy.check_workflow_licenses(wf, lic, CAT))
    return run_batch


def embed_by_label(scores, same=()):
    """An embedder: reference images point along x; an image of a label sits at the angle whose cosine is scores[label].
    Images of a label in `same` are one vector (they look alike to DINO); the others differ from prompt to prompt."""
    def embed(cfg, paths):
        rows = []
        for p in paths:
            name = os.path.basename(str(p))
            lab = next((k for k in scores if f"-{k}-" in name), None)
            if lab is None:
                rows.append([1.0, 0.0, 0.0])
            else:
                c = scores[lab]
                t = 0.0 if lab in same else zlib.crc32(name.encode()) % 628 / 100
                r = (1 - c * c) ** 0.5
                rows.append([c, r * np.cos(t), r * np.sin(t)])
        return np.array(rows, np.float32)
    return embed


def test_collapse_is_a_fraction_of_the_baselines_diversity_and_the_baseline_is_never_collapsed():
    knight = {"base": 1.121, "step500": 1.048, "step1000": 0.81, "step1500": 0.755, "final": 0.744}
    assert evaluate.collapsed_labels(knight) == (["step1000", "step1500", "final"], "")
    assert evaluate.collapsed_labels({"base": 1.0})[0] == []
    assert evaluate.collapsed_labels({"step500": 1.0}) == ([], evaluate.NO_BASELINE)  # nothing to compare with
    assert evaluate.collapsed_labels({"base": 0.0, "step500": 0.0}) == ([], evaluate.NO_BASELINE)  # degenerate


def test_diversity_is_zero_for_one_repeated_picture_and_none_for_a_single_image(tmp_path):
    a = tmp_path / "a.png"
    Image.new("RGB", (64, 64), (9, 9, 9)).save(a)
    b = tmp_path / "b.png"
    Image.new("RGB", (64, 64), (209, 209, 209)).save(b)
    assert evaluate.diversity([str(a), str(a)]) == 0
    assert evaluate.diversity([str(a), str(b)]) == 0  # tone alone is not diversity
    assert evaluate.diversity([str(a)]) is None


def test_the_recommendation_skips_a_collapsed_step_that_scores_best(rig, tmp_path):
    seed(rig.cfg, prompts=["a", "b"])
    dino(rig.cfg, tmp_path)
    trained(rig)  # base, step500, step1000, final
    emb = embed_by_label({"base": 0.40, "step500": 0.90, "step1000": 0.98, "final": 0.98},
                         same=("step1000", "final"))
    r = evaluate.run(rig.cfg, "hero", run_batch=grid_batch(rig, collapsed=("step1000", "final")), embed=emb)
    assert r["collapsed"] == ["step1000", "final"]
    assert r["recommended"] == "step500"
    assert "recommended: step500" in r["advice"]
    line = {l.split(":")[0]: l for l in r["lines"]}
    assert "collapsed" in line["step1000"] and "collapsed" not in line["step500"]
    assert "identity mean 0.90, lowest 0.90" in line["step500"] and "diversity" in line["step500"]
    page = Path(r["html"]).read_text(encoding="utf-8")
    assert "recommended: step500" in page and "collapsed" in page
    saved = json.loads((rig.out / "eval.json").read_text(encoding="utf-8"))
    assert saved["collapsed"] == ["step1000", "final"] and saved["recommended"] == "step500"


def test_a_checkpoint_must_beat_the_baseline_by_the_margin(rig, tmp_path):
    seed(rig.cfg, prompts=["a"])
    dino(rig.cfg, tmp_path)
    trained(rig)
    emb = embed_by_label({"base": 0.50, "step500": 0.52, "step1000": 0.80, "final": 0.9})
    r = evaluate.run(rig.cfg, "hero", run_batch=grid_batch(rig), embed=emb)  # nothing collapsed
    assert r["recommended"] == "step1000"  # step500 is only +0.02


def test_all_collapsed_says_to_retrain_with_fewer_steps(rig, tmp_path):
    seed(rig.cfg, prompts=["a"])
    dino(rig.cfg, tmp_path)
    trained(rig)
    emb = embed_by_label({"base": 0.40, "step500": 0.95, "step1000": 0.98, "final": 0.98},
                         same=("step500", "step1000", "final"))
    r = evaluate.run(rig.cfg, "hero", run_batch=grid_batch(rig, collapsed=("step500", "step1000", "final")),
                     embed=emb)
    assert r["recommended"] is None
    assert r["advice"] == "no checkpoint both holds the subject and follows prompts; retrain with fewer steps (see config)"
    assert r["advice"] in Path(r["html"]).read_text(encoding="utf-8")


def test_without_dinov3_diversity_still_flags_collapse_and_no_pick_is_invented(rig):
    seed(rig.cfg, prompts=["a"])
    trained(rig)
    r = evaluate.run(rig.cfg, "hero", run_batch=grid_batch(rig, collapsed=("final",)), embed=fake_embed)
    assert r["scores"] == {} and r["collapsed"] == ["final"] and r["recommended"] is None
    assert "no identity scores" in r["advice"] and "final" in r["advice"]
    assert set(r["diversity"]) == {"base", "step500", "step1000", "final"}


def test_dino_similarity_among_a_labels_own_images_is_their_mean_pairwise_cosine(rig, tmp_path):
    seed(rig.cfg, prompts=["a"])
    dino(rig.cfg, tmp_path)
    trained(rig)

    def embed(cfg, paths):  # references along x; step500's six images alternate between two orthogonal vectors
        rows = []
        for i, p in enumerate(paths):
            n = os.path.basename(str(p))
            rows.append([0.0, 1.0] if "-step500-" in n and i % 2 else [1.0, 0.0])
        return np.array(rows, np.float32)
    r = evaluate.run(rig.cfg, "hero", run_batch=grid_batch(rig), embed=embed)
    line = {l.split(":")[0]: l for l in r["lines"]}
    # six images, three of each vector (or the other way round): 6 same-pairs of 15 give cosine 1, the rest 0
    assert "DINO similarity among its own images 0.40" in line["step500"]
    assert "DINO similarity among its own images 1.00" in line["step1000"]


def test_a_low_diversity_is_not_collapse_when_dino_says_the_outputs_differ(rig, tmp_path):
    seed(rig.cfg, prompts=["a"])
    dino(rig.cfg, tmp_path)
    trained(rig)
    emb = embed_by_label({"base": 0.4, "step500": 0.9, "step1000": 0.4, "final": 0.4})  # DINO: as varied as the base
    r = evaluate.run(rig.cfg, "hero", run_batch=grid_batch(rig, collapsed=("step1000", "final")), embed=emb)
    assert r["collapsed"] == [] and r["recommended"] == "step500"


def test_a_style_lora_is_only_told_it_looks_uniform_and_is_still_recommended(rig, tmp_path):
    seed(rig.cfg, kind="style", prompts=["a"])
    dino(rig.cfg, tmp_path)
    trained(rig, kind="style")
    emb = embed_by_label({"base": 0.4, "step500": 0.6, "step1000": 0.98, "final": 0.98},
                         same=("step1000", "final"))
    r = evaluate.run(rig.cfg, "hero", run_batch=grid_batch(rig, collapsed=("step1000", "final")), embed=emb)
    line = {l.split(":")[0]: l for l in r["lines"]}
    assert "looks uniform (normal for a style LoRA; check the grid)" in line["step1000"]
    assert "collapsed" not in line["step1000"]
    assert r["collapsed"] == [] and r["recommended"] == "step500"
    assert json.loads((rig.out / "eval.json").read_text(encoding="utf-8"))["uniform"] == ["step1000", "final"]
    assert evaluate.pick_warning(rig.cfg, "hero", "1000") is None


def test_a_style_whose_checkpoints_all_look_uniform_does_not_get_the_retrain_message(rig, tmp_path):
    seed(rig.cfg, kind="style", prompts=["a"])
    dino(rig.cfg, tmp_path)
    trained(rig, kind="style")
    emb = embed_by_label({"base": 0.4, "step500": 0.41, "step1000": 0.41, "final": 0.41},
                         same=("step500", "step1000", "final"))
    r = evaluate.run(rig.cfg, "hero", run_batch=grid_batch(rig, collapsed=("step500", "step1000", "final")),
                     embed=emb)
    assert r["advice"] == evaluate.NOT_YET


def test_the_tone_of_a_style_does_not_count_as_collapse(tmp_path):
    rng = np.random.default_rng(0)
    full, low = [], []
    for i in range(6):
        f = tmp_path / f"f{i}.png"
        Image.fromarray(rng.integers(0, 255, (64, 64), dtype=np.uint8)).save(f)
        full.append(str(f))
        g = tmp_path / f"l{i}.png"
        Image.fromarray(np.clip(128 + rng.normal(0, 25, (64, 64)), 0, 255).astype(np.uint8)).save(g)
        low.append(str(g))
    div = {"base": evaluate.diversity(full), "step500": evaluate.diversity(low)}
    assert evaluate.collapsed_labels(div) == ([], "")


def test_nothing_collapsed_but_no_gain_says_train_longer_not_fewer_steps(rig, tmp_path):
    seed(rig.cfg, prompts=["a"])
    dino(rig.cfg, tmp_path)
    trained(rig)
    emb = embed_by_label({"base": 0.50, "step500": 0.51, "step1000": 0.52, "final": 0.52})
    r = evaluate.run(rig.cfg, "hero", run_batch=grid_batch(rig), embed=emb)
    assert r["recommended"] is None and r["advice"] == evaluate.NOT_YET
    assert "fewer steps" not in r["advice"]


def test_a_missing_or_degenerate_baseline_says_the_collapse_check_was_skipped(rig):
    seed(rig.cfg, prompts=["a"])
    trained(rig)
    r = evaluate.run(rig.cfg, "hero", run_batch=grid_batch(rig, collapsed=("step500", "step1000", "final")),
                     embed=fake_embed)  # all checkpoints constant, baseline varied: judged
    assert r["collapsed"] == ["step500", "step1000", "final"]
    assert evaluate.recommend(["base", "step500"], {"step500": (0.9, 0.9)}, [], checked=False)[1] == \
        "no identity scores, so no recommendation: look at the grid"
    only_one = [l for l in r["notes"] if "no usable baseline" in l]
    assert only_one == []
    # a baseline of one repeated picture is degenerate
    div = {"base": 0.0, "step500": 0.0}
    assert evaluate.collapsed_labels(div) == ([], "collapse check skipped: no usable baseline")


def test_the_review_intro_has_no_double_period(rig):
    seed(rig.cfg, prompts=["a"])
    trained(rig)
    r = evaluate.run(rig.cfg, "hero", run_batch=grid_batch(rig, collapsed=("final",)), embed=fake_embed)
    sel = json.loads((rig.out / "selection.json").read_text(encoding="utf-8"))
    assert ".." not in sel["intro"]


def test_unequal_image_counts_add_a_note(rig):
    seed(rig.cfg, prompts=["a"])
    trained(rig)
    inner = grid_batch(rig)

    def partial(jobs_path, out, manifest, resume=False, **kw):
        jobs = json.loads(Path(jobs_path).read_text(encoding="utf-8"))
        keep = [j for j in jobs if not (j["code"] == "final" and "sitting" in j["id"])]
        Path(jobs_path).write_text(json.dumps(keep), encoding="utf-8")
        return inner(jobs_path, out, manifest, resume=resume, **kw)
    r = evaluate.run(rig.cfg, "hero", run_batch=partial)
    assert any("different prompt subsets" in n for n in r["notes"])


def test_an_old_eval_json_without_diversity_still_loads_and_pick_does_not_warn(rig):
    trained(rig)
    rig.out.mkdir(parents=True)
    (rig.out / "eval.json").write_text(json.dumps({"created": "2026-11-28T10:00:00", "strength": 0.85,
                                                    "labels": ["base", "step500"]}), encoding="utf-8")
    assert evaluate.pick_warning(rig.cfg, "hero", 500) is None
    seed(rig.cfg, prompts=["a"])
    r = evaluate.run(rig.cfg, "hero", run_batch=grid_batch(rig))
    assert "diversity" in json.loads((rig.out / "eval.json").read_text(encoding="utf-8"))
    assert r["done"]


def test_pick_warns_on_a_collapsed_checkpoint_but_still_picks_it(rig, capsys, monkeypatch):
    trained(rig)
    rig.out.mkdir(parents=True)
    (rig.out / "eval.json").write_text(json.dumps({"created": "2026-11-28T10:00:00", "strength": 0.85,
                                                    "labels": ["base", "step500", "step1000", "final"],
                                                    "collapsed": ["step1000", "final"]}), encoding="utf-8")
    assert evaluate.pick_warning(rig.cfg, "hero", 500) is None
    assert "step1000 was flagged collapsed" in evaluate.pick_warning(rig.cfg, "hero", "1000")
    assert "final was flagged collapsed" in evaluate.pick_warning(rig.cfg, "hero", "final")
    monkeypatch.setattr(comfy, "CONFIG", rig.cfg)
    comfy._lora_pick(argparse.Namespace(file="hero", step="1000", strength=None))
    out = capsys.readouterr().out
    assert "flagged collapsed" in out and "picked 1000" in out
    assert registry.load("hero", rig.models).picked_step == 1000


def test_pick_warning_ignores_flags_from_another_training_run(rig):
    trained(rig, created="2026-11-29T10:00:00")
    rig.out.mkdir(parents=True)
    (rig.out / "eval.json").write_text(json.dumps({"created": "2026-11-28T10:00:00", "labels": ["base", "step1000"],
                                                    "collapsed": ["step1000"]}), encoding="utf-8")
    assert evaluate.pick_warning(rig.cfg, "hero", "1000") is None
    (rig.out / "eval.json").write_text(json.dumps({"created": "2026-11-29T10:00:00", "collapsed": ["step1000"]}),
                                       encoding="utf-8")
    assert "step1000 was flagged" in evaluate.pick_warning(rig.cfg, "hero", "1000")


@pytest.mark.parametrize("text", ["[]", "3", "null", "not json"])
def test_an_eval_json_that_is_not_an_object_gives_no_warning(rig, text):
    trained(rig)
    rig.out.mkdir(parents=True)
    (rig.out / "eval.json").write_text(text, encoding="utf-8")
    assert evaluate.pick_warning(rig.cfg, "hero", "500") is None


def test_a_refused_pick_prints_no_collapse_warning(rig, capsys, monkeypatch):
    trained(rig)
    rig.out.mkdir(parents=True)
    (rig.out / "eval.json").write_text(json.dumps({"created": "2026-11-28T10:00:00", "collapsed": ["step1000"]}),
                                       encoding="utf-8")
    monkeypatch.setattr(comfy, "CONFIG", rig.cfg)
    with pytest.raises(SystemExit):
        comfy._lora_pick(argparse.Namespace(file="hero", step="7777", strength=None))
    assert "flagged collapsed" not in capsys.readouterr().out

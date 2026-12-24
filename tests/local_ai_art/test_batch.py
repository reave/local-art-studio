import argparse
import copy
import json
from pathlib import Path

import pytest
from PIL import Image

import comfy
from lart_art import batch

ROOT = Path(__file__).resolve().parents[2]
CATALOGUE = json.loads((ROOT / "skills" / "local-ai-art" / "assets" / "models.json").read_text(encoding="utf-8-sig"))


class Rig:
    """Fake ComfyUI: stage_input gives numbered names, submit records the graph and writes a synthetic PNG."""

    def __init__(self, tmp_path, accepted=None, catalogue=CATALOGUE, on_submit=None):
        self.tmp = tmp_path
        self.catalogue = catalogue
        self.cfg = {"licenses_accepted": dict(accepted or {})}
        self.staged = {}  # staged name -> source path
        self.graphs = []
        self.submits = 0
        self.on_submit = on_submit

    def stage(self, path):
        name = f"claude/{len(self.staged):04d}_{Path(path).name}"
        self.staged[name] = str(path)
        return name

    def submit(self, wf, out_dir, label, front=False):
        self.submits += 1
        self.graphs.append(wf)
        if self.on_submit:
            self.on_submit(self, wf)
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        dst = Path(out_dir) / f"{label}_out.png"
        Image.new("RGB", out_size(wf), (self.submits * 7 % 256, 90, 160)).save(dst)
        print("output", dst)  # like comfy.submit: a line for the copy in batch's temporary folder
        print("done in 0.1s")
        return [str(dst)]

    def run(self, jobs, out_root, manifest, **kw):
        return batch.run(jobs, str(out_root), str(manifest), submit=self.submit, stage_input=self.stage,
                         check_license=lambda mid: comfy.require_license(mid, self.cfg, self.catalogue),
                         catalogue=self.catalogue, **kw)


def out_size(wf):
    """The size ComfyUI would save: the canvas (empty latent or init scaled to it), times the hi-res factor."""
    node = wf["20"] if "20" in wf else wf["41"]
    scale = wf["30"]["inputs"]["scale_by"] if "30" in wf else 1
    return round(node["inputs"]["width"] * scale), round(node["inputs"]["height"] * scale)


def job(i, **kw):
    d = {"id": f"j{i}", "batch": "b1", "code": f"C{i}", "prompt": f"prompt {i}", "negative": "bad", "seed": i,
         "size": [64, 96], "model": "sdxl_base"}
    d.update(kw)
    return d


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def png(path, colour=(200, 10, 10), size=(40, 40)):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, colour).save(path)
    return str(path)


# ------------------------------------------------------------ load_jobs
def test_load_jobs_rejects_duplicates_and_missing_prompt(tmp_path):
    f = tmp_path / "jobs.json"
    f.write_text(json.dumps([job(1), job(1)]), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        batch.load_jobs(str(f))
    f.write_text(json.dumps([{"id": "a", "size": [64, 64]}]), encoding="utf-8")
    with pytest.raises(ValueError, match="prompt"):
        batch.load_jobs(str(f))
    f.write_text(json.dumps([job(1, mask="m.png")]), encoding="utf-8")
    with pytest.raises(ValueError, match="mask"):
        batch.load_jobs(str(f))
    f.write_text(json.dumps([job(1, id="a/b")]), encoding="utf-8")
    with pytest.raises(ValueError, match="id"):
        batch.load_jobs(str(f))


def test_load_jobs_resolves_guides_against_the_jobs_file(tmp_path):
    f = tmp_path / "jobs.json"
    f.write_text(json.dumps([job(1, pose="g/p.png", init=["g/a.png", "g/b.png"],
                                 controls=[{"model": "cn_depth", "image": "g/d.png"}])]), encoding="utf-8")
    j = batch.load_jobs(str(f))[0]
    assert j["pose"] == str(tmp_path / "g" / "p.png")
    assert j["init"] == [str(tmp_path / "g" / "a.png"), str(tmp_path / "g" / "b.png")]
    assert j["controls"][0]["image"] == str(tmp_path / "g" / "d.png")


def test_default_model_follows_use_then_profile():
    j = {"id": "a", "prompt": "p"}
    assert batch.job_model(j, {}) == "noobai"
    assert batch.job_model(dict(j, use="paint"), {}) == "sdxl_base"
    assert batch.job_model(dict(j, use="tabletop-map"), {}) == "sdxl_base"
    assert batch.job_model(dict(j, use="wallpaper"), {}) == "noobai"
    assert batch.job_model(dict(j, use="paint"), {"paint": "dreamshaper_lightning"}) == "dreamshaper_lightning"
    assert batch.job_model(dict(j, use="paint", model="noobai"), {"paint": "x"}) == "noobai"


# ------------------------------------------------------------ licences (Review Focus 2)
def test_batch_licence_checked_before_any_submit(tmp_path, capsys):
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps({"assets": []}), encoding="utf-8")
    before = manifest.read_bytes()
    rig = Rig(tmp_path)
    guide = png(tmp_path / "pose.png")
    jobs = [job(1), job(2, pose=guide), job(3, model="noobai"), job(4, model="dreamshaper_lightning")]
    with pytest.raises(SystemExit) as e:
        rig.run(jobs, tmp_path / "out", manifest)
    assert e.value.code == 5
    err = capsys.readouterr().err
    assert "noobai" in err and "dreamshaper_lightning" in err  # every unaccepted model is named
    assert rig.submits == 0 and rig.staged == {}  # nothing staged or submitted
    assert manifest.read_bytes() == before
    assert not (tmp_path / "out").exists()


def test_batch_one_restricted_job_among_three(tmp_path):
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps({"assets": []}), encoding="utf-8")
    before = manifest.read_bytes()
    rig = Rig(tmp_path)
    with pytest.raises(SystemExit) as e:
        rig.run([job(1), job(2, model="noobai"), job(3)], tmp_path / "out", manifest)
    assert e.value.code == 5 and rig.submits == 0 and manifest.read_bytes() == before


def test_batch_licence_covers_control_models(tmp_path, capsys):
    cat = copy.deepcopy(CATALOGUE)
    next(m for m in cat["models"] if m["id"] == "cn_openpose")["commercial_output"] = "restricted"
    rig = Rig(tmp_path, catalogue=cat)
    with pytest.raises(SystemExit) as e:
        rig.run([job(1, pose=png(tmp_path / "p.png"))], tmp_path / "out", tmp_path / "m.json")
    assert e.value.code == 5 and "cn_openpose" in capsys.readouterr().err
    assert rig.submits == 0 and not (tmp_path / "m.json").exists()


def test_accepted_licence_runs(tmp_path):
    rig = Rig(tmp_path, accepted={"noobai": "t"})
    rig.run([job(1, model="noobai")], tmp_path / "out", tmp_path / "m.json")
    assert rig.submits == 1


# ------------------------------------------------------------ manifest (Review Focus 3)
def test_batch_writes_files_and_manifest_entries(tmp_path):
    rig = Rig(tmp_path)
    pose = png(tmp_path / "pose.png")
    init = png(tmp_path / "init.png")
    jobs = [job(1, pose=pose, init=init, denoise=0.6, parents=["P1"]), job(2, hires=0)]
    res = rig.run(jobs, tmp_path / "out", tmp_path / "m" / "manifest.json")
    assert res["done"] == ["j1", "j2"] and not res["failed"]
    assert (tmp_path / "out" / "b1" / "j1.png").is_file()
    man = read(tmp_path / "m" / "manifest.json")
    e1, e2 = man["assets"]
    assert e1["id"] == "j1" and e1["status"] == "candidate" and e1["supersedes"] is None
    assert e1["file"] == "../out/b1/j1.png"
    assert (tmp_path / "m" / e1["file"]).is_file()
    assert e1["model"] == "sdxl_base" and e1["seed"] == 1 and e1["parents"] == ["P1"]
    assert e1["size"] == [96, 144] and e2["size"] == [64, 96]  # the saved size: x1.5 from the default hi-res pass
    assert e1["controlnets"][0]["type"] == "openpose" and e1["controlnets"][0]["model"] == "cn_openpose"
    assert e1["img2img"]["denoise"] == 0.6
    assert e1["hires"] == {"scale": 1.5, "denoise": 0.4}
    assert e2["img2img"] is None and e2["hires"]["scale"] == 0
    assert e1["generated"][:2] == "20"
    g = rig.graphs[0]  # pose went through cn_openpose, init through the img2img path
    assert any(n["class_type"] == "ControlNetLoader" for n in g.values())
    assert any(n["class_type"] == "VAEEncode" for n in g.values())
    assert not any(n["class_type"] == "ControlNetLoader" for n in rig.graphs[1].values())


def test_batch_manifest_merge_concurrent(tmp_path):
    manifest = tmp_path / "m.json"
    out = tmp_path / "out"
    state = {"nested": False}

    def b_runs_in_the_middle_of_a(rig, wf):
        if not state["nested"]:
            state["nested"] = True  # runner B reads, merges and replaces the manifest while A is still generating
            Rig(tmp_path).run([job(7)], out, manifest)

    Rig(tmp_path, on_submit=b_runs_in_the_middle_of_a).run([job(1), job(2)], out, manifest)
    assert sorted(a["id"] for a in read(manifest)["assets"]) == ["j1", "j2", "j7"]  # nobody's entry was lost

    # and again, with B finishing two jobs before A's only job is merged
    manifest2 = tmp_path / "m2.json"
    seen = {}

    def b_between(rig, wf):
        if "done" not in seen:
            seen["done"] = True
            Rig(tmp_path).run([job(8), job(9)], out, manifest2)

    Rig(tmp_path, on_submit=b_between).run([job(3)], out, manifest2)
    assert sorted(a["id"] for a in read(manifest2)["assets"]) == ["j3", "j8", "j9"]


def test_manifest_write_is_atomic_and_leaves_no_temp(tmp_path):
    rig = Rig(tmp_path)
    rig.run([job(1)], tmp_path / "out", tmp_path / "m.json")
    assert sorted(p.name for p in tmp_path.iterdir() if p.is_file()) == ["m.json"]


def test_stale_lock_file_does_not_block(tmp_path):
    lock = tmp_path / "m.json.lock"
    lock.write_text("dead run")
    import os
    os.utime(lock, (1, 1))  # ancient
    Rig(tmp_path).run([job(1)], tmp_path / "out", tmp_path / "m.json")
    assert [a["id"] for a in read(tmp_path / "m.json")["assets"]] == ["j1"] and not lock.exists()


def test_resume_skips_done(tmp_path):
    manifest, out = tmp_path / "m.json", tmp_path / "out"
    rig = Rig(tmp_path)
    jobs = [job(1), job(2), job(3)]
    rig.run(jobs[:2], out, manifest)
    assert rig.submits == 2
    res = rig.run(jobs, out, manifest, resume=True)  # a crashed run picks up where it stopped
    assert rig.submits == 3 and res["done"] == ["j3"] and res["skipped"] == ["j1", "j2"]
    (out / "b1" / "j1.png").unlink()  # a done id whose file is gone runs again
    res = rig.run(jobs, out, manifest, resume=True)
    assert res["done"] == ["j1"]


def test_only_filters_by_code(tmp_path):
    rig = Rig(tmp_path)
    rig.run([job(1), job(2), job(3)], tmp_path / "out", tmp_path / "m.json", only=["C2", "C3"])
    assert [a["id"] for a in read(tmp_path / "m.json")["assets"]] == ["j2", "j3"]


def test_rerun_supersedes(tmp_path):
    manifest, out = tmp_path / "m.json", tmp_path / "out"
    rig = Rig(tmp_path)
    rig.run([job(1, seed=11)], out, manifest)
    first = (out / "b1" / "j1.png").read_bytes()
    rig.run([job(1, seed=22)], out, manifest)
    assets = read(manifest)["assets"]
    old = next(a for a in assets if a["status"] == "superseded")
    new = next(a for a in assets if a["status"] == "candidate")
    assert old["id"] == "j1~s11" and old["file"] == "out/b1/j1~s11.png"
    assert (out / "b1" / "j1~s11.png").read_bytes() == first
    assert new["id"] == "j1" and new["seed"] == 22 and new["supersedes"] == "j1~s11"
    assert (out / "b1" / "j1.png").read_bytes() != first
    rig.run([job(1, seed=22)], out, manifest)  # the same seed again must not clobber the earlier ~s22 copy
    names = sorted(p.name for p in (out / "b1").iterdir())
    assert len(names) == 3 and len({a["file"] for a in read(manifest)["assets"]}) == 3
    assert len({a["id"] for a in read(manifest)["assets"]}) == 3


def test_failed_job_does_not_stop_the_rest(tmp_path, capsys):
    def boom(rig, wf):
        if rig.submits == 1:
            raise SystemExit("generation failed: nope")

    rig = Rig(tmp_path, on_submit=boom)
    res = rig.run([job(1), job(2)], tmp_path / "out", tmp_path / "m.json")
    assert res["failed"] == ["j1"] and res["done"] == ["j2"]
    assert [a["id"] for a in read(tmp_path / "m.json")["assets"]] == ["j2"]
    assert "j1" in capsys.readouterr().err


# ------------------------------------------------------------ guides and paths (Review Focus 5)
def _load_images(wf):
    return [n["inputs"]["image"] for n in wf.values() if n["class_type"] == "LoadImage"]


def test_same_basename_guides_distinct(tmp_path):
    a = png(tmp_path / "ship_a" / "side_depth.png", (10, 10, 10))
    b = png(tmp_path / "ship_b" / "side_depth.png", (200, 200, 200))
    rig = Rig(tmp_path)
    jobs = [job(1, controls=[{"model": "cn_depth", "image": a}]), job(2, controls=[{"model": "cn_depth", "image": b}])]
    rig.run(jobs, tmp_path / "out", tmp_path / "m.json")
    (n1,), (n2,) = (_load_images(g) for g in rig.graphs)
    assert n1 != n2
    assert rig.staged[n1] == a and rig.staged[n2] == b  # each job's graph reads its own folder's guide


def test_same_basename_guides_distinct_with_real_stage_input(tmp_path, monkeypatch):
    a = png(tmp_path / "ship_a" / "side_depth.png", (10, 10, 10))
    b = png(tmp_path / "ship_b" / "side_depth.png", (200, 200, 200))
    monkeypatch.setattr(comfy, "COMFY", str(tmp_path / "comfy"))
    n1, n2 = comfy.stage_input(a), comfy.stage_input(b)
    assert n1 != n2
    assert Image.open(tmp_path / "comfy" / "input" / n1).getpixel((0, 0)) == (10, 10, 10)
    assert Image.open(tmp_path / "comfy" / "input" / n2).getpixel((0, 0)) == (200, 200, 200)


def test_a_shared_guide_is_staged_once(tmp_path):
    g = png(tmp_path / "shared.png")
    rig = Rig(tmp_path)
    rig.run([job(1, pose=g), job(2, pose=g)], tmp_path / "out", tmp_path / "m.json")
    assert len(rig.staged) == 1 and _load_images(rig.graphs[0]) == _load_images(rig.graphs[1])


def test_missing_guide_fails_before_any_work(tmp_path):
    rig = Rig(tmp_path)
    with pytest.raises(ValueError, match="nope.png"):
        rig.run([job(1), job(2, pose=str(tmp_path / "nope.png"))], tmp_path / "out", tmp_path / "m.json")
    assert rig.submits == 0 and rig.staged == {}


def test_paths_with_spaces_and_unicode_preserved(tmp_path):
    guide = png(tmp_path / "mes guides" / "pose ★ résumé.png")
    out = tmp_path / "sortie finale" / "été"
    manifest = tmp_path / "données manifest" / "assets é.json"
    rig = Rig(tmp_path)
    jobs = [job(1, id="scène un", batch="lot à", code="α", prompt="une étoile ★", pose=guide)]
    rig.run(jobs, out, manifest)
    dst = out / "lot à" / "scène un.png"
    assert dst.is_file()
    e = read(manifest)["assets"][0]
    assert e["id"] == "scène un" and e["prompt"] == "une étoile ★" and e["code"] == "α"
    assert (manifest.parent / e["file"]).samefile(dst) and "\\" not in e["file"]
    assert rig.staged[_load_images(rig.graphs[0])[0]] == guide
    assert "★" in manifest.read_text(encoding="utf-8")  # written as UTF-8 text, not \u escapes
    rig.run(jobs, out, manifest, resume=True)  # and found again by resume
    assert rig.submits == 1


def test_fresh_lock_from_a_crash_gives_a_clear_failure_not_a_traceback(tmp_path, monkeypatch):
    monkeypatch.setattr(batch, "_LOCK_WAIT_S", 0.3)
    (tmp_path / "m.json.lock").write_text("crashed just now")
    with pytest.raises(TimeoutError, match="delete it"):
        batch.update_manifest(str(tmp_path / "m.json"), lambda m: None)


def test_cmd_batch_and_review_turn_a_lock_timeout_into_a_message(tmp_path, monkeypatch):
    monkeypatch.setattr(batch, "_LOCK_WAIT_S", 0.2)
    monkeypatch.setattr(comfy, "CONFIG", {"licenses_accepted": {}})
    monkeypatch.setattr(comfy, "require_up", lambda: None)
    rig = Rig(tmp_path)
    monkeypatch.setattr(comfy, "stage_input", rig.stage)
    monkeypatch.setattr(comfy, "submit", rig.submit)
    (tmp_path / "m.json.lock").write_text("x")
    with pytest.raises(SystemExit, match="delete it"):
        comfy.cmd_batch(_ns(tmp_path, [job(1)]))


def test_lock_becomes_takeable_after_the_stale_threshold(tmp_path, monkeypatch):
    import os
    monkeypatch.setattr(batch, "_LOCK_STALE_S", 0.2)
    monkeypatch.setattr(batch, "_LOCK_WAIT_S", 5)
    (tmp_path / "m.json.lock").write_text("crashed")
    batch.update_manifest(str(tmp_path / "m.json"), lambda m: m["assets"].append({"id": "x"}))
    assert read(tmp_path / "m.json")["assets"] == [{"id": "x"}] and not os.path.exists(tmp_path / "m.json.lock")


def test_two_waiters_cannot_both_take_over_one_stale_lock(tmp_path):
    import os
    lock = str(tmp_path / "m.json.lock")
    Path(lock).write_text("stale")
    os.utime(lock, (1, 1))
    # waiter B checks the lock as stale, but waiter A takes it over and creates a fresh lock first
    real_rename = os.rename
    state = {"a_done": False}

    def rename_after_a(src, dst):
        if not state["a_done"] and src == lock:
            state["a_done"] = True
            batch._take_over_if_stale(lock)  # waiter A wins: stale lock removed...
            Path(lock).write_text("A's fresh lock")  # ...and A creates its own
        return real_rename(src, dst)

    import unittest.mock as mock
    with mock.patch.object(batch.os, "rename", rename_after_a):
        batch._take_over_if_stale(lock)  # waiter B now renames A's fresh lock: it must be handed back
    assert Path(lock).read_text() == "A's fresh lock"
    assert not [p for p in tmp_path.iterdir() if ".stale." in p.name]


# ------------------------------------------------------------ CLI
@pytest.fixture
def cli(monkeypatch, tmp_path):
    monkeypatch.setattr(comfy, "CONFIG", {"licenses_accepted": {}})
    rig = Rig(tmp_path)
    monkeypatch.setattr(comfy, "require_up", lambda: None)
    monkeypatch.setattr(comfy, "stage_input", rig.stage)
    monkeypatch.setattr(comfy, "submit", rig.submit)
    return rig


def _ns(tmp_path, job_list, **kw):
    f = tmp_path / "jobs.json"
    f.write_text(json.dumps(job_list), encoding="utf-8")
    d = dict(jobs=str(f), out=str(tmp_path / "out"), manifest=str(tmp_path / "m.json"), only=None, resume=False,
             front=False)
    d.update(kw)
    return argparse.Namespace(**d)


def test_cmd_batch_runs_and_uses_profile_style_defaults(cli, tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(comfy.CONFIG, "style_defaults", {"paint": "sdxl_base"})
    comfy.cmd_batch(_ns(tmp_path, [{"id": "a", "prompt": "p", "use": "paint", "size": [64, 64]}]))
    assert cli.submits == 1 and (tmp_path / "out" / "batch" / "a.png").is_file()
    assert "output" in capsys.readouterr().out


def test_cmd_batch_exits_1_when_a_job_failed(cli, tmp_path, monkeypatch):
    def boom(wf, out, label, front=False):
        raise SystemExit("generation failed")

    monkeypatch.setattr(comfy, "submit", boom)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_batch(_ns(tmp_path, [job(1)]))
    assert e.value.code == 1


def test_cmd_batch_exit_5_for_default_noobai(cli, tmp_path):
    with pytest.raises(SystemExit) as e:  # no model, no use -> noobai, which is not accepted
        comfy.cmd_batch(_ns(tmp_path, [{"id": "a", "prompt": "p", "size": [64, 64]}]))
    assert e.value.code == 5 and cli.submits == 0


def test_cmd_batch_out_must_be_a_folder_and_manifest_a_file(cli, tmp_path):
    jobs = [job(1)]
    (tmp_path / "afile").write_text("x")
    with pytest.raises(SystemExit, match="folder"):
        comfy.cmd_batch(_ns(tmp_path, jobs, out=str(tmp_path / "afile")))
    (tmp_path / "adir").mkdir()
    with pytest.raises(SystemExit, match="file"):
        comfy.cmd_batch(_ns(tmp_path, jobs, manifest=str(tmp_path / "adir")))
    with pytest.raises(SystemExit, match="json"):
        comfy.cmd_batch(_ns(tmp_path, jobs, manifest=str(tmp_path / "m.txt")))
    assert cli.submits == 0


def test_cmd_batch_bad_jobs_file_is_a_clear_exit(cli, tmp_path):
    with pytest.raises(SystemExit, match="duplicate"):
        comfy.cmd_batch(_ns(tmp_path, [job(1), job(1)]))
    with pytest.raises(SystemExit, match="not found"):
        comfy.cmd_batch(_ns(tmp_path, [job(1)], jobs=str(tmp_path / "missing.json")))


# ------------------------------------------------------------ final review: output lines, sizes
def test_batch_prints_one_output_line_per_job_for_a_file_that_exists(cli, tmp_path, capsys):
    comfy.cmd_batch(_ns(tmp_path, [job(1), job(2, batch="b2")]))
    lines = capsys.readouterr().out.splitlines()
    outs = [ln[len("output "):] for ln in lines if ln.startswith("output ")]
    assert outs == [str(tmp_path / "out" / "b1" / "j1.png"), str(tmp_path / "out" / "b2" / "j2.png")]
    assert all(Path(p).is_file() for p in outs)
    assert not any(ln.startswith("done in") for ln in lines)  # submit's own lines stay off the terminal

def test_load_jobs_rejects_ids_that_differ_only_by_case(tmp_path):
    """Windows file names ignore case: Hero.png and hero.png are one file (and one review thumbnail)."""
    f = tmp_path / "jobs.json"
    f.write_text(json.dumps([job(1, id="Hero"), job(2, id="hero")]), encoding="utf-8")
    with pytest.raises(ValueError, match="case"):
        batch.load_jobs(str(f))


def test_batch_stops_when_comfyui_is_gone_and_resume_finishes_it(tmp_path, capsys):
    up = [True]

    def crash(rig, wf):
        if rig.submits == 2:
            up[0] = False
            raise SystemExit("ComfyUI stopped while the job was running")

    def ready():
        if not up[0]:
            raise SystemExit("ComfyUI is not running")

    rig = Rig(tmp_path, on_submit=crash)
    jobs, out, manifest = [job(i) for i in (1, 2, 3, 4)], tmp_path / "out", tmp_path / "m.json"
    res = rig.run(jobs, out, manifest, ready=ready)
    assert res["done"] == ["j1"] and res["failed"] == ["j2", "j3", "j4"] and rig.submits == 2
    err = capsys.readouterr().err
    assert "2 job(s) not started" in err and "--resume" in err
    up[0] = True
    assert rig.run(jobs, out, manifest, ready=ready, resume=True)["done"] == ["j2", "j3", "j4"]


def test_batch_goes_on_after_one_failed_job_while_comfyui_is_up(tmp_path):
    def fail_second(rig, wf):
        if rig.submits == 2:
            raise SystemExit("generation failed")

    rig = Rig(tmp_path, on_submit=fail_second)
    res = rig.run([job(i) for i in (1, 2, 3)], tmp_path / "out", tmp_path / "m.json", ready=lambda: None)
    assert res["done"] == ["j1", "j3"] and res["failed"] == ["j2"]

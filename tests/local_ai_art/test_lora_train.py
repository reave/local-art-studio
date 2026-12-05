"""Resumable LoRA training, `lora stop` and `lora status` (Task 6). Every subprocess is patched: nothing here
starts the trainer, ComfyUI or a GPU. The one real child is a dummy Python sleeper that `stop` must kill."""
import argparse
import json
import shutil
import math
import os
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import pytest

import comfy
from lart_art.lora import captions, config, dataset, registry, train, trainer
from test_lora_captions import cfg, ds_dir, seed  # noqa: F401  (fixture and helpers)

REAL_IDENTITY = train.process_identity  # the rig replaces it; the identity and stop tests want the real one


def args(**kw):
    d = dict(action="train", file="hero", rest=[], by=None, said=None, share=0.6, vram=None, detach=False)
    d.update(kw)
    return argparse.Namespace(**d)


def code_of(exc):
    """sys.exit("message") is exit 1; sys.exit(N) is N."""
    c = exc.value.code
    return 1 if isinstance(c, str) else c


class FakeProc:
    def __init__(self, pid=4242, code=0, on_wait=None):
        self.pid, self.code, self.on_wait = pid, code, on_wait

    def wait(self):
        if self.on_wait:
            self.on_wait()
        return self.code


# What accelerate 1.15's save_state writes into a state folder, in its order: sd-scripts' save hook writes
# train_state.json first (accelerator.py:3740, train_network.py:1353), then save_accelerator_state writes the model,
# optimizer, scheduler and, last, the RNG states (checkpointing.py:108-160). Real trained states hold exactly these.
STATE_FILES = ("train_state.json", "model.safetensors", "optimizer.bin", "scheduler.bin", "random_states_0.pkl")


def write_state(folder, step, epoch=1, upto=None):
    """A state folder as accelerate writes it; `upto` stops after that many files (a save cut off by a stop)."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for f in STATE_FILES[:upto]:
        text = json.dumps({"current_epoch": epoch, "current_step": step}) if f == "train_state.json" else "x"
        (folder / f).write_text(text, encoding="utf-8")


def sd_scripts(rig, crash_at=None, per_epoch=100, during=None, cut_save_at=None):
    """A stand-in for sdxl_train_network.py at v0.12.3 that writes what the real one writes, where its TOML says:
    <name>-stepNNNNNNNN.safetensors and a <name>-stepNNNNNNNN-state folder (STATE_FILES) every save_every_n_steps
    (train_network.py:1671-1686; train_state.json holds current_step, 1353-1357), states older than
    save_last_n_steps_state removed (checkpoint_io.py:262-272), then <name>-state and <name>.safetensors at the end
    (1849-1863). On --resume it reads current_step S from the state (1371-1377), refuses S >= max_train_steps
    (1450-1453), skips S // per_epoch whole epochs and restarts its own step counter at 0 (1466-1473: no
    --skip_until_initial_step). crash_at ends it with exit 1 at that step of its own counter. cut_save_at ends it with
    exit 1 in the middle of the save at that step: the state folder has train_state.json and model.safetensors only.
    during(step, log) is called once at step `during[0]` of its own counter. Each file holds
    "<resumed-from>:<own step>"."""
    def run(argv, log):
        def go():
            toml = tomllib.loads(Path(argv[argv.index("--config_file") + 1]).read_text(encoding="utf-8"))
            out, name, total = Path(toml["output_dir"]), toml["output_name"], toml["max_train_steps"]
            every, keep = toml["save_every_n_steps"], toml["save_last_n_steps_state"]
            out.mkdir(parents=True, exist_ok=True)
            start = 0
            if "--resume" in argv:
                state = Path(argv[argv.index("--resume") + 1])
                if not all((state / f).is_file() for f in STATE_FILES):
                    return 1  # accelerate's load_state: FileNotFoundError on the missing file
                start = json.loads((state / "train_state.json").read_text(encoding="utf-8"))["current_step"]
                if not total > start:
                    return 1  # AssertionError: max_train_steps should be greater than initial step
            rig.runs.append(start)
            step = 0
            for epoch in range(start // per_epoch, math.ceil(total / per_epoch)):
                for _ in range(per_epoch):
                    step += 1
                    if during and step == during[0]:
                        during[1](step, log)
                    if step == crash_at:
                        return 1
                    if step % every == 0:
                        (out / f"{name}-step{step:08d}.safetensors").write_text(f"{start}:{step}", encoding="utf-8")
                        sd = out / f"{name}-step{step:08d}-state"
                        if step == cut_save_at:
                            write_state(sd, step, epoch + 1, upto=2)
                            return 1
                        write_state(sd, step, epoch + 1)
                        old = step - keep - 1
                        old -= old % every
                        if old > 0 and (out / f"{name}-step{old:08d}-state").exists():
                            import shutil
                            shutil.rmtree(out / f"{name}-step{old:08d}-state")
                    if step >= total:
                        break
                if step >= total:
                    break
            write_state(out / f"{name}-state", step)
            (out / f"{name}.safetensors").write_text(f"{start}:{step}", encoding="utf-8")
            return 0

        class P:
            pid = rig.pid

            def wait(self):
                return go()
        return P()
    return run


def offline_machine(monkeypatch, vram=32 * 2**30, ram=64 * 2**30):
    """No ComfyUI, no game, a fixed PC: the gate reads none of the live machine's state. `comfy.call` is what
    _check_tier asks first (/system_stats), so it must fail like a ComfyUI that is not answering instead of reaching
    127.0.0.1:8188; a test that wants ComfyUI answering patches comfy.call again after this."""
    def not_answering(path, body=None, timeout=60):
        raise OSError("ComfyUI is not answering (test)")
    monkeypatch.setattr(comfy, "is_up", lambda: False)
    monkeypatch.setattr(comfy, "call", not_answering)
    monkeypatch.setattr(comfy, "gpu_apps", lambda: [])
    monkeypatch.setattr(comfy, "_read_vram_smi", lambda: vram)
    monkeypatch.setattr(comfy, "_read_ram", lambda: ram)


@pytest.fixture
def rig(cfg, monkeypatch, capsys):
    """An approved, built dataset, a trainer that passes its check, no ComfyUI, no game, and a recording _spawn."""
    seed(cfg, base="sdxl_base", prompts=["a", "b", "c"])
    captions.build(cfg, "hero")
    config.approve(cfg, "hero", "Pat", "yes train it")
    p = trainer.paths(cfg)
    (p.sd_scripts / "env").mkdir(parents=True)
    p.env_python.write_bytes(b"")
    (p.sd_scripts / trainer.TRAIN_SCRIPT).write_text("", encoding="utf-8")
    out = Path(cfg["stack_dir"]) / "models" / "loras" / "hero"

    class Rig:
        calls = []
        runs = []  # the step each sd_scripts run resumed from (0 = fresh)
        freed = []
        code = 0
        pid = 4242
        out_dir = out
        procs = []  # process names "running"
        seen_pid = None
        write_final = True

    r = Rig()
    r.cfg = cfg

    r.sim = None  # set to sd_scripts(...) for a trainer that writes checkpoints and states like the real one

    def spawn(argv, env, cwd, log):
        r.calls.append({"argv": list(argv), "env": dict(env), "cwd": str(cwd), "log": str(log)})
        if r.sim:
            return r.sim(argv, log)
        out.mkdir(parents=True, exist_ok=True)

        def wrote():
            rec = train.read_record(train.pid_file(cfg, "hero"))
            r.seen_pid = str(rec["pid"]) if rec else None
            if r.code == 0 and r.write_final:
                (out / "hero.safetensors").write_bytes(b"lora")
        return FakeProc(r.pid, r.code, on_wait=wrote)

    # These tests are about the resume machinery, not the step arithmetic (test_lora_config.py has that): pin the
    # plan to the numbers the fakes below are written for (1,800 steps, a save and a state every 500, 1,000 kept).
    real_plan = config.training_plan
    monkeypatch.setattr(config, "training_plan", lambda c, n, steps=None: {
        **real_plan(c, n, steps), "steps": steps or real_plan(c, n)["override"] or 1800, "save_every": 500,
        "keep_state": 1000})
    r.real_plan = real_plan
    monkeypatch.setattr(train, "_spawn", spawn)
    monkeypatch.setattr(train, "running_processes", lambda: set(r.procs))
    monkeypatch.setattr(trainer, "check", lambda c, run=None: [])
    offline_machine(monkeypatch)
    monkeypatch.setattr(comfy, "cmd_free", lambda a: r.freed.append(1))
    r.alive = {}  # pid -> (creation time, image) of the "live" processes
    monkeypatch.setattr(train, "process_identity", lambda pid: r.alive.get(int(pid)))
    capsys.readouterr()
    return r


def train_ok(rig, **kw):
    comfy.cmd_lora(args(**kw))
    return rig.calls[-1]


# ------------------------------------------------------------ refusals
def test_no_approval_refuses_with_exit_1(cfg, rig):
    meta = dataset.load_meta(cfg, "hero")
    del meta["approval"]
    dataset._write_json(ds_dir(cfg) / "meta.json", meta)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args())
    assert code_of(e) == 1 and "approve" in str(e.value.code)
    assert rig.calls == []


def test_approval_for_an_old_hash_refuses_with_exit_1(cfg, rig):
    next((ds_dir(cfg) / "img").glob("*/*.txt")).write_text("re-captioned after approval", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args())
    assert code_of(e) == 1 and "approve" in str(e.value.code)
    assert rig.calls == []


def test_unbuilt_or_unknown_dataset_is_exit_1(cfg, rig):
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args(file="nope"))
    assert code_of(e) == 1


def test_broken_trainer_is_exit_2_with_the_problems(cfg, rig, monkeypatch, capsys):
    monkeypatch.setattr(trainer, "check", lambda c, run=None: ["torch cannot see CUDA", "second problem"])
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args())
    assert code_of(e) == 2 and rig.calls == []
    err = capsys.readouterr().err
    assert "torch cannot see CUDA" in err and "second problem" in err and "Install-Stack.ps1" in err


def test_a_listed_game_running_refuses_and_the_apps_line_is_printed(cfg, rig, monkeypatch, capsys):
    cfg["games"] = ["Game.exe"]
    rig.procs = ["game.EXE", "explorer.exe"]  # names compare case-insensitively
    monkeypatch.setattr(comfy, "gpu_apps", lambda: ["game.exe"])
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args())
    assert code_of(e) == 1 and "game.exe" in str(e.value.code).lower() and rig.calls == []
    assert "other GPU apps" in capsys.readouterr().out


def test_no_game_running_still_prints_the_apps_line(cfg, rig, capsys):
    cfg["games"] = ["game.exe"]
    train_ok(rig)
    assert "other GPU apps (look for a game here before generating): none detected" in capsys.readouterr().out


def test_a_busy_comfyui_queue_refuses(cfg, rig, monkeypatch):
    monkeypatch.setattr(comfy, "is_up", lambda: True)
    stats = {"system": {"ram_total": 64 * 2**30}, "devices": [{"vram_total": 32 * 2**30}]}
    monkeypatch.setattr(comfy, "call", lambda path, body=None, timeout=60:
                        {"queue_running": [1], "queue_pending": []} if path == "/queue" else stats)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args())
    assert code_of(e) == 1 and rig.calls == [] and rig.freed == []


def test_below_the_training_tier_is_exit_3(cfg, rig, monkeypatch):
    monkeypatch.setattr(comfy, "is_up", lambda: True)

    def call(path, body=None, timeout=60):
        if path == "/queue":
            return {"queue_running": [], "queue_pending": []}
        return {"system": {"ram_total": 64 * 2**30}, "devices": [{"vram_total": 8 * 2**30}]}
    monkeypatch.setattr(comfy, "call", call)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args())
    assert code_of(e) == 3 and rig.calls == []


def test_restricted_base_needs_its_licence_accepted_exit_5(cfg, tmp_path, monkeypatch, capsys):
    seed(cfg, base="noobai", prompts=["a", "b", "c"])
    captions.build(cfg, "hero")
    config.approve(cfg, "hero", "Pat", "yes")
    monkeypatch.setattr(trainer, "check", lambda c, run=None: [])
    offline_machine(monkeypatch)
    monkeypatch.setattr(train, "running_processes", lambda: set())
    spawned = []
    monkeypatch.setattr(train, "_spawn", lambda *a: spawned.append(a))
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args())
    assert code_of(e) == 5 and spawned == []
    assert "license accept noobai" in capsys.readouterr().err


def test_a_run_already_going_is_refused(cfg, rig, monkeypatch):
    rig.alive[999] = (111, "python.exe")
    train.write_record(train.pid_file(cfg, "hero"), {"pid": 999, "created": 111, "image": "python.exe", "dataset": "hero"})
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args())
    assert code_of(e) == 1 and "lora stop" in str(e.value.code) and rig.calls == []


# ------------------------------------------------------------ the launch
def test_exact_command_line_environment_and_working_directory(cfg, rig):
    call = train_ok(rig)
    p = trainer.paths(cfg)
    toml = ds_dir(cfg) / "config" / "hero.toml"
    assert call["argv"] == [str(p.env_python), "-m", "accelerate.commands.launch", "--num_cpu_threads_per_process", "4",
                            "--mixed_precision", "bf16", "sdxl_train_network.py", "--config_file", str(toml)]
    assert call["cwd"] == str(p.sd_scripts)
    assert call["env"]["PYTHONIOENCODING"] == "utf-8" and call["env"]["HF_HUB_OFFLINE"] == "1"
    assert call["env"]["PYTHONDONTWRITEBYTECODE"] == "1"  # nothing written into the shared sd-scripts checkout
    assert call["log"] == str(ds_dir(cfg) / "train.log")


def test_the_toml_is_always_regenerated_never_hand_edited(cfg, rig):
    config.write(cfg, "hero", vram_gb=32)
    toml = ds_dir(cfg) / "config" / "hero.toml"
    toml.write_text("max_train_steps = 1\n", encoding="utf-8")
    train_ok(rig)
    text = toml.read_text(encoding="utf-8")
    assert "max_train_steps = 1800" in text and "max_train_steps = 1\n" not in text
    assert "gradient_checkpointing = false" in text  # the rig reports 32 GB from nvidia-smi


def test_vram_from_comfyui_is_used_for_the_config_and_models_are_freed(cfg, rig, monkeypatch):
    monkeypatch.setattr(comfy, "is_up", lambda: True)

    def call(path, body=None, timeout=60):
        if path == "/queue":
            return {"queue_running": [], "queue_pending": []}
        return {"system": {"ram_total": 64 * 2**30}, "devices": [{"vram_total": 32 * 2**30}]}
    monkeypatch.setattr(comfy, "call", call)
    train_ok(rig)
    assert "gradient_checkpointing = false" in (ds_dir(cfg) / "config" / "hero.toml").read_text(encoding="utf-8")
    assert rig.freed == [1]


def test_nothing_to_free_when_comfyui_is_down(cfg, rig):
    train_ok(rig)
    assert rig.freed == []


def crash(rig, at):
    """One run of the sd_scripts stand-in that dies at step `at` of its own counter (exit 1 from lora train)."""
    rig.sim = sd_scripts(rig, crash_at=at)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args())
    assert code_of(e) == 1
    rig.sim = sd_scripts(rig)


def saved(rig, what="steps"):
    out = rig.out_dir
    if what == "steps":
        return {n: (out / f).read_text(encoding="utf-8") for n, f in registry.steps("hero", out.parent.parent)}
    return sorted(d.name for d in out.iterdir() if d.is_dir())


def test_a_crashed_run_resumes_from_its_newest_state_without_a_new_approval(cfg, rig):
    crash(rig, 1200)
    assert saved(rig, "dirs") == ["hero-step00000500-state", "hero-step00001000-state"]
    assert config.approved(cfg, "hero")
    call = train_ok(rig)
    assert call["argv"][-2:] == ["--resume", str(rig.out_dir / "hero-step00001000-state")]
    assert rig.runs == [0, 1000]
    assert json.loads((Path(cfg["stack_dir"]) / "training" / "timing.jsonl").read_text().splitlines()[-1])["resumed"] is True


# ------------------------------------------------------------ C1: fresh or resume, from the run's own record
def test_a_changed_dataset_starts_fresh_clears_the_states_and_keeps_the_main_until_it_succeeds(cfg, rig, capsys):
    rig.sim = sd_scripts(rig)
    train_ok(rig)
    import lart_art.lora.evaluate as evaluate
    evaluate.pick(cfg, "hero", 500)
    old_hash = captions.dataset_hash(cfg, "hero")
    picked_main = (rig.out_dir / "hero.safetensors").read_text(encoding="utf-8")
    next((ds_dir(cfg) / "img").glob("*/*.txt")).write_text("zkhero, re-captioned", encoding="utf-8")
    config.approve(cfg, "hero", "Pat", "yes the new captions")
    seen = {}

    def look(step, log):
        seen["files"] = saved(rig)
        seen["main"] = (rig.out_dir / "hero.safetensors").read_text(encoding="utf-8")
        seen["lora"] = registry.load("hero", rig.out_dir.parent.parent)
        seen["dirs"] = saved(rig, "dirs")
    rig.sim = sd_scripts(rig, crash_at=700, during=(1, look))
    with pytest.raises(SystemExit):
        comfy.cmd_lora(args())
    assert "--resume" not in rig.calls[-1]["argv"]
    assert seen["files"] == {} and seen["dirs"] == []  # every old state and step file went before the fresh start
    assert seen["main"] == picked_main and seen["lora"].picked_step == 500  # the old pick still works meanwhile
    assert not (rig.out_dir / "hero-final.safetensors").exists()
    status, _ = train.states(cfg, "hero")
    assert status.startswith("stopped, newest state hero-step00000500-state"), status  # not "trained"
    rig.sim = sd_scripts(rig)
    train_ok(rig)  # the same changed set resumes: no new approval
    assert rig.calls[-1]["argv"][-2:] == ["--resume", str(rig.out_dir / "hero-step00000500-state")]
    lo = registry.load("hero", rig.out_dir.parent.parent)
    assert lo.picked_step is None and lo.dataset_hash == captions.dataset_hash(cfg, "hero") != old_hash


def test_success_deletes_the_states_and_records_the_hash_the_run_started_from(cfg, rig):
    start = captions.dataset_hash(cfg, "hero")

    def edit(step, log):  # an edit while it trains: the LoRA was still trained from the set as it was at the start
        next((ds_dir(cfg) / "img").glob("*/*.txt")).write_text("zkhero, edited mid-run", encoding="utf-8")
    rig.sim = sd_scripts(rig, during=(900, edit))
    train_ok(rig)
    assert saved(rig, "dirs") == []  # unresumable after a finished run, and about 2 GB
    assert sorted(saved(rig)) == [500, 1000, 1500]
    lo = registry.load("hero", rig.out_dir.parent.parent)
    assert lo.dataset_hash == start != captions.dataset_hash(cfg, "hero")
    assert json.loads((rig.out_dir / "hero-run.json").read_text(encoding="utf-8"))["status"] == "finished"


def test_the_same_set_and_settings_as_the_finished_lora_are_refused(cfg, rig, monkeypatch):
    rig.sim = sd_scripts(rig)
    train_ok(rig)
    n = len(rig.calls)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args())
    assert code_of(e) == 1 and "already trained from this exact set" in str(e.value.code)
    monkeypatch.setattr(train, "_run_launcher", lambda cmd: pytest.fail("must not launch"))
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args(detach=True))
    assert code_of(e) == 1 and "already trained from this exact set" in str(e.value.code)
    assert len(rig.calls) == n


def test_changed_steps_change_the_digest_so_a_finished_run_trains_again(cfg, rig):
    """The steps come from the dataset size (or --steps), so they are part of the settings digest: a LoRA finished
    under other steps is not "already trained", and trains again from step 0 into the same folder."""
    rig.sim = sd_scripts(rig)
    train_ok(rig)
    assert rig.runs == [0]
    old = train.settings_digest(registry.load("hero", rig.out_dir.parent.parent).trained["settings"])
    config.set_steps_override(cfg, "hero", 1300)  # what `lora config hero --steps 1300` saves
    train_ok(rig)
    assert rig.runs == [0, 0] and "max_train_steps = 1300" in (ds_dir(cfg) / "config" / "hero.toml").read_text(encoding="utf-8")
    lo = registry.load("hero", rig.out_dir.parent.parent)
    assert lo.trained["settings"]["max_train_steps"] == 1300 and train.settings_digest(lo.trained["settings"]) != old
    with pytest.raises(SystemExit) as e:  # and now the new settings are the finished ones
        comfy.cmd_lora(args())
    assert "already trained from this exact set" in str(e.value.code)


def test_an_unfinished_run_under_old_steps_starts_fresh_not_resumed(cfg, rig):
    crash(rig, 1200)
    config.set_steps_override(cfg, "hero", 1300)
    train_ok(rig)
    assert "--resume" not in rig.calls[-1]["argv"] and rig.runs == [0, 0]


def test_train_steps_is_refused_and_nothing_starts(cfg, rig):
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args(steps=300))
    assert code_of(e) == 1 and "lora config NAME --steps" in str(e.value.code) and rig.calls == []
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args(steps=300, detach=True))
    assert code_of(e) == 1 and rig.calls == []


def test_train_prints_the_plan_and_warns_about_a_stale_override(cfg, rig, capsys):
    rig.sim = sd_scripts(rig)
    train_ok(rig)
    out = capsys.readouterr().out
    assert "steps per epoch" in out and "save every" in out
    config.set_steps_override(cfg, "hero", 500)
    folder = next((ds_dir(cfg) / "img").glob("*/"))
    shutil.copy(next(folder.glob("*.png")), folder / "extra.png")
    config.approve(cfg, "hero", "Pat", "yes")
    capsys.readouterr()
    config.write(cfg, "hero")
    meta = dataset.load_meta(cfg, "hero")
    meta["steps_override_images"] = 3  # set when the set had 3 images
    dataset._write_json(ds_dir(cfg) / "meta.json", meta)
    train_ok(rig)
    cap = capsys.readouterr()
    assert "(override; the dataset suggests" in cap.out
    assert "steps override 500 was set for 3 images; the set now has 4" in cap.err and "--steps auto" in cap.err


def test_a_small_keep_goes_through_run_and_prunes_old_states(cfg, rig, monkeypatch):
    """With the real plan (not the 1800/500/1000 pin): 600 steps saved every 150 keeps 300 steps of state, so a
    state planted at step 100 beside 150/300/450 goes at the next run's start, where keep = 1000 would have kept it."""
    monkeypatch.setattr(config, "training_plan", rig.real_plan)
    config.set_steps_override(cfg, "hero", 600)
    toml, _ = config.write(cfg, "hero")
    text = Path(toml).read_text(encoding="utf-8")
    assert "save_every_n_steps = 150" in text and "save_last_n_steps_state = 300" in text
    rig.sim = sd_scripts(rig, crash_at=460)
    with pytest.raises(SystemExit):
        comfy.cmd_lora(args())
    assert saved(rig, "dirs") == ["hero-step00000150-state", "hero-step00000300-state", "hero-step00000450-state"]
    write_state(rig.out_dir / "hero-step00000100-state", 100)
    seen = []
    rig.sim = sd_scripts(rig, during=(1, lambda step, log: seen.append(sorted(p.name for p in rig.out_dir.glob("*-state")))))
    train_ok(rig)
    assert rig.runs[-1] == 450 and seen and "hero-step00000100-state" not in seen[0] and "hero-step00000150-state" in seen[0]


def test_a_run_that_died_after_its_last_state_resumes_from_the_one_before(cfg, rig):
    crash(rig, 1200)  # states 500 and 1000 of 1800 steps
    write_state(rig.out_dir / "hero-step00001800-state", 1800)  # saved at the last step, then died before the final save
    call = train_ok(rig)
    assert call["argv"][-2:] == ["--resume", str(rig.out_dir / "hero-step00001000-state")]


def test_a_finished_state_is_never_resumed(cfg, rig):
    """A folder from an older run: every state saved, the final <name>-state too, and no record of this tool's."""
    out = rig.out_dir
    for d, step in (("hero-step00001500-state", 1500), ("hero-state", 1800)):
        write_state(out / d, step)
    rig.sim = sd_scripts(rig)
    train_ok(rig)
    assert "--resume" not in rig.calls[-1]["argv"] and rig.runs == [0]


@pytest.mark.parametrize("problem", ["final state", "at the last step", "finished record", "other settings",
                                     "other base"])
def test_resume_needs_a_matching_unfinished_record_and_a_state_before_the_end(cfg, rig, problem):
    crash(rig, 1200)
    out, rec_file = rig.out_dir, rig.out_dir / "hero-run.json"
    rec = json.loads(rec_file.read_text(encoding="utf-8"))
    if problem == "final state":
        (out / "hero-state").mkdir()
    elif problem == "at the last step":
        for st in ("hero-step00000500-state", "hero-step00001000-state"):  # no state below the last step is left
            (out / st / "train_state.json").write_text('{"current_step": 1800}', encoding="utf-8")
    elif problem == "finished record":
        rec["status"] = "finished"
    elif problem == "other settings":
        rec["settings_digest"] = "0" * 64
    else:
        rec["base"] = "noobai"
    rec_file.write_text(json.dumps(rec), encoding="utf-8")
    train_ok(rig)
    assert "--resume" not in rig.calls[-1]["argv"] and rig.runs == [0, 0]


def test_a_crash_before_the_first_state_reruns_from_step_0(cfg, rig):
    crash(rig, 300)
    status, _ = train.states(cfg, "hero")
    assert "before its first saved state" in status and "lora train hero" in status
    train_ok(rig)
    assert "--resume" not in rig.calls[-1]["argv"]


# ------------------------------------------------------------ F1: a save cut off by a stop or a crash
@pytest.mark.parametrize("missing", ["model.safetensors", "optimizer.bin", "scheduler.bin", "random_states_0.pkl"])
def test_newest_state_skips_a_state_missing_a_file_and_warns_naming_it(cfg, rig, capsys, missing):
    out = rig.out_dir
    write_state(out / "hero-step00000500-state", 500)
    write_state(out / "hero-step00001000-state", 1000)
    (out / "hero-step00001000-state" / missing).unlink()
    assert train.newest_state(out, "hero") == out / "hero-step00000500-state"
    assert train.newest_state(out, "hero", warn=True) == out / "hero-step00000500-state"
    err = capsys.readouterr().err
    assert "hero-step00001000-state" in err and missing in err and "incomplete" in err


def test_an_empty_state_file_is_incomplete_too(cfg, rig):
    write_state(rig.out_dir / "hero-step00000500-state", 500)
    (rig.out_dir / "hero-step00000500-state" / "random_states_0.pkl").write_bytes(b"")
    assert train.newest_state(rig.out_dir, "hero") is None


def test_a_save_cut_off_by_a_stop_resumes_from_the_last_complete_state(cfg, rig, capsys):
    """accelerate writes train_state.json first and random_states_0.pkl last: a stop in between left a state that
    load_state cannot read. Resuming from it would fail on every run; the one before it is used instead."""
    rig.sim = sd_scripts(rig, cut_save_at=1500)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args())
    assert "Resume from the newest state" in str(e.value.code)
    # the run's own failure path deletes the cut-off state and says so
    assert saved(rig, "dirs") == ["hero-step00000500-state", "hero-step00001000-state"]
    assert "hero-step00001500-state" in capsys.readouterr().err
    rig.sim = sd_scripts(rig)
    train_ok(rig)
    assert rig.calls[-1]["argv"][-2:] == ["--resume", str(rig.out_dir / "hero-step00001000-state")]
    assert rig.runs == [0, 1000]
    assert saved(rig) == {500: "0:500", 1000: "0:1000", 1500: "1000:500"}


def test_a_cut_off_state_left_by_a_killed_process_is_skipped_on_the_next_run(cfg, rig, capsys):
    """Nothing of comfy.py's ran after the cut (a reboot, taskkill of the wrapper): the next run skips the state."""
    crash(rig, 1200)  # states at 500 and 1000
    write_state(rig.out_dir / "hero-step00001500-state", 1500, upto=2)
    assert train.plan(cfg, "hero", train._settings(ds_dir(cfg) / "config" / "hero.toml"))[1] == 1000
    assert "hero-step00001500-state" in capsys.readouterr().err
    train_ok(rig)
    assert rig.calls[-1]["argv"][-2:] == ["--resume", str(rig.out_dir / "hero-step00001000-state")]
    assert rig.runs == [0, 1000]
    assert "hero-step00001500-state" in capsys.readouterr().err


def test_only_incomplete_states_mean_a_fresh_run(cfg, rig):
    rig.sim = sd_scripts(rig, cut_save_at=500)
    with pytest.raises(SystemExit):
        comfy.cmd_lora(args())
    status, _ = train.states(cfg, "hero")
    assert "before its first saved state" in status, status
    rig.sim = sd_scripts(rig)
    train_ok(rig)
    assert "--resume" not in rig.calls[-1]["argv"] and rig.runs == [0, 0]


def test_stop_reports_the_newest_complete_state(cfg, rig, capsys):
    write_state(rig.out_dir / "hero-step00000500-state", 500)
    write_state(rig.out_dir / "hero-step00001000-state", 1000, upto=2)
    was, state = train.stop(cfg, "hero")
    assert not was and state == rig.out_dir / "hero-step00000500-state"
    assert "hero-step00001000-state" in capsys.readouterr().err


def test_a_locked_file_in_the_fresh_cleanup_is_named_in_a_warning(cfg, rig, monkeypatch, capsys):
    rig.out_dir.mkdir(parents=True)
    locked = rig.out_dir / "hero-step00000500.safetensors"
    locked.write_bytes(b"old")
    real = Path.unlink

    def unlink(self, *a, **k):
        if self.name == locked.name:
            raise PermissionError(13, "in use")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "unlink", unlink)
    train_ok(rig)
    err = capsys.readouterr().err
    assert "warning" in err and str(locked) in err


# ------------------------------------------------------------ I1: checkpoints named by the real step after a resume
def test_a_resumed_run_names_its_checkpoints_by_the_real_step(cfg, rig):
    crash(rig, 1200)
    train_ok(rig)
    # sd-scripts' own counter restarted at 0, so it wrote "-step00000500" at real step 1500 and "hero" at 1800
    assert saved(rig) == {500: "0:500", 1000: "0:1000", 1500: "1000:500"}
    assert not [d for d in rig.out_dir.iterdir() if d.is_dir()]  # no state and no resume folder left
    lo = registry.load("hero", rig.out_dir.parent.parent)
    assert lo.trained["steps"] == 1800


def test_a_second_resume_continues_from_the_real_step(cfg, rig):
    crash(rig, 1200)  # states at 500 and 1000
    crash(rig, 600)  # resumed from 1000; its own step 500 is real step 1500
    assert saved(rig, "dirs")[-1] == "hero-step00001500-state"
    state = json.loads((rig.out_dir / "hero-step00001500-state" / "train_state.json").read_text(encoding="utf-8"))
    assert state["current_step"] == 1500
    train_ok(rig)
    assert rig.calls[-1]["argv"][-2:] == ["--resume", str(rig.out_dir / "hero-step00001500-state")]
    assert rig.runs == [0, 1000, 1500]
    assert saved(rig) == {500: "0:500", 1000: "0:1000", 1500: "1000:500"}


def test_status_shows_the_real_step_of_a_resumed_run(cfg, rig):
    crash(rig, 1200)
    rig.alive[rig.pid] = (1, "python.exe")
    seen = {}

    def look(step, log):
        with open(log, "a", encoding="utf-8") as f:
            f.write(TQDM.replace("810/1800", f"{step}/1800") + "\n")
        seen["status"] = train.states(cfg, "hero")[0]
    rig.sim = sd_scripts(rig, during=(300, look))
    train_ok(rig)
    assert seen["status"] == "training at step 1300/1800"


def test_status_during_resume_start_up_does_not_add_the_offset_to_the_last_runs_step(cfg, rig):
    """F3: the crashed run's last tqdm line is still in train.log while the resumed run starts up."""
    crash(rig, 1200)
    with open(ds_dir(cfg) / "train.log", "a", encoding="utf-8") as f:
        f.write(TQDM.replace("810/1800", "1200/1800") + "\n")
    rig.alive[rig.pid] = (1, "python.exe")
    seen = {}
    rig.sim = sd_scripts(rig, during=(1, lambda step, log: seen.update(status=train.states(cfg, "hero")[0])))
    train_ok(rig)
    assert seen["status"] == "training (starting up)", seen["status"]  # not "training at step 2200/1800"


def test_log_progress_reads_only_the_text_after_the_last_start_line(tmp_path):
    log = tmp_path / "train.log"
    old = TQDM.replace("810/1800", "1200/1800")
    log.write_text(f"2026-11-28T10:00:00 start hero\n{old}\n2026-11-28T11:00:00 start hero\n", encoding="utf-8")
    assert train._log_progress(log, "hero")[:2] == (None, None)
    with open(log, "a", encoding="utf-8") as f:
        f.write(TQDM.replace("810/1800", "40/1800") + "\n")
    assert train._log_progress(log, "hero")[:2] == (40, 1800)
    log.write_text(f"{old}\n2026-11-28T11:00:00 start heroine\n", encoding="utf-8")  # another name, or no start line
    assert train._log_progress(log, "hero")[:2] == (1200, 1800)


def test_a_resume_left_half_done_by_a_killed_process_is_finished_on_the_next_run(cfg, rig):
    """The process that ran comfy lora train died with the trainer (taskkill /T of the wrapper, a reboot), so the
    resumed run's files were never renamed. The next run renames them and resumes from the real step."""
    class Killed(BaseException):
        """comfy.py itself ends here, as under taskkill /F: none of its own code after this point runs."""

    def die(step, log):
        raise Killed()
    crash(rig, 1200)
    rig.sim = sd_scripts(rig, during=(600, die))  # its own step 500 (real 1500) is saved first
    with pytest.raises(Killed):
        comfy.cmd_lora(args())
    assert [d.name for d in rig.out_dir.iterdir() if d.name.startswith(".resume")] == [".resume-step00001000"]
    status, _ = train.states(cfg, "hero")
    assert "resume: comfy lora train hero" in status
    rig.sim = sd_scripts(rig)
    train_ok(rig)
    assert rig.runs == [0, 1000, 1500]
    assert saved(rig) == {500: "0:500", 1000: "0:1000", 1500: "1000:500"}


def test_a_file_that_cannot_be_moved_keeps_the_resume_folder_and_the_next_run_moves_it(cfg, rig, monkeypatch, capsys):
    """F4: the warning said the file was left in the resume folder, which was deleted right after."""
    crash(rig, 1200)
    real = os.replace
    stuck = {"on": True}

    def replace(src, dst):
        if stuck["on"] and Path(src).name == "hero-step00000500.safetensors" and Path(src).parent.name.startswith(".resume"):
            raise PermissionError(13, "in use")
        return real(src, dst)
    monkeypatch.setattr(train.os, "replace", replace)
    capsys.readouterr()
    train_ok(rig)
    resume = rig.out_dir / ".resume-step00001000"
    assert (resume / "hero-step00000500.safetensors").read_text(encoding="utf-8") == "1000:500"  # not lost
    err = capsys.readouterr().err
    assert "hero-step00000500.safetensors" in err and str(resume) in err and "kept" in err
    stuck["on"] = False
    with pytest.raises(SystemExit) as e:  # the next run moves it first, then finds nothing left to train
        comfy.cmd_lora(args())
    assert "already trained" in str(e.value.code)
    assert not resume.exists() and saved(rig)[1500] == "1000:500"


def test_no_state_means_no_resume_flag(cfg, rig):
    assert "--resume" not in train_ok(rig)["argv"]


def test_timing_line_and_registry_after_training(cfg, rig):
    train_ok(rig)
    line = json.loads((Path(cfg["stack_dir"]) / "training" / "timing.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert set(line) == {"name", "minutes", "resumed", "steps", "finished"}
    assert line["name"] == "hero" and line["resumed"] is False and line["steps"] == 1800
    meta = json.loads((rig.out_dir / registry.META).read_text(encoding="utf-8"))
    assert meta["picked_step"] is None and meta["source"] == "trained" and meta["base"] == "sdxl_base"
    assert meta["trained"]["steps"] == 1800 and "minutes" in meta["trained"]
    assert meta["trained"]["settings"]["learning_rate"] == 2e-4 and meta["triggers"] == ["zkhero"]
    assert meta["dataset_hash"] == captions.dataset_hash(cfg, "hero")
    lo = registry.load("hero", Path(cfg["stack_dir"]) / "models")
    assert lo.picked_step is None
    assert not train.pid_file(cfg, "hero").exists()


def test_a_restricted_base_is_inherited(cfg, rig, monkeypatch):
    meta = dataset.load_meta(cfg, "hero")
    meta["base"] = "noobai"
    dataset._write_json(ds_dir(cfg) / "meta.json", meta)
    cfg["licenses_accepted"] = {"noobai": "2026-11-28"}
    config.approve(cfg, "hero", "Pat", "yes")
    train_ok(rig)
    assert json.loads((rig.out_dir / registry.META).read_text(encoding="utf-8"))["commercial_output"] == "restricted"


def test_a_failed_run_is_exit_1_keeps_state_and_writes_nothing_else(cfg, rig):
    rig.code = 3
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args())
    assert code_of(e) == 1 and "train.log" in str(e.value.code) and "lora train hero" in str(e.value.code)
    assert not (Path(cfg["stack_dir"]) / "training" / "timing.jsonl").exists()
    assert not (rig.out_dir / registry.META).exists()
    assert not train.pid_file(cfg, "hero").exists()


def test_the_trainer_pid_is_recorded_while_running_and_removed_after(cfg, rig):
    train_ok(rig)
    assert rig.seen_pid == "4242"
    assert not train.pid_file(cfg, "hero").exists()


# ------------------------------------------------------------ detach
def test_detach_starts_train_lora_ps1_in_a_fresh_process(cfg, rig, monkeypatch, capsys):
    launched = []
    monkeypatch.setattr(train, "_run_launcher", lambda cmd: launched.append(cmd) or 0)
    comfy.cmd_lora(args(detach=True))
    assert rig.calls == []  # nothing trained in this process
    (cmd,) = launched
    assert cmd[0].lower().endswith(("powershell.exe", "powershell")) and "-File" in cmd
    assert Path(cmd[cmd.index("-File") + 1]).name == "Train-Lora.ps1"
    assert cmd[cmd.index("-Name") + 1] == "hero" and "-Detach" in cmd
    assert Path(cmd[cmd.index("-PidFile") + 1]) == train.pid_file(cfg, "hero")
    assert Path(cmd[cmd.index("-Comfy") + 1]).name == "comfy.py"
    assert "lora stop hero" in capsys.readouterr().out


def test_detach_still_refuses_without_approval(cfg, rig, monkeypatch):
    meta = dataset.load_meta(cfg, "hero")
    del meta["approval"]
    dataset._write_json(ds_dir(cfg) / "meta.json", meta)
    monkeypatch.setattr(train, "_run_launcher", lambda cmd: pytest.fail("must not launch"))
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args(detach=True))
    assert code_of(e) == 1


# ------------------------------------------------------------ stop
def _sleeper():
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])


def test_stop_kills_the_recorded_process_tree_and_keeps_the_state(cfg, rig, monkeypatch, capsys):
    monkeypatch.setattr(train, "process_identity", REAL_IDENTITY)  # real creation time, image name and taskkill
    child = _sleeper()
    try:
        out = rig.out_dir
        write_state(out / "hero-step00000500-state", 500)
        train.write_record(train.pid_file(cfg, "hero"), train.make_record(child.pid, dataset="hero"))
        assert train.record_live(train.read_record(train.pid_file(cfg, "hero")))
        comfy.cmd_lora(args(action="stop"))
        assert child.wait(timeout=15) is not None
        assert not train.pid_file(cfg, "hero").exists()
        assert (out / "hero-step00000500-state").is_dir()
        text = capsys.readouterr().out
        assert "lora train hero" in text and "hero-step00000500-state" in text
    finally:
        if child.poll() is None:
            child.kill()


def test_stop_does_not_kill_an_unrelated_process_that_has_the_recorded_pid(cfg, rig, monkeypatch, capsys):
    monkeypatch.setattr(train, "process_identity", REAL_IDENTITY)
    child = _sleeper()
    try:
        rec = train.make_record(child.pid, dataset="hero")
        rec["created"] += 12345  # the PID was recycled: this is a different process than the one recorded
        train.write_record(train.pid_file(cfg, "hero"), rec)
        comfy.cmd_lora(args(action="stop"))
        assert child.poll() is None  # still alive: nothing was killed
        assert not train.pid_file(cfg, "hero").exists()  # the stale record is gone
        assert "not training" in capsys.readouterr().out
    finally:
        child.kill()


def test_a_wrong_image_name_is_also_stale(cfg, rig, monkeypatch):
    monkeypatch.setattr(train, "process_identity", REAL_IDENTITY)
    child = _sleeper()
    try:
        rec = train.make_record(child.pid, dataset="hero")
        rec["image"] = "explorer.exe"
        assert not train.record_live(rec)
        assert train.record_live(train.make_record(child.pid))
    finally:
        child.kill()


def test_running_and_status_treat_a_recycled_pid_as_stale(cfg, rig, monkeypatch, capsys):
    rig.alive[321] = (999, "other.exe")  # alive, but not what was recorded
    train.write_record(train.pid_file(cfg, "hero"), {"pid": 321, "created": 111, "image": "python.exe", "dataset": "hero"})
    assert train.running(cfg) == []
    assert not train.pid_file(cfg, "hero").exists()


def test_stop_with_nothing_running_says_so(cfg, rig, capsys):
    comfy.cmd_lora(args(action="stop"))
    assert "not training" in capsys.readouterr().out


def test_stop_cleans_a_stale_pid_file(cfg, rig, capsys):
    train.write_record(train.pid_file(cfg, "hero"), {"pid": 999999, "created": 1, "image": "python.exe"})
    comfy.cmd_lora(args(action="stop"))
    assert not train.pid_file(cfg, "hero").exists()
    assert "not training" in capsys.readouterr().out


def test_stop_needs_a_name(cfg, rig):
    with pytest.raises(SystemExit):
        comfy.cmd_lora(args(action="stop", file=None))


# ------------------------------------------------------------ status
TQDM = "steps:  45%|####5     | 810/1800 [20:12<24:45, 1.50s/it, avr_loss=0.0912]"


def test_status_shows_each_datasets_state(cfg, rig, monkeypatch, capsys):
    seed(cfg, name="draftset", prompts=["a"])
    seed(cfg, name="fresh", prompts=["a", "b", "c"])
    captions.build(cfg, "fresh")
    seed(cfg, name="going", prompts=["a", "b", "c"])
    captions.build(cfg, "going")
    config.approve(cfg, "going", "Pat", "y")
    (ds_dir(cfg, "going") / "train.log").write_text("start\n" + TQDM.replace("810", "600") + "\r" + TQDM + "\n",
                                                    encoding="utf-8")
    rig.alive[777] = (5, "python.exe")
    train.write_record(train.pid_file(cfg, "going"), {"pid": 777, "created": 5, "image": "python.exe", "dataset": "going"})
    comfy.cmd_lora(args(action="status", file=None))
    out = capsys.readouterr().out
    rows = {line.split()[0]: line for line in out.splitlines() if line.split() and line.split()[0] in
            {"draftset", "fresh", "going", "hero"}}
    assert "draft" in rows["draftset"] and "draft" in rows["fresh"]
    assert "training at step 810/1800" in rows["going"] and "avr_loss=0.0912" in rows["going"]
    assert "approved" in rows["hero"]
    rig.alive.clear()
    train_ok(rig)
    comfy.cmd_lora(args(action="status", file=None))
    assert "trained" in [l for l in capsys.readouterr().out.splitlines() if l.startswith("hero")][0]


def test_status_reports_an_interrupted_run_with_the_resume_hint(cfg, rig, capsys):
    (ds_dir(cfg) / "train.log").write_text(TQDM + "\n", encoding="utf-8")
    train.write_record(train.pid_file(cfg, "hero"), {"pid": 5, "created": 1, "image": "python.exe"})  # nothing alive in the rig
    comfy.cmd_lora(args(action="status", file="hero"))
    out = capsys.readouterr().out
    assert "interrupted at step 810/1800" in out and "lora train hero" in out


def test_status_with_no_datasets(cfg, rig, monkeypatch, capsys):
    import shutil
    shutil.rmtree(ds_dir(cfg))
    comfy.cmd_lora(args(action="status", file=None))
    assert "no datasets" in capsys.readouterr().out


def test_cli_help_lists_train_stop_status_and_detach():
    r = subprocess.run([sys.executable, comfy.__file__, "lora", "--help"], capture_output=True, text=True,
                       encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 0
    for word in ("train", "stop", "status", "--detach"):
        assert word in r.stdout


# ------------------------------------------------------------ the lock
def _hold_lock(cfg, rig, dataset_name="other", pid=777):
    rig.alive[pid] = (50, "python.exe")
    train.write_record(train.lock_path(cfg), {"pid": pid, "created": 50, "image": "python.exe", "dataset": dataset_name})


def test_a_second_attempt_is_refused_naming_the_running_dataset(cfg, rig, capsys):
    _hold_lock(cfg, rig, "other")
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args())
    assert code_of(e) == 1 and "'other'" in str(e.value.code) and "lora stop other" in str(e.value.code)
    assert rig.calls == []
    assert train.lock_path(cfg).exists()  # the holder's lock is not touched


def test_two_concurrent_attempts_the_second_refuses(cfg, rig, monkeypatch):
    results = []
    rig.alive[os.getpid()] = (1, "python.exe")  # this process holds the lock; "another process" tries next

    def first_run(argv, env, cwd, log):  # while "hero" trains, a second attempt arrives
        assert train.read_record(train.lock_path(cfg))["dataset"] == "hero"
        try:
            comfy.cmd_lora(args())
        except SystemExit as exc:
            results.append(exc)
        return FakeProc(1, 1)

    monkeypatch.setattr(train, "_spawn", first_run)
    with pytest.raises(SystemExit):
        comfy.cmd_lora(args())  # first run "fails" (exit code 1) after the second attempt was made
    assert results and code_of_exc(results[0]) == 1 and "'hero'" in str(results[0].code)


def code_of_exc(exc):
    return 1 if isinstance(exc.code, str) else exc.code


def test_the_lock_is_released_after_a_run_and_after_a_refusal(cfg, rig):
    train_ok(rig)
    assert not train.lock_path(cfg).exists()
    rig.code = 3
    with pytest.raises(SystemExit):
        comfy.cmd_lora(args())
    assert not train.lock_path(cfg).exists()


def test_a_stale_lock_is_removed_with_a_note(cfg, rig, capsys):
    train.write_record(train.lock_path(cfg), {"pid": 4, "created": 1, "image": "python.exe", "dataset": "gone"})
    train_ok(rig)
    assert "stale training lock" in capsys.readouterr().err
    assert not train.lock_path(cfg).exists() and rig.calls


def test_the_wrapper_pid_counts_as_self(cfg, rig, monkeypatch):
    rig.alive[888] = (9, "powershell.exe")
    train.write_record(train.pid_file(cfg, "hero"), {"pid": 888, "created": 9, "image": "powershell.exe", "dataset": "hero"})
    monkeypatch.setenv(train.WRAPPER_ENV, "888")
    train_ok(rig)  # the detached wrapper's own PID file does not block its child
    assert rig.calls


def test_detach_refuses_while_another_run_holds_the_lock(cfg, rig, monkeypatch):
    _hold_lock(cfg, rig, "other")
    monkeypatch.setattr(train, "_run_launcher", lambda cmd: pytest.fail("must not launch"))
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args(detach=True))
    assert code_of(e) == 1 and "'other'" in str(e.value.code)


# ------------------------------------------------------------ hardware when ComfyUI is down
def test_tier_comes_from_nvidia_smi_when_comfyui_is_down(cfg, rig, monkeypatch):
    monkeypatch.setattr(comfy, "_read_vram_smi", lambda: 8 * 2**30)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args())
    assert code_of(e) == 3 and rig.calls == []


def test_12_gb_passes_the_floor_and_32_gb_turns_checkpointing_off(cfg, rig, monkeypatch):
    monkeypatch.setattr(comfy, "_read_vram_smi", lambda: 12 * 2**30)
    train_ok(rig)
    assert "gradient_checkpointing = true" in (ds_dir(cfg) / "config" / "hero.toml").read_text(encoding="utf-8")
    shutil.rmtree(rig.out_dir)  # else the same set and settings are refused as already trained
    monkeypatch.setattr(comfy, "_read_vram_smi", lambda: 32 * 2**30)
    train_ok(rig)
    assert "gradient_checkpointing = false" in (ds_dir(cfg) / "config" / "hero.toml").read_text(encoding="utf-8")


def test_unreadable_hardware_is_a_refusal_not_a_warning(cfg, rig, monkeypatch, capsys):
    monkeypatch.setattr(comfy, "_read_vram_smi", lambda: None)
    monkeypatch.setattr(comfy, "_read_ram", lambda: None)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args())
    assert code_of(e) == 3 and rig.calls == []
    assert "could not be read" in capsys.readouterr().err


def test_low_ram_is_exit_3(cfg, rig, monkeypatch):
    monkeypatch.setattr(comfy, "_read_ram", lambda: 16 * 2**30)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args())
    assert code_of(e) == 3


def test_image3d_keeps_warn_and_continue(monkeypatch, capsys):
    monkeypatch.setattr(comfy, "call", lambda *a, **k: (_ for _ in ()).throw(OSError("down")))
    comfy._check_image3d_tier({"tiers": {"image3d": {"min_vram_gb": 24, "min_ram_gb": 32}}})
    assert "could not read ComfyUI's hardware stats" in capsys.readouterr().err


# ------------------------------------------------------------ Q12 order and a stale final file
def test_gate_order_follows_q12_tier_before_the_slow_trainer_check(cfg, rig, monkeypatch):
    """Below the tier AND a broken trainer: exit 3 (tier is checked first), and the slow check never runs."""
    ran = []
    monkeypatch.setattr(trainer, "check", lambda c, run=None: ran.append(1) or ["broken"])
    monkeypatch.setattr(comfy, "_read_vram_smi", lambda: 8 * 2**30)
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args())
    assert code_of(e) == 3 and ran == []


def test_a_game_beats_a_broken_trainer(cfg, rig, monkeypatch):
    cfg["games"] = ["game.exe"]
    rig.procs = ["game.exe"]
    monkeypatch.setattr(trainer, "check", lambda c, run=None: ["broken"])
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args())
    assert code_of(e) == 1


def test_a_final_file_from_an_earlier_run_is_not_this_runs_result(cfg, rig):
    rig.out_dir.mkdir(parents=True)
    old = rig.out_dir / "hero.safetensors"
    old.write_bytes(b"old")
    long_ago = time.time() - 86400
    os.utime(old, (long_ago, long_ago))
    rig.write_final = False  # exit 0, but the trainer wrote nothing
    with pytest.raises(SystemExit) as e:
        comfy.cmd_lora(args())
    assert code_of(e) == 1 and "no new hero.safetensors" in str(e.value.code)
    assert not (rig.out_dir / registry.META).exists()
    assert not (Path(cfg["stack_dir"]) / "training" / "timing.jsonl").exists()


# ------------------------------------------------------------ stale checkpoints (Task 7 fix round)
def _litter(out):
    out.mkdir(parents=True, exist_ok=True)
    for f in ("hero-step00000500.safetensors", "hero-step00001000.safetensors", "hero-final.safetensors"):
        (out / f).write_bytes(b"old")
    (out / "hero.safetensors").write_bytes(b"picked")


def test_a_fresh_run_deletes_the_last_runs_checkpoints_and_final_copy(cfg, rig):
    _litter(rig.out_dir)
    train_ok(rig)
    assert sorted(p.name for p in rig.out_dir.glob("*.safetensors")) == ["hero.safetensors"]


def test_a_resumed_run_keeps_its_checkpoints(cfg, rig):
    crash(rig, 1200)
    seen = {}
    rig.sim = sd_scripts(rig, during=(1, lambda step, log: seen.update(files=saved(rig))))
    train_ok(rig)
    assert seen["files"] == {500: "0:500", 1000: "0:1000"}


# ------------------------------------------------------------ M5: a run that ends between two reads
def test_check_free_does_not_crash_when_the_other_run_ends_between_two_reads(cfg, rig, monkeypatch):
    monkeypatch.setattr(train, "running", lambda c: ["other"])
    monkeypatch.setattr(train, "live_record", lambda c, n: None)
    train.check_free(cfg)  # nothing live any more: no Busy, no TypeError


# ------------------------------------------------------------ run record states (stopped vs failed)
def run_rec(rig):
    return json.loads((rig.out_dir / "hero-run.json").read_text(encoding="utf-8"))


def test_stop_marks_the_record_stopped_with_no_exit(cfg, rig, monkeypatch):
    monkeypatch.setattr(train, "process_identity", REAL_IDENTITY)
    child = _sleeper()
    try:
        rig.out_dir.mkdir(parents=True, exist_ok=True)
        (rig.out_dir / "hero-run.json").write_text(
            json.dumps({"dataset_hash": "h", "status": "running", "exit": 1, "offset": 0}), encoding="utf-8")
        train.write_record(train.pid_file(cfg, "hero"), train.make_record(child.pid, dataset="hero"))
        comfy.cmd_lora(args(action="stop"))
        child.wait(timeout=15)
        rec = run_rec(rig)
        assert rec["status"] == "stopped" and "exit" not in rec and rec["ended"]
    finally:
        if child.poll() is None:
            child.kill()


def test_a_stopped_run_stays_stopped_when_the_trainer_then_exits_non_zero(cfg, rig):
    def mark_stopped(step, log):  # what `lora stop` does just before it kills the process
        rec = run_rec(rig)
        rec.update(status="stopped", ended="2026-01-01T00:00:00")
        rec.pop("exit", None)
        (rig.out_dir / "hero-run.json").write_text(json.dumps(rec), encoding="utf-8")
    rig.sim = sd_scripts(rig, crash_at=2, during=(1, mark_stopped))
    with pytest.raises(SystemExit):
        comfy.cmd_lora(args())
    rec = run_rec(rig)
    assert rec["status"] == "stopped" and "exit" not in rec


def test_a_stopped_blocking_train_says_stopped_not_exited_and_status_shows_no_exit(cfg, rig, capsys):
    def mark_stopped(step, log):
        rec = run_rec(rig)
        rec.update(status="stopped", ended="2026-01-01T00:00:00")
        rec.pop("exit", None)
        (rig.out_dir / "hero-run.json").write_text(json.dumps(rec), encoding="utf-8")
    rig.sim = sd_scripts(rig, crash_at=2, during=(1, mark_stopped))
    with pytest.raises(SystemExit) as ei:
        comfy.cmd_lora(args())
    err = capsys.readouterr().err + capsys.readouterr().out + str(ei.value)
    assert "stopped by `lora stop`" in err and "exited with code" not in err
    _, last = train.states(cfg, "hero")
    assert "stopped by `lora stop`" in last and "exit 1 after" not in last


def test_a_crash_leaves_failed_with_the_exit_code(cfg, rig):
    crash(rig, 1200)
    rec = run_rec(rig)
    assert rec["status"] == "failed" and rec["exit"] == 1 and rec["ended"]


def test_a_stopped_run_resumes_like_a_failed_one_and_clears_exit_and_ended(cfg, rig):
    crash(rig, 1200)
    rec = run_rec(rig)
    rec.update(status="stopped")
    rec.pop("exit")
    (rig.out_dir / "hero-run.json").write_text(json.dumps(rec), encoding="utf-8")
    seen = {}

    def peek(step, log):
        seen.update(run_rec(rig))
    rig.sim = sd_scripts(rig, during=(1, peek))
    call = train_ok(rig)
    assert call["argv"][-2:] == ["--resume", str(rig.out_dir / "hero-step00001000-state")]
    assert rig.runs == [0, 1000]
    assert seen["status"] == "running" and "exit" not in seen and "ended" not in seen


def test_an_old_failed_record_with_exit_1_and_ended_still_resumes(cfg, rig):
    crash(rig, 1200)
    rec = run_rec(rig)
    assert rec["status"] == "failed" and rec["exit"] == 1 and "ended" in rec  # the shape of the live-check record
    train_ok(rig)
    assert rig.runs == [0, 1000]


def test_a_finished_record_never_carries_a_stale_exit(cfg, rig):
    crash(rig, 1200)
    train_ok(rig)
    rec = run_rec(rig)
    assert rec["status"] == "finished" and "exit" not in rec


def test_status_of_a_stopped_record_reads_stopped_with_the_resume_hint(cfg, rig):
    crash(rig, 1200)
    rec = run_rec(rig)
    rec.update(status="stopped")
    rec.pop("exit")
    (rig.out_dir / "hero-run.json").write_text(json.dumps(rec), encoding="utf-8")
    text, _ = train.states(cfg, "hero")
    assert text.startswith("stopped, newest state") and "lora train hero" in text

"""The kohya-ss training config and the approval record (Task 5). No GPU."""
import argparse
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

import comfy
from lart_art.lora import captions, config, dataset, trainer
from test_lora_captions import cfg, ds_dir, seed  # noqa: F401  (fixture and helpers)


def loaded(cfg, name="hero", **kw):
    toml, dtoml = config.write(cfg, name, **kw)
    return (tomllib.loads(Path(toml).read_text(encoding="utf-8")),
            tomllib.loads(Path(dtoml).read_text(encoding="utf-8")), toml, dtoml)


def built(cfg, kind="character", base="sdxl_base", **kw):
    seed(cfg, kind=kind, base=base, prompts=["a", "b", "c"], **kw)
    captions.build(cfg, "hero")


COMMON = dict(optimizer_type="AdamW8bit", lr_scheduler="cosine", lr_warmup_steps=100, min_snr_gamma=5,
              mixed_precision="bf16", sdpa=True, network_train_unet_only=True, save_every_n_steps=100,
              save_state=True, cache_text_encoder_outputs=True, cache_latents_to_disk=True,
              max_token_length=225, network_module="networks.lora", save_model_as="safetensors")


def test_character_defaults_with_every_listed_key(cfg):
    built(cfg)
    t, d, *_ = loaded(cfg, vram_gb=16)
    for k, v in COMMON.items():
        assert t[k] == v, k
    assert (t["network_dim"], t["network_alpha"], t["max_train_steps"]) == (32, 32, 400)
    assert t["learning_rate"] == 2e-4 and t["unet_lr"] == 2e-4
    assert t["tokenizer_cache_dir"] == trainer.paths(cfg).tokenizer_cache.as_posix()
    assert t["gradient_checkpointing"] is True
    g = d["general"]
    assert (g["resolution"], g["min_bucket_reso"], g["max_bucket_reso"], g["bucket_reso_steps"]) == (1024, 640, 1536, 64)
    assert g["enable_bucket"] is True and g["shuffle_caption"] is False and g["keep_tokens"] == 1
    assert d["datasets"][0]["batch_size"] == 1
    sub = d["datasets"][0]["subsets"][0]
    assert sub["image_dir"].endswith("/img/4_zkhero") and sub["num_repeats"] == 4


@pytest.mark.parametrize("kind,dim,alpha,cap,lr", [
    ("character", 32, 32, 1800, 2e-4), ("outfit", 32, 32, 2000, 2e-4), ("object", 32, 32, 1500, 2e-4),
    ("style", 64, 64, 2500, 1.5e-4)])
def test_kind_values(cfg, kind, dim, alpha, cap, lr):
    steps = 400  # a 3-image set is far below the 400-step floor; the caps are tested with a big set below
    assert config.KIND_DEFAULTS[kind]["steps"] == cap
    outfit = kind == "outfit"
    seed(cfg, kind=kind, prompts=["a", "b"], subsets={0: "s", 1: "s"} if outfit else None,
         triggers=["s=zks"] if outfit else None)
    captions.build(cfg, "hero")
    t, *_ = loaded(cfg, vram_gb=24)
    assert (t["network_dim"], t["network_alpha"], t["max_train_steps"]) == (dim, alpha, steps)
    assert t["learning_rate"] == lr and t["unet_lr"] == lr


def test_no_crowd_kind():
    assert set(config.KIND_DEFAULTS) == {"character", "outfit", "object", "style"}


def test_gradient_checkpointing_follows_vram(cfg):
    built(cfg)
    assert loaded(cfg, vram_gb=16)[0]["gradient_checkpointing"] is True
    assert loaded(cfg, vram_gb=23.99)[0]["gradient_checkpointing"] is False  # a 24 GB card reports 23.99
    assert loaded(cfg, vram_gb=32)[0]["gradient_checkpointing"] is False
    assert loaded(cfg)[0]["gradient_checkpointing"] is True  # unknown: the safe choice


def test_paths_resolve_through_the_catalogue_and_stack(cfg):
    built(cfg, base="noobai")
    t, d, toml, dtoml = loaded(cfg, vram_gb=16)
    stack = Path(cfg["stack_dir"]).as_posix()
    assert t["pretrained_model_name_or_path"] == f"{stack}/models/checkpoints/NoobAI-XL-v1.1.safetensors"
    assert t["output_dir"] == f"{stack}/models/loras/hero"
    assert t["output_name"] == "hero"
    assert t["logging_dir"].startswith(ds_dir(cfg).as_posix())
    assert t["dataset_config"] == Path(dtoml).as_posix()
    assert ds_dir(cfg) in Path(toml).parents


def test_models_dir_override_is_honoured(cfg, tmp_path):
    built(cfg)
    cfg["models_dir"] = str(tmp_path / "elsewhere")
    t, *_ = loaded(cfg, vram_gb=24)
    assert t["pretrained_model_name_or_path"] == (tmp_path / "elsewhere/checkpoints/sd_xl_base_1.0.safetensors").as_posix()
    assert t["output_dir"] == (tmp_path / "elsewhere/loras/hero").as_posix()


def test_values_that_need_toml_escaping_survive(cfg, tmp_path):
    built(cfg)
    cfg["models_dir"] = str(tmp_path / "we'ird dir")
    t, *_ = loaded(cfg, vram_gb=24)
    assert t["output_dir"] == (tmp_path / "we'ird dir/loras/hero").as_posix()
    assert config.toml_str('a"b\\c') == '"a\\"b\\\\c"'


def test_toml_strings_keep_spaces_accents_and_emoji(cfg, tmp_path):
    built(cfg)
    odd = "mod\u00e8ls \U0001F3A8 dir"
    cfg["models_dir"] = str(tmp_path / odd)
    t, *_ = loaded(cfg, vram_gb=24)
    assert t["output_dir"] == (tmp_path / odd / "loras/hero").as_posix()
    raw = "tab\there\x01\x7f"
    assert tomllib.loads("k = " + config.toml_str(raw))["k"] == raw


def test_outfit_config_lists_every_subset_folder(cfg):
    seed(cfg, kind="outfit", base="noobai", prompts=["a"] * 25, triggers=["dress=zkdress", "coat=zkcoat"],
         subsets={k: ("dress" if k < 20 else "coat") for k in range(25)})
    captions.build(cfg, "hero")
    _, d, *_ = loaded(cfg, vram_gb=24)
    reps = {Path(s["image_dir"]).name: s["num_repeats"] for s in d["datasets"][0]["subsets"]}
    assert reps == {"4_zkdress": 4, "12_zkcoat": 12}


def test_config_before_build_is_an_error(cfg):
    seed(cfg, prompts=["a"])
    with pytest.raises(dataset.DatasetError, match="lora build"):
        config.write(cfg, "hero")


# ------------------------------------------------------------ approval
def test_approve_records_the_hash_by_said_and_time(cfg):
    built(cfg)
    r = config.approve(cfg, "hero", "Pat", "yes, train hero on those 20")
    meta = dataset.load_meta(cfg, "hero")
    assert meta["approval"] == r
    assert r["dataset_hash"] == captions.dataset_hash(cfg, "hero")
    assert (r["by"], r["said"]) == ("Pat", "yes, train hero on those 20") and r["at"]


def test_approve_needs_words_and_a_name(cfg):
    built(cfg)
    for by, said in (("", "yes"), ("Pat", ""), ("  ", "yes"), ("Pat", "  ")):
        with pytest.raises(dataset.DatasetError):
            config.approve(cfg, "hero", by, said)
    assert "approval" not in dataset.load_meta(cfg, "hero")


def test_approve_before_build_is_an_error(cfg):
    seed(cfg, prompts=["a"])
    with pytest.raises(dataset.DatasetError, match="lora build"):
        config.approve(cfg, "hero", "Pat", "yes")


def test_approval_goes_stale_when_a_caption_changes(cfg):
    built(cfg)
    config.approve(cfg, "hero", "Pat", "yes")
    assert config.approved(cfg, "hero") is True
    f = next((ds_dir(cfg) / "img").glob("*/*.txt"))
    f.write_text("changed", encoding="utf-8")
    assert config.approved(cfg, "hero") is False


def test_approval_survives_an_unchanged_config_write(cfg):
    built(cfg)
    config.approve(cfg, "hero", "Pat", "yes")
    config.write(cfg, "hero", vram_gb=24)
    assert config.approved(cfg, "hero") is True


def test_unapproved_dataset_is_not_approved(cfg):
    built(cfg)
    assert config.approved(cfg, "hero") is False


# ------------------------------------------------------------ the command line
def args(**kw):
    d = dict(action=None, file="hero", rest=[], by=None, said=None, share=0.6, vram=None, steps=None)
    d.update(kw)
    return argparse.Namespace(**d)


def test_cli_build_prune_approve_config(cfg, capsys):
    seed(cfg, base="noobai", prompts=["1girl, a", "1girl, b", "1girl, c"])
    for action in ("build", "prune", "config"):
        comfy.cmd_lora(args(action=action, vram=16))
    comfy.cmd_lora(args(action="approve", by="Pat", said="yes go"))
    out = capsys.readouterr().out
    assert "hash" in out and "approved" in out and "hero.toml" in out
    assert "any later build, prune or caption edit needs a new approval" in out
    assert dataset.load_meta(cfg, "hero")["approval"]["said"] == "yes go"


def test_cli_approve_without_words_exits(cfg):
    seed(cfg, prompts=["a"])
    captions.build(cfg, "hero")
    with pytest.raises(SystemExit):
        comfy.cmd_lora(args(action="approve"))
    assert "approval" not in dataset.load_meta(cfg, "hero")


def test_cli_help_for_approve_says_typed_words_only():
    # main() swaps the standard streams, so read the help from a real process
    r = subprocess.run([sys.executable, comfy.__file__, "lora", "--help"], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    text = " ".join(r.stdout.split())
    assert "own typed words in chat, never a relayed message" in text


# ------------------------------------------------------------ steps scale with the set
def toml_epoch(cfg, name="hero"):
    """Steps per epoch recomputed from the dataset TOML config.write made (the same numbers sd-scripts reads)."""
    d = tomllib.loads((Path(config.write(cfg, name)[1])).read_text(encoding="utf-8"))
    ds = d["datasets"][0]
    total = sum(sum(1 for f in Path(sub["image_dir"]).glob("*.png")) * sub["num_repeats"] for sub in ds["subsets"])
    return -(-total // ds.get("batch_size", 1))


def test_the_knight_case_gets_500_steps_saved_every_150(cfg):
    seed(cfg, prompts=[f"p{i}" for i in range(7)])
    captions.build(cfg, "hero")
    plan = config.training_plan(cfg, "hero")
    assert (plan["images"], plan["per_epoch"], plan["suggested"], plan["steps"]) == (7, 28, 500, 500)
    assert plan["save_every"] == 150 and plan["keep_state"] == 300 and plan["override"] is None
    t, *_ = loaded(cfg)
    assert (t["max_train_steps"], t["save_every_n_steps"], t["save_last_n_steps_state"]) == (500, 150, 300)
    assert toml_epoch(cfg) == plan["per_epoch"] == 28


def test_a_big_set_hits_the_kinds_cap(cfg):
    seed(cfg, prompts=[f"p{i}" for i in range(40)])
    captions.build(cfg, "hero")
    plan = config.training_plan(cfg, "hero")
    assert plan["per_epoch"] == 160 and plan["suggested"] == plan["steps"] == 1800  # 18 x 160 = 2,880, capped
    assert plan["save_every"] == 450 and plan["keep_state"] == 900


def test_a_tiny_set_gets_the_400_step_floor_and_a_style_aims_at_15_epochs(cfg):
    seed(cfg, prompts=["a", "b"])
    captions.build(cfg, "hero")
    plan = config.training_plan(cfg, "hero")
    assert plan["steps"] == 400 and plan["save_every"] == 100
    seed(cfg, name="look", kind="style", prompts=[f"p{i}" for i in range(30)])
    captions.build(cfg, "look")
    p = config.training_plan(cfg, "look")
    assert p["target_epochs"] == 15 and p["suggested"] == min(2500, max(400, round(15 * p["per_epoch"] / 50) * 50))
    assert toml_epoch(cfg, "look") == p["per_epoch"]


def test_unequal_subsets_use_the_repeats_config_write_gave_each(cfg):
    seed(cfg, kind="outfit", prompts=[f"p{i}" for i in range(9)], subsets={i: ("a" if i < 6 else "b") for i in range(9)},
         triggers=["a=zka", "b=zkb"])
    captions.build(cfg, "hero")
    plan = config.training_plan(cfg, "hero")
    assert plan["per_epoch"] == toml_epoch(cfg) and len(plan["repeats"]) == 2


def test_the_batch_size_in_the_dataset_config_divides_the_steps(cfg, monkeypatch):
    seed(cfg, prompts=[f"p{i}" for i in range(8)])
    captions.build(cfg, "hero")
    assert config.training_plan(cfg, "hero")["per_epoch"] == 32
    monkeypatch.setattr(config, "BATCH_SIZE", 2)
    plan = config.training_plan(cfg, "hero")
    assert plan["per_epoch"] == 16 and loaded(cfg)[1]["datasets"][0]["batch_size"] == 2
    assert toml_epoch(cfg) == 16


def test_the_override_wins_is_saved_and_is_said(cfg, capsys):
    seed(cfg, prompts=[f"p{i}" for i in range(7)])
    captions.build(cfg, "hero")
    comfy.cmd_lora(args(action="config", vram=16))
    out = capsys.readouterr().out
    assert "images 7, repeats 4, batch 1: 28 steps per epoch" in out
    assert "steps 500 = 17.9 epochs (aim 18), save every 150" in out and "(override;" not in out
    comfy.cmd_lora(args(action="config", vram=16, steps=900))
    out = capsys.readouterr().out
    assert "steps 900 (override; the dataset suggests 500)" in out and "save every 250" in out
    t, *_ = loaded(cfg)  # `lora train` regenerates the config with write(): the override is still there
    assert (t["max_train_steps"], t["save_every_n_steps"]) == (900, 250)
    comfy.cmd_lora(args(action="config", vram=16, steps="auto"))
    assert "steps 500 =" in capsys.readouterr().out and loaded(cfg)[0]["max_train_steps"] == 500


def test_a_negative_override_is_refused(cfg):
    seed(cfg, prompts=["a"])
    captions.build(cfg, "hero")
    with pytest.raises(SystemExit):
        comfy.cmd_lora(args(action="config", vram=16, steps=-5))


def test_the_steps_do_not_change_the_dataset_hash(cfg):
    seed(cfg, prompts=["a", "b"])
    captions.build(cfg, "hero")
    before = captions.dataset_hash(cfg, "hero")
    config.set_steps_override(cfg, "hero", 700)
    assert captions.dataset_hash(cfg, "hero") == before  # approval covers content, not hyperparameters (Q11)


def test_steps_belongs_to_config_every_other_lora_command_refuses_it(cfg):
    seed(cfg, prompts=["a"])
    for action in ("train", "status", "approve", "build", "prune", "eval", "pick", "stop", "list"):
        with pytest.raises(SystemExit) as e:
            comfy.cmd_lora(args(action=action, steps=300))
        assert "lora config NAME --steps" in str(e.value.code), action


def test_the_steps_range_is_100_to_20000(cfg):
    seed(cfg, prompts=["a", "b"])
    captions.build(cfg, "hero")
    for bad in (99, 20001, 0, -5, "many"):
        with pytest.raises((SystemExit, ValueError)):
            comfy.cmd_lora(args(action="config", vram=16, steps=bad))
    assert "steps_override" not in dataset.load_meta(cfg, "hero")
    for ok in (100, 20000):
        comfy.cmd_lora(args(action="config", vram=16, steps=ok))
        assert loaded(cfg)[0]["max_train_steps"] == ok


def test_warmup_and_save_interval_never_exceed_the_steps(cfg):
    seed(cfg, prompts=["a", "b"])
    captions.build(cfg, "hero")
    plan = config.training_plan(cfg, "hero", steps=30)
    assert (plan["steps"], plan["save_every"], plan["warmup"]) == (30, 30, 30)
    t, *_ = loaded(cfg, steps=30)
    assert (t["lr_warmup_steps"], t["save_every_n_steps"], t["save_last_n_steps_state"]) == (30, 30, 60)


def test_a_grown_set_flags_an_override_set_for_fewer_images(cfg, capsys):
    seed(cfg, prompts=["a", "b", "c"])
    captions.build(cfg, "hero")
    comfy.cmd_lora(args(action="config", vram=16, steps=500))
    assert capsys.readouterr().err == ""
    folder = next((ds_dir(cfg) / "img").glob("*/"))
    for i in range(40):
        shutil.copy(next(folder.glob("*.png")), folder / f"more{i}.png")
    plan = config.training_plan(cfg, "hero")
    assert plan["steps"] == 500 and plan["override_images"] == 3 and plan["images"] == 43 and plan["stale_override"]
    comfy.cmd_lora(args(action="config", vram=16))
    err = capsys.readouterr().err
    assert "steps override 500 was set for 3 images; the set now has 43 (suggested 1800)" in err
    assert "lora config NAME --steps 500" in err and "--steps auto" in err
    comfy.cmd_lora(args(action="config", vram=16, steps=500))  # keeping it re-records the count: no more warning
    assert capsys.readouterr().err == ""
    comfy.cmd_lora(args(action="config", vram=16, steps="auto"))
    meta = dataset.load_meta(cfg, "hero")
    assert "steps_override" not in meta and "steps_override_images" not in meta
    assert loaded(cfg)[0]["max_train_steps"] == 1800


def test_approve_prints_the_plan(cfg, capsys):
    seed(cfg, prompts=["a", "b", "c"])
    captions.build(cfg, "hero")
    comfy.cmd_lora(args(action="config", vram=16, steps=700))
    capsys.readouterr()
    comfy.cmd_lora(args(action="approve", by="Pat", said="yes"))
    out = capsys.readouterr().out
    assert "images 3, repeats 4" in out and "steps 700 (override; the dataset suggests 400)" in out


def test_status_notes_the_floor_and_many_epochs(cfg):
    seed(cfg, prompts=["a", "b"])
    captions.build(cfg, "hero")
    lines = config.status_lines(config.training_plan(cfg, "hero"))
    assert "(the floor)" in lines[1] and "50.0 epochs" in lines[1]
    assert lines[-1] == "(many epochs for a small set: expect to pick an early checkpoint)"
    seed(cfg, name="big", prompts=[f"p{i}" for i in range(7)])
    captions.build(cfg, "big")
    assert len(config.status_lines(config.training_plan(cfg, "big"))) == 2


def test_config_steps_warns_when_a_run_is_unfinished(cfg, capsys):
    from lart_art.lora import train
    seed(cfg, prompts=["a", "b"])
    captions.build(cfg, "hero")
    out = train.output_dir(cfg, "hero")
    out.mkdir(parents=True)
    train._write_run(out, "hero", {"status": "running"})
    comfy.cmd_lora(args(action="config", vram=16, steps=500))
    assert "starts fresh and removes the resumable states" in capsys.readouterr().err

"""The kohya-ss training config of a built dataset, and the user's approval of it: `lora config`, `lora approve`.

`write(cfg, name)` writes two TOML files under training/datasets/<name>/config/ and returns their paths:
    <name>.toml            sd-scripts' sdxl_train_network.py arguments (--config_file)
    <name>_dataset.toml    its --dataset_config: the bucket settings and one subset per img/<repeats>_<trigger> folder
Nothing here starts training (that is `lora train`, which refuses without a current approval).

`approve(cfg, name, by, said)` records {dataset_hash, by, said, at} as meta.json's "approval". It is for the user's own
typed words in chat only; a relayed or summarised message never counts. `approved` is true only while the dataset's
current hash (captions.dataset_hash) is still the approved one, so adding, removing or re-captioning an image needs a
new approval, while a crashed run resumed from its newest state (same hash) does not.
"""
import datetime
import json
from pathlib import Path

from lart_art.lora import captions, dataset, registry, trainer
from lart_art.lora.dataset import DatasetError

# per kind: network dim, alpha, steps CAP, learning rate (the configs an earlier use actually ran; unet_lr = lr; ruling Q10).
# The steps are only the upper limit: training_plan() scales the real number with the dataset.
KIND_DEFAULTS = {
    "character": {"dim": 32, "alpha": 32, "steps": 1800, "lr": 2e-4},
    "outfit": {"dim": 32, "alpha": 32, "steps": 2000, "lr": 2e-4},
    "object": {"dim": 32, "alpha": 32, "steps": 1500, "lr": 2e-4},
    "style": {"dim": 64, "alpha": 64, "steps": 2500, "lr": 1.5e-4},
}
CHECKPOINTING_BELOW_GB = 24  # gradient checkpointing is on below this much video memory (or when it is unknown)
CONFIG_DIR, LOG_DIR = "config", "logs"

# Steps scale with the set: about TARGET_EPOCHS passes over it, never below MIN_STEPS and never above the kind's cap.
# A first live run trained 7 images x 4 repeats (28 steps an epoch) for the fixed 1,800 steps = 65 epochs, and the
# character had collapsed by about epoch 36; the good checkpoint was step 500 (about epoch 18).
TARGET_EPOCHS = {"character": 18, "outfit": 18, "object": 18, "style": 15}
MIN_STEPS = 400
STEP_ROUND = 50  # steps and the save interval are rounded (half up) to a multiple of this
MIN_SAVE_EVERY = 100
CHECKPOINTS = 4  # about this many checkpoints to compare in one run
BATCH_SIZE = 1  # written into the dataset TOML and used for the steps per epoch; sd-scripts' own default is 1
STEPS_OVERRIDE_KEY = "steps_override"  # meta.json: `lora config --steps N`, kept so `lora train` regenerates the same
OVERRIDE_IMAGES_KEY = "steps_override_images"  # the image count the override was set for
MIN_OVERRIDE, MAX_OVERRIDE = 100, 20000  # what --steps accepts
WARMUP_STEPS = 100
MANY_EPOCHS = 30  # above this the status line says to expect an early checkpoint to be the pick


def _round_to(x, base):
    return int(x / base + 0.5) * base  # half up (round() would send 125 to 100)


def keep_state_steps(save_every):
    """sd-scripts' save_last_n_steps_state: states older than this many steps are removed. Two intervals keep the
    newest state and the two before it, so a cut-off newest save still leaves a complete one to resume from."""
    return 2 * save_every


def _images(folder):
    return sum(1 for f in Path(folder).iterdir() if f.is_file() and f.suffix.lower() == ".png")


def toml_str(value):
    """A TOML basic string. Only the quote, the backslash and control characters are escaped (JSON's escapes for
    those are TOML's); everything else, emoji included, stays literal in the UTF-8 file (JSON's \\u escapes would
    turn a character outside the BMP into a surrogate pair, which TOML rejects)."""
    return json.dumps(str(value), ensure_ascii=False).replace("\x7f", "\\u007f")


def _val(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    return toml_str(v)


def _posix(p):
    return Path(p).as_posix()


def _models_dir(cfg):
    if cfg.get("models_dir"):
        return Path(cfg["models_dir"])
    try:
        return Path(cfg["stack_dir"]) / "models"
    except KeyError:
        raise DatasetError("the profile has no stack_dir: run the installer first") from None


def _checkpoint_path(cfg, base):
    m = registry._checkpoint(base)
    if m is None or not m.get("dest"):
        raise DatasetError(f"base '{base}' is not a catalogue checkpoint")
    return _models_dir(cfg) / m["dest"]


def checkpointing(vram_gb):
    """Gradient checkpointing: on below 24 GB, and when the video memory is unknown (the safe choice). A 24 GB card
    reports 23.99 GiB, so it is rounded like the installer does."""
    return vram_gb is None or round(float(vram_gb)) < CHECKPOINTING_BELOW_GB


def training_plan(cfg, name, steps=None):
    """The numbers the training config is made of, from the built folders: {images, repeats {folder: n},
    per_epoch (steps an epoch: sum of images x repeats, over the batch size, rounded up), target_epochs,
    suggested (what the set asks for), override (None or the number), steps (what runs: `steps`, else the saved
    override, else suggested), cap, save_every, keep_state, batch_size}."""
    meta = dataset.load_meta(cfg, name)
    kind = KIND_DEFAULTS.get(meta.get("kind"))
    if kind is None:
        raise DatasetError(f"no training defaults for kind '{meta.get('kind')}'")
    folders = captions._folders(dataset.folder(cfg, name), captions.IMG)
    if not folders:
        raise DatasetError(f"'{name}' has no built training folders: run `lora build {name}` first")
    repeats, images, total = {}, 0, 0
    for d in folders:
        n = d.name.split("_", 1)[0]
        if not n.isdigit():
            raise DatasetError(f"{d} is not a <repeats>_<trigger> folder: run `lora build {name}` again")
        k = _images(d)
        repeats[d.name] = int(n)
        images += k
        total += k * int(n)
    per_epoch = max(1, -(-total // BATCH_SIZE))
    target = TARGET_EPOCHS[meta["kind"]]
    suggested = min(kind["steps"], max(MIN_STEPS, _round_to(target * per_epoch, STEP_ROUND)))
    saved_override = meta.get(STEPS_OVERRIDE_KEY) if steps is None else None
    override = steps if steps is not None else saved_override
    override = int(override) if override else None
    run_steps = override or suggested
    save_every = min(run_steps, max(MIN_SAVE_EVERY, _round_to(run_steps / CHECKPOINTS, STEP_ROUND)))
    set_for = meta.get(OVERRIDE_IMAGES_KEY) if saved_override else None
    return {"override_images": set_for, "stale_override": bool(set_for and set_for != images),
            "warmup": min(WARMUP_STEPS, run_steps), "floor": suggested == MIN_STEPS and suggested > target * per_epoch,
            "images": images, "repeats": repeats, "per_epoch": per_epoch, "target_epochs": target,
            "suggested": suggested, "override": override, "steps": run_steps, "cap": kind["steps"],
            "save_every": save_every, "keep_state": keep_state_steps(save_every), "batch_size": BATCH_SIZE}


def set_steps_override(cfg, name, steps):
    """Save `lora config --steps N` in meta.json with the image count it was set for (None clears it), so the config
    `lora train` regenerates keeps it. Refuses a number outside MIN_OVERRIDE..MAX_OVERRIDE and an unbuilt dataset."""
    images = training_plan(cfg, name)["images"]
    if steps is not None and not MIN_OVERRIDE <= int(steps) <= MAX_OVERRIDE:
        raise DatasetError(f"--steps is between {MIN_OVERRIDE} and {MAX_OVERRIDE} (or auto for the dataset's own "
                           f"number), got {steps}")
    meta = dataset.load_meta(cfg, name)
    if steps is not None:
        meta[STEPS_OVERRIDE_KEY], meta[OVERRIDE_IMAGES_KEY] = int(steps), images
    else:
        meta.pop(STEPS_OVERRIDE_KEY, None)
        meta.pop(OVERRIDE_IMAGES_KEY, None)
    dataset._write_json(dataset.folder(cfg, name) / "meta.json", meta)


def status_lines(plan):
    """What `lora config` prints about the numbers."""
    reps = sorted(set(plan["repeats"].values()))
    epochs = plan["steps"] / plan["per_epoch"]
    lines = [f"images {plan['images']}, repeats {'/'.join(str(r) for r in reps)}, batch {plan['batch_size']}: "
             f"{plan['per_epoch']} steps per epoch"]
    if plan["override"]:
        lines.append(f"steps {plan['steps']} (override; the dataset suggests {plan['suggested']}) = "
                     f"{epochs:.1f} epochs, save every {plan['save_every']}")
    else:
        capped = " (the cap for this kind)" if plan["suggested"] == plan["cap"] else (
            " (the floor)" if plan["floor"] else "")
        lines.append(f"steps {plan['steps']}{capped} = {epochs:.1f} epochs (aim {plan['target_epochs']}), "
                     f"save every {plan['save_every']}")
    if epochs > MANY_EPOCHS:
        lines.append("(many epochs for a small set: expect to pick an early checkpoint)")
    return lines


def override_warning(plan):
    """A warning when a saved --steps override was set for another number of images than the set has now, else None."""
    if not plan["stale_override"]:
        return None
    return (f"steps override {plan['override']} was set for {plan['override_images']} images; the set now has "
            f"{plan['images']} (suggested {plan['suggested']}). Keep it with `lora config NAME --steps "
            f"{plan['override']}`, or clear it with `--steps auto`.")


def write(cfg, name, vram_gb=None, output_dir=None, steps=None):
    """Write <name>.toml and <name>_dataset.toml. An unknown `vram_gb` (None) turns gradient checkpointing on.
    `output_dir` replaces the LoRA's own folder as sd-scripts' output_dir (a resumed run writes into a folder of its
    own, see train.run). `steps` overrides the step count (else the saved override, else the dataset's own number,
    see training_plan). Returns (toml_path, dataset_toml_path) as strings."""
    meta = dataset.load_meta(cfg, name)
    ds = dataset.folder(cfg, name)
    folders = captions._folders(ds, captions.IMG)
    if not folders:
        raise DatasetError(f"'{name}' has no built training folders: run `lora build {name}` first")
    kind = KIND_DEFAULTS.get(meta.get("kind"))
    if kind is None:
        raise DatasetError(f"no training defaults for kind '{meta.get('kind')}'")
    plan = training_plan(cfg, name, steps)
    cdir = ds / CONFIG_DIR
    cdir.mkdir(parents=True, exist_ok=True)
    toml_path, dataset_path = cdir / f"{name}.toml", cdir / f"{name}_dataset.toml"

    dlines = ["[general]", "enable_bucket = true", "resolution = 1024", "min_bucket_reso = 640",
              "max_bucket_reso = 1536", "bucket_reso_steps = 64", 'caption_extension = ".txt"',
              "shuffle_caption = false", "keep_tokens = 1", "", "[[datasets]]", f"batch_size = {BATCH_SIZE}", ""]
    for d in folders:
        n = d.name.split("_", 1)[0]
        if not n.isdigit():
            raise DatasetError(f"{d} is not a <repeats>_<trigger> folder: run `lora build {name}` again")
        dlines += ["[[datasets.subsets]]", f"image_dir = {toml_str(_posix(d))}", f"num_repeats = {int(n)}", ""]
    dataset_path.write_text("\n".join(dlines), encoding="utf-8", newline="\n")

    out_dir = Path(output_dir) if output_dir else registry.folder(name, _models_dir(cfg))
    args = [
        ("pretrained_model_name_or_path", _posix(_checkpoint_path(cfg, meta["base"]))),
        ("dataset_config", _posix(dataset_path)),
        ("output_dir", _posix(out_dir)),
        ("output_name", name),
        ("save_model_as", "safetensors"),
        ("network_module", "networks.lora"),
        ("network_dim", kind["dim"]),
        ("network_alpha", kind["alpha"]),
        ("network_train_unet_only", True),
        ("optimizer_type", "AdamW8bit"),
        ("learning_rate", kind["lr"]),
        ("unet_lr", kind["lr"]),
        ("lr_scheduler", "cosine"),
        ("lr_warmup_steps", plan["warmup"]),
        ("max_train_steps", plan["steps"]),
        ("save_every_n_steps", plan["save_every"]),
        ("save_state", True),
        ("save_last_n_steps_state", plan["keep_state"]),
        ("mixed_precision", "bf16"),
        ("save_precision", "bf16"),
        ("sdpa", True),
        ("gradient_checkpointing", checkpointing(vram_gb)),
        ("cache_text_encoder_outputs", True),
        ("cache_latents", True),
        ("cache_latents_to_disk", True),
        ("min_snr_gamma", 5),
        ("seed", 42),
        ("max_data_loader_n_workers", 2),
        ("max_token_length", 225),
        ("tokenizer_cache_dir", _posix(trainer.paths(cfg).tokenizer_cache)),
        ("logging_dir", _posix(ds / LOG_DIR)),
    ]
    toml_path.write_text("".join(f"{k} = {_val(v)}\n" for k, v in args), encoding="utf-8", newline="\n")
    return str(toml_path), str(dataset_path)


# ------------------------------------------------------------ approval
def approve(cfg, name, by, said):
    """Record the user's approval of the dataset as it is now. `said` is the user's own typed words, verbatim.
    Returns the record. Refuses empty words, and a dataset that is not built."""
    by, said = str(by or "").strip(), str(said or "").strip()
    if not by or not said:
        raise DatasetError("approve needs --by NAME and --said \"<the user's own typed words>\": the approval is "
                           "the user's, in their own words, never a relayed or summarised message")
    meta = dataset.load_meta(cfg, name)
    record = {"dataset_hash": captions.dataset_hash(cfg, name), "by": by, "said": said,
              "at": datetime.datetime.now().isoformat(timespec="seconds")}
    meta["approval"] = record
    dataset._write_json(dataset.folder(cfg, name) / "meta.json", meta)
    return record


def approved(cfg, name):
    """True when the dataset has an approval and its hash is still the dataset's current one."""
    approval = dataset.load_meta(cfg, name).get("approval")
    if not isinstance(approval, dict) or not approval.get("dataset_hash"):
        return False
    try:
        return captions.dataset_hash(cfg, name) == approval["dataset_hash"]
    except DatasetError:
        return False

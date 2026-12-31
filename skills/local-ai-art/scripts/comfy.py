"""Drive the local ComfyUI art stack from the command line.

Normally called through comfy.ps1, which finds the right Python from the per-user profile
(~/.claude/local-art-studio/local-ai-art.json):
  & "<skill>\\scripts\\comfy.ps1" <command> ...
This version supports Windows only (the ComfyUI Windows portable build); Linux/macOS come in a later version.
Direct form: <stack python> -I comfy.py <command> ...

Commands
  status                         Is ComfyUI up? GPU memory, installed models.
  start                          Start ComfyUI (127.0.0.1:8188) if it is not running.
  free / stop [--force]          Unload models from GPU memory / stop ComfyUI (before gaming). Both refuse
                                 while jobs are running or queued; stop --force stops anyway.
  txt2img   --prompt TAGS        Anime image with NoobAI-XL.
  img2img   --image P --prompt   Repaint an existing image (keeps pose/design at --denoise 0.5).
  animate   --image P --prompt   Image -> ~5 s video with Wan 2.2 or AnimeGen (--loop for a seamless loop,
                                 --large for a finished shot).
  upscale   --image P            Upscale 4x with Real-ESRGAN (--model for another catalogue upscaler).
  upscale-video --video P        Upscale and sharpen a finished clip with SeedVR2 (needs the video_upscale group).
  cutout    --image P            Remove the background with BiRefNet -> RGBA PNG (--clean: largest blob only).
  image3d   --image P            Image -> GLB with TRELLIS.2 (cuts out first unless the image has alpha).
                                 Needs the hand-placed DINOv3 encoder (exit 7), 24 GB video memory (exit 3).
  run       WORKFLOW.json        Any API-format workflow; --set NODE.INPUT=JSON, --upload NODE.INPUT=FILE.
  repeat    PICTURE.png          Render a saved picture again from the record inside it, then compare every pixel with
                                 the original (exit 1 when they differ). Not for clips or repaint results.
  polish-loop VIDEO              Drop the duplicate last frame and blend the tail into frame 0.
  inspect   VIDEO                Frame strip JPG + motion / loop-seam numbers (lets you "see" a video).
  sheet     IMG... --out F.jpg   Labelled contact sheet of images.
  pixelate  IMAGE_OR_CLIP --out   Snap pixel-art-looking output onto a true pixel grid and one locked palette
                                 (--key green, --cell N, --grid WxH or --grid-from EARLIER_RUN, --palette FILE or
                                 --colors N, --strict). The grid is checked by a round trip. No GPU.
  pixel-export FRAMES_DIR --out DIR   Pixel-art frames -> MP4, GIF, still and sheet, enlarged by whole numbers
                                 only (--fps, --scale N or --size WxH, --bg RRGGBB). No GPU.
  layer-start / layer-shot       A character on green, then her clip over one fixed painting of the set, so the
                                 background can't change during the shot. No GPU.
  clip-hold CLIP --area "X,Y X,Y X,Y ..." --out   Keep one stiff part (an emblem, a buckle) as in the first frame,
                                 when the model flutters it. No GPU.
  clip-check CLIP... --start P --mouth X,Y,W,H   Compare takes of one near-still shot with its start picture: mouth
                                 opening, named parts (--part NAME=X,Y,W,H), eyes. Exit 1 when all are rejected.
  strike-cut --pull CLIP:A-B --stab CLIP:A-B --out   Time a thrust or blow so it reads as a strike: quick pull-back,
                                 hold, a stab of 3 frames, a held full reach. No GPU.
  cut-cycle / loop-repick / repaint / repaint-sprite   take --guard [--accept "why"]: the result is checked
                                 before it may replace the kept file (see `guard`).
  batch     JOBS.json --out DIR --manifest M.json   Many images from a jobs file; every model's licence is checked
                                 first (exit 5), results + a shared manifest are merged safely (--resume, --only).
  review    --manifest M --selection S --out review.html   Standalone HTML review page; marks rejects.
  make-pose-sheet --out P.png    Front / 3-4 / side / back OpenPose skeleton sheet for the OpenPose ControlNet.
  render-guides MODEL --out DIR  Depth, normal, line, clay and mask guides of a 3D model from up to five sides, with
                                 Blender on the CPU (exit 2 without Blender). Lists parts that seem to float.
  render-shots SHOTS.json --out DIR   Anime-lit shots with camera moves from 3D models, one MP4 per shot, with Blender
                                 (exit 2 without it). Look at --still first. Uses the GPU, not ComfyUI.
  retarget MOVES.glb CHARACTER.vrm --out FILE.vrm [--clip NAME]...
                                    Put another skeleton's animations on a character. --list shows what MOVES holds.
  act CHARACTER.vrm PLAN.json --out FILE.vrm
                                    Swinging hair, blinks, looks, expressions and speech for a character. --list shows what it can do.
  fight FIGHT.json --out DIR        Two characters trade blows: times each hit and stands them so that it lands.
                                    Exit 1 when a blow misses or goes through (references/fight.md).
  build-model SCRIPT.py --out DIR   Run a modelling script in Blender; each collection it makes becomes a GLB.
  film      new | round | judge | status | say | finish   The loop from one prompt to a finished 3D film: rounds,
                                 limits, verdicts, and consistency as a gate (references/film-loop.md).
  check-guided --image P --mask M   IoU / fill / spill of a painted image against its guide silhouette.
  guard     check|approve|baseline PATH...   Asset guard: check files against artguard.json, record approvals.
  design    new|sheet|judge|check DIR   Lock an approved character, costume, ship or set, and pass a new picture only
                                 when every part of it was looked at and none has drifted (exit 1 otherwise).
  license   list | accept ID     Model licences: which need the user's OK, and record that OK.
                                 Run `accept` only after the user has agreed to that licence in chat.

Every generating command prints `output <path>` lines; files are copied to --out (a folder).
A catalogue model whose outputs are not plainly commercial-OK stops the command with exit code 5
and a message naming the model, its licence and the accept command, until the user accepts it.
"""
import argparse, datetime, glob, json, math, os, pathlib, re, shutil, subprocess, sys, time, urllib.error, urllib.request, uuid

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(SCRIPTS_DIR)
sys.path.insert(0, SCRIPTS_DIR)  # python -I leaves the script folder off sys.path
import lart_profile  # noqa: E402

WORKFLOWS = os.path.join(SKILL_DIR, "assets", "workflows")
MANIFEST_PATH = os.path.join(SKILL_DIR, "assets", "models.json")

# Set by init(); importing this module must work without a profile (tests rely on it).
CONFIG = {}
STACK = COMFY = PORT = BASE = DEFAULT_OUT = LOGS = PYTHON = MAIN_PY = MODELS = None


def stack_paths(cfg):
    """Where the stack lives: profile values when present, else the Windows portable defaults.
    Pure function. A config with no `platform` (legacy config.json) is a Windows portable install.
    Any other platform exits with a clear message: this version supports Windows only."""
    plat = cfg.get("platform") or "windows"
    if plat != "windows":
        sys.exit(f"This local-ai-art profile is for platform '{plat}', but this version supports Windows only "
                 "(Linux and macOS come in a later version). Set up on a Windows PC with Install-Stack.ps1 -Plan.")
    # (comfy.ps1 prints the same message before it looks for the stack's Python.)
    stack = cfg["stack_dir"]
    pp = pathlib.PureWindowsPath
    comfy_dir = cfg.get("comfy_dir") or str(pp(stack) / "ComfyUI_windows_portable" / "ComfyUI")
    python = cfg.get("python") or str(pp(stack) / "ComfyUI_windows_portable" / "python_embeded" / "python.exe")
    return {
        "comfy_dir": comfy_dir,
        "python": python,
        "models_dir": cfg.get("models_dir") or str(pp(stack) / "models"),
        "main_py": str(pp(comfy_dir) / "main.py"),
    }


def _same_dir(a, b):
    """True when a and b name the same folder (junctions and symlinks count as the same)."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def refresh_skill_dir(cfg, skill_dir=None):
    """Point the profile's skill_dir at this skill's folder when it is missing, gone or another folder.
    A plugin update moves the skill (the plugin cache is versioned), and other skills find the launcher
    through skill_dir. Saves the profile only when something changed; returns True if it did."""
    skill_dir = skill_dir or SKILL_DIR
    old = cfg.get("skill_dir")
    if old and os.path.isdir(old) and _same_dir(old, skill_dir):
        return False
    cfg["skill_dir"] = skill_dir
    try:
        lart_profile.save("local-ai-art", cfg)
    except OSError as e:
        print(f"warning: could not update skill_dir in the profile ({e})", file=sys.stderr)
        return False
    return True


def init():
    """Load the per-user profile (migrating a legacy config.json once) and set the path globals."""
    global CONFIG, STACK, COMFY, PORT, BASE, DEFAULT_OUT, LOGS, PYTHON, MAIN_PY, MODELS
    CONFIG = lart_profile.load("local-ai-art", legacy_config=lart_profile.find_legacy(SKILL_DIR, "local-ai-art"))
    if not CONFIG:
        print("local-ai-art is not set up on this PC yet (no profile). Follow 'Setup' in SKILL.md "
              "(start with: Install-Stack.ps1 -Plan).", file=sys.stderr)
        sys.exit(2)
    paths = stack_paths(CONFIG)  # exits first on a non-Windows profile
    refresh_skill_dir(CONFIG)
    STACK = CONFIG["stack_dir"]
    PORT = int(CONFIG.get("port", 8188))
    COMFY, PYTHON, MAIN_PY, MODELS = paths["comfy_dir"], paths["python"], paths["main_py"], paths["models_dir"]
    BASE = f"http://127.0.0.1:{PORT}"
    DEFAULT_OUT = os.path.join(STACK, "outputs")
    LOGS = os.path.join(STACK, "logs")


# ---------------------------------------------------------------- licences
def load_manifest():
    with open(MANIFEST_PATH, encoding="utf-8-sig") as f:
        return json.load(f)


def require_license(model_id, cfg, manifest):
    """Return if the model's outputs are commercial-OK or the user accepted its licence; else exit 5.
    Ids not in the catalogue are the user's own models: nothing to check."""
    m = next((m for m in manifest.get("models", []) if m.get("id") == model_id), None)
    if m is None or m.get("commercial_output") == "yes":
        return
    if model_id in (cfg.get("licenses_accepted") or {}):
        return
    print(f"model {model_id} uses licence {m['license']}: {m['license_summary']} ({m['license_url']}). "
          f"If the user agrees, run: comfy license accept {model_id}", file=sys.stderr)
    sys.exit(5)


WEIGHTS_EXT = (".safetensors", ".sft", ".ckpt", ".pt", ".pth", ".bin", ".gguf")
# Inputs of a LoRA node that name something else than its LoRA.
LORA_TAG = re.compile(r"<(?:lora|lyco):([^:<>]+)", re.IGNORECASE)
# ComfyUI's own prompt nodes: a <lora:...> tag there is only text. Custom prompt nodes load the file.
CORE_PROMPT_NODES = {"CLIPTextEncode", "CLIPTextEncodeSDXL", "CLIPTextEncodeSDXLRefiner", "CLIPTextEncodeFlux",
                     "CLIPTextEncodeSD3", "CLIPTextEncodeHunyuanDiT", "CLIPTextEncodeLumina2"}
NOT_LORA_KEY = re.compile("ckpt|checkpoint|unet|vae|clip|control|diffusion", re.IGNORECASE)


def _file_name(value):
    return value.replace("\\", "/").rsplit("/", 1)[-1]


def catalogue_file_names(manifest):
    """File name -> catalogue id, for every entry's dest base name and its aliases (other names the same
    weights go by, e.g. the TRELLIS.2 template's DINOv3 file). check_manifest keeps these names unique."""
    by_file = {}
    for m in manifest.get("models", []):
        if m.get("dest"):
            by_file.setdefault(_file_name(m["dest"]), m["id"])
        for alias in m.get("aliases") or []:
            by_file.setdefault(_file_name(alias), m["id"])
    return by_file


def _input_strings(value, key=""):
    """(key, string) for every string in a node's inputs, however deep: custom loaders nest file names in objects
    and lists ({"lora_1": {"on": true, "lora": "x.safetensors"}}). An entry switched off ("on": false) is not loaded,
    so it is left out."""
    if isinstance(value, str):
        yield key, value
    elif isinstance(value, dict):
        if value.get("on") is not False:
            for k, v in value.items():
                yield from _input_strings(v, str(k))
    elif isinstance(value, list):
        for v in value:
            yield from _input_strings(v, key)


def _node_strings(wf):
    """(class_type, key, string) for each node of an API-format workflow. ComfyUI's own prompt nodes only hold
    text."""
    for node in wf.values():
        if isinstance(node, dict):
            ct = str(node.get("class_type", ""))
            if ct not in CORE_PROMPT_NODES:
                for key, v in _input_strings(node.get("inputs") or {}):
                    yield ct, key, v


def models_in_workflow(wf, manifest):
    """Catalogue ids of the model files a workflow names in any node, matched by file name (or alias)."""
    by_file = {name.lower(): mid for name, mid in catalogue_file_names(manifest).items()}
    for name, mid in list(by_file.items()):  # some custom loaders drop the extension
        by_file.setdefault(os.path.splitext(name)[0], mid)
    return list(dict.fromkeys(by_file[f] for f in (_file_name(v).lower() for _, _, v in _node_strings(wf)) if f in by_file))


def _loras_on_disk():
    """File name without its extension -> path below models\\loras, for every weights file there. A name in two folders
    keeps both paths."""
    root = os.path.join(MODELS, "loras") if MODELS else ""
    found = {}
    for folder, _, names in os.walk(root) if root else ():
        for n in sorted(names):
            stem, ext = os.path.splitext(n)
            if ext.lower() in WEIGHTS_EXT:
                rel = os.path.relpath(os.path.join(folder, n), root).replace(os.sep, "/")
                found.setdefault(stem.lower(), []).append(rel)
    return found


def _lora_paths(name, disk):
    """The files below models\\loras a name can mean: with or without its folder and its extension."""
    want = name.replace("\\", "/").strip("/").lower()
    stem = want.rsplit("/", 1)[-1]
    if stem.endswith(WEIGHTS_EXT):
        stem = os.path.splitext(stem)[0]
    near = [f for f in disk.get(stem, [])
            if not want.endswith(WEIGHTS_EXT) or _file_name(f).lower() == _file_name(want)]
    exact = [f for f in near if want in (f.lower(), os.path.splitext(f.lower())[0])]
    return exact or near


def loras_in_workflow(wf):
    """The LoRA files a workflow names: a LoraLoader's lora_name, a <lora:NAME:1> tag outside ComfyUI's own prompt
    nodes, and in any other node a weights file under a key that says lora, or in a node whose class says LoRA.
    A tag, or a name without its extension, is looked up in models\\loras; when it isn't there, a tag still counts
    (as it is written) and a bare word does not."""
    found, disk = [], None
    for ct, key, v in _node_strings(wf):
        core = ct.startswith("LoraLoader") and key == "lora_name"
        named = "lora" in key.lower() or ("lora" in ct.lower() and not NOT_LORA_KEY.search(key))
        tags = [t.strip() for t in LORA_TAG.findall(v)]
        if tags or (named and not core and not v.lower().endswith(WEIGHTS_EXT)):
            disk = _loras_on_disk() if disk is None else disk
            files = [f for t in tags for f in _lora_paths(t, disk) or [t]] if tags else _lora_paths(v, disk)
        else:
            files = [v] if core or named else []
        found += [f for f in files if f not in found]
    return found


def _registry(cfg=None):
    """The LoRA registry pointed at this stack's models folder (the profile's models_dir; cfg is only used when
    init() has not run, as in the licence tests)."""
    from lart_art.lora import registry
    md = MODELS or (stack_paths(cfg)["models_dir"] if cfg and cfg.get("stack_dir") else None)
    if md:
        registry.use(md)
    return registry


def require_lora_licenses(lora, cfg, manifest):
    """Exit 5 unless the licences behind a registered LoRA are accepted: its base model's (a LoRA trained on a
    restricted checkpoint inherits the restriction) and, when it names a catalogue model, its registered licence."""
    for mid in _registry(cfg).license_ids(lora, manifest):
        require_license(mid, cfg, manifest)


def check_workflow_loras(wf, cfg, manifest):
    """A LoRA file that is not a catalogue file must be a registered LoRA (comfy lora register), else exit 5, whichever
    node loads it. Catalogue LoRAs (the Wan speed LoRAs) are mapped by file name in models_in_workflow."""
    by_file = {name.lower() for name in catalogue_file_names(manifest)}
    for v in loras_in_workflow(wf):
        if _file_name(v).lower() in by_file:
            continue
        registry = _registry(cfg)
        try:
            lora = registry.for_file(v)
        except registry.LoraError as e:
            sys.exit(str(e))
        if lora is None:
            print(f"LoRA file {v} is not registered, so its licence is unknown. If the user has its licence, run: "
                  "comfy lora register FILE --name NAME --base ID --licence ID --commercial yes|restricted|no "
                  "--source URL", file=sys.stderr)
            sys.exit(5)
        require_lora_licenses(lora, cfg, manifest)


def check_workflow_licenses(wf, cfg, manifest):
    for mid in models_in_workflow(wf, manifest):
        require_license(mid, cfg, manifest)
    check_workflow_loras(wf, cfg, manifest)


def cmd_license(a):
    manifest = load_manifest()
    accepted = CONFIG.get("licenses_accepted") or {}
    if a.action == "list":
        for m in manifest["models"]:
            mid = m["id"]
            if mid in accepted:
                state = f"accepted ({accepted[mid]})"
            elif m["commercial_output"] == "yes":
                state = "no acceptance needed"
            else:
                state = "not accepted"
            print(f"{mid:<22} {m['commercial_output']:<11} {state:<24} {m['license']}")
        return
    if not a.id:
        sys.exit("usage: comfy license accept <id>   (ids: comfy license list)")
    if a.id not in {m["id"] for m in manifest["models"]}:
        sys.exit(f"unknown model id '{a.id}' (see: comfy license list)")
    if a.id in accepted:
        print(f"{a.id}: already accepted ({accepted[a.id]})")
        return
    cfg = lart_profile.load("local-ai-art")
    cfg.setdefault("licenses_accepted", {})[a.id] = datetime.date.today().isoformat()
    path = lart_profile.save("local-ai-art", cfg)
    CONFIG.update(cfg)
    print(f"{a.id}: licence accepted on {cfg['licenses_accepted'][a.id]} (saved in {path})")


def _lora_licence_check(jobs):
    """The licences batch.run would check for `jobs` (exit 5 when one is open), before `lora expand` runs the pick
    cut-out in ComfyUI: an unaccepted base must stop the run before any ComfyUI work."""
    from lart_art import batch
    manifest = load_manifest()
    _registry()
    batch.check_licenses(jobs, manifest, lambda mid: require_license(mid, CONFIG, manifest), CONFIG.get("style_defaults"))


def _lora_cutout(src, dst):
    """BiRefNet cut-out of `src` written to `dst` (RGBA PNG), for `lora expand --pose-mode sheet`. Exits (and the
    caller falls back to the uncut image) when the cutout group is not installed, a licence is open or ComfyUI is down."""
    import shutil
    import tempfile
    from lart_art import graphs
    manifest = load_manifest()
    require_license("birefnet", CONFIG, manifest)
    _require_models(manifest, ["birefnet"])
    require_up()
    wf = graphs.build_cutout(stage_input(src), catalogue=manifest)
    check_workflow_licenses(wf, CONFIG, manifest)
    with tempfile.TemporaryDirectory() as tmp:
        made = [p for p in submit(wf, tmp, "lora-cutout") if p.lower().endswith(".png")]
        if not made:
            raise RuntimeError("the cut-out made no image")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy(made[0], dst)


def _lora_dataset(a):
    """lora new / add / expand: the dataset workspace (lart_art.lora.dataset)."""
    from lart_art.lora import dataset
    try:
        if a.action == "new":
            if not a.file or not a.kind:
                sys.exit("usage: comfy lora new NAME --kind character|style|object|outfit [--base sdxl_base|noobai] "
                         "--trigger WORD [--class \"1girl\"]   (an outfit: --trigger SUBSET=WORD, once per subset)")
            r = dataset.new(CONFIG, a.file, a.kind, base=a.base, triggers=a.trigger, class_tag=a.class_tag)
            m = r["meta"]
            print(f"dataset {m['name']} ({m['kind']}, base {m['base']}, trigger {m['triggers']}) in {r['path']}")
            print(f"next: comfy lora add {m['name']} IMAGE... --source user-own|generated-local|licensed")
            return
        if not a.file:
            sys.exit(f"usage: comfy lora {a.action} NAME ...")
        if a.action == "add":
            ids = [i for i in (a.ids or "").split(",") if i]
            r = dataset.add(CONFIG, a.file, a.rest, source=a.source, from_manifest=a.from_manifest, ids=ids,
                            crop_figures=a.crop_figures, subset=a.subset)
            print(f"added {len(r['added'])} image(s) to {a.file}: {', '.join(r['added'])}")
            for w in r["warnings"]:
                print(w)
            return
        r = dataset.expand(CONFIG, a.file, zoom=a.zoom, lighting=a.lighting, poses=a.poses, pose_sheet=a.pose_sheet,
                           headings=a.headings, subject=a.prompt, front=a.front,
                           lighting_mode=getattr(a, "lighting_mode", None) or "structured",
                           pose_mode=getattr(a, "pose_mode", None) or "sheet", cutout=_lora_cutout,
                           licence_check=_lora_licence_check,
                           run_batch=lambda *args, **kw: run_batch_file(*args, **kw))
    except (dataset.DatasetError, ValueError, TimeoutError) as e:
        sys.exit(str(e))
    print(f"expanded {a.file}: {len(r['added'])} new candidate(s), {r['jobs']} batch job(s), {len(r['failed'])} failed "
          "(candidates stay out of training until the gate keeps them)")
    for w in r["warnings"]:
        print(w)
    if r["failed"]:
        sys.exit(f"jobs that made no image: {', '.join(r['failed'])}")


def _lora_gate(a):
    """lora gate / sheet / mark / calibrate: the dataset gates and review sheet (lart_art.lora.gate)."""
    from lart_art.lora import dataset, gate
    if not a.file:
        sys.exit(f"usage: comfy lora {a.action} NAME ...")
    floor = a.floor if a.floor is not None else gate.FLOOR
    try:
        if a.action == "gate":
            group = [g for g in (a.group or "").split(",") if g]
            gate.run(CONFIG, a.file, group=group or None, floor=floor)
        elif a.action == "calibrate":
            gate.calibrate(CONFIG, [n for n in a.file.split(",") if n])
        elif a.action == "sheet":
            if not a.out:
                sys.exit("usage: comfy lora sheet NAME --out SHEET.html")
            r = gate.sheet(CONFIG, a.file, a.out, floor=floor)
            print(f"sheet: {r['shown']} image(s) in {r['html']} (needs-eyes and low-similarity first)")
            print(f"decide with: comfy lora mark {a.file} FILE keep|reject --reason TEXT")
        else:
            if len(a.rest) != 2 or a.rest[1] not in ("keep", "reject"):
                sys.exit(f"usage: comfy lora mark {a.file} FILE keep|reject [--reason TEXT] [--view TAGS]")
            i = gate.mark(CONFIG, a.file, a.rest[0], a.rest[1], a.reason, view=getattr(a, "view", None))
            print(f"{i['file']}: {i['status']} ({i['reason']})")
            if getattr(a, "view", None) is not None and i.get("origin") not in ("pose", "heading"):
                print("note: --view is mainly for pose and heading images; it is set on this one too", file=sys.stderr)
    except gate.NotSetUp as e:
        print(str(e), file=sys.stderr)
        sys.exit(2)
    except gate.EmbedError as e:
        sys.exit(f"{e} (the work of the earlier gates is saved; run lora gate again)")
    except (dataset.DatasetError, ValueError, OSError) as e:
        sys.exit(str(e))


def _vram_gb():
    """This PC's video memory in GB from ComfyUI's /system_stats, or None when it can't say (not running)."""
    try:
        s = call("/system_stats", timeout=5)
        return max((d.get("vram_total", 0) for d in s.get("devices", [])), default=0) / 2**30 or None
    except Exception:
        return None


def _print_plan(plan):
    from lart_art.lora import config
    for line in config.status_lines(plan):
        print(line)
    warning = config.override_warning(plan)
    if warning:
        print("warning: " + warning, file=sys.stderr)


def _lora_build(a):
    """lora build / prune / config / approve: the training folders, captions, config and the user's approval."""
    from lart_art.lora import captions, config, dataset
    if not a.file:
        sys.exit(f"usage: comfy lora {a.action} NAME ...")
    try:
        if a.action == "build":
            r = captions.build(CONFIG, a.file)
            for f, n in r["folders"].items():
                print(f"img/{f}: {n} image(s)")
            for w in r["warnings"]:
                print(w, file=sys.stderr)
            print(f"built {r['images']} image(s); dataset hash {r['dataset_hash'][:16]}")
            print(f"next, in this order: comfy lora prune {a.file} (identity tags; characters and outfits), "
                  f"comfy lora config {a.file}, show the user the captions, then comfy lora approve {a.file} --by --said "
                  "(their own typed words)")
        elif a.action == "prune":
            share = a.share if a.share is not None else captions.SHARE
            for f, r in captions.prune(CONFIG, a.file, share=share).items():
                print(f"{f}: {r['captions']} caption(s), {len(r['removed'])} identity tag(s) removed"
                      + (f" ({', '.join(r['removed'][:12])})" if r["removed"] else ""))
            print("prune rebuilds the captions from the originals in captions_full: hand edits made since the last "
                  "prune are replaced")
            print(f"dataset hash now {captions.dataset_hash(CONFIG, a.file)[:16]} (an earlier approval no longer applies)")
        elif a.action == "config":
            vram = a.vram if a.vram is not None else _vram_gb()
            if a.steps is not None:
                raw = str(a.steps).strip().lower()
                config.set_steps_override(CONFIG, a.file, None if raw == "auto" else int(raw))
                from lart_art.lora import train
                rec = train.read_run(train.output_dir(CONFIG, a.file), a.file)
                if rec and rec.get("status") != "finished":
                    print("warning: this dataset has an unfinished training run; changed steps change its settings, so "
                          "the next lora train starts fresh and removes the resumable states", file=sys.stderr)
            toml, dtoml = config.write(CONFIG, a.file, vram_gb=vram)
            _print_plan(config.training_plan(CONFIG, a.file))
            note = f"{vram:.0f} GB video memory" if vram else "video memory unknown, so gradient checkpointing is on"
            print(f"config: {toml}\ndataset config: {dtoml}\n({note})")
        else:
            r = config.approve(CONFIG, a.file, a.by, a.said)
            print(f"approved {a.file}: dataset hash {r['dataset_hash'][:16]}, by {r['by']}, at {r['at']}")
            print("training plan (not covered by the approval; change it with comfy lora config NAME --steps N):")
            _print_plan(config.training_plan(CONFIG, a.file))
            print("any later build, prune or caption edit needs a new approval")
    except (dataset.DatasetError, ValueError, OSError) as e:
        sys.exit(str(e))


def _comfy_queue_busy():
    """True when ComfyUI is up and has jobs, or is too busy to say (loading a model). False when it isn't running."""
    if not is_up():
        return False
    try:
        q = call("/queue", timeout=30)
    except Exception:
        return True
    return bool(q.get("queue_running") or q.get("queue_pending"))


def _lora_train(a):
    """lora train NAME [--detach]: the gates, then training (lart_art.lora.train). Exit 1 not approved / game running /
    queue busy / already trained from this exact set / run failed, 2 trainer not working, 3 below the training tier,
    5 base licence not accepted."""
    import contextlib
    from lart_art.lora import config, dataset, registry, train, trainer
    if not a.file:
        sys.exit("usage: comfy lora train NAME [--detach]")
    name = a.file
    try:
        with contextlib.ExitStack() as held:
            meta = dataset.load_meta(CONFIG, name)
            if not config.approved(CONFIG, name):
                sys.exit(f"'{name}' has no approval for its current captions and images. Show the user the captions, "
                         f"then run comfy lora approve {name} --by NAME --said \"<their own typed words>\" (any later "
                         "change to an image or caption needs a new approval; a crashed run resumes with no new approval).")
            _print_plan(config.training_plan(CONFIG, name))  # also lands in train.launch.log of a detached run
            manifest = load_manifest()
            require_license(meta["base"], CONFIG, manifest)  # a restricted base must be accepted (exit 5)
            vram = _check_tier(manifest, "training", "LoRA training", "Not training.", strict=True)
            # One training run at a time on this stack. A detached run takes the lock in its own process.
            if a.detach:
                train.check_free(CONFIG)
            else:
                held.enter_context(train.lock(CONFIG, name))
                others = train.running(CONFIG)
                if others:
                    sys.exit(f"training is already running for {', '.join(others)}: wait for it, or end it with "
                             f"comfy lora stop {others[0]}")
            apps = gpu_apps()
            print("other GPU apps (look for a game here before generating):", ", ".join(apps) if apps else "none detected")
            games = train.games_running(CONFIG)
            if games:
                sys.exit(f"a game is running ({', '.join(games)}): training would take the GPU from it. Ask the user to "
                         "close it, then run this again (the profile's `games` list names these programs).")
            if _comfy_queue_busy():
                sys.exit("ComfyUI has jobs running or queued (maybe another session's). Wait for them, then run this "
                         "again; never stop ComfyUI with jobs queued.")
            problems = trainer.check(CONFIG)
            if problems:
                print("the LoRA trainer is not working:", file=sys.stderr)
                for p in problems:
                    print(f"  {p}", file=sys.stderr)
                print("re-run Install-Stack.ps1 -Plan -Groups training (the install needs the user's typed OK)",
                      file=sys.stderr)
                sys.exit(2)
            train.refuse_if_done(CONFIG, name, vram_gb=vram)  # the same set and settings as the finished LoRA
            if a.detach:
                if train.detach(CONFIG, name):
                    sys.exit("could not start Train-Lora.ps1 (see above)")
                print(f"training {name} started in its own process. Progress: comfy lora status {name}; log: "
                      f"{train.log_file(CONFIG, name)}. End it (the newest state is kept) with: comfy lora stop {name}")
                return
            if is_up():
                cmd_free(argparse.Namespace())  # nothing to free when ComfyUI isn't running
            print(f"training {name} (this blocks until it finishes; --detach runs it in the background)", flush=True)
            r = train.run(CONFIG, name, vram_gb=vram)
    except train.Busy as e:
        sys.exit(str(e))
    except (dataset.DatasetError, train.TrainError, registry.LoraError, ValueError, OSError) as e:
        sys.exit(str(e))
    print(f"trained {name}: {r['steps']} steps in {r['minutes']} min{' (resumed)' if r['resumed'] else ''}; {r['output']}")
    print(f"it can't be used until a step is picked: comfy lora pick {name} --step N|final")


def _lora_eval(a):
    """lora eval NAME [--strength S]: render every checkpoint (and a no-LoRA baseline) on fixed prompts and seeds, then
    write the review page (lart_art.lora.evaluate). Needs ComfyUI: run the shared-GPU checks first."""
    from lart_art.lora import dataset, evaluate, registry, train
    if not a.file:
        sys.exit("usage: comfy lora eval NAME [--strength 0.85] [--subset TRIGGER,...] [--prompts FILE]")
    _registry()
    try:
        evaluate.refuse_if_training(CONFIG, a.file)
        train.check_free(CONFIG)  # no training run holds the GPU
        apps = gpu_apps()
        print("other GPU apps (look for a game here before generating):", ", ".join(apps) if apps else "none detected")
        games = train.games_running(CONFIG)
        if games:
            sys.exit(f"a game is running ({', '.join(games)}): the eval grid would take the GPU from it. Ask the user "
                     "to close it, then run this again (the profile's `games` list names these programs).")
        if _comfy_queue_busy():
            sys.exit("ComfyUI has jobs running or queued (maybe another session's). Wait for them, then run this "
                     "again; never stop ComfyUI with jobs queued.")
        r = evaluate.run(CONFIG, a.file, strength=a.strength, subset=a.subset, prompts=getattr(a, "prompts", None),
                         run_batch=lambda *args, **kw: run_batch_file(*args, **kw))
    except (evaluate.EvalError, train.Busy, dataset.DatasetError, registry.LoraError, ValueError, TimeoutError,
            OSError) as e:
        sys.exit(str(e))
    print(f"eval {a.file}: {r['jobs']} job(s) over {', '.join(r['labels'])}; {len(r['done'])} image(s) on the grid, "
          f"{len(r['failed'])} missing")
    for line in r["lines"]:
        print(line)
    print(r["advice"])
    for n in r["notes"]:
        print(n)
    if r["html"]:
        print("output", r["html"])
    print("run `comfy free` when done (it releases the models the grid loaded)")
    if r["failed"]:
        sys.exit(f"jobs that made no image: {', '.join(r['failed'])} (run lora eval again to fill them in)")
    print(f"then: comfy lora pick {a.file} --step N|final [--strength S]")


def _lora_pick(a):
    """lora pick NAME --step N|final [--strength S]: make one checkpoint the LoRA, so --lora NAME works."""
    from lart_art.lora import dataset, evaluate, registry
    if not a.file or not a.step:
        sys.exit("usage: comfy lora pick NAME --step N|final [--strength S]")
    _registry()
    try:
        lo = evaluate.pick(CONFIG, a.file, a.step, strength=a.strength)
        warn = evaluate.pick_warning(CONFIG, a.file, a.step)
    except (evaluate.EvalError, dataset.DatasetError, registry.LoraError, ValueError, OSError) as e:
        sys.exit(str(e))
    print(f"picked {a.step} for {lo.name}: strength {lo.strength:g}, commercial_output {lo.commercial_output}. "
          f"Use it with: --lora {lo.name}")
    if warn:
        print(warn)
    print("run `comfy free` so ComfyUI reloads it")


def _lora_stop(a):
    from lart_art.lora import dataset, train
    if not a.file:
        sys.exit("usage: comfy lora stop NAME")
    try:
        was, state = train.stop(CONFIG, a.file)
    except (dataset.DatasetError, train.TrainError, ValueError, OSError) as e:
        sys.exit(str(e))
    print(f"stopped training {a.file}." if was else f"{a.file} is not training (no live process recorded).")
    print(f"newest state kept: {state}" if state else "no saved state yet: the next run starts from step 0.")
    print(f"resume with: comfy lora train {a.file}  (add --detach to run it in the background)")


def _lora_status(a):
    from lart_art.lora import dataset, train
    try:
        rows = train.all_states(CONFIG)
    except (dataset.DatasetError, OSError) as e:
        sys.exit(str(e))
    if a.file:
        rows = [r for r in rows if r[0] == a.file]
        if not rows:
            sys.exit(f"no dataset called '{a.file}'")
    if not rows:
        print("no datasets yet (comfy lora new NAME --kind ... --trigger WORD)")
        return
    for name, state, last in rows:
        print(f"{name:<20} {state}" + (f"  | {last}" if last else ""))


def cmd_lora(a):
    if getattr(a, "steps", None) is not None and a.action != "config":
        sys.exit(f"--steps belongs to `lora config NAME --steps N` (it is saved and `lora {a.action}` uses the saved "
                 "plan); it does nothing for this command")
    if a.action == "train":
        return _lora_train(a)
    if a.action == "stop":
        return _lora_stop(a)
    if a.action == "eval":
        return _lora_eval(a)
    if a.action == "pick":
        return _lora_pick(a)
    if a.action == "status":
        return _lora_status(a)
    if a.action in ("new", "add", "expand"):
        return _lora_dataset(a)
    if a.action in ("build", "prune", "config", "approve"):
        return _lora_build(a)
    if a.action in ("gate", "sheet", "mark", "calibrate"):
        return _lora_gate(a)
    registry = _registry()
    try:
        if a.action == "list":
            loras = registry.all()
            for name, problem in registry.unreadable():
                print(f"{name:<20} UNREADABLE: {problem}")
            if not loras and not registry.unreadable():
                print("no LoRAs registered (comfy lora register FILE --name N --base ID --licence ID "
                      "--commercial yes|restricted|no --source URL)")
                return
            print(f"{'name':<20} {'kind':<10} {'base':<22} {'strength':<9} {'commercial_output':<18} triggers")
            for lo in loras:
                print(f"{lo.name:<20} {lo.kind:<10} {lo.base:<22} {lo.strength:<9g} {lo.commercial_output:<18} "
                      f"{', '.join(lo.triggers)}")
            return
        if a.kind and a.kind not in registry.KINDS:
            sys.exit(f"--kind for register is one of {', '.join(registry.KINDS)}, got '{a.kind}'")
        missing = [f"--{k}" for k in ("name", "base", "licence", "commercial", "source") if not getattr(a, k)]
        if not a.file or missing:
            sys.exit("usage: comfy lora register FILE --name N --base ID --licence ID --commercial yes|restricted|no "
                     f"--source URL   (missing: {', '.join(missing) or 'FILE'})")
        lo = registry.register(a.file, a.name, a.licence, a.commercial, a.source, a.base, kind=a.kind or "style",
                               triggers=a.trigger or [],
                               strength=registry.DEFAULT_STRENGTH if a.strength is None else a.strength,
                               catalogue=load_manifest())
    except registry.LoraError as e:
        sys.exit(str(e))
    print(f"registered LoRA {lo.name} (base {lo.base}, commercial_output {lo.commercial_output}, strength "
          f"{lo.strength:g}) in {registry.folder(lo.name)}")
    if lo.commercial_output != a.commercial:
        print(f"note: commercial_output is {lo.commercial_output}, not {a.commercial}: a LoRA is never more "
              f"commercial than its base model {lo.base}")


NOOB_QUALITY = "masterpiece, best quality, newest, absurdres, highres"
NOOB_NEGATIVE = ("nsfw, worst quality, old, early, low quality, lowres, signature, username, logo, bad hands, "
                 "mutated hands, extra digits, fewer digits, blurry, jpeg artifacts, watermark, text")
VIDEO_NEGATIVE = ("3d, cg, photo, still frame, frozen, blurry, low quality, worst quality, jpeg artifacts, deformed, "
                  "extra fingers, extra hands, bad hands, bad face, smoke, camera movement, zoom, pan, background change, "
                  "subtitles, watermark, text")
VIDEO_MODELS = {
    "wan": ("wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors", "wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors",
            "default", "Anime style. "),
    # AnimeGen ships bf16 (26.6 GB per half); fp8 weight dtype makes each half fit in 32 GB.
    "animegen": ("animegen_i2v_high_noise_bf16.safetensors", "animegen_i2v_low_noise_bf16.safetensors",
                 "fp8_e4m3fn", "Japanese anime style. "),
}


# ---------------------------------------------------------------- HTTP helpers
def call(path, body=None, timeout=60):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw) if raw.strip() else {}  # some endpoints (/free) reply with an empty body


def is_up():
    """Port check, not an HTTP call: while ComfyUI loads a big model (AnimeGen is 26 GB per half)
    its HTTP server can stall for a minute, and a busy server must not look dead."""
    import socket
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=2):
            return True
    except OSError:
        return False


def require_up():
    if not is_up():
        sys.exit(f"ComfyUI is not running on {BASE}. Run: comfy.ps1 start")


def load_wf(name):
    with open(os.path.join(WORKFLOWS, name), encoding="utf-8-sig") as f:
        return json.load(f)


SOURCE_MODELS = {}  # staged input name -> the model files that made it, for the record in the result


def stage_input(path):
    """Copy a local image into ComfyUI's input/claude/ and return the LoadImage name."""
    if not os.path.isfile(path):
        sys.exit(f"input image not found: {path}")
    d = os.path.join(COMFY, "input", "claude")
    os.makedirs(d, exist_ok=True)
    name = f"{uuid.uuid4().hex[:8]}_{os.path.basename(path)}"
    shutil.copy(path, os.path.join(d, name))
    from lart_art import provenance
    made = provenance.read(path)
    if made:
        SOURCE_MODELS[f"claude/{name}"] = made
    return f"claude/{name}"


def _in_queue(pid):
    """True while ComfyUI lists job `pid` as running or pending, or can't say (busy loading a model)."""
    try:
        q = call("/queue", timeout=60)
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        return True
    return any(pid in job for kind in ("queue_running", "queue_pending") for job in q.get(kind) or [])


def submit(wf, out_dir, label, front=False, fresh=()):
    """Queue a workflow (front=True: ahead of the queue), wait for it, copy its outputs into out_dir.
    fresh: node ids that must really run; exit when ComfyUI reused an earlier result of one. Returns the copied paths."""
    from lart_art import provenance
    t0 = time.time()
    try:
        body = {"prompt": provenance.carry(wf, SOURCE_MODELS), "client_id": str(uuid.uuid4()),
                **({"front": True} if front else {})}
        pid = call("/prompt", body, timeout=180)["prompt_id"]
    except urllib.error.HTTPError as e:
        sys.exit(f"ComfyUI rejected the workflow ({e.code}): {e.read().decode(errors='replace')[:1500]}")
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        sys.exit(f"could not hand the job to ComfyUI at {BASE} ({getattr(e, 'reason', None) or e}). "
                 "Check it with: comfy status")
    gone = False  # the last look found the job in neither the history nor the queue
    while True:
        try:
            h = call(f"/history/{pid}", timeout=60)
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if not is_up():
                sys.exit(f"ComfyUI stopped while the job was running; see {os.path.join(LOGS, 'comfyui.err.log')}")
            time.sleep(3)  # busy loading a model; keep waiting
            continue
        if pid in h:
            break
        if gone:  # looked again after the queue check: it did not just finish in between
            sys.exit("the job is no longer in ComfyUI's queue and left no result: the queue was cleared, or ComfyUI "
                     "was restarted. Run the command again")
        gone = not _in_queue(pid)
        if not gone:
            time.sleep(1.5)
    st = h[pid]["status"]
    if st.get("status_str") != "success":
        msgs = [m for m in st.get("messages", []) if m[0] == "execution_error"]
        sys.exit(f"generation failed: {json.dumps(msgs or st)[:1500]}")
    if any(m[0] == "execution_cached" and set(fresh) & set(m[1].get("nodes") or []) for m in st.get("messages", [])):
        sys.exit("ComfyUI reused steps of an earlier run, so this was not a new render. Run the command again")
    os.makedirs(out_dir, exist_ok=True)
    copied = []
    for out in h[pid]["outputs"].values():
        for kind in ("images", "videos", "gifs", "3d"):  # "3d": SaveGLB's list of saved models
            for f in out.get(kind, []) or []:
                if f.get("type", "output") != "output":  # a preview, or the clip a LoadVideo node read
                    continue
                src = os.path.join(COMFY, "output", f.get("subfolder", "").replace("/", os.sep), f["filename"])
                dst = os.path.join(out_dir, f"{label}_{f['filename']}" if label else f["filename"])
                shutil.copy(src, dst)
                copied.append(dst)
    for p in copied:
        print("output", p)
    print(f"done in {time.time() - t0:.1f}s")
    return copied


def snap16(v):
    return max(16, int(round(v / 16)) * 16)


# ---------------------------------------------------------------- commands
# Windows shell processes and ComfyUI's own Python: always on the GPU, never "the user is gaming".
GPU_APP_SKIP = (
    "dwm.exe", "explorer.exe", "python.exe", "SearchHost.exe", "ShellExperienceHost.exe",
    "StartMenuExperienceHost.exe", "TextInputHost.exe", "msedgewebview2.exe", "Widgets.exe",
    "ApplicationFrameHost.exe", "SystemSettings.exe", "LockApp.exe",
)


def parse_gpu_apps(text):
    """Program names from `nvidia-smi --query-compute-apps=process_name` (one full path per line). A process that
    nvidia-smi may not name shows as `[Insufficient Permissions]` or `[N/A]` and is left out."""
    apps = {line.strip().replace("\\", "/").rsplit("/", 1)[-1] for line in text.splitlines()}
    skip = {a.lower() for a in GPU_APP_SKIP}
    return sorted(a for a in apps if a and not a.startswith("[") and a.lower() not in skip)


def gpu_apps():
    """Other programs using the GPU (helps tell whether the user is gaming). [] if nvidia-smi fails."""
    try:
        # Not the plain table: it cuts long paths short, so a game with a long name would go unseen.
        r = subprocess.run(["nvidia-smi", "--query-compute-apps=process_name", "--format=csv,noheader"],
                           capture_output=True, text=True, timeout=15)
    except Exception:
        return []
    return parse_gpu_apps(r.stdout or "")


# Model folders `status` lists (the ones the installer's extra_model_paths.yaml maps and the catalogue uses).
STATUS_FOLDERS = ("checkpoints", "diffusion_models", "loras", "text_encoders", "vae", "controlnet",
                  "model_patches", "upscale_models", "background_removal", "clip_vision")


def catalogue_status(manifest, models_dir):
    """Lines for `status`: per catalogue group with at least one file present, which entries are present and
    which are missing. An entry counts as present when its dest has the catalogue size, or when one of its
    aliases is in the dest's folder (an alias is another name for the same weights; its size isn't known)."""
    groups = []
    for m in manifest.get("models", []):
        if m["group"] not in groups:
            groups.append(m["group"])
    lines = []
    for g in groups:
        entries = [m for m in manifest["models"] if m["group"] == g]
        present, missing = [], []
        for m in entries:
            dest = os.path.join(models_dir, m["dest"].replace("/", os.sep))
            folder = os.path.dirname(dest)
            if os.path.isfile(dest) and os.path.getsize(dest) == m["bytes"]:
                present.append(m["id"])
                continue
            alias = next((x for x in m.get("aliases") or [] if os.path.isfile(os.path.join(folder, x))), None)
            if alias:
                present.append(f"{m['id']} (as {alias})")
            elif os.path.isfile(dest):
                missing.append(f"{m['id']} (wrong size: re-run the installer)")
            else:
                missing.append(m["id"] + (f" (manual download: put it at {dest})" if m.get("manual_download") else ""))
        if not present:
            continue  # group not installed
        line = f"  {g}: {len(present)}/{len(entries)} present: {', '.join(present)}"
        if missing:
            line += f"; MISSING: {', '.join(missing)}"
        lines.append(line)
    return lines


def _pkg_key(name):
    """pip's name normalisation: case-insensitive, runs of - _ . are the same."""
    return re.sub(r"[-_.]+", "-", str(name)).lower()


def package_states(packages, installed):
    """[(name, 'ok' | 'missing')] for the catalogue's python_packages. installed maps a package name to its
    version; ok means the pinned version is there (the pin is exact)."""
    have = {_pkg_key(k): v for k, v in installed.items()}
    return [(p["name"], "ok" if have.get(_pkg_key(p["name"])) == p["version"] else "missing") for p in packages]


def installed_python_packages():
    """{name: version} of what ComfyUI's embedded Python has installed ({} when it can't be asked)."""
    code = ("import importlib.metadata as m, json; "
            "print(json.dumps({d.metadata['Name']: d.version for d in m.distributions() if d.metadata['Name']}))")
    try:
        out = subprocess.run([PYTHON, "-I", "-c", code], capture_output=True, text=True, timeout=60)
        return json.loads(out.stdout) if out.returncode == 0 else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def cmd_status(a):
    print(f"stack: {STACK}  tier: {CONFIG.get('tier', '?')}  video models: {', '.join(installed_video_models()) or 'none'}")
    if not is_up():
        print("ComfyUI: NOT running (start it with: comfy.ps1 start)")
    else:
        try:
            s = call("/system_stats", timeout=30)
            print(f"ComfyUI {s['system'].get('comfyui_version')} at {BASE}")
            for d in s.get("devices", []):
                print(f"  {d['name']}: {d['vram_free'] / 2**30:.1f} GB free of {d['vram_total'] / 2**30:.1f} GB")
            q = call("/queue", timeout=30)
            print(f"  queue: {len(q.get('queue_running', []))} running, {len(q.get('queue_pending', []))} pending")
        except Exception:
            print(f"ComfyUI is running at {BASE} but busy (probably loading a model); jobs you submit will queue.")
    for sub in STATUS_FOLDERS:
        files = sorted(os.path.basename(p) for p in glob.glob(os.path.join(MODELS, sub, "*.safetensors")))
        print(f"{sub}: {', '.join(files) or '-'}")
    lines = catalogue_status(load_manifest(), MODELS)
    print("catalogue groups installed:" + ("" if lines else " none"))
    for line in lines:
        print(line)
    packages = load_manifest().get("python_packages") or []
    if packages:
        states = package_states(packages, installed_python_packages())
        print("python packages: " + ", ".join(f"{n} {st}" for n, st in states))
    from lart_art.lora import trainer  # stdlib only; the line says ready / not installed / broken: <first problem>
    print(trainer.status_line(CONFIG))
    apps = gpu_apps()
    print("other GPU apps (look for a game here before generating):", ", ".join(apps) if apps else "none detected")


def installed_video_models():
    have = set(os.path.basename(p) for p in glob.glob(os.path.join(MODELS, "diffusion_models", "*.safetensors")))
    return [k for k, (hi, lo, *_rest) in VIDEO_MODELS.items() if hi in have and lo in have]


def _is_loopback(host):
    h = host.strip().strip("[]").lower()
    return h in ("localhost", "::1") or h.startswith("127.")


def listen_warning(launch_args):
    """A warning when the profile's launch_args would make ComfyUI listen beyond this PC, else None.
    ComfyUI takes the last --listen, so one in launch_args overrides the launcher's 127.0.0.1;
    a bare --listen means every address."""
    args = [str(x) for x in (launch_args or [])]
    hosts = []
    for i, arg in enumerate(args):
        if arg == "--listen":
            nxt = args[i + 1] if i + 1 < len(args) else ""
            hosts.append(nxt if nxt and not nxt.startswith("-") else "0.0.0.0,::")
        elif arg.startswith("--listen="):
            hosts.append(arg.split("=", 1)[1] or "0.0.0.0,::")
    exposed = [h for spec in hosts for h in spec.split(",") if h.strip() and not _is_loopback(h)]
    if not exposed:
        return None
    return (f"warning: the profile's launch_args make ComfyUI listen on {', '.join(exposed)}, not just 127.0.0.1, "
            "so other devices on the network can reach it. Remove --listen from launch_args to keep it on this PC.")


CLOSED_PORT = "http://127.0.0.1:9"  # the discard port: nothing listens there, so a request fails at once


def offline_args(cfg, comfy_dir):
    """["--offline"] when this ComfyUI knows the flag: its page then can't reach the internet and the paid partner nodes
    are not loaded. [] for an older ComfyUI (it would refuse to start), or with "offline": false in the profile."""
    if cfg.get("offline") is False or "--offline" in [str(x) for x in (cfg.get("launch_args") or [])]:
        return []
    try:
        with open(os.path.join(comfy_dir, "comfy", "cli_args.py"), encoding="utf-8", errors="replace") as f:
            return ["--offline"] if re.search(r"""["']--offline["']""", f.read()) else []
    except OSError:
        return []


def offline_env(cfg, env):
    """The environment ComfyUI starts with. Unless the profile says "offline": false, it also tells the Python side to
    stay offline: Hugging Face libraries use local files only, and web requests that honour the proxy settings go to a
    closed port. Code that opens its own connections is not stopped; only a firewall rule does that."""
    env = dict(env)
    if cfg.get("offline") is not False:
        for k in [k for k in env if k.lower() in ("http_proxy", "https_proxy", "all_proxy", "no_proxy")]:
            del env[k]
        env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", DO_NOT_TRACK="1",
                   HTTP_PROXY=CLOSED_PORT, HTTPS_PROXY=CLOSED_PORT, NO_PROXY="127.0.0.1,localhost,::1")
    return env


def cmd_start(a):
    if is_up():
        print("ComfyUI is already running at", BASE)
        return
    warning = listen_warning(CONFIG.get("launch_args"))
    if warning:
        print(warning, file=sys.stderr)
    # Launch fully detached with no inherited handles. (Going through a PowerShell Start-Process with captured
    # output hangs forever: ComfyUI inherits the pipe, so the caller never sees EOF.)
    cwd = os.path.dirname(COMFY)  # the portable build's root is the folder above ComfyUI
    args = [PYTHON, "-s", MAIN_PY, "--windows-standalone-build", "--listen", "127.0.0.1", "--port", str(PORT),
            "--disable-auto-launch"] + offline_args(CONFIG, COMFY) + [str(x) for x in (CONFIG.get("launch_args") or [])]
    os.makedirs(LOGS, exist_ok=True)
    err_log = os.path.join(LOGS, "comfyui.err.log")
    with open(os.path.join(LOGS, "comfyui.log"), "wb") as out, open(err_log, "wb") as err:
        p = subprocess.Popen(args, cwd=cwd, env=offline_env(CONFIG, os.environ), stdin=subprocess.DEVNULL, stdout=out,
                             stderr=err, close_fds=True,
                             creationflags=0x00000008 | 0x00000200)  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    print(f"started ComfyUI (PID {p.pid}); waiting for {BASE} ...", flush=True)
    for _ in range(120):
        if p.poll() is not None:
            sys.exit(f"ComfyUI exited (code {p.returncode}); see {err_log}")
        if is_up():
            try:
                call("/system_stats", timeout=5)
                print("ComfyUI is ready.")
                return
            except Exception:
                pass
        time.sleep(2)
    sys.exit(f"ComfyUI did not answer within 4 minutes; see {err_log}")


def cmd_free(a):
    """Unload models so the GPU memory goes back to games/other apps (ComfyUI keeps ~20 GB after video jobs).
    Safe whenever the queue is empty: models simply reload on the next job."""
    require_up()
    q = call("/queue", timeout=30)
    if q.get("queue_running") or q.get("queue_pending"):
        sys.exit("A job is running or queued (maybe another session's). Wait for it, then run free.")
    call("/free", {"unload_models": True, "free_memory": True}, timeout=60)
    time.sleep(2)
    s = call("/system_stats", timeout=30)
    for d in s.get("devices", []):
        print(f"{d['name']}: {d['vram_free'] / 2**30:.1f} GB free of {d['vram_total'] / 2**30:.1f} GB")


def leftovers(comfy_dir, days, now=None):
    """Files this skill left in ComfyUI's own folders: {folder: [(path, bytes)]} for input\\claude (copies of the images
    it was given) and output\\claude (originals of results that were already copied to --out), older than `days`.
    Links are not followed, and a folder that points outside ComfyUI is left alone."""
    limit = (time.time() if now is None else now) - days * 86400
    home = os.path.realpath(comfy_dir)
    found = {}
    for sub in ("input", "output"):
        root = os.path.join(comfy_dir, sub, "claude")
        if not os.path.isdir(root):
            continue
        if os.path.normcase(os.path.realpath(root)) != os.path.normcase(os.path.join(home, sub, "claude")):
            print(f"{root} is a link to another place: left alone", file=sys.stderr)
            continue
        files = []
        for folder, _, names in os.walk(root):
            for p in (os.path.join(folder, n) for n in sorted(names)):
                if os.path.normcase(os.path.realpath(p)) != os.path.normcase(
                        os.path.join(home, os.path.relpath(p, comfy_dir))):
                    continue
                st = os.stat(p)
                if st.st_mtime < limit:
                    files.append((p, st.st_size))
        found[root] = files
    return found


def cmd_clean(a):
    """List what this skill left in ComfyUI's input and output folders; --yes deletes it."""
    if a.days < 1:  # a batch stages its guides up front, so a fresh file may belong to a job still to come
        sys.exit("--days must be 1 or more: newer files may belong to a job that is still running")
    found = leftovers(COMFY, a.days)
    files = [f for fs in found.values() for f in fs]
    for root, fs in found.items():
        print(f"{root}: {len(fs)} file(s), {sum(b for _, b in fs) / 2**20:.1f} MB older than {a.days:g} day(s)")
        for p, b in fs if a.list else []:
            print(f"  {os.path.relpath(p, root)}  {b / 2**20:.1f} MB")
    if not files:
        print("nothing to clean")
        return
    if not a.yes:
        print("nothing deleted. A result whose copy was since moved or deleted exists only here, "
              "and `repeat` then needs the source pictures given again. "
              "To delete these files: comfy clean --yes")
        return
    if is_up():
        q = call("/queue", timeout=30)
        if q.get("queue_running") or q.get("queue_pending"):
            sys.exit("A job is running or queued (maybe another session's). Wait for it, then run clean.")
    failed = 0
    for p, _ in files:
        try:
            os.remove(p)
        except OSError as e:
            failed += 1
            print(f"could not delete {p}: {e}", file=sys.stderr)
    print(f"deleted {len(files) - failed} file(s)")
    if failed:
        sys.exit(1)


def cmd_verify(a):
    """Check the model files on disk against the catalogue: size and SHA-256. Reads every byte, changes nothing."""
    import fetch_models
    manifest = load_manifest()
    try:
        entries = fetch_models.select(manifest, [g.strip() for g in a.groups.split(",") if g.strip()]) if a.groups \
            else (manifest["models"],)
    except ValueError as e:
        print(e, file=sys.stderr)
        sys.exit(2)
    here = [(m, p) for m in sum(entries, []) if m.get("dest") for p in [_model_file(manifest, m["id"], m["kind"])] if p]
    print(f"{len(here)} model file(s), {sum(os.path.getsize(p) for _, p in here) / 1e9:.1f} GB to read", flush=True)
    bad = 0
    for m, p in here:
        why = fetch_models.problem(p, m)
        bad += bool(why)
        state = f"BAD  {why}" if why else ("ok" if m.get("sha256") else "ok (size only: the catalogue has no SHA-256)")
        print(f"{state}  {p}", flush=True)
    if bad:
        print(f"{bad} file(s) are not the ones the catalogue lists: damaged, or a different version. Nothing was "
              "changed. To replace one, delete it and run the installer with its group.", file=sys.stderr)
        sys.exit(1)


def listening_pids(port):
    """PIDs of the processes listening on TCP `port` (Get-NetTCPConnection). Raises OSError if the lookup
    times out."""
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                            f"(Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue)"
                            ".OwningProcess"], capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        raise OSError("looking up the process on the port timed out after 30 s") from None
    return sorted({int(x) for x in r.stdout.split() if x.isdigit() and int(x) > 0})


def kill_pid(pid):
    """Kill a process and its children (always /F: a detached console Python ignores a polite taskkill).
    Raises OSError with taskkill's message, or when taskkill times out."""
    try:
        r = subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"], capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        raise OSError("taskkill timed out after 30 s") from None
    if r.returncode != 0:
        raise OSError((r.stderr or r.stdout).strip() or f"taskkill exit {r.returncode}")


def _wait_down(seconds):
    for _ in range(int(seconds * 2)):
        if not is_up():
            return True
        time.sleep(0.5)
    return not is_up()


def queue_busy():
    """Why stopping now would cut off work, or None when the queue is empty. Same check as `free`."""
    try:
        q = call("/queue", timeout=30)
    except Exception:
        return "its queue could not be read (ComfyUI is busy, probably loading a model for a job)"
    running, pending = len(q.get("queue_running") or []), len(q.get("queue_pending") or [])
    if running or pending:
        return f"the queue has {running} running and {pending} pending job(s), maybe another session's"
    return None


def cmd_stop(a):
    """Stop ComfyUI entirely (frees all GPU and RAM), and check that the port really closed.
    Refuses while jobs are running or queued, unless --force."""
    if not is_up():
        print(f"ComfyUI was not running (nothing listens on port {PORT})")
        return
    if not getattr(a, "force", False):
        busy = queue_busy()
        if busy:
            sys.exit(f"Not stopping ComfyUI: {busy}. Wait for the jobs to finish, or stop anyway with: "
                     "comfy stop --force (the jobs are lost)")
    try:
        pids = listening_pids(PORT)
    except OSError as e:
        sys.exit(f"Stopping ComfyUI failed: {e}. Stop it by hand (Task Manager), then check with: comfy status")
    if not pids:
        sys.exit(f"ComfyUI answers on port {PORT}, but stop could not find its process (no permission to see it?). "
                 "Stop it by hand (Task Manager), then check with: comfy status")
    errors = []
    for attempt in (1, 2):  # a second attempt if the port is still open
        for pid in pids:
            try:
                kill_pid(pid)
            except OSError as e:
                errors.append(f"PID {pid}: {e}")
        if _wait_down(15 if attempt == 1 else 10):
            print(f"stopped ComfyUI (PID {', '.join(map(str, pids))}); port {PORT} is closed")
            return
    sys.exit(f"ComfyUI is STILL running on port {PORT} (PID {', '.join(map(str, pids))}); stopping it failed"
             + (f": {'; '.join(errors)}" if errors else "") + ". Stop it by hand (Task Manager), "
             "then check with: comfy status")


def noob_prompt(a):
    return a.prompt if a.raw else f"{NOOB_QUALITY}, {a.prompt}"


def parse_control(spec):
    """'MODEL=IMAGE[:STRENGTH[:END[:TYPE]]]' -> {"model", "image", "strength"?, "end"?, "type"?}.
    The optional parts are peeled off the right-hand end, so a Windows path like C:\\art\\a.png keeps its colon."""
    from lart_art import graphs
    model, eq, rest = spec.partition("=")
    if not (model and eq and rest):
        sys.exit(f"--control wants MODEL=IMAGE[:STRENGTH[:END[:TYPE]]], got '{spec}'")

    def is_num(s):
        try:
            float(s)
            return True
        except ValueError:
            return False

    parts, tail = rest.split(":"), []
    while len(parts) > 1 and len(tail) < 3 and (is_num(parts[-1]) or parts[-1] in graphs.UNION_TYPES
                                                 or parts[-1] in graphs.UNION_TYPES.values()):
        tail.insert(0, parts.pop())
    c = {"model": model, "image": ":".join(parts)}
    if not c["image"]:
        sys.exit(f"--control '{spec}' has no image path")
    if tail and not is_num(tail[-1]):
        c["type"] = tail.pop()
    if any(not is_num(x) for x in tail):
        sys.exit(f"--control '{spec}': the type must come last (MODEL=IMAGE:STRENGTH:END:TYPE)")
    for key, v in zip(("strength", "end"), tail):
        c[key] = float(v)
    return c


def parse_guide(spec):
    """'MODEL[:TYPE]=IMAGE[:STRENGTH[:END]]' -> {"model", "image", "type"?, "strength"?, "end"?}.
    Up to two numbers are peeled off the right-hand end of the path, so C:\\maps\\seg.png keeps its colon.
    Strength and end are left out when not given: graphs.build_image then applies the same defaults as --control."""
    from lart_art import graphs
    left, eq, rest = spec.partition("=")
    model, _, utype = left.partition(":")
    if not (model and eq and rest) or (":" in left and not utype):
        sys.exit(f"--guide wants MODEL[:TYPE]=IMAGE[:STRENGTH[:END]], got '{spec}'")

    def is_num(s):
        try:
            float(s)
            return True
        except ValueError:
            return False

    parts, tail = rest.split(":"), []
    while len(parts) > 1 and len(tail) < 2 and is_num(parts[-1]):
        tail.insert(0, parts.pop())
    g = {"model": model, "image": ":".join(parts)}
    if not g["image"]:
        sys.exit(f"--guide '{spec}' has no image path")
    if utype:
        try:
            g["type"] = graphs.union_type(utype)
        except ValueError as e:
            sys.exit(f"--guide '{spec}': {e}")
        if model not in graphs.UNION_MODEL_IDS:
            sys.exit(f"--guide '{spec}': a type only applies to the union model, not '{model}'")
    for key, v in zip(("strength", "end"), tail):
        g[key] = float(v)
    return g


def image_size(path):
    """(width, height) as ComfyUI's LoadImage sees it: turned upright by the EXIF orientation (LoadImage runs
    ImageOps.exif_transpose). Orientations 5-8 turn the picture a quarter, which swaps the sides; read from the
    tag so a big image's pixels are not decoded just for its size."""
    from PIL import Image, ExifTags
    with Image.open(path) as im:
        w, h = im.size
        return (h, w) if im.getexif().get(ExifTags.Base.Orientation) in (5, 6, 7, 8) else (w, h)


def _uses_builder(a):
    """Any new flag or a model other than noobai builds the graph; otherwise the bundled workflow files are used."""
    return bool(a.model != "noobai" or a.control or a.mask or a.hires or getattr(a, "init2", None)
                or getattr(a, "lora", None))


def _check_builder_args(a, manifest, controls):
    """Fail on a bad --model / --control before anything is staged or submitted."""
    from lart_art import graphs
    try:
        graphs.check_controls(manifest, a.model, controls)
    except ValueError as e:
        sys.exit(str(e))


def _check_split_model(a, controls, manifest):
    """For a model in several files (Z-Image): exit 2 when one is missing, and say when --negative does nothing."""
    from lart_art import graphs
    needs = graphs.parts(manifest, a.model)
    if not needs:
        return
    _require_models(manifest, [a.model, *needs, *dict.fromkeys(c["model"] for c in controls)])
    if a.negative and (a.cfg is None or a.cfg <= 1):
        print(f"note: {a.model} ignores --negative; say what you want in the prompt instead", file=sys.stderr)


def _prepare_loras(a, manifest, model):
    """The --commercial gate on `model` and the LoRAs (exit 5), and turn --lora NAME[:STRENGTH] flags into a.loras ([{"name", "strength", "lora"}], strength = the flag, else the
    LoRA's registered one). Exits 1 for an unknown name, a bad strength or a LoRA that doesn't fit `model`
    (not SDXL family); prints the base-mismatch warning. Run before any staging or submitting."""
    a.loras = []
    specs = getattr(a, "lora", None) or []
    commercial = getattr(a, "commercial", False)  # the default is non-commercial, like batch's
    if not specs and not commercial:
        return
    registry = _registry()
    warnings = []
    try:
        for spec in specs:
            name, strength = registry.parse_spec(spec)
            lora = registry.load_spec(name)
            warning = registry.check_use(lora, model, manifest)
            if warning and warning not in warnings:
                warnings.append(warning)
            a.loras.append({"name": lora.name, "strength": lora.strength if strength is None else strength,
                            "lora": lora})
    except registry.LoraError as e:
        sys.exit(str(e))
    if commercial:
        registry.check_commercial([("--commercial is set", lo["lora"]) for lo in a.loras],
                                  getattr(a, "cmd", None) or "command", "drop --commercial",
                                  [("--commercial is set", model)], manifest)
    for w in warnings:  # after the gate: a refusal prints no warning first
        print(w, file=sys.stderr)


def _lora_prompt(a, prompt):
    """The positive prompt with the LoRAs' trigger words in front (unless --no-trigger)."""
    loras = getattr(a, "loras", None) or []
    return _registry().apply_triggers(prompt, [lo["lora"] for lo in loras], getattr(a, "no_trigger", False))


def _graph_loras(a):
    return [{"name": lo["name"], "strength": lo["strength"]} for lo in getattr(a, "loras", None) or []]


def _check_licenses(a, controls, manifest):
    for mid in [a.model] + [c["model"] for c in controls]:
        require_license(mid, CONFIG, manifest)
    for lo in getattr(a, "loras", None) or []:
        require_lora_licenses(lo["lora"], CONFIG, manifest)


def _build_and_submit(a, manifest, controls, size, label, init=None, init2=None, mask=None, denoise=1.0,
                      negative_extra=""):
    """Build the graph with lart_art.graphs and submit it (a.count variations). Inputs are already staged."""
    from lart_art import graphs
    noob = a.model == "noobai"
    prompt = _lora_prompt(a, noob_prompt(a) if noob else a.prompt)
    negative = a.negative or ((NOOB_NEGATIVE + negative_extra) if noob else "")
    for i in range(a.count):
        try:
            wf = graphs.build_image(a.model, prompt, negative, size, a.seed + i, init=init, denoise=denoise,
                                    init2=init2, blend=getattr(a, "blend", 0.5), mask=mask, controls=controls,
                                    hires=a.hires or 0.0, hires_denoise=a.hires_denoise, steps=a.steps, cfg=a.cfg,
                                    catalogue=manifest, filename_prefix=f"claude/{label}", loras=_graph_loras(a))
        except ValueError as e:
            sys.exit(str(e))
        check_workflow_licenses(wf, CONFIG, manifest)
        submit(wf, a.out, a.name)


def cmd_txt2img(a):
    manifest = load_manifest()
    controls = [parse_control(s) for s in (a.control or [])]
    if a.mask:
        sys.exit("--mask repaints part of a source image: use img2img --image SRC --mask MASK")
    builder = _uses_builder(a)
    if builder:
        _check_builder_args(a, manifest, controls)
    _prepare_loras(a, manifest, a.model)  # also the --commercial gate, which the bundled NoobAI workflow needs too
    _check_licenses(a, controls, manifest)  # before staging or submitting anything
    _check_split_model(a, controls, manifest)
    require_up()
    w, h = (int(x) for x in a.size.lower().split("x"))
    if builder:
        for c in controls:
            c["image"] = stage_input(c["image"])
        _build_and_submit(a, manifest, controls, (snap16(w), snap16(h)), "txt2img")
        return
    steps = 28 if a.steps is None else a.steps
    cfg = 5.5 if a.cfg is None else a.cfg
    for i in range(a.count):
        wf = load_wf("anime_txt2img_noobai.json")
        wf["2"]["inputs"]["text"] = noob_prompt(a)
        wf["3"]["inputs"]["text"] = a.negative or NOOB_NEGATIVE
        wf["4"]["inputs"].update(width=snap16(w), height=snap16(h))
        wf["5"]["inputs"].update(seed=a.seed + i, steps=steps, cfg=cfg)
        wf["7"]["inputs"]["filename_prefix"] = "claude/txt2img"
        submit(wf, a.out, a.name)


def cmd_img2img(a):
    manifest = load_manifest()
    controls = [parse_control(s) for s in (a.control or [])]
    builder = _uses_builder(a)
    if builder:
        _check_builder_args(a, manifest, controls)
    _prepare_loras(a, manifest, a.model)  # also the --commercial gate, which the bundled NoobAI workflow needs too
    _check_licenses(a, controls, manifest)  # before staging or submitting anything
    _check_split_model(a, controls, manifest)
    require_up()
    staged = stage_input(a.image)
    if builder:
        size = tuple(snap16(v) for v in image_size(a.image))
        for c in controls:
            c["image"] = stage_input(c["image"])
        init2 = stage_input(a.init2) if getattr(a, "init2", None) else None
        mask = stage_input(a.mask) if a.mask else None
        _build_and_submit(a, manifest, controls, size, "img2img", init=staged, init2=init2, mask=mask,
                          denoise=a.denoise, negative_extra=", 3d, realistic")
        return
    steps = 28 if a.steps is None else a.steps
    cfg = 5.5 if a.cfg is None else a.cfg
    for i in range(a.count):
        wf = load_wf("anime_img2img_noobai.json")
        wf["2"]["inputs"]["text"] = noob_prompt(a)
        wf["3"]["inputs"]["text"] = a.negative or (NOOB_NEGATIVE + ", 3d, realistic")
        wf["4"]["inputs"]["image"] = staged
        wf["6"]["inputs"].update(seed=a.seed + i, denoise=a.denoise, steps=steps, cfg=cfg)
        wf["8"]["inputs"]["filename_prefix"] = "claude/img2img"
        submit(wf, a.out, a.name)


# ---------------------------------------------------------------- upscale, cutout, image3d
MAX_UPSCALE_MP = 200  # refuse an upscale whose result would be bigger than this (a 12000x5000 plate x4 is 960 MP)
DINOV3_HINT = ("image3d needs the DINOv3 encoder placed by hand; see setup.md Manual downloads. "
               "Meta gates these weights, so the installers never fetch them.")


def _model_file(manifest, model_id, what):
    """Path of a catalogue entry's file under the models dir: its dest, or (for an entry with aliases) the first
    alias sitting in the same folder. None when absent. Raises ValueError for an unknown id or the wrong kind."""
    from lart_art import graphs
    m = graphs.entry(manifest, model_id, what)
    dest = os.path.join(MODELS, m["dest"].replace("/", os.sep))
    for name in [os.path.basename(dest)] + list(m.get("aliases") or []):
        p = os.path.join(os.path.dirname(dest), name)
        if os.path.isfile(p):
            return p
    return None


def _require_models(manifest, ids):
    """Exit 2 (not set up) naming every catalogue model the command needs that is not on disk."""
    missing = []
    for mid in ids:
        m = next(m for m in manifest["models"] if m["id"] == mid)
        if _model_file(manifest, mid, m["kind"]) is None:
            missing.append(f"{mid} ({m['group']} group)")
    if missing:
        print(f"not installed: {', '.join(missing)}. Install the group with Install-Stack.ps1 (see setup.md), "
              "then check with: comfy.ps1 status", file=sys.stderr)
        sys.exit(2)


def _need_image(path):
    if not os.path.isfile(path):
        sys.exit(f"input image not found: {path}")


def cmd_upscale(a):
    from lart_art import graphs
    manifest = load_manifest()
    try:
        graphs.entry(manifest, a.model, "upscale")
    except ValueError as e:
        sys.exit(str(e))
    _need_image(a.image)
    require_license(a.model, CONFIG, manifest)
    _require_models(manifest, [a.model])
    w, h = image_size(a.image)
    mp = w * h * 16 / 1e6  # the catalogue upscalers are all x4
    if mp > MAX_UPSCALE_MP:
        sys.exit(f"upscaling {w}x{h} by 4 would make a {mp:.0f} megapixel image (limit {MAX_UPSCALE_MP}); "
                 "shrink the input or upscale a crop")
    require_up()
    wf = graphs.build_upscale(stage_input(a.image), a.model, catalogue=manifest)
    check_workflow_licenses(wf, CONFIG, manifest)
    submit(wf, a.out, a.name)


MAX_VIDEO_SHORT = 2160  # upscale-video: a bigger clip would need tens of GB of RAM for its frames


def video_size(path):
    """(width, height) of a clip, from its header."""
    import av
    try:
        with av.open(path) as f:
            v = f.streams.video[0]
            return v.width, v.height
    except (av.FFmpegError, IndexError) as e:
        sys.exit(f"can't read a video from {path}: {e}")


def cmd_upscale_video(a):
    """Upscale a finished clip with SeedVR2. It sharpens what is there; it does not mend a face that drifts."""
    from lart_art import graphs
    manifest = load_manifest()
    try:
        graphs.entry(manifest, a.model, "video_upscale")
    except ValueError as e:
        sys.exit(str(e))
    if not os.path.isfile(a.video):
        sys.exit(f"input video not found: {a.video}")
    require_license(a.model, CONFIG, manifest)
    _require_models(manifest, [a.model, *graphs.parts(manifest, a.model)])
    w, h = video_size(a.video)
    if not min(w, h) < a.short <= MAX_VIDEO_SHORT:
        sys.exit(f"--short {a.short} must be more than the clip's shorter side ({min(w, h)}) and at most {MAX_VIDEO_SHORT}")
    require_up()
    wf = graphs.build_upscale_video(stage_input(a.video), a.model, short=a.short, seed=a.seed, catalogue=manifest)
    check_workflow_licenses(wf, CONFIG, manifest)
    q = call("/queue", timeout=30)
    if not (q.get("queue_running") or q.get("queue_pending")):
        # The clip is cut into chunks sized to the free memory, so a video model still loaded would shrink them.
        call("/free", {"unload_models": True, "free_memory": True}, timeout=60)
        time.sleep(2)
    submit(wf, a.out, a.name)


MAX_EDIT_IMAGES = 4  # klein takes several references; more than this only dilutes them


def cmd_edit(a):
    """Change a picture by instruction ("make it night") with FLUX.2 klein. The first --image is edited, the others
    are references the prompt can name (image 2, image 3)."""
    from lart_art import graphs, provenance
    manifest = load_manifest()
    size = re.fullmatch(r"(\d+)x(\d+)", a.size.lower()) if a.size else None
    if a.size and not size:
        sys.exit(f"--size wants WIDTHxHEIGHT, got '{a.size}'")
    try:
        graphs.entry(manifest, a.model, "image_edit")
    except ValueError as e:
        sys.exit(str(e))
    if len(a.image) > MAX_EDIT_IMAGES:
        sys.exit(f"at most {MAX_EDIT_IMAGES} --image files (the one to edit, then references)")
    for p in a.image:
        _need_image(p)
    if a.commercial:
        # An edit is a new version of its pictures, so a restricted picture stays restricted.
        names = [n for p in a.image for n in provenance.read(p)]
        ids = models_in_workflow({"0": {"class_type": "record", "inputs": {"files": names}}}, manifest)
        registry = _registry()
        loras = [lo for lo in map(registry.for_file, names) if lo]
        registry.check_commercial([("--commercial is set", lo) for lo in loras], "edit", "drop --commercial",
                                  [("--commercial is set", m) for m in [a.model, *ids]], manifest)
    require_license(a.model, CONFIG, manifest)
    _require_models(manifest, [a.model, *graphs.parts(manifest, a.model)])
    sizes = [image_size(p) for p in a.image]
    size = tuple(snap16(int(v)) for v in size.groups()) if size else graphs.edit_size(sizes[0])
    require_up()
    staged = [(stage_input(p), s) for p, s in zip(a.image, sizes)]
    for i in range(a.count):
        wf = graphs.build_edit(a.model, a.prompt, staged, size, a.seed + i, steps=a.steps, catalogue=manifest)
        check_workflow_licenses(wf, CONFIG, manifest)
        submit(wf, a.out, a.name)


def clean_cutout(rgba, inset=2):
    """Keep only the largest connected opaque region of a cut-out (plus a 2 px soft edge around it), then take
    the colour of the edge pixels from deeper inside (alpha.clean_edges). uint8 RGBA in, RGBA out; plain RGB is
    treated as fully opaque. Raises lart_art.alpha.AlphaError for an empty or too-small image."""
    import numpy as np
    from scipy import ndimage
    from lart_art import alpha
    arr = np.asarray(rgba)
    if arr.ndim == 3 and arr.shape[2] == 3 and arr.dtype == np.uint8:
        arr = np.dstack([arr, np.full(arr.shape[:2], 255, np.uint8)])
    if arr.ndim != 3 or arr.shape[2] != 4 or arr.dtype != np.uint8:
        raise alpha.AlphaError(f"expected a uint8 RGB or RGBA image, got dtype {arr.dtype} shape {arr.shape}")
    keep = ndimage.binary_dilation(alpha.largest_blob(arr[..., 3], thresh=128), iterations=2)  # uint8: 0..255 scale
    out = arr.copy()
    out[..., 3] = np.where(keep, arr[..., 3], 0)
    return alpha.clean_edges(out, inset=inset)


def _clean_file(path):
    """Write <name>_clean.png next to a cut-out PNG; return its path."""
    import numpy as np
    from PIL import Image
    from lart_art import alpha, provenance
    with Image.open(path) as im:
        arr = np.array(im.convert("RGBA"))
    try:
        cleaned = clean_cutout(arr)
    except alpha.AlphaError as e:
        sys.exit(f"--clean: {e} ({path})")
    dst = os.path.splitext(path)[0] + "_clean.png"
    Image.fromarray(cleaned).save(dst, **provenance.save_args(provenance.read(path), dst))
    return dst


def cmd_cutout(a):
    from lart_art import graphs
    manifest = load_manifest()
    try:
        graphs.entry(manifest, "birefnet", "cutout")
    except ValueError as e:
        sys.exit(str(e))
    _need_image(a.image)
    require_license("birefnet", CONFIG, manifest)
    _require_models(manifest, ["birefnet"])
    require_up()
    wf = graphs.build_cutout(stage_input(a.image), catalogue=manifest)
    check_workflow_licenses(wf, CONFIG, manifest)
    paths = submit(wf, a.out, a.name)
    if a.clean:
        for p in paths:
            if p.lower().endswith(".png"):
                print("output", _clean_file(p))  # the last output line is the cleaned file


def has_cutout_alpha(path):
    """True when the image already carries a real cut-out (some, but not all, pixels transparent). False for an
    image with no alpha or an all-opaque one. A fully transparent image has nothing to cut out: exit."""
    from PIL import Image
    with Image.open(path) as im:
        if im.mode not in ("RGBA", "LA", "PA") and "transparency" not in im.info:
            return False
        lo, hi = im.convert("RGBA").getchannel("A").getextrema()
    if hi == 0:
        sys.exit(f"{path} is fully transparent: there is no subject to turn into 3D")
    return lo < 255


def _read_vram_smi():
    """Video memory in bytes from nvidia-smi (the largest GPU), or None when it can't be read."""
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=15)
        mib = [float(x) for x in (r.stdout or "").split() if x.replace(".", "", 1).isdigit()]
        return max(mib) * 2**20 if r.returncode == 0 and mib else None
    except Exception:
        return None


def _read_ram():
    """Installed RAM in bytes (GlobalMemoryStatusEx), or None."""
    try:
        import ctypes

        class MemStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                        ("avail", ctypes.c_ulonglong), ("ptotal", ctypes.c_ulonglong), ("pavail", ctypes.c_ulonglong),
                        ("vtotal", ctypes.c_ulonglong), ("vavail", ctypes.c_ulonglong), ("ext", ctypes.c_ulonglong)]
        m = MemStatus()
        m.length = ctypes.sizeof(m)
        return float(m.total) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else None
    except Exception:
        return None


def _check_tier(manifest, key, label, tail, strict=False):
    """Exit 3 when this PC is below the video memory or RAM minimum of the catalogue's tiers.<key> (the same numbers
    the installer checks). Hardware comes from ComfyUI's /system_stats. When that isn't available: by default warn
    and go on (image3d); with strict=True read nvidia-smi and the OS instead, and exit 3 if the video memory can't
    be read at all. Returns the video memory in GB (None when unknown) so a caller can use it."""
    tier = (manifest.get("tiers") or {}).get(key)
    if not tier:
        return None
    vram = ram = None
    try:
        s = call("/system_stats", timeout=30)
        vram = max((d.get("vram_total", 0) for d in s.get("devices", [])), default=0)
        ram = (s.get("system") or {}).get("ram_total")
    except Exception:
        if not strict:
            print(f"warning: could not read ComfyUI's hardware stats, so the {key} memory minimum was not checked",
                  file=sys.stderr)
            return None
        vram = _read_vram_smi()
    if strict:
        ram = ram or _read_ram()
        if not vram:
            print(f"{label} needs at least {tier['min_vram_gb']} GB video memory and {tier['min_ram_gb']} GB RAM, but "
                  f"this PC's video memory could not be read (ComfyUI is not answering and nvidia-smi gave nothing). "
                  f"{tail}", file=sys.stderr)
            sys.exit(3)
    short = []
    if round(vram / 2**30) < tier["min_vram_gb"]:  # rounded like the installer: a 24 GB card reports 23.99 GiB
        short.append(f"{tier['min_vram_gb']} GB video memory (this PC has {vram / 2**30:.0f} GB)")
    if ram is not None and round(ram / 2**30) < tier["min_ram_gb"]:
        short.append(f"{tier['min_ram_gb']} GB RAM (this PC has {ram / 2**30:.0f} GB)")
    if short:
        print(f"{label} needs at least " + " and ".join(short) + f". {tail}", file=sys.stderr)
        sys.exit(3)
    return vram / 2**30 if vram else None


def _check_image3d_tier(manifest):
    _check_tier(manifest, "image3d", "image3d (TRELLIS.2)", "Not submitting.")


def cmd_image3d(a):
    from lart_art import graphs
    manifest = load_manifest()
    try:
        graphs.entry(manifest, "dinov3_vitl", "image_to_3d")
    except ValueError as e:
        sys.exit(str(e))
    encoder = _model_file(manifest, "dinov3_vitl", "image_to_3d")
    if encoder is None:
        print(DINOV3_HINT, file=sys.stderr)
        sys.exit(7)
    require_license("dinov3_vitl", CONFIG, manifest)  # before anything is staged or submitted
    _need_image(a.image)
    needs_cutout = not has_cutout_alpha(a.image)
    _require_models(manifest, ["trellis2", "trellis2_shape_vae", "trellis2_texture_vae"]
                    + (["birefnet"] if needs_cutout else []))
    require_up()
    _check_image3d_tier(manifest)
    source = a.image
    if needs_cutout:
        print("no transparency in the input: cutting out the subject first")
        wf = graphs.build_cutout(stage_input(a.image), catalogue=manifest)
        check_workflow_licenses(wf, CONFIG, manifest)
        cut = [p for p in submit(wf, a.out, a.name) if p.lower().endswith(".png")]
        if not cut:
            sys.exit("the cut-out step produced no image")
        source = cut[0]
    wf = graphs.build_image3d(stage_input(source), manifest, encoder_file=os.path.basename(encoder))
    check_workflow_licenses(wf, CONFIG, manifest)
    submit(wf, a.out, a.name)


LARGE_VIDEO_AREA = 1_040_000  # animate --large: pixels per frame, about 1344x768 in widescreen


def cmd_animate(a):
    if not CONFIG.get("video_area", 1):
        sys.exit(f"this install is the '{CONFIG.get('tier')}' tier: images only, no video models.")
    require_up()
    from PIL import Image
    iw, ih = Image.open(a.image).size
    if a.size:
        w, h = (int(x) for x in a.size.lower().split("x"))
    else:  # keep the image's aspect at about a.area pixels
        scale = math.sqrt(a.area / (iw * ih))
        w, h = iw * scale, ih * scale
    w, h = snap16(w), snap16(h)
    if a.model not in installed_video_models():
        sys.exit(f"video model '{a.model}' is not installed here (installed: {', '.join(installed_video_models()) or 'none'}). "
                 "See references/setup.md to add it.")
    hi, lo, dtype, prefix = VIDEO_MODELS[a.model]
    frames = a.frames - (a.frames - 1) % 4  # Wan wants 4n+1 frames
    looping = a.loop or a.end_image
    from lart_art import scene
    for why in scene.vet(a.prompt):
        print(f"note: {why}")
    wf = load_wf("wan22_flf2v_loop.json" if looping else "wan22_i2v_4step.json")
    wf["1"]["inputs"].update(unet_name=hi, weight_dtype=dtype)
    wf["2"]["inputs"].update(unet_name=lo, weight_dtype=dtype)
    check_workflow_licenses(wf, CONFIG, load_manifest())
    wf["8"]["inputs"]["text"] = (prefix + a.prompt + (" Static camera." if a.static_camera else ""))
    wf["9"]["inputs"]["text"] = a.negative or VIDEO_NEGATIVE
    start = stage_input(a.image)
    wf["11"]["inputs"]["image"] = start
    wf["12"]["inputs"].update(width=w, height=h, length=frames)
    if a.end_image:  # first -> last keyframe interpolation
        wf["18"] = {"class_type": "LoadImage", "inputs": {"image": stage_input(a.end_image)}}
        wf["12"]["inputs"]["end_image"] = ["18", 0]
    wf["13"]["inputs"]["noise_seed"] = a.seed
    wf["16"]["inputs"]["fps"] = a.fps
    wf["17"]["inputs"]["filename_prefix"] = "claude/video"
    print(f"animating {w}x{h}, {frames} frames @ {a.fps} fps with {a.model}{' (loop)' if a.loop else ''} ...", flush=True)
    paths = submit(wf, a.out, a.name)
    if a.loop and not a.no_polish:
        for p in paths:
            if p.endswith(".mp4"):
                polish(p, loop_name(p), a.blend, a.fps)
                print(f"raw clip kept at {p} - re-polish it with `polish-loop` (seconds, no GPU) if the seam shows")


def loop_name(p):
    return p[:-4].rstrip("_") + "_loop.mp4"


def out_file(out, default_path, suffix):
    """--out may be a file or a folder (or omitted)."""
    if not out:
        return default_path
    if os.path.isdir(out) or not os.path.splitext(out)[1]:
        return os.path.join(out, os.path.basename(default_path))
    return out


# ---------------------------------------------------------------- video helpers
FRAME_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")


def read_frames(path):
    """A video file, or a folder of image frames (sorted by name), -> list of uint8 RGB arrays.
    ValueError for a folder with no image in it."""
    if os.path.isdir(path):
        import numpy as np
        from PIL import Image
        files = sorted(f for f in os.listdir(path) if f.lower().endswith(FRAME_EXTS))
        if not files:
            raise ValueError(f"no image frames ({', '.join(FRAME_EXTS)}) in {path}")
        out = []
        for f in files:
            with Image.open(os.path.join(path, f)) as im:
                out.append(np.array(im.convert("RGB")))
        return out
    import av
    return [f.to_ndarray(format="rgb24") for f in av.open(path).decode(video=0)]


def write_frames(path, frames, fps=16, crf="18", made_with=()):
    """uint8 RGB frames -> H.264 MP4. `made_with` (model file names) is recorded in the file, so that a commercial
    video can still refuse it (see provenance)."""
    import av
    c = av.open(path, "w")
    if made_with:
        c.metadata["comment"] = json.dumps(sorted(made_with))
    s = c.add_stream("libx264", rate=fps)
    s.width, s.height, s.pix_fmt = frames[0].shape[1], frames[0].shape[0], "yuv420p"
    s.options = {"crf": crf, "preset": "slow"}
    for f in frames:
        for pkt in s.encode(av.VideoFrame.from_ndarray(f, format="rgb24")):
            c.mux(pkt)
    for pkt in s.encode():
        c.mux(pkt)
    c.close()


def mean_diff(a, b):
    import numpy as np
    return float(np.abs(a.astype(np.float32) - b.astype(np.float32)).mean())


def polish(src, dst, blend=8, fps=16):
    import numpy as np
    fr = read_frames(src)
    before = mean_diff(fr[-1], fr[0])
    fr = fr[:-1]  # the last frame was generated to equal frame 0; showing both stutters
    f0, n = fr[0].astype(np.float32), len(fr)
    for j in range(min(blend, n - 1)):
        i, w = n - blend + j, (j + 1) / (blend + 1)
        fr[i] = np.clip(fr[i].astype(np.float32) * (1 - w) + f0 * w, 0, 255).astype(np.uint8)
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    write_frames(dst, fr, fps, crf="14")
    enc = read_frames(dst)  # measure what the viewer will actually see (H.264 changes pixels)
    step = float(np.median([mean_diff(enc[i + 1], enc[i]) for i in range(len(enc) - 1)]))
    seam = mean_diff(enc[-1], enc[0])
    print(f"output {dst}")
    ok = seam <= step * 1.2
    print(f"loop seam {before:.2f} -> {seam:.2f} after encoding (typical frame step {step:.2f}; "
          + ("invisible)" if ok else f"may show a small hitch - run `polish-loop {src} --blend 12` (seconds, no GPU))"))


def cmd_polish(a):
    polish(a.video, out_file(a.out, loop_name(a.video), None), a.blend, a.fps)


def cmd_inspect(a):
    import numpy as np
    from PIL import Image, ImageDraw
    fr = read_frames(a.video)
    n = len(fr)
    steps = [mean_diff(fr[i + 1], fr[i]) for i in range(n - 1)]
    drift = max(mean_diff(f, fr[0]) for f in fr)
    print(f"frames {n}, {fr[0].shape[1]}x{fr[0].shape[0]}")
    print(f"motion: median step {np.median(steps):.2f}, max step {max(steps):.2f}, max drift from frame 0 {drift:.2f}")
    print(f"loop seam (last->first) {mean_diff(fr[-1], fr[0]):.2f}")
    print("guide: drift < 3 = nearly static; 5-15 = gentle idle motion; > 25 = big motion or the scene changed "
          "(rain, water and flicker count as motion too)")
    k = a.frames
    idx = [round(i * (n - 1) / (k - 1)) for i in range(k)]
    out = out_file(a.out, a.video[:-4] + "_strip.jpg", None)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    if a.dump:  # full-resolution frames, for checking hands/faces up close
        for i in idx:
            p = out[:-len("_strip.jpg")] + f"_frame{i:03d}.png" if out.endswith("_strip.jpg") else f"{out[:-4]}_frame{i:03d}.png"
            Image.fromarray(fr[i]).save(p)
            print("output", p)
        return
    T = a.tile
    th = int(T * fr[0].shape[0] / fr[0].shape[1])
    cols = 2 if k == 4 and not a.row else k  # 4 frames -> 2x2 grid keeps tiles large
    rows = math.ceil(k / cols)
    strip = Image.new("RGB", (T * cols, (th + 18) * rows), (20, 20, 20))
    d = ImageDraw.Draw(strip)
    for c, i in enumerate(idx):
        x, y = (c % cols) * T, (c // cols) * (th + 18)
        strip.paste(Image.fromarray(fr[i]).resize((T, th)), (x, y + 18))
        d.text((x + 4, y + 3), f"frame {i}", fill=(255, 255, 255))
    strip.save(out, quality=88)
    print("output", out)


def cmd_sheet(a):
    from PIL import Image, ImageDraw
    files = [p for pat in a.images for p in sorted(glob.glob(pat))]
    if not files:
        sys.exit("no images matched")
    T, cols = a.tile, a.cols  # T = cell width; row height follows the images (wide strips stay short)
    thumbs = []
    for p in files:
        im = Image.open(p).convert("RGB")
        im.thumbnail((T, T * 4))
        thumbs.append((p, im))
    rows = [thumbs[i:i + cols] for i in range(0, len(thumbs), cols)]
    heights = [max(im.height for _, im in r) + 18 for r in rows]
    sheet = Image.new("RGB", (T * cols, sum(heights)), (20, 20, 20))
    d = ImageDraw.Draw(sheet)
    y = 0
    for r, h in zip(rows, heights):
        for c, (p, im) in enumerate(r):
            x = c * T
            sheet.paste(im, (x + (T - im.width) // 2, y + 18))
            d.text((x + 4, y + 3), os.path.basename(p)[:60], fill=(255, 255, 255))
        y += h
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    sheet.save(a.out, quality=85)
    print("output", a.out)


def cmd_run(a):
    path = a.workflow if os.path.isfile(a.workflow) else os.path.join(WORKFLOWS, a.workflow)
    with open(path, encoding="utf-8-sig") as f:
        wf = json.load(f)
    for s in a.set or []:
        key, val = s.split("=", 1)
        nid, inp = key.split(".", 1)
        try:
            wf[nid]["inputs"][inp] = json.loads(val)
        except json.JSONDecodeError:
            wf[nid]["inputs"][inp] = val  # bare strings are fine
    check_workflow_licenses(wf, CONFIG, load_manifest())  # after --set: it can swap the model files
    require_up()
    for u in a.upload or []:
        key, fp = u.split("=", 1)
        nid, inp = key.split(".", 1)
        wf[nid]["inputs"][inp] = stage_input(fp)
    submit(wf, a.out, a.name)


# ---------------------------------------------------------------- repeat
def saved_graph(path):
    """The ComfyUI graph recorded in a picture; exits when there is none (a clip, a repaint, an edited copy)."""
    from PIL import Image
    try:
        with Image.open(path) as im:
            wf = json.loads(im.info.get("prompt") or "null")
    except (OSError, ValueError):
        wf = None
    if not (isinstance(wf, dict) and wf and all(isinstance(n, dict) and "class_type" in n for n in wf.values())):
        sys.exit(f"{path} holds no ComfyUI record, so it can't be rendered again. Only pictures straight from ComfyUI "
                 "have one: not clips, repaint results, cleaned cut-outs or copies saved by another program")
    return wf


def _restage(wf, sources):
    """Point the graph at its source pictures: the copies still in ComfyUI's input folder, else the files in
    `sources` with the same name. Exits, naming them, when one is in neither place."""
    given = {os.path.basename(p): p for p in sources}
    staged, missing = {}, []
    for node in wf.values():
        for key, v in (node.get("inputs") or {}).items():
            # filename_prefix is where the result is saved ("claude/txt2img"), not a picture to read
            if key == "filename_prefix" or not (isinstance(v, str) and v.startswith("claude/")):
                continue
            if v not in staged and not os.path.isfile(os.path.join(COMFY, "input", *v.split("/"))):
                own = re.sub(r"^[0-9a-f]{8}_", "", _file_name(v))  # stage_input puts 8 hex digits in front
                if own not in given:
                    missing.append(own)
                    continue
                staged[v] = stage_input(given[own])
            node["inputs"][key] = staged.get(v, v)
    if missing:
        sys.exit(f"the picture was made from {', '.join(dict.fromkeys(missing))}, and ComfyUI's copy is gone "
                 "(`clean` deletes them). Give the original with --source FILE")


def pixel_difference(a, b):
    """None when two pictures have the same size, mode and pixels, else (share of pixels that differ, in words)."""
    import numpy as np
    from PIL import Image
    with Image.open(a) as x, Image.open(b) as y:
        if (x.size, x.mode) != (y.size, y.mode):
            return 1.0, f"{x.size[0]}x{x.size[1]} {x.mode} against {y.size[0]}x{y.size[1]} {y.mode}"
        d = np.abs(np.asarray(x).astype(int) - np.asarray(y).astype(int))
    if not d.any():
        return None
    changed = (d.max(axis=2) if d.ndim == 3 else d) > 0
    return float(changed.mean()), f"{changed.sum()} of {changed.size} pixels differ, by up to {d.max()} of 255"


SEEDS = ("seed", "noise_seed")


def _seeded(wf):
    """Ids of the nodes that take a seed, and of every node that uses their result."""
    found = {k for k, n in wf.items() if any(isinstance((n.get("inputs") or {}).get(s), int) for s in SEEDS)}
    while True:
        more = {k for k, n in wf.items() if k not in found and any(
            isinstance(v, list) and v and str(v[0]) in found for v in (n.get("inputs") or {}).values())}
        if not more:
            return found
        found |= more


def _warm_up(wf):
    """`wf` with another seed, shown instead of saved: running it loads the models without
    leaving a result of `wf` itself in ComfyUI's cache."""
    out = {}
    for nid, node in wf.items():
        inputs = dict(node.get("inputs") or {})
        for key in SEEDS:
            if isinstance(inputs.get(key), int):
                inputs[key] = inputs[key] + 1 if inputs[key] < 2**63 else 0
        out[nid] = {**node, "inputs": inputs}
        if node["class_type"] == "SaveImage":
            out[nid] = {"class_type": "PreviewImage", "inputs": {"images": inputs.get("images")}}
    return out


def cmd_repeat(a):
    """Render a saved picture again from its own record and compare the two, pixel by pixel. The same settings give a
    slightly different picture when the models were just loaded than when they were already in use, and the record
    doesn't say which it was, so each case is tried until one matches."""
    import contextlib, io, tempfile
    _need_image(a.image)
    for p in a.source or []:
        _need_image(p)
    wf = saved_graph(a.image)
    check_workflow_licenses(wf, CONFIG, load_manifest())
    require_up()
    _restage(wf, a.source or [])
    seeded = _seeded(wf)
    tries = [("models just loaded", False, set(wf))]
    if seeded:  # without a seed (an upscale, a cut-out) there is no other render to warm up with
        tries.append(("models already in use", True, seeded))
    best = None
    with tempfile.TemporaryDirectory(prefix="lart-repeat-") as work:
        for n, (case, warm, fresh) in enumerate(tries):
            print(f"rendering again: {case} ...", flush=True)
            with contextlib.redirect_stdout(io.StringIO()):  # submit's `output` lines name temporary copies
                cmd_free(a)  # also empties ComfyUI's cache: an unchanged graph would hand back the old file
                if warm:
                    submit(_warm_up(wf), work, "")
                paths = [p for p in submit(wf, os.path.join(work, str(n)), a.name or "repeat", fresh=fresh)
                         if p.lower().endswith(".png")]
            if not paths:
                sys.exit("the job produced no picture to compare")
            for p in paths:
                diff = pixel_difference(a.image, p)
                if best is None or diff is None or diff[0] < best[0]:
                    best = (diff[0] if diff else 0.0, diff[1] if diff else None, case, p)
                if diff is None:
                    break
            if best[1] is None:
                break
            print(f"  {best[1]}" if len(paths) == 1 and best[3] == paths[0] else "  no match", flush=True)
        os.makedirs(a.out, exist_ok=True)
        kept = os.path.join(a.out, os.path.basename(best[3]))
        shutil.copy(best[3], kept)
    print("output", kept)
    if best[1] is None:
        print(f"identical: every pixel of {kept} matches {a.image} ({best[2]})")
        return
    sys.exit(f"NOT identical to {a.image}: at best {best[1]} ({best[2]}). The settings were the same, so something under "
             "them changed: a model or LoRA file replaced under the same name, a source picture, ComfyUI, PyTorch, the "
             "GPU driver, the launch options or how the models sat in memory. The original file is the only certain "
             "copy: keep it")


# ---------------------------------------------------------------- repaint, repaint-sprite
def _style_default(use):
    """The catalogue id the profile prefers for `use` (style_defaults), else noobai."""
    return (CONFIG.get("style_defaults") or {}).get(use) or "noobai"


def _repaint_job(a, manifest, model, rgb, size, denoise, controls, label, work):
    """Save an RGB array, stage it, build + submit one img2img job (with ControlNets guided by the same image),
    and return the path of the repainted image. The queue's own output lines are kept off the terminal."""
    import contextlib, io
    from PIL import Image
    from lart_art import graphs, provenance
    src = os.path.join(work, f"{label}_in.png")
    Image.fromarray(rgb).save(src)
    staged = stage_input(src)
    noob = model == "noobai"
    try:
        wf = graphs.build_image(model, _lora_prompt(a, noob_prompt(a) if noob else a.prompt),
                                a.negative or ((NOOB_NEGATIVE + ", 3d, realistic") if noob else ""), size, a.seed,
                                init=staged, denoise=denoise, controls=[dict(c, image=c.get("image", staged)) for c in controls],
                                steps=a.steps, cfg=a.cfg, catalogue=manifest, filename_prefix=f"claude/{label}",
                                loras=_graph_loras(a))
    except ValueError as e:
        sys.exit(str(e))
    check_workflow_licenses(wf, CONFIG, manifest)
    a.made_with.update(provenance.in_workflow(wf))
    with contextlib.redirect_stdout(io.StringIO()):
        outs = [p for p in submit(wf, work, label) if p.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))]
    if not outs:
        sys.exit("the repaint job produced no image")
    return outs[-1]


def _repaint_prepare(a, use):
    """Everything that can fail cheaply, before any staging or submitting: model, tone, boxes, licences, input."""
    from lart_art import graphs, provenance, repaint
    manifest = load_manifest()
    a.model = a.model or _style_default(use)
    controls = [{"model": "cn_union", "type": "tile"}] if getattr(a, "control_tile", False) else []
    try:
        graphs.check_controls(manifest, a.model, controls)
        tone = repaint.parse_tone(a.tone) if a.tone else repaint.DEFAULT_TONE
        boxes = [repaint.parse_box(b) for b in (getattr(a, "keep", None) or [])]
    except ValueError as e:
        sys.exit(str(e))
    _prepare_loras(a, manifest, a.model)
    a.guides = _repaint_guides(a, manifest)  # parsed and size-checked before any licence prompt
    _check_licenses(a, controls + a.guides, manifest)  # before staging or submitting anything
    _check_split_model(a, controls + a.guides, manifest)
    _need_image(a.image)
    a.out = _repaint_out(a)  # before require_up and any staging
    # The result is a new file, so it needs its own record: the source's and guides' models, then each job's.
    a.made_with = {n for p in [a.image] + [g["image"] for g in a.guides] for n in provenance.read(p)}
    return manifest, controls, tone, boxes


def _repaint_guides(a, manifest):
    """The parsed --guide list (repaint only). Each guide must exist and be the same size as --image; a mismatch
    exits 1 naming both sizes. Runs before any licence check, staging or upload."""
    from PIL import Image
    from lart_art import graphs
    guides = [parse_guide(s) for s in (getattr(a, "guide", None) or [])]
    if not guides:
        return []
    try:
        graphs.check_controls(manifest, a.model, guides)
    except ValueError as e:
        sys.exit(str(e))
    _need_image(a.image)
    Image.MAX_IMAGE_PIXELS = None
    with Image.open(a.image) as im:
        want = im.size
    for g in guides:
        if not os.path.isfile(g["image"]):
            sys.exit(f"guide image not found: {g['image']}")
        with Image.open(g["image"]) as gim:
            got = gim.size
        if got != want:
            sys.exit(f"guide {os.path.basename(g['image'])} is {got[0]}x{got[1]} but --image is {want[0]}x{want[1]}")
    return guides


def _repaint_out(a):
    """Validate --out (a result FILE) before any GPU work, make its folder, and return it. Exits on a folder or on
    an extension that can't carry the result (png/webp keep alpha)."""
    out = a.out or os.path.join(DEFAULT_OUT, os.path.splitext(os.path.basename(a.image))[0] + "_repaint.png")
    if os.path.isdir(out):
        sys.exit(f"--out must be a result file such as result.png, not a folder: {out}")
    if os.path.splitext(out)[1].lower() not in (".png", ".webp"):
        sys.exit(f"--out must end in .png or .webp (they keep transparency), got: {out}")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    return out


def _rgb_file(path):
    """A repainted image file -> uint8 RGB array."""
    import numpy as np
    from PIL import Image
    with Image.open(path) as im:
        return np.array(im.convert("RGB"))


def cmd_repaint(a):
    """Repaint a big plate in overlapping tiles (img2img at a low denoise), feathered back together."""
    import tempfile
    from PIL import Image
    from lart_art import provenance, repaint
    Image.MAX_IMAGE_PIXELS = None  # a big plate is the point; repaint.check_plate bounds the canvas itself
    manifest, controls, tone, boxes = _repaint_prepare(a, "repaint")
    with Image.open(a.image) as im:
        img = im.convert("RGBA")
    try:
        repaint.check_plate(img, a.scale, a.tile, a.overlap)
    except ValueError as e:  # includes alpha.AlphaError
        sys.exit(f"{a.image}: {e}")
    out = a.out
    target = _guard_begin(a, out, "plate")
    require_up()
    with tempfile.TemporaryDirectory(prefix="lart-repaint-") as work:
        def one(tile, x, y, guides=()):
            size = tuple(max(8, round(v / 8) * 8) for v in (tile.shape[1], tile.shape[0]))  # the model wants x8
            ctl = list(controls)
            for k, (g, crop) in enumerate(zip(a.guides, guides)):  # each guide's crop of this tile, staged
                path = os.path.join(work, f"rp{x}_{y}_g{k}.png")
                Image.fromarray(crop).save(path)
                ctl.append(dict(g, image=stage_input(path)))
            return _rgb_file(_repaint_job(a, manifest, a.model, tile, size, a.denoise, ctl, f"rp{x}_{y}", work))

        def progress(n, total, x, y):
            print(f"tile {n}/{total} at {x},{y}", flush=True)

        guide_imgs = []
        for g in a.guides:
            with Image.open(g["image"]) as gim:
                guide_imgs.append({"image": gim.convert("RGB"), "nearest": g.get("type") == "segment"})
        res = repaint.repaint_plate(img, one, scale=a.scale, tile=a.tile, overlap=a.overlap, tone=tone, keep=boxes,
                                    keep_text=a.keep_text, on_tile=progress, guides=guide_imgs)
    Image.fromarray(res["result"]).save(target, **provenance.save_args(a.made_with, target))
    base = os.path.splitext(target)[0]
    Image.fromarray(res["tiles"]).save(base + ".tiles.png", **provenance.save_args(a.made_with, ".png"))
    if res["textmask"] is not None:
        Image.fromarray((res["textmask"].clip(0, 1) * 255).astype("uint8")).save(base + ".textmask.png")
    _guard_finish(a, target, out, companions=(".tiles.png", ".textmask.png"))


def cmd_repaint_sprite(a):
    """Repaint a cut-out sprite at ~1 MP over a flat tone, keeping its exact silhouette (original alpha reapplied)."""
    import math
    import numpy as np
    import tempfile
    from PIL import Image
    from lart_art import alpha, provenance
    manifest, controls, tone, _ = _repaint_prepare(a, "repaint-sprite")
    Image.MAX_IMAGE_PIXELS = None
    with Image.open(a.image) as im:
        arr = np.array(im.convert("RGBA"))
    h, w = arr.shape[:2]
    try:
        if h < 3 or w < 3:
            raise alpha.AlphaError(f"image is {w}x{h}; need at least 3x3 pixels")
        if arr[..., 3].max() == 0:
            raise alpha.AlphaError("the sprite is fully transparent: nothing to repaint")
    except alpha.AlphaError as e:
        sys.exit(f"{a.image}: {e}")
    k = math.sqrt(1.05e6 / (w * h))
    W, H = max(8, round(w * k / 8) * 8), max(8, round(h * k / 8) * 8)
    flat = Image.fromarray(alpha.flatten_on(arr, tone)).resize((W, H), Image.LANCZOS)
    out = a.out
    target = _guard_begin(a, out, "sprite")
    require_up()
    with tempfile.TemporaryDirectory(prefix="lart-repaint-") as work:
        rep_path = _repaint_job(a, manifest, a.model, np.asarray(flat), (W, H), a.denoise, controls, "sprite", work)
        rep = Image.open(rep_path).convert("RGB")
        rep.load()
    while rep.width > 2 * w and rep.height > 2 * h:  # step down in halves, then land on the exact size
        rep = rep.resize((rep.width // 2, rep.height // 2), Image.LANCZOS)
    rep = rep.resize((w, h), Image.LANCZOS)
    rgba = np.dstack([np.asarray(rep), arr[..., 3]])
    Image.fromarray(alpha.clean_edges(rgba, inset=2)).save(target, optimize=True,
                                                            **provenance.save_args(a.made_with, target))
    _guard_finish(a, target, out)


# ---------------------------------------------------------------- cut-cycle, loop-repick
def _strip_out(out):
    """Validate --out (a STRIP.png FILE) before any work, make its folder, and return it. Exits on a folder or on
    an extension other than .png."""
    if not out:
        sys.exit("--out is required: the strip file to write, such as walk_strip.png")
    if os.path.isdir(out):
        sys.exit(f"--out must be a strip file such as strip.png, not a folder: {out}")
    if os.path.splitext(out)[1].lower() != ".png":
        sys.exit(f"--out must end in .png, got: {out}")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    return out


def _clip_frames(path, what="clip"):
    """read_frames with a clean exit for a missing or unreadable clip."""
    if not os.path.exists(path):
        sys.exit(f"{what} not found: {path}")
    try:
        return read_frames(path)
    except Exception as e:  # PyAV raises its own error types; a missing PyAV is an ImportError
        sys.exit(f"can't read frames from {path}: {e}")


def _write_strip(out, strip, info, source, tool, args):
    """Save the strip and its STRIP.map.json sidecar (next to it) and print the metrics. The caller prints the
    output line (_guard_finish), once the strip has passed the guard when --guard is on."""
    from PIL import Image
    from lart_art import metrics
    info = dict(info, source=os.path.abspath(source), generation=dict(tool=tool, **args))
    Image.fromarray(strip).save(out, optimize=True)
    base = os.path.splitext(out)[0]
    with open(base + ".map.json", "w", encoding="utf-8") as f:
        json.dump(info, f, indent=1)
    from lart_art import cycle
    m = info["metrics"]
    prom = info.get("prominence")  # cut-cycle's dip; loop-repick searches by smoothness and has none
    print(f"period {info['period']} clip frames"
          + (f" (dip prominence {prom:.3f})" if prom is not None else "")
          + f", start {info['start']}, {info['cells']} cells of {info['cell_w']}x{info['cell_h']}"
          + (f" + stand cell {info['stand_cell']}" if info.get("stand_cell") is not None else ""))
    if prom is not None and prom < cycle.WEAK:
        print(f"WARNING: weak stride (prominence {prom:.3f} < {cycle.WEAK}): check the strip by eye")
    print("smoothness " + ", ".join(f"{k} {m[k]} (limit {v})" for k, v in metrics.LIMITS.items() if k in m)
          + f"; feet spread {m['feet_spread']} px, size consistency {m['size_consistency']}")
    over = [k for k, v in metrics.LIMITS.items() if m.get(k, 0) > v]
    if over:
        print(f"WARNING: {', '.join(over)} over the limit: the loop may stutter"
              + ("" if tool == "loop-repick" else "; try loop-repick on the same clip"))


def cmd_cut_cycle(a):
    """A walk clip (one figure over flat green) -> a strip of equal cells plus STRIP.map.json."""
    from lart_art import cycle
    final = _strip_out(a.out)
    out = _guard_begin(a, final, "cycle")
    if a.cells < 3 or a.height < 8 or a.min_cycle < 2 or a.skip < 0:
        sys.exit("need --cells >= 3, --height >= 8, --min-cycle >= 2 and --skip >= 0")
    for path, what in ((a.clip, "clip"), (a.stand_clip, "stand clip")):
        if path and not os.path.exists(path):
            sys.exit(f"{what} not found: {path}")  # both checked before decoding either
    frames = _clip_frames(a.clip)
    stand = _clip_frames(a.stand_clip, "stand clip") if a.stand_clip else None
    try:
        strip, info = cycle.cut_cycle(frames, a.cells, a.height, a.min_cycle, a.skip)
        if stand is not None:
            strip = cycle.append_stand(strip, a.cells, stand)
            info["stand_cell"] = a.cells
    except cycle.CycleError as e:
        sys.exit(f"{a.clip}: {e}")
    _write_strip(out, strip, info, a.clip, "cut-cycle",
                 dict(cells=a.cells, height=a.height, min_cycle=a.min_cycle, skip=a.skip,
                      stand_clip=os.path.abspath(a.stand_clip) if a.stand_clip else None))
    _guard_finish(a, out, final)


# ---------------------------------------------------------------- layer-start, layer-shot
def _pair(text):
    m = re.fullmatch(r"(\d+)x(\d+)", text.lower())
    if not m:
        sys.exit(f"--size wants WIDTHxHEIGHT, got '{text}'")
    w, h = (snap16(int(v)) for v in m.groups())
    return w, h


def cmd_layer_start(a):
    """A cut-out character on flat green: the start picture for the moving layer of a layered shot."""
    import numpy as np
    from PIL import Image
    from lart_art import layers, provenance
    _need_image(a.image)
    size = _pair(a.size)
    if not a.out.lower().endswith(".png"):
        sys.exit("--out must be a .png file")
    if not 0.1 <= a.fill <= 1:
        sys.exit("--fill must be between 0.1 and 1")
    with Image.open(a.image) as im:
        rgba = np.array(im.convert("RGBA"))
    try:
        out = layers.start_picture(rgba, size, a.fill)
    except layers.LayerError as e:
        sys.exit(f"{a.image}: {e}")
    cut = layers.cut_off(rgba)
    if cut:
        print(f"WARNING: the figure runs off the {' and '.join(cut)} of {os.path.basename(a.image)}; that cut will show. "
              "Use a picture with room around the figure, or crop the start picture so the cut sits on its edge",
              file=sys.stderr)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    Image.fromarray(out).save(a.out, **provenance.save_args(provenance.read(a.image), a.out))
    print("output", a.out)


def cmd_layer_shot(a):
    """A character clip on green over one still painting of the set. The set is the same pixels in every frame."""
    import av
    import numpy as np
    from PIL import Image
    from lart_art import layers, provenance
    _need_image(a.set)
    if not a.out.lower().endswith(".mp4"):
        sys.exit("--out must be a .mp4 file")
    if os.path.abspath(a.out) == os.path.abspath(a.clip):
        sys.exit("--out is the clip itself; pick another name")
    if not 0 <= a.blur <= 50:
        sys.exit("--blur must be between 0 and 50")
    if not 0 <= a.wrap <= 1:
        sys.exit("--wrap must be between 0 and 1")
    if not 1 <= a.zoom <= 4:
        sys.exit("--zoom must be between 1 and 4")
    try:
        at = tuple(float(v) for v in a.at.split(","))
    except ValueError:
        at = ()
    if len(at) != 2 or not all(0 <= v <= 1 for v in at):
        sys.exit(f"--at wants two numbers from 0 to 1, such as 0.2,0.5, got '{a.at}'")
    frames = _clip_frames(a.clip)
    if not frames:
        sys.exit(f"{a.clip} has no frames")
    with av.open(a.clip) as f:
        fps = f.streams.video[0].average_rate or 16
    with Image.open(a.set) as im:
        plate = np.array(im.convert("RGB"))
    try:
        out = list(layers.compose(frames, plate, a.blur, a.wrap, a.zoom, at))
    except layers.LayerError as e:
        sys.exit(f"{a.clip}: {e}")
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    made = {*provenance.read(a.clip), *provenance.read(a.set)}
    write_frames(a.out, out, fps, crf="14", made_with=made)
    print("output", a.out)
    print(f"{len(out)} frames over {os.path.basename(a.set)}; look at the figure's edges and light before using it")


# ---------------------------------------------------------------- pixelate
def cmd_clip_hold(a):
    """Lay a stiff part from the clip's first frame over every frame, moved with the body."""
    import lart_art
    cv2 = lart_art.require_cv2("clip-hold")
    import av
    from PIL import Image
    from lart_art import hold, provenance, takes
    if not a.out.lower().endswith(".mp4"):
        sys.exit("--out must be a .mp4 file")
    if os.path.abspath(a.out) == os.path.abspath(a.clip):
        sys.exit("--out is the clip itself; pick another name")
    frames = _clip_frames(a.clip)
    if not frames:
        sys.exit(f"{a.clip} has no frames")
    size = frames[0].shape[1], frames[0].shape[0]
    try:
        pts = hold.area(a.area, size)
        follow = takes.box(a.follow, size, "--follow") if a.follow else hold.around(pts, size)
        out, move, turn, misfit = hold.hold(cv2, frames, pts, follow)
    except (hold.HoldError, takes.TakeError) as e:
        sys.exit(str(e))
    with av.open(a.clip) as f:
        fps = f.streams.video[0].average_rate or 16
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    write_frames(a.out, out, fps, crf="12", made_with=provenance.read(a.clip))
    look = os.path.splitext(a.out)[0] + "_held.png"
    picture, shown = hold.before_after(frames, out, pts, misfit)
    Image.fromarray(picture).save(look)
    print("output", a.out)
    print(f"the part moved at most {move:.1f} px and {turn:.1f} degrees")
    print(f"its edge fits worst at frame {max(range(len(misfit)), key=misfit.__getitem__)} (off by {max(misfit):.1f} of 255)")
    print(f"look at {look} (frames {', '.join(map(str, shown))}; as made above, held below): hair or cloth that crosses the area is painted over, and bits of "
          "the old part left outside it mean the area is too small")


def cmd_strike_cut(a):
    """Cut a pull-back, a hold, a fast stab and a held reach out of finished clips."""
    from PIL import Image, ImageDraw
    from lart_art import provenance, strike
    if not a.out.lower().endswith(".mp4"):
        sys.exit("--out must be a .mp4 file")
    try:
        parts = {n: strike.part(getattr(a, n), f"--{n}") for n in ("pull", "stab", "reach", "recover") if getattr(a, n)}
        if any(os.path.abspath(c) == os.path.abspath(a.out) for c, _, _ in parts.values()):
            sys.exit("--out is one of the clips; pick another name")
        clips = {c: _clip_frames(c) for c in {p[0] for p in parts.values()}}
        for n, (c, first, last) in parts.items():
            if max(first, last) >= len(clips[c]):
                raise strike.StrikeError(f"--{n}: {c} has frames 0 to {len(clips[c]) - 1}")
        sizes = {f[0].shape[1::-1] for f in clips.values()}
        if len(sizes) > 1:
            raise strike.StrikeError("the clips differ in size: " + ", ".join(f"{w}x{h}" for w, h in sorted(sizes)))
        ends = {n: p[1:] for n, p in parts.items()}
        rows = strike.plan(ends["pull"], ends["stab"], ends.get("reach"), ends.get("recover"), a.fps,
                           a.pull_for, a.hold_for, a.stab_for, a.reach_for)
    except strike.StrikeError as e:
        sys.exit(str(e))
    frames = [clips[parts[src][0]][i] for _, src, i in rows]
    jumps = strike.joins(rows, frames)
    if not a.still_camera:
        frames = strike.camera(frames, next(i for i, r in enumerate(rows) if r[0] == "reach"))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    made = {m for c in clips for m in (provenance.read(c) if os.path.isfile(c) else [])}
    write_frames(a.out, frames, a.fps, crf="12", made_with=made)
    look = os.path.splitext(a.out)[0] + "_strike.jpg"
    shown = strike.key_frames(rows)
    cols, tw = 4, 480
    th = round(tw * frames[0].shape[0] / frames[0].shape[1])
    page = Image.new("RGB", (cols * tw, -(-len(shown) // cols) * (th + 18)), (20, 20, 20))
    d = ImageDraw.Draw(page)
    for k, i in enumerate(shown):
        x, y = k % cols * tw, k // cols * (th + 18)
        page.paste(Image.fromarray(frames[i]).resize((tw, th)), (x, y + 18))
        d.text((x + 4, y + 3), f"{i} {rows[i][0]}", fill=(255, 255, 255))
    page.save(look, quality=88)
    print("output", a.out)
    count = {n: sum(r[0] == n for r in rows) for n in ("stance", "pull", "hold", "stab", "reach", "recover")}
    print(f"{len(rows)} frames at {a.fps} fps: " + ", ".join(f"{n} {c}" for n, c in count.items()))
    if count["stab"] / a.fps > strike.SLOWEST_STAB:
        print(f"note: the stab lasts {count['stab'] / a.fps:.2f} s; past {strike.SLOWEST_STAB} s it looks like a slide")
    if not a.reach:
        print("note: full reach is one frozen picture; give --reach a clip that settles from it, so hair and cloth keep moving")
    for i, before, after, change in jumps:
        print(f"join at frame {i} ({before} to {after}): changes by {change:.1f} of 255")
    print(f"look at {look} for armor, face, eyes or weapon that change between parts, then watch the clip")


def cmd_clip_check(a):
    """Rank takes of one shot by how well they keep the start picture's mouth, eyes and named parts."""
    import lart_art
    cv2 = lart_art.require_cv2("clip-check")
    import numpy as np
    from PIL import Image
    from lart_art import takes
    _need_image(a.start)
    with Image.open(a.start) as im:
        start = np.array(im.convert("RGB"))
    size = start.shape[1], start.shape[0]
    results = []
    try:
        mouth = takes.box(a.mouth, size, "--mouth")
        face = takes.box(a.face, size, "--face") if a.face else takes.face_around(mouth, size)
        eyes = [takes.box(e, size, "--eye") for e in a.eye]
        parts = {}
        for p in a.part:
            name, eq, b = p.partition("=")
            if not eq or not name.strip() or name in parts:
                raise takes.TakeError(f"--part wants NAME=X,Y,WIDTH,HEIGHT with a new name each time, got '{p}'")
            parts[name] = takes.box(b, size, f"--part {name}")
        for clip in a.clip:
            frames = _clip_frames(clip)
            if not frames:
                raise takes.TakeError(f"{clip} has no frames")
            if frames[0].shape != start.shape:
                raise takes.TakeError(f"{clip} is {frames[0].shape[1]}x{frames[0].shape[0]} but the start picture is "
                                      f"{size[0]}x{size[1]}; use the picture the clip was animated from, at its size")
            rows = takes.measure(cv2, start, frames, mouth, face, parts, eyes)
            results.append(dict(takes.verdict(rows, mouth), clip=clip, frames=rows))
    except takes.TakeError as e:
        sys.exit(str(e))
    best = [results[i] for i in takes.rank(results)]
    if a.json:
        print(json.dumps(best, indent=1))
    else:
        for r in best:
            print(f"{r['result'].upper():7} {r['clip']}")
            for w in r["why"]:
                print(f"        {w}")
            print("        " + ", ".join(f"{n} {v:.2f}" for n, (v, _) in r["parts"].items()))
        print("Watch the best take before using it: this can't see a changed highlight, a torn cape or a new object")
    if all(r["result"] == takes.REJECT for r in best):
        sys.exit("every take is rejected; make more with other seeds")


def _pixel_frames(path, one):
    """An image (one=True), a folder of frames or a clip -> frames. Transparency is kept: the frames are RGBA
    when any of them has an alpha channel, else RGB."""
    if not one and not os.path.isdir(path):
        return _clip_frames(path)
    import numpy as np
    from PIL import Image
    files = [path] if one else sorted(os.path.join(path, f) for f in os.listdir(path)
                                      if f.lower().endswith(FRAME_EXTS))
    if not files:
        sys.exit(f"no image frames ({', '.join(FRAME_EXTS)}) in {path}")
    frames = []
    try:
        for f in files:
            with Image.open(f) as im:
                has_alpha = im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info
                frames.append(np.array(im.convert("RGBA" if has_alpha else "RGB")))
    except Exception as e:  # Pillow raises several error types for a broken or non-image file
        sys.exit(f"can't read {f}: {e}")
    if any(f.shape[2] == 4 for f in frames):
        frames = [f if f.shape[2] == 4 else np.dstack([f, np.full(f.shape[:2], 255, np.uint8)]) for f in frames]
    return frames


def _grid_from(path):
    """--grid-from: the grid of an earlier pixelate run (frames.json, NAME.pixel.json, or the folder that holds
    frames.json) as dict(path, cell, phase, grid, source_size); or, for an image, dict(path, grid): one art
    pixel per pixel of that image (the small sprite a picture was made from)."""
    if os.path.isdir(path):
        path = os.path.join(path, "frames.json")
    if not os.path.isfile(path):
        sys.exit(f"--grid-from not found: {path}")
    if path.lower().endswith(FRAME_EXTS):
        from PIL import Image
        try:
            with Image.open(path) as im:
                return dict(path=path, grid=list(im.size))
        except Exception as e:  # Pillow raises several error types for a broken or non-image file
            sys.exit(f"can't read {path}: {e}")
    try:
        with open(path, encoding="utf-8-sig") as f:
            d = json.load(f)
        ref = dict(path=path, cell=[float(d["cell"][0]), float(d["cell"][1])], grid=[int(d["grid"][0]), int(d["grid"][1])],
                   phase=[float(v) for v in d.get("phase", [0, 0])][:2], source_size=d.get("source_size"))
        if len(ref["phase"]) != 2 or min(ref["cell"]) < 1 or min(ref["grid"]) < 1:
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        sys.exit(f"--grid-from: {path} is not a frames.json or .pixel.json written by pixelate (no usable cell and grid)")
    return ref


def cmd_pixelate(a):
    """Snap an image, a clip or a folder of frames onto a true pixel grid with one locked palette."""
    import numpy as np
    from PIL import Image
    from lart_art import pixel
    if not a.out:
        sys.exit("--out is required: a .png file for one image, a folder for a clip or a folder of frames")
    if a.scale < 1 or a.min_piece < 0:
        sys.exit("need --scale >= 1 and --min-piece >= 0")
    if a.cell is not None and a.grid:
        sys.exit("give --cell or --grid, not both")
    if a.grid_from and (a.cell is not None or a.grid):
        sys.exit("--grid-from already says the grid: leave out --cell and --grid")
    ref = _grid_from(a.grid_from) if a.grid_from else None
    grid = None
    if a.grid:
        m = re.fullmatch(r"(\d+)[xX](\d+)", a.grid.strip())
        if not m:
            sys.exit(f"--grid wants WxH in art pixels, such as 64x64; got: {a.grid}")
        grid = (int(m.group(1)), int(m.group(2)))
    if not os.path.exists(a.input):
        sys.exit(f"not found: {a.input}")
    one = os.path.isfile(a.input) and a.input.lower().endswith(FRAME_EXTS)
    ext = os.path.splitext(a.out)[1].lower()
    if one:
        if os.path.isdir(a.out) or ext != ".png":
            sys.exit(f"--out must be a .png file for a single image, got: {a.out}")
    elif os.path.isfile(a.out) or ext in FRAME_EXTS + (".json",):
        sys.exit(f"--out must be a folder for a clip or a folder of frames, got: {a.out}")
    frames = _pixel_frames(a.input, one)  # --out is checked first: a clip can take a while to decode
    key = a.key
    if key == "auto":
        key = "alpha" if frames[0].shape[2] == 4 and any(int(f[..., 3].min()) < 255 for f in frames) else "none"
    cell, phase = a.cell, None
    if ref:
        h, w = frames[0].shape[:2]
        gw, gh = ref["grid"]
        if "cell" not in ref:           # an image: its size is the grid
            if gw > w or gh > h or abs(w / gw - h / gh) > 0.02 * max(w / gw, h / gh):
                sys.exit(f"--grid-from {ref['path']} is {gw}x{gh} and {a.input} is {w}x{h}: one is not the other "
                         f"enlarged (the shapes differ). Crop to the same shape, or pass --cell or --grid")
            grid = (gw, gh)
        else:
            size = ref["source_size"]
            if size and list(size) != [w, h]:
                sys.exit(f"--grid-from {ref['path']} was read from a {size[0]}x{size[1]} picture and {a.input} is "
                         f"{w}x{h}: pass --grid {gw}x{gh} to stretch the same grid over it, or --cell")
            cell, phase = tuple(ref["cell"]), tuple(ref["phase"])
    try:
        palette = pixel.load_palette(a.palette) if a.palette else None
        outline = None
        if a.outline:
            if key == "none":
                sys.exit("--outline needs a cut-out figure: add --key green, or give frames with transparency")
            outline = "auto" if a.outline.lower() == "auto" else pixel.parse_hex(a.outline)
        out, info = pixel.pixelate(frames, key=key, cell=cell, grid=grid, palette=palette, colors=a.colors,
                                   outline=outline, min_piece=a.min_piece, tidy=a.tidy, phase=phase)
    except pixel.PixelError as e:
        sys.exit(f"{a.input}: {e}")
    gw, gh = info["grid"]
    if ref and [gw, gh] != ref["grid"]:
        sys.exit(f"--grid-from {ref['path']} has a {ref['grid'][0]}x{ref['grid'][1]} grid, but its cell size gives "
                 f"{gw}x{gh} on {a.input}: the two were not made the same way. Pass --grid or --cell")
    info = dict(source=os.path.abspath(a.input), tool="pixelate", key=key, scale=a.scale,
                size=[gw * a.scale, gh * a.scale], **info)
    how = (f"found on frame {info['detected_on']}, score {info['score']}" if info["detected"]
           else f"from {ref['path']}" if ref else "as given")
    print(f"grid {gw}x{gh} art pixels, cell {info['cell'][0]:g}x{info['cell'][1]:g} source px ({how})")
    # the round-trip check: on the right grid the middle of every cell is one flat colour
    doubts = []
    if info.get("clean"):
        print("grid check: this grid gives the picture back exactly"
              + (f" (the edge detector alone read {info['comb'][0]:.4g} source px per art pixel, which mixes colours "
                 f"inside its cells)" if "comb" in info else ""))
    else:
        print(f"grid check: {info['mixed']:.1%} of the cells hold more than one colour")
        if info["detected"] and info["score"] < 2 * pixel.MIN_GRID_SCORE:
            doubts.append("the grid is faint")
        if info["mixed"] > pixel.MIXED_WARN:
            doubts.append(f"{info['mixed']:.0%} of the cells hold more than one colour (a wrong grid, or a very soft picture)")
    if doubts and a.strict:
        sys.exit(f"{a.input}: {' and '.join(doubts)} (--strict), so nothing was written. Run without --strict to get "
                 f"the grid picture, or pass --cell, --grid or --grid-from")
    grid_png = None
    if doubts or a.show_grid:
        grid_png = (os.path.splitext(a.out)[0] + ".grid.png") if one else os.path.join(a.out, "grid.png")
    if doubts:
        print(f"WARNING: {' and '.join(doubts)}. Look at {grid_png}: every art pixel should fill one box. "
              f"If squares are split or merged, pass --cell or --grid")
    pal = info["palette"]
    print(f"palette {len(pal)} colours" + (f" from {a.palette}" if a.palette else "") + ": "
          + " ".join(pal[:32]) + (" ..." if len(pal) > 32 else ""))
    empty = [m["i"] for m in info["frames"] if m["bbox"] is None]
    if empty:
        print(f"WARNING: {len(empty)} empty frame(s) (nothing left after keying): {empty[:12]}")

    def save(img, dst):
        Image.fromarray(pixel.enlarge(img, a.scale)).save(dst, optimize=True)

    def save_grid():
        if grid_png:
            shown = frames[info.get("detected_on", 0)]
            Image.fromarray(pixel.grid_overlay(shown, info["cell"], info["phase"])).save(grid_png, optimize=True)
            print("output", grid_png)

    if one:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        save_grid()
        save(out[0], a.out)
        side = os.path.splitext(a.out)[0] + ".pixel.json"
        with open(side, "w", encoding="utf-8") as f:
            json.dump(info, f, indent=1)
        print("output", side)
        print("output", a.out)
        return
    os.makedirs(a.out, exist_ok=True)
    save_grid()
    names = [f"f{i:03d}.png" for i in range(len(out))]
    stale = sorted(f for f in os.listdir(a.out) if re.fullmatch(r"f\d{3,}\.png", f) and f not in names)
    if stale:
        print(f"WARNING: {len(stale)} frame file(s) from an earlier, longer run are still in {a.out} "
              f"({stale[0]} ... {stale[-1]}); frames.json lists this run's files")
    for img, name, meta in zip(out, names, info["frames"]):
        save(img, os.path.join(a.out, name))
        meta["file"] = name
    with open(os.path.join(a.out, "frames.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, indent=1)
    sheet = os.path.join(a.out, "sheet.png")
    Image.fromarray(pixel.contact_sheet(out)).save(sheet, optimize=True)
    print(f"{len(out)} frames f000.png ... {names[-1]} in {a.out}")
    print("output", os.path.join(a.out, "frames.json"))
    print("output", sheet)


def write_pixel_video(path, planes, size, fps, crf=10):
    """H.264 MP4 from frames already converted to video planes (pixel.to_yuv420), so no converter along the
    way can soften them. Tagged BT.709; the index sits at the front of the file, so it starts playing before
    it has fully downloaded."""
    import av
    c = av.open(path, "w", options={"movflags": "+faststart"})
    try:
        s = c.add_stream("libx264", rate=fps)
        s.width, s.height, s.pix_fmt = size[0], size[1], "yuv420p"
        s.options = {"crf": str(crf), "preset": "slow", "tune": "animation",
                     "x264-params": "colorprim=bt709:transfer=bt709:colormatrix=bt709"}
        for name, value in (("colorspace", 1), ("color_primaries", 1), ("color_trc", 1), ("color_range", 1)):
            try:
                setattr(s.codec_context, name, value)       # 1 = BT.709 / video range; older PyAV has no such field
            except (AttributeError, TypeError, ValueError):
                pass
        for packed in planes:
            for pkt in s.encode(av.VideoFrame.from_ndarray(packed, format="yuv420p")):
                c.mux(pkt)
        for pkt in s.encode():
            c.mux(pkt)
    finally:
        c.close()


def _export_frames(folder):
    """The frames of a pixel-art folder, in order: the files frames.json lists when pixelate wrote one (its
    sheet.png and grid.png are not frames), else every image, by the numbers in its name."""
    import numpy as np
    from PIL import Image
    listed = os.path.join(folder, "frames.json")
    if os.path.isfile(listed):
        try:
            with open(listed, encoding="utf-8-sig") as f:
                names = [m["file"] for m in json.load(f)["frames"]]
            if any(not isinstance(n, str) or os.path.basename(n) != n for n in names):
                raise ValueError        # frames live in this folder; a path that points elsewhere is not followed
        except (OSError, ValueError, KeyError, TypeError):
            sys.exit(f"can't read the frame list in {listed}")
    else:
        names = sorted((f for f in os.listdir(folder) if f.lower().endswith(FRAME_EXTS)),
                       key=lambda n: [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", n)])
    if not names:
        sys.exit(f"no image frames ({', '.join(FRAME_EXTS)}) in {folder}")
    frames = []
    for n in names:
        try:
            with Image.open(os.path.join(folder, n)) as im:
                frames.append(np.array(im.convert("RGBA")))
        except Exception as e:  # Pillow raises several error types for a missing, broken or non-image file
            sys.exit(f"can't read {os.path.join(folder, n)}: {e}")
        if frames[-1].shape != frames[0].shape:
            sys.exit(f"{n} is {frames[-1].shape[1]}x{frames[-1].shape[0]} and {names[0]} is "
                     f"{frames[0].shape[1]}x{frames[0].shape[0]}: every frame must have the same size")
    return names, frames


def cmd_pixel_export(a):
    """A folder of native-size pixel-art frames -> MP4, GIF, a still and a frame sheet, enlarged by whole
    numbers only so every art pixel stays a sharp square."""
    import numpy as np
    from PIL import Image
    from lart_art import pixel
    if not a.out:
        sys.exit("--out is required: the folder for the exported files")
    if os.path.isfile(a.out) or os.path.splitext(a.out)[1].lower() in FRAME_EXTS + (".json", ".mp4", ".gif"):
        sys.exit(f"--out must be a folder, got: {a.out}")
    if not os.path.isdir(a.input):
        sys.exit(f"pixel-export wants a folder of frames (one art pixel = one pixel), got: {a.input}")
    if not 1 <= a.fps <= 60 or a.hold < 0 or not 0 <= a.crf <= 51:
        sys.exit("need --fps 1..60, --hold 0 (pick one) or more, and --crf 0..51")
    if a.gif_scale is not None and a.gif_scale < 1:
        sys.exit("--gif-scale wants a whole number from 1")
    size = None
    if a.size:
        m = re.fullmatch(r"(\d+)[xX](\d+)", a.size.strip())
        if not m:
            sys.exit(f"--size wants WxH in pixels, such as 1080x1080; got: {a.size}")
        size = (int(m.group(1)), int(m.group(2)))
    name = a.name or os.path.basename(os.path.normpath(a.input))
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
        sys.exit(f"--name may hold letters, digits, dot, dash and underscore only, got: {name}")
    names, frames = _export_frames(a.input)
    h, w = frames[0].shape[:2]
    try:
        bg = pixel.parse_hex(a.bg) if a.bg else None
        flat = [pixel.flatten(f, bg) for f in frames]
        scale, (W, H), at = pixel.export_scale(w, h, a.scale, size)
        if max(W, H) > 8192:
            raise pixel.PixelError(f"{W}x{H} is too large (8192 a side at most): lower --scale")
        pixel.place(flat[0], scale, (W, H), at, bg)     # asks for --bg now if a border is needed
        delays = pixel.gif_delays(len(flat), a.fps) if not a.no_gif else []
        palette = pixel.shared_palette(flat, a.gif_colors) if not a.no_gif else None
    except pixel.PixelError as e:
        sys.exit(f"{a.input}: {e}")
    if not a.no_mp4 and (W % 2 or H % 2):
        sys.exit(f"the video would be {W}x{H} and an MP4 needs even sides: use an even --scale, or --size with even "
                 f"numbers (the frames are {w}x{h})")
    still_i = a.still if a.still >= 0 else len(flat) + a.still
    if not 0 <= still_i < len(flat):
        sys.exit(f"--still {a.still} is outside the {len(flat)} frames")
    hold = a.hold or max(1, -(-24 // int(round(a.fps))))  # players and upload sites handle 24 fps and up best
    seconds = len(flat) / a.fps
    print(f"{len(flat)} frames of {w}x{h} at {a.fps:g} fps ({seconds:.1f} s), {scale}x -> {W}x{H}"
          + ("" if (W, H) == (w * scale, h * scale) else f" (art {w * scale}x{h * scale}, centred)"))
    os.makedirs(a.out, exist_ok=True)
    made = {}

    def big(i):
        return pixel.place(flat[i], scale, (W, H), at, bg)

    if not a.no_mp4:
        if scale % 2:
            print(f"note: {scale}x is odd. A video stores colour once per 2x2 pixels, so colour edges soften by a "
                  f"pixel; an even scale keeps them exact")
        path = os.path.join(a.out, f"{name}-{W}x{H}.mp4")
        try:
            write_pixel_video(path, (p for i in range(len(flat)) for p in [pixel.to_yuv420(big(i))] * hold),
                              (W, H), a.fps * hold, a.crf)
        except ImportError as e:
            sys.exit(f"can't write the MP4 (PyAV is missing: {e}). --no-mp4 skips it")
        except Exception as e:  # PyAV raises its own error types
            sys.exit(f"can't write {path}: {e}")
        made["mp4"] = dict(file=os.path.basename(path), size=[W, H], scale=scale, fps=a.fps * hold, hold=hold, crf=a.crf)
        print("output", path)
    if not a.no_gif:
        # a GIF grows fast with size: by default about three quarters of a megapixel, and never above the video
        g = a.gif_scale or max(1, min(scale, int((750_000 / (w * h)) ** 0.5)))
        pal_img = Image.new("P", (1, 1))
        pal_img.putpalette(palette.ravel().tolist())
        gif = []
        for f in flat:
            im = Image.fromarray(pixel.enlarge(pixel.to_indexed(f, palette), g), "P")
            im.putpalette(palette.ravel().tolist())
            gif.append(im)
        path = os.path.join(a.out, f"{name}-{w * g}x{h * g}.gif")
        gif[0].save(path, save_all=True, append_images=gif[1:], duration=delays, loop=0, disposal=1, optimize=False)
        made["gif"] = dict(file=os.path.basename(path), size=[w * g, h * g], scale=g, colours=int(len(palette)))
        print(f"gif palette: {len(palette)} colours, one for every frame")
        print("output", path)
    path = os.path.join(a.out, f"{name}-still-{W}x{H}.png")
    Image.fromarray(big(still_i)).save(path, optimize=True)
    made["still"] = dict(file=os.path.basename(path), frame=still_i, size=[W, H])
    print("output", path)
    path = os.path.join(a.out, f"{name}-sheet.png")
    Image.fromarray(pixel.contact_sheet([np.dstack([f, np.full(f.shape[:2], 255, np.uint8)]) for f in flat])).save(
        path, optimize=True)
    made["sheet"] = dict(file=os.path.basename(path))
    print("output", path)
    path = os.path.join(a.out, f"{name}.export.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(dict(source=os.path.abspath(a.input), tool="pixel-export", frames=len(flat), frame_size=[w, h],
                       fps=a.fps, seconds=round(seconds, 3), bg=a.bg, first=names[0], last=names[-1], files=made),
                  f, indent=1)
    print("output", path)


def _parse_periods(text):
    try:
        lo, hi = (int(v) for v in str(text).split(":"))
    except ValueError:
        sys.exit(f"--periods wants LO:HI whole numbers of clip frames, such as 14:40, got '{text}'")
    if not 2 <= lo <= hi:
        sys.exit(f"--periods wants 2 <= LO <= HI, got '{text}'")
    return lo, hi


def cmd_loop_repick(a):
    """Re-cut a walk clip for the smoothest loop (DIS optical flow), keeping --like's cell size and baseline."""
    import numpy as np
    from PIL import Image
    import lart_art
    from lart_art import cycle
    final = _strip_out(a.out)
    out = _guard_begin(a, final, "cycle")
    periods = _parse_periods(a.periods)
    if a.cells < 3:
        sys.exit("need --cells >= 3")
    if not a.like or not os.path.isfile(a.like):
        sys.exit(f"--like strip not found: {a.like}")
    lart_art.require_cv2()  # exit 6 now, before decoding the clip
    with Image.open(a.like) as im:
        like_arr = np.array(im.convert("RGBA"))
    side = os.path.splitext(a.like)[0] + ".map.json"
    like_info = None
    if os.path.isfile(side):
        try:
            with open(side, encoding="utf-8") as f:
                like_info = json.load(f)
        except (OSError, ValueError):
            like_info = None  # a damaged sidecar: measure the strip instead
    try:
        like = cycle.like_geometry(like_arr, a.cells, like_info)
    except cycle.CycleError as e:
        sys.exit(f"--like {a.like}: {e}")
    frames = _clip_frames(a.clip)
    try:
        strip, info = cycle.loop_repick(frames, a.cells, periods, like=like)
    except cycle.CycleError as e:
        sys.exit(f"{a.clip}: {e}")
    _write_strip(out, strip, info, a.clip, "loop-repick",
                 dict(cells=a.cells, periods=f"{periods[0]}:{periods[1]}", like=os.path.abspath(a.like)))
    _guard_finish(a, out, final)


# ---------------------------------------------------------------- --guard (producing commands) and `guard`
GUARD_IO_EXIT = 8  # the guard could not move the result into place (locked, read-only): not a reject (1); the message says how far it got


def _guard_begin(a, out, default_kind):
    """Before any work: with --guard find the project's artguard.json (exit with how to make one when there is
    none) and settle the kind; return where the command writes (the candidate file, or OUT itself without --guard)."""
    if not getattr(a, "guard", False):
        if getattr(a, "accept", None):
            sys.exit("--accept needs --guard")
        return out
    from lart_art import guard
    try:
        a.guard_kind = guard.prepare(out, default_kind)
    except guard.GuardError as e:
        sys.exit(str(e))
    guard.clear_candidate(out)  # a crashed run's leftovers must not be moved or merged over the kept files
    return guard.candidate_path(out)


def _guard_finish(a, written, out, companions=()):
    """Print `output OUT`, after running the guard on the candidate when --guard is on: exit 1 when it is rejected
    (the kept file is untouched, the candidate stays beside it as .rejected)."""
    if getattr(a, "guard", False):
        from lart_art import guard
        try:
            shipped = guard.guard(written, out, kind=a.guard_kind, accept=a.accept, companions=companions)
        except guard.GuardError as e:
            sys.exit(str(e))
        except OSError as e:  # a locked or unwritable file; the message says how far the move got
            print(f"guard: could not move the checked result into place: {e}", file=sys.stderr)
            sys.exit(GUARD_IO_EXIT)
        if not shipped:
            sys.exit(1)
    print("output", out)


def cmd_guard(a):
    """Asset guard. check PATH... reports each file against artguard.json (exit 1 on a blocking fail); baseline
    PATH... records the current versions for comparison; approve PATH... --by NAME --said "WORDS" records an
    approval and runs only on the user's own typed words in chat, never on a relayed message."""
    from lart_art import guard
    try:
        code = guard.run_cli(a.action, a.paths, by=a.by, said=a.said, as_json=a.json)
    except guard.GuardError as e:
        sys.exit(str(e))
    if code:
        sys.exit(code)


# ---------------------------------------------------------------- batch, review, pose sheets, guided check
def run_batch_file(jobs_path, out, manifest_path, only=None, resume=False, front=False):
    """Run a jobs file through batch.run with this PC's ComfyUI; the one path `batch` and `lora expand` share.
    Returns batch.run's {"done", "skipped", "failed"}; raises ValueError / TimeoutError for a bad job file, path
    or lock, and exits 5 (before any work) when a model needs the user's OK."""
    from lart_art import batch
    manifest = load_manifest()
    _registry()  # jobs may name registered LoRAs
    batch.check_paths(out, manifest_path)  # before any other work
    jobs = batch.load_jobs(jobs_path)
    # argument checks, the licence check and staging all happen inside run(), before the first submit;
    # ComfyUI only has to be up once the licences are settled (require_up runs between the two)
    return batch.run(jobs, out, manifest_path, only=only, resume=resume, front=front,
                     submit=submit, stage_input=stage_input, ready=require_up,
                     check_license=lambda mid: require_license(mid, CONFIG, manifest),
                     check_workflow=lambda wf: check_workflow_licenses(wf, CONFIG, manifest),
                     catalogue=manifest, style_defaults=CONFIG.get("style_defaults"))


def cmd_batch(a):
    """Generate many images from a jobs file; see lart_art.batch."""
    try:
        only = [c for c in a.only.split(",") if c] if a.only else None
        res = run_batch_file(a.jobs, a.out, a.manifest, only=only, resume=a.resume, front=a.front)
    except (ValueError, TimeoutError) as e:
        sys.exit(str(e))
    print(f"batch: {len(res['done'])} done, {len(res['skipped'])} skipped, {len(res['failed'])} failed")
    if res["failed"]:
        sys.exit(1)


def cmd_review(a):
    """Write the standalone review page for a batch manifest; see lart_art.review."""
    from lart_art import review
    for what, path in (("manifest", a.manifest), ("selection", a.selection)):
        if not os.path.isfile(path):
            sys.exit(f"{what} file not found: {path}")
    if os.path.isdir(a.out):
        sys.exit(f"--out must be an HTML file such as review.html, not a folder: {a.out}")
    if os.path.splitext(a.out)[1].lower() not in (".html", ".htm"):
        sys.exit(f"--out must end in .html (the review page; thumbnails go in OUT_files/), got: {a.out}")
    try:
        res = review.build(a.manifest, a.selection, a.out)
    except (ValueError, TimeoutError) as e:
        sys.exit(str(e))
    print(f"shown {res['shown']} rejected {res['rejected']}")
    print("output", res["html"])


def cmd_make_pose_sheet(a):
    """Write the 4-view OpenPose skeleton sheet."""
    from PIL import Image
    from lart_art import poses
    if os.path.isdir(a.out):
        sys.exit(f"--out must be a PNG file such as pose.png, not a folder: {a.out}")
    if os.path.splitext(a.out)[1].lower() != ".png":
        sys.exit(f"--out must end in .png (the ControlNet reads the skeleton colours exactly), got: {a.out}")
    try:
        sheet = poses.turnaround_sheet(poses.parse_size(a.size), a.build)
    except ValueError as e:
        sys.exit(str(e))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    Image.fromarray(sheet).save(a.out)
    print("output", a.out)


def cmd_render_guides(a):
    """Render a 3D model's guide images with Blender; see lart_art.passes."""
    from lart_art import blender, passes
    try:
        res = passes.render(a.model, a.out, CONFIG, views=passes.parse_views(a.views), size=passes.parse_size(a.size),
                            objects=a.object or [], rotate=passes.parse_rotate(a.rotate))
    except blender.BlenderMissing as e:
        print(e, file=sys.stderr)
        sys.exit(2)
    except (passes.PassError, OSError) as e:
        sys.exit(f"render-guides: {e}")
    lo = [min(o["min"][i] for o in res["objects"]) for i in range(3)]
    hi = [max(o["max"][i] for o in res["objects"]) for i in range(3)]
    print(f"objects {len(res['objects'])}  size {' x '.join(f'{h - l:.3g}' for l, h in zip(lo, hi))} (X x Y x Z)  "
          f"lowest point Z {lo[2]:.3g}")
    for view, v in res["views"].items():
        scale = f"{v['metres_per_pixel']:.4g} metres per pixel" if v["metres_per_pixel"] else "perspective"
        print(f"{view}: {scale}, covers {v['coverage']:.1%} of the frame")
        if v["coverage"] < passes.MIN_COVERAGE:
            print(f"WARNING: {view} is too small in the frame for check-guided; use another --size shape")
    if res.get("instancers"):
        print(f"WARNING: left out the copies made by {', '.join(res['instancers'][:10])}: instances are not rendered. "
              "In Blender, use Object > Apply > Make Instances Real and save first.")
    if res["floating"]:
        names = ", ".join(res["floating"][:10]) + (", ..." if len(res["floating"]) > 10 else "")
        print(f"WARNING: {len(res['floating'])} object(s) touch nothing that reaches the ground: {names}. "
              "Look at the side and front views.")
    for f in res["files"]:
        print("output", f)


def cmd_render_shots(a):
    """Render the shots of a shot file with Blender; see lart_art.shots."""
    from lart_art import blender, shots
    try:
        film = shots.load(a.shots)
        if a.size:
            film["size"] = shots._size(a.size, "--size")
        if a.commercial:
            film["commercial"] = True
        if not 1 <= a.samples <= 1024 or not 0 < a.max_minutes <= 1440:
            sys.exit("render-shots: --samples goes from 1 to 1024 and --max-minutes up to 1440")
        files = shots.render(film, a.out, CONFIG, still=a.still, only=a.only or [], minutes=a.max_minutes,
                             samples=a.samples, save_blend=a.save_blend, say=lambda s: print(s, flush=True))
    except blender.BlenderMissing as e:
        print(e, file=sys.stderr)
        sys.exit(2)
    except shots.LicenceError as e:
        print(f"render-shots: {e}", file=sys.stderr)
        sys.exit(5)
    except (shots.ShotError, OSError) as e:
        sys.exit(f"render-shots: {e}")
    for f in files:
        print("output", f)


def cmd_build_model(a):
    """Run a modelling script in Blender; see lart_art.modelling."""
    from lart_art import blender, modelling
    try:
        files = modelling.build(a.script, a.out, CONFIG, minutes=a.max_minutes)
    except blender.BlenderMissing as e:
        print(e, file=sys.stderr)
        sys.exit(2)
    except (modelling.BuildError, OSError) as e:
        sys.exit(f"build-model: {e}")
    for f in files:
        print("output", f)


def cmd_retarget(a):
    """Animations from another skeleton onto a VRM character; see lart_art.retarget."""
    from lart_art import retarget
    try:
        moves = retarget.Rig(a.moves)
        if a.list:
            print("\n".join(moves.clips()) or "no animations")
            return
        if not a.character or not a.out:
            sys.exit("retarget: give the character's VRM file and --out, or --list")
        retarget.build(moves, a.character, a.out, a.clip, a.hands)
    except (retarget.RetargetError, OSError) as e:
        sys.exit(f"retarget: {e}")
    print("output", a.out)


def cmd_act(a):
    """Swinging hair, blinks, looks, expressions and speech for a VRM character; see lart_art.act."""
    from lart_art import act, retarget
    try:
        if a.list:
            print("\n".join(act.listing(retarget.Rig(a.character))))
            return
        if not a.plan or not a.out:
            sys.exit("act: give the acting file (references/acting.md) and --out, or --list")
        act.build(a.character, a.plan, a.out)
    except (retarget.RetargetError, OSError) as e:
        sys.exit(f"act: {e}")
    print("output", a.out)


def cmd_fight(a):
    """Two characters trade blows; see lart_art.fight."""
    from lart_art import fight, retarget
    try:
        files, failed = fight.build(a.fight, a.out)
    except (retarget.RetargetError, OSError) as e:
        sys.exit(f"fight: {e}")
    for f in files:
        print("output", f)
    if failed:
        sys.exit(f"fight: {len(failed)} of the shots don't hold up: {', '.join(failed)}")


def cmd_film(a):
    """The film loop; see lart_art.film."""
    from lart_art import blender, film, shots
    say = lambda s: print(s, flush=True)  # noqa: E731
    try:
        if a.action == "new":
            limits = {k: v for k, v in (("rounds", a.rounds), ("minutes", a.minutes), ("disk_gb", a.disk_gb)) if v is not None}
            if any(v <= 0 for v in limits.values()) or not 1 <= a.samples <= 1024:
                sys.exit("film: the limits must be above 0, and --samples goes from 1 to 1024")
            film.new(a.dir, a.prompt, a.must, limits, a.commercial, a.samples)
        elif a.action == "round":
            from lart_art.lora import train
            games = train.games_running(CONFIG)
            if games:
                sys.exit(f"film: a game is running ({', '.join(games)}), and rendering would take the GPU from it. Go on "
                         "when it is closed (the profile's `games` list names these programs)")
            for f in film.round_(a.dir, CONFIG, video=a.video, note=a.note, say=say):
                print("output", f)
        elif a.action == "judge":
            film.judge(a.dir, a.verdict, say=say)
        elif a.action == "say":
            film.person(a.dir, a.shot, a.verdict, a.said)
        elif a.action == "finish":
            files, left = film.finish(a.dir, CONFIG, say=say)
            for f in files:
                print("output", f)
            if left:
                print("NOT FINISHED. This is a draft; tell the user what it does not meet:", file=sys.stderr)
                for name, why in left.items():
                    for w in why:
                        print(f"  {name}: {w}", file=sys.stderr)
                sys.exit(1)
            say("every shot and every must-have passed")
            return
        for line in film.status(a.dir):
            say(line)
    except blender.BlenderMissing as e:
        print(e, file=sys.stderr)
        sys.exit(2)
    except shots.LicenceError as e:
        print(f"film: {e}", file=sys.stderr)
        sys.exit(5)
    except (film.FilmError, shots.ShotError, OSError) as e:
        sys.exit(f"film: {e}")


def _add_sound(video, audio, out):
    """`video` with `audio` under it, cut to the video's length. The picture and its record are copied as they are."""
    from fractions import Fraction

    import av
    with av.open(video) as v, av.open(audio) as m, av.open(out, "w") as c:
        c.metadata.update(v.metadata)
        pic, end = v.streams.video[0], float(v.streams.video[0].duration * v.streams.video[0].time_base)
        to_pic = c.add_stream_from_template(pic)
        to_snd = c.add_stream("aac", rate=48000)
        for pkt in v.demux(pic):
            if pkt.dts is not None:
                pkt.stream = to_pic
                c.mux(pkt)
        same, done = av.AudioResampler(format="fltp", layout="stereo", rate=48000, frame_size=1024), 0
        for f in [*m.decode(audio=0), None]:
            for r in same.resample(f):
                if done < end * 48000:
                    r.pts, r.time_base = done, Fraction(1, 48000)
                    done += r.samples
                    c.mux(to_snd.encode(r))
        c.mux(to_snd.encode(None))


def _scene_figures(a, s, d, paths, shown, frames):
    """{frame: mask of the figures} for the frames whose effects go behind them."""
    import numpy as np
    from lart_art import layers, matte, scene
    from PIL import Image
    size, plate, done, out, lost = frames[0].shape[1::-1], None, {}, {}, {}
    if d["set"]:
        with Image.open(s["folder"] / s["files"][d["set"]]) as im:
            plate = layers.cover(np.array(im.convert("RGB")), size)
    for i in scene.masked(d):
        c, k = shown[i]
        if (c, k) not in done:
            try:
                done[c, k] = matte.given(paths[c], k, size)
                if done[c, k] is None:
                    if plate is None:
                        raise matte.MatteError("the shot names no set to compare it with")
                    done[c, k] = matte.figures(frames[i], plate)
            except matte.MatteError as e:
                done[c, k] = None
                lost[c, k] = str(e)
        if done[c, k] is not None:
            out[i] = done[c, k]
    for (c, k), why in lost.items():
        print(f"LOOK {d['name']}: no figure found in frame {k} of {c}, so the effects there go over everything: {why}. "
              f"Name the empty set as 'set', or `cutout` that frame and save it as {os.path.join(str(matte.folder(c)), f'{k:04d}.png')}")
    return out


def _scene_rig(a, scene):
    """The layers and the poses of the drawn characters, as pictures to look at and to paint over."""
    from lart_art import rig
    from PIL import Image, ImageDraw
    s = scene.load(a.dir)
    cast = {w: c["puppet"] for w, c in s["cast"].items() if c["puppet"] and a.who in (None, w)}
    if not cast:
        raise scene.SceneError("no such character with a 'rig' line in characters.md, such as: rig: sword, ponytail, cape")
    dark = s["palette"].get("shadow", "#1A1B26")
    for who, r in cast.items():
        folder = os.path.join(a.dir, "characters", who)
        os.makedirs(folder, exist_ok=True)
        for name in rig.LAYERS:
            im, path = rig.sheet(r, dark, dark, name), os.path.join(folder, f"{name}.png")
            if im.getbbox() and not os.path.exists(path):   # never over what someone painted
                im.save(path)
        print("output", folder)
        page = Image.new("RGB", (4 * 480, 3 * 400), "#9AA9B8")
        for k, name in enumerate(rig.POSES):
            shot = rig.Shot({who: r}, [{who: ({**rig.BASE, **rig.pose(name), "at": 0.45}, 0)}], Image.new("RGB", (480, 400), "#9AA9B8"), (480, 400),
                            dark, dark, height=0.66)
            tile = Image.fromarray(shot.frame(0)[0])
            ImageDraw.Draw(tile).text((8, 6), name, fill="#000000")
            page.paste(tile, (k % 4 * 480, k // 4 * 400))
        look = os.path.join(a.dir, "out", f"{who}_poses.jpg")
        os.makedirs(os.path.dirname(look), exist_ok=True)
        page.save(look, quality=90)
        print("output", look)


def _scene_cut(a, scene):
    from lart_art import film, provenance, timing
    from PIL import Image, ImageDraw
    s, rows, whole = scene.check(a.dir, a.shot)
    bad = [f"{d['name']}: {b}" for d, faults, _ in rows for b in faults] + whole
    if bad:
        raise scene.SceneError("not cut, because the plan does not pass:\n" + "\n".join(bad))
    out = os.path.join(a.dir, "out")
    os.makedirs(out, exist_ok=True)
    names = {c for d, _, _ in rows for c in scene.clips(d)}
    paths = {c: os.path.join(a.dir, c) for c in names}   # an absolute path stays as it is
    for c, p in paths.items():
        if not os.path.exists(p):
            raise scene.SceneError(f"no such clip: {p}")
    made = {c: provenance.read(p) if os.path.isfile(p) else [] for c, p in paths.items()}
    if s["commercial"]:
        manifest = load_manifest()
        names = sorted({n for m in made.values() for n in m})
        ids = models_in_workflow({"0": {"class_type": "record", "inputs": {"files": names}}}, manifest)
        registry, why = _registry(), "style.md says commercial: yes"
        registry.check_commercial([(why, lo) for lo in map(registry.for_file, names) if lo], "scene cut",
                                  "make the clip again without it", [(why, m) for m in ids], manifest)
        for c, m in made.items():
            if not m:
                print(f"CHECK {c}: no record of what made it; ask the user where it came from")
    videos, size = [], None
    for d, _, _ in rows:
        if d["poses"]:
            shown, clips = scene.drawn(s, d), {}
            pairs = [shown.frame(i) for i in range(d["frames"])]
            frames, figures = [f for f, _ in pairs], {i: pairs[i][1] for i in scene.masked(d)}
        else:
            clips = {c: _clip_frames(paths[c]) for c in scene.clips(d)}
        sizes = {f[0].shape[1::-1] for f in clips.values() or [frames]} | ({size} if size else set())
        if len(sizes) > 1:
            raise scene.SceneError("the clips differ in size: " + ", ".join(f"{w}x{h}" for w, h in sorted(sizes)))
        size = sizes.pop()
        if size[0] % 2 or size[1] % 2:
            raise scene.SceneError(f"the clips are {size[0]}x{size[1]}; an MP4 needs even sizes")
        if clips:
            shown = scene.plan(s, d, {c: len(f) for c, f in clips.items()})
            for x, y in scene.stalls(shown, d, s["fps"]):
                print(f"LOOK {d['name']}: the same picture stands from frame {x} to {y}; it will look frozen")
            frames = [clips[c][i] for c, i in shown]
            figures = _scene_figures(a, s, d, paths, shown, frames)
        frames = scene.finish(frames, s, d, figures)
        if (n := timing.flashes(frames, s["fps"])) > 3:
            raise scene.SceneError(f"{d['name']}: {n} full-screen flashes within one second, and more than three can cause "
                                   "seizures. Use fewer or shorter impact frames")
        path = os.path.join(out, f"{d['name']}.mp4")
        write_frames(path, frames, s["fps"], crf="12", made_with={m for c in clips for m in made[c]})
        videos.append(path)
        print("output", path)
        keys = sorted({x for p in d["phases"] for x in p["frames"]}
                      | {i for p in d["phases"] if p["name"] in ("strike", "impact") for i in range(p["frames"][0], p["frames"][1] + 1)}
                      | {i for e in d["effects"] if e["kind"] == "impact" for i in range(e["frames"][0], e["frames"][1] + 1)})
        cols, tw = 4, 480
        th = round(tw * size[1] / size[0])
        page = Image.new("RGB", (cols * tw, -(-len(keys) // cols) * (th + 18)), (20, 20, 20))
        pen = ImageDraw.Draw(page)
        for k, i in enumerate(keys):
            x, y = k % cols * tw, k // cols * (th + 18)
            page.paste(Image.fromarray(frames[i]).resize((tw, th)), (x, y + 18))
            part = next(p["name"] for p in d["phases"] if p["frames"][0] <= i <= p["frames"][1])
            pen.text((x + 4, y + 3), f"{i} {part}", fill=(255, 255, 255))
        look = os.path.join(out, f"{d['name']}_keys.jpg")
        page.save(look, quality=88)
        print("output", look)
    if size != s["size"]:
        print(f"note: the shots are {size[0]}x{size[1]} and the style says {s['size'][0]}x{s['size'][1]}; upscale-video comes last")
    if a.shot:
        return
    whole_film, grid = os.path.join(out, "film.mp4"), scene.load_beats(s)
    joined = os.path.join(out, "film_silent.mp4")
    film.join(videos, joined, comment=json.dumps(sorted({m for v in made.values() for m in v})) if any(made.values()) else None)
    import av
    with av.open(joined) as c:
        n = timing.flashes((f.to_ndarray(format="rgb24") for f in c.decode(video=0)), s["fps"])
    if n > 3:
        os.remove(joined)
        raise scene.SceneError(f"{n} full-screen flashes within one second where two shots meet, and more than three can cause "
                               "seizures. Move an impact frame away from the cut")
    if grid:
        _add_sound(joined, os.path.join(a.dir, grid["audio"]), whole_film)
        os.remove(joined)
    else:
        os.replace(joined, whole_film)
    print("output", whole_film)


def cmd_scene(a):
    """The scene bible, the shot check, beats and the cut; see lart_art.scene."""
    from lart_art import scene, timing
    try:
        if a.action == "new":
            for f in scene.new(a.dir, a.name or os.path.basename(os.path.abspath(a.dir)), a.fps, a.size):
                print("output", f)
        elif a.action == "lock":
            s = scene.lock(a.dir, a.said)
            print(f"locked: {len(s['cast'])} characters, {len(s['palette'])} colors, {len(s['files'])} files")
        elif a.action == "vet":
            why = scene.vet(a.text)
            for w in why:
                print("NO", w)
            if why:
                sys.exit(1)
            print("ok: one clear action")
        elif a.action == "beats":
            b = scene.save_beats(a.dir, a.audio, a.bpm, a.first_beat)
            f = b["beat_frames"]
            if f:
                print(f"{b['bpm']:g} BPM{'' if b['steady'] else ' on average, not steady'}, {60 / b['bpm'] * b['fps']:.2f} frames a "
                      f"beat at {b['fps']} fps, {len(f)} beats")
                print("beats at frames " + " ".join(map(str, f[:32])) + (" ..." if len(f) > 32 else ""))
                print("Play it against the music: a computer can pick half or double the tempo, or count between the beats. "
                      "Then give --bpm and --first-beat SECONDS")
            else:
                print("no steady pulse found; the starts of the sounds can still carry hits")
            f = b["start_frames"]
            print(f"{len(f)} clear starts at frames " + " ".join(map(str, f[:32])) + (" ..." if len(f) > 32 else ""))
        elif a.action == "colors":
            s = scene.load(a.against) if a.against else None
            if a.who and (not s or a.who not in s["cast"]):
                raise scene.SceneError(f"--who needs --against DIR and a name from its characters.md, got {a.who}")
            against = [] if not s else s["cast"][a.who]["colours"] if a.who else \
                [*s["palette"].values(), *(c for p in s["cast"].values() for c in p["colours"])]
            if s and not against:
                raise scene.SceneError("there are no colors to compare with")
            found, shares = scene.colours(a.picture, a.count, list(dict.fromkeys(against)))
            for h, part in found:
                print(f"{h}  {part:6.1%}")
            for h, part in shares.items():
                print(f"locked {h}  {part:6.1%}" + ("  LOOK: not in this picture" if part < 0.002 else ""))
            if shares:
                print("Light and shadow move colors, and a part can be out of view: a LOOK is a reason to compare the two "
                      "pictures, not a verdict")
        elif a.action in ("check", "prompt", "track"):
            s, rows, whole = scene.check(a.dir, a.shot)
            wrong = bool(whole) or any(bad for _, bad, _ in rows)
            to = sys.stdout if a.action == "check" else sys.stderr
            for d, bad, look in rows:
                n = d.get("frames")
                if a.action == "check" and not bad:
                    print(f"PASS {d['name']}: {n} frames, {n / s['fps']:.2f} s, from film frame {d['start']}"
                          + (f", hit at {', '.join(map(str, d['hits']))}" if d.get("hits") else ""))
                for b in bad:
                    print(f"FAIL {d['name']}: {b}", file=to)
                for b in look:
                    print(f"LOOK {d['name']}: {b}", file=to)
            for b in whole:
                print(f"FAIL film: {b}", file=to)
            if wrong:
                sys.exit(1)
            if a.action == "prompt":
                d = rows[0][0]
                words, never, pictures = scene.prompt(s, d, a.still)
                print("prompt:", words)
                if never:
                    print("negative, on top of the default:", never)
                for p in pictures:
                    print("picture", p)
            elif a.action == "track":
                path = os.path.join(a.dir, "out", f"{rows[0][0]['name']}.track.json")
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump({"fps": s["fps"], "frames": scene.track(s, rows[0][0])}, f, indent=1)
                print("output", path)
        elif a.action == "rig":
            _scene_rig(a, scene)
        else:
            _scene_cut(a, scene)
    except (scene.SceneError, timing.TimingError, OSError) as e:
        sys.exit(f"scene: {e}")


def cmd_check_guided(a):
    """Score a painted image against its guide silhouette; exit 1 when it does not pass."""
    import numpy as np
    from PIL import Image
    from lart_art import guided
    Image.MAX_IMAGE_PIXELS = None
    for what, path in (("image", a.image), ("mask", a.mask)):
        if not os.path.isfile(path):
            sys.exit(f"{what} file not found: {path}")
    try:
        with Image.open(a.image) as im:
            painted = np.asarray(im.convert("RGB"))
        s = guided.score(painted, guided.load_mask(a.mask))
    except (ValueError, OSError) as e:
        sys.exit(f"check-guided: {e}")
    ok = guided.passes(s)
    if a.json:
        print(json.dumps({**{k: round(v, 3) for k, v in s.items()}, "pass": ok}))
    else:
        print(f"coverage {s['coverage']:.3f}  iou {s['iou']:.3f}  fill {s['fill']:.3f}  spill {s['spill']:.3f}  "
              f"{'PASS' if ok else 'FAIL'} (needs iou>=0.70 fill>=0.80 spill<=0.20 coverage>=0.03)")
    if not ok:
        sys.exit(1)


# ---------------------------------------------------------------- CLI
def _design_part(text, judging):
    """hair="short, silver" -> ("hair", words); when judging, eyes=drift:yellow -> ("eyes", (result, reason))."""
    name, eq, value = text.partition("=")
    if not (eq and name.strip() and value.strip()):
        sys.exit(f"--part wants NAME={'same|drift:WHY|hidden:WHY|unsure:WHY' if judging else 'WORDS'}, got '{text}'")
    if not judging:
        return name.strip(), value
    result, _, why = value.partition(":")
    return name.strip(), (result.strip(), why)


def _design_box(text):
    """new=100,50,400,900 -> ("new", (100, 50, 400, 900))."""
    name, _, value = text.partition("=")
    try:
        box = tuple(int(v) for v in value.split(","))
    except ValueError:
        box = ()
    if len(box) != 4 or min(box[2:]) < 1:
        sys.exit(f"--box wants new=X,Y,WIDTH,HEIGHT in pixels (or 1=... for the first approved picture), got '{text}'")
    return name.strip().lower(), box


def cmd_design(a):
    """The design check (lart_art.design): lock, side-by-side sheet, recorded answers, verdict."""
    from lart_art import design
    given = [_design_part(p, a.action == "judge") for p in a.part or []]
    parts = dict(given)
    if len(parts) != len(given):
        sys.exit("each --part may be given only once")
    try:
        if a.action == "new":
            d = design.new(a.dir, a.master or [], parts, a.said)
            print(f"design locked in {a.dir}: {len(d['masters'])} master(s), parts: {', '.join(d['parts'])}")
            return
        if a.action == "sheet":
            if not a.out:
                sys.exit("design sheet needs --out FOLDER")
            boxes = dict(_design_box(b) for b in a.box or [])
            if "new" in boxes and len(a.pictures) > 1:
                sys.exit("--box new=... fits one picture: make the sheets one picture at a time")
            for n, p in enumerate(a.pictures, 1):  # numbered: two folders may hold the same file name
                stem = os.path.splitext(os.path.basename(p))[0]
                paths, missed = design.sheet(a.dir, p, os.path.join(a.out, f"{n:02d}-{stem}-check.jpg"), boxes=boxes)
                for path in paths:
                    print("output", path)
                if missed:
                    print(f"WARNING: could not find the figure in {', '.join(missed)}, so the close-ups there show the middle "
                          "of the whole picture. Say where the figure or the face is: --box "
                          f"{missed[-1]}=X,Y,WIDTH,HEIGHT", file=sys.stderr)
            if not a.pictures:
                sys.exit("no pictures given")
            return
        if a.action == "judge":
            if len(a.pictures) != 1:
                sys.exit("design judge takes one picture at a time: look at it, then answer for each part")
            design.judge(a.dir, a.pictures[0], parts)
        res = design.check(a.dir, a.pictures)
    except (design.DesignError, OSError) as e:
        sys.exit(str(e))
    if a.json:
        print(json.dumps(res, indent=1, ensure_ascii=False))
    else:
        for x in res["pictures"]:
            print(f"{x['result']:<11} {x['file']}")
            for name, v in x["parts"].items():
                if v["result"] != "same":
                    print(f"  {name}: {v['result']}: {v['reason']}")
    if not res["ok"]:
        sys.exit(1)


def _utf8_streams():
    """Piped stdout/stderr default to the ANSI code page (cp1252), and comfy.ps1's `python -I` ignores
    PYTHONIOENCODING: printing a CJK path would raise UnicodeEncodeError. Write UTF-8 instead."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)  # a replaced stream (tests, embedding) may lack it
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="backslashreplace")
            except (ValueError, OSError):  # a closed or detached stream: leave it alone
                pass


# Stands in for a default that comes from the profile, which main() loads only after parsing,
# so --help works on a PC that is not set up yet.
_FROM_PROFILE = object()


def main(argv=None):
    _utf8_streams()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("status").set_defaults(fn=cmd_status)
    sp.add_parser("start").set_defaults(fn=cmd_start)
    sp.add_parser("free", help="unload models from GPU memory").set_defaults(fn=cmd_free)
    p = sp.add_parser("clean", help="list the copies this skill left in ComfyUI's input and output folders (--yes deletes)")
    p.add_argument("--days", type=float, default=7, help="only files older than this many days (default 7, at least 1)")
    p.add_argument("--list", action="store_true", help="name every file, not just the totals")
    p.add_argument("--yes", action="store_true", help="delete them (only after the user saw the list and agreed)")
    p.set_defaults(fn=cmd_clean)

    p = sp.add_parser("verify", help="check the installed model files' SHA-256 (slow, changes nothing)")
    p.add_argument("--groups", help="comma list of catalogue groups (default: every group)")
    p.set_defaults(fn=cmd_verify)
    p = sp.add_parser("stop", help="stop ComfyUI (refuses while jobs are running or queued)")
    p.add_argument("--force", action="store_true", help="stop even with jobs running or queued (they are lost)")
    p.set_defaults(fn=cmd_stop)

    def _guard_args(p):
        p.add_argument("--guard", action="store_true",
                       help="check the result against the project's artguard.json before it replaces --out; a fail "
                            "keeps --out as it was, leaves <out>.rejected beside it and exits 1")
        p.add_argument("--accept", default=None, metavar="WHY",
                       help="with --guard: ship despite failed checks, recording WHY in the map")

    def _lora_args(p):
        p.add_argument("--lora", action="append", metavar="NAME[:STRENGTH]",
                       help="use a registered LoRA (see: lora list), repeatable; STRENGTH defaults to the LoRA's own. "
                            "Its trigger words are put in front of the prompt")
        p.add_argument("--no-trigger", action="store_true", help="with --lora: leave the trigger words out of the prompt")
        p.add_argument("--commercial", action="store_true",
                       help="the result is for commercial use, so a checkpoint or LoRA whose commercial_output is not "
                            "yes is refused (exit 5) before anything is submitted. Default: non-commercial")

    def common(p, img=False):
        p.add_argument("--out", default=_FROM_PROFILE, help="folder to copy results into (default: the stack's outputs folder)")
        p.add_argument("--name", default="", help="filename prefix for the copied results")
        p.add_argument("--seed", type=int, default=int(time.time()) % 10**9)
        if img:
            p.add_argument("--prompt", required=True, help="Danbooru-style tags, e.g. '1girl, solo, silver hair, ...'")
            p.add_argument("--negative", default=None)
            p.add_argument("--raw", action="store_true", help="don't prepend the NoobAI quality tags")
            p.add_argument("--steps", type=int, default=None, help="default: the model's sampling in the catalogue (noobai 28)")
            p.add_argument("--cfg", type=float, default=None, help="default: the model's sampling in the catalogue (noobai 5.5)")
            p.add_argument("--model", default="noobai", help="catalogue checkpoint id (default noobai; e.g. sdxl_base)")
            p.add_argument("--control", action="append", metavar="MODEL=IMAGE[:STRENGTH[:END[:TYPE]]]",
                           help="ControlNet guide, repeatable (cn_depth=depth.png:0.6:0.6; cn_union takes a TYPE such as openpose)")
            p.add_argument("--mask", default=None, help="img2img only: repaint where this image is white/red")
            p.add_argument("--hires", type=float, default=0.0, help="second pass: upscale by SCALE (e.g. 1.5), then refine")
            p.add_argument("--hires-denoise", type=float, default=0.4)
            p.add_argument("--count", type=int, default=1, help="variations (seed, seed+1, ...)")
            _lora_args(p)

    p = sp.add_parser("txt2img"); common(p, True)
    p.add_argument("--size", default="832x1216", help="WxH; SDXL likes ~1 MP: 832x1216, 1216x832, 1024x1024")
    p.set_defaults(fn=cmd_txt2img)

    p = sp.add_parser("img2img"); common(p, True)
    p.add_argument("--image", required=True)
    p.add_argument("--denoise", type=float, default=0.5, help="0.35 subtle, 0.5 restyle keeping design, 0.65+ drifts")
    p.add_argument("--init2", default=None, help="second source image, mixed with --image by --blend")
    p.add_argument("--blend", type=float, default=0.5, help="how much of --init2 to mix in (0..1)")
    p.set_defaults(fn=cmd_img2img)

    p = sp.add_parser("animate"); common(p)
    p.add_argument("--image", required=True, help="start frame")
    p.add_argument("--prompt", required=True, help="plain-English description of the MOTION")
    p.add_argument("--negative", default=None)
    p.add_argument("--model", choices=VIDEO_MODELS, default="wan")
    p.add_argument("--loop", action="store_true", help="first frame = last frame, then polish the seam")
    p.add_argument("--end-image", default=None, help="animate from --image to this keyframe")
    p.add_argument("--frames", type=int, default=81, help="81 = 5 s at 16 fps")
    p.add_argument("--fps", type=int, default=16)
    p.add_argument("--size", default=None, help="WxH; default keeps the image aspect at ~--area pixels")
    size = p.add_mutually_exclusive_group()
    size.add_argument("--area", type=int, default=_FROM_PROFILE,
                      help="target pixels per frame; default comes from the install tier")
    size.add_argument("--large", dest="area", action="store_const", const=LARGE_VIDEO_AREA,
                      help="about twice the default size, for a finished shot: steadier detail, more memory and time")
    p.add_argument("--no-static-camera", dest="static_camera", action="store_false")
    p.add_argument("--no-polish", action="store_true")
    p.add_argument("--blend", type=int, default=8)
    p.set_defaults(fn=cmd_animate)

    p = sp.add_parser("upscale", help="upscale an image 4x (Real-ESRGAN)"); common(p)
    p.add_argument("--image", required=True)
    p.add_argument("--model", default="realesrgan_x4", help="catalogue upscale model id")
    p.set_defaults(fn=cmd_upscale)

    p = sp.add_parser("upscale-video", help="upscale and sharpen a finished clip (SeedVR2)"); common(p)
    p.add_argument("--video", required=True)
    p.add_argument("--short", type=int, default=1080, help="the result's shorter side in pixels (default 1080)")
    p.add_argument("--model", default="seedvr2_7b", help="catalogue video upscale model id")
    p.set_defaults(fn=cmd_upscale_video)

    p = sp.add_parser("edit", help="change a picture by instruction, such as 'make it night' (FLUX.2 klein)"); common(p)
    p.add_argument("--image", required=True, action="append",
                   help="the picture to edit; repeat it for reference pictures (the prompt calls them image 2, image 3)")
    p.add_argument("--prompt", required=True, help="what to change, and what to keep")
    p.add_argument("--model", default="klein_4b", help="catalogue edit model id")
    p.add_argument("--size", default=None, help="WIDTHxHEIGHT (default: the picture's shape at about 1 megapixel)")
    p.add_argument("--steps", type=int, default=4)
    p.add_argument("--count", type=int, default=1)
    p.add_argument("--commercial", action="store_true", help="refuse a restricted model or a picture made with one (exit 5)")
    p.set_defaults(fn=cmd_edit)

    p = sp.add_parser("cutout", help="remove the background (BiRefNet) -> RGBA PNG"); common(p)
    p.add_argument("--image", required=True)
    p.add_argument("--clean", action="store_true",
                   help="also write NAME_clean.png: largest blob only, clean edge colours (printed last)")
    p.set_defaults(fn=cmd_cutout)

    p = sp.add_parser("repaint", help="repaint a big plate in overlapping tiles (img2img, low denoise)")
    p.add_argument("--image", required=True)
    p.add_argument("--prompt", required=True, help="tags (or a sentence for non-anime models) for the style")
    p.add_argument("--negative", default=None)
    p.add_argument("--raw", action="store_true", help="don't prepend the NoobAI quality tags")
    p.add_argument("--model", default=None, help="catalogue checkpoint id (default: style_defaults['repaint'] in the profile, else noobai)")
    p.add_argument("--scale", type=float, default=2.0, help="upscale before repainting (default 2)")
    p.add_argument("--denoise", type=float, default=0.38, help="0.3 keeps detail, 0.45 restyles more")
    p.add_argument("--tile", type=int, default=1024)
    p.add_argument("--overlap", type=int, default=256)
    p.add_argument("--keep", action="append", metavar="x0,y0,x1,y1",
                   help="a box in SOURCE pixels taken from the source as is (lettering the model can't write); repeatable")
    p.add_argument("--keep-text", action="store_true", help="also paste back bright saturated lettering (neon signs)")
    p.add_argument("--tone", default=None, help="r,g,b the transparent parts are painted over (default 14,12,30)")
    p.add_argument("--control-tile", action="store_true",
                   help="guide every tile with the union ControlNet's tile mode (commercial-safe, fewer seams)")
    p.add_argument("--guide", action="append", metavar="MODEL[:TYPE]=IMAGE[:STRENGTH[:END]]",
                   help="a guide image the same size as --image (seg map, lines, depth); every tile gets the matching "
                        "crop as a ControlNet, scaled like the plate (segment guides are never blended); repeatable")
    p.add_argument("--steps", type=int, default=None)
    p.add_argument("--cfg", type=float, default=None)
    p.add_argument("--seed", type=int, default=int(time.time()) % 10**9)
    p.add_argument("--out", default=None, help="result PNG (default: <image>_repaint.png in the outputs folder)")
    _lora_args(p)
    _guard_args(p)
    p.set_defaults(fn=cmd_repaint)

    p = sp.add_parser("repaint-sprite", help="repaint a cut-out sprite, keeping its exact silhouette")
    p.add_argument("--image", required=True)
    p.add_argument("--prompt", required=True)
    p.add_argument("--negative", default=None)
    p.add_argument("--raw", action="store_true", help="don't prepend the NoobAI quality tags")
    p.add_argument("--model", default=None, help="catalogue checkpoint id (default: style_defaults['repaint-sprite'] in the profile, else noobai)")
    p.add_argument("--denoise", type=float, default=0.45)
    p.add_argument("--tone", default=None, help="r,g,b the sprite is painted over (default 14,12,30)")
    p.add_argument("--steps", type=int, default=None)
    p.add_argument("--cfg", type=float, default=None)
    p.add_argument("--seed", type=int, default=int(time.time()) % 10**9)
    p.add_argument("--out", default=None, help="result PNG (default: <image>_repaint.png in the outputs folder)")
    _lora_args(p)
    _guard_args(p)
    p.set_defaults(fn=cmd_repaint_sprite)

    p = sp.add_parser("layer-start", help="cut-out character -> start picture on flat green, for layer-shot (no GPU)")
    p.add_argument("--image", required=True, help="a cut-out (RGBA PNG from cutout --clean)")
    p.add_argument("--out", required=True, help="the .png to write; animate it with --large")
    p.add_argument("--size", default="1344x768", help="WIDTHxHEIGHT of the shot (default 1344x768)")
    p.add_argument("--fill", type=float, default=0.9, help="how much of the frame the figure may fill (default 0.9)")
    p.set_defaults(fn=cmd_layer_start)

    p = sp.add_parser("layer-shot", help="character clip on green over one fixed painting of the set (no GPU)")
    p.add_argument("clip", metavar="CLIP", help="the character animated alone on flat green")
    p.add_argument("--set", required=True, help="the still painting of the set; it fills the frame")
    p.add_argument("--out", required=True, help="the .mp4 to write")
    p.add_argument("--blur", type=float, default=0.0, help="soften the set by this many pixels (default 0)")
    p.add_argument("--zoom", type=float, default=1.0, help="enlarge the set, 1 to 4 (default 1)")
    p.add_argument("--at", default="0.5,0.5", metavar="X,Y",
                   help="which part of an enlarged or wider set to show: 0,0 top left, 1,1 bottom right (default 0.5,0.5)")
    p.add_argument("--wrap", type=float, default=0.35, help="how much of the set's light falls on the figure's edges, 0-1 (default 0.35)")
    p.set_defaults(fn=cmd_layer_shot)

    p = sp.add_parser("clip-hold", help="keep one stiff part as in the clip's first frame (needs OpenCV, no GPU)")
    p.add_argument("clip", metavar="CLIP", help="a clip in which the figure stays almost still")
    p.add_argument("--area", required=True, metavar="CORNERS",
                   help="corners around everywhere the part strays, in pixels: \"652,462 728,410 787,520 700,616\"")
    p.add_argument("--follow", metavar="X,Y,W,H", help="box of stiff parts that carry it (default: the surroundings)")
    p.add_argument("--out", required=True, help="the .mp4 to write; a _held.png to look at goes beside it")
    p.set_defaults(fn=cmd_clip_hold)

    p = sp.add_parser("strike-cut", help="time a thrust or blow so it reads as a strike (no GPU)")
    p.add_argument("--pull", required=True, metavar="CLIP:A-B", help="the pull-back: from her stance to drawn back")
    p.add_argument("--stab", required=True, metavar="CLIP:A-B", help="from drawn back (A, also the hold) to full reach (B)")
    p.add_argument("--reach", metavar="CLIP:A-B", help="settling at full reach (default: the stab's last frame, frozen)")
    p.add_argument("--recover", metavar="CLIP:A-B", help="back to her stance (default: the stab, then the pull-back, in reverse)")
    p.add_argument("--fps", type=int, default=24, choices=range(8, 61), metavar="FPS", help="8 to 60 (default 24)")
    p.add_argument("--pull-for", type=float, default=0.33, metavar="SECONDS", help="default 0.33")
    p.add_argument("--hold-for", type=float, default=0.33, metavar="SECONDS", help="drawn back and still (default 0.33)")
    p.add_argument("--stab-for", type=float, default=0.13, metavar="SECONDS", help="default 0.13, 3 frames at 24 fps")
    p.add_argument("--reach-for", type=float, default=0.6, metavar="SECONDS", help="held at full reach (default 0.6)")
    p.add_argument("--still-camera", action="store_true", help="no push-in and shake at the hit")
    p.add_argument("--out", required=True, help="the .mp4 to write; a _strike.jpg to look at goes beside it")
    p.set_defaults(fn=cmd_strike_cut)

    p = sp.add_parser("clip-check", help="which takes kept the mouth shut and the costume the same (needs OpenCV, no GPU)")
    p.add_argument("clip", nargs="+", metavar="CLIP", help="takes of the same shot, from the same start picture")
    p.add_argument("--start", required=True, help="the picture they were animated from, at the clips' size")
    p.add_argument("--mouth", required=True, metavar="X,Y,W,H", help="box around the closed mouth, in pixels of --start")
    p.add_argument("--face", metavar="X,Y,W,H", help="box around the face (default: worked out from --mouth)")
    p.add_argument("--eye", action="append", default=[], metavar="X,Y,W,H", help="box around one eye; repeat for the other")
    p.add_argument("--part", action="append", default=[], metavar="NAME=X,Y,W,H",
                   help="a part that must not change, such as star=507,330,108,111; repeat for more")
    p.add_argument("--json", action="store_true", help="print every frame's numbers as JSON")
    p.set_defaults(fn=cmd_clip_check)

    p = sp.add_parser("cut-cycle", help="walk clip over flat green -> sprite strip (STRIP.png + STRIP.map.json)")
    p.add_argument("clip", metavar="CLIP_OR_DIR", help="the clip, or a folder of frames")
    p.add_argument("--out", required=True, help="strip file, such as walk_strip.png (a STRIP.map.json goes beside it)")
    p.add_argument("--cells", type=int, default=16)
    p.add_argument("--height", type=int, default=760, help="cell height in px (the tallest figure fills it)")
    p.add_argument("--min-cycle", type=int, default=20, help="frames; a shorter period is one step, doubled")
    p.add_argument("--skip", type=int, default=6, help="frames to skip at the start (the still pose)")
    p.add_argument("--stand-clip", default=None, help="a 'stops and stands still' clip: its last frame becomes one extra cell")
    _guard_args(p)
    p.set_defaults(fn=cmd_cut_cycle)

    p = sp.add_parser("loop-repick", help="re-cut a walk clip for the smoothest loop (needs OpenCV)")
    p.add_argument("clip", metavar="CLIP_OR_DIR", help="the clip, or a folder of frames")
    p.add_argument("--like", required=True, help="the strip whose cell size, figure height and baseline to keep")
    p.add_argument("--out", required=True, help="new strip file (a STRIP.map.json goes beside it)")
    p.add_argument("--cells", type=int, default=16)
    p.add_argument("--periods", default="14:40", help="cycle lengths to try, in clip frames, LO:HI")
    _guard_args(p)
    p.set_defaults(fn=cmd_loop_repick)

    p = sp.add_parser("pixelate", help="snap an image or clip onto a true pixel grid with one locked palette (no GPU)")
    p.add_argument("input", metavar="IMAGE_OR_CLIP_OR_DIR", help="one image, a clip, or a folder of frames")
    p.add_argument("--out", required=True, help="one image: the .png to write (a .pixel.json goes beside it); "
                                                "a clip or folder: the folder for f000.png..., frames.json and sheet.png")
    p.add_argument("--cell", type=float, default=None, help="source pixels per art pixel, such as 8 or 8.54 (default: detect)")
    p.add_argument("--grid", default=None, help="WxH art pixels for the whole picture, such as 64x64 (instead of --cell)")
    p.add_argument("--grid-from", default=None, metavar="REFERENCE",
                   help="take the grid from an earlier run (its frames.json or NAME.pixel.json, or the folder), so every "
                        "clip of one figure lands on the same grid; or from a small image: one art pixel per pixel of it")
    p.add_argument("--strict", action="store_true",
                   help="stop (exit 1, nothing written) when the grid is in doubt, instead of warning")
    p.add_argument("--show-grid", action="store_true",
                   help="also write the source with the grid drawn over it (NAME.grid.png, or grid.png in the folder); "
                        "it is written anyway when the grid is in doubt")
    p.add_argument("--palette", default=None, help="palette to snap to: .hex or .txt (one RRGGBB per line), .gpl, an image, "
                                                    "or an earlier run's frames.json / NAME.pixel.json")
    p.add_argument("--colors", type=int, default=16, help="colours to pick when no --palette is given (default 16)")
    p.add_argument("--key", choices=("auto", "green", "alpha", "none"), default="auto",
                   help="cut the figure out: green = flat green screen, alpha = the input's own transparency, "
                        "none = keep the whole picture (auto: alpha when the input has transparency, else none)")
    p.add_argument("--outline", default=None, help="repaint the figure's edge cells: auto (darkest palette colour) or RRGGBB")
    p.add_argument("--min-piece", type=int, default=4, help="drop stray pieces of fewer art pixels (cut-out figures only)")
    p.add_argument("--tidy", action="store_true", help="also remove one-pixel whiskers sticking out of the figure")
    p.add_argument("--scale", type=int, default=1, help="enlarge the result by a whole number (default 1: one art pixel = one pixel)")
    p.set_defaults(fn=cmd_pixelate)

    p = sp.add_parser("pixel-export", help="pixel-art frames -> MP4, GIF, still and sheet, enlarged by whole numbers (no GPU)")
    p.add_argument("input", metavar="FRAMES_DIR", help="folder of frames at native size: one art pixel = one pixel "
                                                       "(what pixelate writes, or frames drawn in code)")
    p.add_argument("--out", required=True, help="folder for the exported files")
    p.add_argument("--name", default=None, help="start of every file name (default: the frames folder's name)")
    p.add_argument("--fps", type=float, default=15, help="art frames a second (default 15)")
    p.add_argument("--scale", type=int, default=None, help="screen pixels per art pixel, a whole number "
                                                           "(default: the largest that fits full HD, 1920x1080 or 1080x1920)")
    p.add_argument("--size", default=None, help="WxH canvas, such as 1080x1080: the largest whole scale that fits, "
                                                "centred, with --bg around it (instead of --scale)")
    p.add_argument("--bg", default=None, help="RRGGBB behind transparent frames and around a centred picture")
    p.add_argument("--hold", type=int, default=0, help="video frames per art frame (default: enough to reach 24 fps, "
                                                       "so 15 fps art becomes a 30 fps video)")
    p.add_argument("--crf", type=int, default=10, help="H.264 quality, lower is better and larger (default 10)")
    p.add_argument("--gif-scale", type=int, default=None, help="pixels per art pixel in the GIF (default: about 0.75 megapixel)")
    p.add_argument("--gif-colors", type=int, default=256, help="most colours in the GIF's one shared palette (default 256)")
    p.add_argument("--still", type=int, default=-1, help="frame number for the still picture (default -1, the last)")
    p.add_argument("--no-mp4", action="store_true", help="skip the MP4")
    p.add_argument("--no-gif", action="store_true", help="skip the GIF")
    p.set_defaults(fn=cmd_pixel_export)

    p = sp.add_parser("image3d", help="image -> GLB mesh (TRELLIS.2; cuts out first unless the image has alpha)")
    common(p)
    p.add_argument("--image", required=True)
    p.set_defaults(fn=cmd_image3d)

    p = sp.add_parser("run"); common(p)
    p.add_argument("workflow", help="API-format JSON path, or a file name in the skill's assets\\workflows")
    p.add_argument("--set", action="append", help="NODE.INPUT=VALUE (JSON or bare string)")
    p.add_argument("--upload", action="append", help="NODE.INPUT=local-image-path (staged into ComfyUI input)")
    p.set_defaults(fn=cmd_run)

    p = sp.add_parser("repeat", help="render a saved picture again from its own record and check that every pixel matches")
    p.add_argument("image", metavar="PICTURE.png", help="a picture ComfyUI saved")
    p.add_argument("--source", action="append", metavar="FILE",
                   help="a source or guide picture it was made from, when ComfyUI's copy is gone; repeatable, same file name")
    p.add_argument("--out", default=_FROM_PROFILE, help="folder for the new render (default: the stack's outputs folder)")
    p.add_argument("--name", default="", help="filename prefix for the new render (default: repeat)")
    p.set_defaults(fn=cmd_repeat)

    p = sp.add_parser("polish-loop")
    p.add_argument("video"); p.add_argument("--out", help="file or folder")
    p.add_argument("--blend", type=int, default=8)
    p.add_argument("--fps", type=int, default=16)
    p.set_defaults(fn=cmd_polish)

    p = sp.add_parser("inspect")
    p.add_argument("video"); p.add_argument("--out", help="file or folder")
    p.add_argument("--frames", type=int, default=4, help="4 = 2x2 grid of large tiles")
    p.add_argument("--tile", type=int, default=640)
    p.add_argument("--row", action="store_true", help="one row instead of a 2x2 grid")
    p.add_argument("--dump", action="store_true", help="save the frames as full-size PNGs instead of a strip")
    p.set_defaults(fn=cmd_inspect)

    p = sp.add_parser("sheet")
    p.add_argument("images", nargs="+", help="files or globs"); p.add_argument("--out", required=True)
    p.add_argument("--cols", type=int, default=4); p.add_argument("--tile", type=int, default=360)
    p.set_defaults(fn=cmd_sheet)

    p = sp.add_parser("batch", help="many images from a jobs file; licences checked first, shared manifest")
    p.add_argument("jobs", metavar="JOBS.json", help="JSON list of jobs: id, prompt, size, optional model/use/seed/pose/controls/init/mask/hires")
    p.add_argument("--out", required=True, help="folder: results go to OUT/<batch>/<id>.png")
    p.add_argument("--manifest", required=True, help="manifest file (JSON); merged into, never overwritten")
    p.add_argument("--only", default=None, metavar="CODES", help="comma-separated job codes to run")
    p.add_argument("--resume", action="store_true", help="skip ids already done whose file exists")
    p.add_argument("--front", action="store_true", help="queue ahead of other jobs")
    p.set_defaults(fn=cmd_batch)

    p = sp.add_parser("review", help="standalone HTML review page for a batch manifest")
    p.add_argument("--manifest", required=True)
    p.add_argument("--selection", required=True, help='JSON {"intro", "shown": {id: note}, "rejected": {id: reason}, "groups": [[title, [codes], intro]]}')
    p.add_argument("--out", required=True, help="the HTML file (thumbnails go in OUT_files/)")
    p.set_defaults(fn=cmd_review)

    p = sp.add_parser("make-pose-sheet", help="front / 3-4 / side / back OpenPose skeleton sheet")
    p.add_argument("--out", required=True, help="PNG file")
    p.add_argument("--size", default="1536x768", help="WxH of the whole sheet (default 1536x768)")
    p.add_argument("--build", default="neutral", choices=("female", "male", "neutral"))
    p.set_defaults(fn=cmd_make_pose_sheet)

    p = sp.add_parser("render-guides", help="depth, normal, line, clay and mask guides of a 3D model (needs Blender)")
    p.add_argument("model", help="a .glb, .gltf, .blend or .obj file (never an STL miniature)")
    p.add_argument("--out", required=True, help="folder for the images and guides.json")
    p.add_argument("--views", default="side,front,rear,top,threequarter", help="comma-separated (default: all five)")
    p.add_argument("--size", default="1216x832", help="WxH in multiples of 16; the painting gets the same size")
    p.add_argument("--object", action="append", metavar="NAME",
                   help="render only this object and its children, repeatable (default: everything visible)")
    p.add_argument("--rotate", default="0,0,0", metavar="X,Y,Z",
                   help="turn the model by these degrees first, so its front points along +X and Z is up")
    p.set_defaults(fn=cmd_render_guides)

    p = sp.add_parser("render-shots", help="anime-lit shots with camera moves from 3D models (needs Blender 5.0+)")
    p.add_argument("shots", help="the shot file (references/cinematic.md)")
    p.add_argument("--out", required=True, help="folder for the videos and scenes.json")
    p.add_argument("--still", action="store_true", help="only the start, middle and end of each shot, and sheet.jpg")
    p.add_argument("--only", action="append", metavar="NAME", help="render only this shot, repeatable")
    p.add_argument("--size", help="WxH instead of the shot file's size")
    p.add_argument("--samples", type=int, default=32, help="samples a pixel (default 32; 8 for a fast draft)")
    p.add_argument("--max-minutes", type=float, default=60, help="stop a shot that would go past this (default 60)")
    p.add_argument("--save-blend", action="store_true", help="also save each shot as a .blend to open in Blender")
    p.add_argument("--commercial", action="store_true", help="refuse a VRM whose licence rules out commercial use")
    p.set_defaults(fn=cmd_render_shots)

    p = sp.add_parser("build-model", help="run a modelling script in Blender and save its models as GLB files")
    p.add_argument("script", help="a Python script for Blender (references/film-loop.md)")
    p.add_argument("--out", required=True, help="folder for the GLB files")
    p.add_argument("--max-minutes", type=float, default=10, help="stop the script after this long (default 10)")
    p.set_defaults(fn=cmd_build_model)

    p = sp.add_parser("retarget", help="put another skeleton's animations on a VRM character")
    p.add_argument("moves", help="a GLB, VRM or VRMA file with the animations")
    p.add_argument("character", nargs="?", help="the character, a VRM file; it is not changed")
    p.add_argument("--out", help="the new VRM file")
    p.add_argument("--clip", action="append", help="only this animation, repeatable (default: all)")
    p.add_argument("--hands", choices=("fist", "relaxed", "open"), default="relaxed", help="the fingers, when the animations have none")
    p.add_argument("--list", action="store_true", help="only list the animations")
    p.set_defaults(fn=cmd_retarget)

    p = sp.add_parser("act", help="make a VRM character act: swinging hair, blinks, looks, expressions, speech")
    p.add_argument("character", help="a VRM file; it is not changed")
    p.add_argument("plan", nargs="?", help="the acting file (references/acting.md)")
    p.add_argument("--out", help="the new VRM file")
    p.add_argument("--list", action="store_true", help="only say what this character can do")
    p.set_defaults(fn=cmd_act)

    p = sp.add_parser("fight", help="two characters trade blows, one animation for each shot")
    p.add_argument("fight", help="the fight file (references/fight.md)")
    p.add_argument("--out", required=True, help="folder for the two characters' new files")
    p.set_defaults(fn=cmd_fight)

    p = sp.add_parser("film", help="the loop from one prompt to a finished 3D film (references/film-loop.md)")
    act = p.add_subparsers(dest="action", required=True)
    q = act.add_parser("new", help="start a film: the prompt, what it must show, and the limits")
    q.add_argument("dir")
    q.add_argument("--prompt", required=True, help="the user's own words")
    q.add_argument("--must", action="append", required=True, help="something it must show, answerable by yes or no. Repeatable")
    q.add_argument("--rounds", type=int, help="most rounds (default 10)")
    q.add_argument("--minutes", type=float, help="most minutes of rendering (default 90)")
    q.add_argument("--disk-gb", type=float, help="most disk space of the film's folder (default 5)")
    q.add_argument("--samples", type=int, default=32, help="samples a pixel for the whole film (default 32)")
    q.add_argument("--commercial", action="store_true", help="the film will be sold or used for business")
    q = act.add_parser("round", help="render what changed, measure it, and write the sheet and the questions")
    q.add_argument("dir")
    q.add_argument("--video", action="store_true", help="whole videos of the shots whose stills passed")
    q.add_argument("--note", default="", help="what changed since the last round")
    q = act.add_parser("judge", help="check and record the answers for the last round")
    q.add_argument("dir")
    q.add_argument("--verdict", help="the filled-in file (default: the round's own verdict.json)")
    q = act.add_parser("status", help="where the film stands and what comes next")
    q.add_argument("dir")
    q = act.add_parser("say", help="record what the user said about a shot; \"bad\" fails it until it changes")
    q.add_argument("dir")
    q.add_argument("--shot", required=True, help="a shot's name, or all")
    q.add_argument("--verdict", required=True, choices=("good", "bad"))
    q.add_argument("--said", required=True, help="the user's own words")
    q = act.add_parser("finish", help="join the shots; a film that misses the bar becomes a draft, with exit code 1")
    q.add_argument("dir")
    p.set_defaults(fn=cmd_film)

    p = sp.add_parser("scene", help="a scene's locked style and characters, and shots checked before they are made (references/scene.md)")
    act = p.add_subparsers(dest="action", required=True)
    q = act.add_parser("new", help="write style.md and characters.md to fill in")
    q.add_argument("dir", metavar="DIR")
    q.add_argument("--name")
    q.add_argument("--fps", type=int, default=24)
    q.add_argument("--size", default="1920x1080")
    q = act.add_parser("lock", help="record both files and every picture they name, after the user approved them")
    q.add_argument("dir", metavar="DIR")
    q.add_argument("--said", required=True, help="the user's own words")
    q = act.add_parser("vet", help="is this request one clear action? (exit 1 and what to ask when not)")
    q.add_argument("text", metavar="TEXT")
    q = act.add_parser("beats", help="find the beats and starts in a music or effects track, as frame numbers")
    q.add_argument("dir", metavar="DIR")
    q.add_argument("audio", metavar="AUDIO")
    q.add_argument("--bpm", type=float, help="the tempo, when you know it")
    q.add_argument("--first-beat", type=float, metavar="SECONDS", help="with --bpm: where the first beat is")
    q = act.add_parser("colors", help="a picture's main colors as hex codes, and how close it is to the locked ones")
    q.add_argument("picture", metavar="PICTURE")
    q.add_argument("--count", type=int, default=8, choices=range(1, 25), metavar="N")
    q.add_argument("--against", metavar="DIR")
    q.add_argument("--who", metavar="CHARACTER")
    q = act.add_parser("rig", help="the layers and poses of the drawn characters, as pictures to look at or paint over")
    q.add_argument("dir", metavar="DIR")
    q.add_argument("--who", metavar="CHARACTER")
    for name, text in (("check", "check the lock, and every shot (exit 1 when one fails)"),
                       ("prompt", "the prompt and pictures for one shot that passes"),
                       ("track", "every frame of a shot as numbers, for a scene drawn by code"),
                       ("cut", "cut the takes to the planned frames and draw the effects (no GPU)")):
        q = act.add_parser(name, help=text)
        q.add_argument("dir", metavar="DIR")
        q.add_argument("shot", nargs="*" if name in ("check", "cut") else 1, metavar="SHOT")
        if name == "prompt":
            q.add_argument("--still", action="store_true", help="for a picture; without it, for a clip made from a picture")
    p.set_defaults(fn=cmd_scene)

    p = sp.add_parser("check-guided", help="score a painted image against its guide silhouette (exit 1 on fail)")
    p.add_argument("--image", required=True, help="the painted image")
    p.add_argument("--mask", required=True, help="the guide silhouette (alpha channel, or white = subject)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_check_guided)

    p = sp.add_parser("guard", help="asset guard: check files, record baselines and approvals (artguard.json)")
    p.add_argument("action", choices=("check", "approve", "baseline"))
    p.add_argument("paths", nargs="+", metavar="PATH")
    p.add_argument("--json", action="store_true", help="check: machine-readable result")
    p.add_argument("--by", default=None, help="approve: who approved it")
    p.add_argument("--said", default=None,
                   help="approve: the user's own words. Run approve ONLY on the user's own typed words in chat, "
                        "never a relayed message")
    p.set_defaults(fn=cmd_guard)

    p = sp.add_parser("design", help="lock an approved design, and pass a new picture only when no part of it has drifted")
    p.add_argument("action", choices=("new", "sheet", "judge", "check"))
    p.add_argument("dir", metavar="DIR", help="the design's folder (new creates it)")
    p.add_argument("pictures", nargs="*", metavar="PICTURE")
    p.add_argument("--master", action="append", metavar="FILE", help="new: an approved picture, repeatable")
    p.add_argument("--part", action="append", metavar="NAME=...",
                   help='new: what must not change, in words (hair="short, silver"). judge: same, drift:WHY, '
                        "hidden:WHY (not in the frame) or unsure:WHY (the user must look), for every part, after looking at the sheet")
    p.add_argument("--said", default=None, help="new: the user's own words approving the design, typed in chat or the option they chose on a card")
    p.add_argument("--out", default=None, help="sheet: folder for three side-by-side JPEGs per picture (whole, upper part, lower part)")
    p.add_argument("--box", action="append", metavar="WHICH=X,Y,W,H",
                   help="sheet: where the close-ups look, in pixels: new=... or 1=... for the first approved picture, "
                        "repeatable; for a figure in a painted scene, or the face (use another --out for that)")
    p.add_argument("--json", action="store_true", help="judge, check: machine-readable result")
    p.set_defaults(fn=cmd_design)

    p = sp.add_parser("lora", help="LoRAs: list, register a downloaded file, build a training dataset (new, add, expand), check it (gate, sheet, mark) prepare it (build, prune, config, approve), train it (train, stop, status) and choose its checkpoint (eval, pick)")
    p.add_argument("action", choices=("list", "register", "new", "add", "expand", "gate", "sheet", "mark", "calibrate",
                                      "build", "prune", "config", "approve", "train", "stop", "status", "eval", "pick"))
    p.add_argument("file", nargs="?", help="register: the .safetensors file; new / add / expand: the dataset NAME")
    p.add_argument("rest", nargs="*", metavar="IMAGE", help="add: the images to copy into the dataset (before any options)")
    p.add_argument("--name", help="register: the name --lora uses (letters, digits, _ and -)")
    p.add_argument("--base", help="register: catalogue checkpoint id the LoRA was trained on (an SDXL one: noobai, sdxl_base, ...); "
                                  "new: sdxl_base or noobai (default: the profile's style_defaults.lora, else sdxl_base)")
    p.add_argument("--licence", "--license", dest="licence", help="register: the licence the file is under")
    p.add_argument("--commercial", choices=("yes", "restricted", "no"),
                   help="register: whether that licence lets its output be used commercially (never above the base's own)")
    p.add_argument("--source", help="register: where the file came from (URL); add: where the images came from, "
                                    "generated-local | user-own | licensed (never publisher art, a named artist's work or Hero Forge renders)")
    p.add_argument("--kind", default=None, choices=("character", "style", "concept", "object", "outfit"),
                   help="register: character, style or concept (default style); new: character, style, object or outfit")
    p.add_argument("--trigger", action="append", help="register / new: a trigger word, repeatable for register; "
                   "new: one word, or for an outfit SUBSET=WORD once per subset")
    p.add_argument("--strength", type=float, default=None, help="register: the strength --lora uses by default (0.85); "
                   "eval: the strength the grid renders at (0.85 unless given); pick: the strength --lora uses from now on, "
                   "stored in the LoRA's lora.json (default: unchanged)")
    p.add_argument("--steps", default=None, metavar="N|auto",
                   help="config only: train N steps (100-20000) instead of the dataset's own number (about 18 epochs, "
                        "15 for a style, capped per kind); saved for `lora train`; auto clears it")
    p.add_argument("--step", help="pick: the saved step to keep (a number from the eval grid) or final")
    p.add_argument("--class", dest="class_tag", metavar="TAGS", help='new: the class words captions keep, e.g. "1girl" or "a woman"')
    p.add_argument("--from-manifest", metavar="M", help="add: take images from a batch manifest (with --ids); records their prompts")
    p.add_argument("--ids", help="add: comma-separated manifest ids for --from-manifest")
    p.add_argument("--crop-figures", action="store_true", help="add: cut each figure or head off a plain-background sheet")
    p.add_argument("--subset", help="add: an outfit's subset the images belong to; eval: limit an outfit's grid to "
                    "these subsets or triggers (comma-separated)")
    p.add_argument("--zoom", type=int, default=0, metavar="N", help="expand: N zoom crops (face, head-and-shoulders, three-quarter), no GPU")
    p.add_argument("--lighting", type=int, default=0, metavar="N", help="expand: N img2img lighting variants (see --lighting-mode)")
    p.add_argument("--lighting-mode", choices=("structured", "subtle"), default="structured",
                   help="expand --lighting: structured (default, provisional) = denoise 0.55 under a canny structure "
                        "control from the pick; subtle = the old denoise 0.35, no control")
    p.add_argument("--poses", type=int, default=0, metavar="N", help="expand: N pose variants (sheet mode: N 4-view sheets, 4 candidates each; each mode: needs --pose-sheet)")
    p.add_argument("--pose-mode", choices=("sheet", "each"), default="sheet",
                   help="expand --poses: sheet (default) = one 4-view sheet drawn from the pick (img2img at 0.85), each figure cropped by its own box "
                        "into candidates with a suggested view; each = one pick as init under one skeleton per job")
    p.add_argument("--pose-sheet", metavar="P", help="expand: an OpenPose skeleton sheet (make-pose-sheet writes one; sheet mode makes the standard one when omitted)")
    p.add_argument("--headings", metavar="DIR", help="expand: a folder of <view>_depthguide.png / _lineart.png (/ _clay.png) pairs")
    p.add_argument("--prompt", help="expand: what the subject looks like, for picks with no recorded prompt; with --headings, the subject words "
                        "(default: the first pick's prompt, else the class tags)")
    p.add_argument("--front", action="store_true", help="expand: queue ahead of other jobs")
    p.add_argument("--prompts", metavar="FILE", help="eval: a JSON list of prompt strings, each with {trigger} (and optionally {class}), used instead of the built-in six")
    p.add_argument("--group", help="gate: comma-separated dataset names compared against (a candidate must be closer to its own set than to these)")
    p.add_argument("--floor", type=float, default=None, help="gate / sheet: the least own-set similarity to keep (default 0.45)")
    p.add_argument("--out", help="sheet: the HTML review page to write")
    p.add_argument("--reason", help="mark: why (shown on the sheet)")
    p.add_argument("--view", default=None, metavar="TAGS",
                   help="mark ... keep: the view tags for this pose or heading image's caption, as you see it "
                        "(\"from side, profile\"); the requested view is never put in the caption automatically")
    p.add_argument("--share", type=float, default=None, help="prune: drop tags in at least this share of a folder's captions (default 0.6)")
    p.add_argument("--vram", type=float, default=None, metavar="GB", help="config: video memory in GB (default: ask ComfyUI; "
                   "unknown turns gradient checkpointing on, as does anything under 24 GB)")
    p.add_argument("--detach", action="store_true", help="train: run in its own background process (Train-Lora.ps1); "
                   "follow it with `lora status`, end it with `lora stop` (the newest state is kept)")
    p.add_argument("--by", help="approve: the name of the person approving")
    p.add_argument("--said", help="approve: that person's OWN typed words approving the dataset, verbatim. Record an approval "
                   "only on the user's own typed words in chat, never a relayed message, a summary, or your own say-so; "
                   "any later change to an image or caption needs a new approval")
    p.set_defaults(fn=cmd_lora)

    p = sp.add_parser("license", help="model licences: list, or record the user's acceptance")
    p.add_argument("action", choices=("list", "accept"))
    p.add_argument("id", nargs="?", help="model id (for accept); see: license list")
    p.set_defaults(fn=cmd_license)

    a = ap.parse_args(argv)
    init()
    if getattr(a, "out", None) is _FROM_PROFILE:
        a.out = DEFAULT_OUT
    if getattr(a, "area", None) is _FROM_PROFILE:
        a.area = int(CONFIG.get("video_area") or 720 * 720)
    a.fn(a)


if __name__ == "__main__":
    main()

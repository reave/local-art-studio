# Setup reference

This version sets up on **Windows 10/11 with an NVIDIA GPU** only. Linux and macOS are a later version.

## Contents

- The installer (`scripts\Install-Stack.ps1`)
- Folder layout
- The profile
- Upgrading from an older copy (config.json)
- Upgrading from the zip
- Moving the stack
- Moving or updating the skill folder
- Uninstalling
- Not supported by the installer
- Optional: the official ComfyUI MCP server

## The installer (`scripts\Install-Stack.ps1`)

| Option | Meaning |
|---|---|
| `-Plan` (default) | Read-only: check the PC and print what would be downloaded. Nothing is written. |
| `-Install` | Do the work. Resumable: finished files are verified by size and skipped. A new download is checked by size, and by SHA-256 when the catalogue lists one, before it is put in place. To check the files already there, run `comfy verify`. |
| `-StackDir D:\ai-art` | Install folder. Must be a local fixed drive. Default: the profile's `stack_dir` when a profile exists (so adding groups goes into the existing install; the plan says "Using the existing install at ..."), else `%USERPROFILE%\ai-art`. |
| `-Tier auto\|full\|offload\|images` | Force a tier instead of picking one from the hardware. |
| `-Groups paint,control,image3d` | Extra catalogue groups (any group in `assets\models.json`, opt-in ones included). Unknown names stop with exit code 2. |
| `-AnimeGen` | Add the optional anime video model (limits under "AnimeGen" below). |
| `-AcceptLicenses noobai,dinov3_vitl` | Catalogue ids whose licence the user accepted, typed in chat, after seeing it in the plan. Recorded with today's date on `-Install`; existing entries (including `"migrated"`) are kept. Unknown ids stop with exit code 2 before anything is checked or downloaded. Never pass an id the user didn't say yes to. |
| `-Port 8189` | ComfyUI port, if 8188 is taken. |
| `-LocalCache <folder>` | Copy files from an earlier install instead of downloading them. |
| `-NoStart` | Don't start ComfyUI or run the test image at the end. |

Run `-Install` with the **same options** as the plan the user agreed to. From a Bash tool: `powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<skill>\scripts\Install-Stack.ps1" -Plan`.

Exit codes: 0 done (or plan printed), 2 unknown group or `-AcceptLicenses` id, or `-Install` with a group this PC is below the memory limits of (`image3d`), 3 this PC can't run it (no NVIDIA driver, too little video memory or RAM, driver too old), 4 drive problem (network or removable drive, not enough free space).

### What it does
1. Checks: Windows, an NVIDIA driver (`nvidia-smi`), video memory, system RAM, the driver's CUDA version, free disk space, the Visual C++ x64 runtime (warns if missing).
2. Picks a tier, trying full, then offload, then images. A PC must meet **both** limits of a tier. One that meets a tier's video memory but not its RAM falls to the next tier down: for example 16 GB video memory with 32 GB RAM fits offload's video memory but not its 48 GB RAM, so it gets the images tier. The plan prints which limit held the PC back (for example "not 'offload' because RAM below 48 GB").

| Tier | Needs | Gets | Video speed |
|---|---|---|---|
| full | ≥ 20 GB video memory, ≥ 32 GB RAM | NoobAI-XL + Wan 2.2 I2V 14B fp8 + 4-step LoRAs - ~47 GB download, ~57 GB disk | ~1 min per 5 s clip on a high-end card |
| offload | 11-19 GB video memory, ≥ 48 GB RAM | same models; clips default to ~640x480 | several minutes per clip (weights stream from RAM) - **not yet tested on a real 12-16 GB card** |
| images | ≥ 6 GB video memory, ≥ 16 GB RAM | NoobAI-XL only - ~9 GB download, ~19 GB disk | no video |

3. Adds the `-Groups` the user asked for:

| Group | Models | Download | Commercial output |
|---|---|---|---|
| `paint` | `sdxl_base` (SDXL 1.0 base, the painterly and tabletop default) | 6.9 GB | yes |
| `control` | `cn_depth`, `cn_canny`, `cn_openpose`, `cn_union` (SDXL ControlNets) | 10.0 GB | yes |
| `upscale` | `realesrgan_x4` | 0.07 GB | yes |
| `video_upscale` | `seedvr2_7b`, `seedvr2_vae` (sharpens finished clips) | 8.7 GB | yes |
| `cutout` | `birefnet` (background removal) | 0.44 GB | yes |
| `image3d` | `trellis2`, `trellis2_shape_vae`, `trellis2_texture_vae`, plus the manual `dinov3_vitl` | 7.3 GB + 1.2 GB by hand | yes; `dinov3_vitl` restricted |
| `paint_dreamshaper` | `dreamshaper_lightning` (opt-in art model) | 6.9 GB | restricted |
| `animegen` | same as `-AnimeGen` | 57 GB | yes |

   Tabletop maps and art: `-Groups paint,control,upscale,cutout`, plus `image3d` for image-to-3D (`-Groups paint,control,upscale,cutout,image3d`). (The group was called `3d` before; PowerShell reads a bare `3d` in a comma list as the number 3.) Background removal for 3D uses BiRefNet from `cutout`.

   **The `image3d` group's memory limits** come from the `image3d` entry under `tiers` in `assets\models.json`: at least 24 GB video memory (the TRELLIS.2 authors' stated minimum) and 32 GB RAM (an estimate). On a PC below either one, the plan prints a red warning naming the limit and the PC's value (for example "Group 'image3d' needs at least 24 GB video memory; this PC has 16 GB."), and `-Install` stops with exit code 2 before downloading anything. Re-run without `image3d`.

   **AnimeGen** (`-AnimeGen`, or the `animegen` group), from the `animegen` block in `assets\models.json`: the full tier only, with at least 24 GB video memory and 64 GB RAM. On a PC that doesn't qualify the plan says so and leaves it out; the rest installs normally.
4. Prints the plan. Per download: id, size, licence, `commercial_output`, source (`huggingface.co/<repo>`), the licence summary and its link, and, for restricted ones, either "Needs the user's OK before use: -AcceptLicenses <id> on -Install, or later: comfy license accept <id>" or, when that id was passed, "Licence will be recorded as accepted on -Install", or, when the profile already records it, "Licence accepted (<date or migrated>)". Then the download size, the disk needed and the free space. Finished files are left out of the totals. On an existing install (recognised by its Python) only the missing files are listed in full; the files already there get one "Already installed, kept" line, plus the licence state of the restricted ones.
5. Picks the ComfyUI portable build for the driver: CUDA ≥ 13.0 → standard NVIDIA build; 12.6-12.9 → the cu126 build; older → asks the user to update the driver. The newest cards need a current driver anyway.
6. Downloads ComfyUI (pinned version, size + SHA-256 checked) from GitHub and unpacks it with Windows' built-in `tar`.
7. Downloads models from Hugging Face with ComfyUI's own Python (`huggingface_hub` + `hf_xet`, fast parallel chunks) into `<stack>\models\`, checking each file's exact byte size. Only `.safetensors`.
8. Writes `<stack>\ComfyUI_windows_portable\ComfyUI\extra_model_paths.yaml`, so models live outside the ComfyUI folder.
9. Writes the per-user profile (below). Keys from an earlier profile, such as accepted licences, are kept; with no profile yet but an old `config.json` in the skill folder, that file is migrated first (see "Upgrading"). The `-AcceptLicenses` ids are added to `licenses_accepted` with today's date.
10. Unless `-NoStart`: starts ComfyUI and makes a NoobAI test image in `<stack>\outputs\setup-test\`. If NoobAI's licence isn't accepted, the install still succeeds (exit code 0): the image is skipped, and the installer prints the licence line, the exact `comfy.ps1 license accept noobai` command and the test command to run if the user agrees later. It never fails because of a licence.

### Manual downloads
Some catalogue entries are marked `manual_download` and are never fetched. Today that is `dinov3_vitl`, the DINOv3 image encoder the `image3d` group needs. Meta gates the original weights behind the DINOv3 License, and this skill never bypasses a gated repo. The plan lists it under "Manual step" with its state (`present`, `present as <alias>` when the template's name for the file is there instead, or `missing`), its licence state and the exact target path. The user's options:
- Request access on Meta's repo (`facebook/dinov3-vitl16-pretrain-lvd1689m`) and follow its terms, or
- After reading the DINOv3 License, fetch ComfyUI's converted copy themselves (`Comfy-Org/TRELLIS.2`, file `clip_vision/dino_v3_vit_l.safetensors`; ComfyUI's TRELLIS.2 nodes expect this converted file).

Either way the file goes to `<stack>\models\clip_vision\dino_v3_vit_l.safetensors`. Then, on the user's own yes to the DINOv3 License, run `comfy.ps1 license accept dinov3_vitl` (or pass `-AcceptLicenses dinov3_vitl` to the install if they said yes when reading the plan). Accepting only records the user's acceptance; it doesn't fetch or place the file. Until the file is at that path, the image-to-3D workflow won't run (ComfyUI rejects the missing encoder), and the installer keeps listing it as a remaining manual step. The user does the download and any sign-in; Claude doesn't fetch gated weights for them.

### Optional Python packages (OpenCV for `loop-repick`)

The catalogue's `python_packages` list holds `opencv-python-headless` (about 48 MB), which `loop-repick` needs for optical flow. Any `-Install` adds the packages that are missing, whatever groups you pass, into ComfyUI's own Python (`pip --no-deps`). A failure disables that one feature and says which; it never aborts the install. To add it to an existing install, run the installer again with the options of the first install (the profile's existing stack is reused, so nothing already present is fetched again):

```powershell
& "<skill>\scripts\Install-Stack.ps1" -Plan                 # the plan lists "Python packages (optional ...)"
& "<skill>\scripts\Install-Stack.ps1" -Install -NoStart     # add -Groups ... and -AnimeGen as before
```

Ask the user first: it is a download. `comfy.ps1 status` ends with a "python packages" line that says whether it is `ok` or `missing`. Exit code 6 from `loop-repick` means it is missing.

### The `training` group (LoRA trainer)

`-Groups training` adds the LoRA trainer (the recipe in `references/lora.md` also uses `paint` for the `sdxl_base` model, `control` for pose and heading expansion, and the DINOv3 encoder for the identity gate): portable micromamba, kohya-ss sd-scripts at tag v0.12.3 (commit `cb70b968...`) and a separate Python 3.10 environment with the pinned PyTorch (CUDA 12.8) and training packages. It is listed under `tools` in `assets\models.json` (see the Tools table in `models.md`), takes about 7 GB, and never touches ComfyUI's Python. It needs `git` on PATH. The plan lists each tool with its source, size and licence; ask the user before `-Install`. Re-running `-Install` resumes: micromamba's SHA-256, the sd-scripts commit and the package pins are checked and finished steps are skipped.

**An existing trainer is reused.** If `<stack>\training` already holds a trainer that matches (micromamba with the pinned hash, sd-scripts at the pinned commit, an environment with every pinned package), the plan says "Training tools: already installed, nothing to download" and `-Install` only re-runs the smoke checks and rebuilds the tokenizer cache if it is wrong. A trainer that does not match (another sd-scripts commit, missing packages) is listed as missing and only the missing parts are fetched, so say so to the user before installing. A trainer built by hand somewhere else is not detected: the profile's stack folder decides where the installer and `lora train` look.

The tier is an estimate: 12 GB video memory and 32 GB RAM (`tiers.training`). The installer's behaviour is the same as for `image3d`: on a PC below it the plan prints a red warning and `-Install` refuses the group with exit code 2 before downloading anything. `lora train` checks the same numbers again at run time from live hardware (ComfyUI's `/system_stats`, or `nvidia-smi` and Windows when ComfyUI is down) and exits 3, not 2, when the PC is below the tier or its video memory cannot be read. `-Groups` adds to an existing install (`-Groups paint,control,training` keeps what is there). Below 24 GB the generated configs turn gradient checkpointing on: about 1.5 s/step, against 0.7 s/step measured on a 32 GB card.

The install builds the tokenizer cache (`training\tokenizer_cache`) from ComfyUI's own `comfy\sd1_tokenizer` and **fails** unless it loads with exactly 49,408 tokens: a cache with a handful of tokens makes every caption identical and the LoRA learns no text. `comfy.ps1 status` ends with `training: ready`, `training: not installed` or `training: broken: <first problem>` (checked: the environment's Python, `sdxl_train_network.py --help`, the vocabulary, and that torch sees CUDA with bf16).

## Folder layout

```
<stack>\                      (default %USERPROFILE%\ai-art)
  ComfyUI_windows_portable\   ComfyUI + its own Python (python_embeded) - nothing else needs installing
  models\                     checkpoints, diffusion_models, loras, text_encoders, vae, controlnet,
                              upscale_models, background_removal, clip_vision
  outputs\                    default place results are copied to
  logs\                       comfyui.log, comfyui.err.log
  downloads\                  the ComfyUI archive (safe to delete after setup)
```

## The profile

One JSON file per user, outside the skill: `~/.claude/local-art-studio/local-ai-art.json` (that is `%USERPROFILE%\.claude\local-art-studio\local-ai-art.json`). Set `LOCAL_ART_STUDIO_HOME` to use another folder. It is written as UTF-8 without a BOM, atomically; readers accept a BOM, which Windows PowerShell 5.1 adds when it saves a file. `profile.example.json` in the skill folder shows the shape.

| Key | Meaning |
|---|---|
| `stack_dir` | The install folder. |
| `python`, `comfy_dir`, `models_dir` | ComfyUI's Python, the ComfyUI folder, the models folder. Defaults are derived from `stack_dir`. |
| `port` | ComfyUI's port on 127.0.0.1. |
| `comfy_url` | Reserved for a later version (remote ComfyUI isn't built). |
| `platform` | `windows`. |
| `tier`, `video_area` | Install tier and the default video size in pixels per frame (0 = no video). |
| `comfyui_version`, `comfyui_build`, `gpu`, `installed` | What was installed, on what, and when. |
| `skill_dir` | This skill's folder. Other skills find the launcher through it (SKILL.md, "Using it from other skills"). `comfy.ps1` rewrites it to its own folder whenever it names a folder that is gone or different (a plugin update moves the skill). |
| `launch_args` | Optional extra ComfyUI flags for `start`, e.g. `["--lowvram"]`. A `--listen` here overrides the launcher's 127.0.0.1; `start` prints a warning when it would make ComfyUI reachable from the network. |
| `offline` | Optional. `start` passes `--offline` to a ComfyUI that knows it, so its web page cannot reach the internet and the paid partner nodes are not loaded. Set `false` if a custom node's page needs the internet. It also starts ComfyUI with Hugging Face libraries set to local files only and with web requests sent to a closed proxy port, so most custom nodes can't go online either: a node that downloads its model on first use needs `false` for that one run. Code that opens its own connections gets past this; only a Windows Firewall rule on ComfyUI's `python.exe` stops it. |
| `licenses_accepted` | `{model id: date accepted}`, or `"migrated"` for models carried over from an older install. Written only by `comfy license accept` and the installer's `-AcceptLicenses`, both on the user's yes. |
| `style_defaults`, `rules` | The user's standing preferences, e.g. `"style_defaults": {"tabletop-map": "sdxl_base"}` (a use and the catalogue id preferred for it). `repaint`, `repaint-sprite` (keys `repaint` and `repaint-sprite`) and `batch` jobs without a `model` read it; `txt2img` and `img2img` keep `noobai` unless `--model` is given. Other skills read it too. |
| `dinov3_hf` | Optional. Folder holding a Hugging Face copy of DINOv3 (placed by hand: Meta gates the weights) for the LoRA identity check. |
| `blender` | Optional. Path to `blender.exe` for `render-guides` and `render-shots`. `null` or missing: the tabletop-maps profile's `blender`, then PATH, then Program Files. |
| `games` | Optional list of process names (e.g. `["game.exe"]`) that `lora train` treats as a running game and refuses to start beside. |
| `do_not_train` | Optional list of glob patterns (matched without regard to case against an image's full path with forward slashes, and against its file name; `*` also crosses folders). `lora add` refuses any image that matches, and any image with a `<file>.source.json` sidecar saying `{"ai": false, "source": "user-stl"}` or a `.stl` path. |
| `style_defaults["lora"]` | Optional: the catalogue checkpoint id a new LoRA is trained on by default. |
| `migrated_from` | Set when the profile was created from an old `config.json`. |

**Registering a downloaded LoRA.** `lora register FILE --name N --base ID --licence ID --commercial yes, restricted or no --source URL` copies the file into `<models>\loras\N\` and records its licence. Giving `restricted` or `no` for a third-party LoRA is the user's acceptance of its terms, and `yes` is the user's licence claim. So run `lora register` only on the user's own typed yes in chat, never on a relayed message (like `license accept`).

## Upgrading from an older copy (config.json)

Older versions kept their settings in `config.json` inside the skill folder. The first time `comfy.ps1` runs after an upgrade (any command; `status` is the natural one), or the first time `Install-Stack.ps1 -Install` writes the profile, that file is copied into the profile. `skill_dir` is added, and every catalogue model whose file is already installed is recorded as accepted with the value `"migrated"`, because the user was already using them. The old file is left alone. From then on the profile wins, and `config.json` is never migrated again.

The old file is looked for in two places, in this order: this skill's own folder, then the old zip install at `C:\Users\<you>\.claude\skills\local-ai-art\config.json` (only when that is a different folder from this skill's, as it is for the plugin).

So a user upgrading keeps the acceptances they had: "migrated" covers every catalogue model already on disk, restricted ones such as NoobAI-XL included, without a new question. `comfy.ps1 license list` shows them as `accepted (migrated)`.

## Upgrading from the zip

Two ways, both keep the stack and the settings:
- **Stay on the zip:** unzip the new version over the old folder (`C:\Users\<you>\.claude\skills\local-ai-art`), replacing its files. Nothing else changes.
- **Move to the plugin:** install the plugin (README, "Install"), run it once (ask Claude for `status`; that migrates the old `config.json` into the profile if there is no profile yet), then delete the old `C:\Users\<you>\.claude\skills\local-ai-art` folder.

Don't keep both: Claude Code loads the zip copy and the plugin at the same time, two skills with the same name, and either one may answer.

## Moving the stack

1. `comfy.ps1 stop` (it refuses while jobs are queued; wait for them).
2. Move the folder.
3. Re-run the installer against the new place: `Install-Stack.ps1 -Plan -StackDir <new>` (everything should show as present), then `-Install -NoStart -StackDir <new>` with the same `-Groups` / `-AnimeGen`. It keeps the files, rewrites `extra_model_paths.yaml`, and updates `stack_dir`, `python`, `comfy_dir`, `models_dir` and `skill_dir` in the profile. Accepted licences stay.

By hand instead: edit those four path keys in the profile and `base_path` in `ComfyUI\extra_model_paths.yaml`.

## Moving or updating the skill folder

The skill's own launcher finds everything from its own folder and the profile, so it keeps working. Other skills use `skill_dir` from the profile. The next `comfy.ps1` command from the new folder (any command, `status` is enough) rewrites `skill_dir` to that folder when the old one is gone or different; a plugin update, which installs into a new versioned folder, is handled the same way. Editing `skill_dir` by hand also works.

## Uninstalling

`comfy.ps1 stop`, then delete the stack folder, the profile (`~/.claude/local-art-studio/local-ai-art.json`) and the skill (its folder, or the plugin). Nothing is installed system-wide: no services, no registry entries, no PATH changes.

## Not supported by the installer
- **Linux and macOS**: a later version. The scripts use the ComfyUI Windows portable build.
- **AMD or Intel GPUs**: ComfyUI has AMD and Intel builds, but this installer and its tiers are NVIDIA-only. A ComfyUI installed by hand can be tried by writing a profile whose `stack_dir`, `python`, `comfy_dir` and `models_dir` point at it. Untested.
- **No GPU**: generation on the CPU is impractically slow; not supported.

## Optional: the official ComfyUI MCP server
Comfy-Org publishes `comfy-mcp` (PyPI) for agents that prefer MCP tools. It needs its own Python ≥ 3.10 venv with `comfy-mcp` and `comfy-cli`, then `claude mcp add comfy-mcp -e COMFY_BIN=<venv>\Scripts\comfy.exe -- <venv>\Scripts\comfy-mcp.exe`, and `comfy set-default <stack>\ComfyUI_windows_portable\ComfyUI`. Known quirk with the portable build: its `launch_comfyui`/`restart_comfyui` tools start ComfyUI with the venv's Python (no torch) and fail; start ComfyUI with `comfy.ps1 start` instead. Its HTTP tools (run_workflow, upload_file, fetch_outputs, preview_media) work. Not needed for this skill. Its partner-model tools cost money; this skill's free-only rule still applies.

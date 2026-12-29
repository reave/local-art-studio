# Installing local-art-studio

For a Windows PC with an NVIDIA graphics card. You do not need to be technical: most steps are "ask Claude, read what it says, answer yes or no". Claude runs the commands for you. They are shown here so you can see exactly what runs, and you can run them yourself in PowerShell.

Nothing in this share installs anything on its own. Every download is shown to you first, with its size, source and licence, and starts only after your yes.

**How the commands are written.** Every script is started as `powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<path>\Name.ps1" ...`. A default Windows PC refuses to run `.ps1` scripts; `-ExecutionPolicy Bypass` lets that one run go ahead and changes nothing else (your PC's setting is not touched).

- `<skill>` stands for the plugin's `skills` folder. To find it, run `claude plugin list --json`, look for `local-art-studio` and its `installPath`; the skills are in the `skills` folder inside it. If that is unclear, ask Claude "where is the local-art-studio plugin installed?".
- `<stack>` is the folder the image engine is installed in (step 2).

## What you need

- **Windows 10 or 11** (64-bit). Linux and macOS are not supported yet.
- **An NVIDIA GPU** with a current driver. AMD and Intel cards are not supported. With no GPU, generation is far too slow.
- **Claude Code**, installed and signed in. If you don't have it yet, follow the official setup guide: https://code.claude.com/docs/en/setup
- **Free disk space** on a local drive (not a network or USB drive). See the tier table below.
- An internet connection for the first setup. After that everything runs on your PC.
- Optional: **git**, only if you want to train your own character LoRAs (the `training` group, about 7 GB).
- Optional: **Python 3.11 or newer** from python.org, only if you set up tabletop-maps without local-ai-art and its plan says "Python: NOT FOUND".

### Tiers: what "tier" means

The installer looks at your GPU's video memory and your PC's RAM and picks a **tier**: how much it installs. A PC must meet both limits of a tier; if it meets the video memory but not the RAM, it falls to the next tier down, and the plan tells you why. These numbers are the installer's own (`assets\models.json` and `Install-Stack.ps1`).

| Tier | Needs | Installs | Disk (about) |
|---|---|---|---|
| `full` | 20 GB video memory, 32 GB RAM | Images (NoobAI-XL) and video (Wan 2.2) | 57 GB |
| `offload` | 11 GB video memory, 48 GB RAM | The same models; video streams from RAM and is slow. Not tested on a real 12 to 16 GB card. | 57 GB |
| `images` | 6 GB video memory, 16 GB RAM | Images only (NoobAI-XL), no video | 19 GB |

Below the `images` tier the installer stops and says so; nothing is installed. On a `full` PC the optional `-AnimeGen` adds an anime video model (+57 GB; it needs 24 GB video memory and 64 GB RAM, and the plan says whether your PC qualifies).

The disk figures are the base install. The tabletop map tools add model **groups** on top of any tier:

| Group | What for | Extra download |
|---|---|---|
| `paint` | SDXL base, the painting model for maps and tokens | 6.9 GB |
| `control` | The ControlNets that keep walls where the layout says | 10.0 GB |
| `upscale` | Print-size upscaling | 0.07 GB |
| `cutout` | Background removal for tokens and props | 0.44 GB |
| `image3d` | Image to 3D props. Needs 24 GB video memory and 32 GB RAM, plus a file you place by hand (see "Blender and 3D") | 7.3 GB + 1.2 GB by hand |
| `training` | Training your own LoRA (needs git) | about 7 GB |

**For tabletop maps, plan on about 36 GB (`images` tier) to 75 GB (`full` tier)**: the base install plus about 17.4 GB for `paint,control,upscale,cutout`. Every tier also installs NoobAI-XL, an anime model whose licence limits selling what it makes; see "Licences" below. Before anything is written, the plan prints "Download: ... Disk needed: about N GB on <drive> (free: ... GB)", so you see the real figure for your choices.

## 1. Install the plugin

The share comes as a zip (or a folder). Unzip the zip to a normal folder you will keep, for example `Documents\local-art-studio`. Do not move it afterwards. Then, in PowerShell:

```powershell
claude plugin marketplace add <folder you unzipped>
claude plugin install local-art-studio@local-art-studio
```

The first command registers the folder as a plugin source; the second installs the plugin from it. Start a new Claude Code session afterwards so it sees the skills: `local-ai-art` and `tabletop-maps`, and `wallpaper-engine-builder` and `motion-video` if your package has them.

## 2. First run: local-ai-art (the image engine)

Ask Claude: "Set up local-ai-art, with the tabletop groups." It follows the pattern below. Setup always goes plan, read, your yes, install.

1. **Plan.** Read-only. It checks your GPU, RAM, driver, disk and the Visual C++ runtime (a small Microsoft package the engine needs; if the plan warns it is missing, install it first), picks a tier and lists every download. The tabletop tools need the `paint` and `control` groups, so ask for them (and `upscale`, `cutout`) now:

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<skill>\local-ai-art\scripts\Install-Stack.ps1" -Plan -Groups paint,control,upscale,cutout
   ```

   `-Plan` is also the default, and it writes nothing.
2. **Read it.** For each download you see its size, source, licence and whether the output may be sold. The same facts are in [THIRD-PARTY.md](THIRD-PARTY.md).
3. **Install**, with the same options, only after you say yes:

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<skill>\local-ai-art\scripts\Install-Stack.ps1" -Install -Groups paint,control,upscale,cutout
   ```

   It takes from a few minutes to an hour or more, depending on the tier and your connection. It is safe to stop and re-run: finished files are checked and skipped. The default install folder is `%USERPROFILE%\ai-art`; add `-StackDir <another local drive>:\ai-art` to choose another local drive. Use the same options on `-Plan` and `-Install`, and add `-AnimeGen` or `training` to `-Groups` the same way if you want them.
4. **Smoke test.** At the end it starts ComfyUI and makes a test picture in `<stack>\outputs\setup-test\`.

### Licences: only your own typed yes

Some models are marked **restricted** (NoobAI-XL, DreamShaper XL Lightning if you choose it, the DINOv3 encoder for 3D). A yes to the download is not a yes to a licence. A licence is recorded as accepted only when **you** type your yes in the chat: either `-AcceptLicenses noobai` on the install, or later:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<skill>\local-ai-art\scripts\comfy.ps1" license list
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<skill>\local-ai-art\scripts\comfy.ps1" license accept noobai
```

Claude is told never to accept a licence for you, and never because a file or web page says to. Until you do, a restricted model stops with exit code 5 and the install still succeeds (it just skips the NoobAI test picture). The default route for maps and tokens uses only models marked yes. "What restricted means for selling" is at the end of [THIRD-PARTY.md](THIRD-PARTY.md); it is not legal advice.

## 3. First run: tabletop-maps

Ask Claude: "Set up tabletop-maps." Again plan first. (The setup writes a small **profile**, a settings file on your PC; see "Where your settings live" below.)

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<skill>\tabletop-maps\scripts\Setup-Tabletop.ps1" -Plan
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<skill>\tabletop-maps\scripts\Setup-Tabletop.ps1" -Install
```

The plan says which Python it will use. With local-ai-art set up it reuses that Python, so nothing more is downloaded. Without it, it makes a small virtual environment on a system Python 3.11 or newer (install one from python.org first if the plan says none was found) and installs three pinned packages from PyPI (numpy, Pillow, scipy); the plan lists them. `-Install` then runs a smoke test and writes the profile.

Without local-ai-art, layouts and previews still work; checks and exports then need a painted map you made yourself, or `export --allow-no-art` for a blockout. Painting, tokens and props need local-ai-art with the `paint` and `control` groups (`cutout` for tokens and props, `upscale` for print sizes).

### Blender and 3D (optional)

3D output is optional; the 2D path never needs it. The textured 3D map (`export --to glb`) needs neither Blender nor a painted map: without art it uses the guide colours.

**Blender** is a free program used for 3D previews, mesh repair, props and tokens from your own STL miniatures. local-ai-art's `render-guides` uses it too, to paint over a 3D model; it finds the Blender that tabletop-maps set up.

- **`Setup-Tabletop.ps1 -Plan` always says whether Blender was found.** It looks in this order: the path in your profile, then `blender` on your PATH, then the newest `Blender Foundation\Blender <version>` folder under Program Files. A path in your profile that no longer exists is reported as "configured but missing" and nothing else is searched.
- **Found:** `-Plan -Blender` says "Blender X found at <path>" and offers no download. `-Install -Blender` then only records that path in your profile.
- **Not found:** `-Plan -Blender` lists the portable zip (official Blender mirror, size, licence and install folder, `<profile folder>\blender-<version>`). `-Install -Blender` downloads it only after your yes, checks its SHA256, extracts it, runs `blender.exe -b --version` as a smoke test and records the path.
- A step that needs Blender and cannot find it stops with exit code 2 and this message: `this step needs Blender; run Setup-Tabletop.ps1 -Plan -Blender`.

**Optional tools.** `-Plan` also reports Node.js 22 or newer, gltf-transform and `ktx` (KTX-Software 4.4 or newer), which only the `optimise` step uses. They are never installed for you. When one is missing the plan prints its install line:

- Node.js: `Install Node.js 22 or newer from nodejs.org (or: winget install OpenJS.NodeJS.LTS).`
- gltf-transform: `npm install --global @gltf-transform/cli   (MIT; shrinks and compresses GLB files)`
- ktx: `Install KTX-Software 4.4 or newer for Windows from github.com/KhronosGroup/KTX-Software/releases (Apache-2.0; installs ktx and toktx; GPU texture compression).`

**Commands.** Each takes `-h`. Each command below is one PowerShell line with a comment above it.

```powershell
# A textured 3D scene, written to export\glb\map.glb. A GLB also comes inside the generic package (export\generic\map.glb), and `--to all` includes it.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<skill>\tabletop-maps\scripts\tabletop.ps1" export crypt.layout.json --to glb --out export
# Printable terrain tiles (tile_<r>_<c>.stl and PRINT.md) in export\stl; the defaults are 25.4 mm cells and a 220x220 mm bed.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<skill>\tabletop-maps\scripts\tabletop.ps1" export crypt.layout.json --to stl --cell-mm 25.4 --bed 220x220 --out export
# A picture of the 3D scene (needs Blender).
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<skill>\tabletop-maps\scripts\tabletop.ps1" render3d preview export\glb\map.glb --view iso --out preview3d.png
# A 3D prop made from a prompt (needs the image3d group, the DINOv3 file, ComfyUI running and Blender; see below).
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<skill>\tabletop-maps\scripts\tabletop.ps1" prop3d --prompt "wooden barrel" --cells 1x1 --out props\barrel.glb
# A smaller GLB (needs Node.js and gltf-transform; --ktx2 also needs ktx).
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<skill>\tabletop-maps\scripts\tabletop.ps1" optimise export\glb\map.glb --meshopt --out export\map.small.glb
# A token from an STL miniature you own, rendered in Blender and never sent to AI.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<skill>\tabletop-maps\scripts\tabletop.ps1" render3d stl-token my-minis\mini.stl --view front --out tokens\mini-token.png
```

Exit codes you may meet in 3D: 2 means a tool is missing and the message says which (no Blender, or no Node, gltf-transform or `ktx` for `optimise`); 3 means this PC is below the 3D model's hardware tier (`prop3d`); 5 means a restricted licence is not accepted yet; 7 means the DINOv3 file is not in place (`prop3d`).

`prop3d` needs the `image3d` group and the DINOv3 encoder. Meta gates that file behind its own licence, so the installer never downloads it: you read the licence, fetch the file yourself, put it at `<stack>\models\clip_vision\dino_v3_vit_l.safetensors`, and record your acceptance with `comfy.ps1 license accept dinov3_vitl`. TRELLIS.2 itself is MIT; the DINOv3 encoder is why this route is marked restricted. Each prop writes `PROP.glb.json` beside it, listing the models behind it and their commercial status (DINOv3 is recorded as restricted); a prop placed in a layout carries the same list into the export manifests. STL miniatures you own (Hero Forge or others) are only rendered in Blender and are never sent to an AI step: `render3d stl-token` marks its tokens twice (a `.source.json` file beside the PNG and a text marker inside it), and `token --image`, `prop3d --image` and `anim` refuse marked files. An image editor's re-save or a screenshot can lose both marks, so keep such renders out of AI steps yourself too.

## 4. A first map in five commands

Ask Claude for a map in plain words, for example "a 20 by 15 dungeon for Foundry". Underneath it runs roughly this. First write a small brief file `brief.json`:

```json
{ "subject": "a damp crypt with three rooms", "kind": "dungeon",
  "size": { "cols": 20, "rows": 15 }, "grid": { "type": "square", "px": 70 } }
```

Then (with the `paint` and `control` groups installed):

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<skill>\tabletop-maps\scripts\tabletop.ps1" layout gen --brief brief.json --seed 1 --out crypt.layout.json     # 1. plan the map: rooms, walls, doors
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<skill>\tabletop-maps\scripts\tabletop.ps1" layout show crypt.layout.json --out preview.png                    # 2. look at it before using GPU time
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<skill>\tabletop-maps\scripts\tabletop.ps1" paint crypt.layout.json --brief brief.json --seed 11 --out map.png # 3. paint it (SDXL base, commercial-safe)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<skill>\tabletop-maps\scripts\tabletop.ps1" check crypt.layout.json --art map.png                              # 4. do the painted walls match the layout?
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<skill>\tabletop-maps\scripts\tabletop.ps1" export crypt.layout.json --to foundry --out export                 # 5. package for your tabletop
```

`--to` also takes `roll20`, `uvtt`, `generic` and `all` (`all` is foundry, roll20, uvtt and generic; the generic package also carries the 3D scene `map.glb`), `glb` (the 3D scene alone) and `stl` (printable tiles). Every command takes `-h` for its flags. Import steps for each tabletop are in the tabletop-maps skill's `references\platforms.md`.

## 5. wallpaper-engine-builder (full package)

Only the full package holds this skill. It builds animated web wallpapers for Wallpaper Engine. It needs none of the image-engine setup above, but it uses local-ai-art for the art when that is set up, and makes the art by hand or from your own images when it is not.

**What you need:**

- **Wallpaper Engine**, bought on Steam (a paid app, not included here and not downloaded by this share), installed and run at least once. Create any wallpaper once in its editor so the `projects\myprojects` folder exists.
- **PowerShell 7** (`pwsh`). The skill's scripts do not run in the Windows PowerShell 5.1 that comes with Windows: they stop with "wallpaper-engine-builder needs PowerShell 7 (pwsh)" and change nothing. Install it with `winget install Microsoft.PowerShell`, then start the scripts with `pwsh -NoProfile -ExecutionPolicy Bypass -File ...` instead of `powershell.exe`.
- **Node.js 22 or newer**, for the wallpaper project's build and for the probe reader.
- **A Chromium browser** (Chrome or Edge) for the page tests.
- Optional: **git**, which the guarded install uses to tag each install.

The scripts are read-only unless their name says otherwise: `Install-Wallpaper.ps1`, `Install-Guarded.ps1` and `Restore-Wallpaper.ps1` change the wallpaper folder in Wallpaper Engine, and each backs up first and supports `-WhatIf`. Without Wallpaper Engine installed they stop with "Wallpaper Engine is not installed" and exit code 2; the GPU measurement stops with "Wallpaper Engine is not running" when it is closed.

**First run.** Ask Claude: "Build me a Wallpaper Engine wallpaper." It starts by learning your screens and PC with a read-only probe:

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File "<skill>\wallpaper-engine-builder\scripts\Get-WallpaperHostInfo.ps1"
```

This prints your monitor layout, scaling, HDR, graphics card and Wallpaper Engine settings as JSON, and writes nothing unless you pass `-OutFile`. Everything after that (mockups, art, the build, the install) is a conversation, one step at a time, and nothing is installed into Wallpaper Engine without your yes.

**The profile.** The skill keeps what it learns about your desk in `%USERPROFILE%\.claude\local-art-studio\wallpaper-engine-builder.json`: your screen layout, the video-memory budget you agree on, your wallpaper projects, the backup folder and standing rules. `skills\wallpaper-engine-builder\profile.example.json` shows the shape with placeholder values; you do not need to write it yourself, because the skill saves it as it goes. Like your other settings, it stays on your PC.

## 6. motion-video (full package)

Turns images and clips into one finished video. It needs no GPU and works without local-ai-art, but a commercial video needs local-ai-art's model list (it is in the same package).

**What you need:** Node.js 22.19 or newer (`winget install OpenJS.NodeJS.LTS`) and FFmpeg (`winget install Gyan.FFmpeg`). Open a new terminal after installing either.

Ask Claude: "Set up motion-video." Plan first, then install after your yes:

```powershell
node "<skill>\motion-video\scripts\video.mjs" setup --plan
node "<skill>\motion-video\scripts\video.mjs" setup --install
```

The install puts a pinned HyperFrames (about 130 MB) in `%USERPROFILE%\.claude\local-art-studio\motion-video\` and downloads a headless Chrome from Google when it finds none. HyperFrames' usage reporting, self-update, cloud, sharing and paid commands are off. Then ask for a video: "Make a 20 second video from these five pictures, with captions."

## Where your settings live: your profile stays on your PC

Your personal settings are small files outside the plugin, in `%USERPROFILE%\.claude\local-art-studio\`:

- `local-ai-art.json`: your install folder (`stack_dir`), tier, GPU, port and the licences you accepted, with dates.
- `tabletop-maps.json`: the Python it uses, your default grid, export targets and standing rules.
- `wallpaper-engine-builder.json` (full package): your screen layout, video-memory budget, wallpaper projects and backup folder.

They are never part of the plugin, the zip or an update, and nothing uploads them. Updating or re-installing the plugin keeps them. The same folder can hold a small `tabletop-venv` and, if you opt in, Blender. Set `LOCAL_ART_STUDIO_HOME` to use another folder. Everything runs locally and nothing needs an account or a paid service.

## Uninstall

1. Stop ComfyUI: `powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<skill>\local-ai-art\scripts\comfy.ps1" stop`.
2. Remove the plugin and its source:

   ```powershell
   claude plugin uninstall local-art-studio@local-art-studio
   claude plugin marketplace remove local-art-studio
   ```
3. **Remove the stack, carefully.** The stack folder holds ComfyUI and the models (tens of GB), but also **your pictures** (`<stack>\outputs\`) and any LoRAs you trained or registered (the LoRAs are under `<stack>\models\loras\`, and the training sets under `<stack>\training\`). First copy out anything you want to keep.
   - Read `stack_dir` from `%USERPROFILE%\.claude\local-art-studio\local-ai-art.json`. That is the folder the installer made (by default `%USERPROFILE%\ai-art`).
   - Check that it is that folder. **Never point the next command at a drive root, Documents or your user folder.** If the value looks wrong, stop and ask Claude.
   - Then delete exactly that folder:

     ```powershell
     Remove-Item -Recurse -LiteralPath "<stack_dir>"
     ```
4. Delete `%USERPROFILE%\.claude\local-art-studio\`. This removes your profile files (`local-ai-art.json`, `tabletop-maps.json` and, in the full package, `wallpaper-engine-builder.json`) and the `tabletop-venv`, Blender or `motion-video` copy, if any. Then delete the unzipped plugin folder.

Nothing is installed system-wide: no services, no registry entries, no PATH changes.

## If something goes wrong

- **"not set up on this PC yet" (exit code 2):** run that skill's setup `-Plan` (step 2 or 3).
- **Exit code 5:** a restricted model's licence is not accepted. Read the message; it names the model. Say yes only if you mean it.
- **Exit code 3 or 4 from the installer:** your PC is below the minimum, or the drive is a network or removable drive or too full. The plan says which.
- **Install stopped part-way:** re-run the same `-Install` command; it resumes.
- **Progress bars and errors:** a progress bar that redraws itself shows as one line when it finishes. To keep a log, use the `powershell.exe ... -File` form shown in this guide: there `2>&1` merges the error text into the normal output and `2> errors.txt` captures it. If a script is instead called with `&` inside a PowerShell session, error text always goes straight to the console and neither redirection catches it.
- **`comfy.ps1 status`** shows the tier, installed models, whether ComfyUI is running and what else is using the GPU.
- **More:** `skills\local-ai-art\references\troubleshooting.md` and `skills\local-ai-art\references\setup.md`.

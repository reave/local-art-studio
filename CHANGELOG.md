# Changelog

All notable changes to this plugin. Versions follow [semantic versioning](https://semver.org/). The version lives in `.claude-plugin/plugin.json`. Bump it with `python tools/bump_version.py patch|minor|major`, and merging to `main` publishes a release with the built zips.

## Unreleased

**local-ai-art, new:** `act` makes a VRM character act. Hair and cloth swing with the movement and in wind, following the file's own spring bones and collision shapes. It blinks, looks around with the eyes ahead of the head, changes expression, and speaks a WAV recording. It adds this to any animation in the file, so a fight from `fight` gets moving hair, or to a standing, breathing pose. The character's own data isn't touched. No GPU, no Blender, no download. See `references/acting.md`.

`strike-cut` times a thrust or blow so that it reads as a strike: a quick pull-back, a hold, a stab of three frames and a held full reach, cut from finished clips. It writes a page of the key frames to check. No GPU. SKILL.md now also asks for pose, expression, hair, cloth and camera to be planned for any action, without being asked. See `references/animation-recipes.md`.

`scene` keeps a scene's look and characters in `style.md` and `characters.md`: colors as hex codes, line, light, curves, proportions, and every picture they use. `scene lock` records what the user approved, and a changed file or picture then stops the work until they have seen it. Each shot is a file with one action of 2 to 5 seconds, cut into wind-up, strike, impact and follow-through by frame number. `scene check` refuses vague wording, several actions at once, even speeds, slow strikes and hits off the beat. `scene beats` finds the beats in a track as frame numbers, `scene prompt` writes the words for a shot from the two files, and `scene cut` cuts the takes to the plan and draws impact frames, speed lines, smears, embers, dust and camera shake. It refuses more than three flashes in a second. `scene vet "TEXT"` says why a request would come out generic, and `animate` now prints the same as a note. No GPU, no download. See `references/scene.md`.

`scene cut` now knows what is figure and what is set. Speed lines pass behind the figures, and an impact frame shows them as solid shapes on one flat tone, thin weapons included. It compares each frame with the picture of the empty set, or uses mattes from `cutout`. Characters that are `made: drawn` get a ready-made layered rig: a `rig: sword, ponytail, cape` line gives a puppet with its own torso, limbs, weapon, hair and cape, eleven poses, feet that stay on the ground, and hair and cape that trail behind. `scene rig` writes the layers as pictures to paint over. Drawn weapons must really touch at the hit, or `scene check` fails; `"at": "meet"` works out where the attacker stands, and `"at": "hit"` puts the sparks there. It also fails dead time before or after a blow, and `"kind": "exchange"` runs several blows into each other in one drawn shot. See `references/scene.md`.

**local-ai-art, fixed:**
- Sleeves and twist bones of VRM 1.0 characters now follow the arms in `render-shots`, `retarget` and `fight`. They stayed sticking out sideways when the arms came down.
- `render-shots` no longer stops on a character whose face is animated.

**local-ai-art, changed:** SKILL.md now keeps action off the green screen in film shots. Anyone who strikes, dodges, runs, jumps or falls is animated inside the painted set, and light, contact, outlines and feet are checked before the shot is shown.

## 0.9.0 (2026-12-31)

**Not tried yet:** the 3D commands (`render-shots`, `film`, `build-model`, `retarget`, `fight`) have run with Blender 5.3 on Linux, not yet with `blender.exe` on Windows. Look at the stills before a long render. A fight looks only as good as the animations you give it: our own test, with simple punches and kicks, passed every check and still looked stiff.

**local-ai-art, new:**
- `repeat PICTURE.png` renders a saved picture again from the record inside it and compares every pixel with the original (exit 1 when they differ). It tries with the models just loaded and already in use, because the same settings come out slightly differently. It needs the source pictures too, if there were any, and doesn't cover clips or repaint results. An exact match can't be promised after a change of model file, ComfyUI, PyTorch, driver or GPU, so keep the original file.
- `design` keeps a character, costume, ship or set the same between pictures. Lock the approved picture and the parts that must not change (`design new`), look at each new picture beside every approved one, with close-ups (`design sheet`, `--box` for one detail), and record an answer for every part (`design judge`). `design check` exits 0 only when every part of every picture was judged and none drifted; a picture nobody judged is "needs-eyes", never a pass.
- `animate --large` makes clips at about twice the default pixels (1344x768 in widescreen), for finished shots.
- `upscale-video` upscales and sharpens a finished clip to 1080p or more with SeedVR2. It is optional and needs the `video_upscale` group (8.7 GB, Apache-2.0). It doesn't mend a face that drifts.
- `layer-start` and `layer-shot` make a shot in two layers: one still painting of the set, and a character animated alone on green. The set can't change during the shot. No GPU. The finished clip still records its models, so the commercial check works.
- `clip-check` compares several takes of one near-still shot with the start picture and ranks them. It rejects a take whose mouth opens or whose named parts (an emblem, a buckle) are redrawn, and asks you to look at a dark mouth, which can also be hair. Side views work too. Needs OpenCV, no GPU.
- `clip-hold` keeps one stiff part (an emblem, a buckle) as it is in the clip's first frame, when the model flutters it in every take. Needs OpenCV, no GPU.
- `render-shots` films 3D models as anime-lit shots with camera moves, using Blender 5.0 or newer. A shot file names the models (VRM, GLB or OBJ), the framing (`fit` for long or flat subjects), the move and the look; you get stills to check first, then one MP4 per shot and a `scenes.json` for motion-video. A commercial film refuses a VRM whose own licence rules that out (exit 5). See `references/cinematic.md`.
- `film` works from one prompt to a finished 3D film in rounds: stills, measured checks, Claude's verdict, only the failed shots again, then the videos and one joined MP4. Consistency is a gate that nothing else can make up for: all shots share one set of model files, each model is held against a reference row in every shot, and a round that drifts can't replace a better one. It stops at a limit on rounds, rendering time and disk, and then calls the result a draft and lists what is missing. A changed animation reopens only the shots that play it. `build-model` turns a modelling script into GLB files with an animation for each shot, and names animations that turn a part by a whole turn, which stills don't show. See `references/film-loop.md`. 3D only.
- `retarget` puts animations from another skeleton (Mixamo, Unreal, KayKit and similar names, or a VRMA file) on a VRM character. The character's own data isn't touched. Limbs copy the source's directions, feet stay planted, fists close, and a joint that jumps is reported. `fight` stages two characters: it starts each move so that the blow lands on time, stands the two apart by its reach, and fails a shot whose blow misses or goes through the body (exit 1). `render-shots` can aim the camera at several models at once. Hair and skirts don't swing yet. See `references/fight.md`.

**local-ai-art, changed:** `lora expand` describes the subject in every relight and pose. `lora add` now reads the prompt stored in a picture, and `expand` stops when a character, outfit or object has no words to go by (give them with `--prompt`). It used to ask for just "1girl", which drew a stranger.

**local-ai-art, fixed:** `run` no longer crashes after a finished job when the workflow loads a video. It tried to copy the source clip as if it were a result.

**tabletop-maps, docs:** the Foundry export has now been imported into a real Foundry 14.371 (roof, clip, doors, sight and light all worked), and the guide covers what to do after importing.

## 0.8.0 (2026-12-29)

**Changed behaviour:** `start` now keeps ComfyUI's Python side offline too, not only its web page. A custom node that downloads its model on first use fails until you set `"offline": false` in the profile and restart ComfyUI. Code that opens its own connections is still not stopped.

**local-ai-art, new:**
- **Z-Image Turbo**, an opt-in image model (`--model zimage_turbo`, install the `zimage` group): full-sentence prompts, readable lettering, its own ControlNet, and a licence that allows selling the results. SDXL and NoobAI stay the defaults.
- **`edit`** changes a picture by instruction ("make it night") with FLUX.2 klein, with up to three reference pictures. It needs the `edit` group.
- `verify` checks the model files already on disk against the catalogue's SHA-256, and changes nothing.

**local-ai-art, fixed:**
- `status` names a running game even when its path is long. `nvidia-smi` cut such names short, so they were dropped.
- A ControlNet that doesn't belong to the chosen model is refused before anything runs.
- `run` checks the licence of a LoRA named by a `<lora:...>` tag in a custom node, or without its file extension.
- `repaint`, `repaint-sprite` and `cutout --clean` record the models behind their result, so a commercial video can refuse it.
- An `upscale`, `img2img` or `animate` of a picture made with a restricted model now names that model as well. It used to look commercial-safe.

**wallpaper-engine-builder, new:** a starter project in `starter/`. It is a small working wallpaper (a night valley, a clock, windows that glow with your music) that needs only Node.js, with settings, a frame limit, tests, the `guard` and `build` commands the installer expects, and a browser preview. Put your own painting in `art/` to replace the valley.

**tabletop-maps, new:** the Foundry export includes roofs and animated layers as tiles. A roof fades when a token walks under it. Upload the export's `layers` folder with the map image. Foundry 14.371's own code accepts the file; an import into a running world is not yet tried.

## 0.7.0 (2026-12-29)

**motion-video, a new skill:** turns your images and clips into one finished video on your own PC with HyperFrames: cross-fades, slow zooms, captions, looping clips and music, rendered to MP4, WebM, MOV or GIF.
- It is in the full package only. It needs Node.js 22.19 or newer and FFmpeg, and its own setup (`setup --plan`, then `setup --install`).
- HyperFrames' cloud, sharing, sign-in and paid commands are refused, and its usage reporting is off.
- A video marked commercial refuses art made with a restricted model (exit 5) when the file still records its model, and lists the files it can't check.

**local-ai-art, new:**
- `render-guides` makes the depth, line, clay and mask guides for painting over a 3D model (`.glb`, `.gltf`, `.blend` or `.obj`), from up to five sides. It needs Blender (exit 2 without it) and doesn't use the GPU.
- It names objects that seem to float, and records each view's scale in `guides.json`.
- It refuses `.stl` files, because guides steer an AI model.
- A `blender` key in the profile sets which Blender it uses.

## 0.6.0 (2026-12-24)

**Changed behaviour:** a commercial job now refuses a restricted checkpoint, such as NoobAI-XL, as well as a restricted LoRA (exit 5), even when its licence is accepted. Tabletop `batch` jobs count as commercial by default, so add `commercial: false` to a personal one that uses NoobAI-XL.

**local-ai-art, new:**
- `clean` lists the copies this skill left in ComfyUI's input and output folders, and deletes them only with `--yes`.
- `start` passes `--offline` to a ComfyUI that knows it, so its web page can't reach the internet. Set `"offline": false` in the profile to turn that off.
- `--commercial` works without `--lora`.

**local-ai-art, fixed:**
- `run` checks the licences of models and LoRAs in custom nodes too. An unregistered LoRA in a custom loader used to pass.
- A new model download is checked against its SHA-256 before it is put in place, and every downloadable model now has one.
- A job that ComfyUI lost (a restart, a cleared queue) ends with a message instead of waiting forever.
- `batch` stops when ComfyUI goes away and points to `--resume`.

**All skills:** long reference files start with a contents list, and `tests/evals` checks that Claude picks the right skill and command.

## 0.5.0 (2026-12-05)

The first public release.

**local-ai-art:** ComfyUI image, video, 3D and pixel-art engine with hardware tiers, licence gates, batch runs, and LoRA training with a non-gating design score, a pose sheet drawn from the pick, and measured lighting captions.

**tabletop-maps:** square and hex battle maps.
- Layouts take a room count from the brief.
- Painting uses a negative prompt, walls drawn into the plate, colour mode on levels with interior walls, a whole-map first pass for big maps, and roofs painted as roofs.
- A wall check judges real paint, or says when it can't.
- Exports for Foundry VTT, Roll20, Universal VTT, a generic package, GLB scenes and printable STL tiles.
- 3D props reach their face budget through a guarded voxel remesh.

**wallpaper-engine-builder:** builds, tests and installs Wallpaper Engine web wallpapers, with clear messages when PowerShell 7 or Wallpaper Engine is missing.

**Share tooling:**
- `friend` and `full` packages;
- claude.ai skill zips;
- a leak scan against a personal deny-list;
- a clean-profile install check.

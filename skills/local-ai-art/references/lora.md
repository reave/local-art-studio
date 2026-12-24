# LoRAs: keeping a character, style or object consistent

A LoRA is a small add-on file that teaches a base model one subject: a character, an outfit, an object or a house style. Training one on this PC is free, takes about half an hour of GPU time per LoRA, and then `--lora NAME` keeps that subject on-model in every later image. This page is the whole recipe: when to train, how to build the training set, the settings, the checks before and after, and the licence rules. Numbers marked "from earlier use" (set sizes, the expansion mix, the gate test, time per LoRA) come from past runs by people using this recipe, not from anything this tool measures; the defaults in the tables (settings, floors, caps) are what the code does. Every command takes `-h`; `<comfy>` is the launcher and `<stack>` is the stack folder from the profile (`stack_dir`). The examples use a made-up character called "hero" with the trigger word `zk_hero`.

## Contents

- When to use a LoRA
- Kinds, and what not to train
- The order of work
- Check the set-up first
- Common mistakes
- Before training
- Settings
- Time
- Running training
- Eval, pick and use
- Licences
- Incidents, as rules
- Where things are

## When to use a LoRA

Try the cheap tools first. A LoRA is for the case where those did not hold the subject.

| Need | Use | Why |
|---|---|---|
| The same pose, layout or silhouette | `--control` guides (ControlNet), see `references/guided-3d.md` | A guide fixes shape, not identity. |
| A few variations of one existing picture | `img2img` at denoise 0.35-0.5, or a fixed `--seed` | Keeps what is already there. Nothing is learned. |
| One image restyled | `repaint` / `img2img`, `references/repaint-recipes.md` | Works on that image only. |
| The same character, outfit, object or look in many new images, poses and scenes | **a LoRA** | The only tool that carries identity to compositions the model has not seen. |
| A subject that appears once | none | A single image is better kept as a plate. A LoRA of one picture memorises it. |

Rules of thumb: if a seed plus a guide gives a result the user is happy with, stop there. Train when the user will need the subject again and again (a cast of characters, a recurring prop, a series with one look), or when drift between images is the actual complaint.

## Kinds, and what not to train

| Kind | Teaches | Trigger | Notes |
|---|---|---|---|
| `character` | One person or creature: face, hair, build, signature outfit. | one word per dataset, e.g. `zk_hero` | Needs `--class "1girl"` (or "a woman", "a man", "a robot") so captions keep the class word. |
| `outfit` | Clothing worn by different people. | one word per subset (`--trigger SUBSET=WORD`, once per subset) | Each image belongs to a subset (`--subset`); a faction with four uniforms is one dataset with four subsets. |
| `object` | A prop, vehicle or building seen from many angles. | one word | Add headings (views around the object) with `lora expand --headings`. |
| `style` | A house look: brushwork, palette, line, lighting. | one word | Mix many different subjects in the one look; a style trained on a single subject learns the subject. |

**Worked example: an outfit (a faction with two uniforms).**
1. `lora new guards --kind outfit --trigger coat=zk_coat --trigger armor=zk_armor --class "1girl"`. One `--trigger SUBSET=WORD` per subset; the subset names (`coat`, `armor`) are what `add --subset` must match, and the words (`zk_coat`, `zk_armor`) are what you type in prompts. `--class` is optional but worth giving: captions keep the class word, and a LoRA that sees "1girl" in every caption learns the clothes, not the person. Trigger words and subset names are letters, digits, `_` and `-` only.
2. `lora add guards a.png b.png --source user-own --subset coat`, then again with `--subset armor`. Each image belongs to exactly one subset; `add` refuses an outfit image with no subset or one that was not named in `new`.
3. Expand, gate, build as for any set. The identity gate does not know about subsets: it compares a candidate with all of the kept picks of the dataset, so judge outfit variants by eye (`lora sheet`).
4. `lora build` makes one training folder per subset (`4_zk_coat`, `4_zk_armor`) and balances their repeats, so a small subset is not drowned by a big one.
5. `lora eval guards` renders every built-in prompt once per subset trigger (use `--subset coat` to limit the grid, a subset name or a trigger word).
6. **Using one uniform.** `--lora guards` puts **all** of the LoRA's trigger words in front of the prompt, in the order they were given, which asks for every uniform at once. To get one, pass `--no-trigger` and type that subset's trigger yourself: `txt2img --model sdxl_base --lora guards --no-trigger --prompt "zk_coat, a young woman wearing the outfit, full body"`. There is no flag that selects a single trigger.

Not worth training, on purpose:
- **A scene.** One painting of one place only teaches the LoRA to reproduce that painting. Keep scenes as plates.
- **Animated states of something** (an engine on and off, a door open and shut, a glow). Those are layers to composite, not identity.
- **A crowd.** Make it a `style` or `object` set of crops, or paint it directly; there is no crowd kind.
- **A real person's likeness.** Never. This skill makes no real people's likenesses.
- **Anything you may not train on** (see "Licences", training-image rights below): publisher art, a named artist's work, Hero Forge renders, renders of the user's own STL files.

## The order of work

1. `lora new hero --kind character --trigger zk_hero --class "1girl"` (base: `style_defaults["lora"]` in the profile, else `sdxl_base`; `--base noobai` for anime, which makes the LoRA restricted, see "Licences").
2. `lora add hero IMG... --source user-own` (or `generated-local`, `licensed`). List the images to the user before adding. Pass each file path; the tool does not expand wildcards (in PowerShell: `(Get-ChildItem refs\*.png).FullName`). It accepts any file that exists and is not refused (below): it does not check the format or the size at that point, and `build` later reads each one with Pillow (PNG, JPEG and WebP are safe; convert anything else first) and scales the long side down to 1536. There is no minimum size, but images under about 512 px on the short side are poor training data. Source names the origin of the images, see "Licences". `--from-manifest M --ids A,B` takes picks from a batch manifest and keeps each one's generation prompt for captions. `--crop-figures` cuts every figure off a plain-background character sheet. `--subset S` puts an outfit's images in a subset.
3. `lora expand hero ...` grows a small set (below).
4. `lora gate hero`, then `lora sheet hero --out sheet.html`, and the user or you look at it and `lora mark hero FILE keep` or `reject` (below; FILE is the path shown under each picture on the sheet, such as `exp/zoom_pick1_face.png`).
5. `lora build hero` (training folders and captions), `lora prune hero` (characters and outfits), `lora config hero`.
6. **Show the user the captions and ask.** `lora approve hero --by NAME --said "<their own typed words>"`, only on the user's own words (below). `--by` is the user's name as they give it (ask if you do not know it); it is recorded, not checked.
7. `lora train hero --detach`, then `lora status hero` until it says trained.
8. `lora eval hero`, look at the grid, `lora pick hero --step N` or `final` (N is a saved step number from the grid, such as `500`; not `step500`), then `comfy free`.
9. Use it: `<comfy> txt2img --model sdxl_base --lora hero --prompt "..."`.

Training needs the `training` group installed first (`references/setup.md`, "The `training` group"). `status` ends with `training: ready`, `not installed` or `broken`. Installing it is a ~7 GB download and needs the user's typed OK.

## Check the set-up first

1. `comfy status`. It must show `training: ready`. If it says `not installed` or `broken`, the trainer is missing (a ~7 GB download that needs `git` on PATH and the user's typed OK).
2. `-Groups` is additive, it **adds** to what is installed: finished files are kept and only the missing ones are fetched, so asking for `training` never removes or redownloads the other groups. The usual command, with the groups that the recipe uses (`paint` for `sdxl_base`, `control` for pose and heading expansion, `training`): `Install-Stack.ps1 -Plan -Groups paint,control,training`, then the same line with `-Install` in the background (it runs for minutes), after the user says yes. Add `animegen` only if they want video. `references/setup.md` has the details.
3. `status` must list `sdxl_base` under the installed models before `lora new` (the default base). If it does not, add the `paint` group first. A NoobAI base also needs its licence accepted.
4. Expansion with `--poses` needs `cn_openpose` from the `control` group, and expansion images are made with the dataset's own base model.
5. Which commands need the trainer environment: `lora train` always; `lora gate` only for the identity check (when DINOv3 is available); `lora eval` only for its identity similarity scores when DINOv3 is set up (without the trainer environment or DINOv3 it renders the grid and skips the scores with a note); all others (`new`, `add`, `expand`, `sheet`, `mark`, `build`, `prune`, `config`, `approve`, `pick`, `list`, `register`) do not.

## Common mistakes

- **Forgetting `--model sdxl_base` with `--lora`.** `txt2img` and `img2img` default to NoobAI. A LoRA trained on `sdxl_base` used on NoobAI warns and gives weaker identity, and NoobAI without its licence accepted stops with exit 5. Always pass the model the LoRA was trained on (`lora list` shows it).
- **Forgetting `lora pick`.** A trained LoRA has no usable file until a step is picked: every command that uses it exits 1 ("pick a checkpoint first").
- **Forgetting `comfy free`** after `lora eval` and `lora pick` (ComfyUI keeps the old files loaded).
- **Forgetting `--detach`.** Without it `lora train` blocks for the whole run and is tied to the agent session.
- **Approving on a relayed message, or approving before the user saw the captions.**
- **Changing the set after approval** (any add, build, prune or caption edit): the next `lora train` exits 1 until a new approval.
- **Hand-editing the training config.** `lora train` rewrites it; change the dataset instead.
- **Leaving out the trigger word** (`--no-trigger`) or mistyping it: the LoRA's effect is weak or missing.
- **Leaving games running:** `lora train` and `lora eval` refuse only for programs listed in the profile's `games`, so a game that is not listed is not noticed. Look at the "other GPU apps" line.

## Before training

### How many images

| Kind | Aim for | Warns below |
|---|---|---|
| character | 25-40 kept images | 15 |
| outfit | 20-40 kept images | none (no minimum) |
| object | 20-40 kept images, many angles | none (no minimum) |
| style | as many varied subjects as you have (a good one was trained on about 175, from earlier use) | 25 |

`lora add` and `lora expand` print the warning ("a character set wants at least 15 images ... grow it with `lora expand`") when the set is small. The aim figures are from earlier use, not measured by this tool; only the warning minimums are in the code. Quality beats count: a dozen clean, varied, on-model images are better than forty near-copies.

### The expansion mix

A good character set is a few approved images plus expansions. A mix that worked in earlier use (about 35 images, not measured by this tool): 7-13 approved picks, 7-12 zoom crops, 3-13 lighting variants, 3-12 pose or angle variants. Each expansion type has a cost and a risk:

| Option | What it makes | GPU | Risk |
|---|---|---|---|
| `--zoom N` | Face, head-and-shoulders and three-quarter crops of upright images. Crops under 256 px on the short side are dropped rather than upscaled. | no | None; the safest filler. |
| `--lighting N` | **Default `--lighting-mode structured` (provisional until the GPU check):** img2img at denoise 0.55 over eight lighting phrases (golden rim light, cool blue ambient, overcast, dramatic side light, neon, sunset backlight, flat studio, moonlight), with a canny edge map of the pick as a structure control (`cn_canny`, strength 0.7, end 0.7) so the shape holds while the light changes. **The init is the pick graded towards its phrase first** (provisional until the GPU check): a fixed table per phrase of RGB gains, a gamma and an optional directional gradient (`lart_art/lora/light.py`, written to `exp/guides/graded-*.png`), moderate because img2img still repaints it; the plain 0.55 pass alone kept the structure but barely changed the light (a live check on a 7-image knight set). **Captions tag only light that shows.** After generation the figure's mean luminance and colour (chromaticity) shift against the pick is measured inside the pick's figure mask and stored on the item as `light_shift` (`shift` = the larger of the luminance change and 4 x the chromaticity distance). `lora build` writes the lighting phrase into the caption only when `shift` is at least `LIGHT_TAG_MIN` (0.06, provisional); an image under it gets no lighting tag and `build` lists it as "lighting too subtle to tag" (look at it, or reject it). Lighting images from before the measurement are measured at the first `build`. On the eight relights of one knight pick in that set (made without a grade) the shifts were 0.027 to 0.049, so none would have earned a tag. `--lighting-mode subtle` keeps the old denoise 0.35 with no control; at 0.35 the live check got near-copies. | yes | Colour drift; the edge map may still carry too much of the old light; capped, see below. |
| `--poses N` | **Default `--pose-mode sheet`:** N image-to-image jobs of 1536x1024, each a four-view sheet (front, three-quarter, side, back) drawn from the pick. The init image is the pick (cut out with BiRefNet when the `cutout` group is installed, its licence is settled and ComfyUI is up, else the pick as it is), cut to its figure's bounding box, scaled to the height of that cell's skeleton and centred on it, in each of the four view cells on a neutral grey canvas (the pick's own margins do not shrink it; an unaccepted base model stops the run before the cut-out touches ComfyUI); it runs at denoise 0.85 under the OpenPose skeleton sheet at strength 1.0, end 0.7 (`--pose-sheet P` takes the sheet `make-pose-sheet` writes; omitted, the standard one is made), with the pick's prompt and the class words, no LoRA and no view words, so the design (cape, sword) carries over while the pose turns. Each figure is then cut out by its own bounding box (the sheet's BiRefNet alpha, or failing that the pixels that differ from the background), padded 8% (`CROP_PAD`) and kept inside the canvas, giving up to four candidates per job. A figure within 2 px (`EDGE_TOL`) of the canvas edge or touching another figure's box is "figure cut by the crop": it is stored as rejected, with that reason, and never proposed (`lora mark ... keep` still overrides it). A second blob or a speck beside a figure (a detached piece that may have changed the crop) is stored as rejected too, with its own reason, "a detached piece made the crop unsure": look at the crop before you override it. `CROP_PAD`, `EDGE_TOL` and the 0.10 design limit are provisional until the GPU check. Each candidate carries a `suggested_view` (front, three-quarter, side or back) from its position; the sheet shows it as "requested view: back, check it" and `lora build` warns about it, **never written to the caption**: the render may not have turned as asked, so look, then `lora mark NAME FILE keep --view "..."`. `--pose-mode each` is the old path: one pick as the init image at denoise 0.55 under one skeleton per job. | yes | Sheet mode: the figures may not match the sheet's views, and the design still drifts. The setting comes from a sweep on one knight pick (denoise 0.8, 0.85 and 0.9, OpenPose strength 0.9 and 1.0, end 0.7 and 1.0, two sheets each): at 0.75 all four views faced front; at 0.8 they turned less (the side view stayed near three-quarter); at 0.9 they turned but the design changed (a shield instead of the sword, gilded armour, no cape); at 0.85 with strength 1.0 both sheets turned (front, three-quarter, side or near-side, back). At 0.8 and 0.85 alike, one sheet of the two kept the cape and sword and the other lost both: the prompt carries only the class words, not the design. End 1.0 looked the same as 0.7. So the identity and design gates and your eyes decide. Each mode drifts: expect to keep only a handful, and reject without regret. |
| `--headings DIR` | One depth plus lineart job per guide pair (`<view>_depthguide.png`, `_lineart.png`, optional `_clay.png`) for objects, `references/guided-3d.md`. | yes | Gate with the silhouette check. |

`expand` runs through `batch` into `<stack>\training\datasets\hero\exp\`. A model whose licence is not accepted stops it with exit code 5. Expansion never uses a LoRA of its own subject. Everything it makes is a **candidate** and stays out of training until the gate or the user keeps it.

**The lighting cap.** Lighting-only variants are limited to a third of the final kept set: with M kept non-lighting images, at most M // 2 lighting variants are kept (the most similar ones). A set made mostly of relit copies teaches the lighting, not the subject.

### The gates

`lora gate hero [--group a,b,c] [--floor 0.45]` runs four checks on the candidates, in this order: dedupe, silhouette (objects only), identity, lighting cap, then scores design (reported only). It writes the verdict (kept or rejected, with a reason and `by: gate`) into `items.json`. Described in the order that matters for judging:

1. **Identity.** DINOv3 image embeddings (CPU only), compared with the dataset's own picks. A candidate is kept when it is **closer to its own set than to any other dataset in `--group`** and its own similarity is at least `--floor` (default **0.45**). A tie is rejected.
2. **Silhouette** (objects only): the painted heading against its guide mask, with the limits from `references/guided-3d.md` (IoU at least 0.70, fill at least 0.80, spill at most 0.20).
3. **Dedupe:** an image is dropped only when it is a near-copy of another one: a 256-bit perceptual hash within 14 bits AND a 64x64 greyscale mean difference of 8 or less (both must hold). Calibrated on a knight set: lighting near-copies came out at most 12 bits and 5.1 apart, real pose variants at least 16 bits and 10.5 apart. The old 64-bit hash (6 bits) dropped all four real poses. When unsure the gate keeps the image.
4. **Lighting cap**, above. Lighting images the user marked keep count toward the cap and are never rejected, even over it.
5. **Design score (reported, never gating).** Identity similarity does not see design: on a 7-image knight set DINOv3 scored off-model pose-sheet knights (no cape, no sword) 0.86 to 0.92, far above the floor. So the gate also writes `design` for each expansion: the chi-square distance between the colour signatures of the image and the nearest kept pick, from 0 (the same colours) to 1 (none in common). The signature is a hue-saturation histogram, centre-weighted, after a grey-world white balance. Near-grey and very dark pixels count in one neutral bin, because their hue is noise. So a warm or cool tint or a darker light alone scores near 0, while a changed palette (a red cloak for a blue one, gold armour for silver) scores high. A greyscale image is all neutral, so against a colourful pick it scores high. The grey-world balance also neutralises an image that is one hue all over (its single hue is divided out, so it reads as neutral too), so a monochrome pick or candidate is not compared by colour in any useful way. In an image with transparency, the transparent pixels don't count. The sheet shows the score beside `sim` and groups everything over **0.10** (`DESIGN_LIMIT`, provisional until the GPU check) under "Design may differ", after the low-similarity group. **What it can't see:** a missing part in the same colours. On that knight set the on-model zooms and lighting variants scored 0.006 to 0.055 and the off-model sheet knights 0.016 to 0.042: the same range, because they are silver too. An earlier version without the white balance seemed to separate them, but its gap came from the hue noise of grey pixels and the backdrop, and a mild warm tint scored 1.0 on it. Matching the pick's DINO patch tokens did not separate them either. That fragility, and the overlap, are why the score never changes a status: it only points your eyes, and an approved dataset stays approved after a re-run. Look at every image.

**Why the cut-off is not 0.85.** An obvious rule, "keep it if similarity to the picks is above 0.85", fails. Whole-image similarity follows framing more than identity: the same character in different framings scored 0.25-0.70 against itself, while different characters on the same layout scored up to 0.86. So the rule compares a candidate with other datasets in the same group instead (pass `--group` with the names of sibling LoRAs when there are some), and uses a low absolute floor. In a leave-one-out test (from earlier use, not measured by this tool) it identified 51 of 64 approved crops correctly and errs toward dropping good images. `lora calibrate a,b,c` prints within-set and cross-set similarity of your picks so you can see whether a floor makes sense for this set; changing `--floor` and re-running `lora gate` revives images the gate rejected.

**Always look.** The gate narrows the set; it does not replace eyes. Every kept image should be looked at before approval, and in practice a visual pass rejects more (drifted faces, a changed costume, a hooded or dark-faced version of a light-faced character). Use `lora sheet hero --out sheet.html`. It writes one standalone HTML page plus a `sheet_files` folder of thumbnails beside it (keep them together). Open the page in a browser, or send both to the user; do not try to read the HTML with a file reader. Each picture shows its path and verdict, with a note box (notes live in the page only; decisions are made with `lora mark`). The images that need a decision come first. Then `lora mark hero FILE keep|reject --reason TEXT` (written `by: user`; a user mark is never overridden by a later gate run, and picks and crops are never touched by the gates). **Pose and heading images have no view tag until you set one.** Their captions do not copy the requested view (the render often ignores it), so look at each and run `lora mark hero FILE keep --view "from side, profile"` with what you see (a pose-sheet crop's `suggested_view` is only the column it was cut from, and the render often ignores the skeleton: use it as a hint, not as the answer); `lora build` lists the pose and heading images still without a view. Datasets built earlier keep the view tags already in their captions.

**Setting up DINOv3 for the identity gate.** The gate needs Meta's DINOv3 image encoder in Hugging Face format: a folder holding `config.json`, `model.safetensors` and `preprocessor_config.json` (the layout of Meta's `facebook/dinov3-vitl16-pretrain-lvd1689m` repository). Meta gates the weights behind the DINOv3 License, so the user requests access and downloads that folder themselves; this skill never fetches it. It is a different file from the converted `clip_vision` encoder that image-to-3D uses. Then, with the user's OK, add one line to the profile (`~/.claude/local-art-studio/local-ai-art.json`): `"dinov3_hf": "C:/path/to/dinov3-vitl16-pretrain-lvd1689m"` (a folder, not a file), and record the licence with `license accept dinov3_vitl`, only on the user's own typed yes. Re-run `lora gate hero` afterwards: candidates that were marked `needs-eyes` are judged then (a decision the user made with `lora mark` stays).

**No DINOv3.** The identity gate needs both the folder and the accepted licence. Without them the gate does not fail: it skips the identity check, prints why, and marks every candidate `needs-eyes` (a reason prefix, `by: gate`). The sheet shows those first and you decide each by eye. With DINOv3 available but the trainer environment broken, `lora gate` exits 2 ("run Install-Stack.ps1 -Plan -Groups training"); if the embedder itself crashes it exits 1 and the earlier gates' work is saved, so run it again.

### Captions, pruning and repeats

- `lora build hero` turns the **kept** images into `<stack>\training\datasets\hero\img\<repeats>_<trigger>\NAME.png` plus `NAME.txt` (long side at most 1536). A caption is the image's generation prompt when it is known (boilerplate quality tags removed), otherwise the class words plus a framing tag read from the crop. The trigger word is always first. A `noobai` base gets Danbooru-style comma tags; `sdxl_base` gets one plain phrase ("a painting of zk_hero, ...").
- `lora prune hero` drops identity tags (hair colour, eye colour, outfit words that are in at least 60% of a folder's captions, `--share 0.6`) so the trigger word, not a pile of tags, carries the identity. Class, framing and view tags stay. It always restarts from the originals in `captions_full`, so hand edits made since the last prune are replaced. Skip it for a style set.
- **Repeats** balance the subsets: the biggest subset gets 4 repeats (2 for a style), and each smaller subset gets as many as bring images times repeats up to the biggest, at most 12. A subset with three times the images of another therefore gets a third of the repeats.
- `lora config hero [--vram GB]` writes the two training config files (below). **`lora train` always rewrites them from the dataset and the kind defaults right before it starts**, so a hand-edited config is overwritten: change settings by changing the dataset or with `lora config NAME --steps N`, not the file.

### Approval

`lora approve hero --by NAME --said "<the user's own typed words>"` records the user's approval of **this** set of images and captions. It is the user's call and no one else's:
- Show the user the captions first (and the sheet). Ask if the set is right.
- Run `lora approve` only with words the user typed in this chat, copied verbatim into `--said`. Never a relayed message, a summary, or your own judgement that the set looks fine.
- The approval covers a hash of every image and caption. Any later add, remove, rebuild, prune or caption edit changes the hash and `lora train` refuses until a new approval. A **crashed or stopped run resumes from its newest state with no new approval**, because the dataset has not changed. The approval does not cover the training settings (they come from the kind defaults, the size of the set and any `--steps` override), so `lora approve` and `lora train` print the plan (images, repeats, steps per epoch, epochs, steps, save interval) for the user to see.

## Settings

What `lora config` writes, by kind. Everything else is the same for all kinds.

| Kind | Network dim / alpha | Learning rate | Target epochs | Steps cap | Repeats (biggest subset) |
|---|---|---|---|---|---|
| character | 32 / 32 | 2e-4 | 18 | 1,800 | 4 |
| outfit | 32 / 32 | 2e-4 | 18 | 2,000 | 4 |
| object | 32 / 32 | 2e-4 | 18 | 1,500 | 4 |
| style | 64 / 64 | 1.5e-4 | 15 | 2,500 | 2 |

**Steps scale with the set.** An epoch is one pass over the set: steps per epoch = the sum over the subsets of images x repeats, divided by the batch size (1), rounded up. Steps = target epochs x steps per epoch, rounded to the nearest 50, never below 400 and never above the kind's cap. A model and a full training state are saved every max(100, steps / 4 rounded to 50) steps, so a run always leaves about 4 checkpoints to compare, and the newest 2 intervals of state are kept (`save_last_n_steps_state`, so three states on disk). `lora config NAME` prints the numbers, for example `images 7, repeats 4, batch 1: 28 steps per epoch` and `steps 500 = 17.9 epochs (aim 18), save every 150`. Why: a fixed 1,800 steps on 7 images x 4 repeats was 65 epochs, and the character had collapsed by about epoch 36 (step 500, about epoch 18, was the good checkpoint). `lora config NAME --steps N` overrides the number (it is saved with the dataset, so `lora train` uses it too, and the status line says "steps N (override; the dataset suggests M)"); `--steps auto` goes back to the dataset's own number. The range is 100-20,000, and `--steps` works on `lora config` only (`lora train --steps` exits 1). The override remembers how many images the set had; if the set has changed since, `lora config` and `lora train` warn that it was set for another size. A status line over 30 epochs adds "expect to pick an early checkpoint". Changing the steps changes the settings digest, so a LoRA already finished under other steps is trained again (a different dataset or other steps is never "already trained"), and an unfinished run under the old steps starts fresh rather than resuming.

Common to all: kohya sd-scripts `sdxl_train_network.py` (v0.12.3), LoRA on the U-Net only, AdamW8bit, cosine schedule with 100 warm-up steps, min-SNR gamma 5, bf16, buckets from 640 to 1536 in steps of 64 (1024 base), batch size 1, seed 42, text-encoder outputs and latents cached, captions not shuffled (the text cache needs a fixed order), `max_token_length` 225, and a saved model plus full training state every save interval (see "Steps scale with the set"). Gradient checkpointing is **off** at 24 GB of video memory or more and **on** below that, or when the memory is unknown.

## Time

On a high-end card (24 GB or more) without gradient checkpointing: **about 0.7 s/step**, so a LoRA of 400-2,500 steps takes **about 5-35 minutes**. With gradient checkpointing (under 24 GB) it is about 1.5 s/step, **about double**: 45-60 minutes for a character. Expansion adds GPU time before that (a few seconds per image on a fast card), and an eval grid adds a few minutes. Every finished run appends its minutes to `<stack>\training\timing.jsonl`; read that file for real numbers on this PC and quote them, not these.

Tell the user the estimate before starting and that the GPU is busy for that time.

## Running training

Agents always run it detached: **`lora train hero --detach`**. That starts `Train-Lora.ps1` in a fresh process of its own (a minimised window on the taskbar), so the run survives the end of the agent session. Without `--detach` the command blocks until training finishes.

`lora train` checks, in this order, and stops at the first that fails:

| Order | Check | Exit code |
|---|---|---|
| 1 | The dataset is approved for its current hash. | 1 |
| 2 | The base model's licence is accepted (NoobAI needs `license accept noobai`, the user's own yes). | 5 |
| 3 | This PC meets the training tier (12 GB video memory, 32 GB RAM) or its video memory can be read at all. | 3 |
| 4 | No other training run holds `<stack>\training\train.lock`. | 1 |
| 5 | None of the profile's `games` programs is running. The "other GPU apps" line is printed every time: read it for a game. | 1 |
| 6 | ComfyUI has no running or queued jobs (maybe another session's). | 1 |
| 7 | The trainer works (environment, `--help`, tokenizer vocabulary, CUDA and bf16). | 2 |

The lock (4) is taken after the licence and tier checks and before the game and queue checks, so a PC below the tier says exit 3 even if a run is going. Then it regenerates the configs, frees ComfyUI's models and starts. This also holds for `--detach`: the detached process runs the same command, so it frees ComfyUI's models when it starts; you do not need to run `comfy free` first.

**Why exit 3 can change between runs.** The tier numbers come from live hardware. With ComfyUI running they are read from its `/system_stats` (the video memory of its largest device, and RAM); with ComfyUI down they come from `nvidia-smi` and Windows. A run that passed with one source can fail with the other (for instance after another program changed what is reported), and exit 3 is also given when the video memory cannot be read at all (ComfyUI not answering and `nvidia-smi` giving nothing). Start ComfyUI (`start`) or fix `nvidia-smi`, then run it again. Before a run, follow the shared-GPU rules in SKILL.md: `status` first, ask the user if a game is running, never `stop` ComfyUI with jobs queued.

- **Is it finished?** A detached run is one that you poll: `lora status hero` every few minutes (it says "training at step 900/1800", then "trained (not picked yet)"; "interrupted" means it died), the last line of `<stack>\training\datasets\hero\train.log`, and a new line in `<stack>\training\timing.jsonl` when it ends. If `lora status` still says "approved", or already says "interrupted", within a minute of `--detach`, the run never really started: read `train.launch.log` in the same folder, which holds what the child process printed (a failed gate such as a game running or ComfyUI busy, or a crash before the trainer logged, shows there).
- **Progress:** `lora status [hero]` (draft, approved, "training at step 900/1800", interrupted, stopped, "trained (not picked yet)"). The log is `<stack>\training\datasets\hero\train.log`. After a resume the step shown is the real one: the trainer counts from 0 again in its log, and `lora status` adds the step it resumed from.
- **End a run early:** `lora stop hero`. It kills the recorded process tree (only if the process's creation time and name still match, so a recycled PID is never killed) and keeps the newest saved state.
- **Resume:** run `lora train hero --detach` again. It continues from the newest state, with no new approval, when the run is unfinished and the set, the base and the settings are the ones it started with. Its checkpoints are then renamed to their real step (`hero-step00001500.safetensors` for the trainer's own step 500 after a resume from 1000), so the eval grid and `lora pick` see one name per real step. A state whose save was cut off (a stop or a crash while it was being written: it lacks `optimizer.bin`, `scheduler.bin`, `random_states_0.pkl` or `model.safetensors`) can never be resumed: it is skipped with a warning that names it, deleted, and the run continues from the newest complete state before it (or starts from step 0 if there is none). If a renamed file cannot be moved (another program has it open), the warning names it and the `.resume-stepNNNNNNNN` folder is kept with it; the next `lora train hero` moves it.
- **A resumed run can end past the configured steps.** The trainer skips only the whole epochs before the step S it resumed from, then trains every remaining epoch. With M configured steps and E steps per epoch it ends at real step ceil(M/E) x E + (S mod E), so it overshoots M by (S mod E) + (ceil(M/E) x E - M). For example, 1,800 steps at 150 steps an epoch, resumed from 1,000: it skips 6 epochs (900 steps), trains the 6 left (900 steps) and ends at step 1,900, 100 past. With the steps now scaled to the set and a smaller epoch the overshoot is smaller: 500 steps at 28 steps an epoch, resumed from step 150, skips 5 epochs (140 steps), trains the 13 left (364 steps) and ends at step 514, 14 past (the 4 steps of rounding the last epoch up, plus 150 mod 28 = 10). File names, `lora.json` (`trained.steps`) and `lora status` all give the real step.
- **Fresh or resume** is decided from the run's own record, `<stack>\models\loras\hero\hero-run.json`. Everything else is a fresh run from step 0: a changed (and re-approved) set, another base, other settings, a run that finished, or a state at the last step. A fresh run first deletes the old states, step files and `hero-final.safetensors`, but keeps `hero.safetensors` and `lora.json`, so a LoRA picked earlier still works while the new one trains. When the new run succeeds it replaces them and the pick is reset (`lora status` says "not picked yet"): eval and pick again. Training the same set with the same settings as the finished LoRA again is refused (exit 1, "already trained from this exact set"): change the set and have the user approve it, or use the LoRA you have.
- **Output:** `<stack>\models\loras\hero\hero.safetensors` (the last step), a `hero-stepNNNNNNNN.safetensors` every save interval (`lora config` prints it), and `lora.json`. It cannot be used until a step is picked. Every checkpoint stays on disk after a pick.
- **Disk use:** while a run is unfinished it keeps up to three saved states (`hero-stepNNNNNNNN-state`, the newest two save intervals' worth). Each holds the optimizer as well as the weights: about 0.5 GB at the default network size, about 1 GB for a style, so up to 1.5-3 GB together. A run that finishes deletes them (they cannot be resumed), leaving the checkpoints (about 170 MB each, about 330 MB for a style).
- **"already running" when nothing is** (exit 1): a lock left by a crash is detected and removed on the next run (it prints "removed a stale training lock"), because the lock records the process's creation time and name. If the message still names a PID, something with that identity is alive: check `lora status` and Task Manager for a python or PowerShell process of the trainer, and end that, rather than the file. Delete `<stack>\training\train.lock` by hand only when no training process exists at all and the message keeps coming (for example a lock file from a copied or restored folder).
- **A game starts mid-run:** stop the run (`lora stop`), tell the user, and resume when they are done. The saved state is at most one save interval old.
- **Not set up** (exit 2): "re-run Install-Stack.ps1 -Plan -Groups training". **Below the tier** (exit 3): nothing was started and there is no workaround; say so. The `lora` commands never return exit code 6 (a missing optional package, OpenCV for `loop-repick`): a missing or broken trainer is exit 2.

## Eval, pick and use

`lora eval hero [--strength 0.85] [--subset TRIGGER,...] [--prompts FILE]` renders **six fixed prompts per kind** (character: front portrait, full body, three-quarter, dramatic light, sitting, a different outfit; style: portrait, animal, street, still life, landscape, interior; object and outfit have their own six; an outfit runs each prompt once per subset trigger, `--subset` limits that). Each prompt uses the same seed with **no LoRA (the baseline)** and with every saved checkpoint at strength 0.85 (or `--strength`), as one batch. The page is written under `<stack>\training\eval\hero\` and its path printed on an `output` line. A grid over 60 jobs warns first. When DINOv3 is available it also prints each checkpoint's mean and lowest identity similarity against the dataset's kept images.

**Collapse and the recommendation.** A high identity score is not enough: a LoRA that has memorised its set scores highest and answers every prompt with the same picture (a knight grid: steps 1000, 1500 and final scored 0.98 and gave one standing knight on grey for portrait, sitting, dramatic light and a new outfit; step 500, 0.94, was the useful one). So for every label eval also prints its **diversity**: the mean pairwise difference between its six images, each shrunk to 64x64 greyscale and scaled to zero mean and unit contrast first (so a style that only narrows tone is not mistaken for sameness; no model needed). A checkpoint is flagged **collapsed** when its diversity is under 0.83 x the no-LoRA baseline's (the knight grid measured 0.94 for step 500 and 0.72, 0.67, 0.66 for the later ones). When DINOv3 is available it also prints the DINO similarity among the label's own images, and a low diversity counts only if that similarity is at least 0.10 above the baseline's. eval prints, per label, identity mean and lowest, diversity, and "collapsed", then a recommendation: the **earliest non-collapsed checkpoint whose identity mean is at least the baseline's + 0.03**. If every checkpoint is collapsed it says "no checkpoint both holds the subject and follows prompts; retrain with fewer steps (see config)"; if none is collapsed but none beats the baseline by 0.03 it says to train longer or add images. For a **style** LoRA the flag is advisory ("looks uniform (normal for a style LoRA; check the grid)"): it never skips a checkpoint or triggers the retrain message. With no usable baseline (fewer than two baseline images) it prints "collapse check skipped: no usable baseline"; without DINOv3 there are no identity scores, so it flags collapse but does not name a pick. The review page shows the same text, and `lora pick` warns (after picking, and only for the eval of the same training run) when you pick a collapsed checkpoint. This is a heuristic on whole-image difference: a prompt set with a deliberately fixed composition can look collapsed, so look at the grid.

`lora eval` uses the GPU, so it does the same checks as `lora train`: it refuses while that LoRA is training, while a retrain of it is unfinished (stopped or crashed after the set or the settings changed: the checkpoints in its folder are then the new run's, not the registered LoRA's; `lora pick` refuses too, exit 1, and both name `lora train hero` to finish it and `lora status hero`), while a game from `games` runs, or while ComfyUI has jobs queued, and prints the "other GPU apps" line. It leaves the rest to you: run `status` first, and **run `comfy free` afterwards** (it prints a reminder). It needs ComfyUI running (`start`).

The page is a standalone HTML file with a `review_files` folder of thumbnails beside it: open it in a browser or send both to the user. A file reader will not show it.
- Compare each checkpoint with the baseline row. The subject should appear in the same way in every prompt, including the different-outfit and sitting prompts, which a LoRA that only memorised the training images fails.
- **Drift:** the face, hair or costume changes between prompts, or similarity is low: an earlier or later step may be better, or the set is weak (retrain with a better set rather than more steps).
- **Overfitting:** every prompt looks like a training image (poses and backgrounds copy the set), or similarity to the references is almost exact on every prompt. Pick an earlier step.
- **Under-trained:** the baseline and the checkpoint look alike. Pick a later step, or train longer.

**Which to pick.** Take the recommendation when there is one. Otherwise start with the last non-collapsed saved step; go back to an earlier step if the later ones copy the training images or the subject looks overcooked, and to a later one if the subject is weak. An outfit or style may want a lower strength instead of an earlier step. Re-picking is free.

`lora pick hero --step N|final [--strength S]` makes one checkpoint the LoRA: it copies it over `hero.safetensors` (keeping the last step's weights as `hero-final.safetensors`, so `final` stays reachable) and records the step and strength in `lora.json`. Run `comfy free` so ComfyUI reloads it. Picks can be changed any time. A LoRA with no pick is refused by every command that uses it (exit 1, "pick a checkpoint first").

**Using it:** `--lora NAME[:STRENGTH]` (repeatable) on `txt2img`, `img2img`, `repaint` and `repaint-sprite`, or `loras: [{"name": "hero", "strength": 0.85}]` in a `batch` job or brief. The trigger words are put in front of the prompt; `--no-trigger` (or `no_trigger` in a job) leaves them out. `--commercial` (default off, as in a batch job) refuses, with exit code 5 before anything is submitted, a checkpoint or LoRA whose `commercial_output` is not `yes`. An accepted licence does not lift that: NoobAI stays refused for commercial use. Use the model the LoRA was trained on:
- A LoRA trained on one SDXL checkpoint but used with another prints a warning that names both, and runs with weaker identity.
- A LoRA whose base is not in the SDXL family is refused (exit 1).
- Start at the LoRA's own strength (0.85 unless picked otherwise). Lower it if it overpowers the prompt; raise it a little if the identity is weak. `lora list` shows every LoRA with its base, strength, `commercial_output` and trigger words.

### Evaluating a style on your own prompts (`--prompts FILE`)

The built-in six prompts for a style are generic (portrait, animal, street, still life, landscape, interior). For a style that is really for something else, such as battle maps, give your own: `lora eval NAME --prompts maps.json`, where the file is a JSON list of prompt strings, each with `{trigger}` and optionally `{class}`:

```json
["{trigger}, top-down battle map of a ruined chapel in a forest clearing, no grid",
 "{trigger}, top-down map of a village square at night"]
```

They replace the built-in six (the ids are `custom-1`, `custom-2`, ...; an outfit still runs each once per subset trigger). Each prompt uses the same seed with no LoRA and with every checkpoint, as before. A file that is not valid JSON, is empty, is not a list of strings, or has a prompt without `{trigger}` exits 1 and nothing is rendered. The tool does not choose the image size for these; if the style needs a landscape shape, say so in the prompt's words and check the grid.

**A style with no images yet.** Training needs images. If the user has none of their own, make a first set: write a batch of varied prompts in the wanted look, generate them with `sdxl_base` (`batch JOBS.json --out DIR --manifest M.json`, `references/batch-and-queue.md`), look at them, then `lora add NAME --from-manifest M.json --ids A,B,C` (source `generated-local`; the prompts are kept for captions). Do this for a commercial LoRA only with `sdxl_base`, never NoobAI, and keep the subjects varied so the LoRA learns the look and not the subject.

## Licences

**A LoRA is never more commercial than its base.** Its `commercial_output` is the stricter of what is declared and the base model's own value.

| Base | `commercial_output` of a LoRA trained on it |
|---|---|
| `sdxl_base` | `yes` |
| `noobai` | `restricted` (NoobAI's FAIPL licence: treat its output as non-commercial; a shared LoRA keeps that licence) |

- **Training on NoobAI needs its licence accepted** (`license accept noobai`, on the user's own typed yes); otherwise `lora train` exits 5.
- **A restricted LoRA in a commercial job exits 5**, naming the LoRA and its base. In `batch`, a job's `commercial` defaults to true when its `use` starts with `tabletop-`, so a NoobAI-based LoRA in a tabletop job is refused unless the job says `commercial: false` explicitly. Briefs with `commercial: true` follow the same rule (`references/brief-format.md`).
- **Registering a downloaded LoRA.** A `.safetensors` LoRA that was not trained here is refused (exit 5, with the register command) until it is registered:
  `<comfy> lora register FILE --name NAME --base ID --licence ID --commercial yes, restricted or no --source URL [--kind character, style or concept] [--trigger WORD ...] [--strength 0.85]`
  `--base` is the catalogue checkpoint it was trained on (an SDXL one: `sdxl_base` or `noobai`; `lora list` shows the ids). `--licence` is free text: the licence's name as the file's page gives it (for example `CreativeML Open RAIL++-M`), or a catalogue model id; it is recorded, and when it is a catalogue id its licence must be accepted too. `--source` is where the file came from (a URL). `--name` is how `--lora` will call it (letters, digits, `_` and `-`). Only `.safetensors` files are accepted. `register --kind` takes character, style or concept (default style); `lora new --kind` takes character, style, object or outfit; they are different lists. Run `lora register` **only on the user's own typed yes in chat**, after they have read the file's licence: `--commercial restricted` or `no` is their acceptance of the terms, and `yes` is their claim that the licence allows it (like `license accept`; never on a relayed message, a model page or another tool's say-so). Even with `--commercial yes`, the base model's limit still applies. Find out what the trigger words are from the LoRA's own page; the tool cannot read them from the file.
- **Training-image rights.** Each image records its source: `generated-local` (made on this PC), `user-own` (the user's own art or photos) or `licensed` (the user holds a licence that permits training). Never train on:
  - **publisher art** (official art, screenshots, rulebook illustrations of a game or brand);
  - **a named artist's work**, or a style imitation of a named living artist;
  - **Hero Forge renders**, and anything else from a service whose terms restrict reuse of its output;
  - **renders of the user's own STL files**. These are refused by `lora add` when the image has a `<file>.source.json` sidecar of `{"ai": false, "source": "user-stl"}` or an `.stl` path, and when it matches a pattern in the profile's `do_not_train` list. Nothing is copied when any image in the call is refused.
  - **Images made with a restricted model.** The tool does not check this, but a `sdxl_base` LoRA trained on NoobAI output is not a clean commercial LoRA. For commercial work train on images made with `sdxl_base` or the user's own.
- **Can the user sell art made with it?** Only if all of these hold: the LoRA's `commercial_output` is `yes`, the checkpoint it is used with is commercial-safe (`sdxl_base`), the training images were the user's own, generated with commercial-safe models, or licensed for it, and the licences of every other model in the job allow it. The model's licence, not this skill, decides; say that plainly and do not give legal advice.

## Incidents, as rules

Things that went wrong on long runs, written as habits.

- **Check the tokenizer cache before trusting a LoRA.** sd-scripts on a recent `transformers` needs a local tokenizer cache. A cache built wrong (a handful of tokens instead of the CLIP vocabulary) makes every caption identical, and the LoRA learns **no text**: training looks normal and the result ignores the trigger word. The installer builds the cache from ComfyUI's own tokenizer and **fails** unless it loads with exactly **49,408** tokens; `status` re-checks it (`training: broken: ...`). If a LoRA ignores its trigger, check `status` and retrain; do not keep the output of a run made with a bad cache.
- **Start long runners from a fresh process.** A hidden, headless console that has been up for many hours can stop being able to start Python (error `0xC0000142`, `STATUS_DLL_INIT_FAILED`; the process runs out of desktop resources, not GPU). Training survived because it was launched through its own PowerShell. So `lora train --detach` always uses a new process in a minimised window, never a long-lived hidden runner. If Python fails to start with `0xC0000142` in a long-running scheduled job or hidden runner, have it test-launch Python before each item and restart itself from a fresh process, and log the failure instead of skipping the work silently.
- **After stopping a runner, kill what is left.** Stopping a scheduled task does not always stop its child: the old runner stayed alive and picked up the next item alongside the new one. After a stop, look for leftover runner and trainer processes (`lora status`, Task Manager) and end them before starting again. `train.lock` (`<stack>\training\train.lock`) records the live process, with its creation time and name, so a leftover or recycled PID is told from a real run: a stale lock is replaced, a live one stops a second run (exit 1, naming the dataset).
- **A GPU driver reset means reboot.** After about twelve hours of near-continuous load, the display driver logged `nvlddmkm` "Graphics FECS Exception" and a recovery (event 153). The device recovered and the files were intact (check them: the saved checkpoints and `lora.json`), but the next long job should not start on that driver session. Hold the queue, reboot, then resume (the newest saved state is kept). If the same fault returns after a reboot, treat it as a driver or card problem and say so; do not keep retrying.
- **Keep games and long runs apart.** Put the user's games in the profile's `games` list so `lora train` refuses beside them, stop the run when a game starts (`lora stop`), and resume when they are done. Never leave a training run going while the user is gaming unless they said to.
- **Look after every LoRA before the next.** Do not queue ten LoRAs without opening the first grid. A wrong caption, a bad cache or a weak set is cheaper to find at LoRA one than at LoRA ten.

## Where things are

| What | Where |
|---|---|
| Dataset | `<stack>\training\datasets\NAME\` (`raw\`, `exp\`, `img\<repeats>_<trigger>\`, `captions_full\`, `config\`, `meta.json`, `items.json`, `train.log`) |
| Trained and registered LoRAs | `<stack>\models\loras\NAME\` (`NAME.safetensors` = the picked step, `NAME-stepNNNNNNNN`, `NAME-final`, `lora.json`) |
| Eval grids | `<stack>\training\eval\NAME\` |
| Timing of finished runs | `<stack>\training\timing.jsonl` |
| Training lock | `<stack>\training\train.lock` |
| Trainer | `<stack>\training\sd-scripts\` and its `env\` |

Problems: `references/troubleshooting.md`, "LoRA training and use".

# Licences and output: what the model chain means for selling maps

This page is practical guidance, not legal advice. **A model's licence decides what may be sold or published, not this skill.** Tell the user that, and point them at the licence text for anything they intend to sell.

## The default chain is commercial-safe

Every default step is a model whose licence, as recorded in local-ai-art's catalogue, lets the user sell or publish what it makes:

| Step | Default | Catalogue `commercial_output` |
|---|---|---|
| Map and roof painting (`paint`, `roof`) | `sdxl_base` (SDXL 1.0 base) with the ControlNets below | yes |
| Token and prop generation | `sdxl_base` alone through `txt2img`, no ControlNet | yes |
| Guidance (`paint` and `roof` only) | the `cn_union` and `cn_canny` ControlNets | yes |
| Cut-outs (tokens, props) | `birefnet` | yes |
| Upscaling (print sizes) | Real-ESRGAN x4 | yes |
| Animated layers (`anim`) | Wan 2.2 | yes |
| 3D props (`prop3d`) | TRELLIS.2 (MIT) with the DINOv3 image encoder | **TRELLIS.2: yes; DINOv3: restricted** (below) |

`commercial_output` is the field in local-ai-art's `assets\models.json` (and in a LoRA's `lora.json`). "Yes" means the licence allows selling the output. Some licences still ban certain uses (for example harmful or deceptive content), and the licence summaries say so: show them when asked. The exported `manifest.json` of the generic package lists the checkpoint and LoRAs that painted a map and their `commercial_output`, with `"unknown"` when it could not be found, so the record travels with the map.

Everything the skill runs is local and free. No cloud generator, partner node or paid service is involved, and nothing leaves the PC.

## 3D props and the DINOv3 encoder

`prop3d` turns a picture into a mesh with local-ai-art's `image3d`. Its model, TRELLIS.2, is MIT: its licence summary in local-ai-art says you may use it and sell or publish the meshes it makes. But the model needs Meta's **DINOv3** image encoder, and that file is `commercial_output: restricted`. This is not hidden: every `prop3d` prints a note, writes the models and their status to `PROP.glb.json` beside the GLB, and puts them in the `models` of a placed prop and so in the export manifests (`kind` and `commercial_output` per model). The skill does not refuse to run for it. Using a restricted model needs the user's own `license accept dinov3_vitl` in local-ai-art (exit 5 until then), and the encoder file is a manual download (exit 7 until it is placed).

What "restricted" means for selling, from local-ai-art's own licence summary for `dinov3_vitl` (not legal advice; the licence text governs):

- The DINOv3 licence **does not forbid commercial use of what you make** with it.
- Using the file binds the user to Meta's terms: no use by sanctioned parties and no military, weapons, nuclear or espionage use, no reverse engineering, passing the licence on if the weights are shared, and an indemnity to Meta.
- So a prop made this way is not "commercial-safe by default" like the rest of the chain. Before selling a map, a print or a prop pack that contains one, read the DINOv3 licence text (link in local-ai-art's `references/models.md`) and decide. If in doubt, make that prop another way (`prop` with a PNG cut-out), or leave it out of the sold package.
- The 3D export itself only records these models; it adds no licence of its own. The GLB scene and the generic package list them in `manifest.json` (`models`), a placed prop carries them in the layout, and an `optimise`d copy is outside the manifest (`optimise.md`). **STL tiles and `PRINT.md` record no models**: tiles hold no props and no painted art, so no model licence reaches a print.
- **A preview picture inherits the restriction.** A `render3d preview` PNG of a scene that holds a restricted prop shows that prop, so treat the picture like the scene when selling or sharing it.
- **What the records leave out.** `--personal` and a brief's `commercial: false` change what a job is allowed to run, but neither is written into the paint records or the manifests, so a map made that way carries no mark of it; tell the user, and keep a note yourself.

STL tiles and previews made from the user's own miniatures are another matter: see `handoffs.md`.

## What this does not cover

- **Content, not just models.** A map of a published adventure's location may be a derivative of that publisher's content. Do not recreate a publisher's maps or art (D&D Beyond, Wizards of the Coast, others). The skill never names a publisher or an artist in a prompt; see `handoffs.md`.
- **Fonts, brushes and the user's own references.** Reference images (`references` in a brief) are the user's to license.
- **Setting and system rules.** Some publishers license community content under specific terms; the user reads them.
- **A trained LoRA** is only as clean as its training images and its base model. A LoRA trained on a restricted base is restricted.
- **Platform terms.** Roll20 and Foundry have their own terms for what you can upload and sell; they are the user's to read.

## Choosing another model

The user can ask for any model in local-ai-art's catalogue. The rule is the same every time:

1. **Only when the user names it.** Never swap models silently, and never swap one because it "looks better".
2. **Show the licence.** Run `comfy.ps1 license list` in local-ai-art (the `paint` command already prints the chosen model's line for any model other than `sdxl_base`), read the summary and link aloud, and say whether `commercial_output` is yes, restricted or no.
3. **Acceptance is the user's.** `license accept <id>` runs only on the user's own typed yes in chat. A refusal comes back as exit code 5 naming the model; relay it, never retry with a different model unasked, and offer the commercial-safe route (`sdxl_base`) instead.
4. **Record the choice, with the user's OK, in the profile's `style_defaults`** (`tabletop-map` for the map model, `tabletop-map-loras` for standing LoRAs) so later sessions follow it.
5. **Non-commercial is for LoRAs only, and is the user's call.** A job is non-commercial when the brief says `commercial: false` or `--personal` is passed (either is enough). That lets a LoRA that is not cleared for commercial output run for that job. Use it only when the user confirms the result stays personal (not sold or published); never to get a commercial job past the gate. Neither `--personal` nor `commercial: false` changes a model licence: a restricted model still exits 5 until the user accepts it in local-ai-art. The choice is not recorded in `meta.paint`, so tell the user the map is for personal use only and note it yourself.

An anime model such as NoobAI-XL is restricted: treat any map or token made with it as non-commercial. A model the user installs themselves is not in the catalogue and is not checked; its licence is theirs to read.

## What to tell the user before they sell a map

- Which models and LoRAs made it (read each level's `paint` in the layout, or the manifest, which merges every level).
- That each licence in that list allows commercial output, or that one does not.
- That the map's layout and any text or marks the user added are theirs; the layout generators are this project's code, not a third party's.
- That it is the licence text, not this skill's summary, that governs.

## LoRAs

`--lora NAME[:S]` (repeatable) and the profile's `tabletop-map-loras` add LoRAs to a job. Tabletop jobs are commercial by default, so a LoRA whose `commercial_output` is not yes exits 5 before anything runs, naming the LoRA (an unregistered LoRA, one with no readable `lora.json`, is not refused here; local-ai-art reports it instead). local-ai-art puts the LoRA's trigger words in front of the prompt and applies its registered strength (0.85 unless registered with another; `NAME:0.6` overrides it for one job). The LoRAs used are recorded in `meta.paint.loras`; the commercial choice is not. Training one (a recurring NPC, a house style) is local-ai-art's job: its `references/lora.md` covers the dataset, the approvals (the user's own typed words) and the licence it inherits. Never train on publisher art, a named artist's work, Hero Forge renders or renders of the user's own STL files.

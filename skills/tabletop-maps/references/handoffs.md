# Handoffs: other skills in, third-party content out

tabletop-maps works alone, and it also takes input from other skills and gives them files back. This page says what each kind of skill can supply, what comes back, and the rules about third-party content that no handoff may break.

## What other skills can give it

| From | Supplies | Becomes |
|---|---|---|
| A **worldbuilding** skill | Places, factions, a region's geography, the mood of a location | `subject`, `place`, `mood`, `notes`; faction colours or banners as `style` words; a region's terrain mix as the `kind` (`outdoor`, `district`, `cave`...) and the materials in the layout |
| A **player or character** skill | A character's or NPC's description, outfit, ancestry, colours | `token --prompt` text; a trained character LoRA name for `--lora` |
| A **diagram** skill | A drawing of the same place | Not a map source. It can **preview** the layout (a sketch of rooms and corridors) before painting; `layout show` is the authoritative preview |
| The **user** | A brief file, references, a layout they drew | Anything above; their own files are used as given |

The calling skill writes a brief (`brief check` validates it) and passes its path. Fields: `subject`, `use: tabletop-map`, `kind`, `place`, `mood`, `style`, `grid`, `size` (cells), `levels`, `scale`, `encounter`, `platforms`, `commercial`, and `loras` (see `pipeline.md`). If a field is missing, use the default and say so. Ask only when a missing field would change the licence or the cost: for example `commercial`.

## What it gives back

Everything a command prints as `output <path>`: the layout file, the preview PNG, the guide folder, the painted map, tokens, props, roof PNGs, animation layers, and the export folders. Each level's `paint` record in the layout (and `meta.paint`, the latest) records the model, seed, mode and LoRAs used; the generic package's `manifest.json` records them with `commercial_output`. Report those, the seed, and anything unchecked (an import not tried, a check left borderline).

A caller never runs `license accept`, `lora register` or `lora approve` for the user. Those are the user's own typed words in chat. With no one to ask, stop at exit code 5 and report it.

## Recurring characters

A token for a recurring NPC should look the same each time. Make a character LoRA with local-ai-art (`references/lora.md` there), then `token --prompt "..." --lora NAME[:S]`. Each token is a new generation, so keep the seed and prompt in the character's notes. Put the LoRA in the profile's `style_defaults["tabletop-map-loras"]` only if it should apply to every map too (a style LoRA, not a character).

## Hero Forge and user STL minis

A miniature the user owns as an STL (Hero Forge or a similar seller) is **third-party content**. The rules:

- **Personal use only.** The spec's 7.6 wording is that STL files the user bought may be rendered for non-AI tokens and 3D maps "for personal use". `render3d stl-token` renders the user's own STL into a token for their own tables. Using that token in their own game for their own group (uploading it to a tabletop site they run a game on) is personal use. Selling, posting or handing the token to others, or putting it in a map package you give to anyone else, is not. What a site's upload terms add is the user's to read; this is not legal advice.
- **Coloured minis go through the platforms their sellers support.** A coloured or painted mini is used in the seller's own tools or on a virtual tabletop the seller supports. This skill renders the plain STL only, in neutral grey.
- **Never unpack their coloured 3D files.** Do not pull colours, textures or models out of a seller's coloured or protected 3D files, and do not convert them.
- **Never sent to an AI step.** Not to `prop` or `token --prompt`-style generation as a base, not to a repaint, a cut-out, image-to-3D (`prop3d --image`), an animation, or a LoRA training set. A render of such a mini is never a reference image either.

How the skill enforces it:

- `render3d stl-token` writes `TOKEN.png.source.json` (`{"ai": false, "source": "user-stl", "file": "<the STL's name>"}`) next to the token and a text chunk `local-art-studio:source` = `user-stl` inside the PNG. `token --image`, `prop3d --image` and `anim` (which cuts a tile from the painted map) check their input first. A `.stl` file, a file with that `.source.json`, a PNG with the chunk, a link to such a file and a hard link to one in the same folder are all refused with exit 1 and exactly: "this file comes from a miniature you own; it is never sent to AI tools (the seller's terms)". Nothing is sent to local-ai-art before that check. `paint`, `roof` and `prop --prompt` take no image from the user, so they have nothing to refuse.
- **Limits.** The marks stop accidents, not a determined user. A plain copy keeps the PNG chunk, but an image editor that re-saves the PNG may drop it, a screenshot has neither mark, and a hard link in another folder to a file that is not a PNG is not recognised. So the rule still depends on you: ask where a miniature image came from, and if it is a render of such a mini, keep it out of every generating, repainting, cut-out, image-to-3D, animation and training step. Note that `token --image` runs a background-removal model (an AI step) unless the image already has real transparency, so even an unmarked render with a background is not used there.

## Publisher art and artists

- **Never imitate publisher art** (D&D Beyond, Wizards of the Coast, any publisher's maps, tokens or monster art) and never recreate a published map or its layout. A map that is *inspired by* a kind of place (a roadside inn) is fine; a copy of a named adventure's map is not.
- **Never imitate a named artist's style.** The prompts this skill builds never name an artist, and a style description from a calling skill or the user that names one should be turned into plain description ("loose ink and watercolour", "muted earth tones") before it is used. Say so.
- Don't use a publisher's or artist's art as a `references` image or a training image, and don't add publisher art to a LoRA dataset.
- If the user insists, say that it is theirs to decide and their risk; do not do it for them.

## Privacy

Nothing in a map or its exports should hold personal data: no user paths, account names, machine details or e-mail addresses. The layout's `meta.paint.command` stores paths relative to the layout where it can; the generic package's manifest records file names only. When you share a layout or a package (a bug report, a repository), look at it first and strip anything personal.

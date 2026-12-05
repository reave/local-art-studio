# local-ai-art - free local AI art for Claude Code

Lets Claude make images, animations and simple 3D models on **your own PC's graphics card**. No subscriptions, no credits, nothing uploaded anywhere.

What it can do:
- **Anime and illustration images** (NoobAI-XL): new art, or repainting art you already have in a cleaner style.
- **Painterly and tabletop RPG art** (SDXL base with ControlNets): scenes, maps, tokens, props and characters, guided by sketches, poses or depth.
- **Upscaling** (Real-ESRGAN) and **background removal** for cut-outs and transparent sprites (BiRefNet).
- **Animation** (Wan 2.2, optionally AnimeGen): 5-second clips or seamless loops for overlays, wallpapers and sprites.
- **Image-to-3D** (TRELLIS.2), on PCs with at least 24 GB of video memory and 32 GB RAM (setup checks this).

Some of these (painterly art, upscaling, cut-outs, 3D) install as optional model groups. Claude has a command and a written recipe for each: repainting big plates and sprites, walk-cycle strips for game sprites, batches with a page to pick from, painting from a pose or a 3D blockout, and image-to-3D. To keep one character, outfit, object or house style consistent across many images, Claude can train a small LoRA on your PC (about half an hour of GPU time; it asks you to approve the training images and captions first, `references/lora.md`). An asset guard can stop a new version from replacing a better one. Other skills hand over what they need as a short "brief" (`references/brief-format.md`).

## What you need

- **Windows 10 or 11.** Linux and macOS are planned for a later version.
- An **NVIDIA** graphics card with a current driver, and enough RAM:
  - 20 GB+ video memory and 32 GB+ RAM: images and video (about a minute per clip on a fast card)
  - 11-19 GB video memory and 48 GB+ RAM: images, plus slower, smaller video (this tier hasn't been tested on a real card of that size yet)
  - 6 GB+ video memory and 16 GB+ RAM: images only
  - Both numbers count: a card with enough video memory for video but too little RAM gets the next option down (for example 16 GB video memory with 32 GB RAM gets images only). The setup check tells you which one held it back.
- **Claude Code**: the terminal app, or the **Code** tab of the Claude desktop app. It won't work in the claude.ai website chat, because it runs programs on your PC.
- Disk space on a local drive: about 57 GB for images and video (a ~47 GB download), or about 19 GB for images only (a ~9 GB download). The optional groups add more: about 7 GB for the painterly model, 10 GB for the ControlNets, 7 GB for 3D, 57 GB for AnimeGen.

## Install

If you received the local-art-studio package, follow its INSTALL.md instead.

**As a Claude Code plugin** (if you got the whole `local-art-studio` repository): in Claude Code run `/plugin marketplace add <path or git URL of the repository>`, then `/plugin install local-art-studio@local-art-studio`.

**From a zip:**
1. Before unzipping, right-click the zip > **Properties** > tick **Unblock** (if you see it) > OK. Otherwise Windows may refuse to run the setup scripts. (Claude will also try to unblock them for you.)
2. Unzip it so that you end up with
   `C:\Users\<you>\.claude\skills\local-ai-art\SKILL.md`
   (create the `skills` folder if it doesn't exist).

## Upgrading from the zip

If you used the zip version before, pick one way and keep only one copy:
- **Stay on the zip:** unzip the new version over the old folder, `C:\Users\<you>\.claude\skills\local-ai-art`, replacing its files.
- **Move to the plugin:** install the plugin, run it once (ask Claude "Is local AI art working?"; its first check carries your old settings over), then delete the old `C:\Users\<you>\.claude\skills\local-ai-art` folder.

Don't keep both. Claude Code loads the old folder and the plugin at the same time, as two skills with the same name, and either may answer. Your install folder and settings stay either way.

## First run

Start a new Claude Code session and say something like **"Set up local AI art on this PC."** (Add "with the tabletop models" or "with 3D" if you want those.)

Claude checks your graphics card, RAM and disks without changing anything. It then shows you exactly what it would download, with sizes, sources and licences, and waits for your OK, plus a separate yes for any licence that limits what you may do with the output. After that it installs everything into one folder (by default `C:\Users\<you>\ai-art`, or another local drive you pick) and makes a test picture. Plan on about 10 minutes per 50 GB on gigabit internet, or about an hour per 50 GB on 100 Mbps.

Your settings are saved in `C:\Users\<you>\.claude\local-art-studio\local-ai-art.json`, separate from the skill, so updating the skill keeps them.

Afterwards just ask for art in plain words, for example:
- "Draw an anime girl with silver hair under cherry blossoms, 4 options."
- "Animate this picture into a seamless 5-second loop for my stream's be-right-back screen."
- "Re-render these character sprites in a cleaner anime style."

## Licences, in plain words

Every model's licence is listed before you download it, and again in `references\models.md`.
- **The defaults let you sell or publish what you make**: the painterly model (SDXL base), the ControlNets, the upscaler, background removal, TRELLIS.2 3D, Wan 2.2 and AnimeGen. Some still ban certain uses; Claude shows the summary.
- **NoobAI-XL, the anime model, is restricted.** Its model card forbids commercial use of what it makes, so treat its pictures as for personal, non-commercial use unless you get permission.
- A few other optional models are restricted too: DreamShaper XL Lightning, and the DINOv3 image encoder that 3D needs. You download DINOv3 yourself from Meta's gated page or a copy you choose, under Meta's licence; Claude never gets around a gated download.
- **Nothing restricted runs until you say yes.** Claude tells you the licence and asks. Only your own answer in the chat counts. Your yes is saved in your settings file, so you are asked once per model.
  - One exception when upgrading from an older version: every model that was already installed (NoobAI-XL included) is recorded as accepted ("migrated"), because you were already using it, and you are not asked again. Ask Claude for `license list` to see them; to be asked again for one, remove it from `licenses_accepted` in your settings file.
- In the end the model's licence, not this skill, decides whether you can use the output in a commercial product.

## Good to know

- Generation uses your graphics card heavily. Claude unloads the models when a batch is done, and asks before generating while you're gaming.
- Big downloads always need your OK first.
- Problems? Ask Claude. It has a troubleshooting guide (`references\troubleshooting.md`).

## Uninstall

Ask Claude to stop ComfyUI (or skip this if it isn't running), then delete:
- the install folder (default `C:\Users\<you>\ai-art`),
- your settings file, `C:\Users\<you>\.claude\local-art-studio\local-ai-art.json`,
- the skill: the `local-ai-art` folder, or the plugin with `/plugin uninstall local-art-studio@local-art-studio`.

Nothing else is installed system-wide: no services, registry entries or PATH changes.

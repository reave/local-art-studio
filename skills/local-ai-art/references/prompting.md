# Prompting guide

Examples here were tested on a high-end-card install of this stack unless marked otherwise.

## NoobAI-XL (txt2img / img2img)

NoobAI is trained on Danbooru/e621 tags. It follows tags far better than sentences.

**Order:** count → character features → outfit → pose/action → framing/angle → setting → lighting/mood.

```
1girl, solo, silver hair, long hair, red eyes, school uniform, red bowtie, cherry blossoms, petals in wind,
looking at viewer, smile, upper body, soft lighting, depth of field
```

The script prepends `masterpiece, best quality, newest, absurdres, highres`. Add `safe` for SFW-sensitive work. Default negative covers low quality, bad hands, watermarks and nsfw.

Useful tag families:
- Framing: `portrait`, `upper body`, `cowboy shot`, `full body`, `wide shot`, `close-up`
- Angle: `from side`, `profile`, `from behind`, `from above`, `from below`, `dutch angle`, `looking at viewer`, `looking up`, `looking away`
- Background: `simple background, grey background` (clean cut-outs), `white background`, `outdoors`, `night`, `cityscape`, `neon lights`, `rain`
- Light: `rim light`, `backlighting`, `neon rim lighting`, `soft lighting`, `cinematic lighting`, `glow`
- Style-ish: `anime coloring`, `cel shading`, `flat color`, `lineart`, `watercolor (medium)`, `pixel art`, `chibi`
- Non-anime looks: NoobAI is anime-first. For painterly/semi-real work add `painterly, realistic lighting` and lower expectations; there is no photoreal model installed.

Sizes (keep ~1 MP, multiples of 16): 832x1216, 1216x832, 1024x1024, 896x1152, 1344x768 (wide banner).

Batch variety: `--count 4` uses seeds seed..seed+3. Pick the best, then refine with img2img.

### img2img (re-render / restyle existing art)

Tag what is already in the image (outfit colours, pose, angle) and add the style you want. Denoise sweep on a set of painted character sprites:

| denoise | effect |
|---|---|
| 0.35 | almost identical, slightly sharper |
| **0.5** | crisper cel shading and line work, pose/outfit/colours kept - **default** |
| 0.65 | starts adding things (new shoe stripes, background tint) |
| 0.8+ | mostly a new picture that borrows the composition |

Typical issues at 0.5: a hand may move (e.g. to the face), small props get added (a seat block, a visor). Re-seed or drop to 0.4.

## Z-Image Turbo (`--model zimage_turbo`)

Opt-in: it needs the `zimage` group. Settings come from the official workflow. Write full sentences, not tags: subject, setting, light, then the medium ("an oil painting of..."). Put lettering in quotes: `a wooden sign that reads "The Gilded Newt"`.

- 8 steps at CFG 1 are the defaults; leave them. `--negative` does nothing at CFG 1, so describe what you do want.
- No LoRAs. Its only ControlNet is `cn_zimage`, which takes canny, depth, openpose, hed, scribble and mlsd guides and works out which one it got: `--control cn_zimage=depth.png:0.8`. Useful strengths are about 0.65 to 1.0. The `end` value has no effect: the guide applies to every step. There is no tile or segmentation guide, so `--control-tile` needs an SDXL model.
- Seeds vary less than with SDXL. For variety, change the prompt.
- **When to pick it:** in one side-by-side against `sdxl_base` (10 subjects, one seed each, 32 GB card, December 2026) it was better at lettering, people and hands, props on a plain background, and battle maps, and about twice as fast (5.9 s against 12.3 s per 1024x1024 image, with a game running). SDXL was better at a painted look (dragon, tavern): Z-Image drifts towards a photo or a 3D render even when asked for a painting.
- **Guides:** on one floor plan at 0.8, Z-Image built proper walls from the lines, while SDXL traced them more exactly but read them as floor trim. Use Z-Image for a map's layout, SDXL when edges must match.
- Video memory: about 14 GB, and about 20 GB with `cn_zimage`.

## FLUX.2 klein (`edit`)

Opt-in: it needs the `edit` group and about 17 GB of video memory. Settings come from the official workflow. `edit --image P.png --prompt "make it night, keep the buildings as they are"`.

- Say what to change and what must stay. One change per run is easier to judge than three.
- More `--image` files are references: `--image hall.png --image banner.png --prompt "hang the banner from image 2 on the back wall of image 1"`. Four at most.
- The result is about 1 megapixel in the picture's own shape. The whole picture is drawn again, so small details can shift. To repaint one area and keep the rest exactly, use `img2img --mask`; to go bigger, use `upscale`.
- Changing the light and adding a character from a second picture worked when tried. Replacing the words on a sign did not: old letters stayed ("The Closed Vcs"). Check lettering every time; painting the sign again with Z-Image is the safer route.
- Pass `--commercial` for work to be sold: it refuses a picture whose record names a restricted model (exit 5).

## Wan 2.2 / AnimeGen (animate)

Plain English, one or two sentences, describing **motion only** - the image already defines the look.

Good idle-loop prompts (tested on seated character sprites):
- "She nods her head gently to the music, her ponytail sways softly in the breeze, she blinks. The headphone ring glows."
- "He sways his head gently from side to side with his eyes closed, his fingers tap his knees."
- "Seen from behind, he types, his shoulders move slightly and his head nods gently to the music."
- "He looks up at the sky and nods gently, his dangling feet swing slowly back and forth."

Tips:
- Name the body part and the size of the motion ("slightly", "gently", "slowly"). Unqualified verbs give big motion.
- "breathes" → Wan sometimes paints breath/smoke puffs. Use "chest rises gently" or leave breathing out. `smoke` is in the default negative.
- Loops (`--loop`) work best with cyclic motions: nodding, swaying, bobbing, blinking, hair/cloth in wind, flickering light. Walking or turning around can't come back to the start pose in 5 s.
- For a journey between two poses use `--end-image` (keyframe interpolation) instead of describing the destination.
- AnimeGen: the script prefixes "Japanese anime style." (its model card recommends it). Negative "3d, cg, photo" matters more for it.
- Camera: "Static camera." is appended by default. For a slow push-in use `--no-static-camera` and say "the camera slowly pushes in".

Sizes: default keeps the source aspect at ~720x720 worth of pixels (e.g. 576x896 portrait). For a finished shot use `--large` (`--area 1040000`, 1344x768 in widescreen): in a side-by-side of one shot, armor and eyes held steadier, for 147 s instead of 107 s and a 30 GB memory peak on a 32 GB card. `--frames 81` = 5 s at 16 fps; `--frames 121` ≈ 7.5 s (more drift risk).

## Reading the `inspect` numbers

`max drift from frame 0` (mean absolute pixel difference, 0-255):
- < 3: nearly frozen - prompt more motion or try another seed
- 5-15: gentle idle motion (seated idle characters sit at 6-8)
- rain, water, flicker and particles count as motion: a rainy scene can read 15-20 with a perfectly stable character - check the frames
- > 25: big motion, or the scene/background changed - check the strip for warping

`loop seam` should be at or below ~1.2x the median frame step after `polish-loop` (that is what the script calls "invisible").

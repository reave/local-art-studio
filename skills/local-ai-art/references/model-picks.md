# Model picks for the commercial-safe catalogue

Checked on 2026-11-27 against the Hugging Face API (`/api/models/<repo>` and `/tree/main?recursive=1` for sizes and LFS sha256), each repo's licence file or model card, the ComfyUI TRELLIS.2 tutorial and its workflow template. Nothing was downloaded, nothing gated was opened, and no terms were accepted.

The rule for every default: the licence must let the user sell or publish what the model makes (`commercial_output: "yes"`). Anything else stays out of the defaults and needs the user's OK through `comfy license accept <id>`.

## Contents

- paint: one SDXL-class checkpoint for painterly fantasy and top-down scenes
- control: SDXL ControlNets
- upscale
- cutout: background removal
- image3d: image-to-3D with ComfyUI's native TRELLIS.2
- ControlNets for NoobAI
- Opt-in: Z-Image Turbo and FLUX.2 klein
- Opt-in: SeedVR2 video upscaling
- Sampling defaults

## paint: one SDXL-class checkpoint for painterly fantasy and top-down scenes

Default: **SDXL 1.0 base** (`stabilityai/stable-diffusion-xl-base-1.0`, file `sd_xl_base_1.0.safetensors`, 6.94 GB, sha256 `31e35c80…`, repo revision `46216598`).

Why: it is the only candidate whose licence is a file in its own repo from the licensor. That file, `LICENSE.md`, is CreativeML Open RAIL++-M. The licence says the licensor claims no rights in the output, so outputs can be sold or published, subject to its list of banned uses. The repo is not gated. It is also the exact base the SDXL ControlNets below were built for, so guide-driven painting needs no compatibility guesswork. It is weaker at painterly fantasy than art fine-tunes, so style has to come from prompting, guides and repaint. Top-down map quality is untested; that belongs to the tabletop-maps work.

Opt-in alternative: **DreamShaper XL Lightning** (`Lykon/dreamshaper-xl-lightning`, `DreamShaperXL_Lightning.safetensors`, 6.94 GB, revision `561086c2`), catalogued as `commercial_output: "restricted"` with no default use, in its own group `paint_dreamshaper` so installing `paint` doesn't fetch it. It is a strong art and fantasy model, but its licence can't be confirmed as commercial-safe:
- The Hugging Face repo has no licence file. Its card only tags `license: openrail++`, names SDXL 1.0 as the base, and also tags `turbo` and `lcm` next to `stable-diffusion-xl-lightning`.
- The author's Civitai page (`civitai.com/api/v1/models/112902`, read 2026-11-27) lists the same file as `DreamShaperXL_Turbo-Lightning.safetensors`, version "Lightning DPM++ SDE", with the identical sha256 `FDBE5635…`. So the Lightning build comes from the Turbo line.
- On that same page, the author's model description says Turbo currently cannot be used commercially without permission from Stability AI.
- Civitai's permission fields for the whole DreamShaper XL listing allow commercial image use, but they are set per listing, not per version, and they conflict with that Turbo statement.

Until the author confirms that the Lightning version is clear of SDXL-Turbo's terms, it stays restricted. The user can still opt in with `comfy license accept dreamshaper_lightning`.

| Candidate | Licence found | Outcome |
|---|---|---|
| `stabilityai/stable-diffusion-xl-base-1.0` (`sd_xl_base_1.0.safetensors`) | Open RAIL++-M, `LICENSE.md` in the repo | **Default.** |
| `Lykon/dreamshaper-xl-lightning` | card tag `openrail++` only; Turbo lineage per Civitai file name and the author's Turbo note | Opt-in, restricted (see above). The SFW file in the same repo has the same status. |
| `Lykon/dreamshaper-xl-1-0` | Open RAIL++-M (card tag) | Rejected: diffusers folders only (separate unet, text encoders, vae), no single checkpoint file for ComfyUI's checkpoint loader. The single-file "alpha2 (xl1.0)" build is on Civitai, not in this Hugging Face repo. |
| `Lykon/dreamshaper-xl-v2-turbo` | Open RAIL++-M (card tag) | Rejected: a Turbo build, and the author says Turbo cannot be used commercially without Stability AI's permission. |
| `ByteDance/SDXL-Lightning` | Open RAIL++-M, `LICENSE.md` in the repo | Not added: a speed distillation of SDXL base, not a style improvement. A possible later speed option. |
| `RunDiffusion/Juggernaut-XL-v9` | card tag `creativeml-openrail-m` (the SD 1.x licence name on an SDXL model) | Rejected: built for photorealism, and the licence tag doesn't match the model family. |
| `RunDiffusion/Juggernaut-XI-v11` | CC BY-NC-ND 4.0 | Rejected: non-commercial. |
| `SG161222/RealVisXL_V5.0` | Open RAIL++-M | Rejected: photorealism, not painterly. |
| `cagliostrolab/animagine-xl-4.0` | Open RAIL++-M | Rejected for paint: anime-focused. NoobAI already covers anime. |
| `playgroundai/playground-v2.5-1024px-aesthetic` | Playground v2.5 Community License | Rejected on architecture: it uses a different noise schedule from SDXL, so SDXL ControlNets don't match it. Licence not evaluated further. |
| `Kwai-Kolors/Kolors` | separate `MODEL_LICENSE` | Rejected on architecture: different text encoder, not SDXL-ControlNet compatible. Licence not evaluated further. |

## control: SDXL ControlNets

Picks, all from xinsir and all declared Apache-2.0 on their cards (`License: apache-2.0`):

| id | Repo (revision) and file | Size | Use |
|---|---|---|---|
| `cn_depth` | `xinsir/controlnet-depth-sdxl-1.0` (`961552fa`), `diffusion_pytorch_model.safetensors` | 2.50 GB | depth guides |
| `cn_canny` | `xinsir/controlnet-canny-sdxl-1.0` (`1271357e`), `diffusion_pytorch_model.safetensors` | 2.50 GB | edges and clean line guides |
| `cn_openpose` | `xinsir/controlnet-openpose-sdxl-1.0` (`23f966cd`), `diffusion_pytorch_model.safetensors` | 2.50 GB | figure poses |
| `cn_union` | `xinsir/controlnet-union-sdxl-1.0` (`801a4a3f`), `diffusion_pytorch_model_promax.safetensors` | 2.51 GB | segmentation, lineart, anime lineart, tile, normal, scribble, soft edge and more, chosen with ComfyUI's native `SetUnionControlNetType` |

They are SDXL 1.0 ControlNets (the repos target `sdxl-1.0` by name and card), built for the SDXL base architecture, so they match the `sdxl_base` default (and the opt-in DreamShaper, which is an SDXL fine-tune). The union ProMax model is the only commercial-OK SDXL segmentation control found, and it also covers tile, so no separate tile ControlNet is listed. ControlNet loading and the union type selector are built into ComfyUI, so no custom nodes are needed.

The xinsir repos have no licence file, only the card statement. Because they are initialised from SDXL weights, Open RAIL++-M's use restrictions arguably still travel with them. Neither point limits commercial use of outputs.

| Candidate | Licence found | Outcome |
|---|---|---|
| `diffusers/controlnet-depth-sdxl-1.0`, `diffusers/controlnet-canny-sdxl-1.0` | Open RAIL++-M | Commercial-OK, but older and generally weaker than xinsir's. Kept as alternatives. |
| `thibaud/controlnet-openpose-sdxl-1.0` | `other` | Rejected: licence not clearly commercial-OK. |
| `SargeZT/sdxl-controlnet-seg` | `creativeml-openrail-m` tag | Rejected: no `.safetensors` file in the repo and almost no use. |
| `TheMistoAI/MistoLine` | Open RAIL++-M plus a card clause requiring visible TheMisto.ai attribution in any commercial product | Rejected as a default: the attribution duty would fall on every product a user makes. A good lineart model otherwise. |
| `xinsir/controlnet-tile-sdxl-1.0`, `xinsir/controlnet-scribble-sdxl-1.0` | Apache-2.0 | Not added: covered by the union ProMax model. The canny repo's `diffusion_pytorch_model_V2.safetensors` has the same sha256 as the scribble model, so the plain canny file was picked. |
| `Eugeoter/noob-sdxl-controlnet-*`, `Laxhar/noob_openpose` | Fair AI Public License 1.0-SD or none | Not for paint: tuned for NoobAI-XL, not the paint checkpoint. |

## upscale

Pick: **Real-ESRGAN x4plus** from `Comfy-Org/Real-ESRGAN` (revision `5fd49b7b`), `RealESRGAN_x4plus.safetensors`, 67 MB. It is the upstream model repackaged as safetensors by ComfyUI's own organisation for the native `UpscaleModelLoader`. Licence: BSD-3-Clause, the upstream `xinntao/Real-ESRGAN` `LICENSE`.

Rejected: `hlky/RealESRGAN_x4plus` and similar uploads (no licence tag), ONNX, GGUF, CoreML and TFLite conversions (not loadable by ComfyUI's upscaler node), and `stabilityai/stable-diffusion-x4-upscaler` (a diffusion upscaler, a different and much heavier route). For tiled repaint, the union ControlNet's tile mode does the detail work after this upscale.

## cutout: background removal

Pick: **BiRefNet** from `ZhengPeng7/BiRefNet` (revision `e2bf8e44`), `model.safetensors`, 444 MB, MIT (`LICENSE` in the GitHub repo). It is installed as `background_removal/birefnet.safetensors`, the file ComfyUI's native `LoadBackgroundRemovalModel` and `RemoveBackground` nodes load. That is the same file the ComfyUI TRELLIS.2 template uses: `Comfy-Org/BiRefNet`'s `background_removal/birefnet.safetensors` has the identical size and sha256 (`9ab37426…`), so the original author's repo is used as the source.

RMBG-2.0 is excluded (BRIA's open weights are non-commercial). The `lucida.safetensors` file in `Comfy-Org/BiRefNet` was not evaluated.

## image3d: image-to-3D with ComfyUI's native TRELLIS.2

Source: the ComfyUI tutorial `docs.comfy.org/tutorials/3d/trellis2` and its template `3d_pixal3d_trellis2_image_to_model.json` in `Comfy-Org/workflow_templates`. ComfyUI's announcement says the native route needs no custom nodes, no compiled CUDA extensions and no non-commercial dependencies. That removes the problem with standalone TRELLIS.2, which uses NVIDIA's non-commercial nvdiffrast and nvdiffrec. The template's node types (`Trellis2Conditioning`, `Trellis2ShapeStage`, `VaeDecodeShapeTrellis` and the rest) are core ComfyUI nodes.

In TRELLIS.2 mode the template loads these files, and they are the picks (all from `Comfy-Org/TRELLIS.2`, revision `430a9d09`):

| id | File | Size | Licence |
|---|---|---|---|
| `trellis2` | `diffusion_models/trellis_2_int8_convrot.safetensors` | 5.25 GB | MIT (Microsoft TRELLIS.2) |
| `trellis2_shape_vae` | `vae/trellis_2_shape_vae_bf16.safetensors` | 1.10 GB | MIT |
| `trellis2_texture_vae` | `vae/trellis_2_texture_vae_bf16.safetensors` | 0.95 GB | MIT |
| `dinov3_vitl` | `clip_vision/dino_v3_vit_l.safetensors` | 1.21 GB | **DINOv3 License (Meta)** |

Background removal in the template is the BiRefNet file above, and the template can skip it.

**DINOv3 is gated upstream.** Meta's `facebook/dinov3-vitl16-pretrain-lvd1689m` is gated with manual approval. Comfy-Org redistributes a converted copy without a gate, and its repo tag says MIT, but that tag can't relicense Meta's weights: the DINOv3 License says any redistribution stays under the DINOv3 License. Its terms don't bar commercial use of outputs. They do bind the user to trade-control and end-use limits (no sanctioned parties, no military, weapons, nuclear or espionage use), no reverse engineering, passing the licence on with the weights, and an indemnity to Meta. So `dinov3_vitl` is `commercial_output: "restricted"` with no default use. The 3D route runs only after the user accepts it with `comfy license accept dinov3_vitl`. The tutorial names no DINOv3 encoder that avoids this licence: the template's other encoder, `dino_v3_L_naf_fp32.safetensors` from `Comfy-Org/Pixal3D`, is DINOv3 as well.

The tutorial says the plain `dino_v3_vit_l.safetensors` from the TRELLIS.2 repo works in place of the template's `dino_v3_L_naf_fp32.safetensors`. The plain file was picked because it is the TRELLIS.2 repo's own encoder. A workflow copied unchanged from the template still names the NAF file, so either swap the loader's file name or add the NAF file later. The NAF name is listed in `dinov3_vitl`'s `aliases`, so the licence check catches a workflow that loads it, and `status` counts it as the DINOv3 file being in place.

Also considered:
- `trellis_2_bf16.safetensors` (10.3 GB): same model at full precision. The template uses int8, so int8 was picked.
- Pixal3D (`Comfy-Org/Pixal3D`, MIT tag) is the template's default branch. It was not added: its branch also needs MoGe (`moge_2_vitl_normal_fp16.safetensors` in a `geometry_estimation/` folder the catalogue doesn't allow yet) and the NAF DINOv3 encoder, and its licence chain (TencentARC upstream, MoGe) was not checked. It can be added later.
- Hunyuan3D is excluded (its licence doesn't cover the EU, UK or South Korea).

Tier `image3d`: `min_vram_gb` 24, from Microsoft's TRELLIS.2 README ("an NVIDIA GPU with at least 24GB of memory"). The ComfyUI docs and blog give no memory figure for the native int8 route. RAM isn't stated upstream; 32 GB matches the catalogue's full tier and is an estimate.

## ControlNets for NoobAI

Not added to the catalogue (researched 2026-11-27, nothing downloaded). An earlier project used `noob-sdxl-controlnet-openpose`, `-depth` and `-lineart_anime`, which are NoobAI-trained ControlNets by Eugeoter on Hugging Face.

- `Eugeoter/noob-sdxl-controlnet-lineart_anime` and `-depth` (and the rest of that family) carry the licence tag `fair-ai-public-license-1.0-sd`, the same licence NoobAI-XL itself uses. Their model cards are empty (README.md exists but has no content), so there is no statement about generated images, and NoobAI's own card prohibits commercial use of outputs. Their `commercial_output` would have to be `restricted` at best, and nothing on the page clearly allows use. A `restricted` entry would still put the model in the catalogue (installable, selectable) behind the licence gate on the strength of a licence name alone, with no card text to say what it permits, so the licence was not judged clear enough to add them.
- The openpose repo under `Eugeoter/` is not publicly accessible: its URL returned HTTP 401. The only openpose hit was `r3gm/controlnet-noobai-openpose-sdxl-fp16`, a third-party conversion with no licence tag at all.
- Without a clear licence there is no catalogue group `control_noob`. Revisit if the authors publish a card, or add the entries by hand with `commercial_output: "restricted"` once the user has read the Fair AI Public License.

**xinsir ControlNets on NoobAI (documented caveat, not yet tested live).** `cn_depth`, `cn_canny`, `cn_openpose` and `cn_union` were trained on SDXL base. NoobAI is an SDXL-derived anime model, so they load and work, but expect weaker adherence than on `sdxl_base`: lower `--control` strength and `end` values drift less, higher ones can fight the anime style. To be confirmed with a live comparison.

## Opt-in: Z-Image Turbo and FLUX.2 klein

Checked on 2026-12-29 against the Hugging Face repos and ComfyUI's workflow templates package (`comfyui-workflow-templates-json` 0.1.168). Neither is a default: SDXL stays the default for painterly and tabletop work until a side-by-side on a real GPU says otherwise.

| id | File | Size | Licence |
|---|---|---|---|
| `zimage_turbo` | `z_image_turbo_int8_convrot.safetensors` | 6.20 GB | Apache-2.0 |
| `zimage_text`, `zimage_vae` | `qwen_3_4b_fp8_mixed.safetensors`, `ae.safetensors` | 5.97 GB | Apache-2.0 |
| `cn_zimage` | `Z-Image-Turbo-Fun-Controlnet-Union-2.1-2602-8steps.safetensors` | 6.71 GB | Apache-2.0 |
| `klein_4b` | `flux-2-klein-4b.safetensors` | 7.75 GB | Apache-2.0 |
| `klein_text`, `klein_vae` | `qwen_3_4b.safetensors`, `flux2-vae.safetensors` | 8.38 GB | Apache-2.0 |

The two text encoders are the same model at different precision. Each group carries the one its official template uses, so either group works alone.

Other models, from a December 2026 comparison (gpuwerk.com), licences not read at the source:
- **FLUX 3 Image Klein** (October 2026): its FLUX Kommunity licence covers commercial use only under a revenue cap, so it can't be a commercial-safe entry.
- **Ming-Image-0.2-Design** (MIT) and **HiDream-O1-Image** (MIT): commercial-safe, but not evaluated here.
- **Qwen-Image-2512** (Apache-2.0): 20B parameters, about 30 GB at fp8.
- **Qwen-Image-2.1:** research licence.

## Opt-in: SeedVR2 video upscaling

Checked on 2026-12-30 against `Comfy-Org/SeedVR2` (revision `a31b4bb0`) and ComfyUI's SeedVR2 tutorial and video template. ComfyUI 0.46.0 has the nodes built in.

Pick: **SeedVR2 7B, fp8** (`seedvr2_7b`, 8.24 GB) with its VAE (`seedvr2_vae`, 0.50 GB), Apache-2.0 on the model card. One 5 s clip was compared with a plain resize on a 32 GB card: a modest gain, so it is an extra step and no default. The 3B files (3.4 GB at fp8) and the "sharp" 7B files were not tested.

Differences from the template: the 7B model, a target size instead of a 2x multiplier, tiled VAE, chunks sized to the free memory with an overlap that fades, and colour matching.

**LTX-2.5** was considered for larger clips. Its licence allows free commercial use only under $10M yearly revenue, so it can't be a commercial-safe entry.

## Sampling defaults

The `sampling` block on each checkpoint in `models.json` feeds the graph builder. NoobAI: 28 steps, CFG 5.5, euler_ancestral / normal (the bundled workflows). SDXL base: 30 steps, CFG 6.0, dpmpp_2m / karras. The SDXL base card only shows 40 steps for the base + refiner ensemble (80/20 split) and gives no CFG or sampler, so 30 / 6.0 is the skill's own pick, not the card's. DreamShaper Lightning: 5 steps, CFG 2.0, dpmpp_sde / karras, from its catalogue purpose line.

# Model catalogue

Generated from `assets/models.json` by `scripts/gen_models_md.py`. Don't edit this file by hand:
change `models.json`, then regenerate it with `python scripts/gen_models_md.py`.

Commercial output: **yes** means the licence lets you sell or publish what the model makes (use
restrictions may still apply; see the summary). Anything else needs the user's OK first, recorded
with `comfy license accept <id>` (or the installer's `-AcceptLicenses <id>`).

**Manual download** entries are never fetched by the installer. Accepting their licence (with
`-AcceptLicenses` or `comfy license accept`) only records the acceptance: the user must still put the
file in place by hand, and workflows that need it (for example the image3d route) won't run until they do.

## Contents

- images
- video
- animegen
- paint
- paint_dreamshaper
- control
- upscale
- cutout
- image3d
- zimage
- edit
- video_upscale
- Tools

## images

| id | purpose | size | licence | commercial output | summary | link |
|---|---|---|---|---|---|---|
| `noobai` | Anime/illustration image generation (SDXL) | 7.11 GB | [fair-ai-public-license-1.0-sd](https://huggingface.co/Laxhar/noobai-XL-1.1#model-license) | restricted | The licence text itself does not cover generated images, but the model card prohibits monetization or commercial use of model-generated products and requires sharing derivatives and workflows. Treat outputs as non-commercial unless you have permission. | [Laxhar/noobai-XL-1.1](https://huggingface.co/Laxhar/noobai-XL-1.1/blob/main/NoobAI-XL-v1.1.safetensors) |

## video

| id | purpose | size | licence | commercial output | summary | link |
|---|---|---|---|---|---|---|
| `wan_high` | Wan 2.2 image-to-video, high-noise expert | 14.29 GB | [apache-2.0](https://www.apache.org/licenses/LICENSE-2.0) | yes | Apache-2.0: you may use the model and sell or publish what it generates, keeping the licence notice if you redistribute the weights. | [Comfy-Org/Wan-2.2](https://huggingface.co/Comfy-Org/Wan-2.2/blob/main/split_files/diffusion_models/wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors) |
| `wan_low` | Wan 2.2 image-to-video, low-noise expert | 14.29 GB | [apache-2.0](https://www.apache.org/licenses/LICENSE-2.0) | yes | Apache-2.0: you may use the model and sell or publish what it generates, keeping the licence notice if you redistribute the weights. | [Comfy-Org/Wan-2.2](https://huggingface.co/Comfy-Org/Wan-2.2/blob/main/split_files/diffusion_models/wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors) |
| `lora_high` | LightX2V 4-step speed-up LoRA for the Wan high-noise expert | 1.23 GB | [apache-2.0](https://www.apache.org/licenses/LICENSE-2.0) | yes | Apache-2.0: you may use the model and sell or publish what it generates, keeping the licence notice if you redistribute the weights. | [Comfy-Org/Wan-2.2](https://huggingface.co/Comfy-Org/Wan-2.2/blob/main/split_files/loras/wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors) |
| `lora_low` | LightX2V 4-step speed-up LoRA for the Wan low-noise expert | 1.23 GB | [apache-2.0](https://www.apache.org/licenses/LICENSE-2.0) | yes | Apache-2.0: you may use the model and sell or publish what it generates, keeping the licence notice if you redistribute the weights. | [Comfy-Org/Wan-2.2](https://huggingface.co/Comfy-Org/Wan-2.2/blob/main/split_files/loras/wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors) |
| `umt5` | UMT5-XXL text encoder used by Wan | 6.74 GB | [apache-2.0](https://www.apache.org/licenses/LICENSE-2.0) | yes | Apache-2.0: you may use the model and sell or publish what it generates, keeping the licence notice if you redistribute the weights. | [Comfy-Org/Wan-2.2](https://huggingface.co/Comfy-Org/Wan-2.2/blob/main/split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors) |
| `wan_vae` | Wan 2.1 VAE used by Wan 2.2 video | 254 MB | [apache-2.0](https://www.apache.org/licenses/LICENSE-2.0) | yes | Apache-2.0: you may use the model and sell or publish what it generates, keeping the licence notice if you redistribute the weights. | [Comfy-Org/Wan-2.2](https://huggingface.co/Comfy-Org/Wan-2.2/blob/main/split_files/vae/wan_2.1_vae.safetensors) |

## animegen

| id | purpose | size | licence | commercial output | summary | link |
|---|---|---|---|---|---|---|
| `animegen_high` | AnimeGen anime-tuned image-to-video, high-noise expert | 28.58 GB | [apache-2.0](https://www.apache.org/licenses/LICENSE-2.0) | yes | Apache-2.0: you may use the model and sell or publish what it generates, keeping the licence notice if you redistribute the weights. | [aidealab/AnimeGen-I2V](https://huggingface.co/aidealab/AnimeGen-I2V/blob/main/high_noise.safetensors) |
| `animegen_low` | AnimeGen anime-tuned image-to-video, low-noise expert | 28.58 GB | [apache-2.0](https://www.apache.org/licenses/LICENSE-2.0) | yes | Apache-2.0: you may use the model and sell or publish what it generates, keeping the licence notice if you redistribute the weights. | [aidealab/AnimeGen-I2V](https://huggingface.co/aidealab/AnimeGen-I2V/blob/main/low_noise.safetensors) |

## paint

| id | purpose | size | licence | commercial output | summary | link |
|---|---|---|---|---|---|---|
| `sdxl_base` | General image generation and painting from guides (SDXL 1.0 base; the base the SDXL ControlNets were trained on) | 6.94 GB | [openrail++](https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/blob/main/LICENSE.md) | yes | CreativeML Open RAIL++-M (LICENSE.md in Stability AI's repo): the licensor claims no rights in your outputs, so you may sell or publish them, but the licence's use restrictions apply (no illegal use, harassment, harmful deception, exploiting minors, medical advice and similar). | [stabilityai/stable-diffusion-xl-base-1.0](https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/blob/main/sd_xl_base_1.0.safetensors) |

## paint_dreamshaper

| id | purpose | size | licence | commercial output | summary | link |
|---|---|---|---|---|---|---|
| `dreamshaper_lightning` | Opt-in painterly / fantasy style (SDXL, few-step Lightning: 3-6 steps, CFG 2, DPM++ SDE Karras) | 6.94 GB | [openrail++](https://huggingface.co/Lykon/dreamshaper-xl-lightning) | restricted | Lineage and licence unverified. The Hugging Face card only tags openrail++ (and also tags turbo and lcm); the same file is published on Civitai as DreamShaperXL_Turbo-Lightning, and the author writes there that Turbo cannot be used commercially without Stability AI's permission. Treat outputs as not cleared for commercial use unless you confirm otherwise. | [Lykon/dreamshaper-xl-lightning](https://huggingface.co/Lykon/dreamshaper-xl-lightning/blob/main/DreamShaperXL_Lightning.safetensors) |

## control

| id | purpose | size | licence | commercial output | summary | link |
|---|---|---|---|---|---|---|
| `cn_depth` | SDXL ControlNet: depth map guide (Zoe / MiDaS style depth) | 2.50 GB | [apache-2.0](https://huggingface.co/xinsir/controlnet-depth-sdxl-1.0) | yes | Apache-2.0 (declared on the model card): you may use the model and sell or publish what it generates, keeping the licence notice if you redistribute the weights. | [xinsir/controlnet-depth-sdxl-1.0](https://huggingface.co/xinsir/controlnet-depth-sdxl-1.0/blob/main/diffusion_pytorch_model.safetensors) |
| `cn_canny` | SDXL ControlNet: canny edges / clean line guide | 2.50 GB | [apache-2.0](https://huggingface.co/xinsir/controlnet-canny-sdxl-1.0) | yes | Apache-2.0 (declared on the model card): you may use the model and sell or publish what it generates, keeping the licence notice if you redistribute the weights. | [xinsir/controlnet-canny-sdxl-1.0](https://huggingface.co/xinsir/controlnet-canny-sdxl-1.0/blob/main/diffusion_pytorch_model.safetensors) |
| `cn_openpose` | SDXL ControlNet: OpenPose skeleton guide for figures | 2.50 GB | [apache-2.0](https://huggingface.co/xinsir/controlnet-openpose-sdxl-1.0) | yes | Apache-2.0 (declared on the model card): you may use the model and sell or publish what it generates, keeping the licence notice if you redistribute the weights. | [xinsir/controlnet-openpose-sdxl-1.0](https://huggingface.co/xinsir/controlnet-openpose-sdxl-1.0/blob/main/diffusion_pytorch_model.safetensors) |
| `cn_union` | SDXL ControlNet++ union (ProMax): segmentation, lineart, tile, normal, scribble and more in one model; pick the type with ComfyUI's SetUnionControlNetType node | 2.51 GB | [apache-2.0](https://huggingface.co/xinsir/controlnet-union-sdxl-1.0) | yes | Apache-2.0 (declared on the model card): you may use the model and sell or publish what it generates, keeping the licence notice if you redistribute the weights. | [xinsir/controlnet-union-sdxl-1.0](https://huggingface.co/xinsir/controlnet-union-sdxl-1.0/blob/main/diffusion_pytorch_model_promax.safetensors) |

## upscale

| id | purpose | size | licence | commercial output | summary | link |
|---|---|---|---|---|---|---|
| `realesrgan_x4` | Real-ESRGAN x4plus image upscaler (ComfyUI UpscaleModelLoader); pair with the union ControlNet in tile mode for tiled repaint | 67 MB | [bsd-3-clause](https://github.com/xinntao/Real-ESRGAN/blob/master/LICENSE) | yes | BSD-3-Clause: you may use the model and sell or publish what it produces; keep the copyright notice if you redistribute the weights. | [Comfy-Org/Real-ESRGAN](https://huggingface.co/Comfy-Org/Real-ESRGAN/blob/main/RealESRGAN_x4plus.safetensors) |

## cutout

| id | purpose | size | licence | commercial output | summary | link |
|---|---|---|---|---|---|---|
| `birefnet` | BiRefNet background removal, loaded by ComfyUI's native LoadBackgroundRemovalModel + RemoveBackground nodes (same file as Comfy-Org/BiRefNet birefnet.safetensors) | 444 MB | [mit](https://github.com/ZhengPeng7/BiRefNet/blob/main/LICENSE) | yes | MIT: you may use the model and sell or publish what it produces; keep the copyright notice if you redistribute the weights. | [ZhengPeng7/BiRefNet](https://huggingface.co/ZhengPeng7/BiRefNet/blob/main/model.safetensors) |

## image3d

| id | purpose | size | licence | commercial output | summary | link |
|---|---|---|---|---|---|---|
| `trellis2` | TRELLIS.2 image-to-3D diffusion model (int8, ComfyUI native Trellis2 nodes) | 5.25 GB | [mit](https://github.com/microsoft/TRELLIS.2/blob/main/LICENSE) | yes | MIT (Microsoft TRELLIS.2, repackaged by Comfy-Org): you may use the model and sell or publish the meshes it makes; keep the copyright notice if you redistribute the weights. | [Comfy-Org/TRELLIS.2](https://huggingface.co/Comfy-Org/TRELLIS.2/blob/main/diffusion_models/trellis_2_int8_convrot.safetensors) |
| `trellis2_shape_vae` | TRELLIS.2 structure and shape VAE | 1.10 GB | [mit](https://github.com/microsoft/TRELLIS.2/blob/main/LICENSE) | yes | MIT (Microsoft TRELLIS.2, repackaged by Comfy-Org): you may use the model and sell or publish the meshes it makes; keep the copyright notice if you redistribute the weights. | [Comfy-Org/TRELLIS.2](https://huggingface.co/Comfy-Org/TRELLIS.2/blob/main/vae/trellis_2_shape_vae_bf16.safetensors) |
| `trellis2_texture_vae` | TRELLIS.2 texture VAE | 948 MB | [mit](https://github.com/microsoft/TRELLIS.2/blob/main/LICENSE) | yes | MIT (Microsoft TRELLIS.2, repackaged by Comfy-Org): you may use the model and sell or publish the meshes it makes; keep the copyright notice if you redistribute the weights. | [Comfy-Org/TRELLIS.2](https://huggingface.co/Comfy-Org/TRELLIS.2/blob/main/vae/trellis_2_texture_vae_bf16.safetensors) |
| `dinov3_vitl` | DINOv3 ViT-L image encoder that conditions TRELLIS.2 (ComfyUI CLIPVisionLoader); required by the 3D route | 1.21 GB | [dinov3-license](https://github.com/facebookresearch/dinov3/blob/main/LICENSE.md) | restricted | Meta's DINOv3 License, not MIT (the Comfy-Org repo's MIT tag covers TRELLIS.2, not these weights; Meta's own repo is gated behind accepting this licence). It does not forbid commercial use of what you make, but using the file binds you to Meta's terms: no use by sanctioned parties or for military, weapons, nuclear or espionage purposes, no reverse engineering, pass the licence on if you share the weights, and you indemnify Meta. Also recognised under the file name(s) `dino_v3_L_naf_fp32.safetensors` (same licence). **Manual download** (the installers never fetch it): Not downloaded automatically: Meta gates these weights behind the DINOv3 License, and the installers never bypass a gated repo. Either request access on Meta's repo (https://huggingface.co/facebook/dinov3-vitl16-pretrain-lvd1689m) and follow its terms, or, after reading the DINOv3 License (https://github.com/facebookresearch/dinov3/blob/main/LICENSE.md), fetch ComfyUI's converted redistribution yourself (https://huggingface.co/Comfy-Org/TRELLIS.2, file clip_vision/dino_v3_vit_l.safetensors; ComfyUI's TRELLIS.2 nodes expect this converted file). Put the file at <models dir>/clip_vision/dino_v3_vit_l.safetensors, then record the licence with: comfy license accept dinov3_vitl | [Comfy-Org/TRELLIS.2](https://huggingface.co/Comfy-Org/TRELLIS.2/blob/main/clip_vision/dino_v3_vit_l.safetensors) |

## zimage

| id | purpose | size | licence | commercial output | summary | link |
|---|---|---|---|---|---|---|
| `zimage_turbo` | Opt-in general image model (Z-Image Turbo 6B, int8): full-sentence prompts, readable lettering, 8 steps. No LoRAs or negative prompts; its own ControlNet only | 6.20 GB | [apache-2.0](https://huggingface.co/Comfy-Org/Z-Image-Turbo) | yes | Apache-2.0 (declared on the model card): you may use the model and sell or publish what it generates, keeping the licence notice if you redistribute the weights. | [Comfy-Org/Z-Image-Turbo](https://huggingface.co/Comfy-Org/Z-Image-Turbo/blob/main/split_files/diffusion_models/z_image_turbo_int8_convrot.safetensors) |
| `zimage_text` | Qwen3 4B text encoder used by Z-Image | 5.63 GB | [apache-2.0](https://huggingface.co/Comfy-Org/Z-Image-Turbo) | yes | Apache-2.0 (declared on the model card): you may use the model and sell or publish what it generates, keeping the licence notice if you redistribute the weights. | [Comfy-Org/Z-Image-Turbo](https://huggingface.co/Comfy-Org/Z-Image-Turbo/blob/main/split_files/text_encoders/qwen_3_4b_fp8_mixed.safetensors) |
| `zimage_vae` | VAE used by Z-Image | 335 MB | [apache-2.0](https://huggingface.co/Comfy-Org/Z-Image-Turbo) | yes | Apache-2.0 (declared on the model card): you may use the model and sell or publish what it generates, keeping the licence notice if you redistribute the weights. | [Comfy-Org/Z-Image-Turbo](https://huggingface.co/Comfy-Org/Z-Image-Turbo/blob/main/split_files/vae/ae.safetensors) |
| `cn_zimage` | Z-Image union ControlNet: canny, depth, openpose, hed, scribble and mlsd guides in one model | 6.71 GB | [apache-2.0](https://huggingface.co/alibaba-pai/Z-Image-Turbo-Fun-Controlnet-Union-2.1) | yes | Apache-2.0 (declared on the model card): you may use the model and sell or publish what it generates, keeping the licence notice if you redistribute the weights. | [alibaba-pai/Z-Image-Turbo-Fun-Controlnet-Union-2.1](https://huggingface.co/alibaba-pai/Z-Image-Turbo-Fun-Controlnet-Union-2.1/blob/main/Z-Image-Turbo-Fun-Controlnet-Union-2.1-2602-8steps.safetensors) |

## edit

| id | purpose | size | licence | commercial output | summary | link |
|---|---|---|---|---|---|---|
| `klein_4b` | Edits a picture by instruction, with reference pictures (FLUX.2 klein 4B, 4 steps) | 7.75 GB | [apache-2.0](https://huggingface.co/Comfy-Org/Flux-2-Klein-4B) | yes | Apache-2.0 (declared on the model card): you may use the model and sell or publish what it generates, keeping the licence notice if you redistribute the weights. | [Comfy-Org/Flux-2-Klein-4B](https://huggingface.co/Comfy-Org/Flux-2-Klein-4B/blob/main/split_files/diffusion_models/flux-2-klein-4b.safetensors) |
| `klein_text` | Qwen3 4B text encoder used by FLUX.2 klein | 8.04 GB | [apache-2.0](https://huggingface.co/Comfy-Org/Flux-2-Klein-4B) | yes | Apache-2.0 (declared on the model card): you may use the model and sell or publish what it generates, keeping the licence notice if you redistribute the weights. | [Comfy-Org/Flux-2-Klein-4B](https://huggingface.co/Comfy-Org/Flux-2-Klein-4B/blob/main/split_files/text_encoders/qwen_3_4b.safetensors) |
| `klein_vae` | VAE used by FLUX.2 klein | 336 MB | [apache-2.0](https://huggingface.co/Comfy-Org/Flux-2-Klein-4B) | yes | Apache-2.0 (declared on the model card): you may use the model and sell or publish what it generates, keeping the licence notice if you redistribute the weights. | [Comfy-Org/Flux-2-Klein-4B](https://huggingface.co/Comfy-Org/Flux-2-Klein-4B/blob/main/split_files/vae/flux2-vae.safetensors) |

## video_upscale

| id | purpose | size | licence | commercial output | summary | link |
|---|---|---|---|---|---|---|
| `seedvr2_7b` | Upscales and sharpens a finished clip (SeedVR2 7B, one step) | 8.24 GB | [apache-2.0](https://huggingface.co/Comfy-Org/SeedVR2) | yes | Apache-2.0 (declared on the model card): you may use the model and sell or publish what it produces, keeping the licence notice if you redistribute the weights. | [Comfy-Org/SeedVR2](https://huggingface.co/Comfy-Org/SeedVR2/blob/main/diffusion_models/seedvr2_7b_fp8_e4m3fn.safetensors) |
| `seedvr2_vae` | VAE used by SeedVR2 | 501 MB | [apache-2.0](https://huggingface.co/Comfy-Org/SeedVR2) | yes | Apache-2.0 (declared on the model card): you may use the model and sell or publish what it produces, keeping the licence notice if you redistribute the weights. | [Comfy-Org/SeedVR2](https://huggingface.co/Comfy-Org/SeedVR2/blob/main/vae/seedvr2_ema_vae_fp16.safetensors) |

## Tools

Programs the installer fetches besides models, for the `training` group (LoRA training). Each is
pinned: micromamba by SHA-256, sd-scripts by tag and full git commit, the trainer's Python packages
by exact version. `Install-Stack.ps1 -Plan -Groups training` shows them with sizes before anything
is downloaded. Estimated minimum for training: 12 GB video memory, 32 GB RAM (an estimate, not an upstream figure).

| id | what | version | size | licence | source | pinned by |
|---|---|---|---|---|---|---|
| `micromamba` | Portable conda installer (one .exe, no admin rights). Builds the trainer's own Python 3.10 environment; nothing is installed system-wide. | 2.10.0-0 | ~12 MB | BSD-3-Clause | https://github.com/mamba-org/micromamba-releases/releases/download/2.10.0-0/micromamba-win-64.exe | SHA-256 `f8b4284bd4eb1134122eaf93b3ea6c7be567e596de5829e1a6f478e34e41974a` |
| `sd_scripts` | The LoRA trainer (sdxl_train_network.py). Pinned to v0.12.3, the last release of the previous stable line; the install checks the cloned commit. | v0.12.3 | ~31 MB | Apache-2.0 | https://github.com/kohya-ss/sd-scripts | tag `v0.12.3`, commit `cb70b96858477e716a2096292ab8aab433277f38` |
| `trainer_python` | A separate Python environment at <stack>/training/sd-scripts/env with the pinned PyTorch (CUDA 12.8) and training packages; about 4.9 GB installed plus the download cache. Never ComfyUI's own Python. | 3.10 | ~7.00 GB | per package: BSD-3-Clause, Apache-2.0, MIT | https://conda-forge.org (Python, via micromamba), https://download.pytorch.org/whl/cu128 (torch, torchvision) and https://pypi.org (the rest) | exact versions: `torch==2.11.0+cu128`, `torchvision==0.26.0+cu128`, `transformers==5.17.0`, `diffusers==0.40.0`, `accelerate==1.15.0`, `bitsandbytes==0.50.2` |

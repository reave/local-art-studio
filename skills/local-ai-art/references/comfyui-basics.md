# ComfyUI basics for this skill

What you need to know to read or extend the skill's graphs, or to run a custom workflow. Day-to-day, use `comfy.ps1` and never talk to ComfyUI directly (last section).

## Contents

- Graphs and the API format
- Queue and history
- Where files live
- Node names this skill's graph builder uses
- Size rules
- Reading `/object_info`
- Why everything goes through `comfy.ps1`

## Graphs and the API format

ComfyUI runs a **graph** of nodes. Two JSON forms exist:
- The **editor format** (what the browser UI saves) holds positions, links and widget values. It is for people.
- The **API format** is what gets queued. It is a plain object: node id (a string) to `{"class_type", "inputs"}`. An input is either a value (`"steps": 30`) or a link `[source_node_id, output_index]`.

```json
{
  "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "sd_xl_base_1.0.safetensors"}},
  "2": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["1", 1], "text": "a lighthouse at dusk"}}
}
```

`["1", 1]` means "output number 1 (the CLIP) of node 1". Node ids need not be in order. Add `"_meta": {"title": "..."}` to every node you write so the graph is readable if someone drags it into the editor. To get an API-format file from the editor, use "Save (API Format)" (enable dev mode options in the settings if the entry is missing). `comfy.ps1 run FILE.json` runs one (`--set NODE.INPUT=VALUE` to change a value, `--upload NODE.INPUT=FILE` to stage an image into a `LoadImage` node).

## Queue and history

ComfyUI listens on `127.0.0.1:<port>` (default 8188, the `port` in the profile). The skill uses these endpoints:

| Call | What |
|---|---|
| `POST /prompt` with `{"prompt": <graph>, "client_id": "<uuid>"}` | Queue a graph. Returns `prompt_id`. A graph with a bad node or input is refused with 400 and a message that names the node. `"front": true` queues ahead of other jobs. |
| `GET /history/<prompt_id>` | Empty until the job finishes; then its status and outputs (file names and sub-folders). |
| `GET /queue` | What is running and pending. Other sessions share it. |
| `GET /system_stats` | Video memory, RAM and the devices. |
| `POST /free` | Unload models and free memory. |
| `GET /object_info`, `GET /object_info/<NodeClass>` | What every node accepts (below). |

Jobs run one at a time, in order. Outputs land in `<ComfyUI>\output\<filename_prefix folder>\`; the skill uses the prefix `claude/...` and then copies the files to `--out`.

## Where files live

```
<stack>\models\
  checkpoints\        sd_xl_base_1.0, NoobAI-XL ...   (CheckpointLoaderSimple)
  diffusion_models\   Wan, TRELLIS.2 ...              (UNETLoader)
  loras\  text_encoders\  vae\
  controlnet\         the xinsir SDXL ControlNets     (ControlNetLoader)
  upscale_models\     Real-ESRGAN                     (UpscaleModelLoader)
  background_removal\ BiRefNet                        (LoadBackgroundRemovalModel)
  clip_vision\        the DINOv3 encoder, placed by hand (CLIPVisionLoader)
<stack>\ComfyUI_windows_portable\ComfyUI\
  extra_model_paths.yaml   points ComfyUI at <stack>\models (its base_path)
  input\claude\            images the skill staged for LoadImage
  output\claude\           what ComfyUI saved
```

The catalogue (`assets\models.json`) gives each model's `dest` under `models\`. A loader node names a file by its base name only (`"ckpt_name": "sd_xl_base_1.0.safetensors"`). A new `.safetensors` in the right folder is found on the next prompt without restarting ComfyUI. If `extra_model_paths.yaml` still points at an old drive after a move, models vanish from `status` (`references/setup.md`, "Moving the stack").

## Node names this skill's graph builder uses

`scripts\lart_art\graphs.py` builds these graphs; every id and class name below is in that file.

| Command | Nodes |
|---|---|
| `txt2img`, `img2img`, `repaint`, `batch` (`build_image`) | `CheckpointLoaderSimple`, `CLIPTextEncode` (positive and negative), `EmptyLatentImage`, `KSampler`, `VAEDecode`, `SaveImage` |
| ...with an init image | `LoadImage`, `ImageScale` (to the canvas), `VAEEncode`; a second image: `ImageBlend` |
| ...with `--mask` | `ImageToMask` (red channel), `SetLatentNoiseMask` |
| ...with `--control` | `LoadImage`, `ControlNetLoader`, `ControlNetApplyAdvanced`; for `cn_union` also `SetUnionControlNetType` |
| ...with `--hires` | `ImageScaleBy`, `VAEEncode`, a second `KSampler` and `VAEDecode`; with a mask too, the mask is scaled by the same factor (`ImageScaleBy`, `ImageToMask`) and a second `SetLatentNoiseMask` keeps the hi-res pass to the masked part |
| `upscale` | `LoadImage`, `UpscaleModelLoader`, `ImageUpscaleWithModel`, `SaveImage` |
| `cutout` | `LoadImage`, `LoadBackgroundRemovalModel`, `RemoveBackground`, `InvertMask`, `JoinImageWithAlpha`, `SaveImage` |
| `image3d` | `LoadImage`, `InvertMask`, `ImageCropToMask`, `CLIPVisionLoader`, `Trellis2Conditioning`, `UNETLoader`, `EmptyTrellis2LatentStructure`, `CFGOverride`, `RescaleCFG`, `ModelSamplingSD3`, `KSampler`, `VAELoader`, `VaeDecodeStructureTrellis2`, `Trellis2ShapeStage`, `Trellis2UpsampleStage`, `VaeDecodeShapeTrellis`, `Trellis2TextureStage`, `VaeDecodeTextureTrellis`, `DecimateMesh`, `MeshSmoothNormals`, `PaintMesh`, `MeshToFile3D`, `SaveGLB` |
| `animate` | The bundled files `assets\workflows\wan22_i2v_4step.json` and `wan22_flf2v_loop.json`; `txt2img` and `img2img` with no new flag and `noobai` use the bundled `anime_*_noobai.json`. `comfy.py` sets values by node id, so **do not renumber nodes in the bundled workflows** (other projects call `run` on them). |

Two details that trip people up: `RemoveBackground` outputs the **foreground** as a mask, while `JoinImageWithAlpha` wants alpha = 1 - mask, hence the `InvertMask` between them; and `LoadImage`'s MASK output is `1 - alpha`, hence the `InvertMask` in front of `ImageCropToMask` in the 3D graph.

## Size rules

The skill does not use one rule everywhere; these are the real ones, from the code:

| Command | Rule |
|---|---|
| `txt2img` | `--size` is rounded to the nearest multiple of 16 (minimum 16). |
| `img2img` | The size is the `--image` size, rounded to a multiple of 16. The init image is scaled to it. |
| `animate` | `--size`, or the image's shape at about `--area` pixels, rounded to a multiple of 16. |
| `batch` | Each job's `size` must be at least 64 and a multiple of 8, and is used as written (no rounding). |
| `repaint`, `repaint-sprite` | Tiles and the sprite are sent to the model at a multiple of 8, then resized back to the exact size; the output keeps the source size times `--scale`. |

SDXL models like about 1 MP at a multiple of 16 (832x1216, 1216x832, 1024x1024). Guides are not resized by the skill (`references/guided-3d.md`).

## Reading `/object_info`

`/object_info/<NodeClass>` is how you find a node's exact input names and legal values, so a graph you write by hand does not guess:

```powershell
$info = Invoke-RestMethod 'http://127.0.0.1:8188/object_info/SetUnionControlNetType'
$info.SetUnionControlNetType.input.required | ConvertTo-Json -Depth 6
```

- `input.required` and `input.optional` list each input by name. A value is `[type, {options}]`.
- For a choice, the first element is a list of the allowed strings (or, in newer nodes, `"COMBO"` with the list under `options`). `type` on `SetUnionControlNetType` shows the exact strings `graphs.py` maps its short names onto.
- For a file input (`ckpt_name`, `control_net_name`), the list is the files ComfyUI can see right now: the quickest way to check a model is in the right folder.
- `output` and `output_name` give the output slots, in the index order a link `["id", index]` uses.

A node name missing from `/object_info` means that ComfyUI version lacks the node (the TRELLIS.2 and background-removal nodes are recent). `status` prints the version.

## Why everything goes through `comfy.ps1`

`comfy.ps1` finds the stack's own Python from the profile and runs `comfy.py`. Going around it (a hand-written `POST /prompt`, or a ComfyUI MCP tool) loses what it does:
- **The licence gate.** Every graph it submits has its loader nodes matched to the catalogue, and a restricted model that the user has not accepted stops the command with exit code 5. A direct call skips this check.
- **Staging.** An input image is copied into `input\claude\` under a unique prefix (`<8 hex>_<name>`), so two guides named `depth.png` from different folders never overwrite each other.
- **Outputs.** Results are copied to `--out` and reported as `output <path>` lines, instead of sitting under ComfyUI's own numbered names.
- **Sizes and limits.** It snaps sizes to what the models want, refuses runaway sizes (upscale or repaint over 200 megapixels), and turns a 400 rejection into a message that names the node.
- **The shared GPU.** `status` shows other GPU apps and the queue; `free` and `stop` refuse while jobs are queued.

Use `comfy.ps1 run` for a workflow the commands do not cover; it still applies the licence check after your `--set` edits.

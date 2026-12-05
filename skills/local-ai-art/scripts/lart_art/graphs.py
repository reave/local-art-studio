"""ComfyUI API-format graph builder for the image commands (txt2img / img2img with ControlNets, masks, hi-res).

Graphs are plain dicts with string node ids, shaped like the reference batch runner's graph(). Inputs named
init / init2 / mask / controls[i]["image"] are ALREADY-STAGED ComfyUI input names (comfy.stage_input does that).
No network, no GPU: building a graph only needs the catalogue.
"""

# Short names for SetUnionControlNetType's `type` options (ComfyUI comfy/cldm/control_types.py, v0.46.0).
UNION_TYPES = {
    "auto": "auto",
    "openpose": "openpose",
    "depth": "depth",
    "scribble": "hed/pidi/scribble/ted",
    "hed": "hed/pidi/scribble/ted",
    "canny": "canny/lineart/anime_lineart/mlsd",
    "lineart": "canny/lineart/anime_lineart/mlsd",
    "mlsd": "canny/lineart/anime_lineart/mlsd",
    "normal": "normal",
    "segment": "segment",
    "tile": "tile",
    "repaint": "repaint",
}

UNION_MODEL_IDS = ("cn_union",)

# A registered LoRA's strength when neither the command line nor the job gives one.
DEFAULT_LORA_STRENGTH = 0.85

# Used when a catalogue checkpoint has no `sampling` block (a generic SDXL setting).
FALLBACK_SAMPLING = {"steps": 30, "cfg": 6.0, "sampler": "dpmpp_2m", "scheduler": "karras"}


def union_type(name):
    """Resolve a short or full union-type name to the node's option string; ValueError if unknown."""
    key = str(name).strip()
    if key in UNION_TYPES:
        return UNION_TYPES[key]
    if key in UNION_TYPES.values():
        return key
    raise ValueError(f"unknown union ControlNet type '{name}' (use one of: {', '.join(UNION_TYPES)})")


def entry(catalogue, model_id, what):
    m = next((m for m in catalogue.get("models", []) if m.get("id") == model_id), None)
    if m is None:
        ids = ", ".join(x["id"] for x in catalogue.get("models", []) if x.get("kind") == what)
        raise ValueError(f"unknown {what} '{model_id}' (catalogue {what}s: {ids or 'none'})")
    if m.get("kind") != what:
        raise ValueError(f"'{model_id}' is a {m.get('kind')}, not a {what}")
    return m


def _basename(dest):
    return dest.replace("\\", "/").rsplit("/", 1)[-1]


def lora_file(name, file=None):
    """The `lora_name` ComfyUI's LoraLoader takes for a registered LoRA: its path relative to the models loras
    folder. ComfyUI lists those with the OS separator (a backslash on Windows). `file` names one checkpoint
    inside the LoRA's folder (the eval grid); the default is the LoRA's own <name>.safetensors."""
    return f"{name}\\{file or name + '.safetensors'}"


def node_ids(graph, class_type):
    """Ids of every node of a class, in numeric id order (test helper)."""
    return sorted((k for k, n in graph.items() if n.get("class_type") == class_type),
                  key=lambda k: (len(k), k))


def build_image(model_id, prompt, negative, size, seed, *, init=None, denoise=1.0, init2=None, blend=0.5,
                mask=None, controls=(), hires=0.0, hires_denoise=0.4, steps=None, cfg=None, catalogue,
                filename_prefix="claude/image", loras=()):
    ck = entry(catalogue, model_id, "checkpoint")
    s = {**FALLBACK_SAMPLING, **(ck.get("sampling") or {})}
    steps = int(steps if steps is not None else s["steps"])
    cfg = float(cfg if cfg is not None else s["cfg"])
    w, h = int(size[0]), int(size[1])
    if init2 and not init:
        raise ValueError("init2 needs init (the image it is blended with)")
    if mask and not init:
        raise ValueError("a mask needs a source image (init): the mask says which part of it to repaint")

    g = {
        "1": {"class_type": "CheckpointLoaderSimple", "_meta": {"title": "Checkpoint"},
              "inputs": {"ckpt_name": _basename(ck["dest"])}},
        "2": {"class_type": "CLIPTextEncode", "_meta": {"title": "Positive"},
              "inputs": {"clip": ["1", 1], "text": prompt}},
        "3": {"class_type": "CLIPTextEncode", "_meta": {"title": "Negative"},
              "inputs": {"clip": ["1", 1], "text": negative}},
    }
    pos, neg = ["2", 0], ["3", 0]

    for k, c in enumerate(controls or ()):
        cm = entry(catalogue, c["model"], "controlnet")
        li, lo, ld, ap = f"10{k}", f"11{k}", f"12{k}", f"13{k}"
        g[li] = {"class_type": "LoadImage", "_meta": {"title": f"Control image {k}"}, "inputs": {"image": c["image"]}}
        g[lo] = {"class_type": "ControlNetLoader", "_meta": {"title": f"ControlNet {k}"},
                 "inputs": {"control_net_name": _basename(cm["dest"])}}
        cn = [lo, 0]
        utype = c.get("type")
        if cm["id"] in UNION_MODEL_IDS:
            g[ld] = {"class_type": "SetUnionControlNetType", "_meta": {"title": f"Union type {k}"},
                     "inputs": {"control_net": cn, "type": union_type(utype or "auto")}}
            cn = [ld, 0]
        elif utype:
            raise ValueError(f"a ControlNet type only applies to the union model, not '{cm['id']}'")
        g[ap] = {"class_type": "ControlNetApplyAdvanced", "_meta": {"title": f"Apply ControlNet {k}"},
                 "inputs": {"positive": pos, "negative": neg, "control_net": cn, "image": [li, 0],
                            "strength": float(c.get("strength", 0.6)), "start_percent": 0.0,
                            "end_percent": float(c.get("end", 0.6)), "vae": ["1", 2]}}
        pos, neg = [ap, 0], [ap, 1]

    if init:
        g["40"] = {"class_type": "LoadImage", "_meta": {"title": "Init"}, "inputs": {"image": init}}
        g["41"] = {"class_type": "ImageScale", "_meta": {"title": "Init to canvas"},
                   "inputs": {"image": ["40", 0], "upscale_method": "lanczos", "width": w, "height": h, "crop": "center"}}
        img = ["41", 0]
        if init2:
            g["42"] = {"class_type": "LoadImage", "_meta": {"title": "Init B"}, "inputs": {"image": init2}}
            g["43"] = {"class_type": "ImageScale", "_meta": {"title": "Init B to canvas"},
                       "inputs": {"image": ["42", 0], "upscale_method": "lanczos", "width": w, "height": h, "crop": "center"}}
            g["44"] = {"class_type": "ImageBlend", "_meta": {"title": "Blend A+B"},
                       "inputs": {"image1": ["41", 0], "image2": ["43", 0], "blend_factor": float(blend),
                                  "blend_mode": "normal"}}
            img = ["44", 0]
        g["45"] = {"class_type": "VAEEncode", "_meta": {"title": "Encode init"}, "inputs": {"pixels": img, "vae": ["1", 2]}}
        latent, den = ["45", 0], float(denoise)
        if mask:  # white = repaint; the unmasked part of the latent is kept
            g["46"] = {"class_type": "LoadImage", "_meta": {"title": "Mask"}, "inputs": {"image": mask}}
            g["47"] = {"class_type": "ImageScale", "_meta": {"title": "Mask to canvas"},
                       "inputs": {"image": ["46", 0], "upscale_method": "lanczos", "width": w, "height": h, "crop": "center"}}
            g["48"] = {"class_type": "ImageToMask", "_meta": {"title": "Mask from red"},
                       "inputs": {"image": ["47", 0], "channel": "red"}}
            g["49"] = {"class_type": "SetLatentNoiseMask", "_meta": {"title": "Masked latent"},
                       "inputs": {"samples": ["45", 0], "mask": ["48", 0]}}
            latent = ["49", 0]
    else:
        g["20"] = {"class_type": "EmptyLatentImage", "_meta": {"title": "Canvas"},
                   "inputs": {"width": w, "height": h, "batch_size": 1}}
        latent, den = ["20", 0], 1.0

    g["6"] = {"class_type": "KSampler", "_meta": {"title": "Base pass"},
              "inputs": {"model": ["1", 0], "positive": pos, "negative": neg, "latent_image": latent, "seed": int(seed),
                         "steps": steps, "cfg": cfg, "sampler_name": s["sampler"], "scheduler": s["scheduler"],
                         "denoise": den}}
    g["7"] = {"class_type": "VAEDecode", "_meta": {"title": "Decode"}, "inputs": {"samples": ["6", 0], "vae": ["1", 2]}}
    last = ["7", 0]

    if hires and hires > 1:
        g["30"] = {"class_type": "ImageScaleBy", "_meta": {"title": "Upscale"},
                   "inputs": {"image": ["7", 0], "upscale_method": "lanczos", "scale_by": float(hires)}}
        g["31"] = {"class_type": "VAEEncode", "_meta": {"title": "Encode upscaled"},
                   "inputs": {"pixels": ["30", 0], "vae": ["1", 2]}}
        hi_latent = ["31", 0]
        if mask:  # the second pass repaints only the masked part too; the mask is scaled by the same factor
            g["34"] = {"class_type": "ImageScaleBy", "_meta": {"title": "Mask to hi-res"},
                       "inputs": {"image": ["47", 0], "upscale_method": "lanczos", "scale_by": float(hires)}}
            g["35"] = {"class_type": "ImageToMask", "_meta": {"title": "Hi-res mask from red"},
                       "inputs": {"image": ["34", 0], "channel": "red"}}
            g["36"] = {"class_type": "SetLatentNoiseMask", "_meta": {"title": "Masked hi-res latent"},
                       "inputs": {"samples": ["31", 0], "mask": ["35", 0]}}
            hi_latent = ["36", 0]
        g["32"] = {"class_type": "KSampler", "_meta": {"title": "Hi-res pass"},
                   "inputs": {"model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": hi_latent,
                              "seed": int(seed), "steps": max(1, round(steps * 0.8)), "cfg": cfg,
                              "sampler_name": s["sampler"], "scheduler": s["scheduler"],
                              "denoise": float(hires_denoise)}}
        g["33"] = {"class_type": "VAEDecode", "_meta": {"title": "Decode hi-res"},
                   "inputs": {"samples": ["32", 0], "vae": ["1", 2]}}
        last = ["33", 0]

    g["8"] = {"class_type": "SaveImage", "_meta": {"title": "Save"},
              "inputs": {"images": last, "filename_prefix": filename_prefix}}
    if loras:
        _add_loras(g, loras)
    return g


def _add_loras(g, loras):
    """Chain one LoraLoader per LoRA between the checkpoint loader and everything that takes its MODEL or CLIP: both
    KSamplers (base and hi-res pass) and both CLIPTextEncodes. The new nodes take ids above the current maximum, so
    every existing id stays where it was. Each loras item is {"name", "strength"?, "file"?}: strength_model = strength_clip."""
    top = max(int(k) for k in g if k.isdigit())
    model, clip = ["1", 0], ["1", 1]
    for k, lo in enumerate(loras):
        nid = str(top + 1 + k)
        g[nid] = {"class_type": "LoraLoader", "_meta": {"title": f"LoRA {k}: {lo['name']}"},
                  "inputs": {"model": model, "clip": clip, "lora_name": lora_file(lo["name"], lo.get("file")),
                             "strength_model": float(lo.get("strength", DEFAULT_LORA_STRENGTH)),
                             "strength_clip": float(lo.get("strength", DEFAULT_LORA_STRENGTH))}}
        model, clip = [nid, 0], [nid, 1]
    for n in g.values():
        if n["class_type"] == "CLIPTextEncode":
            n["inputs"]["clip"] = clip
        elif n["class_type"] == "KSampler":
            n["inputs"]["model"] = model


# ---------------------------------------------------------------- upscale, cutout, image3d
# Node classes and sources (checked against the local ComfyUI v0.46.0 source, comfy_extras/, on 2026-11-27):
#   upscale  LoadImage, UpscaleModelLoader(model_name), ImageUpscaleWithModel(upscale_model, image), SaveImage
#            (nodes.py, nodes_upscale_model.py).
#   cutout   LoadBackgroundRemovalModel(bg_removal_name) and RemoveBackground(bg_removal_model, image -> MASK)
#            from nodes_bg_removal.py: the mask is the FOREGROUND (sigmoid, 1 = keep). JoinImageWithAlpha
#            (nodes_compositing.py) computes alpha = 1 - mask, so InvertMask goes between them. That is the same
#            wiring as ComfyUI's own blueprint "Remove Background (BiRefNet)".
#   image3d  Comfy-Org/workflow_templates, templates/3d_pixal3d_trellis2_image_to_model.json, read at commit
#            e0f557447323530e50be99fc3b2208a275d9ae78 (2026-11-22). The template carries a Pixal3D branch and a
#            TRELLIS.2 branch behind one switch; only the TRELLIS.2 branch is used here (no MoGe, no Pixal3D).
#            Same nodes, widget values and wiring as that branch: Trellis2Conditioning, EmptyTrellis2LatentStructure,
#            VaeDecodeStructureTrellis2, Trellis2ShapeStage, Trellis2UpsampleStage, Trellis2TextureStage,
#            VaeDecodeShapeTrellis, VaeDecodeTextureTrellis (nodes_trellis2.py), CFGOverride, RescaleCFG,
#            ModelSamplingSD3, KSampler, then DecimateMesh, MeshSmoothNormals, PaintMesh, MeshToFile3D
#            (nodes_mesh_postprocess.py, nodes_save_3d.py) and SaveGLB. The template's RemeshMesh step is left out
#            (its sign_mode is a nested DynamicCombo that API-format JSON cannot take safely); DecimateMesh
#            alone brings the mesh to 700k faces. The template's UV-unwrap / texture-bake chain is left out too:
#            PaintMesh gives vertex colours, which is the template's own simple output (its node 282).
UPSCALE_CLASSES = ("LoadImage", "UpscaleModelLoader", "ImageUpscaleWithModel", "SaveImage")
CUTOUT_CLASSES = ("LoadImage", "LoadBackgroundRemovalModel", "RemoveBackground", "InvertMask",
                  "JoinImageWithAlpha", "SaveImage")
IMAGE3D_CLASSES = ("LoadImage", "InvertMask", "ImageCropToMask", "CLIPVisionLoader", "Trellis2Conditioning",
                   "UNETLoader", "EmptyTrellis2LatentStructure", "CFGOverride", "RescaleCFG", "ModelSamplingSD3",
                   "KSampler", "VAELoader", "VaeDecodeStructureTrellis2", "Trellis2ShapeStage",
                   "Trellis2UpsampleStage", "VaeDecodeShapeTrellis", "Trellis2TextureStage",
                   "VaeDecodeTextureTrellis", "DecimateMesh", "MeshSmoothNormals", "PaintMesh", "MeshToFile3D",
                   "SaveGLB")


def build_upscale(image, model_id="realesrgan_x4", *, catalogue, filename_prefix="claude/upscale"):
    """LoadImage -> UpscaleModelLoader -> ImageUpscaleWithModel -> SaveImage. `image` is an already-staged input name."""
    m = entry(catalogue, model_id, "upscale")
    return {
        "1": {"class_type": "LoadImage", "_meta": {"title": "Image"}, "inputs": {"image": image}},
        "2": {"class_type": "UpscaleModelLoader", "_meta": {"title": "Upscale model"},
              "inputs": {"model_name": _basename(m["dest"])}},
        "3": {"class_type": "ImageUpscaleWithModel", "_meta": {"title": "Upscale"},
              "inputs": {"upscale_model": ["2", 0], "image": ["1", 0]}},
        "4": {"class_type": "SaveImage", "_meta": {"title": "Save"},
              "inputs": {"images": ["3", 0], "filename_prefix": filename_prefix}},
    }


def build_cutout(image, model_id="birefnet", *, catalogue, filename_prefix="claude/cutout"):
    """BiRefNet background removal -> RGBA PNG (the foreground mask becomes the alpha channel)."""
    m = entry(catalogue, model_id, "cutout")
    return {
        "1": {"class_type": "LoadImage", "_meta": {"title": "Image"}, "inputs": {"image": image}},
        "2": {"class_type": "LoadBackgroundRemovalModel", "_meta": {"title": "Background removal model"},
              "inputs": {"bg_removal_name": _basename(m["dest"])}},
        "3": {"class_type": "RemoveBackground", "_meta": {"title": "Foreground mask"},
              "inputs": {"bg_removal_model": ["2", 0], "image": ["1", 0]}},
        "4": {"class_type": "InvertMask", "_meta": {"title": "Mask to alpha"}, "inputs": {"mask": ["3", 0]}},
        "5": {"class_type": "JoinImageWithAlpha", "_meta": {"title": "Image + alpha"},
              "inputs": {"image": ["1", 0], "alpha": ["4", 0]}},
        "6": {"class_type": "SaveImage", "_meta": {"title": "Save"},
              "inputs": {"images": ["5", 0], "filename_prefix": filename_prefix}},
    }


def build_image3d(image, catalogue, *, encoder_id="dinov3_vitl", encoder_file=None, filename_prefix="claude/model"):
    """Native TRELLIS.2 image -> GLB (vertex-coloured mesh). `image` is a staged RGBA cut-out: its alpha is the
    subject mask. `encoder_file` names the DINOv3 file actually installed (its dest name or an alias)."""
    unet = entry(catalogue, "trellis2", "image_to_3d")
    shape_vae = entry(catalogue, "trellis2_shape_vae", "vae")
    tex_vae = entry(catalogue, "trellis2_texture_vae", "vae")
    enc = entry(catalogue, encoder_id, "image_to_3d")

    def ks(model, pos, neg, latent, seed, steps, cfg, sampler, scheduler, title):
        return {"class_type": "KSampler", "_meta": {"title": title},
                "inputs": {"model": model, "positive": pos, "negative": neg, "latent_image": latent, "seed": seed,
                           "steps": steps, "cfg": cfg, "sampler_name": sampler, "scheduler": scheduler,
                           "denoise": 1.0}}

    return {
        "1": {"class_type": "LoadImage", "_meta": {"title": "Cut-out"}, "inputs": {"image": image}},
        # LoadImage's MASK is 1 - alpha; the crop wants the subject as 1
        "2": {"class_type": "InvertMask", "_meta": {"title": "Alpha as mask"}, "inputs": {"mask": ["1", 1]}},
        "3": {"class_type": "ImageCropToMask", "_meta": {"title": "Crop to subject"},
              "inputs": {"images": ["1", 0], "masks": ["2", 0], "width": 1024, "height": 1024, "pad_factor": 1.1,
                         "grow_mask": 0, "background": "#000000"}},
        "4": {"class_type": "CLIPVisionLoader", "_meta": {"title": "DINOv3 encoder"},
              "inputs": {"clip_name": encoder_file or _basename(enc["dest"])}},
        "5": {"class_type": "Trellis2Conditioning", "_meta": {"title": "Conditioning"},
              "inputs": {"clip_vision_model": ["4", 0], "image": ["3", 0]}},
        "6": {"class_type": "UNETLoader", "_meta": {"title": "TRELLIS.2"},
              "inputs": {"unet_name": _basename(unet["dest"]), "weight_dtype": "default"}},
        "10": {"class_type": "EmptyTrellis2LatentStructure", "_meta": {"title": "Structure latent"},
               "inputs": {"batch_size": 1}},
        "11": {"class_type": "CFGOverride", "_meta": {"title": "CFG override (structure)"},
               "inputs": {"model": ["6", 0], "cfg": 1.0, "start_percent": 0.667, "end_percent": 1.0}},
        "12": {"class_type": "RescaleCFG", "_meta": {"title": "Rescale CFG (structure)"},
               "inputs": {"model": ["11", 0], "multiplier": 0.7}},
        "13": {"class_type": "ModelSamplingSD3", "_meta": {"title": "Sampling shift"},
               "inputs": {"model": ["12", 0], "shift": 5.0}},
        "14": ks(["13", 0], ["5", 0], ["5", 1], ["10", 0], 56, 12, 7.5, "euler", "normal", "Structure"),
        "15": {"class_type": "VAELoader", "_meta": {"title": "Shape VAE"},
               "inputs": {"vae_name": _basename(shape_vae["dest"])}},
        "16": {"class_type": "VaeDecodeStructureTrellis2", "_meta": {"title": "Decode structure"},
               "inputs": {"samples": ["14", 0], "vae": ["15", 0], "resolution": "32"}},
        "17": {"class_type": "Trellis2ShapeStage", "_meta": {"title": "Shape stage"},
               "inputs": {"positive": ["5", 0], "negative": ["5", 1], "voxel": ["16", 0]}},
        "18": {"class_type": "CFGOverride", "_meta": {"title": "CFG override (shape)"},
               "inputs": {"model": ["6", 0], "cfg": 1.0, "start_percent": 0.769, "end_percent": 1.0}},
        "19": {"class_type": "RescaleCFG", "_meta": {"title": "Rescale CFG (shape)"},
               "inputs": {"model": ["18", 0], "multiplier": 0.5}},
        "20": ks(["19", 0], ["17", 0], ["17", 1], ["17", 2], 42, 20, 7.5, "euler", "normal", "Shape"),
        "21": {"class_type": "Trellis2UpsampleStage", "_meta": {"title": "Upsample shape"},
               "inputs": {"positive": ["17", 0], "negative": ["17", 1], "shape_latent": ["20", 0],
                          "vae": ["15", 0], "target_resolution": 1536}},
        "22": ks(["19", 0], ["21", 0], ["21", 1], ["21", 2], 42, 12, 7.5, "euler", "simple", "Shape hi-res"),
        "23": {"class_type": "VaeDecodeShapeTrellis", "_meta": {"title": "Decode shape"},
               "inputs": {"samples": ["22", 0], "vae": ["15", 0]}},
        "24": {"class_type": "Trellis2TextureStage", "_meta": {"title": "Texture stage"},
               "inputs": {"positive": ["21", 0], "negative": ["21", 1], "shape_latent": ["22", 0]}},
        "25": ks(["6", 0], ["24", 0], ["24", 1], ["24", 2], 43, 12, 1.0, "euler", "normal", "Texture"),
        "26": {"class_type": "VAELoader", "_meta": {"title": "Texture VAE"},
               "inputs": {"vae_name": _basename(tex_vae["dest"])}},
        "27": {"class_type": "VaeDecodeTextureTrellis", "_meta": {"title": "Decode texture"},
               "inputs": {"samples": ["25", 0], "vae": ["26", 0], "shape_subdivides": ["23", 1]}},
        "28": {"class_type": "DecimateMesh", "_meta": {"title": "Decimate"},
               "inputs": {"mesh": ["23", 0], "target_face_count": 700000, "placement_mode": "midpoint"}},
        "29": {"class_type": "MeshSmoothNormals", "_meta": {"title": "Smooth normals"},
               "inputs": {"mesh": ["28", 0], "crease_angle": 180.0}},
        "30": {"class_type": "PaintMesh", "_meta": {"title": "Paint mesh"},
               "inputs": {"mesh": ["29", 0], "voxel_colors": ["27", 0]}},
        "31": {"class_type": "MeshToFile3D", "_meta": {"title": "Mesh to GLB"}, "inputs": {"mesh": ["30", 0]}},
        "32": {"class_type": "SaveGLB", "_meta": {"title": "Save GLB"},
               "inputs": {"mesh": ["31", 0], "filename_prefix": filename_prefix}},
    }

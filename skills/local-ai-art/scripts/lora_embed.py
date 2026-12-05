"""Embed images with DINOv3 on the CPU and save the L2-normalised vectors as one .npy file.

Runs in the LoRA trainer's own Python (torch + transformers; never ComfyUI's), started by lart_art.lora.gate as
    <trainer python> -B -I -X utf8 lora_embed.py --model DIR --list FILE --out OUT.npy
DIR is a Hugging Face-format DINOv3 folder (Meta's official layout), FILE a text file with one image path per line.
Nothing is written but OUT. Ported from an earlier use's gate script: AutoModel + AutoImageProcessor, pooler_output
(else the CLS token). The gate hides the GPU (CUDA_VISIBLE_DEVICES=''): a training or generation run owns it.
"""
import argparse
import os
import sys

BATCH = 8


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--list", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    import numpy as np
    import torch
    from PIL import Image
    from transformers import AutoImageProcessor, AutoModel

    with open(a.list, encoding="utf-8") as f:
        paths = [line.strip() for line in f if line.strip()]
    torch.set_num_threads(max(4, (os.cpu_count() or 8) // 2))
    proc = AutoImageProcessor.from_pretrained(a.model)
    model = AutoModel.from_pretrained(a.model).eval()
    out = []
    with torch.no_grad():
        for i in range(0, len(paths), BATCH):
            ims = []
            for p in paths[i:i + BATCH]:
                with Image.open(p) as im:
                    ims.append(im.convert("RGB"))
            o = model(**proc(images=ims, return_tensors="pt"))
            v = o.pooler_output if getattr(o, "pooler_output", None) is not None else o.last_hidden_state[:, 0]
            out.append(torch.nn.functional.normalize(v, dim=-1).float().numpy())
    arr = np.concatenate(out) if out else np.zeros((0, 1024), np.float32)
    np.save(a.out, arr)
    print(f"embedded {len(paths)} image(s) -> {arr.shape}")


if __name__ == "__main__":
    sys.exit(main())

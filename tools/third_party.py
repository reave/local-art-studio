"""Write THIRD-PARTY.md (licence notices for the share) from local-ai-art's model catalogue.

Usage: python tools/third_party.py            (rewrites THIRD-PARTY.md at the repo root)
       python tools/third_party.py --check    (exit 1 if the file on disk is out of date)

Every model in skills/local-ai-art/assets/models.json gets a row: name, source URL, licence,
commercial output and size. The catalogue's own tools and Python packages (the LoRA trainer
and OpenCV) follow. The small table EXTRA_TOOLS below is kept by hand: programs and packages
that are not catalogue models. Each row records the page its licence was read from; a row
marked "unverified" has not been checked against the official page.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATALOGUE = ROOT / "skills" / "local-ai-art" / "assets" / "models.json"
OUT = ROOT / "THIRD-PARTY.md"

# (name, what it is and where this share uses it, licence, licence page, status)
# status "checked 2026-11-29" means the licence page was read on that date; "unverified" means it was not.
EXTRA_TOOLS = [
    ("ComfyUI", "The image, video and 3D engine. Downloaded as the portable Windows build from GitHub.",
     "GPL-3.0", "https://github.com/comfyanonymous/ComfyUI/blob/master/LICENSE", "checked 2026-11-29"),
    ("Python (the interpreter inside ComfyUI's portable build, and the one used for tabletop-maps)",
     "Runs ComfyUI and the tabletop-maps tools.",
     "PSF License 2", "https://docs.python.org/3/license.html", "checked 2026-11-29"),
    ("huggingface_hub, hf_xet",
     "PyPI packages inside ComfyUI's Python that download the models from Hugging Face.",
     "Apache-2.0", "https://github.com/huggingface/huggingface_hub/blob/main/LICENSE",
     "checked 2026-11-29 (GitHub reports Apache-2.0 for both repositories)"),
    ("numpy", "PyPI package for tabletop-maps (version pinned in Setup-Tabletop.ps1).",
     "BSD-3-Clause", "https://github.com/numpy/numpy/blob/main/LICENSE.txt",
     "licence as recorded in Setup-Tabletop.ps1; page not re-read"),
    ("Pillow", "PyPI package for tabletop-maps (version pinned in Setup-Tabletop.ps1).",
     "MIT-CMU (HPND)", "https://github.com/python-pillow/Pillow/blob/main/LICENSE",
     "licence as recorded in Setup-Tabletop.ps1; page not re-read"),
    ("scipy", "PyPI package for tabletop-maps (version pinned in Setup-Tabletop.ps1).",
     "BSD-3-Clause", "https://github.com/scipy/scipy/blob/main/LICENSE.txt", "checked 2026-11-29"),
    ("Blender (optional, 3D steps only)",
     "Headless renders and mesh clean-up for the 3D route. A free program you install yourself or let the setup fetch with your OK.",
     "GPL-3.0 (Blender as a whole; individual files may carry a different compatible licence)",
     "https://www.blender.org/about/license/",
     "checked 2026-11-29 against Blender's README on GitHub; blender.org itself refused an automated fetch"),
    ("Node.js 22+ (gltf-transform; wallpaper probe reader and build; 22.19+ for motion-video)",
     "Runs gltf-transform, motion-video, and the wallpaper-engine-builder probe reader and project build. Never installed by this share.",
     "MIT", "https://github.com/nodejs/node/blob/main/LICENSE", "checked 2026-11-29"),
    ("Wallpaper Engine (wallpaper-engine-builder only)",
     "A paid Steam app you buy and install yourself. Not bundled or downloaded by this share; its own terms apply.",
     "Proprietary (the Wallpaper Engine EULA, a third-party EULA the Steam page links, and the Steam Subscriber Agreement)",
     "https://store.steampowered.com/app/431960/Wallpaper_Engine/",
     "checked 2026-12-05: the Steam page lists it as paid and requiring agreement to the Wallpaper Engine EULA; the EULA's own text was not read"),
    ("PowerShell 7 (wallpaper-engine-builder only)",
     "Runs that skill's scripts, which need PowerShell 7 (pwsh). Never installed by this share.",
     "MIT", "https://github.com/PowerShell/PowerShell/blob/master/LICENSE.txt", "checked 2026-12-05"),
    ("esbuild (wallpaper-engine-builder projects)",
     "npm package a wallpaper project installs for its own build. Not bundled.",
     "MIT", "https://github.com/evanw/esbuild/blob/main/LICENSE.md", "checked 2026-12-05"),
    ("Playwright (wallpaper-engine-builder projects)",
     "npm package a wallpaper project installs for its browser tests. Not bundled.",
     "Apache-2.0", "https://github.com/microsoft/playwright/blob/main/LICENSE", "checked 2026-12-05"),
    ("Vitest (wallpaper-engine-builder projects)",
     "npm package a wallpaper project installs for its unit tests. Not bundled.",
     "MIT", "https://github.com/vitest-dev/vitest/blob/main/LICENSE", "checked 2026-12-05"),
    ("A Chromium browser, Chrome or Edge (wallpaper-engine-builder only)",
     "Used to preview and measure a wallpaper page. Not bundled; you already have one.",
     "Chromium: BSD-3-Clause and other open-source licences; Chrome and Edge: their vendors' terms",
     "https://chromium.googlesource.com/chromium/src/+/main/LICENSE",
     "checked 2026-12-05: Chromium's LICENSE file is BSD-3-Clause; the Chrome and Edge terms were not fetched"),
    ("gltf-transform (optional, glTF optimisation only)",
     "Command-line glTF optimiser, run through npx. Never installed by this share.",
     "MIT", "https://github.com/donmccurdy/glTF-Transform/blob/main/LICENSE.md", "checked 2026-11-29"),
    ("KTX-Software, ktx 4.4 or newer (optional, glTF optimisation only)",
     "Texture compressor gltf-transform calls. Never installed by this share.",
     "Apache-2.0 for most of the repository, with other open-source licences for some parts; one file is not open source and is only used by the OpenGL upload functions, which can be left out (the repository's own notice)",
     "https://github.com/KhronosGroup/KTX-Software/blob/main/LICENSE.md",
     "checked 2026-11-29 (the page does not name the ktx tool; its licence is inferred from the repository's)"),
    ("HyperFrames 0.10.75 (motion-video only)",
     "Renders motion-video's projects to video. Its setup installs it from npm, with your OK, together with the packages it needs, each under its own licence (exact versions in the skill's `assets/hyperframes/package-lock.json`).",
     "Apache-2.0", "https://github.com/heygen-com/hyperframes", "checked 2026-12-29 (the repository page and the npm package)"),
    ("GSAP 3.15.0 (motion-video only)",
     "The animation library a motion-video project uses. Installed from npm with HyperFrames, and copied into each project.",
     "GSAP standard \"no charge\" licence (not an open-source licence)", "https://gsap.com/standard-license",
     "licence as named in the npm package; page not read"),
    ("Inter, from @fontsource/inter 5.2.8 (motion-video only)",
     "The caption font. Installed from npm with HyperFrames, and copied into each project.",
     "OFL-1.1", "https://github.com/rsms/inter/blob/master/LICENSE.txt", "licence as named in the npm package; page not read"),
    ("Chrome Headless Shell (motion-video only)",
     "The browser HyperFrames renders with. Its setup downloads it from Google, with your OK, when no usable one is found.",
     "Chromium: BSD-3-Clause and other open-source licences", "https://chromium.googlesource.com/chromium/src/+/main/LICENSE",
     "checked 2026-12-05: Chromium's LICENSE file is BSD-3-Clause"),
    ("ffmpeg (optional; needed by motion-video)",
     "Used by motion-video to render, and by tabletop-maps for transparent WebM animation layers when it is already on your PC. Never installed by this share.",
     "LGPL-2.1-or-later by default; GPL-2.0-or-later for builds that enable the GPL parts",
     "https://ffmpeg.org/legal.html", "checked 2026-11-29"),
    ("Hero Forge or other STL miniature sources (optional)",
     "STL files you bought or made yourself, rendered into tokens with Blender.",
     "Your own purchase: the seller's terms apply to you",
     "(the seller's own page)",
     "never sent to AI; the share has no checked terms for any seller"),
]

# Readable names for the catalogue ids. A model without an entry here shows its catalogue purpose text instead
# (the test fails when that happens, so a new model gets a name).
MODEL_NAMES = {
    "noobai": "NoobAI-XL 1.1",
    "wan_high": "Wan 2.2 image-to-video, high-noise (14B, fp8)",
    "wan_low": "Wan 2.2 image-to-video, low-noise (14B, fp8)",
    "lora_high": "LightX2V 4-step LoRA for Wan 2.2, high-noise",
    "lora_low": "LightX2V 4-step LoRA for Wan 2.2, low-noise",
    "umt5": "UMT5-XXL text encoder (for Wan)",
    "wan_vae": "Wan VAE",
    "animegen_high": "AnimeGen image-to-video, high-noise",
    "animegen_low": "AnimeGen image-to-video, low-noise",
    "sdxl_base": "Stable Diffusion XL 1.0 base",
    "dreamshaper_lightning": "DreamShaper XL Lightning",
    "cn_depth": "ControlNet depth for SDXL (Xinsir)",
    "cn_canny": "ControlNet canny for SDXL (Xinsir)",
    "cn_openpose": "ControlNet OpenPose for SDXL (Xinsir)",
    "cn_union": "ControlNet union for SDXL (Xinsir)",
    "realesrgan_x4": "Real-ESRGAN x4 upscaler",
    "birefnet": "BiRefNet background removal",
    "trellis2": "TRELLIS.2 image-to-3D",
    "trellis2_shape_vae": "TRELLIS.2 shape VAE",
    "trellis2_texture_vae": "TRELLIS.2 texture VAE",
    "zimage_turbo": "Z-Image Turbo (6B, int8)",
    "zimage_text": "Qwen3 4B text encoder (for Z-Image)",
    "zimage_vae": "Z-Image VAE",
    "cn_zimage": "ControlNet union for Z-Image Turbo (Alibaba PAI)",
    "klein_4b": "FLUX.2 klein 4B image editing",
    "klein_text": "Qwen3 4B text encoder (for FLUX.2 klein)",
    "klein_vae": "FLUX.2 VAE",
    "seedvr2_7b": "SeedVR2 7B video upscaler (ByteDance Seed)",
    "seedvr2_vae": "SeedVR2 VAE",
    "dinov3_vitl": "DINOv3 ViT-L image encoder (Meta)",
}


def model_name(m):
    return MODEL_NAMES.get(m["id"], m["purpose"])


PLAIN_WORDS = """\
## What "restricted" means for selling

This is a plain-words reading of the licence summaries in the model catalogue above. It is not legal advice.
A model's licence, not this share, decides what you may sell or publish. Read the
licence text itself before you sell anything.

**Commercial output** is the catalogue's one-word answer to "may I sell or publish what this model makes?":

- **yes**: the licence lets you sell or publish the output. Some licences still ban certain uses
  (for example harmful or deceptive content); the summary in the table says so.
- **restricted**: do not assume you may sell it. The setup asks for your own typed yes before it will
  use a restricted model, and a job marked commercial refuses a restricted LoRA. Treat anything made
  with a restricted model as for personal use unless you have checked the licence and are satisfied.

What this means for each thing you can make:

- **Maps, tokens and props, default route.** The default chain is SDXL base (OpenRAIL++, yes), the
  Xinsir ControlNets (Apache-2.0, yes), BiRefNet for cut-outs (MIT, yes) and Real-ESRGAN for upscaling
  (BSD-3-Clause, yes). Every step is marked yes, so these are meant to be safe to sell, subject to the
  usage rules in the SDXL licence.
- **Anything made with NoobAI-XL.** Restricted. The licence text does not cover generated images, but
  the model's own card forbids monetising or commercially using what it makes and asks that derivatives
  and workflows be shared. Treat NoobAI-XL images as non-commercial unless you have permission.
- **DreamShaper XL Lightning (opt-in only).** Restricted. Its lineage and licence are unverified: its
  Hugging Face card tags openrail++, but the author says elsewhere it cannot be used commercially
  without Stability AI's permission. Treat its output as not cleared.
- **Animation (Wan 2.2, AnimeGen).** Apache-2.0, yes. Keep the licence notice if you redistribute the weights.
- **3D props from an image (TRELLIS.2 and DINOv3).** TRELLIS.2 is MIT (yes). The DINOv3 image encoder it
  needs is under Meta's DINOv3 License, so it is marked restricted. That licence does not forbid commercial
  use of what you make, but using the file binds you to Meta's terms (no use by sanctioned parties or for
  military, weapons, nuclear or espionage purposes, no reverse engineering, pass the licence on if you share
  the weights, and you indemnify Meta). Each prop made this way records its models, DINOv3 as restricted among them, in
  a `PROP.glb.json` file beside it, and a prop placed in a map carries the same list into the export manifests. Read Meta's licence before you sell a prop made through this route.
  The share never downloads the DINOv3 file for you; you fetch it yourself after reading its licence.
- **DINOv3 for LoRA training.** The identity check in LoRA training uses a second copy of Meta's DINOv3 encoder, in
  Hugging Face format, in a folder you fetch yourself and name in your profile (`dinov3_hf`). It is under the same
  DINOv3 License, and accepting that licence is the same `dinov3_vitl` yes. It is not a catalogue download.
- **LoRAs you train.** A LoRA is never more commercial than the model it was trained on. One trained on
  SDXL base from your own images, or images you made with SDXL base, can be yes. One trained on NoobAI-XL
  is restricted. The images you train on matter too: never use publisher art, a named artist's work, Hero
  Forge renders or renders of your own STL files.
- **LoRAs and models you download elsewhere.** They are not in this catalogue and are not checked. Their
  licence is yours to read. Registering one records the licence you tell the tool, on your own typed yes.
- **Blender, gltf-transform, KTX-Software, Node.js, ffmpeg.** These are programs, not models. Their licences
  cover the programs. Blender is under the GPL; what you make with it is yours. This share does not redistribute any of them.
- **STL miniatures you own (Hero Forge and others).** Your purchase, under the seller's terms. They are only
  rendered in Blender for your own use and are never sent to an AI step.
- **Content that is not a model licence.** A map of a published adventure's location, a publisher's art,
  fonts and your own reference images each have their own rights. This share never imitates a publisher
  or a named artist.
"""


def _cell(text):
    return str(text).replace("|", "\\|").replace("\n", " ")


def _size(n):
    return f"{n / 1e9:.2f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


def load_catalogue(path=CATALOGUE):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def model_source_url(m):
    return f"https://huggingface.co/{m['repo']}"


def render(catalogue):
    lines = [
        "# Third-party notices",
        "",
        "Generated from local-ai-art's `assets/models.json` by `tools/third_party.py`. Do not edit this file by",
        "hand: change the catalogue or the script, then run `python tools/third_party.py`.",
        "",
        "This share contains none of these models or programs. The installers download them, from the sources",
        "below, and only with your OK. Licences are not accepted for you: a restricted model needs your own typed yes.",
        "",
        "## Models",
        "",
        "One row per model the installer can fetch (or, for the DINOv3 encoder, that you place by hand).",
        "Size is the file's size. Commercial output: **yes** means the licence lets you sell or publish what the",
        "model makes; **restricted** means it does not clearly do so (see the plain-words section).",
        "",
        "| Name | Id | What for | Source | Licence | Commercial output | Size | Licence summary |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for m in catalogue["models"]:
        summary = m["license_summary"]
        if m.get("manual_download"):
            summary += " Placed by hand: the installers never fetch this file."
        lines.append("| " + " | ".join([
            _cell(model_name(m)), f"`{_cell(m['id'])}`", _cell(m["purpose"]), model_source_url(m),
            f"[{_cell(m['license'])}]({m['license_url']})", _cell(m["commercial_output"]),
            _size(m["bytes"]), _cell(summary),
        ]) + " |")

    lines += [
        "",
        "## Tools and packages the installer fetches",
        "",
        "From the catalogue's `tools` and `python_packages` lists (LoRA training and OpenCV for loop picking).",
        "",
        "| Name | Version | Source | Licence | Size (approx.) | What it is |",
        "|---|---|---|---|---|---|",
    ]
    for p in catalogue.get("python_packages", []):
        lines.append("| " + " | ".join([
            _cell(p["name"]), _cell(p["version"]), f"https://pypi.org/project/{p['name']}/",
            f"[{_cell(p['license'])}]({p['license_url']})", "~" + _size(p["bytes_approx"]), _cell(p["purpose"]),
        ]) + " |")
    for t in catalogue.get("tools", []):
        lines.append("| " + " | ".join([
            _cell(t["name"]), _cell(t["version"]), _cell(t["source"]), _cell(t["licence"]),
            "~" + _size(t["bytes_approx"]), _cell(t["purpose"]),
        ]) + " |")
        for pk in t.get("packages", []):
            lines.append("| " + " | ".join([
                f"{_cell(pk['name'])} (trainer environment)", _cell(pk["version"]),
                _cell(pk.get("index_url", "https://pypi.org/project/" + pk["name"] + "/")),
                _cell(pk["licence"]), "", "A package of the trainer's own Python environment.",
            ]) + " |")

    lines += [
        "",
        "## Other programs and packages",
        "",
        "Kept by hand in `tools/third_party.py`. \"Status\" says whether the licence page was read; anything",
        "marked unverified has not been checked against the official page.",
        "",
        "| Name | What it is | Licence | Licence page | Status |",
        "|---|---|---|---|---|",
    ]
    for name, what, lic, url, status in EXTRA_TOOLS:
        lines.append("| " + " | ".join(_cell(x) for x in (name, what, lic, url, status)) + " |")

    lines += ["", PLAIN_WORDS.rstrip("\n"), ""]
    return "\n".join(lines)


def missing_models(text, catalogue):
    """Ids of catalogue models whose row (id, source URL, licence and size) is not in `text`."""
    missing = []
    for m in catalogue["models"]:
        needed = [f"`{m['id']}`", model_source_url(m), m["license"], m["license_url"], _size(m["bytes"])]
        if not all(n in text for n in needed):
            missing.append(m["id"])
    return missing


def main(argv=None):
    ap = argparse.ArgumentParser(description="Write or check THIRD-PARTY.md from local-ai-art's model catalogue.")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="exit 1 if THIRD-PARTY.md is out of date; write nothing")
    mode.add_argument("--write", action="store_true", help="rewrite THIRD-PARTY.md (also what no argument does)")
    args = ap.parse_args(argv)
    text = render(load_catalogue())
    if args.check:
        current = OUT.read_bytes().decode("utf-8").replace("\r\n", "\n") if OUT.is_file() else ""
        if current != text:
            print(f"{OUT} is out of date; run: python tools/third_party.py")
            return 1
        print(f"OK: {OUT}")
        return 0
    OUT.write_bytes(text.encode("utf-8"))
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

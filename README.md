# local-art-studio

Free, private AI art, tabletop RPG maps and Wallpaper Engine wallpapers, made on your own NVIDIA GPU. It's a [Claude Code](https://docs.claude.com/en/docs/claude-code) plugin for Windows with four skills that work alone or together.

| Skill | What it does |
|---|---|
| **local-ai-art** | Runs a local ComfyUI stack: anime and painterly images, repainting and restyling, upscaling, background removal, short clips and seamless loops, image to 3D, pixel art, batch runs with a review page, and training your own LoRA for a consistent character or style. It installs ComfyUI and the models that fit your hardware, after showing you a plan. |
| **tabletop-maps** | Turns an idea into a square or hex battle map. It paints the map with local-ai-art, checks that the painted walls line up with the layout, and makes tokens and props. Exports for Foundry VTT, Roll20, Universal VTT and a generic package include walls, doors and lights. An optional 3D route (Blender) makes GLB scenes, printable STL terrain and 3D props. |
| **wallpaper-engine-builder** | Designs, builds, tests and installs an animated [Wallpaper Engine](https://www.wallpaperengine.io/) web wallpaper (HTML and WebGL2), for one screen or several, with a backup you can restore. It uses local-ai-art for the art when that's installed. |
| **motion-video** | Turns your images and clips into one finished video with cross-fades, slow zooms, captions and music, rendered on your PC with [HyperFrames](https://github.com/heygen-com/hyperframes) (Apache-2.0). A video marked commercial refuses art made with a restricted model. |

Everything runs on your PC. There's no account, no cloud generator and no paid service. Your personal settings live in `%USERPROFILE%\.claude\local-art-studio\` and never leave the machine.

## Requirements

- Windows 10 or 11, an NVIDIA GPU, and [Claude Code](https://docs.claude.com/en/docs/claude-code).
- **Disk:** about 19 to 57 GB for the image engine, depending on your hardware tier, plus about 17 GB for the map models.
- **Optional:**
  - Blender, for the 3D route;
  - git, for LoRA training;
  - Node.js 22+ and PowerShell 7, for wallpaper-engine-builder;
  - Node.js 22.19+ and FFmpeg, for motion-video;
  - Wallpaper Engine itself, a paid app on Steam that isn't included.

## Install

In Claude Code:

```
claude plugin marketplace add reave/local-art-studio
claude plugin install local-art-studio@local-art-studio
```

Or download a zip from the [Releases](https://github.com/reave/local-art-studio/releases) page: `local-art-studio-X.Y.Z.zip` has local-ai-art and tabletop-maps, and `local-art-studio-full-X.Y.Z.zip` adds wallpaper-engine-builder and motion-video. Unzip it and run `claude plugin marketplace add <unzipped folder>`, then the install command above.

Then follow [INSTALL.md](INSTALL.md) for the first run of each skill: what gets downloaded, the hardware tiers, licences, and a first map in five commands.

## Licences and attributions

- **This repository's code and docs** are under the [MIT License](LICENSE).
- **Third-party models and tools:** the skills download and drive them (ComfyUI, SDXL, NoobAI-XL, the ControlNets, BiRefNet, Wan 2.2, TRELLIS.2, DINOv3, Blender and others). They are **not** included in this repository and keep their own licences.

  [THIRD-PARTY.md](THIRD-PARTY.md) lists every one with its source, licence and size, and says in plain words what "restricted" means for selling what you make. The default map and token route uses only models whose licence allows commercial use of the output. Restricted models are accepted only by your own typed yes. None of this is legal advice.

## Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for the dev setup, the tests (pytest and Pester), and the privacy rules every change must pass.

## Status

This is a Windows-only v1. The GPU-backed paths have been checked on one machine, and the clean-install path is checked by an automated install test (`tools/check-share.ps1`). Feedback from other hardware is welcome.

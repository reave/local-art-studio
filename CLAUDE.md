# CLAUDE.md

This file guides Claude Code (and other agents) working in this repository.

## What this is

A Claude Code plugin (`.claude-plugin/`) with four skills under `skills/`:
- **`local-ai-art`:** ComfyUI image, video, 3D and LoRA engine. Python in `scripts/` (`comfy.py`, `lart_art/`) with a PowerShell launcher (`comfy.ps1`).
- **`tabletop-maps`:** battle maps. Python package `scripts/tmaps/` with the launcher `tabletop.ps1`; Blender scripts in `scripts/blender/`.
- **`wallpaper-engine-builder`:** PowerShell 7 scripts plus a Node CDP probe reader.
- **`motion-video`:** finished videos with HyperFrames. One Node script, `scripts/video.mjs`; versions pinned in `assets/hyperframes/`.

`tools/` builds the share packages (`build_share.py`, the leak scan, `check-share.ps1` for a clean-profile install test) and generates `THIRD-PARTY.md` (`third_party.py`). The tests live in `tests/`, by skill.

Windows only (v1).

## Commands

- **Tests:** `.\.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider`. Pester: `Invoke-Pester tests` in pwsh 7 and in `powershell.exe` 5.1.
- **Regenerate the notices:** `.\.venv\Scripts\python.exe tools\third_party.py`. A test fails if `THIRD-PARTY.md` is stale.
- **Build a share package:** `tools\build-share.ps1 --package friend|full [--claude-ai] --out <folder>`. It refuses a dirty tree and any leak.

- **Release:** `python tools/bump_version.py patch|minor|major`, fill in `CHANGELOG.md`, commit. On `main`, `.github/workflows/release.yml` builds the zips and publishes GitHub Release `vX.Y.Z` when that tag doesn't exist yet. The version lives only in `.claude-plugin/plugin.json`.

## Rules

- **No personal data in any tracked file** (see CONTRIBUTING.md). Personal settings go in the per-user profile under `%USERPROFILE%\.claude\local-art-studio\`, never in the repo. Don't print the contents of the developer's `leak-denylist.txt`.
- **Tests stay hermetic:** no GPU, no live ComfyUI on 127.0.0.1:8188, no `nvidia-smi`, no network.
- **Licences:** never accept a model licence or approve a LoRA dataset for the user. Those need the user's own typed words, and the code records them.
- **Commercial-safe defaults:** a commercial job refuses restricted checkpoints and LoRAs (exit 5). Keep it that way.
- **Exit codes:** they are part of the interface (2 setup, 5 licence, 7 DINOv3, and so on). Change them only with the docs and tests.
- **Running the skills from a clone:** `comfy.py` records the skill folder it ran from in the user's profile. After running it from a second checkout, run the main launcher's `comfy.ps1 status` once to point it back.
- **Keep each file's line endings.** PowerShell scripts are CRLF via `.gitattributes`.

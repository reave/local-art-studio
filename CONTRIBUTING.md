# Contributing to local-art-studio

Thanks for helping. This file covers the dev setup, the tests, and the rules a change must meet.

## Setup

1. **Clone the repo.**
2. **Make a Python 3.11+ virtual environment** in the repo and install the test dependencies:
   ```powershell
   py -3.11 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install pytest numpy pillow scipy
   ```
3. **Install Pester 5** for the PowerShell tests: `Install-Module Pester -MinimumVersion 5.0 -Scope CurrentUser`.
4. **Optionally, point Claude Code at your clone** to use the skills while you work on them: `claude plugin marketplace add <path to your clone>`.

## Tests

- **Python:** `.\.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider`. The suite is hermetic: it never calls the GPU, a running ComfyUI, `nvidia-smi` or the network.
- **PowerShell:** run `Invoke-Pester tests` in **both** PowerShell 7 and Windows PowerShell 5.1. The launchers must work in both. wallpaper-engine-builder's scripts need PowerShell 7, and their tests skip under 5.1.
- **Skill evals** (opt-in, uses your Claude plan): `.\.venv\Scripts\python.exe tests\evals\run_evals.py` asks Claude twelve prompts and checks that it picks the right skill and command. Run it after changing a `SKILL.md`.
- **motion-video's tests** need Node.js 22.19 or newer on PATH and skip without it. They use a stand-in for HyperFrames, so nothing is installed or rendered.
- **Blender-backed tests** skip when Blender isn't installed.
- **The clean-install check** (opt-in, slow, downloads about 150 MB of Python packages): build a share zip with `tools\build-share.ps1`, then run `tools\check-share.ps1 -Zip <zip> -InstallTabletop`.

Add or update tests with every behaviour change. Tests use synthetic data only.

## Privacy rules (hard requirements)

This repository must never contain personal data:
- no names, user folders or drive paths from your machine;
- no screen layouts, GPU or hardware details, or account names;
- no e-mail addresses (other than the project's no-reply address);
- no names of your own projects or files.

Things to keep in mind:
- **Personal settings belong in the per-user profile** (`%USERPROFILE%\.claude\local-art-studio\`), never in the repo. Each skill ships a `profile.example.json` with placeholders.
- **Keep a personal deny-list** at `%USERPROFILE%\.claude\local-art-studio\leak-denylist.txt` (one string per line; `#` starts a comment). Add your name, handle, drive roots and project names. The tests and the share build read it when it exists and fail on any match, reporting only the entry number, never the text. It never leaves your machine.
- **Generic leak checks also run:** personal Windows home folders, hard-coded install paths and GPU model names.

## Code and docs

- **Windows only for now.** Python 3.11+, PowerShell 5.1 and 7 for the launchers.
- **Follow the existing patterns.** The per-user profile is the source of truth; licence acceptance needs the user's own typed words; nothing runs on the GPU in tests.
- **Docs are written for someone who has never seen the project.** Use plain words, say what each command does, and keep the exit codes documented. The docs tests check some of this.
- **Keep each file's line endings** (see `.gitattributes`).

## Pull requests

Describe what changed and why, and list the tests you ran (pytest and Pester in both shells). By contributing, you agree that your work is licensed under the [MIT License](LICENSE).

## Versioning and releases

- **The version** lives in one place, `.claude-plugin/plugin.json`, as `MAJOR.MINOR.PATCH` ([semantic versioning](https://semver.org/)):
  - **patch:** fixes;
  - **minor:** new features that don't break existing use;
  - **major:** anything that breaks a command, a file format or an exit code.
- **To release:**
  1. Run `python tools/bump_version.py patch` (or `minor`, `major`, or an exact `X.Y.Z`). It updates `plugin.json` and adds a new section at the top of `CHANGELOG.md`.
  2. Fill in that changelog section and commit both files with your change.
  3. When the commit reaches `main`, the **Release** workflow (`.github/workflows/release.yml`) runs the tests, builds the zips and publishes a GitHub Release `vX.Y.Z`, with the changelog section as its notes.
- **What the release carries:**
  - `local-art-studio-X.Y.Z.zip` (local-ai-art and tabletop-maps);
  - `local-art-studio-full-X.Y.Z.zip` (all four skills);
  - one `claude-ai-<skill>-X.Y.Z.zip` per skill for the claude.ai skill upload.

  Pushes to `main` that don't change the version publish nothing.
- **Maintainers: the CI deny-list.** The build refuses to run without a deny-list, so add a repository secret named `LEAK_DENYLIST` holding your personal deny-list (one string per line). The workflow writes it to a temporary file for the leak scan and never prints it. Without the secret, only the generic leak checks run in CI.

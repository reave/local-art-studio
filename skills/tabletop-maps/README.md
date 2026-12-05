# tabletop-maps - battle maps for your tabletop game

Lets Claude turn an idea into a battle map on a square or hex grid, check that the walls match the art, and export it to a virtual tabletop (Foundry VTT, Roll20 and others). Everything is free and runs on your own PC.

Layout, grids, guides, checks and exports work on their own. **Painting** (the map art, tokens and props) uses the **local-ai-art** skill from the same plugin and your own NVIDIA graphics card; without it, Claude can still lay out the map and you paint the guide image yourself.

## What you need

- **Windows 10 or 11** (Linux and macOS come later).
- **Claude Code**: the terminal app, or the **Code** tab of the Claude desktop app.
- **Python 3.11 or newer** with numpy, Pillow and scipy. If you have set up local-ai-art, its own Python already has all three and nothing is downloaded. Otherwise setup makes a small venv and installs pinned versions from PyPI (a few tens of MB).
- For painting: the local-ai-art skill, set up. No account, no subscription.

## Setup

Ask Claude to set it up, or run it yourself:

    scripts\Setup-Tabletop.ps1 -Plan       # looks, prints what it would do, changes nothing
    scripts\Setup-Tabletop.ps1 -Install    # does it, runs a smoke test, writes your profile

Your settings (default grid, export targets, the model to paint with, standing rules) live in `~\.claude\local-art-studio\tabletop-maps.json`, outside this folder. `profile.example.json` shows the shape. The real profile is never part of the plugin.

## Licences

Painting defaults to the commercially safe SDXL base model. Another model is used only when you name it, and Claude then shows you its licence first (local-ai-art asks for your own typed yes).

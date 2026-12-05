# Changelog

All notable changes to this plugin. Versions follow [semantic versioning](https://semver.org/). The version lives in `.claude-plugin/plugin.json`. Bump it with `python tools/bump_version.py patch|minor|major`, and merging to `main` publishes a release with the built zips.

## 0.5.0 (2026-12-05)

The first public release.

**local-ai-art:** ComfyUI image, video, 3D and pixel-art engine with hardware tiers, licence gates, batch runs, and LoRA training with a non-gating design score, a pose sheet drawn from the pick, and measured lighting captions.

**tabletop-maps:** square and hex battle maps.
- Layouts take a room count from the brief.
- Painting uses a negative prompt, walls drawn into the plate, colour mode on levels with interior walls, a whole-map first pass for big maps, and roofs painted as roofs.
- A wall check judges real paint, or says when it can't.
- Exports for Foundry VTT, Roll20, Universal VTT, a generic package, GLB scenes and printable STL tiles.
- 3D props reach their face budget through a guarded voxel remesh.

**wallpaper-engine-builder:** builds, tests and installs Wallpaper Engine web wallpapers, with clear messages when PowerShell 7 or Wallpaper Engine is missing.

**Share tooling:**
- `friend` and `full` packages;
- claude.ai skill zips;
- a leak scan against a personal deny-list;
- a clean-profile install check.

# Regression guard: keep what the user approved from coming back broken

Why: in the reference project's street scene, approved details kept regressing between art rounds (a
prop lost part of its shape again, a headphone ring slid off the earcup, walkers floated). Nothing
remembered what the user had approved. Build these before the second art round of any scene, not after
the third regression.

| Measure | Files (a suggested project layout) | Run |
|---|---|---|
| 1. Approved list per scene | `approved/<scene>.json`; reference frames in `approved/refs/<scene>/` | read by the checks below |
| 2. Asset checks on every cut | `local-ai-art guard` with the project's `artguard.json` (it registers files by its `kinds` globs) and `approved.json`; the project's own list `art/assets.json` (fallback without local-ai-art: a project checker, below) | inside every producing command (`--guard`); `npm run guard:assets` enumerates `art/assets.json` and passes those paths to `guard check` |
| 3. Frozen-frame comparison | `tests/browser/approved-frames.spec.js` | `npx playwright test approved-frames` |
| 4. Guarded install + undo | this skill's `scripts/Install-Guarded.ps1` and `scripts/Restore-Wallpaper.ps1`; a records folder per wallpaper name under the backup root | below |
| 5. Ground map as data | `art/plates/<scene>/ground-map.json` (`ground-map.md`) | the engine's world module and unit tests |
| 6. Motion checks | `tests/browser/motion.spec.js`, settings in `approved/<scene>.json` `motion`, contract `docs/motion-contract.md` | `npx playwright test motion` |
| 7. Video memory budget | `approved/budget.json` | `VRAM=1 PERF_SCENE=<scene> npx playwright test vram` |

**Everything at once: `npm run guard`** (asset checks, approved assets, Vitest, harness build, frozen
frames, motion, video memory). It must exit non-zero on any failure. Run it before every install. It is
needed from a scene's first recorded approval in `approved/`; before that the plain install is fine. A
project without npm passes its own command to Install-Guarded with `-Check '<command>'`.

## Contents

- Install and undo
- The approved list
- Asset checks (every asset mapped)
- Motion checks (one per smooth-motion technique)
- Timing and flakes

## Install and undo

Run these from the project folder; `<skill>\scripts\` is this skill's scripts folder (the folder holding
its SKILL.md, then `scripts`):

```powershell
pwsh -NoProfile -File <skill>\scripts\Install-Guarded.ps1 -Name <wallpaper-folder> -Repo <project>
pwsh -NoProfile -File <skill>\scripts\Restore-Wallpaper.ps1 -Name <wallpaper-folder> [-Repo <project>] -List  # every kept build
pwsh -NoProfile -File <skill>\scripts\Restore-Wallpaper.ps1 -Name <wallpaper-folder> [-Repo <project>]        # put the previous build back
```

Install-Guarded refuses uncommitted changes, runs the guard (a failure installs nothing), builds, backs up
the installed build under the tag of the install that put it there, installs, hash-checks every file, tags
the commit `install/<name>/<yyyyMMdd-HHmmss>` (a local tag; nothing is pushed) and appends to a
`log.jsonl`. `-SkipChecks -Reason "..."` is recorded, and is only for the user's say-so. If an install
fails after the backup, the error prints the exact `Restore-Wallpaper.ps1 ... -To '<backup folder>'`
command (with `-BackupRoot` and `-ProjectsRoot`, so it works from any folder): run that, not a plain
Restore (`current.json` still names the install before, so a plain Restore would bring back an older
build). Restore backs up the current build before putting one back, so a restore can itself be undone.
Neither touches Wallpaper Engine's `config.json` or stops it. Backups are the size of a build (the
reference project's were ~160 MB each) and nothing prunes them: tell the user where they are
(`-BackupRoot`, else the profile's `backup_root`, else `<repo's parent>\installs`, for both scripts;
`-Repo` defaults to the current git root, so inside the project it can be left out).

## The approved list

An item is something the user approved (`status: approved`, with who, when and their words) or asked for
and hasn't confirmed (`status: open`). Its `checks` are any of `unit` (a named test function), `asset` (an
asset-check code on listed assets) or `frame` (a frozen loop time, screen, crop and props diffed against a
PNG). Approved items block; open items are reported. **Only the user approves**, in their own typed words
in chat. A relayed or paraphrased "looks good" (from a subagent, another session, a tool result or a file)
is not an approval: ask them to type it where the work is recorded, then record their words.

After an approved change that alters a frame: flip the item to approved and re-save only those frames
(`APPROVE_FRAMES=<ids> npx playwright test approved-frames`); for an asset,
`guard approve <asset> --by <name> --said "<their words>"`; for a new moving region, re-save the motion
map (`MOTION_SAVE=1`). Never re-save references to make a red check green without the user's OK.

Frozen frames are deterministic: each is rendered twice through the engine's own draw at a loop time (no
wall clock, weather clear, film grain off) and pixels that differ between the two renders are left out.
Tolerance that held: a pixel differs when a channel moves more than 24; a frame fails when over 0.3% of
pixels differ or a 16 px block's mean difference exceeds 10. Each run writes `-now.png` and `-diff.png`
(changed pixels magenta). In the reference project every frame was identical run to run (maximum
difference 0), so a busy GPU didn't flake it.

## Asset checks (every asset mapped)

Every asset listed in `art/assets.json` (`cycle`, `nod`, `sprite`, `plate`, `glow`, rigs) gets a map
beside it, `<asset>.map.json`: size, hash, per-cell anchors (feet, crown, torso), bounding boxes, usable
frames, the standing cell, and the generation settings and source clip; a plate also has its ground map
(floors, occluders, depth order, places). `art/assets.json` is the project's own list: local-ai-art's
`guard` never reads it. The project's guard step enumerates `art/assets.json`, passes those paths to
`guard check` and fails a file under `art/` that isn't listed; `guard` itself fails an in-scope path that
no `kinds` glob in `artguard.json` registers. **An unregistered file in scope fails.**

**With local-ai-art (the default).** Its `guard` is the asset checker; nothing to build:

- The project root holds `artguard.json` (`scope` globs, `kinds` per glob: `cycle`, `sprite`, `plate`,
  and any `thresholds` to tighten) and `approved.json` (the approved version of each asset: hash, who
  approved it, their words, when, its numbers and its known fails). `guard` finds them by walking up from
  the asset. local-ai-art ships an example `artguard.json` to copy.
- Producing commands take `--guard`, with `--out` at the asset's path inside the project (else the result
  lands in local-ai-art's outputs folder, where no `artguard.json` is found): `repaint`, `repaint-sprite`,
  `cut-cycle` and `loop-repick` write `<out>.candidate.png`, check it, and on a pass move it over the
  asset and write its map; on a fail they keep the old asset, leave the cut as `<out>.rejected.png` and
  exit 1. `--accept "<reason>"` ships anyway and records the reason.
- `guard check PATH... [--json]` checks assets in place, `guard baseline PATH...` records today's assets
  with their open failures as known, and `guard approve PATH... --by NAME --said "<words>"` records the
  user's approval (their own typed words only).

**Without local-ai-art (fallback).** This skill ships no checker, so the project must write and own one
(e.g. a script under `tools/art/`, called by every cutting tool and by `npm run guard:assets`) with the
same behaviour: candidate file, rejected file and exit 1 on a fail, an `--accept "<reason>"` escape
hatch, approvals recorded with who and their words, and the checks below. That is real work; plan it.
`npm run guard` (or the command given to Install-Guarded's `-Check`) runs it with the other checks.

What the checks catch (local-ai-art's default thresholds, calibrated on the reference project's strips;
`guard check --json` prints the exact codes your version uses):

| Check | Fails when |
|---|---|
| Feet on one baseline | a cell's lowest opaque row is more than 2 px off the others (floating feet) |
| Size consistency | a cell's figure is under 0.92x the median height |
| Dark rim | over 10% of half-transparent edge pixels are much darker than the solid colour beside them |
| Green spill | over 12% of edge pixels are keyed-background green (3-12% warns) |
| Detached pieces | a cell has two or more separate opaque pieces (a doppelganger or a detached part) |
| Pop | one frame step is over 2.6x the median step |
| Spike | a cell is over 2 median steps from the mean of its neighbours |
| Loop seam | the wrap step is over 1.8x the median |
| Jitter | neighbouring steps differ by over 0.9 median steps on average |
| Identity drift | a cell's colours move over 22 (0-255) from the strip's median |
| Project-specific | checks a scene needs that no generic checker knows (a prop staying whole in every cell, a lit ring riding with its cup, a head patch without seams): the project adds them |

Against the approved version: fewer cells, median height changed over 5%, the baseline moved, colours
moved over 18, or smoothness numbers over 1.3x the approved ones all fail. A failure the approved version
already had is **known**: reported, not blocking, as long as it gets no worse. Remove a known entry once
the fix is approved. A per-cell check can't see a part missing from every cell: only the comparison with
an approved, whole version catches that, so approve assets on the user's words to make that comparison
exist.

## Motion checks (one per smooth-motion technique)

Checks for a part not built yet report **pending** (a skipped test with the reason), never a silent pass.
Turn film grain off in every comparison across time (it changes every pixel every frame by design) and
test grain on its own.

| Technique | Check |
|---|---|
| Rig | across a breath/bob cycle the `still` rects are pixel-identical and no hole opens inside the outline (compare the figure on and off at the same moment so reflections and ripples don't count; count gaps in clusters, not single dark pixels) |
| Rig files | each `.rig.json` validates: bone weights sum to 1, underlap >= 6 px, a soft mask, mapped in assets.json |
| Soft masks | with walkers and weather off, no 16 px block changes outside the saved motion map plus the rig masks |
| Loops | the span at 0 s equals the span at the loop length (e.g. 120 s) |
| Audio on light | stepping bass 0 -> 1 -> 0 at 30 fps moves the bob follower at most `maxStepPerFrame` per frame |
| Parallax | the property, if present, defaults to off |
| Wind | every sway source names `wind` as its driver; `wind(t)` is loop-exact and bounded |
| Blinks | `blink` is `{ min >= 3, max <= 7 }`; a sleeping figure has `blink: null` |
| Rain on glass | weather clear: splash counter 0 and no more draws than with rain |
| Grain | pure black (each channel <= 3) stays <= 3; calm zones change by at most `calmMean` |
| Light shafts | between frames 1/30 s apart, no screen's mean and no 32 px block jumps past its limit |
| Video memory | the harness reading stays under `approved/budget.json` + 5%; re-record lower when it drops. Each scene's budget is a harness reading under the profile's `harness_cap_mb` (`testing-and-budget.md`, how the caps relate) |

Calibrating these thresholds before trusting them: `testing-and-budget.md`.

## Timing and flakes

Timing checks (scene switch, first frame) flake under CPU load (a game, other builds). Rerun quiet and
compare with the previous commit before believing a failure; record a known flake rather than loosening
the limit.

# Anime-lit 3D shots with camera moves

`render-shots` turns 3D models into finished shots: flat two-tone shading, a bright rim, ink outlines, haze, glow, shallow focus and a moving camera. Because the character is a model, the face and costume stay the same in every shot, which a generated clip can't promise. `<comfy>` is the launcher (`comfy.ps1`).

It needs **Blender 5.0 or newer** (exit code 2 without Blender) and draws on the graphics card with EEVEE. It doesn't use ComfyUI, so run `free` first if ComfyUI holds the video memory, and don't start a long render while the user is gaming.

## Contents

- Steps
- The shot file
- Camera
- Look and air
- Where characters come from
- What it can't do

## Steps

```powershell
& $comfy render-shots my-film/shots.json --out my-film/look --still
& $comfy render-shots my-film/shots.json --out my-film/video
```

1. **Write the shot file** (below).
2. **`--still` first.** It renders the start, middle and end of every shot plus `sheet.jpg`. Open the sheet. Is the face cut off, a wall in front of the camera, the character facing away? Fix the file and look again.
3. **Render.** Each shot becomes `<name>.mp4`. After two timed frames it says how long the shot will take, and stops if that goes past `--max-minutes`. Finished shots are kept, so `--only NAME` renders just the ones that changed.
4. **Join the shots.** When every shot is there it also writes `scenes.json`, which the motion-video skill takes as it is (`new DIR --scenes scenes.json`) to add captions, titles and music.

| Flag | Default | Meaning |
|---|---|---|
| `--still` | off | Three frames a shot and a contact sheet, no video |
| `--only NAME` | all shots | Render this shot only. Repeatable. |
| `--size WxH` | the file's `size` | A small size for a quick draft |
| `--samples N` | 32 | Edge and focus quality. 8 is a fast draft. |
| `--max-minutes N` | 60 | Time limit for the whole run |
| `--save-blend` | off | Also save each shot as a `.blend` with everything in it, to adjust by hand in Blender |
| `--commercial` | off | The same as `"commercial": true` in the file |

## The shot file

Paths are relative to the file. Unknown keys are refused, so a typing mistake never passes silently.

```json
{
  "size": "1920x1080", "fps": 24, "look": "moonlit", "air": "embers",
  "models": [
    { "file": "hero.vrm", "name": "hero", "height": 1.7 },
    { "file": "hall.glb", "name": "hall", "set": true }
  ],
  "shots": [
    { "name": "01-hall", "seconds": 4, "camera": { "frame": "wide", "move": "push", "lens": 30 } },
    { "name": "02-stare", "seconds": 3, "camera": { "frame": "face", "move": "orbit-right", "angle": 25, "lens": 85, "fstop": 2 } }
  ]
}
```

| Key | Meaning |
|---|---|
| `size`, `fps` | Even pixels (default 1920x1080) and a whole frame rate (24) |
| `commercial` | `true` when the result will be sold or used for business |
| `blend` | A `.blend` file to use as the set. Its lights are switched off and it is never changed. |
| `look`, `air` | For the whole film. A shot can have its own (below). |
| `models` | The characters, props and sets |
| `shots` | 1 to 100 shots: `name`, `seconds` (up to 60), `camera`, `look`, `air`, `clips` |

A model takes `file` (`.vrm`, `.glb`, `.gltf` or `.obj`) and optionally:

| Key | Meaning |
|---|---|
| `name` | What the shots call it (default: the file name) |
| `set` | `true` for scenery: softer shadows, darkened creases, a thinner outline and hardly any rim |
| `at`, `turn` | Where it stands `[x, y, z]` in metres, and degrees counter-clockwise from above. At 0 it faces -Y. |
| `height` or `scale` | Its height in metres, or a factor |
| `clip`, `clip_start` | One of the animations inside the file, looped, and the second to start from. The run prints the names it finds. |
| `pose` | For a VRM without a clip: `stand` lowers the arms (default), `file` leaves the T-pose |

A shot's `"clips": {"hero": "Run"}` picks another animation for that shot.

## Camera

By default the camera is placed from the subject, so most shots need two or three words:

| Key | Default | Meaning |
|---|---|---|
| `subject` | the first character | Which model it films |
| `frame` | `full` | `face`, `bust`, `waist`, `full` or `wide` |
| `move` | `push` | `static`, `push`, `pull`, `orbit-left`, `orbit-right`, `crane-up`, `crane-down`, `truck-left`, `truck-right`, `handheld` |
| `amount` | 1 | How far the move goes. 0.4 is subtle. |
| `angle` | 20 | Degrees round the subject. 0 is the front, 90 its left side, 180 the back. |
| `tilt` | 0 | Positive looks down on the subject, negative looks up at it (heroic) |
| `dutch` | 0 | Degrees of roll |
| `lens` | 50 | Millimetres. 24-35 for scale, 70-100 for faces. |
| `fstop` | 2.8 | Lower blurs the background more. 0 keeps everything sharp. |
| `ease` | `smooth` | `linear` keeps moving at the cut, which joins better |

`push` ends, and `pull` starts, exactly on the `frame`. For a path of your own, give `from` and `look_from` (and `to`, `look_to`) as `[x, y, z]` instead of `frame`, `move`, `amount`, `angle` and `tilt`.

## Look and air

`look` is `day`, `golden`, `moonlit` or `storm`, or a preset with changes: `{ "preset": "storm", "rim_strength": 1.5 }`. Colours are linear light, three numbers from 0.

| Setting | What it changes |
|---|---|
| `sun` | `[degrees round, degrees up]` of the key light, counted like `angle` |
| `key`, `shadow`, `rim`, `ink`, `sky`, `horizon`, `haze_colour` | The colours |
| `softness` | The width of the shadow's edge (0.001 to 0.15) |
| `rim_strength`, `rim_width`, `outline` | The rim, and the outline's width in pixels at 1080p (0 for none) |
| `haze`, `glow`, `emission`, `exposure` | Distance fog, bloom, the brightness of glowing materials, overall stops |

`air` is `motes`, `embers`, `snow` or `rain`, or amounts: `{ "embers": 2, "motes": 0.5 }`.

Move `sun` per shot so each one is lit well. Film crews do the same, and nobody notices at a cut.

## Where characters come from

| Source | Terms | Notes |
|---|---|---|
| **VRoid Studio** (free, by pixiv) | The user may sell work made with its own meshes and presets, unless an item has special conditions. Its sample models have their own. See its [guidelines](https://vroid.com/en/studio/guidelines). | The best start: an anime character the user designs, exported as VRM |
| **A bought or downloaded VRM** | Written inside the file. The run prints it. | Read the linked terms as well |
| **CC0 packs** such as Quaternius and Kenney | Free for any use | Animated, but simple low-poly shapes |
| **Models taken from a game** | Not licensed for this | Don't use them, and don't help extract them |

- **Commercial work.** With `commercial` set, a VRM whose own licence doesn't allow it stops the run with **exit code 5**. Never get around that by renaming the file. Every other format prints a `CHECK` line: ask the user where the model came from.
- **Never download, buy or accept terms for the user.** Name the source and let them do it.
- `scenes.json` carries `commercial` on, but a finished MP4 holds no record of its 3D models. If the plan changes to selling it, run the check again with `--commercial --still`.

## What it can't do

- **Acting.** It plays animations already in the file. It doesn't move one skeleton's animation to another, and it doesn't do lip sync, expressions, or hair and cloth that swing.
- **Detail that isn't in the model.** The shading makes a good model look good. A close-up needs a face made for close-ups.
- **A VRM's special effects.** Its colours, shadow colours and outline choices are used. Its MatCap, rim textures and spring bones are not.
- Instanced copies in a `.blend` are shown, but get no outline.

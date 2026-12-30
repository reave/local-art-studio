# From one prompt to a finished 3D film

`film` runs the loop: plan, model, shoot, check, redo what is weak, and join. You (Claude) do the creative work and the judging. The command keeps the rounds, the limits and the verdicts, and decides when the film is finished. It makes **3D films only**. `<comfy>` is the launcher (`comfy.ps1`).

## Contents

- Which prompts it fits
- Consistency comes first
- The loop
- Modelling: `build-model`
- Judging
- When it stops
- When to ask the user
- Permission prompts

## Which prompts it fits

| Prompt | Can it be done? |
|---|---|
| "Model and render a 3D starship battle" (machines, places, objects) | Yes. The motion is flight paths, turrets and effects, which `build-model` can write. |
| "Animate a fight between 2 anime characters" | **Not to a finished standard yet.** `render-shots` plays animations already in a model file, but can't move one onto another character, and nothing checks that a punch lands. Say so. Offer a stand-off with camera moves, or a fight between two models that already carry the animations. |
| A flat 2D anime clip | Not through this loop. Use `animate`, one shot at a time, and check the character in every shot yourself. |

## Consistency comes first

It is a gate, not a score. No other answer makes up for a model that drifts.

- **One set of models.** Every round copies the models into `store/` under their content hash and renders from those copies. Changing a model reopens every shot, so two versions can't meet in one film. Changing one animation reopens only the shots that play it.
- **A reference row** heads each sheet: the model alone, at rest, in plain light. Hold every shot against it, part by part.
- **Asked per model, per shot.** One `no` or `unsure` fails the shot.
- **A less consistent round never becomes the best one**, even when you say it looks better.
- **Use one file for one thing.** Three ships of a class are three `models` entries with the same `file`.
- **Keep `look` at the top of the shot file.** Another light in one shot makes the same ship look like another ship. The command names the shots whose colours differ.

## The loop

```powershell
& $comfy film new my-film --prompt "model and render a 3d starship battle" `
  --must "Two sides that can be told apart at a glance" --must "A ship is destroyed"
& $comfy build-model my-film/build.py --out my-film/models
& $comfy film round my-film --note "first version"
& $comfy film judge my-film
```

1. **`film new`.** `--prompt` is the user's own words. Each `--must` is something anyone could answer yes or no by watching. Write three to six, and show them to the user. They can't be changed later.
2. **Models and `my-film/shots.json`.** Models come from `build-model`, from the user, or from the sources in `references/cinematic.md`, as `.glb` or `.vrm`. The shot file's format is there too. Use the framing `fit` to show all of something long or flat.
3. **`film round`** renders three stills of each shot that changed, measures them, and writes `rounds/NN/sheet.jpg` and `verdict.json`. `FAIL` lines are measured faults and fail the shot. `LOOK` lines name something to check.
4. **Judge** (below), then `film judge`. It prints what failed and the next step. `film status` prints the same again.
5. **Change only what failed**, and go back to 3. When every still has passed, `film round --video` renders whole shots, and you judge the motion.
6. **`film finish`** joins the shots into `final/film.mp4` and writes `scenes.json` for the motion-video skill (titles, captions, music).

## Modelling: `build-model`

A Python script for Blender. Each collection it makes becomes one GLB. Besides `bpy`, it has:

| Name | What it does |
|---|---|
| `model("frigate")` | The collection saved as `frigate.glb`. Put every object in one. |
| `material("hull", (0.6, 0.6, 0.6), metal=0, glow=0)` | A plain material in linear colour. `glow` makes engines, windows and beams shine. |
| `clip("attack", ship, [(0, {"location": (0, 0, 0)}), (4, {"location": (0, -80, 0)})])` | An animation. Times in seconds, `rotation` in degrees, `scale` a number or three. Speed is steady between keys. |

- A model faces **-Y**, Z is up, and one unit is a metre.
- Make one clip per shot, and pick it with the shot's `clips`. A model without a clip in a shot stands at rest.
- **A clip starts again when it is shorter than the shot.** Give it a key at the shot's last second. The command points out each one that repeats.
- **Rotations go by their numbers.** From -179 to 180 degrees is a whole turn, not one degree. `build-model` names each whole turn between two keys. Stills don't show it.
- Hide something with `scale` 0, for example a beam before it is fired, or a ship after it blew up.
- Bare boxes look like a draft. Add panel lines, recesses, bevels and small parts, and give each side its own shapes and colours.
- Never model a ship, character or logo from an existing film or game.

## Judging

Open the sheet (and for a video round, each `strip.jpg`: twelve frames in order, then the frames round any sudden change). Fill in `verdict.json`:

- `same`: each model in the picture, `yes`, `no` or `unsure`. `answers`: each question the same way. **`unsure` counts as no.**
- `see`: what is in the picture. Write it before you answer. `fix`: what to change, when anything is not a yes.
- `better`: would you rather show the user this round than the best one so far?
- `judge`: who looked. **A fresh agent judges better than the session that made the models.** Give it the sheet, the prompt, the must-haves and the questions, and not what you changed.

**Don't trust yourself on motion.** Published tests put the best models well behind people at judging motion and body structure. Stills and strips miss small slides and flickers, so ask the user to watch the video before you call it finished, and record what they say:

```powershell
& $comfy film say my-film --shot 02-attack --verdict bad --said "the left ship jumps"
```

Only the user's own words go in `--said`. A `bad` fails that shot until it changes. `film status` shows how often the user agreed with the judge; if that is low, trust your own verdicts less.

## When it stops

| Limit | Default | Set with |
|---|---|---|
| Rounds | 10 | `--rounds` |
| Rendering time | 90 minutes | `--minutes` |
| Disk | 5 GB | `--disk-gb` |
| No progress | 3 rounds in a row no better than the best | fixed |

When it prints `STOP`, don't start over in a new folder to get more tries. Run `film finish`: it makes `draft/draft.mp4` from the best round and lists what is not met, with exit code 1. **Show the user that list, and call it a draft.**

## When to ask the user

- **At the start:** the must-haves, in one message. Go on while you wait.
- **At the end:** the film itself.
- **Always first:** training a LoRA. The user looks at the training images and approves them in their own words (`references/lora.md`). The loop never trains one by itself. It can only be worth proposing for 2D pictures: a 3D model is already the same in every shot.
- Any licence, download, purchase or commercial use.

## Permission prompts

A film takes dozens of commands, and Claude Code may ask about each. That is the user's setting: explain it, and never change it yourself.

- `film` runs only this skill's own code, on files in the film's folder.
- **`build-model` runs a Python script that Claude wrote, with the user's own rights.** Allowing it without asking means trusting every such script. That is why it is a separate command.

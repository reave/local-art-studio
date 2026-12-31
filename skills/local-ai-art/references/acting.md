# Acting: hair, faces, looks and speech

`act` makes a VRM character come alive: hair and cloth swing, it blinks, looks around, changes expression and speaks a recording. It writes a new VRM file, which `render-shots` and `film` play. `<comfy>` is the launcher (`comfy.ps1`). It needs no Blender, no GPU and no download.

**The character can't change.** Its file is copied as it is and the animations go behind it. Every movement uses what the character's author put in the file: its own spring bones, collision shapes, expressions and eye limits.

## Steps

```powershell
& $comfy act hero.vrm --list
& $comfy act hero.vrm acting.json --out hero-acting.vrm
```

1. **`--list` first.** It names the faces this character has, and says whether it can speak, blink and move its eyes. Files differ a lot.
2. **Write the acting file** (below) and run it.
3. **Read the `LOOK` lines.** Each names something to check in the video.
4. **Render a small draft and watch it move.** A still doesn't show whether hair or a mouth moves well.

## The acting file

```json
{ "clips": [
  { "name": "waiting", "seconds": 6, "wind": { "from": 60, "strength": 1 } },
  { "name": "03-kick-live", "base": "03-kick" },
  { "name": "line-1", "say": "line-1.wav",
    "gaze": [ { "at": 0.4, "yaw": 25 }, { "at": 2, "yaw": 0 } ],
    "face": [ { "at": 0.2, "is": "happy", "amount": 0.5 }, { "at": 2.1, "is": "angry" } ] }
] }
```

| Key | Default | Meaning |
|---|---|---|
| `name` | needed | What the shot file calls it (`"clips": {"hero": "line-1"}`) |
| `base` | standing and breathing | An animation already in the file, for example from `retarget` or `fight` |
| `seconds` | the base's or the recording's length, else 4 | A base that ends as it began repeats. Any other holds its last pose. |
| `swing` | `true` | Hair and cloth follow the movement |
| `wind` | none | `from` is where it comes from (0 the front, 90 the character's left), `strength` 1 is a breeze, 3 a strong wind, 5 the most |
| `blink` | `true` | Every few seconds, never at the ends of the clip |
| `face` | none | From second `at`, change to the face `is` over `over` seconds (0.25). `amount` goes from 0 to 1. `neutral` ends it. |
| `gaze` | none | Look `yaw` degrees to the character's left and `pitch` up. The eyes go first, the head follows for `head` of the way (0.6). |
| `say` | none | A WAV file, relative to this file. Loudness opens the mouth and the sound of each vowel shapes it. |
| `seed` | 0 | Other blinks and gusts |

- **After a fight:** run `fight`, then `act` on each new file with the shot's name as `base`. Give the new clip another name and use that one in the shot file.
- A clip that ends as it began is marked `loops`. Its hair and wind come round too, so it can repeat without a jump.
- **The video has no sound.** Add the recording in the motion-video skill.
- **Whose voice is it?** A recording holds no licence record. Ask, and never clone or imitate a real person's voice without their permission.

## Limits

- Speech follows vowels and loudness. It doesn't know the words, so lips don't always close on M, B and P. It suits medium shots better than a long close-up.
- Hair and cloth that have collision shapes in the file stay out of those, and out of the neck, trunk, arms and legs measured from the body's mesh. A sleeve without any swings only as far as the gap around the arm. Nothing stops at the floor, a prop or another character. A file without spring bones doesn't swing.
- During speech an expression keeps its brows and eyes and lets go of the mouth, so a smile doesn't hold it open. A file whose faces can't be taken apart gets a `NOTE`.
- A face that swaps a texture or colour (some files do this for blushes or closed eyes) shows only its shape changes. The run says so with `NOTE`.
- No tears, no tongue, and no fingers that act.

# Animations on a character, and two of them in a fight

`retarget` puts animations made for another skeleton on a VRM character. `fight` uses the same step to stage two characters. Both write a new VRM file, which `render-shots` and `film` play. `<comfy>` is the launcher (`comfy.ps1`). They need no Blender and no GPU.

**The character can't change.** Its file is copied as it is and the animations go behind it, so every shot has the same shape, colours and face.

## One character

```powershell
& $comfy retarget moves.glb --list
& $comfy retarget moves.glb hero.vrm --out hero-moves.vrm --clip Walk --clip Wave
```

- The animations: a GLB with bones named the way Mixamo, Unreal, KayKit or most other tools do, or a VRMA file. If it can't tell the bones apart, it lists the names it found.
- `--hands fist`, `relaxed` (default) or `open` sets the fingers when the animations have none.
- Each line shows what was measured. `LOOK` marks a foot that slides, a joint that jumps, or a body part under the floor. **Look at that moment on video**: stills don't show jumps.

## A fight

```json
{
  "moves": "moves.glb",
  "fighters": { "hero": "hero.vrm", "rival": "rival.vrm" },
  "shots": [
    { "name": "03-kick", "seconds": 2.6,
      "hero":  [ { "clip": "Idle", "at": 0 }, { "clip": "Kick", "lands": 1.1 }, { "clip": "Idle", "at": 1.8 } ],
      "rival": [ { "clip": "Idle", "at": -0.4 }, { "clip": "Fall", "at": 1.08 } ],
      "hits":  [ { "at": 1.1, "by": "hero", "on": "belly" } ] }
  ]
}
```

```powershell
& $comfy fight fight.json --out my-film\models
```

- `at` starts a move. `lands` starts it early enough for the blow to arrive at that second; it takes the hand or foot that reaches furthest, or the one named in `"with"` (`leftHand`, `rightFoot`, …).
- A move runs until the next one, with 0.15 seconds of blending. A foot that stands elsewhere in the next move steps there. A move that ends as it began repeats, but a blow and the reaction to one play once and hold their last pose.
- `on` is `head`, `chest`, `belly`, `legs` or `guard` (the raised forearms, for a block).
- The first hit sets how far apart the two stand in that shot. Set `apart` in metres for a shot without a blow.
- **`FAIL` and exit code 1**: a blow stops short, misses, or a hand or foot goes more than 12 cm into the other body. Pick another move or target. Never widen the limits to get a pass.

- `LOOK` names a clip with a jump, a sliding foot or a body part under the floor.

Each shot becomes one animation with the shot's name, in both files. In the shot file, leave both models at `[0, 0, 0]`, without `height`, and turn the second one:

```json
"models": [ { "file": "models/hero.vrm", "name": "hero" }, { "file": "models/rival.vrm", "name": "rival", "turn": 180 } ],
"shots": [ { "name": "03-kick", "seconds": 2.6, "clips": { "hero": "03-kick", "rival": "03-kick" },
             "camera": { "subject": ["hero", "rival"], "frame": "fit", "angle": 80, "move": "push", "amount": 0.4 } } ]
```

- `"subject": ["hero", "rival"]` keeps both in the picture.
- **Keep the camera on one side** of the line between them (`angle` from 20 to 160), or they swap sides at a cut.
- **One blow a shot reads best.** Cut on the hit, and start the other one's reaction 0.02 seconds before it.
- Light them from the camera's side. With the sun behind them, a white shirt can turn dark and look like another costume.

## Limits

- Hair, skirts and other loose parts don't swing until you run `act` on the new files (`acting.md`).
- Faces keep one expression.
- Blows to the body and the head work. Holds, throws and grappling don't: nothing keeps two bodies in contact.
- Weapons aren't put in the hands.

## Where animations come from

- [KayKit Adventurers](https://github.com/KayKit-Game-Assets/KayKit-Character-Pack-Adventures-1.0): CC0, 75 animations in each character's GLB, with punches, a kick, blocks, hits, falls and sword moves. This guide was tested with it.
- [Quaternius Universal Animation Library](https://quaternius.itch.io/universal-animation-library): CC0. Not tested here.
- A VRM whose licence forbids changed copies prints `CHECK`, and one that wants credit prints `CREDIT`. Put the credit in the film's description. Never use models or animations taken from a game.

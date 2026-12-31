# A scene with a locked style: `scene`

Use this for any scene of more than one shot, and for any fight. It keeps the look and the characters in two files that every shot is made from, refuses shots that would come out floaty, and puts cuts, hits and effects on exact frames. No GPU.

```
knight-duel\
  style.md            look, palette, line, light, curves, files of the sets
  characters.md       each character: look, proportions, colors, pictures, how they move
  scene.lock.json     what the user approved (written by `scene lock`)
  beats.json          the music as frame numbers (written by `scene beats`)
  shots\01-stab.json  one file a shot, in film order by name
  takes\              the clips the shots are cut from
  out\                shots, a page of key frames for each, and film.mp4
```

## Contents

- The order
- Push back first
- The two files
- A shot
- Timing from a tempo
- The twelve principles

## The order

1. **`scene new DIR`** writes both files with TODO lines. Fill them in from the user's words and approved pictures. `scene colors PICTURE` measures hex codes; don't guess them. A file called `STYLE_BIBLE.md` works in place of `style.md`.
2. **Lock before any shot.** Show the user both files and the pictures. `scene lock DIR --said "..."` takes their own words. From then on a changed file or picture stops every command until the user has seen it and it is locked again.
3. **Music first**, if there is any: `scene beats DIR track.mp3`. Play the result against the music. If it picked half or double the tempo, or counts between the beats, give `--bpm 160 --first-beat 0.35`. With beats, every cut must fall on a beat, and every hit on a beat or on the start of a sound.
4. **Write one file for each shot**, then `scene check DIR` until all pass.
5. **`scene prompt DIR SHOT`** prints the words, the extra negatives and the pictures to start from (`--still` for a key painting). Use those for `txt2img`, `edit` or `animate`, so that every shot is made from the two files.
6. **`scene cut DIR`** cuts the takes to the planned frames, draws the effects, and joins the shots, with the music when there are beats. Look at every `_keys.jpg`, then play the film.

## Push back first

Don't start on "make an epic, fluid sword fight". `scene vet "..."` says what is wrong with a request: no named move, several moves, a chain of events, too many seconds or words. Tell the user in a sentence why it would come out generic, and offer a list of shots they can say yes to:

> A model fills "epic, fluid sword fight" with drifting motion. Here is a version it can do. 1: she parries high (2.5 s). 2: close on his eyes as he sees the opening (2 s). 3: he kicks her in the ribs (3 s). Shall I go with that?

- **One action a shot, 2 to 5 seconds.** A parry, a close look and a counter-kick are three shots. A shorter shot needs a reason in `why_short`.
- **A shot is not a take.** Long takes drift: in the kit's own tests a stab of 17 frames between two key paintings kept the lance whole, and 49 frames broke it four times out of four. Make a short take for each part and let `scene cut` put them together.
- **Overlap the fighters.** One reacts while the other is still moving. A fighter who stands and waits looks like a statue.

## The two files

A line `- name: value` is a token. Indent a line to go on with the one above. Everything else is free text for people.

**Hex codes and curves are for code.** Image and video models don't follow a hex code, a line weight in pixels or a cubic-bezier. The prompt gets the words from `look`, `shading` and `light`; the codes are used for effects, for drawing by code, and for `scene colors PICTURE --against DIR --who NAME`, which shows a locked color that is missing from a new picture.

| Section of style.md | Tokens |
|---|---|
| Look | `look` (needed), `shading`, `line`, `light`, `never`, `grain` (0 to 0.2) |
| Frame | `fps` (24), `size`, `commercial` (`yes` refuses clips from restricted models, exit 5) |
| Palette | any name, with one hex code. `shadow` and `light` color the impact frames; `color` in an effect takes a name |
| Motion | any name, with a curve. A part of a shot can use it as its `ease` |
| Files | `file NAME: path`, for sets and props. A shot's `set` is one of these names |

| Token in characters.md | What |
|---|---|
| `look` | Who it is, in a few words for the prompt (needed) |
| `design` or `file NAME` | A folder locked with `design new`, or pictures, sprites or SVGs. One of the two is needed |
| `palette` | Hex codes, each with a word for what it is |
| `lag` | `hair 3, cape 5`: how many frames each part trails behind the body |
| `made` | `painted` or `drawn`, see below |
| `never` | Goes into the negative prompt of every shot |
| `proportions`, `fights`, `face`, `place`, anything else | For whoever writes the shots |

**Painted or drawn.** A `painted` character is animated inside the painted set, whole. Don't cut one into layers: that is the green-screen look the kit avoids. A `drawn` character is made of SVG or sprite layers (torso, limbs, weapon, hair) in a scene that is drawn by code from end to end, so the light and lines match. There, list each layer as a `file`, and use `scene track DIR SHOT`: it writes, for every frame, how far the move has got, which earlier frame each lagging part shows, the camera shake and the effects that are on. The kit has no ready-made rig for drawn fighters; the scene's own code has to move the layers.

## A shot

This is `shots\03-counter-strike.json`: 72 frames at 24 fps, which are frames 0 to 71.

```json
{
  "beat": "Fighter A lunges and slashes Fighter B across the chest",
  "characters": ["fighter-a", "fighter-b"],
  "camera": "Low three-quarter view, still until the hit",
  "frames": 72,
  "phases": [
    { "name": "anticipation", "frames": [0, 14], "does": "A drops into a low stance, body a tenth shorter", "clip": "takes/03a.mp4:0-16" },
    { "name": "strike", "frames": [15, 17], "does": "A shoots forward, the sword arm a blur", "ease": "easeOutExpo", "clip": "takes/03b.mp4:0-8" },
    { "name": "impact", "frames": [18, 20], "does": "Blade on breastplate, all still", "clip": "takes/03b.mp4:8-8" },
    { "name": "follow-through", "frames": [21, 71], "does": "B slides back and slows, cape settling last", "ease": "spring(60,12)", "clip": "takes/03c.mp4:0-32" }
  ],
  "effects": [
    { "kind": "smear", "frames": [15, 16], "path": [[0.25, 0.3], [0.45, 0.2], [0.65, 0.5]], "color": "accent" },
    { "kind": "lines", "frames": [15, 17], "at": [0.55, 0.45] },
    { "kind": "impact", "frames": [18, 18] },
    { "kind": "shake", "frame": 18, "angle": 0, "travel": 0.4 },
    { "kind": "embers", "frames": [21, 60], "at": [0.6, 0.45], "count": 30, "color": "accent" }
  ]
}
```

- **Frames are [first, last], both shown, from 0.** The parts must follow each other without a gap, so "0 to 72" is 73 frames and fails.
- **An action has `anticipation`, `strike`, `impact`, `follow-through`, in that order**, with a `hold` anywhere between. The strike lasts 5 frames at most, the wind-up at least twice as long as the strike. When nothing is hit (a dodge), set `"contact": false` and leave `impact` out.
- **A `"kind": "reaction"` shot** (eyes, a hand tightening) takes any of the parts, and `move`.
- **`ease`** is `into-hit`, a CSS name such as `ease-out-expo`, `cubic-bezier(x1,y1,x2,y2)`, `spring(stiffness,damping)` or a name from the Motion section. `linear` is refused. The default for a strike, `into-hit`, speeds up until contact, as in the strike this kit's timing comes from. `ease-out-expo` shows most of the way in its first frame, so it needs a smear there. A spring runs in real time: `spring(300,18)` is quick and rings, `spring(60,12)` is heavy.
- **`clip`** picks source frames. An `impact` or `hold` without one freezes the frame before it.

| Effect | Settings, besides `frames` |
|---|---|
| `impact` | 1 or 2 frames, two flat tones, the first one inverted. No more than three in a second of film |
| `shake` | `frame` (not `frames`) of the hit, `angle` the blow travels, `travel` of the weapon during the strike in picture widths. A faster blow shakes more. Leave it out when the clip already shakes |
| `lines` | `at` where they point, or `angle` for lines all one way; `clear` keeps them off the figure |
| `smear` | `path` of three points, up to 4 frames; `width` |
| `embers`, `dust` | `at`, `angle`, `spread`, `count`, `speed`, `gravity` |

Angles: 0 right, 90 up, 180 left. Places are fractions of the picture, 0,0 at the top left. All effects also take `color` and `strength`, except `impact` and `shake`.

**Flashes.** `scene cut` measures the finished frames and refuses more than three flashes in a second (the general flash limit of WCAG 2.3.1), because they can cause seizures. It doesn't measure saturated red flashes, which have their own limit: avoid them.

## Timing from a tempo

Frames a beat = 60 / BPM x fps. 160 BPM at 24 fps is exactly 9 frames, 120 is 12, 144 is 10. Most tempos don't fit: 128 BPM is 11.25. So never add up a rounded beat; use the frame numbers `scene beats` prints, where each beat is rounded on its own and is at most half a frame off.

## The twelve principles

| Principle | Where it is handled |
|---|---|
| Anticipation; follow-through | Checked: the parts of an action, their lengths and order |
| Slow in and slow out | Checked: every move has a curve or a spring |
| Timing | Checked: whole frames, strike length, beats |
| Overlapping action | `lag` in characters.md: in the prompt for painted characters, by frame number for drawn ones |
| Pose to pose | The method: paint the key poses, then animate from one to the next (`animate --end-image`) |
| Staging; exaggeration; arcs; squash and stretch; secondary action; solid drawing; appeal | By eye, on `_keys.jpg` and in playback. Armor and weapons don't squash; let the pose do it |

`scene check` passes a plan, not a picture. Afterwards still use `design judge` for each key painting, and watch the film.

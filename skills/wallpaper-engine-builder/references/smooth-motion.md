# Smooth motion: how to animate painted art without ghosting or distortion

Where this comes from: a study of seven popular Workshop wallpapers (five Scene wallpapers read with
RePKG, two Web wallpapers), then eleven techniques built and shipped in one of the reference project's
scenes. Everything here is plain WebGL2 plus local art work; nothing needs a paid tool.

## Contents

- The finding
- The eleven techniques (all approved and shipped)
- Building a rig
- Fixing frame jumps in a strip without regenerating
- Generation settings that keep motion smooth (local stack)

## The finding

The smooth wallpapers never animate a character with generated frames. They move **one still image**
with two tools, and layer short loops that never line up:

- **A mesh warp (bone puppet).** A grid over the art, a few bones, weights the engine blends every
  display frame. It never morphs the art, so nothing ghosts or smears, it is smooth at any refresh rate,
  and it costs no texture memory beyond the still. Bone counts are modest: 14 to 61 per character (most on
  hair and cloth), 5 or 6 per tree, 8 for a water sheet.
- **Masked warps.** Every shake, sway, ripple or flow has its own small, soft grayscale mask saying where
  it may move. Strengths stay tiny (about 0.01 to 0.1). In the café-style scene closest to a street, the
  masks cover only hanging vines, string lights, a flower box, a neon sign, window glow, a lamp and the
  wet pavement strip. Everything else stays still.

None of the 122 textures in the five Scene wallpapers was a flipbook or video. All motion was mesh,
shader or particle. The Web pair was smooth only because everything was baked into one 305 s video
(226 MB at 1080p, can't react per object): not a route for a multi-screen span.

What went wrong before the reference project switched: AI frame loops (16 to 36 cells) for head bobs and breathing,
patched over a hole cut in the still body, ghosted and showed black edges; whole-body scale breathing
stretched the bench the figure sat on.

## The eleven techniques (all approved and shipped)

| # | Technique | Numbers that worked |
|---|---|---|
| 1 | **Mesh-warp rig per animated figure** (replaces generated nod/breath loops) | Whole figure image on a 48x48 grid mesh; a weights texture (R head, G chest, B eye mask) feathered ~34 px down the neck and into the arms; head rotates about a neck pivot and drops for a nod (dy ~7 px, tilt ~0.018 rad), chest lifts about the seat line for breath (~0.016); anything with weight 0 (bench, legs, raised knee, backrest) never moves |
| 2 | **Soft mask per warp** | Half-resolution grayscale, feathered 10 to 20 px, one channel per effect (R sway, G water); strength 0.01 to 0.1; never near signs, lamps or lit windows |
| 3 | **Audio drives light and particles, not shape** | One follower `s += (x - s) * dt * k`, k 12 to 16 (~70 ms lag), with a floor (~0.04) so nothing fully stops; it drives window blinks, sign glow, steam density, particle rates. A head bob keeps a steady loop with only a small bass accent on top, behind a slider |
| 4 | **Desynced, ping-pong loops** | Stack 2 or 3 short loops per figure with phase offsets and mix weights under 1; play breathing and sway forward then back (no seam); every period divides the wallpaper's loop (120 s: 2.5, 4, 6, 10, 15, 24, 30 s) |
| 5 | **Frame strips only where the shape really changes** | Walking legs. A mesh bend on a walker's upper body added distortion and was dropped: the generated strip already moves the body |
| 6 | **Eased depth parallax, off by default** | A `parallax` property defaulting to off; 2 or 3 layers, small shift (centre plate ~5 px, walkers ~11 px), slow eased drift. Across three screens it is a taste call, not a default |
| 7 | **One shared wind** | `wind(t)`, loop-exact and bounded, drives every sway (cables, lanterns, steam, banners, hair) so they lean together |
| 8 | **Blinks through the rig** | Cross-fade an eyes-closed image through the eye mask, random 3 to 7 s but loop-exact (seeded schedule). A sleeping figure gets no blink, only breath-linked movement |
| 9 | **Rain on glass and splashes** | Beads that cling then slide on window rects, splash rings on pavements and road, only while weather is rain/storm; weather clear does zero splash work |
| 10 | **Very light film grain** | ~0.045 in the finish pass, never lighting pure black (OLED) and keeping calm zones calm |
| 11 | **Drifting light shafts** | Noise-driven shafts from lamps listed in the plate's lights JSON; no frame-to-frame brightness jumps |

Cheap extras from the Web pair worth copying: **ease audio between packets** (store each ~30/s packet
with a timestamp, draw audio one packet behind real time, cosine-ease between the two nearest packets)
so audio moves at 60 fps; **boost transients** (subtract a third of a slow 90/10 running average per band, blur bands
with neighbours 0.5, 1, centre, 1, 0.5); **let peaks fall on elapsed time**, not per frame.

## Building a rig

1. Paint fixed parts into the art first (a lit headphone ring painted on the cup rides with the head;
   drawn per frame at a guessed spot, it slid off).
2. Write a weights image from the figure's painted image plus polygons: head (and loose hair), torso
   above the seat line, eye ellipses. Feather the weights; set everything that must not move to 0.
   A small project script can write `<id>-color`, `-weights`, `-glow`, `-head-mask` and `-chest-mask`
   PNGs and `<id>.rig.json` from the painted image and those polygons, one preset per figure.
3. For a blink, make the eyes-closed face locally (img2img paint-over at low denoise, ~0.35), colour-match
   it to the figure, and paste it through the soft eye mask.
4. Drive bones from the audio follower (nod accent) plus desynced loops plus wind; ping-pong the breath.
5. Write the rig file the guard checks (`art/figures/<id>.rig.json`):

```json
{
  "figure": "seated-figure",
  "image": "art/figures/seated-figure.png",
  "pieces": [
    { "id": "head", "image": "art/figures/rig/seated-figure-head.png", "anchor": [540, 210], "parent": "neck",
      "bones": [{ "bone": "neck", "weight": 1 }], "underlap": 10, "mask": "art/figures/rig/seated-figure-head-mask.png" }
  ],
  "sway": [{ "id": "ponytail", "driver": "wind" }],
  "blink": { "min": 3, "max": 7 },
  "still": [[372, 520, 700, 1024]]
}
```

Bone weights sum to 1; `underlap` (>= 6 px) is how far a piece's art continues under its neighbour so a
bend never opens a gap; `still` rects never move. Then render a comparison clip (old vs rig) and a frame
strip, and check for holes inside the outline at the breath peak before showing anyone.

**Why the earlier "never warp" rule changed:** warps failed when they stretched the whole still (the bench)
or slid a hard-edged cut-out head. A weighted mesh with soft masks, weight 0 on everything fixed and
underlap at the joins is a different thing, and it is what every smooth reference does.

## Fixing frame jumps in a strip without regenerating

A walk strip that pops (one step 2.7 to 3.4x the median), spikes or seams can usually be re-cut from the
clip it came from instead of regenerating:

1. **Re-pick the loop:** try every cycle start and length in the whole clip.
2. **Sample evenly in time:** a stride of ~24 clip frames into 16 cells lands 1, 2, 1, 2 frames apart (an
   uneven pace). Make each in-between position by **local optical-flow interpolation** of the two clip
   frames around it (OpenCV DIS flow both ways, warp and blend), never a cross-fade.
3. **Score each candidate with the guard's own limits** (pop 2.6, spike 2.0, seam 1.8, jitter 0.9, plus
   the colour check and any prop checks the project adds); keep the strip's size, cell size, baseline and
   stand cell.

The reference project's three failing strips all passed this way: pop 2.74 to 2.40, 2.79 to 2.46, 3.36 to 2.13; seam
2.19 to 1.11. With local-ai-art this is one command:
`loop-repick CLIP.mp4 --like art/people/walker-cycle.png --out art/people/walker-cycle.png --cells 16 --guard`.
Regenerate only when no cut of the clip passes.

## Generation settings that keep motion smooth (local stack)

- One figure, one clip: animate the figure's own painting over flat green, walking in place, static
  camera; cut every frame from that one clip.
- 81 frames (5 s at 16 fps); 121 drifts more. Re-seed when a hand or face melts.
- Wan for visible motion, AnimeGen for calm faces (it barely moves in loop mode).
- Loops: `animate --loop`, then blend the seam (`polish-loop --blend 12`); seam <= ~1.2x the median step.
- No see-through materials on green (a clear plastic prop vanished with the key): frost it in the source
  first.
- Plain English about motion: "chest rises gently", not "breathes" (draws breath puffs).
- Cut evenly: soles pinned to one baseline, torso to one column, 12 to 20 cells (8 is choppy).

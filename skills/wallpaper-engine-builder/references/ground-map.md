# Ground map: measure the painting before anything moves over it

A ground map is what was measured on a painted plate, so that anything moving over it (walkers,
shoppers, boats, cars) is placed, sized and hidden from the painting, never by hand and never from the
code-drawn scene's camera. Generated plates rarely match the code's perspective: in the reference project,
walkers placed from the code's camera floated in a shop, changed size beside a vending machine and clipped
through a sign, round after round, until the plate was measured.

One JSON file beside the plate, `art/plates/<scene>/ground-map.json`, read by the scene's world module
(the code that turns floor points into screen positions) and by the unit tests. Put only measured values
in it; leave an area out rather than guess. Register the plate in `art/assets.json` with its ground map,
so the plate's `<plate>.map.json` carries the floors and occluders too (`regression-guard.md`).

**Coordinates are canvas px of your span**: the same device-pixel canvas the engine draws (origin at the
top-left of the span's bounding box, see `span-and-layout.md`). A plate that covers one screen is measured
in span coordinates, not in the plate's own pixels, so the map survives a re-cut of the plate. To convert,
add the plate's origin offset: a plate pixel `(px, py)` is at span `(screen.x + px * s, screen.y + py * s)`,
where `screen` is that screen's rect in the profile's `span.screens` (or Get-WallpaperHostInfo's
`span.screens`) and `s = screen.w / plate width` (1 for a plate made at the screen's size).

**Measuring pixels:** any image editor that shows the cursor's pixel position (open the plate at 100%,
then add the offset above), or a cursor readout you add to the harness, which reads span coordinates
directly.

## Contents

- Format (format 1)
- Projection
- Measuring procedure

## Format (format 1)

| Key | What | Measure it from |
|---|---|---|
| `plate` | the painting this map belongs to (path) | |
| `horizon.vp` | `[x, y]`: the painting's vanishing point; its y is the horizon | the floor's or street's converging edges (kerbs, floor tiles, shelf bases), not the code-drawn scene |
| `personHeight` | `perPxBelowHorizon` (k: a standing person's height in px = k x (feet y - horizon y)), `worldHeight`, `camera` (= worldHeight / k), `references` (the objects k was calibrated on) | two or more objects of known size standing on the floor: a door (~2 m), shelves (~2.1 m), a vending machine (~1.8 m) |
| `floors` | walkable areas, each with a `kind`: `worldX` (a band between two world X values, e.g. a road between kerbs), `band` (a floor between a top line and a front edge), `places` (reachable only at listed places), `line` (a pavement at one y) | kerbs, steps, floor edges |
| `doors` | doorways: jambs and steps | the painted door frame and threshold |
| `occluders` | what hides a walker, each with a `kind`: `clipX` (a wall: cut the walker at x), `sprite` (a prop cut out of the plate and drawn again at its depth: `image`, `rect`, `feetY`), `landmark` (walkers stand in front of it) | wall edges, foreground props |
| `depthOrder` | the draw order, back to front, in words | |
| `places` | named floor points `[x, y]`; the engine turns each into world `[X, z]` through the horizon | where people stop: a door, a shelf, a machine, a stall |
| `lanes` | named world X values of the walking lanes | |
| `far` | the depth `z` where people appear and vanish, and `fade`: they fade into the haze over the last `fade` depth units before `z` | the far end of the street, where the painting is hazy |
| `paths` | the walkers' trips, each with a `start`, `steps` (`{ to, face }` or `{ stop: <seconds>, face }`; `face` is `toward`, `away`, `left` or `right`), the strip (`clip`), start time `t0`, `period` (one trip every `period` s; make it divide the loop) and `kind` (which walker makes the trip: your engine's own values, e.g. an index into its walker list); plus side-to-side `crossers` | |

Path points are a place name, `{ lane, z }`, or `{ lane, zOf: place, dz }` (on that lane, at the named
place's depth plus `dz`), with `z: "far"` for the far end. **Crossers** walk side to side along one floor
line (e.g. a pavement across every screen) rather than into the picture; the reference project gave them
`feetY` (the line), `k` (their scale), `speedPx`, `gait` (stride cycles a second), `x0`..`x1` (off-screen
start and end) and `trips` (`dir` 1 left to right or -1, `t0`, `kind`), one trip each per loop and never
two at once. Add a `note` to any entry saying what it was measured on; add `measured` (when and against
what) at the top. More terms: `glossary.md`.

A minimal map:

```json
{
  "format": 1,
  "plate": "art/plates/<scene>/<scene>-center.png",
  "measured": "<date>, sized against <object> and <object>",
  "horizon": { "vp": [<x>, <y>] },
  "personHeight": { "perPxBelowHorizon": <k>, "worldHeight": <h>, "camera": <h / k>,
                    "references": [{ "what": "<door>", "base": <feet y>, "metres": 2.0, "personPx": <px> }] },
  "floors": { "road": { "kind": "worldX", "left": <X>, "right": <X> } },
  "doors": { "shop": { "leftJamb": <x>, "step": [[<x>, <y>], [<x>, <y>]] } },
  "occluders": { "wall": { "kind": "clipX", "x": <x> },
                 "sign": { "kind": "sprite", "image": "art/plates/<scene>/sign.png", "rect": [<x>, <y>, <w>, <h>], "feetY": <y> } },
  "depthOrder": ["plate", "walkers by depth, far first, each clipped by its occluder", "sign at its own depth"],
  "places": { "door": [<x>, <y>] },
  "lanes": { "toward": <X>, "away": <X> },
  "far": { "z": <z>, "fade": <units> },
  "paths": { "street": { "start": { "lane": "toward", "z": "far" }, "steps": [{ "to": "door", "face": "<facing>" }],
                         "clip": "art/people/<walker>-cycle.png", "t0": <s>, "period": <s>, "kind": "<walker kind>" } }
}
```

## Projection

With the vanishing point `vp` and `camera` from the map, a floor point at world X and depth z is at

- `x = vp.x + X * 1000 / z`
- `y = vp.y + camera * 1000 / z`

and a person standing there is `worldHeight * 1000 / z` px tall. Inversely, a canvas floor point
`at(x, y)` is at

- `z = camera * 1000 / (y - vp.y)`
- `X = (x - vp.x) * z / 1000`

These agree with the height scale: `y - vp.y = camera * 1000 / z`, so a person's height
`worldHeight * 1000 / z = k * (y - vp.y)` when `camera = worldHeight / k`. Only points below the horizon
(`y > vp.y`) are on the floor.

The 1000 is a fixed focal length in px. X, z, `worldHeight` and `camera` share one world unit of your
choosing (only ratios matter: a person's `worldHeight` of about 1 is fine); depth z, the `lanes`, `far.z`,
`far.fade` and `dz` are all in that unit.

## Measuring procedure

1. **Horizon and two size references first.** Find the vanishing point from converging floor or street
   edges and record `horizon.vp`. Calibrate k on two or more objects of known size standing on the floor:
   a person standing at the object's base is `personPx = objectPx x personMetres / objectMetres` px tall
   (personMetres ~1.7), and `k = personPx / (base y - horizon y)`. Record each object in `references` and
   check that they give the same k. As an example tolerance, keep them within about 3% (the reference
   project's two references agreed to under 1%); if they disagree by more, the horizon is wrong, so
   re-measure it before anything else.
2. **Floors and occluders next**, only the ones the paths need: where each floor really is and how deep
   (a shop's visible floor may be a strip of a few dozen px between the step and the shelves' base; a
   walker "deeper inside" above that line floats), the doors, the wall edges as clip lines, and the
   foreground props cut out of the plate and redrawn in depth order (behind it: covered; in front: not).
   Write the `depthOrder`.
3. **Then the paths.** Name the places, set the lanes and the far depth, and write each trip. Nothing pops
   in or out: people appear and vanish far off in haze, behind a wall edge or through a door, never by a
   fade in the open street. Face the way of travel: front or back views along the street, profiles when
   turning to a shop, a stall or a machine.
4. **Check every path.** Render a frame strip of each path (about 8 frames across it, cropped on the area)
   and look at the feet on the floor, the size against the props, the occluders and the exit before
   installing. Simulate the whole loop for walkers that overlap each other.
5. **Make it a test.** The unit tests read the same map: every path point is on a floor, every exit is
   far, behind an occluder or in a door, and the scene's approved list names the map's checks. A refactor
   is proven by identical output (every walker position over the loop and every frozen frame unchanged).

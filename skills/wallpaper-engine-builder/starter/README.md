# Starter wallpaper

A small, complete Wallpaper Engine web wallpaper: a night valley with a clock, drifting mist, and windows that glow
with your music. It uses no libraries, so there is nothing to install besides Node 20 or newer.

| Command | What it does |
|---|---|
| `npm start` | Shows it in a browser at http://127.0.0.1:8080, with pretend music and a settings panel |
| `npm run guard` | Runs the tests and checks the build. The guarded installer runs this first |
| `npm run build` | Writes the finished wallpaper to `dist/` |

| File | What is in it |
|---|---|
| `src/settings.js` | The settings users see in Wallpaper Engine. `project.json` is made from this list |
| `src/core.js` | Loop time, frame limit, music follower and clock text. No page or GPU, so the tests can run it |
| `src/scene.js` | The picture: one WebGL2 shader |
| `src/main.js` | Connects Wallpaper Engine, the settings, the music and the picture |
| `art/` | Your painted background, if you have one |

Three rules keep it smooth:

1. Every movement goes through `t`, which runs from 0 to 1 every two minutes and comes from the PC's clock. Use whole
   numbers of cycles, `sin(TAU * 3.0 * t)`, or the picture jumps when the loop starts again.
2. Music changes light, not shape.
3. Nothing is drawn while Wallpaper Engine has the wallpaper paused.

**The title in Wallpaper Engine** is `TITLE` in `src/settings.js`. Change it before the first install.

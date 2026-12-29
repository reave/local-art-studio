# Editing a project by hand

`new` writes a normal HyperFrames project. Edit `index.html`, then run `check`, `snapshot` and `render` again. `new` never touches a project it already made, so edits are safe.

## The rules a page must follow

HyperFrames moves the page to each frame's time and takes a picture. So everything must depend on that time alone:

- **One root** with `data-composition-id`, `data-width`, `data-height` and `data-duration`. Change `data-duration` when the video gets longer.
- **Every timed element** has `class="clip"`, `data-start` and `data-duration`, in seconds. Give it an `id`.
- **One paused GSAP timeline**, stored as `window.__timelines["main"]`. The third argument of `fromTo` is the time in seconds.
- **Nothing random or live:** no `Math.random()`, `Date.now()`, timers or network requests.
- **Files stay in `assets/`.** A web address needs the network, and a commercial render leaves out files from outside the project.
- **Animate a wrapper, not the `<video>` or its timing.** Each scene has one: `#s1` fades and `#s1-move` moves.

`video.mjs docs data-attributes` and `docs gsap`, `docs compositions`, `docs audio` have the details, offline.

## Recipes

A title card at the start: give it a higher `z-index` than the captions, and a solid background.

```html
<div id="title" class="clip" data-start="0" data-duration="2.5"
     style="position: absolute; inset: 0; z-index: 90; display: grid; place-items: center;
            background: #0b0d12; color: #fff; font: 600 96px/1.2 'Inter'">The Pale Lamp</div>
```

```js
tl.fromTo("#title", { opacity: 1 }, { opacity: 0, duration: 0.5, ease: "none" }, 2);
```

Another font: put a `.woff2` file you may use in `assets/` and add an `@font-face` rule like the Inter one.

A clip's own sound: replace `muted` with `data-has-audio="true"` on its `<video>`.

A second song: another `<audio>` with its own `id`, `data-start`, `data-duration` and `data-volume`.

## Changing the pinned version

Maintainers only. HyperFrames releases almost daily, so the version is pinned. To move it: edit `assets/hyperframes/package.json`, run `npm install --package-lock-only --ignore-scripts` there, install it with `setup --install`, run a real render, and update the version in `tools/third_party.py`. Prefer a release that is a few days old.

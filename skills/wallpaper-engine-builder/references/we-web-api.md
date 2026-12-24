# Wallpaper Engine web wallpaper API: verified facts

Each line says where it was verified. "Docs" lines were read on 2026-11-25; "Observed" lines come from
probes on one desk (Wallpaper Engine 2.8.42, CEF 146.0.11 / Chromium 146.0.7680.179). Re-check the docs
after a major Wallpaper Engine update.

## Contents

- Project and files
- `window.wallpaperPropertyListener` (docs: web/api/propertylistener.html)
- Properties (docs: web/customization/properties.html, displaycondition.html)
- FPS (docs: web/performance/fps.html)
- Audio (docs: web/audio/visualizer.html)
- Media integration (docs: web/audio/media.html)
- RGB plugins (docs: web/api/rgb.html)
- Debugging (docs: web/debug/debug.html)
- Command line (help: functionality/cli.html)
- Multi-monitor (help: general/multiscreencenter.html, plus observation)
- Stop rules (observed)
- Unverified (test before relying on it)

## Project and files

- A web wallpaper is a folder with `index.html` (or another entry) and `project.json`:
  `{ "file": "index.html", "type": "web", "title": ..., "general": { "properties": {...} } }`.
  Import by dragging the HTML onto Create Wallpaper; WE copies projects into
  `<wallpaper_engine>\projects\myprojects\<folder>\` (docs: web/first/gettingstarted.html). Writing a
  folder there directly with `project.json` also works (Observed: `scripts/Install-Wallpaper.ps1` does this).
- Bundle every asset locally; the docs advise against loading important files from the web. Video in
  web wallpapers: `.webm`, `.ogg`, `.ogv` only (docs: web/overview.html).
- The page runs from `file:///...`; `fetch()` of a file inside the project works (Observed). A
  cross-origin `fetch` of an Atom feed worked too (observed in the reference project); the docs say nothing
  about CORS.
- Large inlined assets work but bloat: the reference project's `main.js` reached ~128 MB with PNG plates inlined as
  data URLs. Prefer separate files fetched locally.

## `window.wallpaperPropertyListener` (docs: web/api/propertylistener.html)

Assign it at the top level of a script, not inside `onload`.

- `applyUserProperties(properties)`: once at load with every property, then with **only the changed
  ones**. Each entry is `{ value }` (combos also `text`). Check `if (properties.key)` before use.
  Observed: WE also sends its own keys (`schemecolor`, `wec_brs`, `alignmentfliph`, `audioprocessing`...);
  ignore unknown keys.
- `applyGeneralProperties(properties)`: on load and when WE's main settings change. Only `fps` is
  documented. Observed: it carries other keys too (`apprules`, `adjustdwmcolormode`...).
- `setPaused(isPaused)`: optional; WE freezes the render process anyway.
- `userDirectoryFilesAddedOrChanged(propertyName, changedFiles)` and `userDirectoryFilesRemoved(...)`:
  for a `directory` property in `fetchall` mode.

## Properties (docs: web/customization/properties.html, displaycondition.html)

- Types: `color`, `slider`, `bool`, `combo`, `textinput`, `file`, `directory`.
- Colour value: three 0-1 numbers in a string, `"1.0 0.1 0.25"`.
- File values need `'file:///' + value`. Directory `ondemand` mode:
  `window.wallpaperRequestRandomFileForProperty(name, (name, filePath) => ...)`.
- Keys: English letters and digits only.
- `project.json` shape (verified by reading installed Workshop wallpapers): `general.properties.<key>` with
  `order`, `text`, `type`, `value`; sliders add `min`, `max` and optionally `step`, `fraction`,
  `precision`; combos add `options: [{label, value}]`; `condition: "key.value == true"` hides a property
  unless it holds. `"supportsaudioprocessing": true` in `general` marks an audio wallpaper.
- Observed: `&&` in a condition works. `||` and string comparisons (`scene.value == 'night'`) were planned
  with numeric fallbacks; check them in the editor before relying on them.
- Localization: a `project.json` `localization` object keyed by language (`en-us`, `de-de`...) with `ui_`
  tokens; WE picks the language from its General tab. No JavaScript API for the language is documented
  (docs: web/customization/localization.html).

## FPS (docs: web/performance/fps.html)

`applyGeneralProperties` gives `properties.fps`; the wallpaper limits itself (return early from rAF
callbacks that are not due). The doc example applies the limit only when `fps > 0`.

## Audio (docs: web/audio/visualizer.html)

- `window.wallpaperRegisterAudioListener(callback)`: register once, at the end of `body`, not in `onload`.
- The callback gets 128 numbers: 0-63 left channel, 64-127 right, each from bass to treble.
- About 30 calls a second. Values are usually 0-1 but can exceed 1: clamp.
- WE sends no audio unless a listener is registered; the editor adds `supportsaudioprocessing` when it
  sees one.
- Which frequency each bin covers is not documented: calibrate with a sine sweep.
- Observed: levels depend on WE's recording device and volume (peak ~0.035 at volume 50, ~2.7 at 200).
  Use automatic gain with a low silence floor.

## Media integration (docs: web/audio/media.html)

Data comes from the Windows media session. Each listener fires only when its part changes.

| Register | Event fields |
|---|---|
| `wallpaperRegisterMediaStatusListener` | `enabled` |
| `wallpaperRegisterMediaPropertiesListener` | `title`, `artist`, optional `subTitle`, `albumTitle`, `albumArtist`, `genres`, `contentType` (`music`, `video`, `image`) |
| `wallpaperRegisterMediaThumbnailListener` | `thumbnail` (base64 PNG usable as `src`), `primaryColor`, `secondaryColor`, `tertiaryColor`, `textColor`, `highContrastColor` |
| `wallpaperRegisterMediaPlaybackListener` | `state`, compared with `window.wallpaperMediaIntegration.PLAYBACK_PLAYING / PLAYBACK_PAUSED / PLAYBACK_STOPPED` |
| `wallpaperRegisterMediaTimelineListener` | `position`, `duration` (seconds); not all players send it |

No app name and no playback controls. Observed constant values: `STOPPED 0, PLAYING 1, PAUSED 2`. The
doc page has two inconsistent examples; trust the constants object.

## RGB plugins (docs: web/api/rgb.html)

`window.wallpaperPluginListener = { onPluginLoaded(name, version) }` (`led`, `cue`);
`window.wpPlugins.led.setAllDevicesByImageData(data, width, height)`.

## Debugging (docs: web/debug/debug.html)

Settings > General > **CEF devtools port** (docs suggest 8080), then open `localhost:<port>` in Chrome and
pick the wallpaper. `scripts/Read-ProbeOverCdp.mjs` uses the same endpoint from Node.

## Command line (help: functionality/cli.html)

`wallpaper64.exe -control <command>` while the app runs. Read-only: `getWallpaper [-monitor N]`
(Observed: printed nothing on 2.8.42). State-changing, so ask first: `openWallpaper -file <path>
[-monitor N]`, `applyProperties -properties RAW~({...})~END`, `pause`, `play`, `stop`, `mute`,
`unmute`, `nextWallpaper`, `closeWallpaper`, `openPlaylist`, `openProfile`, `hideIcons`, `showIcons`.

## Multi-monitor (help: general/multiscreencenter.html, plus observation)

A wallpaper spanning monitors is laid out by pixel resolution, not physical size. Observed with
"Stretch single wallpaper" on a staggered desk: one page covering the Windows bounding box, each screen at
its Windows offset. With "Wallpaper per display", each copy is its own page; copies stay in step only if
time comes from the wall clock.

Wallpaper Engine keeps the layout in its `config.json` at `<windows user>.general.wallpaperconfig`
(`layout`, and one `selectedwallpapers.MonitorN` entry per screen); Get-WallpaperHostInfo reports both
read-only. Reading the span, bezels and staggered screens, and the repair when WE loses the span (only one
screen shows the wallpaper): `span-and-layout.md`.

## Stop rules (observed)

While a game stop rule (or "Other application fullscreen") pauses Wallpaper Engine, the desktop shows
Windows' own wallpaper, the old desktop picture, not a frozen frame of the web wallpaper. A wallpaper can
offer a static spanned image rendered from itself for the user to set as the Windows background; setting
it changes Windows, so only with the user's OK. Whether a stop rule unloads or freezes the page is
unverified (watch the probe's log after a game).

## Unverified (test before relying on it)

HDR output from a web wallpaper; which monitor drives rAF in span mode; audio bin frequencies; whether a
game stop rule unloads or freezes the page; `||` and string comparisons in conditions; what
`-halfresolution` does to a web wallpaper; whether WebGPU is usable inside WE's CEF.

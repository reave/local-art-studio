---
name: motion-video
description: Turn images and clips into one finished video on the user's own PC (Windows), free, with HyperFrames - scenes in order with cross-fades, slow zooms and pans, captions, titles and music, rendered to MP4, WebM or GIF. Use whenever the user, a task or another skill wants to edit, assemble or finish a video from art they already have or that local-ai-art makes - a slideshow, trailer, showreel, map reveal, character intro, social clip or captioned loop - or mentions HyperFrames. Also use to change, check or re-render such a project. Not for generating a moving clip from one image (local-ai-art `animate`), Wallpaper Engine wallpapers (wallpaper-engine-builder) or animated map layers (tabletop-maps).
---

# Finished videos from local art

local-ai-art makes pictures and short clips. This skill puts them together: a project folder with an `index.html` that HyperFrames (Apache-2.0, by HeyGen) renders to a video with headless Chrome and FFmpeg. It needs no GPU, no account and no paid service.

`<skill>` is the folder this SKILL.md is in. Everything goes through one script, the same from PowerShell and from a Bash tool:

```
node "<skill>/scripts/video.mjs" status
```

Always use this script, never `npx hyperframes`: it runs the pinned version with usage reporting and self-update off, and checks licences before a render.

## Setup

`status` exits 2 and marks what is MISSING when something is not installed.

1. Run `setup --plan`. It changes nothing. Show the user what it lists: the packages, their licences, the sizes and the folder.
2. **Only after the user's yes**, run `setup --install`. It installs the versions in `assets/hyperframes/package-lock.json` into the user's `local-art-studio` folder, and a headless Chrome when there is none.
3. Node.js 22.19+ and FFmpeg are not installed for the user. The plan prints the `winget` line for a missing one; a new terminal is needed afterwards. An FFmpeg that is not on PATH can be named in `HYPERFRAMES_FFMPEG_PATH` and `HYPERFRAMES_FFPROBE_PATH`.

If `node` itself is not found, the user needs Node.js first: `winget install OpenJS.NodeJS.LTS`.

## Making a video

1. **Get the art.** Use the user's files, or make them with local-ai-art at the video's shape (1216x832 for landscape, 832x1216 for portrait), then `upscale` for a sharp 1080p. Look at every picture first.
2. **Write `scenes.json`** (format below) and make the project: `new DIR --scenes scenes.json`. For a plain slideshow, list the files instead: `new DIR a.png b.png clip.mp4 --seconds 4`.
3. **Check:** `check DIR`. Fix every error.
4. **Look:** `snapshot DIR --at 1,5,9` writes PNGs under `DIR/.hyperframes/artifacts/snapshots` and prints where. Open them with the Read tool: one per scene, plus one inside a fade. Is a caption over a face, or a subject cropped away?
5. **Render:** `render DIR -q draft` for a first look, then `render DIR`. The `output <path>` line names the file. Give the user that file.

### scenes.json

```json
{
  "size": "1920x1080", "fps": 30, "fade": 0.6,
  "music": "theme.mp3", "music_volume": 0.6, "commercial": true,
  "scenes": [
    { "media": "keep.png", "seconds": 5, "caption": "The keep at dusk", "motion": "in" },
    { "media": "rain-loop.mp4", "seconds": 8, "loop": true },
    { "media": "sprite.png", "fit": "pixel" }
  ]
}
```

Paths are relative to the JSON file. Only `scenes` and each scene's `media` are required.

| Key | Meaning |
|---|---|
| `size`, `fps` | The video's size in even pixels (default 1920x1080) and frame rate (30). Portrait is `1080x1920`. |
| `seconds` | Length of a scene. On top, the default for every image (4). A clip runs its full length by default. |
| `fade` | Cross-fade between scenes in seconds (0.6). Scenes overlap by this much; `0` cuts. |
| `music`, `music_volume` | One audio file under the whole video, and its level from 0 to 1 (0.7). It does not repeat. |
| `commercial` | `true` when the video will be sold or used for business (see **Licences**). |
| `media` | A PNG, JPG or WebP image, or an MP4, WebM or MOV clip. A clip's own sound is not used. |
| `caption` | Text low in the frame. `\n` starts a new line. |
| `motion` | `in`, `out`, `left`, `right` or `none`. Images that fill the frame alternate `in` and `out` by default. |
| `fit` | `cover` fills the frame and crops, `contain` shows all of it, `pixel` enlarges pixel art by a whole number. |
| `loop` | `true` repeats a clip to fill `seconds`. Only for a seamless loop (`animate --loop`). |

For anything else (a title card, a split screen, text that moves with the music), edit the project's `index.html`. Read `references/editing.md` first.

### Commands

| Command | What it does |
|---|---|
| `setup --plan` / `setup --install`, `status` | See **Setup**. |
| `new DIR ... [--size] [--fps] [--seconds] [--music] [--commercial]` | Make a project. Options win over `scenes.json`. It never writes into a folder that has files in it. |
| `check DIR`, `lint DIR` | Find mistakes: timing, text off the frame, weak contrast. |
| `snapshot DIR --at 1,5` | Save frames as PNGs. |
| `render DIR [-o FILE] [-q draft] [--format mp4, webm, mov or gif] [--gpu]` | Render. `--gpu` encodes on the graphics card. WebM and MOV keep transparency. |
| `preview DIR --background` / `preview DIR --stop` | Open HyperFrames' editor in the user's browser / stop it. Always stop it when the user is done. |
| `info DIR`, `compositions DIR`, `beats DIR` | Facts about a project; `beats` finds the beats in its music. |
| `docs [TOPIC]`, `<command> DIR --help` | HyperFrames' own help, offline. |

**DIR comes first**, then the options. Exit codes: 0 done, 1 an error or a failed check, 2 not set up, 5 restricted art in a commercial video.

## Licences

- **Ask what the video is for** when the user hasn't said. If it will be sold, advertise something or go on a business channel, set `commercial` (or pass `--commercial`).
- `new` and `render` read which models made each file from the record ComfyUI leaves in it. A commercial video with restricted art, such as a NoobAI-XL picture, stops with **exit code 5**, even when the user accepted that model's licence. Remake the art with a commercial-safe model (`txt2img --model sdxl_base --commercial`). Never get around it by re-saving the file or dropping `commercial`.
- **The check can't see everything.** A picture saved again by an image editor, a `repaint` from 0.7.0 or earlier, and any music have no record. A commercial run lists those under `CHECK`: show the user that list and ask where each came from.
- Music and fonts need their own licence. Don't add music the user didn't supply.
- HyperFrames is Apache-2.0. GSAP, which moves the scenes, has its own no-charge licence.

## Rules

- **Free and local only.** HyperFrames also has cloud rendering, sharing, sign-in, paid plans and AI media commands. The script refuses them. Don't call them another way.
- **What goes online:** the setup downloads. A render of a project made by `new` contacts nothing outside the PC. A font that isn't in the project's `assets` can make HyperFrames ask Google Fonts for it, and `check --faces` (off by default) downloads a vision library.
- **Rendering uses the CPU hard.** Ask before a long render while the user is gaming.
- No real people's likeness and no copied characters or logos, the same as local-ai-art.

## When something breaks

- **"not set up" (exit 2):** run `status`, then follow **Setup**.
- **A blank or black scene:** the file in `assets` can't be read by Chrome. Convert a clip to H.264: `ffmpeg -i in.mov -c:v libx264 -pix_fmt yuv420p out.mp4`.
- **A slow render:** use `-q draft` while editing, a smaller `size`, or `--gpu`.
- **The wrong letters in a caption:** the bundled Inter covers Latin letters only. For another script, add a font (`references/editing.md`).

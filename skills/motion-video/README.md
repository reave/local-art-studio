# motion-video - finished videos from your art

Lets Claude turn your pictures and clips into one video with cross-fades, slow zooms, captions and music. It renders on your own PC with [HyperFrames](https://github.com/heygen-com/hyperframes). No account, no cloud and nothing to pay.

## What you need

- **Windows 10 or 11** and **Claude Code**. No graphics card is needed.
- **Node.js 22.19 or newer:** `winget install OpenJS.NodeJS.LTS`
- **FFmpeg:** `winget install Gyan.FFmpeg`

## Setup

Ask Claude to set it up, or run it yourself:

    node scripts\video.mjs setup --plan       # looks, prints what it would do, changes nothing
    node scripts\video.mjs setup --install    # installs a pinned HyperFrames and a headless Chrome

It installs into `~\.claude\local-art-studio\motion-video\`, outside this folder.

## Licences

HyperFrames is Apache-2.0. A video you mark commercial refuses pictures made with a model whose licence restricts selling, when the picture still carries the record of what made it. You check the rest, including music.

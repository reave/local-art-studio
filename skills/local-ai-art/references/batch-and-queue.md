# Batches, review and long runs

For many images at once: a jobs file, one command, a manifest that records every result, a review page, and the habits that keep a long run safe on a shared GPU. `<comfy>` is the launcher (`comfy.ps1`).

```powershell
& $comfy status                                  # shared GPU: a game in the foreground, or someone else's queue? ask first
& $comfy batch my-project/jobs/r1.json --out my-project/art/r1 --manifest my-project/art/assets.json
& $comfy free                                    # after the batch
```

## Contents

- The jobs file
- Seeds
- Overgenerate, then pre-filter
- The manifest
- Running and resuming
- The review page
- Long runs

## The jobs file

A JSON list of jobs. Relative paths inside it (guides, init images, masks) are relative to the jobs file's folder. Paths with spaces or non-ASCII characters are fine.

```json
[
  {"id": "A-1", "code": "A", "batch": "R1", "prompt": "<full positive prompt>", "negative": "<negative>",
   "size": [1344, 768], "seed": 7001, "use": "paint",
   "pose": "guides/pose.png",
   "controls": [{"model": "cn_depth", "image": "guides/depth.png", "strength": 0.6, "end": 0.6}],
   "hires": 1.5},
  {"id": "A-2", "code": "A", "batch": "R1", "prompt": "...", "size": [1344, 768], "seed": 7002,
   "init": "earlier/pick.png", "denoise": 0.55}
]
```

| Field | Default | Meaning |
|---|---|---|
| `id` | required | Unique. Becomes the file name `<id>.png`, so no `\ / : * ? " < > |`, no leading or trailing space, no trailing dot. |
| `prompt` | required | Used exactly as written. **No quality tags or default negative are added** (unlike `txt2img`): put them in the prompt yourself. |
| `negative` | empty | |
| `size` | `[1024, 1024]` | `[width, height]`, each at least 64 and a multiple of 8. Used exactly as given: `batch` does not round it (`txt2img` rounds to 16; see `references/comfyui-basics.md`, "Size rules"). Use multiples of 16 to be safe. |
| `seed` | 0 | Always set it (see "Seeds"). |
| `model` | see below | A catalogue checkpoint id. |
| `use` | none | One of the brief `use` words; only picks the default model. |
| `batch` | `"batch"` | Sub-folder: results go to `OUT/<batch>/<id>.png`. Also a name, so the same file-name rules apply. |
| `code` | the `id` | A group name for `--only` and for review pages. |
| `pose` | none | A pose-sheet image; adds the OpenPose ControlNet at `cn_strength` 0.8 and `cn_end` 0.6 (both can be set in the job). |
| `controls` | none | A list of `{"model", "image", "strength", "end", "type"}`; defaults 0.6 and 0.6; `type` only for `cn_union`. |
| `init` | none | An image to repaint from (denoise below), or a list of two images to blend (`blend`, default 0.5). |
| `mask` | none | Needs `init`. The white or red part is repainted, in the hi-res pass too: the rest of the image is kept. |
| `denoise` | 0.55 with `init`, else 1.0 | |
| `hires` | **1.5** | A second pass at this scale. It is on unless you set `0`. |
| `hires_denoise` | 0.4, always | Set 0.3 yourself when the first pass was painted from a guide. |
| `steps`, `cfg` | the model's | |
| `parents` | none | A list of ids this job came from; kept in the manifest. |
| `loras` | none | A list of `{"name", "strength"}` naming registered LoRAs (`comfy lora list`); `strength` defaults to the LoRA's own. Their trigger words are put in front of the prompt unless `no_trigger` is true. The manifest entry records them. |
| `no_trigger` | false | With `loras`: leave the trigger words out of the prompt. |
| `commercial` | see right | Default **true when `use` starts with `tabletop-`**, else false; an explicit value always wins. A commercial job refuses (exit 5, before anything is staged) any checkpoint or LoRA whose `commercial_output` is not `yes`, even when its licence is accepted: NoobAI and any LoRA trained on it are `restricted`. Set `commercial: false` for a personal tabletop job on NoobAI. |

**The model for a job without `model`:** `style_defaults[use]` in the profile, if set; else `sdxl_base` when `use` is `paint` or starts with `tabletop-`; else `noobai` (also when there is no `use`).

**Licences first.** `batch` checks the licence of every model that the jobs it is about to run use (checkpoints, ControlNets, `cn_openpose` for a `pose`, and the base model of each LoRA) **before staging a guide or submitting anything**. If any need the user's OK it prints them all, exits with **code 5**, and the manifest is untouched. With no one to ask (an unattended run), stop there and report. Never run `license accept` yourself.

Bad input (a duplicate id, a mask without `init`, a missing guide, an unknown model) stops before the first job with a message naming it.

## Seeds

Give every `code` a block of 1000 seeds, in table order: the first code starts at 1000, the next at 2000, and so on. Option *n* of a code uses `base + n`. A related set (for example faces for the same design) can use `base + 50 + n`, and a regeneration `base + 100 + n`. Seeds then never collide, and every seed is written to the manifest, so any image can be rebuilt.

## Overgenerate, then pre-filter

Generate about **twice** as many options as you plan to show, and filter before the user sees any. Open them (a contact sheet from `sheet` is quicker). Drop what has extra or merged limbs, broken hands or faces, the wrong look (cel-shaded when painted was asked for), lettering, emblems or marks from real brands, and anything off the brief. Show the best, with the reasons for rejecting the rest. Never show an image you have not opened.

## The manifest

`--manifest` is a `.json` file (not a folder). It is **merged into, never overwritten**: before each result is added, the file is re-read from disk, the entry is merged, and the file is replaced atomically. Two runners working on the same manifest with different ids never lose each other's entries. A lock file `<manifest>.lock` guards the moment of writing; one older than 30 seconds is taken over, and a runner waits up to 90 seconds before stopping with "delete it if no batch is running".

```json
{"assets": [{
  "id": "A-1", "batch": "R1", "code": "A", "prompt": "...", "negative": "...", "seed": 7001,
  "model": "sdxl_base",
  "controlnets": [{"type": "openpose", "model": "cn_openpose", "guide": "guides/pose.png", "strength": 0.8, "end": 0.6}],
  "img2img": null, "parents": null, "hires": {"scale": 1.5, "denoise": 0.4},
  "size": [1344, 768], "file": "r1/R1/A-1.png", "generated": "2026-01-01T10:00:00",
  "status": "candidate", "supersedes": null}]}
```

`file` and every `guide` are relative to the manifest's folder. `size` is the saved image's size, after the hi-res pass (a 896x512 job with `hires` 1.5 records 1344x768).

**Status vocabulary** (what the commands set):
- `candidate`: just generated.
- `rejected`: set by `review`, with a `reject_reason`. Only a `candidate` can be rejected.
- `superseded`: an older result for the same id, after the id was generated again. The old entry's id becomes `<id>~s<seed>` and its file `<stem>~s<seed>.png`; the new entry's `supersedes` names it. Nothing is deleted.

Add your own fields (a pick, a note) in the calling skill if you need them; the commands keep fields they don't know. `review` also sets `"shown": true` on what it shows.

## Running and resuming

- `--only A,B` runs only jobs whose `code` is listed.
- `--resume` skips every id that already has a non-superseded entry whose file still exists. Use it to finish a run that stopped. Without `--resume`, running an id again generates a new result and supersedes the old one.
- `--front` queues the jobs ahead of whatever else is in ComfyUI's queue.
- A job that fails in ComfyUI is reported (`FAILED <id>`), the rest still run, and the command exits with code 1 at the end.
- **If ComfyUI dies mid-batch** (it was stopped, a game took the GPU, a crash), the batch stops with an error. Entries already saved are kept. `start` ComfyUI and run the same command again with `--resume`.
- The run prints `n/total <id> <seconds>` and an `output <path>` line for each image.

## The review page

```powershell
& $comfy review --manifest my-project/art/assets.json --selection my-project/art/selection.json --out my-project/art/review.html
```

`selection.json`:

```json
{"title": "Round 1", "intro": "Pick one per row.",
 "shown": {"A-1": "calm, good hands", "A-2": "bolder coat"},
 "rejected": {"A-3": "left hand merged with the sleeve"},
 "groups": [["Character A", ["A"], "Eight options, best first."]]}
```

`shown` is `{id: note}` for what to show; `groups` is `[title, [codes], intro]`, matched on the entries' `code` (ids not in any group go under "Other"/"Shown"). `rejected` is `{id: reason}`. The command marks those candidates `rejected` in the manifest, sets `shown` on the others, and writes **one** standalone HTML page with no scripts, fonts or network references: 1100 px JPEG thumbnails in `<out stem>_files\` beside it (transparency shown over mid grey), a link to each full file, the seed under each image, and a "Rejected" list with the reasons. Everything typed by a person is escaped. It prints `shown N rejected M` and the `output` path. A shown id that is not in the manifest is an error. A missing image file shows as "file missing" and is reported.

Open the page and show the user (or give the path). The user picks by id or code.

## Long runs

**Keep the PC awake** while a run is going (sleep stops the GPU). Optional, in the runner script:

```powershell
Add-Type -Namespace Win32 -Name Power -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint flags);'
$ES_CONTINUOUS = [uint32]2147483648; $ES_SYSTEM_REQUIRED = [uint32]1
[Win32.Power]::SetThreadExecutionState($ES_CONTINUOUS -bor $ES_SYSTEM_REQUIRED) | Out-Null
# ... run the batch ...
[Win32.Power]::SetThreadExecutionState($ES_CONTINUOUS) | Out-Null     # back to normal
```

**A heartbeat** tells you a detached run is alive. Optional:

```powershell
$log = 'my-project\art\heartbeat.log'
$beat = Start-Job { while ($true) { Add-Content $using:log "$(Get-Date -Format s) alive"; Start-Sleep 60 } }
# ... run the batch ...
Stop-Job $beat; Remove-Job $beat
```

**A detached runner** outlives the Claude session that started it, which a long batch needs. Put the work in a script that is safe to run twice (it uses `--resume`), log to a file, and start it with Task Scheduler:

```powershell
# run-batch.ps1
$comfy = '<skill>\scripts\comfy.ps1'      # <skill> = skill_dir in the profile
$log   = 'my-project\art\run.log'
$dir   = if ($env:LOCAL_ART_STUDIO_HOME) { $env:LOCAL_ART_STUDIO_HOME } else { Join-Path $HOME '.claude\local-art-studio' }
$prof  = Get-Content -LiteralPath (Join-Path $dir 'local-ai-art.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$port  = if ($prof.port) { $prof.port } else { 8188 }          # the profile's port, not a fixed 8188
& $comfy start | Out-Null
$t0 = Get-Date                                       # `start` can return before the API answers
while (((Get-Date) - $t0).TotalSeconds -lt 180) {
    try { Invoke-RestMethod "http://127.0.0.1:$port/system_stats" -TimeoutSec 5 | Out-Null; break } catch { Start-Sleep 3 }
}
# --only runs just the jobs whose code uses unrestricted models (a restricted, unaccepted model stops the WHOLE batch)
& $comfy batch my-project\jobs\r1.json --out my-project\art\r1 --manifest my-project\art\assets.json --only A,B --resume *>> $log
$code = $LASTEXITCODE                                # read it right after the call
if ($code -eq 5) { "licence not accepted: nothing was generated; the user decides in the morning" | Add-Content $log }
elseif ($code -ne 0) { "batch exited with code $code" | Add-Content $log }
& $comfy free *>> $log
exit $code
```

```powershell
$act = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument '-NoProfile -ExecutionPolicy Bypass -File "my-project\run-batch.ps1"'
$set = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 12) -AllowStartIfOnBatteries
Register-ScheduledTask -TaskName 'ArtBatch' -Action $act -Settings $set -Force | Out-Null
Start-ScheduledTask -TaskName 'ArtBatch'
# later: Get-ScheduledTask ArtBatch | Get-ScheduledTaskInfo ; and Unregister-ScheduledTask ArtBatch -Confirm:$false
```

Use full paths in a real script. Registering a task is a standing change to the user's PC: ask first, **delete the task when the batch is done** (`Unregister-ScheduledTask`), and tell the user you did. If the task shows `Queued` with nothing running, stop it and start it again. A detached run must still stop at exit code 5 and report, never accept a licence.

**Unattended means no review.** A detached run only generates. It checks the exit code (`$LASTEXITCODE`, read straight after the `comfy.ps1` call; 5 means a licence is waiting for the user, 1 means a failed job or an error) and writes it to the log. The licence check is all-or-nothing, so to get some work done while a restricted model awaits the user, put the unrestricted jobs under their own `code` values and run those with `--only`; run the rest after the user accepts. `selection.json` is written afterwards, when someone has opened the images and chosen: Claude writes it in the session where the user (or Claude, after looking at the images) decides what to show, then runs `review`. Review is a morning step, never part of the detached script.

**Never share the GPU with another heavy tool.** ComfyUI, a training run, a 3D tool and a game must not hold the GPU at once: each one's video memory use can push another out of memory or stall it. Before a long run check `status` ("other GPU apps"); if a game runs, ask. When another heavy GPU tool must run, `stop` ComfyUI first (it refuses while jobs are queued; `stop --force` loses them and needs the user's say-so). After a batch, `free`.

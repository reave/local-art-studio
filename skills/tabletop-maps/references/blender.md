# Blender and the optional 3D tools

Everything 3D (GLB scenes, STL tiles, props rendered from STL files) is optional. The 2D skill never needs any of it. A command that needs Blender exits 2 with: "this step needs Blender; run Setup-Tabletop.ps1 -Plan -Blender". Exit 2 is also the code for a profile `blender` that points at a file that is gone (below). That is `prop3d` and `render3d`; `export --to stl` needs Blender only to repair a tile that is not closed, and without one that export exits 1 naming the tile.

## How Blender is found

`tmaps.tools.blender()` (what every 3D command uses) looks in this order and uses the first hit:

1. `blender` in the profile (`tabletop-maps.json`): a path to `blender.exe`. **A configured path that no longer exists is not skipped**: there is then no Blender, nothing falls back to PATH or the install folders, and the command exits 2 with "this step needs Blender, and the profile's blender (<path>) does not exist; fix that path in tabletop-maps.json, or run Setup-Tabletop.ps1 -Plan -Blender". Fix the path or set `blender` to `null` to search again.
2. `blender` on PATH.
3. The standard install folders: `%ProgramFiles%\Blender Foundation\Blender <version>\blender.exe`. The newest version wins, compared as numbers (5.10 is newer than 5.3).

`Setup-Tabletop.ps1` follows the same rule: `-Plan` reports a profile path that is gone as `configured but missing: <path>`, searches nothing else, and (with `-Plan -Blender`) shows the download plan, whose install would record the new path in its place.

`Setup-Tabletop.ps1 -Plan` always says whether a Blender was found. When one is, `-Plan -Blender` says "Blender X found at <path>" and offers **no** download. `-Install -Blender` then only records that path in the profile. A found Blender is run for one read-only check, `blender.exe -b --factory-startup --version`, and nothing else.

Blender is always run as `blender -b --factory-startup -P <script> -- <args>` (`tmaps.tools.run_blender`), so the user's own add-ons and settings never change a result.

The render commands (`render3d preview` and `render3d stl-token`) use Cycles on the **CPU** by default: about 32 samples with the CPU denoiser when this Blender has one, one fixed sun plus ambient light, an orthographic camera. That needs no GPU and works on a PC whose graphics card is busy. `--engine eevee` is the faster option and uses the GPU.

## What `-Install -Blender` downloads (only when none is found)

Facts checked on **2026-11-29**:

| Item | Value |
|---|---|
| Release | Blender **5.2.5**, the current LTS (5.2 LTS was released 2026-07-14 and is supported until July 2028). Blender 5.3 is a regular release, not LTS. |
| File | `blender-5.2.5-windows-x64.zip` (the portable zip) |
| Size | 405,726,688 bytes (about 387 MiB), the mirror's `Content-Length` |
| Mirror | `https://mirror.blender.org/release/Blender5.2/blender-5.2.5-windows-x64.zip`. This is the official Blender mirror service: it answers with a redirect to one of the volunteer mirrors it lists. |
| URL pattern | `https://mirror.blender.org/release/Blender<major>.<minor>/blender-<version>-windows-x64.zip` |
| Checksum file | `https://mirror.blender.org/release/Blender5.2/blender-5.2.5.sha256`: one `<sha256>  <file name>` line per release file, the zip's among them |
| SHA256 of the zip | `1fad54a676c3bb08fdcb5a2ae1eaaf02f8c492af02bd5ca292bcdbb28b6bb29a`, read from that file. The installer reads the file again at install time and compares against *that*; this value is for people checking by hand (`certutil -hashfile <zip> SHA256`). |
| Licence | GPL. Blender is free software, and what you make with it is yours. |
| Install folder | `<profile folder>\blender-5.2.5`, recorded in the profile as `blender` |

The download site `download.blender.org` and the `www.blender.org/download` pages refuse automated fetches (HTTP 403), so the installer uses the mirror only. That is also why the sources above were read from the mirror, not from the release-notes pages.

**Unverified.** The LTS dates and the "5.3 is not LTS" statement come from search results quoting blender.org's release pages, which could not be fetched here. The file name, size and SHA256 come directly from the mirror. Blender's licence is stated as "GPL" without the version.

The installer: downloads the `.sha256` file and the zip into `<profile folder>\downloads`; refuses on a mismatch (it deletes the zip, exits 1 and installs nothing); unblocks and extracts the zip (with .NET's `ZipFile`, progress bar off, which is fast on Windows PowerShell 5.1) into a staging folder `<install folder>.extracting`; runs `blender.exe -b --version` on the **staged** copy; only then moves its single folder to the install folder, deletes the zip and the staging folder, and writes the profile. Never run without the user's OK.

Re-runs are safe. A zip that holds no `blender.exe` (or cannot be extracted) is deleted and the message says so. If the smoke test fails, nothing is installed, the staging folder is removed and the verified zip is kept, so the next run does not download it again. An install folder that already holds a `blender.exe` which passes the smoke test is reused (and recorded in the profile) instead of refused; one that fails it is reported as broken, and one with no `blender.exe` is reported as that.

The `.sha256` file comes from the same mirror as the zip, so it guards against a corrupted or truncated download, not against a malicious mirror.

## How `prop3d` decimates

`blender/decimate.py` takes image3d's raw GLB (about 670,000 faces) down to `--faces`. Blender's Decimate (collapse) stalls on these meshes (cracks, near-duplicate vertices, thin double shells): a plain collapse of a 667,000-face barrel stopped at 120,000. So the script:

1. Cleans: merges vertices closer than 1e-5 of the bounding-box diagonal, deletes loose parts under 0.1% of the faces (the largest part is always kept), recomputes normals.
2. Collapses with the ratio worked out after the clean-up; while the result is over 1.25x `--faces`, collapses again, up to 3 passes.
3. If it is still over 1.25x (single mesh, at most one material), rebuilds the surface with a voxel remesh at 0.5% of the bounding-box diagonal, collapses that to `--faces` and copies the vertex colours back from the cleaned mesh (nearest surface). A coverage guard then samples both surfaces (about 20,000 area-weighted points each way): the result is accepted only if 99% of the cleaned mesh lies within 1% of the diagonal of it. Cleaned-mesh samples that lie inside the candidate's volume (the inner shells image-to-3D meshes carry, which a voxel remesh rightly removes) are ignored: a sample is interior when it sits behind the face normal at its nearest point on the candidate, and the 1% limit applies to the exterior samples only. If not accepted, 0.75% is tried; if that fails too, the collapse result is kept, except that when the collapse stalled over 2x `--faces` (which `prop3d` would refuse) the built candidate with the lowest cleaned-raw-to-result p99 is used anyway, with a printed warning, and `prop3d`'s 1.25x / 2x rules then see its face count. Only when no candidate could be built is the stalled collapse result kept (and refused). The script prints which path it used, the measured distances and how many samples were interior.

Measured on live-check raws (667k faces each; the collapse stalls at 560-590k): 20,000 faces, colours kept, voxel 0.5% accepted, exterior cleaned-raw-to-result p99 0.26%, 0.43% and 0.75% of the diagonal (60-80% of the barrel's samples were interior; before the interior-aware guard the barrel read 2.56% and was refused), about 25 s each (most of it is the stalled collapse passes). The voxel path closes pin-holes and cracks and rounds off detail thinner than the voxel (about 0.5% of the diagonal), so very thin parts can fuse or vanish; the guard catches the large cases. Copying UVs and a material is coded but has not been verified on a textured input (image3d's own output is vertex-coloured, with no texture).

`prop3d` then checks the face count: over 1.25x `--faces` it warns and accepts; over 2x it exits 1 and keeps `PROP.raw.glb` (finish it with a different `--faces` or `--from-raw`).

## Optional Node tools

`-Plan` also reports these. The skill never installs them; `optimise` (see `optimise.md`) explains what each would gain and skips without them.

| Tool | Why | Install |
|---|---|---|
| Node.js 22 or newer | runs gltf-transform (`-Plan` checks the version; `optimise` itself only looks for a `node` command) | nodejs.org, or `winget install OpenJS.NodeJS.LTS` |
| `@gltf-transform/cli` (MIT) | shrinks GLB files, resizes and compresses textures | `npm install --global @gltf-transform/cli` |
| KTX-Software 4.4+ (`ktx` and `toktx`; Apache-2.0; `optimise` needs `ktx`, not `toktx`) | compresses textures to KTX2 for GPU-friendly GLBs (gltf-transform 4.x calls `ktx`) | KTX-Software release for Windows from github.com/KhronosGroup/KTX-Software/releases |

`-Plan` finds gltf-transform as a `gltf-transform` command, or as `npx --no-install @gltf-transform/cli` (so checking never downloads anything).

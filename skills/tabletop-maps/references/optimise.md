# Optional GLB optimisation

`optimise` shrinks a GLB (the 3D map or a prop) and prints how much GPU memory it needs before and after. It is
optional. A map works without it; it matters for big maps and for web viewers.

```
tabletop.py optimise IN.glb --out OUT.glb [--ktx2] [--meshopt] [--lod 0.5,0.25]
```

## What it needs, and what each tool adds

The skill never installs any of these. A missing one exits 2 and names what it would add; the input is left as it is.

| Tool | Needed for | Adds | Install |
|---|---|---|---|
| Node.js 22+ | every flag | runs gltf-transform. `Setup-Tabletop.ps1 -Plan` checks that it is 22 or newer; `optimise` itself only checks that a `node` command exists | `winget install OpenJS.NodeJS.LTS` |
| `@gltf-transform/cli` (MIT) | every flag | meshopt compression, simplify (LODs), the KTX2 commands | `npm install --global @gltf-transform/cli` |
| KTX-Software 4.4+ (Apache-2.0) | `--ktx2` | `ktx` (and `toktx`): the Basis Universal encoder gltf-transform calls. `optimise` runs `ktx --version` and exits 2 for anything older than 4.4.0 | release for Windows, github.com/KhronosGroup/KTX-Software/releases |

gltf-transform is found in this order, and nothing is ever downloaded: a `gltf-transform` command on PATH (a global
npm install); the profile's optional `gltf_transform` key (a path to the command); then
`npx --no-install @gltf-transform/cli`, which only works when the package is already in the npx cache. (`npx --yes`
would download it, so it is never used.) That last probe still asks the npm registry for package metadata (about
400 KB, no package), so it needs the network, and it gives up after 15 seconds. `Setup-Tabletop.ps1 -Plan` uses the same
lookup order (including the profile key) and checks `ktx --version` for 4.4.0 or newer, reporting the version it found.

## What the flags do

Order matters (the spec's lesson): textures to KTX2 first, then meshopt, then simplify for each LOD.

| Flag | gltf-transform commands, in order |
|---|---|
| `--ktx2` | `uastc IN S1 --slots {normalTexture,occlusionTexture,metallicRoughnessTexture} --zstd 18`, then `etc1s S1 S2` |
| `--meshopt` | `meshopt S2 S3 --level high` |
| `--lod 0.5,0.25` | `simplify S3 LOD1 --ratio 0.5 --error 0.01`, `simplify S3 LOD2 --ratio 0.25 --error 0.01`; written as `OUT.lod1.glb`, `OUT.lod2.glb` |

`uastc` vs `etc1s` is chosen per **texture slot**, not per file: `--slots` is a glob on the slot names, and the first
command only touches the data maps (UASTC, higher quality, for normals and the like). The second has no `--slots`,
so it takes the remaining PNG and JPEG textures (the colour maps) as ETC1S (smaller). This is the same split
gltf-transform's own `optimize --texture-compress ktx2` makes. The per-file form (all textures one way) is what you
get by running one command without `--slots`; this skill does not offer it.

The input is copied into the work folder under a fixed name (`0-in.glb`) and every step runs on work-folder paths only,
so a file name with `&`, `%`, `^` or spaces never reaches `cmd.exe` (npm's shims run through it).

All outputs are built in a folder under the system temp folder and moved into place only when every step has
succeeded. A failed step (exit 1) leaves no partial file and no stray temp file next to the output. Putting the files
in place is all or nothing: each existing destination is first moved into the work folder as a backup, the new files
are put in place (the main output last), and on any error the backups are put back and the message names the file that
failed (for example one a viewer holds open). A destination that is a folder is refused before anything changes.
`OUT.lodN.glb` files from an earlier run with more LODs than this run (exact pattern for this `OUT` name, regular files
only, never the input) are removed in the same step, and put back if it fails. `--out` may not be, and its LOD names
may not be, the input file. After `--ktx2`, a texture that is still PNG or JPEG is named in a warning (gltf-transform
logs a failed encode and carries on). On a timeout the step's whole process tree is killed.

## Using the result

- **The viewer must understand the compression.** `--meshopt` writes the `EXT_meshopt_compression` extension and `--ktx2` writes KTX2 textures through `KHR_texture_basisu` (names from the glTF extension registry). A viewer without a meshopt decoder or a Basis Universal (KTX2) transcoder will not show the file. three.js and Babylon.js support both once their decoders are set up, and a plain glTF loader may not (from general knowledge, not checked here). Test in the target viewer. Not tested here: no gltf-transform or `ktx` is installed on the development PC.
- **Do not reuse an optimised GLB as a prop asset.** The scene builder's own GLB reader refuses meshopt, Draco and sparse files, so a prop whose `asset` is such a file becomes a plain placeholder box in `export --to glb` and the generic package. Keep the uncompressed `PROP.glb` for the layout and optimise only the finished scene.
- **Optimised files are outside the export's manifest.** `optimise` writes only the GLBs you name. They are not listed in the package's `manifest.json` (no size or sha256 for them), and the `models` licence record (for example a prop's restricted DINOv3 encoder) stays with the source export; keep that manifest beside them and carry the licence note with the file.
- `render3d preview` of an optimised file is not tested; preview the source GLB.

## The GPU estimate

Printed before and after, from the file alone (no GPU, no viewer):

- **Vertices:** the byte size of every accessor used by a mesh attribute (counted once, so shared accessors are not doubled).
- **Indices:** the accessors used as indices.
- **Textures:** a PNG or JPEG is uncompressed RGBA, `w x h x 4 x 4/3` (the 4/3 is the mip chain). A KTX2 image is its GPU size, read from the KTX2 header's level index: the levels' uncompressed byte lengths, or, for Basis Universal data, the BC7 blocks it is transcoded to on desktop GPUs (16 bytes per 4x4 block, all levels). It is an estimate; a viewer may transcode to a different format.

`meshopt` quantises first (positions to 16-bit integers, texture coordinates to 16-bit, colours to 8-bit, normals to
8-bit), so the accessor types in its output are smaller and the estimate shows a geometry saving; the compression itself
only shrinks the file. The big GPU saving still comes from KTX2 textures.

## Facts checked (2026-11-29)

Read as data from the official sources; the tool's own `-h` output is authoritative for your installed version.

- Docs index: https://gltf-transform.dev/cli lists `meshopt` ("Compress geometry and animation with Meshopt"), `simplify` ("Simplify mesh, reducing number of vertices"), `etc1s` ("KTX + Basis ETC1S texture compression") and `uastc` ("KTX + Basis UASTC texture compression"). There is no `ktx2` command; the two Basis commands are the KTX2 route. Per-command flag tables are not on that page, so they were read from the CLI source, `packages/cli/src/cli.ts` in https://github.com/donmccurdy/glTF-Transform (package `@gltf-transform/cli` 4.5.1, main as of 2026-10-16).
- `meshopt <input> <output>`: `--level medium|high` (default high), `--quantize-position|-normal|-texcoord|-color|-weight|-generic <bits>`, `--quantization-volume mesh|scene`.
- `simplify <input> <output>`: `--ratio <0-1>` (target ratio of vertices to keep), `--error <fraction of mesh radius>`, `--lock-border <bool>`. The help advises a `weld` first for best results; flat-shaded meshes (this skill's) share few vertices, so expect LODs to reduce less than the ratio.
- `etc1s` and `uastc <input> <output>`: `--slots <glob>`, `--pattern <glob>`, `--resize <px>`, `--mipmaps <bool>`, `--filter`, `--filter-scale`, `--jobs <n>`. `etc1s` adds `--quality 1-255`, `--compression 0-5`, `--rdo`, `--rdo-threshold`, `--max-endpoints`, `--max-selectors`. `uastc` adds `--level 0-4`, `--rdo`, `--rdo-lambda`, `--zstd 0-22` and the other `--rdo-*` options. The help says to use UASTC for normal maps and ETC1S for other textures.
- **toktx vs ktx.** The task text and older docs say `toktx`. Version 4.5.1's source checks for a `ktx` command and a `ktx --version` of 4.4.0 or newer (source constant `KTX_SOFTWARE_VERSION_MIN = '4.4.0'`). KTX-Software 4.4+ installs both `ktx` and `toktx`, so one install covers both, but `optimise --ktx2` looks for `ktx` and says so when it is missing.
- KTX2 header layout (Khronos KTX 2.0 specification): 12-byte identifier, then `vkFormat`, `typeSize`, `pixelWidth`, `pixelHeight`, `pixelDepth`, `layerCount`, `faceCount`, `levelCount`, `supercompressionScheme` as little-endian 32-bit integers; the level index starts at byte 80, 24 bytes per level (`byteOffset`, `byteLength`, `uncompressedByteLength`, 64-bit), level 0 first. Basis Universal files have `vkFormat` 0.

**Unverified:** a real run (no gltf-transform or ktx is installed on the development PC, so the real-run test skips); the UASTC `--zstd 18` and `--error 0.01` choices are this skill's defaults, not tested on a real map; whether the second pass (`etc1s`) skips textures the first pass already made KTX2 is taken from gltf-transform's own `optimize` using the same sequence.

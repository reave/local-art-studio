# TaleSpire: what is possible, and what is manual

Researched on **2026-11-29** from public pages only. Nothing here was tried in TaleSpire. Every step that touches TaleSpire is the user's own manual step, and anything marked "unverified" could not be confirmed from a page.

## The route this skill chooses

**Reference only, plus an optional manual custom-asset route for single props.** Nothing the skill exports opens in TaleSpire.

- TaleSpire builds scenes in-game from its own tiles and props. It has no map-image or UVTT import and, as far as the sources below show, no GLB map import. A painted map (`map.png`) and the `layout show` preview are used as a **reference** while building the scene by hand, or shown to players outside the game.
- A 3D prop from this skill (`prop3d` writes `PROP.glb`) can in principle become a TaleSpire custom asset, but only as an **asset bundle** through a **community plugin**. An asset bundle is Unity's own format, so Unity is the assumed tool, but the plugin's page does not name Unity. That is a manual, at-your-own-risk route. The skill does none of it and installs none of it.

## What the research found

| Question | Finding | Source (read 2026-11-29) |
|---|---|---|
| Does any route take a GLB directly? | Not found. The custom-asset plugin's page talks about **asset bundles** (a prefab inside a bundle, plus an `info.txt` and a `portrait.png`); it does not name Unity, and it never mentions GLB. | https://thunderstore.io/c/talespire/p/PluginMasters/Custom_Assets_Library_Plugin/ |
| Community plugin | **Custom Assets Library Plugin (CALP)**, version 3.5.5 on its page. It finds custom-asset ("TaleWeaver") packs in the R2ModMan folder, can write their index files, and has a `RegisterForVanilla` batch file (needs an administrator command prompt) so packs work on an unmodded game. It needs R2ModMan and three dependency packages. The page calls its binary index writer "incredibly experimental", lists a feature that does not work (the multi-slab height bar), and its sample `info.txt` is malformed. Its changelog carries no dates. | the page above and its `/changelog` page |
| Unity version | **Not stated** on the plugin's page or changelog, and no official page naming one was found. Treat it as unknown. | (not found) |
| Official route | Search results describe a **mod.io**-hosted community repository with an in-game Community Mod Browser, where creatures are uploaded one custom mini per pack. This was **not confirmed from a primary page** (no mod.io or Bouncyrock page was read), and the current policy is unknown. | search results; https://thunderstore.io/c/talespire/p/LordAshes/TaleweaverThunderstorePlugin names the mod.io limit |
| "TaleWeaver" | The name of the custom-asset interface the plugin supports. Its official status and requirements were **not found** on a primary page. A community template site for asset bundles (`talespire-modding.github.io/AssetBundleTemplate`) turned up in search results and returned 404 when fetched. | search results only |

## If the user wants a prop in TaleSpire

All of this is **manual**, done by the user in their own Unity install and TaleSpire. The skill ships the `PROP.glb` and stops there.

1. Make the prop: `prop3d --prompt "..." --out props\crate.glb`. Its `PROP.glb.json` records the models used. image3d's DINOv3 encoder is under Meta's restricted licence, so check it before selling the prop (`licences-output.md`).
2. Make the asset bundle. That is Unity's format, so the assumed tool is Unity, in the version the plugin's documentation or the modding community names for the current game (**unknown here**; the plugin's page does not name Unity at all). Import the GLB as a model.
3. Build a prefab, put it in an asset bundle, and add the `info.txt` and `portrait.png` that the plugin's documentation describes. Follow that documentation, not this page.
4. Install R2ModMan and the plugin with its dependencies, copy the pack in and register it (the plugin's page asks for the registration mode `rebuildIfMissing`).
5. A pack is a mod. Expect it to break when TaleSpire or the plugin updates, and expect players at the table to need the same pack.

Whole maps are not a sensible target: custom assets are single props and creatures, not maps with walls and lighting.

## Scale and the brief's `platforms`

- **Scale for building by hand.** One map cell is 5 ft (1.524 m). Build it as one TaleSpire tile per cell, so the map's squares and TaleSpire's own 5 ft grid line up. That is the working assumption; it was not checked against TaleSpire's own documentation.
- **`platforms` in a brief is informational only.** A brief's `platforms` field (and the profile's `platforms`) records which tools the user plays on and changes nothing the commands do. Naming `talespire` there does not make anything importable; `export --to` decides what is written.

## What to tell the user

- "TaleSpire cannot load this map. Use the picture as a reference while you build the scene in the game."
- "A single 3D prop can be turned into a custom asset, but that needs Unity and a community plugin, which this skill does not run or install."
- Never promise a one-click TaleSpire import.

## Unverified

- Whether TaleSpire or mod.io accepts GLB directly, and which Unity version the current game's asset bundles need.
- Any live behaviour of the plugin (nothing was installed or run).
- Whether the mod.io route is still active.

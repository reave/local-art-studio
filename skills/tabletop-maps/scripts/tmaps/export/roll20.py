"""ROLL20.md: how to bring the .dd2vtt files into Roll20 (Roll20's UVTT help page; see references/formats.md)."""
from __future__ import annotations

from . import file_stem

HELP = "https://help.roll20.net/hc/en-us/articles/41643201127831-Universal-Virtual-Tabletop-UVTT-Support"
BLOG = "https://blog.roll20.net/posts/page-menu-updates/"


def instructions(layout, plan) -> str:
    files = [f"{file_stem(layout, la.level['id'])}.dd2vtt" for la in plan.levels]
    lines = [f"# {layout.name}: importing into Roll20", ""]
    lines.append("Files: " + ", ".join(f"`{f}`" for f in files) + ".")
    if len(files) > 1:
        lines.append("Each file holds one level (a UVTT file is one level); make one page per file.")
    lines += [
        "",
        "## Steps",
        "",
        "1. Open the game and go to the **Page Menu**.",
        "2. Click **Create Page**.",
        "3. Choose **Upload Background**.",
        "4. Pick the `.dd2vtt` file. Roll20 accepts .uvtt, .dd2vtt and .df2vtt files.",
        "",
        "Roll20 makes a new page with the map image on the Map layer, and the walls, doors, windows and lights on "
        "the Dynamic Lighting layer. You can move or change any of them there afterwards.",
        "",
        "## Doors and windows",
        "",
        "- Every door arrives as a closed door, including doors that are open in the layout: open them in Roll20.",
        "- Windows arrive as closed windows: sight passes, movement is blocked.",
        "- Secret doors arrive as ordinary closed doors (the file format has no secret doors).",
        "- To make a door Secret, Locked or Opened, right-click the portal after the upload and set it there.",
        "- Low obstacles (ledges, deep water edges) arrive as transparent barriers: they block movement but not "
        "sight.",
        "",
        "## Limits",
        "",
        "- A file holds one level, so a building with several floors needs one file and one page per floor.",
        "- Animated content does not carry over: roofs and animated layers are not in the file.",
        "- Only the map image counts toward your storage; walls and lights do not.",
        "- The largest file you can upload depends on your subscription tier. Dynamic Lighting itself needs a "
        "subscription; on a free account you see the static map.",
    ]
    if layout.grid.type != "square":
        g = layout.grid
        orient = "flat-topped hexes (columns)" if g.type == "hex-flat" else "pointy-topped hexes (rows)"
        lines += [
            f"- **Hex grid.** This map uses {orient}. The file has no grid type, so Roll20 sets the page up as "
            "squares. After the upload, open **Page Settings** and switch the grid to hex in the matching "
            "orientation, then check that the cells line up with the painted hexes. Walls are lines on the "
            "Dynamic Lighting layer and should not move when the grid changes; check them once.",
        ]
    lines += ["", "Roll20's own pages: " + HELP + " and " + BLOG, ""]
    return "\n".join(lines)

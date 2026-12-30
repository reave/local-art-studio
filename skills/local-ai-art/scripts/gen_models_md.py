"""Write references/models.md (the readable model catalogue) from assets/models.json.

Usage: python gen_models_md.py            (rewrites references/models.md)
       python gen_models_md.py --check    (exit 1 if the file on disk is out of date)
"""
import json
import sys
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
MANIFEST = SKILL / "assets" / "models.json"
OUT = SKILL / "references" / "models.md"


def _cell(text):
    return str(text).replace("|", "\\|").replace("\n", " ")


def _size(n):
    return f"{n / 1e9:.2f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


def render(manifest):
    lines = [
        "# Model catalogue",
        "",
        "Generated from `assets/models.json` by `scripts/gen_models_md.py`. Don't edit this file by hand:",
        "change `models.json`, then regenerate it with `python scripts/gen_models_md.py`.",
        "",
        "Commercial output: **yes** means the licence lets you sell or publish what the model makes (use",
        "restrictions may still apply; see the summary). Anything else needs the user's OK first, recorded",
        "with `comfy license accept <id>` (or the installer's `-AcceptLicenses <id>`).",
        "",
        "**Manual download** entries are never fetched by the installer. Accepting their licence (with",
        "`-AcceptLicenses` or `comfy license accept`) only records the acceptance: the user must still put the",
        "file in place by hand, and workflows that need it (for example the image3d route) won't run until they do.",
    ]
    groups = []
    for m in manifest["models"]:
        if m["group"] not in groups:
            groups.append(m["group"])
    lines += ["", "## Contents", ""] + [f"- {g}" for g in groups + (["Tools"] if manifest.get("tools") else [])]
    for g in groups:
        lines += ["", f"## {g}", "",
                  "| id | purpose | size | licence | commercial output | summary | link |",
                  "|---|---|---|---|---|---|---|"]
        for m in (m for m in manifest["models"] if m["group"] == g):
            link = f"https://huggingface.co/{m['repo']}/blob/main/{m['path']}"
            summary = m["license_summary"]
            if m.get("aliases"):
                names = ", ".join(f"`{a}`" for a in m["aliases"])
                summary += f" Also recognised under the file name(s) {names} (same licence)."
            if m.get("manual_download"):
                summary += f" **Manual download** (the installers never fetch it): {m['manual_note']}"
            lines.append("| " + " | ".join([
                f"`{_cell(m['id'])}`", _cell(m["purpose"]), _size(m["bytes"]),
                f"[{_cell(m['license'])}]({m['license_url']})", _cell(m["commercial_output"]),
                _cell(summary), f"[{_cell(m['repo'])}]({link})",
            ]) + " |")
    tools = manifest.get("tools") or []
    if tools:
        tier = manifest["tiers"]["training"]
        lines += ["", "## Tools", "",
                  "Programs the installer fetches besides models, for the `training` group (LoRA training). Each is",
                  "pinned: micromamba by SHA-256, sd-scripts by tag and full git commit, the trainer's Python packages",
                  "by exact version. `Install-Stack.ps1 -Plan -Groups training` shows them with sizes before anything",
                  "is downloaded. Estimated minimum for training: "
                  f"{tier['min_vram_gb']} GB video memory, {tier['min_ram_gb']} GB RAM (an estimate, not an upstream figure).",
                  "",
                  "| id | what | version | size | licence | source | pinned by |",
                  "|---|---|---|---|---|---|---|"]
        for t in tools:
            if "sha256" in t:
                pin = f"SHA-256 `{t['sha256']}`"
            elif "commit" in t:
                pin = f"tag `{t['tag']}`, commit `{t['commit']}`"
            else:
                pin = "exact versions: " + ", ".join(f"`{p['name']}=={p['version']}`" for p in t["packages"])
            lines.append("| " + " | ".join([
                f"`{_cell(t['id'])}`", _cell(t["purpose"]), _cell(t["version"]), "~" + _size(t["bytes_approx"]),
                _cell(t["licence"]), _cell(t["source"]), _cell(pin),
            ]) + " |")
    return "\n".join(lines) + "\n"


def main(argv):
    text = render(json.loads(MANIFEST.read_text(encoding="utf-8-sig")))
    if "--check" in argv:
        current = OUT.read_text(encoding="utf-8") if OUT.is_file() else ""
        if current != text:
            print(f"{OUT} is out of date; run: python {Path(__file__).name}")
            return 1
        print(f"OK: {OUT}")
        return 0
    OUT.write_bytes(text.encode("utf-8"))
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
